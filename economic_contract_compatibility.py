"""Explicit additive v2 adoption. Never migrates pins, refunds or clears gates."""
import copy
import hashlib
import json
from pathlib import Path

from agentic_review_provenance import canonical_hash
from economic_review import METHOD_FILES, VERSION, ASSET_VERSION
from economic_assets import FEATURE
from review_preparation import _json
from review_recovery import check_file, read_bundle
from review_workflow import receipt

ACTION = 'adopt_economic_contract'
REVALIDATE = ('variable_evidence', 'variable_challenger', 'variable_impact', 'lead',
              'variables_preflight', 'scenario_a', 'scenario_b', 'scenario_c',
              'scenario_d', 'scenario_e', 'scenario_validation')
DOCUMENT = 'docs/economic-review-v2.md'


def policy_bytes(*, root=None):
    return ((Path(__file__).resolve().parent if root is None else Path(root)) / DOCUMENT).read_bytes()


def metadata(*, root=None):
    return dict(version=FEATURE, contract_version=ASSET_VERSION, opt_in=True,
                policy_document=DOCUMENT, policy_sha256=hashlib.sha256(policy_bytes(root=root)).hexdigest(),
                additional_author_executions=0, automatic_migration=False,
                revalidation_stages=list(REVALIDATE))


def marker(run):
    adoption = run.get('economic_contract')
    if not adoption:
        return None
    return dict(event_id=adoption['event_id'], manifest=copy.deepcopy(adoption['manifest']),
                contract_version=adoption['contract_version'])


def needs_revalidation(run, stage):
    adoption = run.get('economic_contract')
    if not adoption or stage not in REVALIDATE:
        return False
    state = run['stages'][stage]
    return (state.get('economic_contract_adoption_id') != adoption['event_id']
            or state.get('economic_contract_registered_id') != adoption['event_id']
            or not state.get('output_bundle'))


def required_dependencies(run):
    a = run.get('economic_contract')
    return [copy.deepcopy(a[k]) for k in ('document', 'manifest')] if a else []


def compatibility(run):
    return dict(version=FEATURE, run_id=run['id'], symbol=run['symbol'], base_version_id=run['base_version_id'],
                input_hashes=copy.deepcopy(run['input_hashes']), supported_contracts=[VERSION, ASSET_VERSION],
                adoption=copy.deepcopy(run.get('economic_contract')), policy=metadata(),
                status='adoption_recorded' if run.get('economic_contract') else 'explicit_adoption_required',
                scope='Read-only plan. Actual saved results, host uncertainty, exact archive and CAS are checked at adoption. No analytical approval, dispatch, repinning or save.')


