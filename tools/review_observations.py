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


def observe_transfer(client, run, stage, milestone):
    """One attempt at a witnessed boundary. Never advance past a competing revision."""
    node = stage_node_id(stage, run['stages'][stage])
    if milestone in run.get('execution_measurements', {}).get(node, {}):
        return run
    key = hashlib.sha256((node + '/' + milestone).encode()).hexdigest()
    event = measurement(node, milestone, run['revision'], 'observe-' + key)
    errors = (ValueError, KeyError, TypeError, OSError, HTTPException)
    try:
        try:
            latest = client.update(run['id'], event)
        except errors:
            # Reconcile a lost reply once by reading, never by repeating the event or dispatch.
            latest = client.get(run['id'])
        if (latest['id'] == run['id'] and latest['revision'] == run['revision'] + 1
                and any(all(row.get(k) == v for k, v in event.items())
                        and row['revision'] == latest['revision'] for row in latest.get('events', []))):
            return latest
    except errors:
        pass
    print(f'Unconfirmed {milestone} for {node}. Check the journal. No retry.', file=sys.stderr)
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
                or (target['status'] == 'reserved' and milestone != 'dependencies_ready')
                or (target['status'] == 'completed' and milestone not in ('archive_verified', 'delivered'))):
            raise ValueError('Require a current invocation at the observed boundary')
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
