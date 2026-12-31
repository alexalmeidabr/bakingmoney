"""Read-only activity presentation. Never used to authorize a review transition."""
import math

from review_workflow import FINISHED, VALIDATION_PHASES, stage_node_id, timing_markers


LABELS = {
    'awaiting_verifier': 'Candidate prepared - awaiting independent verifier',
    'awaiting_reconciliation': 'Host finished - reconcile original return',
    'awaiting_validation': 'Originals archived - awaiting validation',
    'prepared': 'Prepared – awaiting start',
    'running': 'Running',
    'running_resolving_blockers': 'Running – resolving blockers',
    'running_correcting_evidence': 'Running – correcting evidence',
    'running_progress_warning': 'Running – progress warning',
    'blocked': 'Blocked',
    'paused_infrastructure': 'Paused - infrastructure recovery',
    'awaiting_approval': 'Awaiting approval',
    'approved': 'Approved for explicit save',
    'awaiting_readback': 'Saved - awaiting readback',
    'completed': 'Completed', 'failed': 'Failed', 'cancelled': 'Cancelled',
    'abandoned': 'Abandoned', 'historical': 'Historical',
}


def finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def represents_failure(blocker, node, events):
    """Match one recorded failure, not every future failure on the same lease."""
    if (not node.get('lease_id') or blocker.get('stage') != node.get('stage') or
            blocker.get('lease_id') != node['lease_id']):
        return False
    failure = node.get('failure')
    if blocker.get('subscription_activation'):
        return bool(failure and failure.get('blocker_id') == blocker['id'])
    if failure:
        at = failure.get('observed_at')
        matches = (finite(at) and at == blocker.get('created_at') and
                   failure.get('kind') == blocker.get('category') and
                   failure.get('reason') == blocker.get('reason'))
    else:
        # Some typed blockers have no failure_kind. Missing history proves no match.
        at = node.get('finished_at')
        matches = (finite(at) and at == blocker.get('created_at') and
                   node.get('message') == blocker.get('reason'))
    if not matches:
        return False
    # Timestamps/reasons can collide. Immutable revision order distinguishes a
    # later block/fail after recovery, even within the same server clock tick.
    source = next((event for event in reversed(events or [])
        if event.get('stage') == node.get('stage') and event.get('lease_id') == node['lease_id']
        and event.get('at') == at and event.get('action') in {'block', 'fail', 'classify_blocker'}
        and (not failure or (event.get('category') if event['action'] == 'classify_blocker'
                            else event.get('failure_kind')) == failure.get('kind'))), None)
    return bool(source and source['action'] == 'classify_blocker' and source.get('blocker_id') == blocker.get('id'))


def node_presentation(node, run, now):
    if node.get('historical') or node.get('status') != 'running':
        return node.get('status', 'pending')
    from subscription_evidence import activation_id
    if (run.get('supervisor_version') and activation_id(node) and node.get('checkpoint')
            and node.get('output_bundle')):
        return 'awaiting_validation'
    markers = timing_markers(run, node.get('id'))
    activation = activation_id(node)
    finish = markers.get('host_finished', {})
    if (run.get('supervisor_version') and activation and finish.get('source') == 'host_receipt'
            and finish.get('host_event_id') == activation + '-host_finished' and finish.get('artifacts')):
        return 'awaiting_reconciliation'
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


def resolution_route(run, blocker, cycle):
    """Derive next handling from recorded events only. This never dispatches or closes work."""
    category = blocker['category']
    if category in {'infrastructure_interruption', 'host_uncertain', 'stall'}:
        return 'reconcile_host', 'Reconcile the original host and activation. Never resend on timeout.'
    if category == 'missing_artifacts':
        return 'restore_originals', 'Recover and verify the exact archived originals.'
    if category == 'unsupported_contract':
        return 'contract_review', 'Review the adopted contract and original pins before continuing.'
    if category == 'evidence_amendment':
        return 'upstream_correction', 'Review the evidence amendment and independently revalidate affected inputs.'
    if category == 'malformed_output':
        return 'inspect_original', 'Compare the archived return with its contract and verify the original stop.'
    if cycle and blocker['id'] in {cycle.get('blocker_id'), cycle.get('linked_blocker_id')}:
        if run.get('evidence_correction', {}).get('escalation'):
            return 'escalate', 'Correction budget exhausted. Preserve the finding for adjudication.'
        if cycle['status'] == 'queued':
            return 'upstream_correction', 'Awaiting upstream evidence correction under the adopted policy.'
        if cycle['status'] == 'verifying':
            return 'revalidate', 'Corrected evidence requires fresh independent verification.'
        if cycle['status'] == 'held':
            return 'escalate', 'Inspect the recorded correction hold and remaining budget.'
    if category == 'analytical_validation':
        return 'adjudicate', 'Adjudicate the original objection with evidence before dependent work.'
    return 'inspect', 'Classify the recorded blocker before attempting recovery.'


