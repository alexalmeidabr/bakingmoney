"""Explicit operational continuation; never supplies analytical approval."""
import copy
from pathlib import Path
import re

from agentic_review_provenance import canonical_hash
from review_preparation import _json
from review_recovery import check_file, pins
from review_workflow import preserve_attempts, receipt

VERSION = 'review_continuation_v1'
MAX_AMENDMENTS = 2
MAX_EXECUTIONS = 44
CATEGORIES = {'infrastructure_interruption', 'missing_artifacts', 'stall',
              'analytical_validation', 'evidence_amendment', 'unsupported_contract', 'host_uncertain'}
ACTIONS = {'adopt_recovery_policy', 'classify_blocker', 'resolve_blocker', 'evidence_amendment',
           'recovery_dispatch', 'recovery_dispatch_receipt'}


def policy_document():
    return (Path(__file__).resolve().parent / 'docs' / 'review-continuation.md').read_bytes()


def _text(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 2000:
        raise ValueError('Nonempty explanation required (maximum 2000 characters)')
    return value


def _id(value):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,100}', value):
        raise ValueError('Portable explicit ID required')
    return value


def _evidence(archive, run, values, *, excluded_json=None):
    result = pins(values)
    if run.get('supervisor_version') and excluded_json is None:
        from work_supervisor import check_record
        check_record(archive, run, result, 'blocker evidence')
        return result
    for pin in result:
        raw = check_file(archive, run, pin)
        if excluded_json is not None:
            from work_supervisor import check_source_bytes
            check_source_bytes(run, pin, raw, excluded_json)
    return result


def _archive(store, run):
    if not store.archive: raise ValueError('Managed archive required')
    archive = store.archive.get(run['symbol'], run['id'])
    if run.get('supervisor_version'):
        from review_recovery import check_archive_identity
        check_archive_identity(run, archive)
        return
    if (archive['symbol'] != run['symbol'] or archive['run_id'] != run['id']
            or archive['base_version_id'] != run['base_version_id']
            or any(run['input_hashes'].get(k) != v for k,v in archive['methodology_hashes'].items())):
        raise ValueError('Original managed archive identity and pins required')


def _policy(run):
    policy = run.get('continuation')
    if not policy or policy['policy_version'] != VERSION:
        raise ValueError('Explicit operational policy adoption required before continuation')
    if policy['input_hashes'] != run['input_hashes']:
        raise ValueError('Policy cannot silently migrate global pins')
    return policy


def _used(state):
    return state.get('execution_attempts', state.get('attempt', 0))


def check_budget(run, stage):
    from review_reservations import AUTHOR_STAGES
    from review_runs import RunConflict
    policy = run.get('continuation')
    baseline = 0
    if policy:
        _policy(run)
        amendments = policy['amendments']
        if amendments: baseline = amendments[-1]['execution_baselines'].get(stage, 0)
        if stage in AUTHOR_STAGES and sum(_used(run['stages'][s]) for s in AUTHOR_STAGES) >= MAX_EXECUTIONS:
            raise RunConflict('Run author execution budget exhausted; explicit escalation required')
    if _used(run['stages'][stage]) - baseline >= 2:
        raise RunConflict('Two-analytical-execution budget exhausted for current evidence revision')


def descendants(stage, stages):
    result = {stage}
    while True:
        updated = result | {s for s,deps in stages.items() if result.intersection(deps)}
        if updated == result: return result
        result = updated


def check_gate(run, stage, stages):
    from review_runs import RunConflict
    for blocker in run.get('blockers', {}).values():
        from review_correction import current
        correction = current(run)
        if (correction and blocker['id'] in (correction['blocker_id'], correction.get('linked_blocker_id'))
                and correction['status'] == 'verifying' and stage == 'evidence_verifier'):
            continue
        barrier = 'lead' if blocker['status'] == 'amendment_started' else blocker['stage']
        if blocker['status'] in {'open', 'amendment_started'} and stage in descendants(barrier, stages):
            raise RunConflict('Resolve material blocker before proceeding: ' + blocker['id'])


def required_dependencies(run):
    from review_correction import dependencies
    correction_refs = dependencies(run)
    amendments = run.get('continuation', {}).get('amendments', [])
    if not amendments: return correction_refs
    a = amendments[-1]
    refs = [*correction_refs, a['manifest'], a['prior_pack'], a['proposed_pack']]
    refs.extend(pin for change in a['changes'] for pin in change['sources'])
    return list({pin['path']: pin for pin in refs}.values())


