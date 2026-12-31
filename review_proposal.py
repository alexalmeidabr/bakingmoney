"""An approval is local, scoped to one validated request and never a save."""
import hashlib
import json
import math
from decimal import Decimal, InvalidOperation

from agentic_review_provenance import canonical_hash, matches_reviewed_variable
from review_continuation import check_host_certainty
from review_preparation import _json
from review_recovery import check_file, read_bundle, binding, same_binding, check_evidence_identity
from review_runs import RunConflict, STAGES
from review_workflow import receipt


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'),
                                     allow_nan=False).encode()).hexdigest()


def recovery_originals(run):
    """Include operational evidence that lives outside the stage bundles."""
    from economic_contract_compatibility import required_dependencies
    from review_correction import dependencies
    yield from required_dependencies(run)
    yield from dependencies(run)
    if run.get('continuation'):
        yield run['continuation']['document']
        for amendment in run['continuation']['amendments']:
            yield amendment['manifest']
            yield amendment['prior_pack']
            yield amendment['proposed_pack']
            for change in amendment['changes']:
                yield from change['sources']
    tasks = list(run.get('infrastructure_recovery_history', []))
    if run.get('infrastructure_recovery'):
        tasks.append(run['infrastructure_recovery'])
    for task in tasks:
        yield task['observation']['receipt']
        for check in task['checks']:
            yield from check['evidence']
        yield from task.get('resolution', {}).get('evidence', [])
    for blocker in run.get('blockers', {}).values():
        yield from blocker.get('evidence', [])
        yield from blocker.get('resolution', {}).get('evidence', [])
    yield from run.get('recovery_validator_stops', {}).values()
    dispatches = list(run.get('recovery_dispatches', {}).values())
    for cycle in run.get('evidence_correction', {}).get('cycles', []):
        dispatches.extend(cycle['dispatches'].values())
    for record in dispatches:
        for field in ('assignment', 'host_receipt', 'acknowledgement'):
            if field in record:
                yield record[field]


def journal_stop_receipts(store, run):
    """Read stop evidence from committed events, including older supervised runs.

    Correction stops were recorded only in the candidate event. A validator
    may also have more than one historical receipt. The public event tail is
    bounded, so use the full journal up to the revision being verified.
    """
    if not (run.get('evidence_correction') or run.get('recovery_validator_stops')):
        return
    validators = run.get('recovery_validator_stops', {})
    # Only stops used to retire actual workers are part of a correction.
    retired = {(item['retired_at'], item['stage']) for item in run.get('stage_history', [])
               if item['state']['status'] in {'running', 'blocked', 'failed'}}
    for aid, activity in run.get('activities', {}).items():
        if 'retired_at' in activity and (activity['status'] == 'running' or (
                activity['kind'] == 'agent' and activity['status'] in {'blocked', 'failed'})):
            retired.add((activity['retired_at'], aid))
            retired.add((activity['retired_at'], 'activity:' + aid))
    with store.connect() as conn:
        rows = conn.execute("""
            SELECT data FROM work_review_events WHERE run_id=? AND revision<=?
              AND json_type(data, '$.host_stops')='object'
              AND json_extract(data, '$.action') IN ('correction_candidate', 'recover_output',
                  'retry', 'invalidate', 'cancel', 'evidence_amendment', 'adopt_economic_contract',
                  'reconcile_save', 'reconcile_readback')
        """, (run['id'], run['revision']))
        for (raw,) in rows:
            event = json.loads(raw)
            for name, pin in event['host_stops'].items():
                if name in validators or (event['action'] == 'correction_candidate' and (event['at'], name) in retired):
                    yield receipt(pin)


def journal_originals(run):
    """Every original referenced by the supplied durable journal fields."""
    states = list(run['stages'].values())
    states.extend(h['state'] for h in run.get('stage_history', []))
    states.extend(run.get('activities', {}).values())
    states.extend(run.get('challenge_decisions', []))
    states.extend(marker for markers in run.get('execution_measurements', {}).values()
                  for marker in markers.values())
    states.extend(run.get('reservation_reconciliations', []))
    for state in states:
        bundle = state.get('output_bundle')
        pins = list(state.get('artifacts', []))
        pins.extend(state.get('output_contract', {}).get('dependencies', []))
        if state.get('terminal_observation'):
            pins.append(state['terminal_observation']['proof'])
        if 'proof' in state and 'host_receipt' in state:
            pins.extend((state['proof'], state['host_receipt']))
        if bundle:
            pins.extend(bundle['files'])
            pins.append(bundle['manifest'])
        yield from pins
    yield from recovery_originals(run)
    if run.get('fresh'):
        from fresh_review import originals
        yield from originals(run)
    if run.get('targeted'):
        from targeted_review import originals
        yield from originals(run)


def verify_archive_originals(run, archive, *, store, checked_bundles=(), trace_files=()):
    """Require all originals needed for eventual acceptance, including retired work."""
    # Only reuse bundle reads performed by this caller under the same archive lock.
    verified = {(pin['path'], pin['sha256'], pin['bytes']) for pin in checked_bundles}
    from itertools import chain
    for pin in chain(journal_originals(run), journal_stop_receipts(store, run), trace_files):
        key = (pin['path'], pin['sha256'], pin['bytes'])
        if key not in verified:
            try:
                check_file(archive, run, pin)
            except (KeyError, OSError, ValueError) as exc:
                raise RunConflict('Restore the original archive file ' + pin['path']) from exc
            verified.add(key)


