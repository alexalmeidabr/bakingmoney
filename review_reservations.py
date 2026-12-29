"""Explicit waiting reservations and conservative analytical execution accounting.

No worker is dispatched here. Activation is a durable commitment before sending
analytical work; an uncertain/lost host acknowledgement never refunds that slot.
"""
import copy
import json
import re
import uuid
from review_workflow import preserve_attempts, stage_node_id
from review_recovery import binding, check_file, same_binding, validate_archive_event
from review_preparation import _json

ACTIONS={'reserve','activate','cancel_reservation','reconcile_reservation'}
AUTHOR_STAGES={'evidence_assembler','omission_auditor','evidence_verifier','variable_evidence',
               'variable_challenger','variable_impact',*{'scenario_'+x for x in 'abcde'}}


def used(state):
    # Legacy start meant execution; only explicit bound never-activation evidence
    # can reclassify a historical reservation. Missing metadata is not evidence.
    return state.get('execution_attempts',state.get('attempt',0))


def requires_stop(state):
    # A failed journal event is not evidence that a committed dispatch stopped.
    return state['status']=='running' or (state['status'] in {'failed','blocked'}
        and bool(state.get('reservation',{}).get('activation')))


def matching_author_activity(activity, stage, agent, input_hash):
    """Stage labels are additional evidence, never a veto on an exact assignment match."""
    if activity.get('kind') != 'agent' or str(activity.get('agent_id', '')).strip() != agent:
        return False
    return (activity.get('stage') == stage or
            (input_hash is not None and activity.get('input_hash') == input_hash))


def activation_evidence(run, stage, state):
    if state.get('reservation',{}).get('activation') or state.get('artifacts') or state.get('output_bundle'):
        return True
    measurements = run.get('execution_measurements', {})
    signals = {'dispatch_requested', 'host_started', 'host_finished', 'output_written', 'local_validated', 'delivered'}
    if run.get('supervisor_version'):
        signals.add('archive_verified')
        # The same author can report through the graph before a stage receipt
        # arrives. Neither duplicate dispatch nor never-activation is safe then.
        for activity in run.get('activities', {}).values():
            if (activity.get('historical') or activity.get('input_hash') != state.get('input_hash')
                    or not matching_author_activity(activity, stage, state.get('agent_id'), state.get('input_hash'))):
                continue
            if (activity.get('artifacts') or activity.get('output_bundle')
                    or signals.intersection(measurements.get(activity['id'], {}))
                    or any(u['status'] in {'running', 'completed', 'blocked', 'failed'}
                           for u in activity.get('updates', [activity]))):
                return True
    if signals.intersection(measurements.get(stage_node_id(stage, state), {})):
        return True
    if not state.get('reservation'):
        if state.get('progress_at')!=state.get('started_at'): return True
        if any(u.get('status')=='running' and u.get('at')!=state.get('started_at') for u in state.get('updates',[])): return True
    return False


def approved_stops(connection, run_id):
    return {row[0] for row in connection.execute(
        'SELECT lease_id FROM work_review_stop_approvals WHERE run_id=?', (run_id,))}


def check_waiting_outputs(state, manifest):
    # An archive restored ahead of the journal may already contain author
    # work. Neither activation nor a never-activated release is safe then.
    archived = {name.casefold() for name in manifest['files']}
    if any(item['path'].casefold() in archived for item in state['output_contract']['outputs']):
        from review_runs import RunConflict
        raise RunConflict('Reserved output already exists. Reconcile the archive and original host first.')