def amendment_blockers(run, event):
    # Keep the original single-blocker wire form. A group must be explicit and
    # unambiguous so adding findings cannot silently consume extra allowances.
    if ('blocker_id' in event) == ('blocker_ids' in event):
        raise ValueError('Specify exactly one of blocker_id or blocker_ids')
    ids = [event['blocker_id']] if 'blocker_id' in event else event['blocker_ids']
    if not isinstance(ids, list) or not 1 <= len(ids) <= 500:
        raise ValueError('A nonempty bounded blocker ID list is required')
    ids = [_id(id) for id in ids]
    if len(set(ids)) != len(ids):
        raise ValueError('Duplicate amendment blocker ID')
    blockers = [run.get('blockers', {}).get(id) for id in ids]
    if any(not b or b['category'] != 'evidence_amendment' or b['status'] != 'open' for b in blockers):
        raise ValueError('Every covered blocker must be an open evidence-amendment finding')
    return ids, blockers


def _amendment(store, run, event, now, stages):
    from evidence_provenance import pack_claims
    from review_runs import RunConflict
    from review_reservations import AUTHOR_STAGES
    policy = _policy(run)
    if len(policy['amendments']) >= MAX_AMENDMENTS:
        raise RunConflict('Evidence amendment budget exhausted; explicit escalation required')
    blocker_ids, blockers = amendment_blockers(run, event)
    check_host_certainty(run)
    if run['stages']['save'].get('status') == 'completed':
        raise RunConflict('A saved run cannot be amended through operational continuation')
    if store.unsaved_validator is None:
        raise RunConflict('Durable saved-result verification is unavailable; evidence amendment remains held')
    store.unsaved_validator(run)
    if event.get('worker_stopped') is not True:
        raise RunConflict('Confirm affected hosts stopped before evidence amendment')
    for state in run['stages'].values():
        if state.get('reservation', {}).get('phase') == 'reserved':
            raise RunConflict('Reconcile waiting reservations before amendment')
    pin = receipt(event.get('manifest'))
    record = _json(check_file(store.archive, run, pin))
    keys = {'version', 'run_id', 'base_version_id', 'input_hashes', 'prior_pack', 'proposed_pack', 'changes'}
    if (not isinstance(record, dict) or not keys <= set(record)
            or set(record) - keys - {'blocker_ids', 'supersedes_correction'}
            or record['version'] != 'review_evidence_amendment_v1'
            or (run.get('supervisor_version') and type(record['base_version_id']) is not int)
            or any(record[k] != run[k] for k in ('base_version_id', 'input_hashes')) or record['run_id'] != run['id']):
        raise ValueError('Complete amendment manifest bound to original run and pins required')
    if ('blocker_ids' in event and 'blocker_ids' not in record) or (
            'blocker_ids' in record and record['blocker_ids'] != blocker_ids):
        raise ValueError('Archive the exact covered blocker ID list in the amendment manifest')
    from review_correction import amendment_supersession
    supersession = amendment_supersession(run, record, blocker_ids)
    if supersession:
        from review_correction import verify_recovery_validators_stopped
        stops = event.get('host_stops', {})
        if not isinstance(stops, dict):
            raise ValueError('Exact recovery-validator stop receipt map required')
        verify_recovery_validators_stopped(store, run, stages, stops)
    prior = _json(check_file(store.archive, run, record['prior_pack']))
    proposed = _json(check_file(store.archive, run, record['proposed_pack']))
    if (not isinstance(prior, dict) or not isinstance(proposed, dict)
            or prior.get('symbol') != run['symbol'] or proposed.get('symbol') != run['symbol']
            or prior.get('as_of') != proposed.get('as_of')):
        raise ValueError('Amendment cannot change company or research date')
    verifier = run['stages']['evidence_verifier']
    anchored = False
    for dep in verifier.get('output_contract', {}).get('dependencies', []):
        raw = check_file(store.archive, run, dep)
        if dep['path'].lower().endswith('.json'):
            data = _json(raw)
            if (isinstance(data, dict) and canonical_hash(data) == verifier.get('input_hash')
                    and canonical_hash(data.get('core_evidence_pack')) == canonical_hash(prior)):
                anchored = True
    if not anchored:
        raise ValueError('Prior pack must match current verifier archived input; historical or unrelated packs cannot refill budgets')
    if run.get('supervisor_version'):
        # pack_claims indexes arbitrary arrays. Only fields in the submission
        # schema may establish a factual change and renew the stage allowance.
        from evidence_provenance import validate_supervised_pack
        validate_supervised_pack(proposed, run['symbol'])
    old, new = pack_claims(prior), pack_claims(proposed)
    changed = {p for p in old.keys() | new.keys() if old.get(p) != new.get(p)}
    if run.get('supervisor_version') and changed:
        # Reordering or repeating a claim in its section changes the ledger
        # positions but supplies no new fact to justify another execution.
        def facts(claims):
            return {(re.sub(r'/[0-9]+$', '', path), tuple(text.split())) for path, text in claims.items()}
        if facts(old) == facts(new):
            raise ValueError('Whitespace, ordering or duplication alone cannot establish a factual claim change')
    changes = record['changes']
    if (not changed or not isinstance(changes, list) or not changes or len(changes) > 500
            or any(not isinstance(c, dict) or set(c) != {'path','prior','new','reason','sources'} for c in changes)
            or len({c['path'] for c in changes}) != len(changes) or {c['path'] for c in changes} != changed):
        raise ValueError('Actual changed factual claims required; hash-only changes cannot grant an allowance')
    excluded_json = None
    if run.get('supervisor_version'):
        from work_supervisor import prior_evidence_inputs
        excluded_json = prior_evidence_inputs(store.archive, run)
        excluded_json.update((verifier['input_hash'], canonical_hash(prior), canonical_hash(proposed)))
    for change in changes:
        p = change['path']
        if change['prior'] != old.get(p) or change['new'] != new.get(p):
            raise ValueError('Amendment claim text differs from archived packs')
        _text(change['reason'])
        _evidence(store.archive, run, change['sources'], excluded_json=excluded_json)
    if sum(_used(run['stages'][s]) for s in AUTHOR_STAGES) >= MAX_EXECUTIONS:
        raise RunConflict('Run author execution budget exhausted')
    if run.get('supervisor_version'):
        # Retiring this generation grants a new per-stage allowance. Verify the
        # existing receipts while their original bindings are still current.
        from review_proposal import verify_archive_originals
        check_file(store.archive, run, policy['document'])
        verify_archive_originals(run, store.archive, store=store)
    baselines = {s: _used(state) for s,state in run['stages'].items()}
    preserve_attempts(run, stages, now)
    for name,state in list(run['stages'].items()):
        run['stages'][name] = dict(status='pending', attempt=state['attempt'], execution_attempts=_used(state))
    amendment = dict(id=event['event_id'], at=now, reason=_text(event.get('reason')),
                     manifest=pin, prior_pack=receipt(record['prior_pack']), proposed_pack=receipt(record['proposed_pack']),
                     blocker_ids=copy.deepcopy(blocker_ids), execution_baselines=baselines, changes=copy.deepcopy(changes))
    from review_correction import current
    correction = current(run)
    if supersession:
        linked = correction.get('linked_blocker_id')
        if linked and run['blockers'][linked]['status'] == 'open':
            # Carry the original objection even when the automatic finding was
            # already accepted but its linked objection still awaits disposition.
            supersession['linked_blocker_id'] = linked
            blockers.append(run['blockers'][linked])
        amendment['correction_supersession'] = copy.deepcopy(supersession)
    policy['amendments'].append(amendment)
    if supersession:
        correction.update(status='superseded', supersession=dict(supersession,
            amendment_id=event['event_id'], at=now, manifest=pin))
        if supersession['prior_status'] == 'held':
            # The finding remains unresolved until the full fresh independent
            # preflight. This is a generation handoff, not analytical approval.
            run['blockers'][correction['blocker_id']].update(status='amendment_started',
                amendment_id=event['event_id'], updated_at=now)
    for blocker in blockers:
        blocker.update(status='amendment_started', amendment_id=event['event_id'], updated_at=now)
    # It holds its original stage (usually lead) until explicit disposition after
    # the fresh evidence preflight. Evidence predecessors can run normally.
    run['status'] = 'running'


