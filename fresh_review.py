"""Admission and immutable milestones for opt-in isolated full Work reviews."""
from datetime import datetime
import hashlib
from pathlib import Path

from agentic_review_provenance import canonical_hash
from review_preparation import _json
from review_recovery import check_file, check_archive_identity, receipt, same_binding
from review_runs import RunConflict

VERSION = 'fresh_review_v1'
POLICY = 'fresh-review.md'
ACTIONS = {'adopt_fresh_review', 'fresh_discovery', 'fresh_candidates', 'fresh_aggregate',
           'fresh_seal', 'fresh_lineage', 'fresh_omission'}


def require(condition, reason):
    if not condition:
        raise RunConflict(reason)


def explanation(value):
    return isinstance(value, str) and len(value.strip()) >= 12


def metadata(*, root=None):
    data = ((Path(__file__).parent if root is None else Path(root)) / 'docs' / POLICY).read_bytes()
    return dict(version=VERSION, path=POLICY, sha256=hashlib.sha256(data).hexdigest(),
                bytes=len(data), contracts=['isolation', 'candidates', 'preflight', 'provenance',
                                            'scenarios', 'economic_context', 'seal', 'lineage', 'approval'])


def baseline(store, run):
    require(store.targeted_baseline and store.unsaved_validator and store.archive, 'Live administrative snapshot required')
    store.unsaved_validator(run)
    return store.targeted_baseline(run['symbol'], run['base_version_id'], fresh=True)


def admit(store, run, spec, *, replacement=False):
    require(isinstance(spec, dict) and set(spec) == {'version', 'cutoff', 'policy_sha256', 'administrator_id'}
            and isinstance(spec['administrator_id'], str) and spec['administrator_id']
            and spec['administrator_id'] == spec['administrator_id'].strip()
            and run.get('full_intent') and run.get('supervisor_version')
            and (replacement or not run.get('parent_run_id')) and run['review_kind'] == 'full'
            and spec['version'] == VERSION and spec['policy_sha256'] == metadata()['sha256']
            and isinstance(spec['cutoff'], str) and 'T' in spec['cutoff']
            and datetime.fromisoformat(spec['cutoff'].replace('Z', '+00:00')).tzinfo is not None,
            'Require a separately authorized supervised fresh full review, supported policy and dated cutoff')
    digest = baseline(store, run)['sha256']
    run.update(fresh=spec, fresh_baseline_hash=digest, fresh_contexts={},
               fresh_id=canonical_hash(dict(spec=spec, methods=run['input_hashes'], symbol=run['symbol'],
                   base=run['base_version_id'], baseline=digest, run_id=run['id'],
                   authorization=run['full_intent'], save_required=run['save_required'])))


def marker(run):
    return dict(version=VERSION, fresh_id=run['fresh_id'])


def current(store, run):
    snapshot = baseline(store, run)
    require(snapshot['sha256'] == run['fresh_baseline_hash'], 'Saved case or settings changed. Hold fresh work')
    check_archive_identity(run, store.archive.get(run['symbol'], run['id']))
    if run.get('fresh_policy'):
        check_file(store.archive, run, run['fresh_policy'])
    return snapshot


def originals(run):
    if run.get('fresh_policy'):
        yield run['fresh_policy']
    for entry in run['fresh_contexts'].values():
        yield entry['input']
    for prior in run.get('fresh_discovery_history', []):
        yield from prior['candidates']['artifacts']
    for key in ('fresh_candidates', 'fresh_aggregate', 'fresh_seal', 'fresh_lineage', 'fresh_omission'):
        yield from run.get(key, {}).get('artifacts', [])


def retire_discovery(run, event, now):
    """Only an admitted factual amendment/correction can replace the discovery input."""
    if not run.get('fresh_discovery'):
        return
    require(run.get('fresh_candidates'), 'Reconcile the outstanding discovery before replacing evidence')
    run.setdefault('fresh_discovery_history', []).append(dict(
        agent_id=run.pop('fresh_discovery'), candidates=run.pop('fresh_candidates'),
        retired_at=now, event_id=event['event_id'], action=event['action']))