def clear_for_proposal(run, archive, store):
    from work_supervisor import global_hold, check_activities, check_author_contract, check_peer_dependencies
    from review_reservations import AUTHOR_STAGES
    from review_correction import check_coordinator, check_gate, current
    hold = global_hold(run)
    if hold:
        raise RunConflict(hold)
    check_gate(run, 'scenario_validation', 'complete')
    cycle = current(run)
    if cycle and cycle['status'] == 'accepted':
        check_coordinator(run, cycle['coordinator_id'])
    check_host_certainty(run)
    if any(b['status'] in {'open', 'amendment_started', 'recovery_started'} for b in run.get('blockers', {}).values()):
        raise RunConflict('Resolve material findings first')
    check_activities(run)
    from review_recovery import check_archive_identity
    manifest = archive.get(run['symbol'], run['id'])
    check_archive_identity(run, manifest)
    files = manifest['files']
    identities = {}
    checked = []
    for stage in STAGES:
        state = run['stages'][stage]
        if stage in ('save', 'readback') or (stage == 'scenario_validation' and state['status'] == 'running'):
            continue
        if state['status'] != 'completed' or not state.get('artifacts'):
            raise RunConflict('Completed stage with archived artifacts required for ' + stage)
        if stage in AUTHOR_STAGES:
            if not state.get('output_bundle'):
                raise RunConflict('Complete archived author bundle required for ' + stage)
            check_author_contract(archive, run, stage, state['output_contract'])
            check_peer_dependencies(archive, run, stage, state['output_contract']['dependencies'], files, identities)
        if state.get('output_contract'):
            try:
                manifest = state['output_bundle']['manifest']
                bundle = read_bundle(archive, run, stage, manifest)
            except (KeyError, OSError, ValueError) as exc:
                raise RunConflict('Restore the original archived artifacts for ' + stage) from exc
            checked.extend([manifest, *bundle['files'], *bundle['contract']['dependencies']])
    verify_archive_originals(run, archive, store=store, checked_bundles=checked)


def original_document(run, archive, state, kind):
    from subscription_evidence import activation_id, check_outputs
    if activation_id(state):
        check_outputs(archive, run, state['output_contract']['binding']['stage'], state['output_bundle']['files'])
    declared = {p['path'] for p in state['output_contract']['outputs']
                if p['kind'] == kind and p['path'].lower().endswith('.json')}
    pins = [pin for pin in state['output_bundle']['files'] if pin['path'] in declared]
    if len(declared) != 1 or len(pins) != 1:
        raise RunConflict(f'Require exactly one JSON {kind} original')
    return _json(check_file(archive, run, pins[0]))


def _check_source_inventory(candidate):
    # Python equality conflates numbers and booleans. Reconstruct the original
    # inventory in its pinned order, allowing later research to add sources.
    final = {row['source_id']: row for row in candidate['source_manifest']}
    seed = candidate['research_input']['source_manifest']
    if canonical_hash(seed) != canonical_hash([final.get(row['source_id']) for row in seed]):
        raise RunConflict('Final source metadata differs from the verified research inventory')


def _check_first_pass(run, role, record, output):
    """A repeated first-pass ledger must agree with the one sent to the verifier."""
    if not isinstance(output, dict) or 'output' in output:
        raise RunConflict('Ambiguous ' + role + ' output')
    identity = binding(run, 'evidence_assembler' if role == 'assembler' else 'omission_auditor')
    check_evidence_identity(record, role, identity)
    check_evidence_identity(output, role, identity)
    fields = ('draft_pack', 'draft_claims', 'findings') if role == 'assembler' else ('coverage', 'findings')
    for field in fields:
        if field in record and (field not in output or not same_binding(record[field], output[field])):
            raise RunConflict('Conflicting ' + role + ' record and output: ' + field)


def verify_research_inputs(run, archive, candidate):
    """Bind the verifier's candidate to both independent first passes."""
    _check_source_inventory(candidate)
    for role, stage in (('assembler', 'evidence_assembler'), ('omission_auditor', 'omission_auditor')):
        state = run['stages'][stage]
        if canonical_hash(candidate['research_input']) != state['input_hash']:
            raise RunConflict('Verifier research input differs from the original assignment')
        original = original_document(run, archive, state, 'output')
        # Both the original output and its complete provenance envelope are supported.
        output = candidate[role]
        if fingerprint(original) != fingerprint(output):
            if (not isinstance(original, dict) or original.get('role') != role
                    or original.get('run_id') != state['agent_id']
                    or original.get('input_hash') != state['input_hash']
                    or original.get('independent_first_pass') is not True
                    or fingerprint(original.get('output')) != fingerprint(output)):
                raise RunConflict('Verifier candidate differs from the original ' + role + ' output')
        _check_first_pass(run, role, original, output)