def transition(store, run, event, now, stages):
    from review_runs import RunConflict
    _id(event.get('event_id'))
    _archive(store, run)
    action = event['action']
    if action == 'adopt_recovery_policy':
        if event.get('policy_version') != VERSION: raise ValueError('Unsupported continuation policy')
        _text(event.get('reason'))
        doc = receipt(event.get('document'))
        raw = check_file(store.archive, run, doc)
        if raw != policy_document(): raise ValueError('Archive exact supported operational policy bytes before adoption')
        if run.get('continuation'):
            if run['continuation']['document'] != doc: raise RunConflict('Policy adoption is immutable')
            return
        run['continuation'] = dict(policy_version=VERSION, document=doc, adopted_at=now,
            reason=event['reason'], input_hashes=copy.deepcopy(run['input_hashes']), amendments=[])
        return
    policy = _policy(run)
    if action in {'recovery_dispatch', 'recovery_dispatch_receipt'}:
        _dispatch(store, run, event, now, stages)
        return
    if action == 'classify_blocker':
        stage = event.get('stage'); state = run['stages'].get(stage, {})
        if (not state.get('lease_id') or state['lease_id'] != event.get('lease_id')
                or state['status'] not in {'running', 'blocked', 'failed'}):
            raise RunConflict('Current blocked/running invocation and exact lease required')
        b = event.get('blocker')
        keys = {'id','category','owner','reason','remediation','completion_criteria','evidence'}
        if not isinstance(b, dict) or set(b) != keys or b['category'] not in CATEGORIES:
            raise ValueError('Complete typed blocker and resolution plan required')
        _id(b['id'])
        for k in ('owner', 'reason', 'remediation', 'completion_criteria'): _text(b[k])
        evidence = _evidence(store.archive, run, b['evidence'])
        if b['id'] in run.get('blockers', {}): raise RunConflict('Blocker records are immutable; resolve explicitly')
        run.setdefault('blockers', {})[b['id']] = dict(copy.deepcopy(b), evidence=evidence,
            stage=stage, lease_id=state['lease_id'], status='open', created_at=now)
        from review_recovery import FAILURES, record_failure
        prior = state.get('failure', {})
        if (run.get('supervisor_version') and stage == 'readback' and b['category'] == 'analytical_validation'
                and prior.get('kind') == b['category'] and not prior.get('blocker_id')
                and prior['reason'] != b['reason']):
            raise RunConflict('Classify the existing analytical finding before adding another')
        if b['category'] in FAILURES and (state.get('failure', {}).get('kind') != 'analytical_validation'
                                          or b['category'] == 'analytical_validation'):
            record_failure(state, dict(failure_kind=b['category'], message=b['reason']), now, run)
            if run.get('supervisor_version') and stage == 'readback' and b['category'] == 'analytical_validation':
                state['failure']['blocker_id'] = b['id']
                from review_workflow import dependent_activities
                for activity in dependent_activities(run, {stage}):
                    failure = activity.get('failure', {})
                    if failure.get('kind') == b['category'] and failure['reason'] == b['reason']:
                        failure['blocker_id'] = b['id']
        state.update(status='blocked', finished_at=now, message=b['reason'])
        return
    if action == 'resolve_blocker':
        blocker = run.get('blockers', {}).get(event.get('blocker_id'))
        if not blocker or blocker['status'] not in {'open','amendment_started','recovery_started'}:
            raise ValueError('Open blocker required')
        if blocker['status'] == 'recovery_started':
            check_host_certainty(run, {blocker['stage']})
        from review_correction import current
        correction = current(run)
        if correction and blocker['id'] == correction['blocker_id'] and correction['status'] != 'superseded':
            raise RunConflict('Only independent correction assessment can resolve this finding')
        if correction and blocker['id'] == correction.get('linked_blocker_id'):
            if correction['status'] != 'superseded' and (
                    correction['status'] != 'accepted' or not isinstance(event.get('evidence'), list)
                    or correction['assessment'] not in event['evidence']):
                raise RunConflict('Require the accepted independent assessment to resolve the linked finding')
        amendment_required = blocker['category'] == 'evidence_amendment' or blocker['status'] == 'amendment_started'
        if amendment_required:
            if blocker['status'] != 'amendment_started' or run['stages']['evidence_preflight']['status'] != 'completed':
                raise RunConflict('Complete fresh independent evidence review/preflight before resolving amendment')
            amendment = next((a for a in policy['amendments'] if a['id'] == blocker.get('amendment_id')), None)
            covered = set(amendment.get('blocker_ids', [])) if amendment else set()
            if amendment and amendment.get('correction_supersession'):
                supersession = amendment['correction_supersession']
                covered.add(supersession['blocker_id'])
                if 'linked_blocker_id' in supersession:
                    covered.add(supersession['linked_blocker_id'])
            if not amendment or ('blocker_ids' in amendment and blocker['id'] not in covered):
                raise RunConflict('The finding must be explicitly bound to its recorded amendment')
            if run.get('supervisor_version'):
                from review_proposal import verify_amendment_preflight
                verify_amendment_preflight(run, store.archive)
        if run.get('supervisor_version'):
            # Resolution cannot substitute new proof for a lost original.
            for pin in blocker['evidence']:
                check_file(store.archive, run, pin)
        resolution = dict(reason=_text(event.get('reason')),
                          evidence=_evidence(store.archive, run, event.get('evidence')))
        if amendment_required:
            resolution.update(amendment_id=amendment['id'], evidence_revision=policy['amendments'][-1]['id'],
                evidence_preflight={k: copy.deepcopy(run['stages']['evidence_preflight'][k])
                                    for k in ('lease_id', 'input_hash', 'artifacts')
                                    if k in run['stages']['evidence_preflight']})
        blocker.update(status='resolved', resolved_at=now, resolution=resolution)
        return
    if action == 'evidence_amendment':
        _amendment(store, run, event, now, stages)
        return
    raise ValueError('Unknown continuation action')


