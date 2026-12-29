"""Operational coordination projection, never a worker or analytical gate.

A completed administrative task is not coordinator completion. Only immutable
journal events establish the summary; neither an open review nor a running
analytical Lead establishes a live coordinator. Missing historical evidence is
reported, not reconstructed. The original task nodes and edges stay untouched.
"""
from review_presentation import finite, node_presentation, represents_failure


OPERATIONS = {
    'reserve': 'reserved', 'activate': 'activation committed',
    'prepare_assignment': 'assignment reserved with output contract',
    'checkpoint_assignment': 'original bundle recorded',
    'cancel_reservation': 'waiting reservation released',
    'observe_terminal': 'host stop recorded',
    'output_contract': 'output contract registered', 'output_bundle': 'original bundle recorded',
    'retry': 'retry recorded', 'invalidate': 'invalidation recorded',
    'classify_blocker': 'blocker classified', 'resolve_blocker': 'blocker resolution recorded',
    'evidence_amendment': 'evidence amendment committed',
    'adopt_continuation': 'continuation policy adopted',
    'recover_output': 'output recovery recorded', 'recover_legacy_output': 'legacy recovery recorded',
    'challenge_decision': 'challenge decision recorded',
    'cancel': 'review cancelled', 'abandon_and_replace': 'review abandoned',
}


def coordinator_summary(run, events, now):
    tasks = {key: value for key, value in run.get('activities', {}).items()
             if value.get('kind') == 'coordinator'}
    current = {key: value for key, value in tasks.items() if not value.get('historical')}
    def unclassified_interruption(node):
        if (node.get('status') not in {'failed', 'blocked'} or
                node.get('failure', {}).get('kind') != 'infrastructure_interruption'):
            return False
        classified = [b for b in run.get('blockers', {}).values()
                      if represents_failure(b, node, events)]
        return not classified or any(b.get('status') != 'resolved' for b in classified)
    final = 'readback' if run.get('save_required') else 'scenario_validation'
    relevant, latest, closure = [], None, None
    task_states = {}
    for event in events:
        # A saved-version graph is bounded by its captured revision, not the
        # later journal tail. Archive events after closure cannot reopen it.
        if closure:
            break
        relevant.append(event)
        action, at = event['action'], event['at']
        if action == 'recover_output' and event.get('activity_target') in tasks:
            # A committed recovery has verified the original bundle and resumed
            # this exact activity. It need not append another activity update.
            task_states[event['activity_target']] = 'running'
        if action == 'activity' and event.get('activity_id') in tasks:
            key = event['activity_id']
            if event.get('activity_status') is not None:
                task_states[key] = event['activity_status']
            node = tasks[key]
            update = next((u for u in reversed(node.get('updates', [])) if u.get('at') == at), {})
            latest = dict(label=node['label'], message=update.get('message', ''), node_id=key)
        elif action in OPERATIONS:
            # Older run-level events could carry a non-text optional stage.
            stage = event.get('stage')
            if not isinstance(stage, str):
                stage = None
            label = ((stage.replace('_', ' ').capitalize() + ': ') if stage else '') + OPERATIONS[action]
            latest = dict(label=label, message='')
        else:
            # Analytical progress/completion is not coordinator activity.
            # The final recorded stage completion can still close the workflow.
            if action != 'complete' or event.get('stage') != final:
                continue
            latest = dict(label='Review completion recorded', message='')
        latest.update(action=action, revision=event['revision'], at=at, event_id=event.get('event_id'))
        if action in {'cancel', 'abandon_and_replace'}:
            closure = 'abandoned' if action == 'abandon_and_replace' else 'cancelled'
        elif action == 'complete' and event.get('stage') == final:
            closure = 'completed'
        elif action == 'challenge_decision' and event.get('decision') in {'no_change', 'supplement_only'}:
            closure = 'completed'

    result = dict(status='not_recorded', label='Status not recorded',
        reason='Current coordinator activity is unavailable. An open review does not prove a live coordinator.',
        latest_activity=latest, as_of_revision=run.get('revision'),
        task_count=len(current), historical_task_count=len(tasks)-len(current), active_task_count=0,
        scope='Recorded operational coordination only; analytical Lead review is separate. No live host assertion.')
    expected = list(range(1, (relevant[-1]['revision'] if relevant else run.get('revision', 0)) + 1))
    if (not relevant or [e['revision'] for e in relevant] != expected or
            not closure and relevant[-1]['revision'] != run.get('revision', 0)):
        result['reason'] = 'Coordinator history is missing or incomplete. Latest available activity is historical evidence only.'
        return result
    times = [run['created_at'], *[e['at'] for e in relevant]]
    if any(not finite(at) or at > now for at in times) or any(b < a for a, b in zip(times, times[1:])):
        result['reason'] = 'Recorded coordinator event times are missing or inconsistent.'
        return result
    if closure:
        result.update(status=closure, label=closure.capitalize(),
            reason='Workflow closure is recorded; completed coordinator tasks alone never close coordination.' +
                   (' External worker termination remains unverified.' if closure == 'abandoned' else ''))
        return result
    active = [dict(node, id=key) for key, node in current.items()
              if node.get('status') == task_states.get(key) == 'running']
    if active:
        warning = any(node_presentation(node, run, now) == 'running_progress_warning' for node in active)
        result.update(status='active_progress_warning' if warning else 'active',
            label='Active - progress warning' if warning else 'Active - recorded task',
            reason='A coordinator task is recorded as running.' +
                   (' Its progress is stale; this does not confirm an interruption.' if warning else '') +
                   ' This is recorded status, not a live host check.', active_task_count=len(active))
    elif any(b.get('status') != 'resolved' and b.get('category') == 'infrastructure_interruption'
             for b in run.get('blockers', {}).values()) or any(
             unclassified_interruption(node)
             for node in [*current.values(), *(dict(node, stage=name)
                 for name, node in run.get('stages', {}).items())]):
        result.update(status='interrupted', label='Interrupted - recorded infrastructure failure',
            reason='An unresolved infrastructure interruption is recorded. No coordinator task is recorded as running.')
    elif any(node.get('status') in {'failed', 'blocked'} for node in current.values()) or run.get('restore_reconciliation_required'):
        result.update(status='blocked', label='Blocked', reason='Recorded coordination cannot proceed; no coordinator task is running.')
    elif latest:
        reserved = [name.replace('_', ' ').capitalize() for name, node in run.get('stages', {}).items()
                    if node.get('status') == 'reserved']
        result.update(status='waiting', label='Waiting',
            reason=('Reserved analytical work: ' + ', '.join(reserved) + '. ' if reserved else '') +
                   'No coordinator task is currently recorded as running. The review remains open; coordinator liveness is unknown.')
    return result