def hold(run):
    if not run.get('fresh_policy'):
        return 'Adopt the exact isolated full review policy first'
    if run.get('fresh_omission'):
        return 'Late omission requires governed correction and affected independent revalidation'
    if run.get('fresh_candidates') and any(
            not a.get('historical') and a.get('failure', {}).get('kind') == 'analytical_validation'
            for a in run.get('activities', {}).values()):
        return 'Resolve the linked analytical objection before proceeding'
    return run.get('fresh_error')


def status(run):
    return dict(version=VERSION, fresh_id=run['fresh_id'], next_step=step(run), hold=hold(run),
                sealed=bool(run.get('fresh_seal')), reconciled=bool(run.get('fresh_lineage')))


def step(run):
    if hold(run):
        return hold(run)
    if run['stages']['evidence_preflight']['status'] == 'completed' and not run.get('fresh_candidates'):
        return 'Verify and freeze the fresh driver candidates'
    if run['stages']['scenario_validation']['status'] == 'running':
        for name, message in [('fresh_aggregate', 'Verify the actual five-author aggregate'),
                              ('fresh_seal', 'Seal the independent audit and lead adjudication'),
                              ('fresh_lineage', 'Reconcile the sealed set with the saved analysis')]:
            if not run.get(name):
                return message


def record(archive, run, pin):
    value = _json(check_file(archive, run, pin))
    require(isinstance(value, dict), 'Expected one archived JSON object')
    return value


def require_clear(run):
    from work_supervisor import global_hold, check_activities
    reason = global_hold(run)
    require(not reason, reason)
    check_activities(run)
    require(not any(b['status'] in {'open', 'amendment_started', 'recovery_started'}
                    for b in run.get('blockers', {}).values()), 'Resolve open findings first')