def summary(run):
    policy = run.get('continuation')
    return dict(version=VERSION, adopted=bool(policy),
        amendments_used=len(policy['amendments']) if policy else 0, max_amendments=MAX_AMENDMENTS,
        blockers={id: {k: copy.deepcopy(b[k]) for k in ('id','category','stage','status','owner','reason',
                  'remediation','completion_criteria') if k in b} for id,b in run.get('blockers', {}).items()},
        scope='Operational resolution plan only; no analytical approval or automatic host availability')


def check_recovery_gate(run, stage, stages, *, activity_id=None):
    from review_runs import RunConflict
    from review_correction import current
    cycle = current(run)
    verifier = run.get('stages', {}).get('evidence_verifier', {})
    # The original finding requires this fresh verifier. Recovering its own
    # sealed assessment does not resolve that finding or release downstream work.
    verifying = (run.get('supervisor_version') and not activity_id and stage == 'evidence_verifier'
                 and cycle and cycle['status'] == 'verifying' and verifier.get('output_bundle')
                 and verifier.get('reservation', {}).get('activation')
                 and verifier['lease_id'] != cycle['original_binding']['lease_id']
                 and verifier['input_hash'] == cycle['new_input_hash'])
    for blocker in run.get('blockers', {}).values():
        if blocker['status'] not in {'open', 'amendment_started'}: continue
        barrier = 'lead' if blocker['status'] == 'amendment_started' else blocker['stage']
        if stage not in descendants(barrier, stages): continue
        if (verifying and blocker['id'] in (cycle['blocker_id'], cycle.get('linked_blocker_id'))
                and blocker['status'] == 'open'
                and blocker['stage'] == stage and blocker['category'] == 'analytical_validation'
                and blocker['lease_id'] == cycle['original_binding']['lease_id']):
            continue
        if (blocker['stage'] == stage and blocker['lease_id'] == run['stages'][stage].get('lease_id')
                and blocker['category'] in {'infrastructure_interruption','missing_artifacts','stall'}):
            continue
        raise RunConflict('Material blocker prevents automatic recovery: ' + blocker['id'])