def transition(store, run, event, now):
    from review_runs import RunConflict
    from review_continuation import check_host_certainty, _archive
    from review_reservations import requires_stop
    if run.get('economic_contract'):
        raise RunConflict('Economic contract adoption is immutable; replay the exact original event')
    if run.get('status') in {'completed', 'cancelled'} or run.get('abandonment'):
        raise RunConflict('Closed reviews cannot adopt a new economic contract')
    check_host_certainty(run)
    for name in REVALIDATE:
        state = run['stages'][name]
        if requires_stop(state) or state.get('reservation', {}).get('phase') == 'reserved':
            raise RunConflict('Reconcile active/uncertain affected hosts and waiting reservations before adoption')
    for activity in run.get('activities', {}).values():
        if not activity.get('historical') and activity.get('stage') in REVALIDATE and activity.get('status') == 'running':
            raise RunConflict('Finish or positively reconcile affected activities before adoption')
    if store.unsaved_validator is None:
        raise RunConflict('Durable committed-save reconciliation is required before adoption')
    store.unsaved_validator(run)
    _archive(store, run)
    originals = store.archive.get(run['symbol'], run['id'])['files']
    for name in METHOD_FILES:
        canonical = originals.get(name)
        if not canonical or canonical['sha256'] != run['input_hashes'].get(name):
            raise ValueError('Retain every complete original canonical methodology file before adoption')
        check_file(store.archive, run, {k:canonical[k] for k in ('path','sha256','bytes')})
    pin = receipt(event.get('manifest'))
    record = _json(check_file(store.archive, run, pin))
    keys = {'version', 'run_id', 'base_version_id', 'input_hashes', 'from_version',
            'to_version', 'document', 'reason', 'revalidation_stages'}
    if (not isinstance(record, dict) or set(record) != keys or record['version'] != FEATURE
            or record['run_id'] != run['id'] or record['base_version_id'] != run['base_version_id']
            or type(record['base_version_id']) is not int
            or record['input_hashes'] != run['input_hashes']
            or record['from_version'] != VERSION or record['to_version'] != ASSET_VERSION
            or record['revalidation_stages'] != list(REVALIDATE)
            or not isinstance(record['reason'], str) or not record['reason'].strip()):
        raise ValueError('Complete adoption manifest must retain the exact run/Base/pins and revalidation plan')
    if not METHOD_FILES <= run['input_hashes'].keys():
        raise ValueError('All ten original canonical pins are required for v2 compatibility')
    document = receipt(record['document'])
    if check_file(store.archive, run, document) != policy_bytes():
        raise ValueError('Archive and independently read back the exact deployed v2 policy bytes')
    run['economic_contract'] = dict(version=FEATURE, contract_version=ASSET_VERSION,
        event_id=event['event_id'], revision=run['revision'] + 1, adopted_at=now,
        manifest=pin, document=document, input_hashes=copy.deepcopy(run['input_hashes']),
        revalidation_stages=list(REVALIDATE), reason=record['reason'])
    # Deliberately leave statuses, counters, approvals, holds and old contracts untouched.


def check_dependencies(run, dependencies):
    if any(pin not in dependencies for pin in required_dependencies(run)):
        raise ValueError('Include the exact economic-contract policy and adoption manifest in every new output contract')


def mark_contract(run, state):
    if run.get('economic_contract'):
        from review_runs import RunConflict
        if state.get('economic_contract_adoption_id') != run['economic_contract']['event_id']:
            raise RunConflict('Do not migrate a pre-adoption invocation; explicitly rebuild affected work')
        state['economic_contract_registered_id'] = run['economic_contract']['event_id']


def mark_invocation(run, state):
    if run.get('economic_contract'):
        state['economic_contract_adoption_id'] = run['economic_contract']['event_id']


def _documents(archive, run, stage):
    from review_runs import RunConflict
    state = run['stages'][stage]
    a = run['economic_contract']
    if (state.get('economic_contract_adoption_id') != a['event_id']
            or state.get('economic_contract_registered_id') != a['event_id']):
        raise RunConflict('Fresh post-adoption independent work required for ' + stage + '; old acceptance cannot transfer')
    contract = state.get('output_contract')
    if not contract or any(p not in contract['dependencies'] for p in required_dependencies(run)):
        raise RunConflict('Complete compatible output contract required for ' + stage)
    bundle = read_bundle(archive, run, stage, state.get('output_bundle', {}).get('manifest'))
    if run.get('supervisor_version') and stage in {'lead', 'variables_preflight'}:
        from review_recovery import stage_json_records
        return [_json(check_file(archive, run, pin)) for pin in stage_json_records(state, bundle['files'])]
    docs = []
    for pin in bundle['files']:
        if (pin['path'].lower() if run.get('supervisor_version') else pin['path']).endswith('.json'):
            docs.append(_json(check_file(archive, run, pin)))
    return docs


def _input(archive, run, stage):
    state = run['stages'][stage]
    for pin in state['output_contract']['dependencies']:
        if (pin['path'].lower() if run.get('supervisor_version') else pin['path']).endswith('.json'):
            data = _json(check_file(archive, run, pin))
            if canonical_hash(data) == state['input_hash']:
                return data
    raise ValueError('Complete compatible role input is missing: ' + stage)