def guard(store, run, event):
    """Cover external events, including direct activities, local approval and recovery."""
    from fresh_inputs import register, check_input, check_lead, unused_context
    from work_supervisor import AUTHOR_STAGES
    action, stage = event.get('action'), event.get('stage')
    if action == 'recover_legacy_output':
        raise RunConflict('Fresh reviews require the original isolated package')
    if action in ('cancel', 'measurement', 'block', 'fail', 'recovery_dispatch_receipt',
                  'correction_dispatch_receipt', 'observe_terminal', 'reconcile_save', 'reconcile_readback'):
        return
    if action in ('complete', 'retry', 'output_contract', 'recover_output') and stage in ('save', 'readback'):
        return
    if stage == 'readback' and action == 'start':
        return
    if action == 'adopt_fresh_review':
        return
    if action == 'adopt_economic_contract' and run.get('fresh_discovery'):
        raise RunConflict('Pin the economic contract before forming fresh candidates')
    if action in ('retry', 'invalidate', 'evidence_amendment', 'adopt_economic_contract', 'correction_candidate'):
        require(not run.get('fresh_seal'), 'Never reopen sealed analytical contexts after comparison')
        require(not run.get('fresh_aggregate'), 'Preserve the audited inputs. Govern affected revalidation separately')
    if action == 'adopt_evidence_correction':
        require(run.get('evidence_correction') or unused_context(run, event.get('coordinator_id')),
                'Keep the evidence correction coordinator separate from administration and analysts')
    if action == 'correction_dispatch':
        from fresh_inputs import isolation
        assignment = record(store.archive, run, receipt(event.get('assignment')))
        coordinator = run.get('evidence_correction', {}).get('coordinator_id')
        require(coordinator and not run.get('fresh_seal') and same_binding(event.get('isolation'),
                isolation(run, 'correction_coordinator', coordinator, canonical_hash(assignment))),
                'An isolated correction coordinator must confirm the complete assignment')
    if action == 'recovery_dispatch':
        from fresh_inputs import isolation
        state = run['stages'].get(stage, {})
        claimant = event.get('claimant_id')
        require(unused_context(run, claimant) and same_binding(event.get('isolation'),
                isolation(run, 'recovery_validator', claimant, state.get('input_hash'))),
                'Recovery validation requires a separately isolated context')
    if action in ('prepare_assignment', 'start', 'activate', 'output_contract', 'recover_output',
                  'recovery_dispatch', 'correction_dispatch', 'reconcile_validation', 'decide_proposal', 'complete'):
        require(not hold(run), hold(run))
        snapshot = current(store, run)
        if action == 'prepare_assignment':
            require(isinstance(stage, str) and stage in AUTHOR_STAGES, 'Use an isolated author stage')
            register(store, run, event, stage, event.get('agent_id'), event.get('role_input'), snapshot)
        elif action == 'start' and stage == 'lead':
            require(run['stages']['variables_preflight']['status'] == 'pending' and all(
                run['stages'][s]['status'] == 'completed' for s in ('variable_evidence', 'variable_challenger', 'variable_impact')),
                'Require all three variable reviews before lead dispatch')
            check_lead(store, run, event)
            register(store, run, event, stage, event.get('agent_id'), event.get('role_input'), snapshot,
                     digest=event.get('input_hash'))
        elif action == 'start':
            require(isinstance(event.get('agent_id'), str)
                    and event['agent_id'].strip() not in run['fresh_contexts'],
                    'Keep administrative stages separate from isolated analytical contexts')
        elif action == 'complete' and stage == 'variables_preflight':
            from fresh_inputs import preflight_record
            preflight_record(run, store.archive, event.get('artifacts'), snapshot=snapshot)
        elif action == 'complete' and stage == 'lead':
            require(run['stages']['lead'].get('output_bundle'), 'Archive the original isolated lead bundle first')
        elif action in ('activate', 'recovery_dispatch', 'recover_output') and stage in AUTHOR_STAGES:
            state = run['stages'][stage]
            require(state.get('package', {}).get('input'), 'No isolated reservation available')
            check_input(run, state, record(store.archive, run, state['package']['input']), snapshot)
    if action == 'activity' and isinstance(event.get('activity'), dict):
        body = event['activity']
        old = run.get('activities', {}).get(body.get('id'))
        if old and old.get('phase') == 'economic_challenge' and body.get('status') == 'completed':
            require(old.get('output_bundle'), 'Read back the original audit bundle before completion')
        if not old and body.get('kind') == 'agent':
            require(not hold(run), hold(run))
            from fresh_inputs import screen
            snapshot = current(store, run)
            screen([body.get(k) for k in ('label', 'message', 'task')], snapshot)
            # Activity links are also transfers. They cannot broaden the sealed role package.
            require(isinstance(body.get('stage'), str), 'Bind analytical activities to their assigned stage')
            allowed = run['stages'].get(body['stage'], {}).get('output_contract', {}).get('dependencies', [])
            if body.get('phase') == 'economic_challenge':
                allowed = [receipt(event['role_input'])] if event.get('role_input') else []
            require(isinstance(body.get('inputs', []), list) and all(
                    isinstance(link, dict) and isinstance(link.get('artifacts'), list)
                    and all(pin in allowed for pin in link['artifacts']) for link in body.get('inputs', [])),
                    'Unapproved handoff to an isolated analytical activity')
            if body.get('phase') == 'economic_challenge':
                require_clear(run)
                aggregate = run.get('fresh_aggregate', {})
                validation = run['stages']['scenario_validation']
                require(body.get('stage') == 'scenario_validation' and body.get('status') == 'running'
                        and validation['status'] == 'running' and aggregate and not run.get('fresh_seal')
                        and validation['lease_id'] == aggregate['lease_id']
                        and body.get('input_hash') == aggregate['audit_hash']
                        and not any(a.get('phase') == 'economic_challenge' and a.get('kind') == 'agent'
                                    and not a.get('historical') for a in run.get('activities', {}).values()),
                        'One independent audit requires the verified aggregate first')
                for pin in aggregate['artifacts']:
                    check_file(store.archive, run, pin)
                register(store, run, event, 'economic_challenger', body.get('agent_id'),
                         event.get('role_input'), snapshot, digest=aggregate['audit_hash'])
            else:
                role = body.get('stage')
                require(role in AUTHOR_STAGES and body.get('agent_id') == run['stages'][role].get('agent_id')
                        and body.get('input_hash') == run['stages'][role].get('input_hash')
                        and body.get('agent_id') in run['fresh_contexts'],
                        'Unregistered analytical activity outside the isolated assignment')
        phase = (old or {}).get('phase', body.get('phase'))
        if phase == 'final_dry_run' and body.get('status') in ('running', 'completed'):
            require(run.get('fresh_lineage') and not hold(run), 'Complete lineage before final dry run')