def _validation_phases(stage, activities, now, events):
    """Bind graph members and active counts to the same current validation attempt."""
    start, end = stage.get('started_at'), stage.get('finished_at')
    if (not stage.get('lease_id') or stage.get('historical') or not finite(start)
            or end is None and stage.get('status') != 'running'
            or end is not None and (not finite(end) or not start <= end <= now)):
        return {}
    # Activity records carry the stage name, not the parent's lease ID. On stored
    # journals check both boundaries in revision order, even within one clock tick.
    closing = {'completed': ('complete',), 'failed': ('fail',),
               'blocked': ('block', 'classify_blocker')}.get(stage.get('status'), ())
    parent, closures, starts, finishes = None, [], {}, {}
    for i, event in enumerate(events or ()):
        action, at = event.get('action'), event.get('at')
        # Cancellation preserves the lease. A later trace may have the same timestamp.
        if action in ('cancel', 'abandon_and_replace'):
            break
        if action == 'activity':
            key, status = event.get('activity_id'), event.get('activity_status')
            if status in ('running', 'blocked'):
                starts.setdefault(key, (i, at))
            elif status in FINISHED:
                finishes.setdefault((key, status, at), []).append(i)
        elif event.get('stage') == 'scenario_validation':
            if action == 'start':
                parent = i if at == start else None
            elif action in closing and event.get('lease_id') == stage['lease_id'] and at == end:
                closures.append(i)
    if end is not None and len(closures) != 1:
        return {}
    phases = {}
    for key, node in activities.items():
        phase = node.get('phase')
        if (node.get('historical') or node.get('stage') != 'scenario_validation'
                or phase not in VALIDATION_PHASES or phase == 'economic_challenge' and node.get('kind') != 'agent'):
            continue
        first, last = node.get('started_at'), node.get('finished_at')
        if not finite(first) or not start <= first <= now:
            continue
        if end is not None or last is not None:
            if (node.get('status') == 'running' or not finite(last)
                    or not first <= last <= (now if end is None else end)):
                continue
        order, at = starts.get(key, (-1, None))
        if events is not None and (parent is None or order <= parent or at != first):
            continue
        if end is not None:
            matches = finishes.get((key, node['status'], last), ())
            if len(matches) != 1 or not order < matches[0] < closures[0]:
                continue
        phases[key] = phase
    return phases


def _validation_context(run, active, warning, now, members):
    """Keep the validation lease visible without counting it alongside its running phases."""
    stage = run.get('stages', {}).get('scenario_validation', {})
    if not members or run['status'] in {'completed', 'historical'}:
        return None
    parent_id = stage_node_id('scenario_validation', stage)
    if not any(node['id'] == parent_id for node in active):
        return None
    phases = [dict(id=node['id'], phase=members[node['id']]) for node in active if node['id'] in members]
    if not phases:
        return None
    stale = parent_id in warning
    progress = stage.get('progress_at', stage['started_at'])
    heartbeat_only = (stale and finite(stage.get('heartbeat_at')) and finite(progress)
                      and now - progress < run.get('warning_seconds', 180))
    return dict(parent_id=parent_id, parent_progress_warning=stale, parent_heartbeat_only=heartbeat_only,
                active_phases=phases)