def verify_verdict(run, state, original, author):
    """Only invocation metadata and accepted correction metadata may be omitted."""
    from review_correction import current, verifier_output
    if not isinstance(original, dict):
        raise RunConflict('Invalid archived verifier original')
    envelope = original.get('role') == 'claim_verifier' and 'output' in original
    if envelope and author is None and (original.get('run_id') != state['agent_id']
                                        or original.get('input_hash') != state['input_hash']):
        raise RunConflict('Verifier envelope differs from current invocation')
    report = original['output'] if envelope else original
    if not isinstance(report, dict):
        raise RunConflict('Invalid archived verifier original')
    expected = binding(run, 'evidence_verifier')
    from verifier_dispatch import require_verdict_binding
    require_verdict_binding(state, report, expected)
    for record in (original, report, author or {}):
        check_evidence_identity(record, 'claim_verifier', expected)
        if record.get('correction_requests') or record.get('outcome') in ('rejected', 'broader_review'):
            raise RunConflict('Unresolved verifier verdict in archived original')
    verifier_output(original)
    if author is not None:
        verifier_output(author, submitted=True)
    output = author['output'] if author is not None else None
    assessment = report.get('version') == 'review_evidence_correction_assessment_v1'
    if envelope and author is not None:
        # Match all envelope fields. A bound assessment's output is checked
        # below with the same metadata rules as a standalone assessment.
        expected_author = dict(original, output=output) if assessment else original
        if fingerprint(expected_author) != fingerprint(author):
            raise RunConflict('Verifier envelope differs from archived original')
    metadata = {'binding'}
    if assessment:
        cycle = current(run)
        if (not cycle or cycle['status'] != 'accepted' or report.get('outcome') != 'accepted'
                or not same_binding(report.get('binding'), expected)
                or not same_binding(cycle.get('verifier_binding'), expected)
                or report.get('correction_id') != cycle['id']
                or report.get('input_hash') != cycle['new_input_hash']
                or cycle['new_input_hash'] != expected['input_hash']
                or (cycle.get('source_capture') and not same_binding(
                    report.get('verified_source_capture'), cycle['source_capture']))
                or cycle['assessment'] not in state['output_bundle']['files']
                or cycle['assessment']['path'] not in {p['path'] for p in state['output_contract']['outputs']
                                                       if p['kind'] == 'output'}):
            raise RunConflict('Require the accepted independent correction assessment')
        # The correction schema permits absent findings. Provenance requires an array.
        if 'findings' not in report and (output is None or output.get('findings') == []):
            report = dict(report, findings=[])
        metadata.update({'version', 'correction_id', 'input_hash', 'outcome', 'material_change',
                         'contrary_evidence_removed', 'remaining_evidence_sufficient',
                         'affected_conclusions_supported', 'rationale'})
    if output is None:  # Standalone preflight response. No submitted proof to compare yet.
        return report
    submitted_fields = {k: v for k, v in report.items() if k not in metadata or k in output}
    if fingerprint(submitted_fields) != fingerprint(output):
        raise RunConflict('Verifier output differs from archived original')


def _stage_documents(run, archive, stage):
    state = run['stages'][stage]
    from review_recovery import check_preflight_request, stage_json_records
    for pin in stage_json_records(state, state['artifacts']):
        doc = _json(check_file(archive, run, pin))
        if isinstance(doc, dict):
            if stage in {'evidence_preflight', 'variables_preflight'}:
                check_preflight_request(doc)
            yield doc


def lead_records(documents, frozen):
    """Read the same approved lead envelopes at dispatch, economic review and publication."""
    for doc in documents:
        if not isinstance(doc, dict):
            continue
        proof = doc.get('review_provenance', doc)
        if isinstance(proof, dict):
            lead = proof.get('lead', proof)
            if isinstance(lead, dict):
                if 'lead' in doc and not same_binding(doc['lead'], lead):
                    raise RunConflict('Conflicting archived lead decisions')
                for outer in (doc, proof):
                    if outer is lead:
                        continue
                    for field in ('key_variables', 'removed_variables'):
                        if field in outer and canonical_hash(outer[field]) != canonical_hash(frozen[field]):
                            raise RunConflict('Conflicting archived lead lineage: ' + field)
                    for field in ('decisions', 'unresolved_issue_count', 'base_reconciliation',
                                  'source_review_notes', 'final_set_hash'):
                        if field in outer and (field not in lead or not same_binding(outer[field], lead[field])):
                            raise RunConflict('Conflicting archived lead adjudication: ' + field)
                if 'unresolved_issue_count' in lead and type(lead['unresolved_issue_count']) is not int:
                    raise RunConflict('Archived lead issue count must be an integer')
                yield lead


def verify_lead(run, archive, payload):
    """Check the recorded adjudication, including unresolved objections, before approval."""
    expected = payload['review_provenance']['lead']
    if run.get('fresh'):
        original = original_document(run, archive, run['stages']['lead'], 'output')
        if not same_binding(original, dict(lead=expected, key_variables=payload['key_variables'])):
            raise RunConflict('Require the original fresh lead record')
        return
    if type(expected.get('unresolved_issue_count')) is not int:
        raise RunConflict('Submitted lead issue count must be an integer')
    lineage = dict(final_set_hash=expected['final_set_hash'], key_variables=payload['key_variables'],
                   removed_variables=payload.get('removed_variables', []))
    found = False
    for lead in lead_records(_stage_documents(run, archive, 'lead'), lineage):
        # The adopted economic v2 contract also supports a separate lineage record.
        if lineage.keys() <= lead.keys():
            if canonical_hash({k: lead[k] for k in lineage}) != canonical_hash(lineage):
                raise RunConflict('Archived lead adjudication differs from frozen variables')
            if run.get('economic_contract'):
                found = True
            lead = {k: v for k, v in lead.items() if k not in ('key_variables', 'removed_variables')}
        if not {'decisions', 'unresolved_issue_count', 'base_reconciliation', 'source_review_notes'} & lead.keys():
            continue
        if canonical_hash(lead) != canonical_hash(expected):
            raise RunConflict('Submitted lead adjudication differs from archived decisions')
        found = True
    if not found:
        raise RunConflict('Archive the complete lead adjudication before validation')


def _current_evidence_receipt(run, pack, request, receipt, inventory, original, minimum_gaps):
    from evidence_provenance import validate_evidence_provenance
    stages = run['stages']
    agents = dict(assembler=stages['evidence_assembler'].get('agent_id'),
                  omission_auditor=stages['omission_auditor'].get('agent_id'),
                  claim_verifier=stages['evidence_verifier'].get('agent_id'))
    if (not isinstance(receipt, dict) or receipt.get('status') != 'structurally_validated'
            or receipt.get('pack_hash') != canonical_hash(pack) or receipt.get('agent_run_ids') != agents):
        return False
    if request is None:
        # Each distinct audit gap requires a separate lead disclosure.
        # Standalone receipts can also include additional lead-identified gaps.
        return (type(receipt.get('gap_count')) is int and receipt['gap_count'] >= minimum_gaps
                and all(same_binding(receipt.get(k), v) for k, v in inventory.items()))
    try:
        expected = validate_evidence_provenance(pack, request.get('evidence_provenance'))
    except (KeyError, TypeError, ValueError):
        return False
    if fingerprint(receipt) != fingerprint(expected):
        return False
    verifier = stages['evidence_verifier']
    authors = {a['role']: a for a in request['evidence_provenance']['agents']}
    for role in ('assembler', 'omission_auditor'):
        _check_first_pass(run, role, authors[role], authors[role]['output'])
    author = authors['claim_verifier']
    if author['input_hash'] != verifier['input_hash']:
        return False
    verify_verdict(run, verifier, original, author)
    return True