def dispatch_identity(identity):
    return 'recovery-' + canonical_hash(identity)


def host_record_matches(run, record, identity):
    if not isinstance(record, dict) or record.get('receipt_source') != 'host_controller':
        return False
    event_id = record.get('host_event_id')
    if run.get('supervisor_version'):
        from review_recovery import same_binding
        return (isinstance(event_id, str) and bool(event_id.strip())
                and same_binding(record.get('binding'), identity))
    return bool(event_id) and record.get('binding') == identity


def host_stop(record, identity, run):
    if (not host_record_matches(run, record, identity)
            or record.get('host_agent_id') != identity['agent_id'] or record.get('state') != 'stopped'):
        raise ValueError('Genuine exact-invocation terminal host receipt required; uncertain hosts remain held')
    from subscription_evidence import check_terminal
    check_terminal(run, identity, record)


def _dispatch(store, run, event, now, stages):
    from review_recovery import binding, record_output
    from review_runs import RunConflict
    stage = event.get('stage')
    if stage not in stages: raise ValueError('Exact current stage required')
    identity = binding(run, stage)
    if event.get('lease_id') != identity['lease_id']: raise RunConflict('Exact current lease required')
    dispatch_id = dispatch_identity(identity)
    if event.get('dispatch_id') != dispatch_id: raise ValueError('Stable bound recovery dispatch ID required')
    existing = run.get('recovery_dispatches', {}).get(dispatch_id)
    if event['action'] == 'recovery_dispatch':
        check_recovery_gate(run, stage, stages)
        claimant_id = _id(event.get('claimant_id'))
        if existing: raise RunConflict('Dispatch already committed; reconcile host acknowledgement, never resend')
        pin = receipt(event.get('host_receipt'))
        host_stop(_json(check_file(store.archive, run, pin)), identity, run)
        # Same exact output recovery gate; no retry budget, analytical completion,
        # replacement author or assumption changes are introduced here.
        record_output(store.archive, run, dict(action='recover_output', stage=stage,
            lease_id=identity['lease_id'], worker_stopped=True, reason=_text(event.get('reason'))), now)
        run.setdefault('recovery_dispatches', {})[dispatch_id] = dict(id=dispatch_id, state='committed',
            binding=identity, host_receipt=pin, claimant_id=claimant_id, committed_at=now)
        mark_recovery_started(run, stage, dispatch_id)
        return
    if not existing or existing['state'] != 'committed':
        raise RunConflict('Only an unresolved dispatch commitment can receive a host acknowledgement')
    # Acknowledging a delivery is metadata reconciliation, not permission to
    # resume analysis. Keep accepting the exact controller receipt if validation
    # has since raised a finding; otherwise that finding and the unresolved
    # commitment can block each other's only supported continuation paths.
    pin = receipt(event.get('host_receipt'))
    record = _json(check_file(store.archive, run, pin))
    if (not host_record_matches(run, record, identity) or record.get('dispatch_id') != dispatch_id
            or record.get('status') not in {'accepted','rejected'}
            or not isinstance(record.get('validator_host_id'),str) or not record['validator_host_id'].strip()):
        raise ValueError('Exact dispatched validation host acknowledgement required')
    if run.get('fresh') and record['status'] == 'accepted' and record['validator_host_id'] != existing['claimant_id']:
        raise RunConflict('Reconcile the exact isolated recovery validator before accepting delivery')
    existing.update(state=record['status'], acknowledgement=pin, acknowledged_at=now,
                    validator_host_id=record['validator_host_id'])