def transition(store, run, event, now):
    from fresh_inputs import register, candidates
    from fresh_validation import aggregate, seal, lineage
    from review_continuation import check_host_certainty
    require(run.get('fresh'), 'Require fresh_review_v1 admission at creation')
    action = event['action']
    snapshot = current(store, run)
    if action == 'adopt_fresh_review':
        check_host_certainty(run)
        pin = receipt(event.get('document'))
        info = metadata()
        require(not run.get('fresh_policy') and event.get('version') == VERSION
                and pin == {k: info[k] for k in ('path', 'bytes', 'sha256')}
                and event.get('readback_sha256') == pin['sha256'] == run['fresh']['policy_sha256']
                and all(s['status'] == 'pending' for s in run['stages'].values()),
                'Require exact fresh policy bytes, independent readback and explicit adoption before work')
        check_file(store.archive, run, pin)
        from economic_review import METHOD_FILES
        files = store.archive.get(run['symbol'], run['id'])['files']
        for name in METHOD_FILES:
            require(name in files, 'Archive all canonical methods before adoption')
            check_file(store.archive, run, dict(path=name, sha256=run['input_hashes'][name], bytes=files[name]['bytes']))
        run['fresh_policy'] = pin
        return
    if action == 'fresh_omission':
        require(run.get('fresh_seal') and not run.get('fresh_omission'), 'Require a sealed comparison')
        pin = receipt(event.get('document'))
        doc = record(store.archive, run, pin)
        require(doc.get('seal_id') == run['fresh_seal']['id'] and explanation(doc.get('omission'))
                and explanation(doc.get('evidence')), 'Describe the late omission and evidence')
        run['fresh_omission'] = dict(at=now, artifacts=[pin])
        return
    require_clear(run)
    if action in ('fresh_discovery', 'fresh_candidates'):
        from review_proposal import verify_variable_evidence, verify_archive_originals
        verify_archive_originals(run, store.archive, store=store)
        require(run['stages']['evidence_preflight']['status'] == 'completed' and not run.get('fresh_candidates'),
                'One discovery on the verified evidence is required')
        if action == 'fresh_discovery':
            require(not run.get('fresh_discovery'), 'Reconcile the existing discovery first')
            obj = register(store, run, event, 'discovery', event.get('agent_id'), event.get('role_input'), snapshot)
            verifier = record(store.archive, run, run['stages']['evidence_verifier']['package']['input'])
            require(set(obj) == {'fresh_review', 'core_evidence_pack', 'source_manifest'}
                    and same_binding(obj.get('source_manifest'), verifier['source_manifest'])
                    and obj['fresh_review'] == marker(run),
                    'Discovery receives only verified fresh evidence')
            verify_variable_evidence(run, store.archive, obj)
            run['fresh_discovery'] = event['agent_id']
        else:
            pin = receipt(event.get('document'))
            obj = record(store.archive, run, pin)
            require(run.get('fresh_discovery') and event.get('agent_id') == run['fresh_discovery'],
                    'Require the independent discovery author')
            original = record(store.archive, run, run['fresh_contexts'][run['fresh_discovery']]['input'])
            require(same_binding(original['core_evidence_pack'], obj.get('core_evidence_pack')),
                    'Evidence changed after discovery')
            verifier = record(store.archive, run, run['stages']['evidence_verifier']['package']['input'])
            candidates(run, obj, snapshot, verifier['source_manifest'])
            run['fresh_candidates'] = dict(at=now, artifacts=[pin], input_hash=canonical_hash(obj))
        return
    state = run['stages']['scenario_validation']
    require(state['status'] == 'running' and state.get('output_contract')
            and event.get('lease_id') == state['lease_id'], 'Current contracted validation lease required')
    {'fresh_aggregate': aggregate, 'fresh_seal': seal, 'fresh_lineage': lineage}[action](store, run, event, now)