def _evidence_records(run, archive, pack):
    from evidence_provenance import (pack_claims, validate_findings, validate_supervised_draft,
                                     validate_supervised_pack, validate_verifier_checks)
    verifier = run['stages']['evidence_verifier']
    candidate = _json(check_file(archive, run, verifier['package']['input']))
    verify_research_inputs(run, archive, candidate)
    if canonical_hash(pack) != canonical_hash(candidate['core_evidence_pack']):
        return
    # Earlier supervised assignments could predate the full pack check.
    validate_supervised_pack(pack, run['symbol'])
    validate_supervised_draft(candidate['assembler'])
    original = original_document(run, archive, verifier, 'output')
    report = verify_verdict(run, verifier, original, None)
    try:
        validate_verifier_checks(report, pack_claims(pack))
        findings = validate_findings(report.get('findings'), 'Verifier')
    except ValueError as exc:
        raise RunConflict('Require supported claims and findings in the original verifier report') from exc
    manifest = candidate['source_manifest']
    minimum_gaps = sum(row['status'] == 'gap' for row in candidate['omission_auditor']['coverage'])
    inventory = dict(source_manifest_hash=canonical_hash(manifest), claim_count=len(candidate['claims']),
                     source_count=sum(s['status'] == 'accessible' for s in manifest),
                     finding_count=len(findings) + len(candidate['assembler']['findings'])
                                   + len(candidate['omission_auditor']['findings']))
    for doc in _stage_documents(run, archive, 'evidence_preflight'):
        response = doc.get('response', doc)
        request = doc.get('payload', doc.get('request'))
        if request is not None and (not isinstance(request, dict)
                or canonical_hash(request.get('core_evidence_pack')) != canonical_hash(pack)):
            continue
        if (isinstance(response, dict) and response.get('ok') is True
                and response.get('symbol') == run['symbol']
                and canonical_hash(response.get('core_evidence_pack')) == canonical_hash(pack)
                and _current_evidence_receipt(run, pack, request, response.get('evidence_provenance_receipt'),
                                             inventory, original, minimum_gaps)):
            yield request, response


def verify_amendment_preflight(run, archive):
    """Only a current successful preflight can support closing a material finding."""
    try:
        for stage in ('evidence_assembler', 'omission_auditor', 'evidence_verifier', 'evidence_preflight'):
            state = run['stages'][stage]
            if state.get('output_contract'):
                read_bundle(archive, run, stage, state['output_bundle']['manifest'])
        pin = run['stages']['evidence_verifier']['package']['input']
        candidate = _json(check_file(archive, run, pin))
        if not any(_evidence_records(run, archive, candidate['core_evidence_pack'])):
            raise RunConflict('No successful evidence preflight for the current verifier')
    except (KeyError, OSError, ValueError) as exc:
        raise RunConflict('Restore and verify the fresh evidence preflight and original bundles') from exc


def verify_variable_evidence(run, archive, blind):
    pack = blind.get('core_evidence_pack')
    if not isinstance(pack, dict) or not any(_evidence_records(run, archive, pack)):
        raise RunConflict('Blind review requires the verified pack from evidence_preflight')


def _blind_packet(run, archive):
    pin = run['stages']['variable_evidence']['package']['input']
    return _json(check_file(archive, run, pin))


def _variable_packets(run, archive, expected):
    from key_variable_review_preflight import review_key_variable_packet
    for doc in _stage_documents(run, archive, 'variables_preflight'):
        if ('key_variables' in doc and not {'request', 'payload', 'response'}.intersection(doc)
                and not run.get('economic_contract')):
            packet, response = doc, None
        else:
            response = doc.get('response')
            packet = doc.get('request') if run.get('economic_contract') else doc.get('request', doc.get('payload'))
            if (not isinstance(packet, dict) or not isinstance(response, dict)
                    or response.get('status') != 'ready_for_analyst_review'
                    or response.get('ok', True) is not True or response.get('symbol', run['symbol']) != run['symbol']
                    or fingerprint(response.get('base_version_id', run['base_version_id'])) !=
                        fingerprint(run['base_version_id'])):
                continue
        try:
            result = review_key_variable_packet(packet, saved_variable_ids=expected)
        except (ValueError, TypeError, OverflowError):
            continue
        if result['status'] != 'ready_for_analyst_review':
            continue
        # Compact receipts may omit fields, but any recorded results must
        # agree with the deterministic preflight of this exact packet.
        if any(record.get('ok', True) is not True or
               any(k in record and canonical_hash(record[k]) != canonical_hash(result[k])
                   for k in ('status', 'methodology_version', 'issues', 'support_preview'))
               for record in (doc, packet, response or {})):
            continue
        yield packet


def _check_author_binding(record, run, stage, activity_id=None):
    """An optional explicit invocation must agree with the journal and sealed contract."""
    if isinstance(record, dict) and 'binding' in record:
        if not same_binding(record['binding'], binding(run, stage, activity_id)):
            raise RunConflict(f'{stage} binding differs from the current invocation')