def stop_proof(archive, run, stage, state, event):
    if not archive or event.get('worker_stopped') is not True or not str(event.get('reason','')).strip():
        raise ValueError('Confirmed host stop, a reason and archived never-activation proof required')
    if run.get('supervisor_version'):
        from review_recovery import check_archive_identity
        manifest = archive.get(run['symbol'], run['id'])
        check_archive_identity(run, manifest)
        if state.get('reservation', {}).get('phase') == 'reserved' and state.get('output_contract'):
            check_waiting_outputs(state, manifest)
    proof=event.get('proof')
    record=_json(check_file(archive,run,proof))
    identity=binding(run,stage)
    def matches(value):
        return same_binding(value, identity) if run.get('supervisor_version') else value == identity
    if (not isinstance(record,dict) or record.get('version')!='review_reservation_stop_v1'
            or not matches(record.get('binding')) or record.get('host_stopped') is not True
            or record.get('activation_state')!='never_activated'):
        raise ValueError('Stop proof must positively bind never-activation to this exact invocation')
    host=_json(check_file(archive,run,record.get('host_receipt')))
    if (not isinstance(host,dict) or host.get('receipt_source')!='host_controller'
            or not matches(host.get('binding')) or host.get('host_agent_id')!=state['agent_id']
            or host.get('state')!='stopped' or host.get('activation_state')!='never_activated'
            or not isinstance(host.get('host_event_id'),str) or not host['host_event_id'].strip()):
        raise ValueError('Original bound host-control stop receipt is missing, uncertain or contradictory')
    return copy.deepcopy(proof),copy.deepcopy(record['host_receipt'])


def approve_stop(store, run_id, stage, event, operator):
    """Local administrator only: independently inspect the original host receipt.

    Deliberately not an HTTP/MCP action. Archive JSON proves bytes, not origin.
    The administrator must obtain genuine host-controller evidence independently.
    """
    from evaluation_archive import LOCK
    from review_runs import RunConflict
    if not isinstance(operator,str) or not operator.strip(): raise ValueError('Identified local verifier required')
    with LOCK, store.connect() as c:
        c.execute('BEGIN IMMEDIATE')
        row=c.execute('SELECT data FROM work_review_runs WHERE id=?',(run_id,)).fetchone()
        if not row:raise KeyError('Review run not found')
        run=json.loads(row[0]);state=run['stages'][stage]
        if activation_evidence(run,stage,state) or state.get('failure',{}).get('kind')=='analytical_validation':
            raise RunConflict('Analytical work occurred or is uncertain; cannot approve release')
        proof,host=stop_proof(store.archive,run,stage,state,event)
        identity=binding(run,stage)
        row=c.execute('SELECT data FROM work_review_stop_approvals WHERE run_id=? AND lease_id=?',(run_id,state['lease_id'])).fetchone()
        if row:
            old=json.loads(row[0])
            if old.get('approval_kind')=='legacy_output_validation':
                raise RunConflict('Legacy validation approval cannot release a reservation')
            if old['binding']!=identity or old['proof']!=proof or old['operator']!=operator or old['reason']!=event['reason']:
                raise RunConflict('Local approval is immutable')
            return old
        record=dict(binding=identity,proof=proof,host_receipt=host,operator=operator,reason=event['reason'],at=store.clock())
        c.execute('INSERT INTO work_review_stop_approvals VALUES(?,?,?)',(run_id,state['lease_id'],json.dumps(record)))
        return record


