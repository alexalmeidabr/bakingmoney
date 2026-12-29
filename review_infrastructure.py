"""Durable infrastructure holds, outside author stages and analytical budgets.

No production ChatGPT Work host adapter is available. This module deliberately
cannot dispatch, wake a conversation, clear analytical findings or save results.
Receipt integrity is not host authentication or evidence of worker termination.
"""
import copy
import json

from agentic_review_provenance import canonical_hash
from review_recovery import check_archive_identity, check_file, pins

VERSION = 'review_infrastructure_recovery_v1'
INTERVALS = (300, 600, 1200, 2400, 3600)
ACTIONS = {'infrastructure_pause', 'infrastructure_check', 'infrastructure_control', 'infrastructure_resolve'}
ACTIVE = {'scheduled', 'checking', 'needs_action', 'exhausted', 'paused'}
DISPATCH_ACTIONS = {'start', 'reserve', 'activate', 'retry', 'invalidate',
    'evidence_amendment', 'recovery_dispatch', 'recover_output', 'recover_legacy_output',
    'correction_dispatch', 'correction_candidate', 'resume_evidence_correction'}


def text(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 4000:
        raise ValueError('A substantive infrastructure reason is required')
    return value


def identity(run):
    # Includes contextual pins such as cutoff, without rewriting the canonical map.
    return {k: copy.deepcopy(run[k]) for k in ('id', 'symbol', 'base_version_id', 'input_hashes')}


def boundary(run):
    if run.get('abandonment') or run.get('status') in {'completed', 'cancelled', 'historical'}:
        return 'Review is closed or abandoned'
    if run.get('restore_reconciliation_required'):
        return 'Restored journal requires explicit reconciliation'
    if run.get('stages', {}).get('scenario_validation', {}).get('status') == 'completed':
        return 'Approval/save/readback boundary; infrastructure recovery cannot cross it'
    return None


def checkpoint(run):
    from review_runs import STAGES
    completed = {k: copy.deepcopy(s) for k, s in run['stages'].items() if s['status'] == 'completed'}
    outstanding = {k: copy.deepcopy(s) for k, s in run['stages'].items()
                   if s['status'] != 'completed' and s.get('lease_id')}
    eligible = [k for k, deps in STAGES.items() if k not in {'save', 'readback'}
                and run['stages'][k]['status'] == 'pending'
                and all(run['stages'][d]['status'] == 'completed' for d in deps)]
    return dict(revision=run['revision'], identity=identity(run),
        completed=completed, outstanding=outstanding,
        activities=copy.deepcopy(run.get('activities', {})),
        recovery_dispatches=copy.deepcopy(run.get('recovery_dispatches', {})),
        correction=copy.deepcopy(run.get('evidence_correction', {})),
        blockers=copy.deepcopy(run.get('blockers', {})), earliest_unfinished=eligible,
        scope='Recorded state only; eligibility is not dispatch authority or host termination')


def signature(checkpoint):
    return canonical_hash({k: checkpoint[k] for k in ('identity', 'completed', 'outstanding',
        'activities', 'recovery_dispatches', 'correction', 'blockers')})


def notify(task, code, message, now):
    # Persistent in-app inbox. No email/push delivery is implied.
    if not any(n['code'] == code for n in task['notifications']):
        task['notifications'].append(dict(code=code, message=message, at=now))


def verify_evidence(store, run, values):
    evidence = pins(values)
    if run.get('supervisor_version'):
        from work_supervisor import check_record
        check_archive_identity(run, store.archive.get(run['symbol'], run['id']))
        check_record(store.archive, run, evidence, 'infrastructure evidence')
    else:
        for pin in evidence:
            check_file(store.archive, run, pin)
    return evidence


def verify_completed(store, run, task):
    from review_runs import RunConflict
    from review_recovery import read_bundle
    if run.get('supervisor_version'):
        # No completed bundle may exist yet. Verify the original interruption
        # at both local approval and the subsequent journal transition.
        check_archive_identity(run, store.archive.get(run['symbol'], run['id']))
    checked = []
    nodes = [('stages', name, old) for name, old in task['checkpoint']['completed'].items()]
    nodes += [('activities', name, old) for name, old in task['checkpoint']['activities'].items()
              if old.get('status') == 'completed' and not old.get('historical')]
    if run.get('supervisor_version'):
        # Existing authors can finish during the pause. Preserve every original
        # checkpoint comparison and also read back late deliveries on both checks.
        recorded = {(group, name) for group, name, _ in nodes}
        for group in ('stages', 'activities'):
            for name, state in run.get(group, {}).items():
                if ((group, name) not in recorded and not state.get('historical')
                        and (state['status'] == 'completed' or state.get('output_bundle'))):
                    nodes.append((group, name, state))
    for group, name, old in nodes:
        if run.get(group, {}).get(name) != old:
            raise RunConflict('Completed checkpoint changed; independent manual reconciliation required')
        if not run.get('supervisor_version'):
            for pin in old.get('artifacts', []) + old.get('output_contract', {}).get('dependencies', []):
                check_file(store.archive, run, pin)
        if old.get('output_bundle'):
            manifest = old['output_bundle']['manifest']
            bundle = read_bundle(store.archive, run, old.get('stage') if group == 'activities' else name,
                                 manifest, name if group == 'activities' else None)
            checked.extend([manifest, *bundle['files'], *bundle['contract']['dependencies']])
    if run.get('supervisor_version'):
        # Recheck the interruption, readiness receipts and outstanding role inputs,
        # including partial activities without a sealed bundle.
        from review_proposal import verify_archive_originals
        verify_archive_originals(run, store.archive, store=store, checked_bundles=checked)


def transition(store, run, event, now):
    from review_runs import RunConflict
    action = event['action']
    reason = text(event.get('reason'))
    if action == 'infrastructure_pause':
        if boundary(run):
            raise RunConflict(boundary(run))
        old = run.get('infrastructure_recovery')
        if old and old['state'] in ACTIVE:
            raise RunConflict('Existing infrastructure task must be reconciled; do not duplicate it')
        observation = event.get('observation')
        if (not isinstance(observation, dict) or set(observation) != {'kind', 'receipt'}
                or observation['kind'] != 'executor_unavailable'):
            raise ValueError('Explicit executor-unavailable observation required; stale progress is insufficient')
        pin = pins([observation['receipt']])[0]
        if store.archive is None:
            raise ValueError('Managed archive access required for executor observations')
        if run.get('supervisor_version'):
            check_archive_identity(run, store.archive.get(run['symbol'], run['id']))
        from review_preparation import _json
        raw = check_file(store.archive, run, pin)
        record = _json(raw) if run.get('supervisor_version') else json.loads(raw)
        if (not isinstance(record, dict) or record.get('source') != 'work_tool_error'
                or record.get('code') not in {'environment_offline', 'exec_server_disconnected'}
                or not isinstance(record.get('environment_id'), str) or not record['environment_id'].strip()
                or not isinstance(record.get('tool_call_id'), str) or not record['tool_call_id'].strip()):
            raise ValueError('Archived original Work tool error with environment and call identity required')
        task = dict(version=VERSION, id='infra-' + canonical_hash([run['id'], event['event_id']]),
            state='scheduled', interrupted_at=now, last_interruption=reason,
            observation=copy.deepcopy(observation), checkpoint=checkpoint(run),
            attempts=0, next_check_at=now + INTERVALS[0], checks=[], notifications=[],
            automatic_continuation=False, adapter='unavailable',
            reason='No supported adapter to resume the original ChatGPT Work conversation')
        if old:
            run.setdefault('infrastructure_recovery_history', []).append(copy.deepcopy(old))
        run['infrastructure_recovery'] = task
        notify(task, 'host_adapter_unavailable', task['reason'], now)
        return
    task = run.get('infrastructure_recovery')
    if not task or event.get('task_id') != task['id']:
        raise RunConflict('Exact current infrastructure task required')
    if action == 'infrastructure_resolve':
        # Explicit human reconciliation only; not a host-adapter implementation.
        # Operator provenance is a manual trust boundary like existing stop approval.
        text(event.get('operator'))
        if (event.get('manual_reconciliation') is not True or
                event.get('writes_reconciled') is not True or
                event.get('assignments_reconciled') is not True):
            raise ValueError('Explicit manual host, uncertain-write and assignment reconciliation required')
        if boundary(run) or task['state'] not in ACTIVE:
            raise RunConflict(boundary(run) or 'Infrastructure task is already resolved')
        if task['checkpoint']['identity'] != identity(run):
            raise RunConflict('Original run/Base/input pins changed')
        from review_continuation import check_host_certainty
        check_host_certainty(run)
        evidence = verify_evidence(store, run, event.get('evidence'))
        # Uploading evidence or an operator name through MCP cannot approve itself.
        # The local administrator independently checks actual host provenance.
        with store.connect() as c:
            row = c.execute('SELECT data FROM work_review_stop_approvals WHERE run_id=? AND lease_id=?',
                            (run['id'], 'infra-resolution-' + canonical_hash(event))).fetchone()
        approval = json.loads(row[0]) if row else {}
        if (approval.get('purpose') != 'infrastructure_manual_resolution' or
                approval.get('task_id') != task['id'] or
                approval.get('event_hash') != canonical_hash(event)):
            raise RunConflict('Independent local approval of this exact manual reconciliation event required')
        # Completed work must retain its exact accepted binding and full originals.
        verify_completed(store, run, task)
        task.update(state='resolved_manually', resolved_at=now, next_check_at=None,
                    reason=reason, resolution=dict(operator=event['operator'], evidence=evidence,
                    manual_reconciliation=True))
        return
    if action == 'infrastructure_check':
        if boundary(run):
            raise RunConflict(boundary(run))
        if task['state'] != 'scheduled' or task['next_check_at'] > now:
            raise RunConflict('Infrastructure check is not due')
        if task['checkpoint']['identity'] != identity(run):
            raise RunConflict('Original run/Base/input pins changed; manual reconciliation required')
        outcome = event.get('outcome')
        # These are observations only. There is intentionally no "resumed" result.
        if outcome not in {'adapter_unavailable', 'executor_unavailable', 'mcp_unavailable',
                           'both_unavailable', 'ready_resume_unsupported', 'uncertain', 'checkpoint_changed'}:
            raise ValueError('Unsupported infrastructure check outcome')
        if outcome not in {'adapter_unavailable', 'checkpoint_changed'} and not event.get('evidence'):
            raise ValueError('Non-default readiness observations require archived original evidence')
        evidence = verify_evidence(store, run, event['evidence']) if event.get('evidence') else []
        task['attempts'] += 1
        task['checks'].append(dict(at=now, attempt=task['attempts'], outcome=outcome,
                                   reason=reason, evidence=evidence))
        task['reason'] = reason
        held = outcome in {'ready_resume_unsupported', 'uncertain', 'checkpoint_changed'}
        task['state'] = 'needs_action' if held else 'exhausted' if task['attempts'] >= len(INTERVALS) else 'scheduled'
        task['next_check_at'] = now + INTERVALS[task['attempts']] if task['state'] == 'scheduled' else None
        if task['state'] != 'scheduled':
            notify(task, task['state'], reason, now)
        return
    decision = event.get('decision')
    if task['state'] not in ACTIVE:
        raise RunConflict('Resolved infrastructure tasks cannot be reopened by a polling control')
    if decision == 'pause':
        task.update(state='paused', next_check_at=None, reason=reason)
    elif decision == 'resume_checks':
        if boundary(run):
            raise RunConflict(boundary(run))
        if task['state'] != 'paused' or task['attempts'] >= len(INTERVALS):
            raise RunConflict('Only a user-paused schedule with remaining checks can resume')
        task.update(state='scheduled', next_check_at=now + INTERVALS[task['attempts']], reason=reason)
    elif decision == 'cancel_checks':
        # Cancel polling, retain the infrastructure hold and original evidence.
        task.update(state='paused', next_check_at=None, reason=reason)
    else:
        raise ValueError('Use pause, resume_checks or cancel_checks; no automatic continuation is available')


def guard(run, event):
    from review_runs import RunConflict
    task = run.get('infrastructure_recovery')
    if not task or task['state'] not in ACTIVE:
        return
    if (event.get('action') in DISPATCH_ACTIONS or event.get('stage') in {'save', 'readback'}
            and event.get('action') == 'complete'):
        raise RunConflict('Infrastructure hold: reconcile the original execution host before continuing')


def projection(run, now):
    task = run.get('infrastructure_recovery')
    if not task:
        return {}
    result = copy.deepcopy({k: v for k, v in task.items() if k != 'checkpoint'})
    stop = boundary(run)
    if stop:
        result.update(state='suspended', next_check_at=None, reason=stop)
    result['checkpoint_revision'] = task['checkpoint']['revision']
    result['earliest_unfinished'] = task['checkpoint']['earliest_unfinished']
    result['infrastructure_downtime_seconds'] = max(0, (task.get('resolved_at') or run.get('finished_at') or now) - task['interrupted_at'])
    result['scope'] = 'Recorded infrastructure hold; no agent cancellation, redispatch or save authorization'
    return {'infrastructure_recovery': result}


def due_checks(store):
    """One external scheduler tick; DB CAS deduplicates overlapping processes.

    No app/MCP health polling is substituted for executor access. This default
    implementation records the actual missing adapter and bounded notifications.
    The supervisor uses the persistent local DB even while HTTP/MCP is down.
    """
    from review_runs import RunConflict
    with store.connect() as c:
        rows = c.execute("SELECT id,data FROM work_review_runs WHERE terminal=0 "
                         "AND json_extract(data,'$.infrastructure_recovery.state')='scheduled'").fetchall()
    results = []
    for run_id, raw in rows:
        run = json.loads(raw)
        task = run['infrastructure_recovery']
        if boundary(run) or task['next_check_at'] > store.clock():
            continue
        try:
            changed = signature(task['checkpoint']) != signature(checkpoint(run))
            outcome = 'checkpoint_changed' if changed else 'adapter_unavailable'
            store.update(run_id, dict(action='infrastructure_check', task_id=task['id'],
                event_id=task['id'] + '-check-' + str(task['attempts'] + 1),
                expected_revision=run['revision'], outcome=outcome,
                reason='Journal checkpoint changed; reconcile completed work and assignments before any recovery.' if changed else
                    'No supported Work host adapter is installed. No host wake, file probe or continuation attempted.'))
            results.append(dict(run_id=run_id, outcome=outcome))
        except RunConflict:
            results.append(dict(run_id=run_id, outcome='changed_or_already_checked'))
    return results


def approve_resolution(store, run_id, event):
    """Local-only operator entry point; no HTTP/MCP route calls this function.

    The operator must independently verify real Work file read/write access,
    original pins, terminal/ack evidence, incomplete writes and all originals.
    This is human provenance verification, not host cryptographic attestation.
    """
    from evaluation_archive import LOCK
    from review_runs import RunConflict
    with LOCK, store.connect() as c:
        c.execute('BEGIN IMMEDIATE')
        row = c.execute('SELECT data FROM work_review_runs WHERE id=?', (run_id,)).fetchone()
        if not row:
            raise KeyError('Review not found')
        run = json.loads(row[0]); task = run.get('infrastructure_recovery', {})
        if (boundary(run) or event.get('action') != 'infrastructure_resolve' or
                task.get('state') not in ACTIVE or event.get('task_id') != task.get('id') or
                event.get('expected_revision') != run['revision'] or
                task['checkpoint']['identity'] != identity(run)):
            raise RunConflict('Exact current unresolved infrastructure event required')
        text(event.get('operator')); text(event.get('reason'))
        if not all(event.get(k) is True for k in ('manual_reconciliation','writes_reconciled','assignments_reconciled')):
            raise ValueError('All manual reconciliation confirmations required')
        verify_evidence(store, run, event.get('evidence'))
        from review_continuation import check_host_certainty
        check_host_certainty(run)
        verify_completed(store, run, task)
        approval = dict(purpose='infrastructure_manual_resolution', event_hash=canonical_hash(event),
                        task_id=task['id'], operator=event['operator'], at=store.clock())
        approval_key = 'infra-resolution-' + canonical_hash(event)
        old = c.execute('SELECT data FROM work_review_stop_approvals WHERE run_id=? AND lease_id=?',
                        (run_id, approval_key)).fetchone()
        if old:
            if json.loads(old[0])['event_hash'] != approval['event_hash']:
                raise RunConflict('Manual approval is immutable; inspect the original exact event')
            return
        c.execute('INSERT INTO work_review_stop_approvals VALUES(?,?,?)', (run_id, approval_key, json.dumps(approval)))