def _verify_variable_originals(run, archive, expected):
    from agentic_review_provenance import validate_variable_reviewers
    reviewers = []
    input_hash = run['stages']['variable_evidence']['input_hash']
    for stage, role in (('variable_evidence', 'evidence'), ('variable_challenger', 'challenger'),
                        ('variable_impact', 'financial_impact')):
        state = run['stages'][stage]
        original = original_document(run, archive, state, 'output')
        if (not isinstance(original, dict) or original.get('role') != role
                or original.get('run_id') != state['agent_id'] or state['input_hash'] != input_hash):
            raise RunConflict('Variable reviewer original differs from current assignment')
        _check_author_binding(original, run, stage)
        reviewers.append(original)
    try:
        validate_variable_reviewers(reviewers, input_hash, expected)
    except (TypeError, ValueError) as exc:
        raise RunConflict(f'Invalid variable reviewer original: {exc}') from exc


def check_scenario_identity(run, common):
    # Older freezes carry only the four analytical inputs. If the author
    # was given explicit identifiers they must describe this review.
    identity = dict(symbol=run['symbol'], base_version_id=run['base_version_id'], work_review_run_id=run['id'])
    if any(k in common and not same_binding(common[k], v) for k, v in identity.items()):
        raise RunConflict('Scenario input identity conflicts with the current review')
    # JSON number normalization in the final-set hash permits 1.0 for 1.
    # The saved-version lineage contract requires integer predecessor IDs.
    for key in ('key_variables', 'removed_variables'):
        rows = common.get(key)
        if not isinstance(rows, list):
            continue  # The complete packet check handles absent or malformed lists.
        for row in rows:
            if not isinstance(row, dict):
                raise RunConflict('Invalid scenario variable record')
            if key == 'removed_variables':
                ids = [row.get('source_variable_id')]
            else:
                ids = row.get('source_variable_ids', [])
                single = row.get('source_variable_id')
                if single is not None and (type(single) is not int or ids != [single]):
                    raise RunConflict('Conflicting scenario variable predecessor IDs')
            if not isinstance(ids, list) or any(type(value) is not int for value in ids):
                raise RunConflict('Scenario variable predecessor IDs must be integers')


def verify_scenario_inputs(run, archive, common):
    """Check the shared freeze before reservation and again before spending an execution."""
    if run.get('fresh'):
        from fresh_inputs import verify_freeze
        verify_freeze(run, archive, common)
        return
    from agentic_review_provenance import _matching_hash, validate_lead_adjudication
    if (not isinstance(common, dict) or not isinstance(common.get('core_evidence_pack'), dict)
            or not common['core_evidence_pack'] or not isinstance(common.get('base_case'), dict)
            or not common['base_case'] or not isinstance(common.get('key_variables'), list)
            or len(common['key_variables']) < 6 or not isinstance(common.get('removed_variables'), list)):
        raise RunConflict('Complete frozen scenario inputs required')
    check_scenario_identity(run, common)
    if run.get('economic_contract'):
        from economic_contract_compatibility import marker
        if not same_binding(common.get('economic_contract_adoption'), marker(run)):
            raise RunConflict('Scenario input requires the exact economic adoption marker')
        inventory = common.get('asset_inventory')
        if (not isinstance(inventory, list)
                or canonical_hash(inventory) != canonical_hash(common['base_case'].get('asset_inventory'))):
            raise RunConflict('Scenario asset inventory must match the adopted Base inventory')
    if not any(_evidence_records(run, archive, common['core_evidence_pack'])):
        raise RunConflict('Scenario evidence differs from evidence_preflight')
    frozen = {k: common[k] for k in ('key_variables', 'removed_variables')}
    blind = _blind_packet(run, archive)
    expected = {item['source_variable_id'] for item in blind['variables']}
    for packet in _variable_packets(run, archive, expected):
        if (str(packet.get('symbol', '')).strip().upper() == run['symbol']
                and fingerprint(packet.get('base_version_id')) == fingerprint(run['base_version_id'])
                and canonical_hash(packet.get('base_case')) == canonical_hash(common['base_case'])
                and canonical_hash(packet.get('removed_variables', [])) == canonical_hash(frozen['removed_variables'])
                and isinstance(packet.get('key_variables'), list)
                and len(packet['key_variables']) == len(frozen['key_variables'])
                and all(matches_reviewed_variable(a, b)
                        for a, b in zip(frozen['key_variables'], packet['key_variables']))):
            break
    else:
        raise RunConflict('Scenario Base or variables differ from variables_preflight')
    _verify_variable_originals(run, archive, expected)
    if any(canonical_hash(blind.get(k)) != canonical_hash(common[k])
           for k in ('base_case', 'core_evidence_pack')):
        raise RunConflict('Scenario Base or evidence changed after blind variable review')
    found = False
    lineage_found = False
    for lead in lead_records(_stage_documents(run, archive, 'lead'), frozen):
        decision = {'decisions', 'unresolved_issue_count', 'base_reconciliation', 'source_review_notes'} & lead.keys()
        if 'final_set_hash' not in lead and not decision:
            continue
        if (not _matching_hash(lead.get('final_set_hash'), frozen)
                or any(k in lead and canonical_hash(lead[k]) != canonical_hash(v) for k, v in frozen.items())):
            raise RunConflict('Scenario inputs conflict with the archived lead adjudication')
        # Adopted economic v2 runs may retain the separate, complete lineage record.
        if frozen.keys() <= lead.keys():
            lineage_found = True
            if not decision:
                if run.get('economic_contract'):
                    found = True
                continue
        try:
            # Check coverage against the original blind packet. A truncated
            # final set must not define its own list of predecessor IDs.
            validate_lead_adjudication(lead, lead['final_set_hash'], expected)
        except (KeyError, TypeError, ValueError) as exc:
            raise RunConflict('Require complete archived lead adjudication before scenario work') from exc
        found = True
    if run.get('economic_contract') and not lineage_found:
        raise RunConflict('Archive the complete post-adoption lead lineage before assigning scenario authors')
    if not found:
        raise RunConflict('Archive the lead adjudication before assigning scenario authors')