def check_submission(run, payload, archive, *, context_only=False, journal_path=None):
    """Called under archive then operations writer lock, after exact-save replay."""
    from review_runs import RunConflict
    from review_continuation import check_host_certainty
    review = payload.get('economic_review')
    is_v2 = isinstance(review, dict) and review.get('version') == ASSET_VERSION
    adopted = bool(run and run.get('economic_contract'))
    if not is_v2 and not adopted:
        if run and run.get('supervisor_version') and journal_path is not None:
            from review_release_history import check_economics
            check_economics(archive, run, journal_path)
        return
    if not run or not adopted or payload.get('work_review_run_id') != run['id']:
        raise RunConflict('economic_review_v2 requires the exact recorded current Work-run adoption')
    if not is_v2 or payload.get('economic_contract_adoption') != marker(run):
        raise RunConflict('An adopted v2 review cannot silently downgrade or change its adoption marker')
    a = run['economic_contract']
    if (a['input_hashes'] != run['input_hashes'] or type(payload.get('base_version_id')) is not int
            or payload.get('base_version_id') != run['base_version_id']):
        raise RunConflict('Economic compatibility cannot change original pins or Base')
    from review_release_history import check_economics
    check_economics(archive, run, journal_path)

    check_host_certainty(run)
    if any(b['status'] in {'open', 'amendment_started'} for b in run.get('blockers', {}).values()):
        raise RunConflict('Unresolved factual, economic or infrastructure findings hold v2 submission')
    if payload.get('dry_run') is not True and not context_only and run.get('save_required') is False:
        raise RunConflict('Read-only review intent cannot authorize a valuation save')
    if review.get('methodology_hashes') is not None and review['methodology_hashes'] != {
            k: run['input_hashes'][k] for k in METHOD_FILES}:
        raise RunConflict('Economic review must retain all ten original methodology hashes')
    proof = payload.get('review_provenance', {})
    roles = dict(evidence='variable_evidence', challenger='variable_challenger', financial_impact='variable_impact')
    if (not isinstance(proof, dict) or not isinstance(proof.get('reviewers'), list)
            or any(not isinstance(r, dict) or not isinstance(r.get('role'), str)
                   or r['role'] not in roles for r in proof['reviewers'])):
        raise RunConflict('Complete compatible reviewer provenance required')
    if (not isinstance(proof.get('scenario_agents'), list)
            or not all(isinstance(a, dict) for a in proof['scenario_agents'])
            or not isinstance(payload.get('scenario_runs'), list)
            or len(payload['scenario_runs']) != 5 or len(proof['scenario_agents']) != 5
            or not isinstance(payload.get('key_variable_review_packet'), dict)):
        raise RunConflict('Complete five-author compatible scenario inputs required')
    for reviewer in proof.get('reviewers', []):
        stage = roles.get(reviewer.get('role'))
        if stage and (reviewer.get('run_id') != run['stages'][stage].get('agent_id')
                or reviewer.get('input_hash') != run['stages'][stage].get('input_hash')):
            raise RunConflict('Reviewer proof must match its actual current invocation')
    for stage in REVALIDATE:
        if stage == 'scenario_validation':
            if context_only:
                continue
            required = {'running', 'completed'} if payload.get('dry_run') is True else {'completed'}
        else:
            required = {'completed'}
        if run['stages'][stage]['status'] not in required:
            raise RunConflict('Complete the ordinary independent gate before v2 submission: ' + stage)
        # Final dry run is performed while this stage is running; its final bundle
        # will include that receipt and cannot exist before the request returns.
        if stage == 'scenario_validation' and run['stages'][stage]['status'] == 'running':
            state = run['stages'][stage]
            if (state.get('economic_contract_adoption_id') != a['event_id']
                    or state.get('economic_contract_registered_id') != a['event_id']):
                raise RunConflict('Fresh compatible final-validation invocation required')
            continue
        docs = _documents(archive, run, stage)
        if stage == 'lead' and run.get('fresh'):
            from review_proposal import verify_lead
            verify_lead(run, archive, payload)
            continue
        if stage == 'lead' and run.get('supervisor_version'):
            from review_proposal import lead_records
            docs = list(lead_records(docs, dict(key_variables=payload.get('key_variables'),
                                                removed_variables=payload.get('removed_variables', []))))
        if stage in roles.values():
            reviewer = next((r for r in proof.get('reviewers', []) if roles.get(r.get('role')) == stage), None)
            if reviewer is None or not any(canonical_hash(d) == canonical_hash(reviewer) for d in docs):
                raise RunConflict('Retain the complete original reviewer output without relabeling: ' + stage)
        if stage == 'lead' and not any(isinstance(d, dict)
                and d.get('final_set_hash') == proof.get('final_set_hash')
                and d.get('key_variables') == payload.get('key_variables')
                and d.get('removed_variables') == payload.get('removed_variables', []) for d in docs):
            raise RunConflict('Lead must preserve its exact finalized set and complete lineage')
        if stage == 'variables_preflight' and not any(isinstance(d, dict)
                and d.get('request') == payload.get('key_variable_review_packet')
                and isinstance(d.get('response'), dict)
                and d['response'].get('status') == 'ready_for_analyst_review' for d in docs):
            raise RunConflict('Preserve the exact ordinary key-variable preflight request and receipt')
        if stage == 'scenario_validation':
            def fingerprint(value):
                # Preserve the importer's representation-sensitive request identity.
                return json.dumps({k:v for k,v in value.items() if k != 'dry_run'},
                                  sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False)
            if not any(isinstance(d, dict) and d.get('dry_run') is True
                    and fingerprint(d) == fingerprint(payload) for d in docs):
                raise RunConflict('Save must retain the exact validated full request, changing only dry_run')
            if not any(isinstance(d, dict) and d.get('dry_run') is True
                    and isinstance(d.get('economic_review_receipt'), dict)
                    and d['economic_review_receipt'].get('status') == 'identities_validated_review_recorded'
                    and d['economic_review_receipt'].get('version') == ASSET_VERSION
                    and d['economic_review_receipt'].get('review_hash') == canonical_hash(review)
                    for d in docs):
                raise RunConflict('Matching successful final dry-run receipt required before saving')
        if stage.startswith('scenario_') and stage != 'scenario_validation':
            index = ord(stage[-1]) - ord('a')
            agents = proof.get('scenario_agents', [])
            if (index >= len(agents) or agents[index].get('run_id') != run['stages'][stage].get('agent_id')
                    or not any(canonical_hash(d) == canonical_hash(payload['scenario_runs'][index]) for d in docs)):
                raise RunConflict('Scenario response must be the actual compatible author original')
            common = _input(archive, run, stage)
            expected = dict(core_evidence_pack=payload.get('core_evidence_pack'),
                key_variables=payload.get('key_variables'), removed_variables=payload.get('removed_variables', []),
                base_case=payload.get('key_variable_review_packet', {}).get('base_case'),
                economic_contract_adoption=marker(run), asset_inventory=review.get('asset_inventory'))
            if run.get('fresh'):
                expected.pop('removed_variables')
                expected['fresh_review'] = payload.get('fresh_review')
            if not isinstance(common, dict) or any(common.get(k) != v for k, v in expected.items()):
                raise RunConflict('All scenario authors require the same full frozen v2 input')
            models = review.get('scenario_models')
            if not context_only and (not isinstance(models, list) or index >= len(models)
                    or not any(canonical_hash(d) == canonical_hash(models[index]) for d in docs)):
                raise RunConflict('Financial model must be the unchanged original scenario-author output')
