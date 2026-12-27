"""Read-only activity presentation. Never used to authorize a review transition."""
import math


LABELS = {
    'prepared': 'Prepared – awaiting start',
    'running': 'Running',
    'running_resolving_blockers': 'Running – resolving blockers',
    'running_progress_warning': 'Running – progress warning',
    'blocked': 'Blocked',
    'awaiting_approval': 'Awaiting approval',
    'completed': 'Completed', 'failed': 'Failed', 'cancelled': 'Cancelled',
    'abandoned': 'Abandoned', 'historical': 'Historical',
}


def finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def node_presentation(node, run, now):
    if node.get('historical') or node.get('status') != 'running':
        return node.get('status', 'pending')
    markers = run.get('execution_measurements', {}).get(node.get('id'), {})
    # A recorded host start is a fresh signal; dispatch/readiness are not.
    host = markers.get('host_started', {}).get('occurred_at')
    progress = node.get('progress_at', node.get('started_at'))
    heartbeat = node.get('heartbeat_at', progress)
    signals = [max(value, host) if finite(host) and host <= now and finite(value) else value
               for value in (progress, heartbeat)]
    if any(not finite(value) or now - value >= run.get('warning_seconds', 180)
           for value in signals):
        return 'running_progress_warning'
    return 'running'


def presentation(run, now, stage_names):
    from review_continuation import descendants
    unresolved = []
    for blocker in run.get('blockers', {}).values():
        if blocker.get('status') == 'resolved':
            continue
        barrier = 'lead' if blocker.get('status') == 'amendment_started' else blocker['stage']
        unresolved.append({**{k: blocker[k] for k in (
            'id', 'category', 'status', 'stage', 'reason', 'remediation', 'completion_criteria')
            if k in blocker}, 'affected_stages': sorted(descendants(barrier, stage_names))})
    nodes = [dict(state, id='stage:' + name + ':' + state.get('lease_id', 'pending'), stage=name)
             for name, state in run.get('stages', {}).items()]
    nodes.extend(node for node in run.get('activities', {}).values() if not node.get('historical'))
    for node in nodes:
        if node.get('status') not in {'failed', 'blocked'}:
            continue
        # A resolved infrastructure finding must not reappear from its old stage
        # failure record while an explicit retry is being prepared.
        classified = any(b.get('stage') == node.get('stage') and b.get('lease_id') == node.get('lease_id')
                         for b in run.get('blockers', {}).values()) if node.get('lease_id') else False
        if classified:
            continue
        failure = node.get('failure', {})
        unresolved.append(dict(id=node['id'], stage=node.get('stage'), status=node['status'],
            category=failure.get('kind', 'unclassified'),
            reason=failure.get('reason') or node.get('message') or 'Recorded work cannot proceed.',
            affected_stages=sorted(descendants(node['stage'], stage_names)) if node.get('stage') else []))
    active = [node for node in nodes if node.get('status') == 'running']
    warning = [node['id'] for node in active if node_presentation(node, run, now) == 'running_progress_warning']
    status = run['status']
    if run.get('abandonment'):
        state = 'abandoned'
    elif status in {'cancelled', 'historical'}:
        state = status
    elif run.get('restore_reconciliation_required'):
        state = 'blocked'
    elif status == 'completed':
        state = 'awaiting_approval' if run.get('review_outcome') in {'awaiting_approval', 'dry_run_complete'} else 'completed'
    elif active:
        state = ('running_progress_warning' if warning else
                 'running_resolving_blockers' if unresolved else 'running')
    elif unresolved or any(n.get('status') in {'blocked', 'failed'} for n in nodes):
        state = 'failed' if any(n.get('status') == 'failed' for n in nodes) else 'blocked'
    elif run.get('stages', {}).get('scenario_validation', {}).get('status') == 'completed':
        state = 'awaiting_approval'
    elif run.get('execution_status') == 'prepared':
        state = 'prepared'
    else:
        state = 'running' if status in {'running', 'blocked'} else status
    return dict(presentation_status=state, presentation_label=LABELS.get(state, state),
                unresolved_blockers=unresolved, active_work_count=len(active), progress_warning_nodes=warning)