def verify_preflights(run, archive, payload, preview):
    """Match the current stage records to the exact inputs validated by the server."""
    pack = payload['core_evidence_pack']
    for request, response in _evidence_records(run, archive, pack):
        if request is not None and (fingerprint(request.get('core_evidence_pack')) != fingerprint(pack)
                or fingerprint(request.get('evidence_provenance')) != fingerprint(payload['evidence_provenance'])):
            continue
        if (fingerprint(response['core_evidence_pack']) == fingerprint(pack)
                and fingerprint(response['evidence_provenance_receipt']) == fingerprint(preview['evidence_provenance_receipt'])):
            break
    else:
        raise RunConflict('Archive the matching successful evidence_preflight response')

    if run.get('fresh'):
        from fresh_inputs import verify_freeze
        common = _json(check_file(archive, run, run['stages']['scenario_a']['package']['input']))
        if not same_binding(verify_freeze(run, archive, common), payload['key_variable_review_packet']):
            raise RunConflict('Submit only the verified fresh preflight')
        return
    blind = _blind_packet(run, archive)
    expected = {item['source_variable_id'] for item in blind['variables']}
    if not any(fingerprint(packet) == fingerprint(payload['key_variable_review_packet'])
               for packet in _variable_packets(run, archive, expected)):
        raise RunConflict('Archive the matching variables_preflight packet and preserve its result')


def verify_authors(run, archive, payload, *, context_only=False):
    from work_supervisor import SCENARIOS, check_author_contract, current_economic_challenge
    roles = dict(assembler='evidence_assembler', omission_auditor='omission_auditor',
                 claim_verifier='evidence_verifier', evidence='variable_evidence',
                 challenger='variable_challenger', financial_impact='variable_impact')
    for author in payload['evidence_provenance']['agents'] + payload['review_provenance']['reviewers']:
        state = run['stages'][roles[author['role']]]
        if author['run_id'] != state['agent_id'] or author['input_hash'] != state['input_hash']:
            raise RunConflict('Reviewer proof differs from current assignment')
        original = original_document(run, archive, state, 'output')
        if author['role'] == 'claim_verifier':
            verify_verdict(run, state, original, author)
        elif author['role'] in ('assembler', 'omission_auditor'):
            _check_first_pass(run, author['role'], author, author['output'])
            if fingerprint(original) not in (fingerprint(author), fingerprint(author['output'])):
                raise RunConflict('Reviewer output differs from archived original')
        else:
            _check_author_binding(original, run, roles[author['role']])
            if fingerprint(original) != fingerprint(author):
                raise RunConflict('Reviewer output differs from archived original')
    verify_lead(run, archive, payload)
    authors = payload['review_provenance']['scenario_agents']
    models = payload['economic_review']['scenario_models']
    if len(authors) != 5 or len(models) != 5:
        raise RunConflict('Five independent models required')
    expected = dict(core_evidence_pack=payload['core_evidence_pack'],
                    key_variables=payload['key_variables'],
                    removed_variables=payload.get('removed_variables', []),
                    base_case=payload['key_variable_review_packet']['base_case'])
    if run.get('fresh'):
        expected.pop('removed_variables')
        expected['fresh_review'] = payload['fresh_review']
    for i, stage in enumerate(SCENARIOS):
        state = run['stages'][stage]
        common = _json(check_file(archive, run, state['package']['input']))
        check_scenario_identity(run, common)
        if (authors[i]['run_id'] != state['agent_id']
                or any(canonical_hash(common.get(k)) != canonical_hash(v) for k, v in expected.items())):
            raise RunConflict('Submitted author or frozen scenario input changed')
        response = original_document(run, archive, state, 'output')
        model = original_document(run, archive, state, 'companion')
        for record in (authors[i], response, model):
            _check_author_binding(record, run, stage)
        try:
            raw = _json(authors[i]['raw_response'].encode('utf-8'))
        except ValueError as exc:
            raise RunConflict('Require unambiguous raw scenario JSON') from exc
        if (canonical_hash(payload['scenario_runs'][i]) != canonical_hash(response)
                or canonical_hash(raw) != canonical_hash(response)
                or canonical_hash(models[i]) != canonical_hash(model)):
            raise RunConflict('Require exact declared scenario and economic model originals')
    if context_only:
        return
    challenge = payload['economic_review']['challenge']
    reviewer = current_economic_challenge(run)
    if (reviewer.get('status') != 'completed' or not reviewer.get('output_bundle')
            or reviewer.get('agent_id') != challenge['reviewer_id']
            or reviewer.get('input_hash') != challenge['input_hash']):
        raise RunConflict('Complete the matching independent economic challenge with its original bundle')
    read_bundle(archive, run, 'scenario_validation', reviewer['output_bundle']['manifest'], reviewer['id'])
    check_author_contract(archive, run, 'economic_challenger', reviewer['output_contract'])
    original = original_document(run, archive, reviewer, 'output')
    _check_author_binding(original, run, 'scenario_validation', reviewer['id'])
    if fingerprint(original) != fingerprint(challenge):
        raise RunConflict('The economic challenge must match its sole declared JSON output')