def transition(store, run, event, now, stages):
    from review_runs import RunConflict, valid_hash
    action=event['action'];stage=event.get('stage');state=run['stages'].get(stage,{})
    if stage not in AUTHOR_STAGES or event.get('activity_id') is not None:
        raise ValueError('Reservation lifecycle requires a tracked analytical author stage')
    if not isinstance(event.get('event_id'),str) or not event['event_id']:
        raise ValueError('Explicit stable event_id required; reconcile uncertain requests exactly')
    if action=='reserve':
        if state['status']!='pending': raise RunConflict('Author stage is not pending')
        if any(run['stages'][dep]['status']!='completed' for dep in stages[stage]):
            raise RunConflict('Complete predecessor stages before reserving an author')
        from review_continuation import check_budget
        check_budget(run, stage)
        if not valid_hash(event.get('input_hash')) or not isinstance(event.get('agent_id'),str) or not event['agent_id'].strip():
            raise ValueError('Real reserved agent_id and complete input hash required')
        if state.get('required_input_hash') and state['required_input_hash']!=event['input_hash']:
            raise RunConflict('Reservation must retain the pinned stage input')
        count=used(state)
        state.update(status='reserved',attempt=state['attempt']+1,execution_attempts=count,
            lease_id=str(uuid.uuid4()),agent_id=event['agent_id'],input_hash=event['input_hash'],
            reserved_at=now,progress_at=now,heartbeat_at=now,
            reservation=dict(phase='reserved',reserved_at=now),
            message='Reserved and waiting; no analytical activation authorized')
        state.setdefault('updates',[]).append(dict(at=now,status='reserved',message=state['message']))
        from economic_contract_compatibility import mark_invocation
        mark_invocation(run, state)
        return
    if not state.get('lease_id') or event.get('lease_id')!=state['lease_id']:
        raise RunConflict('Exact current reservation lease required')
    if action=='activate':
        if state['status']!='reserved' or not state.get('reservation') or activation_evidence(run,stage,state):
            raise RunConflict('Reservation activation is committed or uncertain; reconcile instead of repeating dispatch')
        from review_continuation import check_budget
        check_budget(run, stage)
        dispatch_id=event.get('activation_id')
        if not isinstance(dispatch_id,str) or not re.fullmatch(r'[A-Za-z0-9_.-]{1,100}',dispatch_id):
            raise ValueError('Stable activation_id required before any host dispatch')
        if not state.get('output_contract') or not store.archive:
            raise ValueError('Register and verify the complete durable output contract before activation')
        c=state['output_contract']
        if run.get('supervisor_version'):
            check_waiting_outputs(state, store.archive.get(run['symbol'], run['id']))
            from work_supervisor import waiting_package_issue
            issue = waiting_package_issue(run, stage, state)
            if issue:
                raise RunConflict(issue)
        if c['binding']!=binding(run,stage):
            raise RunConflict('Reservation dependencies changed after registration; do not activate')
        validate_archive_event(store.archive,run,dict(action='output_contract',stage=stage,dependencies=c['dependencies'],
            outputs=c['outputs'],input_hashes=run['input_hashes']))
        state['execution_attempts']=used(state)+1
        state['reservation'].update(phase='activation_committed',activation=dict(id=dispatch_id,at=now))
        state.update(status='running',started_at=now,progress_at=now,heartbeat_at=now,
            message='Activation committed; host dispatch acknowledgement must be reconciled before any repeat')
        state.setdefault('updates',[]).append(dict(at=now,status='running',message=state['message']))
        return
    if (state['status'] not in {'reserved','blocked','failed'} or activation_evidence(run,stage,state)
            or state.get('failure',{}).get('kind')=='analytical_validation'):
        raise RunConflict('Execution occurred or activation is uncertain; reservation cannot be released')
    if state.get('output_contract') and store.archive:
        archived=store.archive.get(run['symbol'],run['id'])['files']
        if any(p['path'] in archived for p in state['output_contract']['outputs']):
            raise RunConflict('Original output exists; never-activation cannot be presumed')
    if action=='cancel_reservation':
        if state.get('reservation',{}).get('phase')!='reserved':
            raise RunConflict('Only a modern never-activated reservation may be cancelled')
        count=used(state)
    else:
        if state.get('reservation') or 'execution_attempts' in state or state.get('attempt',0)<1:
            raise RunConflict('Legacy reconciliation cannot reset modern or already reconciled execution accounting')
        count=state['attempt']-1
    proof,host_receipt=stop_proof(store.archive,run,stage,state,event)
    with store.connect() as c:
        row=c.execute('SELECT data FROM work_review_stop_approvals WHERE run_id=? AND lease_id=?',(run['id'],state['lease_id'])).fetchone()
    approval=json.loads(row[0]) if row else None
    if not approval or approval.get('approval_kind')=='legacy_output_validation' or approval['binding']!=binding(run,stage) or approval['proof']!=proof:
        raise ValueError('Independent local administrator approval of genuine host evidence required; uploaded JSON alone is insufficient')
    record=dict(action=action,at=now,binding=binding(run,stage),proof=proof,host_receipt=host_receipt,
        approval=approval,reason=event['reason'],prior_attempt=state['attempt'],execution_attempts=count)
    # Preserve the entire original state first. The immutable event and disposition
    # explain its reclassification; no original counter or timestamp is rewritten.
    # The local approval only establishes that the reserved worker never ran.
    preserve_attempts(run, [stage], now, require_inactive_agents=True)
    run.setdefault('reservation_reconciliations',[]).append(record)
    run['stages'][stage]=dict(status='pending',attempt=state['attempt'],execution_attempts=count,
        required_input_hash=state['input_hash'])
