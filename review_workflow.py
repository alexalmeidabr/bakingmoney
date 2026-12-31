"""Recorded workflow activity. This is trace data, never an execution/save gate."""
import copy
import math
import re

KINDS = {'agent', 'coordinator', 'system'}
STATES = {'pending', 'running', 'completed', 'failed', 'blocked', 'cancelled'}
FINISHED = {'completed', 'failed', 'cancelled'}
SYSTEM_STAGES = {'evidence_preflight', 'variables_preflight', 'save'}
COORDINATOR_STAGES = {'lead', 'scenario_validation'}
VALIDATION_PHASES = ('economic_challenge', 'payload_preparation', 'final_dry_run')
MILESTONES = {'dependencies_ready', 'dispatch_requested', 'host_started', 'host_finished',
              'output_written', 'local_validated', 'archive_verified', 'delivered'}


HOST_MILESTONES = {'host_started', 'host_finished'}


def timing_markers(run, node_id):
    """Keep old observations in the journal without deriving supervised host time from them."""
    markers = run.get('execution_measurements', {}).get(node_id, {})
    if not run.get('supervisor_version'):
        return markers
    return {key: marker for key, marker in markers.items()
            if key not in HOST_MILESTONES or marker.get('host_event_id')}


def execution_timings(markers):
    result = {}
    for name, first, last in (
            ('ready_to_dispatch', 'dependencies_ready', 'dispatch_requested'),
            ('dispatch_to_host_start', 'dispatch_requested', 'host_started'),
            ('observed_host_span', 'host_started', 'host_finished'),
            ('host_finish_to_archive', 'host_finished', 'archive_verified'),
            ('host_finish_to_output', 'host_finished', 'output_written'),
            ('output_to_local_validation', 'output_written', 'local_validated'),
            ('local_validation_to_archive', 'local_validated', 'archive_verified'),
            ('archive_to_delivery', 'archive_verified', 'delivered')):
        a, b = markers.get(first), markers.get(last)
        if a is None or b is None:
            result[name] = dict(status='not_recorded', seconds=None)
        elif b['occurred_at'] < a['occurred_at']:
            result[name] = dict(status='clock_inconsistent', seconds=None)
        else:
            result[name] = dict(status='recorded', seconds=b['occurred_at']-a['occurred_at'],
                                sources=[a['source'], b['source']])
    return result


def record_measurement(run, event, now, stages):
    allowed = {'expected_revision', 'event_id', 'action', 'node_id', 'milestone', 'source', 'occurred_at', 'artifacts'}
    if set(event) - allowed:
        raise ValueError('Unsupported measurement fields')
    target = next((node for node in workflow(run, stages)['nodes'] if node['id'] == event.get('node_id')), None)
    if not target or target.get('historical') or (target['origin'] == 'stage' and not target.get('lease_id')):
        raise ValueError('Measurement requires an existing current invocation or leased stage')
    name, source = event.get('milestone'), event.get('source')
    if (not isinstance(name, str) or not isinstance(source, str)
            or name not in MILESTONES or source not in {'coordinator_observation', 'host_receipt', 'tool_receipt'}):
        raise ValueError('Known milestone and observation source required')
    artifacts = event.get('artifacts', [])
    if not isinstance(artifacts, list) or len(artifacts) > 500:
        raise ValueError('Invalid measurement artifacts')
    artifacts = [receipt(pin) for pin in artifacts]
    if source == 'coordinator_observation':
        if 'occurred_at' in event:
            raise ValueError('Coordinator observations use server time; do not reconstruct historical timings')
        occurred = now
    else:
        occurred = event.get('occurred_at')
        if (not artifacts or type(occurred) not in (int, float) or not math.isfinite(occurred)
                or occurred < run['created_at'] or occurred > now + 300):
            raise ValueError('Receipt-reported time requires archived evidence and a plausible timestamp')
    markers = run.setdefault('execution_measurements', {}).setdefault(target['id'], {})
    if name in markers:
        raise ValueError('Measurement is immutable; reconcile exact event replay instead')
    markers[name] = dict(occurred_at=occurred, observed_at=now, source=source, artifacts=artifacts)
    return target