def _check_proposal_records(run, request, preview):
    state = run['stages']['scenario_validation']
    contract = state.get('output_contract')
    if not contract:
        return
    # Older v1 contracts can pin the request as input. Adopted v2 requires
    # both originals in the sealed bundle when the dry run is revalidated.
    declared = {item['path'] for item in contract['outputs']
                if item['kind'] in {'output', 'companion'} and item['path'].lower().endswith('.json')}
    files = state['output_bundle']['files']
    if (preview['path'] not in declared or preview not in files
            or ((run.get('economic_contract') or run.get('fresh') or request not in contract['dependencies'])
                and (request['path'] not in declared or request not in files))):
        raise RunConflict('Use the declared validation request and preview originals')


def _matches_preview(actual, archived):
    """Allow a JSON round trip to drop .0 only on server float fields."""
    if type(actual) is float:
        # Compare the exact JSON number we emit, without rounding the archive
        # to a binary float. Integer IDs and counts stay strictly typed below.
        if not math.isfinite(actual) or type(archived) not in (int, Decimal):
            return False
        emitted = Decimal(str(actual))
        # Preserve the sign when both sides supplied a decimal zero. A JSON
        # integer zero carries no sign after a coordinator round trip.
        if isinstance(archived, Decimal) and emitted.is_signed() != archived.is_signed():
            return False
        return emitted == archived
    if type(actual) is not type(archived):
        return False
    if isinstance(actual, dict):
        return (actual.keys() == archived.keys()
                and all(_matches_preview(value, archived[key]) for key, value in actual.items()))
    if isinstance(actual, list):
        return (len(actual) == len(archived)
                and all(_matches_preview(a, b) for a, b in zip(actual, archived)))
    return actual == archived


def read_saved_preview(raw):
    """Keep the saved server types for fingerprinting, without silently rounding a change."""
    def checked_float(token):
        value = float(token)
        if not _matches_preview(value, Decimal(token)):
            raise ValueError('Saved preview number differs from its server representation')
        return value

    try:
        return _json(raw, parse_float=checked_float)
    except InvalidOperation as exc:
        raise ValueError('Invalid number in saved preview') from exc


def _archived_preview(raw):
    try:
        result = _json(raw, parse_float=Decimal)
    except InvalidOperation as exc:
        raise RunConflict('Invalid number in archived preview') from exc
    if isinstance(result, dict) and result.get('ok') is True:
        result.pop('ok')
    return result


def capture(store, run, event, *, reconciliation=None):
    from work_supervisor import require_current
    require_current(store, run)
    clear_for_proposal(run, store.archive, store)
    data = event.get('proposal')
    if not isinstance(data, dict) or set(data) != {'request', 'preview'}:
        raise ValueError('Provide the archived dry-run request and preview receipts')
    request, preview = receipt(data['request']), receipt(data['preview'])
    if any(p not in event['artifacts'] for p in (request, preview)):
        raise ValueError('Retain request and preview as separate validation artifacts')
    _check_proposal_records(run, request, preview)
    raw = check_file(store.archive, run, request)
    payload = read_saved_preview(raw) if reconciliation is not None else _json(raw)
    result = _archived_preview(check_file(store.archive, run, preview))
    if (not isinstance(payload, dict) or payload.get('dry_run') is not True
            or payload.get('work_review_run_id') != run['id']
            or payload.get('mode') != 'new_version'
            or not isinstance(payload.get('scenario_runs'), list) or len(payload['scenario_runs']) != 5
            or not isinstance(result, dict) or result.get('dry_run') is not True):
        raise RunConflict('Full five-author dry run on the pinned version required')
    from review_saved_results import check_supervised_versions
    check_supervised_versions(run, payload)
    if run.get('targeted'):
        from targeted_review import check_submission
        check_submission(store, run, payload, False)
    if not store.preview_validator:
        raise RunConflict('Server dry-run verification unavailable')
    actual = store.preview_validator(run, payload)
    if (not actual.get('review_provenance_receipt') or not actual.get('evidence_provenance_receipt')
            or actual.get('economic_review_receipt', {}).get('status') != 'identities_validated_review_recorded'
            or 'economic_review_legacy_run_id' in payload):
        raise RunConflict('Full provenance and economic review required')
    prices = {s['scenario_name']: s['price_mid'] for s in actual['scenarios']}
    if not prices['Bear'] < prices['Base'] < prices['Bull']:
        raise RunConflict('Aggregated scenario midpoints must increase from Bear to Base to Bull')
    if reconciliation is not None:
        from review_validation_reconciliation import compare_transport
        result = compare_transport(payload, actual, result, reconciliation)
    if not _matches_preview(actual, result):
        raise RunConflict('Archived preview differs from current dry run')
    verify_authors(run, store.archive, payload)
    verify_preflights(run, store.archive, payload, actual)
    # The receipt binds the original bytes. Publication and readback compare
    # the exact server result, independent of how the client serialized it.
    proposal = dict(run_id=run['id'], base_version_id=run['base_version_id'],
                    lease_id=event['lease_id'], request=request, preview=preview,
                    submission_hash=actual['submission_hash'], result_hash=fingerprint(actual))
    if reconciliation is not None:
        proposal['reconciliation'] = reconciliation
    proposal['id'] = fingerprint(proposal)
    return proposal


def verify_terminal(store, run, stage, proof):
    """Check the operator's original host receipt again before retiring its activation."""
    state = run['stages'][stage]
    activation = state.get('reservation', {}).get('activation')
    if not store.archive:
        raise RunConflict('Restore the managed archive and original host evidence')
    from review_recovery import check_archive_identity
    try:
        check_archive_identity(run, store.archive.get(run['symbol'], run['id']))
        record = _json(check_file(store.archive, run, proof))
    except (KeyError, OSError, ValueError) as exc:
        raise RunConflict('Restore the original stopped host evidence for ' + stage) from exc
    if (not activation or state['status'] not in {'failed', 'blocked'} or not isinstance(record, dict)
            or not same_binding(record.get('binding'), binding(run, stage))
            or record.get('activation_id') != activation['id']
            or record.get('host_agent_id') != state['agent_id']
            or record.get('receipt_source') != 'host_controller' or record.get('state') != 'stopped'
            or not isinstance(record.get('host_event_id'), str) or not record['host_event_id'].strip()):
        raise RunConflict('Require exact original stopped host evidence for this blocked activation')
    from subscription_evidence import check_terminal
    check_terminal(run, binding(run, stage), record)
    return record