def presentation(run, now, stage_names, events=None):
    from economic_contract_compatibility import needs_revalidation
    from review_continuation import descendants
    unresolved = []
    for blocker in run.get('blockers', {}).values():
        if blocker.get('status') == 'resolved':
            continue
        barrier = 'lead' if blocker.get('status') == 'amendment_started' else blocker['stage']
        unresolved.append({**{k: blocker[k] for k in (
            'id', 'category', 'status', 'stage', 'reason', 'remediation', 'completion_criteria')
            if k in blocker}, 'affected_stages': sorted(descendants(barrier, stage_names))})
    nodes = [dict(state, id=stage_node_id(name, state), stage=name)
             for name, state in run.get('stages', {}).items()]
    for activity in run.get('activities', {}).values():
        if activity.get('historical'):
            continue
        nodes.append(activity)
        # A status update can finish the task without resolving its recorded
        # finding. Keep the task status and the publication hold distinct.
        failure = activity.get('failure', {})
        if (run.get('supervisor_version') and failure.get('kind') == 'analytical_validation'
                and activity.get('status') not in {'blocked', 'failed'}):
            stage = activity.get('stage')
            unresolved.append(dict(id=activity['id'], stage=stage, status='blocked',
                category=failure['kind'], reason=failure['reason'],
                affected_stages=sorted(descendants(stage, stage_names)) if stage else []))
    for node in nodes:
        if node.get('status') not in {'failed', 'blocked'}:
            continue
        # A resolved infrastructure finding must not reappear from its old stage
        # failure record while an explicit retry is being prepared.
        classified = any(represents_failure(b, node, events) for b in run.get('blockers', {}).values())
        if classified:
            continue
        failure = node.get('failure', {})
        unresolved.append(dict(id=node['id'], stage=node.get('stage'), status=node['status'],
            category=failure.get('kind', 'unclassified'),
            reason=failure.get('reason') or node.get('message') or 'Recorded work cannot proceed.',
            affected_stages=sorted(descendants(node['stage'], stage_names)) if node.get('stage') else []))
    if run.get('fresh_error') or run.get('fresh_omission'):
        unresolved.append(dict(id='fresh_review', stage=None, status='open',
            category='late_omission' if run.get('fresh_omission') else 'saved_case',
            reason=run.get('routing', {}).get('hold') or 'Reconcile the isolated review hold',
            affected_stages=sorted(stage_names)))
    # A linked analytical finding is already represented by its originating
    # activity. Only an independent routing hold adds a separate blocker.
    if run.get('routing', {}).get('hold') and (run.get('targeted_error') or run.get('targeted_hold')):
        unresolved.append(dict(id='targeted_review', stage=None, status='open',
            category=run.get('targeted_hold', {}).get('kind', 'saved_case'),
            reason=run['routing']['hold'], affected_stages=sorted(stage_names)))
    waiting = {node['id']: status for node in nodes
               if (status := node_presentation(node, run, now)) in ('awaiting_validation', 'awaiting_reconciliation')}
    active = [node for node in nodes if node.get('status') == 'running' and node['id'] not in waiting]
    warning = [node['id'] for node in active if node_presentation(node, run, now) == 'running_progress_warning']
    validation_stage = run.get('stages', {}).get('scenario_validation', {})
    members = _validation_phases(validation_stage, run.get('activities', {}), now, events)
    validation = _validation_context(run, active, warning, now, members)
    if validation:
        active = [node for node in active if node['id'] != validation['parent_id']]
        warning = [key for key in warning if key != validation['parent_id']]
        if run.get('abandonment') or run['status'] == 'cancelled':
            # Keep the last recorded count without asserting live work or host termination.
            validation = None
        elif run.get('supervisor_version'):
            from work_supervisor import global_hold
            hold = global_hold(run)
            if hold:
                validation['supervisor_hold'] = hold
    status = run['status']
    if run.get('abandonment'):
        state = 'abandoned'
    elif status in {'cancelled', 'historical'}:
        state = status
    elif run.get('restore_reconciliation_required'):
        state = 'blocked'
    elif status == 'completed' and run.get('supervisor_version'):
        state = 'completed'
    elif status == 'completed':
        state = 'awaiting_approval' if run.get('review_outcome') in {'awaiting_approval', 'dry_run_complete'} else 'completed'
    elif active:
        state = ('running_progress_warning' if warning else
                 'running_resolving_blockers' if unresolved else 'running')
    elif unresolved or any(n.get('status') in {'blocked', 'failed'} for n in nodes):
        state = 'failed' if any(n.get('status') == 'failed' for n in nodes) else 'blocked'
    elif waiting:
        state = 'awaiting_reconciliation' if 'awaiting_reconciliation' in waiting.values() else 'awaiting_validation'
    elif run.get('supervisor_version') and run.get('stages', {}).get('save', {}).get('status') == 'completed':
        state = 'awaiting_readback'
    elif run.get('stages', {}).get('scenario_validation', {}).get('status') == 'completed':
        if run.get('supervisor_version') and needs_revalidation(run, 'scenario_validation'):
            state = 'blocked'
        else:
            decision = run['stages']['scenario_validation'].get('proposal', {}).get('decision', {})
            state = {'approve':'approved', 'reject':'blocked'}.get(decision.get('outcome'), 'awaiting_approval')
            if run.get('supervisor_version') and state != 'blocked':
                from work_supervisor import check_proposal_reviews, RunConflict
                try:
                    check_proposal_reviews(run)
                except RunConflict as exc:
                    state = 'blocked'
                    unresolved.append(dict(id='proposal_reviews', stage='scenario_validation',
                        status='blocked', category='analytical_validation', reason=str(exc),
                        affected_stages=['scenario_validation', 'save', 'readback']))
    elif (run.get('supervisor_version') and run.get('stages', {}).get('evidence_verifier', {}).get('status') == 'pending'
          and all(run['stages'].get(s, {}).get('status') == 'completed' for s in ('evidence_assembler','omission_auditor'))
          and any(k in run.get('research_claims', {}) and n.get('kind') == 'coordinator'
                  and n.get('status') == 'completed' and not n.get('historical')
                  and n.get('stage') == 'evidence_verifier' for k,n in run.get('activities', {}).items())):
        state = 'awaiting_verifier'
    elif run.get('execution_status') == 'prepared':
        state = 'prepared'
    else:
        state = 'running' if status in {'running', 'blocked'} else status
    from review_correction import continuation_already_started, current
    c = current(run)
    if c and state not in {'cancelled', 'abandoned', 'historical', 'completed', 'awaiting_approval'}:
        own_state = 'stage:evidence_verifier:' + c['original_binding']['lease_id']
        unrelated = [b for b in unresolved if b['id'] != c['blocker_id']
                     and not (b['id'] == own_state and c['status'] == 'queued')]
        # A rejected assignment holds its own task only. The operator can
        # subsequently supply a candidate or start preflight manually.
        def dispatch_holds(task, dispatch):
            if dispatch['state'] != 'rejected':
                return dispatch['state'] == 'committed'
            if not run.get('supervisor_version'):
                return True
            if task == 'correct':
                return c['status'] == 'queued'
            return c['status'] == 'accepted' and not continuation_already_started(run)

        dispatch_hold = any(dispatch_holds(task, d) for task, d in c['dispatches'].items())
        if c['status'] in {'queued', 'verifying'} and not unrelated and not dispatch_hold and not run.get('restore_reconciliation_required'):
            state = 'running_progress_warning' if warning else 'running_correcting_evidence'
        elif c['status'] == 'held' or dispatch_hold:
            state = 'blocked'
        if run.get('evidence_correction', {}).get('escalation'):
            state = 'blocked'
    if run.get('supervisor_version'):
        for blocker in unresolved:
            route, guidance = resolution_route(run, blocker, c)
            blocker.update(resolution_route=route, next_step=guidance)
    from review_infrastructure import ACTIVE, boundary
    task = run.get('infrastructure_recovery')
    if task and task['state'] in ACTIVE and not boundary(run):
        state = 'paused_infrastructure'
    result = dict(presentation_status=state, presentation_label=LABELS.get(state, state),
                  unresolved_blockers=unresolved, active_work_count=len(active), progress_warning_nodes=warning)
    if validation_stage.get('lease_id'):
        result['validation_phase_ids'] = list(members)
    if validation:
        result['validation_context'] = validation
    return result