def stage_node_id(name, stage):
    return 'stage:' + name + ':' + stage.get('lease_id', 'pending')


def receipt(value):
    if not isinstance(value, dict) or set(value) != {'path', 'sha256', 'bytes'}:
        raise ValueError('File reference requires path, sha256 and bytes')
    if not isinstance(value['path'], str) or not re.fullmatch(r'[A-Za-z0-9._-]{1,240}', value['path']) or value['path'] in {'.', '..'}:
        raise ValueError('Use a portable managed archive filename')
    if not isinstance(value['sha256'], str) or not re.fullmatch('[a-f0-9]{64}', value['sha256']):
        raise ValueError('File reference requires SHA256')
    if type(value['bytes']) is not int or value['bytes'] < 0:
        raise ValueError('File reference requires byte size')
    return copy.deepcopy(value)


def phase_running_intervals(activity, *, observed_at=None):
    """Return recorded intervals, optionally through a snapshot of an open phase."""
    start, end = activity.get('started_at'), activity.get('finished_at')
    if end is None and activity.get('updates') and activity.get('status') in ('running', 'blocked'):
        end = observed_at
    if (type(start) not in (int, float) or type(end) not in (int, float)
            or not math.isfinite(start) or not math.isfinite(end) or end < start):
        return []
    if 'updates' not in activity:
        # Older summaries retain only the explicit phase boundaries.
        return [(start, end)]
    # The first non-pending update also sets started_at when it is a block.
    # Require running evidence and close each span at the next interruption.
    periods = []
    opened = previous = None
    for update in activity['updates']:
        at, status = update.get('at'), update.get('status')
        if (type(at) not in (int, float) or not math.isfinite(at) or at > end
                or (previous is not None and at < previous)):
            return []
        previous = at
        if status == 'running':
            if at < start:
                return []
            if opened is None:
                opened = at
        elif opened is not None:
            periods.append((opened, at))
            opened = None
    if opened is not None:
        periods.append((opened, end))
    return periods


def workflow(run, stages):
    nodes, edges, current = [], [], {}
    for name, state in run['stages'].items():
        kind = 'system' if name in SYSTEM_STAGES else 'coordinator' if name in COORDINATOR_STAGES else 'agent'
        node = dict(state, id=stage_node_id(name, state), label=name.replace('_', ' ').capitalize(),
                    stage=name, kind=kind, origin='stage', inputs=[])
        current[name] = node
        nodes.append(node)
    for name, dependencies in stages.items():
        for parent in dependencies:
            edges.append(dict(source=current[parent]['id'], target=current[name]['id'], kind='dependency', artifacts=[]))
    for old in run.get('stage_history', []):
        name, state = old['stage'], old['state']
        nodes.append(dict(state, id=stage_node_id(name, state), label=name.replace('_', ' ').capitalize(),
                          stage=name, kind=current[name]['kind'], historical=True, origin='stage', inputs=[],
                          retired_at=old.get('retired_at')))
    for activity in run.get('activities', {}).values():
        nodes.append(dict(activity, origin='activity'))
        for parent in activity.get('depends_on', []):
            edges.append(dict(source=parent, target=activity['id'], kind='dependency', artifacts=[]))
        for ref in activity.get('inputs', []):
            edges.append(dict(source=ref['node_id'], target=activity['id'], kind='handoff', artifacts=ref['artifacts']))
        # A phase association is a dependency, never evidence of a file transfer.
        if activity.get('stage') and not activity.get('historical'):
            edges.append(dict(source=activity['id'], target=current[activity['stage']]['id'], kind='dependency', artifacts=[]))
    for node in nodes:
        node['execution_measurements'] = copy.deepcopy(run.get('execution_measurements', {}).get(node['id'], {}))
        node['execution_timings'] = execution_timings(timing_markers(run, node['id']))
    from review_correction import graph_nodes
    correction_nodes, correction_edges = graph_nodes(run)
    nodes.extend(correction_nodes)
    edges.extend(correction_edges)
    timings = {}
    for phase in VALIDATION_PHASES:
        measured = [node for node in nodes if node.get('phase') == phase and not node.get('historical')]
        finished = [node for node in measured if node.get('finished_at') is not None]
        timed = [interval for node in finished for interval in phase_running_intervals(node)]
        timings[phase] = dict(status='recorded' if measured else 'not_recorded',
            recorded_seconds=sum(end - start for start, end in timed) if timed else None,
            invocation_ids=[node['id'] for node in measured],
            unfinished_count=len(measured) - len(finished))
    return dict(nodes=nodes, edges=edges, historical_gaps=True, phase_timings=timings)