def local_decision(store, run, event, now):
    """Only invoked by the local operator path, never via update()/HTTP/MCP."""
    from work_supervisor import require_current
    stage = event.get('stage')
    state = run['stages'].get(stage)
    if not state or any(not isinstance(event.get(key), str) or not event[key].strip()
                        for key in ('operator', 'reason')):
        raise ValueError('Identified operator, stage and reason required')
    if event['action'] == 'observe_terminal':
        if state.get('terminal_observation'):
            raise RunConflict('Terminal observation already recorded for this activation')
        proof = receipt(event.get('proof'))
        verify_terminal(store, run, stage, proof)
        state['terminal_observation'] = dict(proof=proof, operator=event['operator'], at=now)
        return
    if event['action'] != 'decide_proposal' or stage != 'scenario_validation':
        raise ValueError('Unsupported local action')
    p = state.get('proposal', {})
    if (not run['save_required'] or state['status'] != 'completed' or not p or p.get('decision')
            or event.get('proposal_id') != p['id'] or event.get('outcome') not in ('approve','reject')
            or run['stages']['save']['status'] != 'pending'):
        raise RunConflict('Require the exact undecided proposal on a save-enabled run')
    require_current(store, run)
    if event['outcome'] == 'approve':
        actual = capture(store, run, dict(proposal={k:p[k] for k in ('request','preview')},
                                          artifacts=state['artifacts'], lease_id=state['lease_id']))
        if actual != p:
            raise RunConflict('Proposal identity changed')
    p['decision'] = dict(outcome=event['outcome'], operator=event['operator'],
                         reason=event['reason'], at=now)


def check_publication(run, payload, preview, archive, store):
    if not run.get('save_required'):
        raise RunConflict('Read-only supervised run')
    clear_for_proposal(run, archive, store)
    validation = run['stages']['scenario_validation']
    p = validation.get('proposal', {})
    if (payload.get('dry_run') is not False or payload.get('mode') != 'new_version'
            or validation['status'] != 'completed' or run['stages']['save']['status'] != 'running'
            or p.get('decision', {}).get('outcome') != 'approve'
            or p['submission_hash'] != preview.get('submission_hash')
            or p['result_hash'] != fingerprint(dict(preview, dry_run=True))):
        raise RunConflict('Approved dry run and current preview must match before publication')
    _check_proposal_records(run, p['request'], p['preview'])
    verify_authors(run, archive, payload)
    verify_preflights(run, archive, payload, preview)
    original = _json(check_file(archive, run, p['request']))
    # An outstanding approval can predate the exact decimal check at capture.
    archived = _archived_preview(check_file(archive, run, p['preview']))
    if not _matches_preview(dict(preview, dry_run=True), archived):
        raise RunConflict('Archived preview differs from current dry run')
    if fingerprint(original) != fingerprint(dict(payload, dry_run=True)):
        raise RunConflict('Only dry_run may change on approved publication')


def reconcile_commit(store, run, event, now):
    """Verify an existing commit on the interrupted save or readback lease."""
    from review_recovery import RECOVERABLE_FAILURES
    from work_supervisor import global_hold
    stage = 'readback' if event['action'] == 'reconcile_readback' else 'save'
    state = run['stages'][stage]
    proposal = run['stages']['scenario_validation'].get('proposal', {})
    if (not run.get('supervisor_version') or not run.get('save_required')
            or event.get('stage') != stage or state.get('status') not in {'running','failed','blocked'}
            or state.get('lease_id') != event.get('lease_id')
            or not state.get('lease_id') or proposal.get('decision', {}).get('outcome') != 'approve'
            or proposal.get('submission_hash') != event.get('submission_hash')
            or state.get('failure', {}).get('kind') == 'analytical_validation'):
        raise RunConflict(f'Require the original interrupted {stage} and approved submission')
    if stage == 'readback':
        saved = run['stages']['save']
        hold = global_hold(run)
        if hold:
            raise RunConflict(hold)
        if (state['status'] not in {'failed', 'blocked'}
                or state.get('failure', {}).get('kind') not in RECOVERABLE_FAILURES
                or saved['status'] != 'completed'
                or type(event.get('saved_version_id')) is not int
                or event['saved_version_id'] != saved.get('saved_version_id')
                or event.get('submission_hash') != saved.get('submission_hash')):
            raise RunConflict('Require an interrupted readback of the exact committed version')
    if not store.readback_validator:
        raise RunConflict('Actual committed-result verification required')
    # Manual reconciliation takes over from the dispatched validator. A
    # verified database commit alone cannot establish that worker's stop.
    from review_correction import verify_recovery_validators_stopped
    stops = event.get('host_stops', {})
    if not isinstance(stops, dict):
        raise ValueError('Exact recovery-validator stop receipt map required')
    verify_recovery_validators_stopped(store, run, {stage}, stops, unfinished_only=True)
    prior = dict(status=state['status'], failure=state.get('failure'),
                 finished_at=state.get('finished_at'))
    state['status'] = 'running'
    store._transition(run, dict(event, action='complete'), now)
    state.setdefault('commit_reconciliations', []).append(dict(
        event_id=event['event_id'], at=now, prior=prior,
        saved_version_id=state['saved_version_id'], submission_hash=state['submission_hash']))
    state.pop('failure', None)
