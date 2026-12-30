"""Coordinator observations for existing Work invocations. No host or analytical authority."""
import hashlib
from http.client import HTTPException
import sys

from review_workflow import HOST_MILESTONES, MILESTONES, VALIDATION_PHASES, stage_node_id


def measurement(node_id, milestone, revision, event_id):
    if milestone not in MILESTONES - HOST_MILESTONES:
        raise ValueError('Use the receipt-bound host path for host events')
    return dict(action='measurement', source='coordinator_observation', node_id=node_id,
                milestone=milestone, expected_revision=revision, event_id=event_id)


def _check_reservation(state, milestone):
    waiting = state['status'] == 'reserved' or state.get('reservation', {}).get('phase') == 'reserved'
    if waiting and milestone != 'dependencies_ready':
        raise ValueError('Waiting reservations may only record dependency readiness')


def observe_transfer(client, run, stage, milestone):
    """One attempt at a witnessed boundary. Never advance past a competing revision."""
    state = run['stages'][stage]
    _check_reservation(state, milestone)
    node = stage_node_id(stage, state)
    if milestone in run.get('execution_measurements', {}).get(node, {}):
        return run
    key = hashlib.sha256((node + '/' + milestone).encode()).hexdigest()
    event = measurement(node, milestone, run['revision'], 'observe-' + key)
    errors = (ValueError, KeyError, TypeError, OSError, HTTPException)
    # Only these two observations feed a subsequent checkpoint revision.
    # A lost acknowledgement and a failed first read must not strand the output.
    before_checkpoint = milestone in ('output_written', 'local_validated')
    reads = 2 if before_checkpoint else 1
    for attempt in range(1 + reads):
        try:
            latest = client.update(run['id'], event) if attempt == 0 else client.get(run['id'])
            if latest['id'] != run['id'] or stage_node_id(stage, latest['stages'][stage]) != node:
                break
            if latest['revision'] == run['revision']:
                # No journal change. Leave the observation missing.
                print(f'Unrecorded {milestone} for {node}. No retry.', file=sys.stderr)
                return run
            if (latest['revision'] == run['revision'] + 1
                    and any(row.get('revision') == latest['revision']
                            and all(row.get(k) == v for k, v in event.items())
                            for row in latest.get('events', []))):
                return latest
            break  # Never rebase a transfer over an unrelated writer.
        except errors:
            continue
    message = f'Unconfirmed {milestone} for {node}. Reconcile the journal before continuing.'
    if before_checkpoint:
        raise ValueError(message)
    # A dispatch may already be in flight, or the transfer already sealed.
    print(message, file=sys.stderr)
    return run


def observe(client, spec):
    """Record an explicit, contemporaneous coordinator observation or phase boundary."""
    run_id = spec['run_id']
    run = client.get(run_id)
    common = {'run_id', 'expected_revision', 'event_id'}
    revision = spec['expected_revision']
    key = spec['event_id']
    if (type(revision) is not int or revision != run['revision'] or not isinstance(key, str)
            or not key.strip() or run['id'] != run_id):
        raise ValueError('Require exact current run, revision and stable event ID')
    if set(spec) == common | {'node_id', 'milestone'}:
        node, milestone = spec['node_id'], spec['milestone']
        target = next((n for n in run['workflow']['nodes'] if n['id'] == node
                       and not n.get('historical') and n['origin'] in ('stage', 'activity')), None)
        if (not target or target['status'] in ('pending', 'cancelled')
                or (target['status'] == 'completed' and milestone not in ('archive_verified', 'delivered'))):
            raise ValueError('Require a current invocation at the observed boundary')
        _check_reservation(target, milestone)
        event = measurement(node, milestone, revision, key)
    elif set(spec) == common | {'lease_id', 'activity'}:
        stage = run['stages']['scenario_validation']
        body = spec['activity']
        old = run.get('activities', {}).get(body['id'])
        if (not spec['lease_id'] or spec['lease_id'] != stage.get('lease_id')
                or stage['status'] != 'running' or run['status'] in ('completed', 'cancelled')):
            raise ValueError('Require the running scenario validation lease')
        if body.get('status') == 'running':
            if (old is not None or body.get('phase') not in VALIDATION_PHASES
                    or body.get('stage') != 'scenario_validation'
                    or (body['phase'] == 'economic_challenge' and body.get('kind') != 'agent')):
                raise ValueError('Start a distinct validation phase with the actual worker identity')
            if run.get('supervisor_version') and body['phase'] == 'economic_challenge':
                from work_supervisor import current_economic_challenge
                if not isinstance(body.get('agent_id'), str) or not body['agent_id'].strip():
                    raise ValueError('Require the actual independent challenger')
                activities = {**run.get('activities', {}), body['id']: body}
                current_economic_challenge(dict(run, activities=activities))
        elif (body.get('status') != 'completed' or not old or old['status'] != 'running'
              or old.get('historical') or old.get('stage') != 'scenario_validation'
              or old.get('phase') not in VALIDATION_PHASES
              or old['started_at'] < stage['started_at']):
            raise ValueError('Complete only a current running validation activity')
        elif run.get('supervisor_version') and old['phase'] == 'economic_challenge' and not old.get('output_bundle'):
            raise ValueError('Checkpoint the independent challenge originals first')
        event = dict(action='activity', event_id=key, expected_revision=revision, activity=body)
    else:
        raise ValueError('Supply only a milestone or a lease-bound validation activity')
    result = client.update(run_id, event)
    return dict(run_id=run_id, revision=result['revision'], event_id=key)