def record_activity(run, event, now, stages):
    body = event.get('activity')
    allowed = {'id', 'label', 'kind', 'agent_id', 'input_hash', 'stage', 'phase', 'status', 'message', 'task', 'inputs', 'artifacts', 'depends_on'}
    if not isinstance(body, dict) or set(body) - allowed:
        raise ValueError('Invalid activity fields')
    id = body.get('id')
    if not isinstance(id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,100}', id):
        raise ValueError('Activity ID must be unique for each invocation/attempt')
    activities = run.setdefault('activities', {})
    old = activities.get(id)
    node = dict(old or {}, **body)
    for key in ('label', 'kind', 'agent_id', 'input_hash', 'stage', 'phase', 'task', 'inputs', 'depends_on'):
        if old and key in body and body[key] != old.get(key):
            raise ValueError('Activity identity and inputs are immutable; record a new invocation')
    for key, maximum in [('label', 160), ('agent_id', 240), ('message', 2000), ('task', 4000)]:
        if key in node and (not isinstance(node[key], str) or not node[key].strip() or len(node[key]) > maximum):
            raise ValueError('Invalid activity ' + key)
    if not node.get('label') or node.get('kind') not in KINDS or node.get('status') not in STATES:
        raise ValueError('Activity requires label, kind and status')
    if node['kind'] != 'system' and (not node.get('agent_id') or not re.fullmatch('[a-f0-9]{64}', node.get('input_hash', ''))):
        raise ValueError('Agent/coordinator activity requires real agent_id and input_hash')
    stage = body.get('stage')
    if run.get('supervisor_version') and stage is not None and (not isinstance(stage, str) or stage not in stages):
        raise ValueError('Use a known stage or omit it for an unassigned activity')
    if node.get('stage') and node['stage'] not in stages:
        raise ValueError('Unknown activity stage')
    if 'phase' in node and (node['phase'] not in VALIDATION_PHASES or node.get('stage') != 'scenario_validation'):
        raise ValueError('Validation phase requires a known phase and scenario_validation stage')
    if node.get('phase') and node['status'] in ('completed', 'failed') and (not old or 'started_at' not in old):
        raise ValueError('Record a validation phase start before its completion')
    if old and old['status'] in FINISHED:
        raise ValueError('Finished activities are immutable; use a new ID for follow-up work')
    if old and old['status'] != 'pending' and node['status'] == 'pending':
        raise ValueError('Cannot rewind an invocation')
    if old and old.get('historical'):
        raise ValueError('Superseded activity is historical; record a new invocation')
    outputs = node.get('artifacts', [])
    if not isinstance(outputs, list) or len(outputs) > 500:
        raise ValueError('Invalid output file references')
    outputs = [receipt(x) for x in outputs]
    by_path = {x['path']: x for x in outputs}
    if len(by_path) != len(outputs) or any(by_path.get(x['path']) != x for x in (old or {}).get('artifacts', [])):
        raise ValueError('Published output references cannot be removed or changed')
    node['artifacts'] = outputs
    inputs = node.get('inputs', [])
    if not isinstance(inputs, list) or len(inputs) > 500:
        raise ValueError('Invalid handoffs')
    available = {x['id']: x for x in workflow(run, stages)['nodes']}
    dependencies = node.get('depends_on', [])
    if not isinstance(dependencies, list) or len(dependencies) > 500 or any(
            not isinstance(parent, str) or parent not in available or parent == id or available[parent].get('historical')
            or (available[parent].get('origin') == 'stage' and not available[parent].get('lease_id'))
            for parent in dependencies):
        raise ValueError('Dependencies must identify recorded current nodes')
    for ref in inputs:
        if not isinstance(ref, dict) or set(ref) != {'node_id', 'artifacts'}:
            raise ValueError('Handoff requires source node and exact file references')
        source = available.get(ref['node_id'])
        if not source or source.get('historical') or source['id'] == id:
            raise ValueError('Handoff source must be a recorded current invocation')
        if not isinstance(ref['artifacts'], list) or not ref['artifacts']:
            raise ValueError('Handoff must name actual files')
        source_files = [{key: output.get(key) for key in ('path', 'sha256', 'bytes')}
                        for output in source.get('artifacts', [])]
        for file in ref['artifacts']:
            if receipt(file) not in source_files:
                raise ValueError('Handoff file is not a recorded source output')
    node['inputs'] = copy.deepcopy(inputs)
    node.setdefault('created_at', now)
    if node['status'] != 'pending' and not (node.get('phase') and node['status'] == 'cancelled' and 'started_at' not in node):
        node.setdefault('started_at', now)
    node['progress_at'] = now
    node['updates'] = [*(old or {}).get('updates', []), dict(at=now, status=node['status'], message=node.get('message', ''))]
    if node['status'] in FINISHED:
        node['finished_at'] = now
    activities[id] = node
    graph = workflow(run, stages)
    parents = {n['id']: set() for n in graph['nodes']}
    for edge in graph['edges']:
        parents[edge['target']].add(edge['source'])
    done = set()
    while len(done) < len(parents):
        ready = {id for id, deps in parents.items() if id not in done and deps <= done}
        if not ready:
            raise ValueError('Activity handoff creates a workflow cycle')
        done |= ready