def check_host_certainty(run, affected=None, *, allow_research=False):
    from review_runs import RunConflict
    from review_correction import check_dispatch_certainty
    check_dispatch_certainty(run)
    if not allow_research and any(key not in run.get('research_terminals', {})
                                  for key in run.get('research_claims', {})):
        raise RunConflict('Reconcile the committed research coordinator before retiring work')
    for dispatch in run.get('recovery_dispatches', {}).values():
        if dispatch['state'] == 'committed' and (affected is None or dispatch['binding']['stage'] in affected):
            raise RunConflict('Reconcile committed host dispatch before retiring its binding')
    for blocker in run.get('blockers', {}).values():
        if blocker['status'] == 'open' and blocker['category'] == 'host_uncertain' and (affected is None or blocker['stage'] in affected):
            raise RunConflict('Resolve explicit host uncertainty before retiring its binding')


def mark_recovery_started(run, stage, dispatch_id=None):
    for blocker in run.get('blockers', {}).values():
        if (blocker['status'] == 'open' and blocker['stage'] == stage
                and blocker['lease_id'] == run['stages'][stage]['lease_id']
                and blocker['category'] in {'infrastructure_interruption','missing_artifacts','stall'}):
            blocker.update(status='recovery_started', dispatch_id=dispatch_id)