def dependent_activities(run, names, *, retire_all=False):
    """Use the same closure for disposition checks, resolution and retirement."""
    activities = run.get('activities', {})
    pending = [stage_node_id(name, run['stages'][name]) for name in names]
    children = {}
    for node in activities.values():
        if retire_all or (isinstance(node.get('stage'), str) and node['stage'] in names):
            pending.append(node['id'])
        for parent in node.get('depends_on', []):
            children.setdefault(parent, []).append(node['id'])
        for handoff in node.get('inputs', []):
            children.setdefault(handoff['node_id'], []).append(node['id'])
    seen = set()
    while pending:
        key = pending.pop()
        if key not in seen:
            seen.add(key)
            pending.extend(children.get(key, ()))
    return [a for a in activities.values() if a['id'] in seen and not a.get('historical')]


def preserve_attempts(run, names, now, retire_all=False, *, require_inactive_agents=False):
    history = run.setdefault('stage_history', [])
    for name in names:
        state = run['stages'][name]
        if state.get('lease_id') and not any(x['state'].get('lease_id') == state['lease_id'] for x in history):
            history.append(dict(stage=name, state=copy.deepcopy(state), retired_at=now))
    for node in dependent_activities(run, names, retire_all=retire_all):
        if (require_inactive_agents and run.get('supervisor_version')
                and node['kind'] == 'agent' and node['status'] == 'running'):
            from review_runs import RunConflict
            raise RunConflict('Reconcile the running dependent agent before retiring ' + node['id'])
        node['historical'] = True
        node['retired_at'] = now
