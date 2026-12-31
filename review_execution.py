"""Read-only execution projection; lifecycle records and journal age stay intact."""
import math


def lifecycle_events(connection, run):
    """All lifecycle timestamps, not the public last-100-event tail or contracts.

    Reading SQL projections avoids loading large immutable archive contracts into
    status responses. No telemetry or analytical event is added by a status read.
    """
    fields = dict(action='action', at='at', stage='stage', failure_kind='failure_kind',
        lease_id='lease_id', event_id='event_id',
        activity_id='activity.id', activity_status='activity.status', activity_stage='activity.stage',
        blocker_id='blocker.id', category='blocker.category', decision='decision',
        resolved_id='blocker_id', activity_target='activity_id')
    if run.get('supervisor_version'):
        fields.update(dispatch_id='dispatch_id', correction_id='correction_id')
    columns = ','.join("json_extract(data,'$." + path + "')" for path in fields.values())
    rows = connection.execute('SELECT revision,' + columns +
        ' FROM work_review_events WHERE run_id=? AND revision<=? ORDER BY revision',
        (run['id'], run['revision'])).fetchall()
    events = [dict(revision=row[0], **dict(zip(fields, row[1:]))) for row in rows]
    # Reconciliation events complete an existing lease. Preserve the
    # distinct journal actions but project completion for runtime and closure.
    for event in events:
        # Only an activity update owns the nested activity ID. Some clients
        # echo unrelated metadata on stage events, including older journals.
        if event['action'] != 'activity':
            event['activity_id'] = None
        if event['action'] != 'recover_output':
            event['activity_target'] = None
        if event['action'] in {'reconcile_validation', 'reconcile_save', 'reconcile_readback'}:
            event['action'] = 'complete'
        if event['action'] == 'targeted_final' and event['decision'] in ('no_change', 'supplement_only'):
            event['action'] = 'challenge_decision'
    return events


def runtime_accounting(run, now, end, origin, events):
    """One wall-clock execution span, minus recorded inactive/approval intervals.

    Parallel authors are states, never durations to sum. A stale signal is not a
    pause. Explicit work/recovery resumes the same accumulator. Observation times
    bound the accounting; they do not reconstruct an earlier actual host outage.
    """
    started = origin['execution_started_at']
    elapsed = origin['execution_elapsed_seconds']
    total = run.get('elapsed_seconds')
    if run.get('presentation_status') == 'failed' and end is None:
        failures = [state.get('finished_at') for state in
                    [*run.get('stages', {}).values(), *run.get('activities', {}).values()]
                    if state.get('status') == 'failed' and not state.get('historical')]
        valid = all(type(at) in (int, float) and math.isfinite(at) and
                    run['created_at'] <= at <= now for at in failures)
        total = max(failures) - run['created_at'] if failures and valid else None
    quality, note = 'recorded', 'Based on recorded lifecycle transitions; unrecorded host/queue time is unknown.'
    if elapsed is None:
        return dict(total_elapsed_seconds=total, execution_time_quality='unavailable',
            execution_time_note='Historical execution start/end is missing or the clock is inconsistent.',
            execution_excluded_seconds=None, execution_clock_running=False)
    if started is None:  # Prepared or closed without ever executing.
        return dict(total_elapsed_seconds=total, execution_time_quality=quality,
            execution_time_note=note, execution_excluded_seconds=0, execution_clock_running=False)
    cutoff = end if end is not None else now
    relevant = []
    final = 'readback' if run.get('save_required') else 'scenario_validation'
    closed = False
    for event in events:
        if closed:
            break
        relevant.append(event)
        closed = (event['action'] in {'cancel', 'abandon_and_replace'} or
            event['action'] == 'complete' and event['stage'] == final or
            event['action'] == 'challenge_decision' and event['decision'] in {'no_change', 'supplement_only'})
    expected = list(range(1, (relevant[-1]['revision'] if relevant else run.get('revision', 0)) + 1))
    if ([e['revision'] for e in relevant] != expected or not relevant or
            not closed and relevant[-1]['revision'] != run.get('revision', 0)):
        # A first-start-to-end span is not an actual-execution measurement when
        # the historical pause/resume sequence is incomplete.
        return dict(execution_elapsed_seconds=None, total_elapsed_seconds=total,
            execution_time_quality='unavailable', execution_time_note='Historical lifecycle events are incomplete; execution runtime is unavailable.',
            execution_excluded_seconds=None, execution_clock_running=False)
    active, held = set(), set()
    pending_recoveries = {}
    cycles = run.get('evidence_correction', {}).get('cycles', [])
    held_assessments = {
        cycle['id'] for cycle in cycles if cycle.get('assessment') and (
            cycle['status'] == 'held' or cycle.get('supersession', {}).get('prior_status') == 'held')
    }
    inactive_latch = False
    infrastructure_hold = False
    approval = False
    excluded = 0
    cursor = started
    previous = run['created_at']
    failed_at = None
    for event in relevant:
        at, action, stage = event['at'], event['action'], event['stage']
        if type(at) not in (int, float) or not math.isfinite(at) or at < previous or at > cutoff:
            return dict(execution_elapsed_seconds=None, total_elapsed_seconds=total,
                execution_time_quality='unavailable', execution_time_note='Recorded lifecycle clock is inconsistent.',
                execution_excluded_seconds=None, execution_clock_running=False)
        previous = at
        if at >= started:
            if infrastructure_hold or (held or inactive_latch or approval) and not active:
                excluded += at - cursor
            cursor = at
        key = 'activity:' + event['activity_id'] if event['activity_id'] else 'stage:' + str(stage)
        if run.get('supervisor_version'):
            # A dispatch claim alone proves no delivery. A late receipt after
            # another interruption must not restart the superseded interval.
            if action == 'recovery_dispatch':
                pending_recoveries[stage] = event['dispatch_id']
            elif action == 'recovery_dispatch_receipt':
                dispatch = pending_recoveries.pop(stage, None)
                if (dispatch and dispatch == event['dispatch_id']
                        and run.get('recovery_dispatches', {}).get(dispatch, {}).get('state') == 'accepted'):
                    action = 'recover_output'
            elif action == 'correction_verification' and event['correction_id'] in held_assessments:
                action, stage, key = 'block', 'evidence_verifier', 'stage:evidence_verifier'
            if action in {'block', 'fail', 'classify_blocker', 'complete'}:
                pending_recoveries.pop(stage, None)
        if action == 'infrastructure_pause':
            infrastructure_hold = True
        elif action == 'infrastructure_resolve':
            infrastructure_hold = False
        correction_records = [*run.get('evidence_correction', {}).get('cycles', []),
                              run.get('evidence_correction', {}).get('escalation', {})]
        if any(c.get('trigger_event_id') == event['event_id'] for c in correction_records):
            pending_recoveries.pop('evidence_verifier', None)
            active.discard('stage:evidence_verifier'); held.add('stage:evidence_verifier'); inactive_latch = True
        if action in {'start', 'activate', 'recover_output', 'recover_legacy_output'}:
            if event.get('activity_target'):
                key = 'activity:' + event['activity_target']
            active.add(key)
            held.discard(key)
            inactive_latch = False
            failed_at = None
            # Recovering a related graph activity does not start the actual save.
            if stage in {'save', 'readback'} and not (run.get('supervisor_version') and event.get('activity_target')):
                approval = False
        elif action == 'activity':
            state = event['activity_status']
            if state == 'running':
                # Timed recovery activity contributes while running, but does
                # not clear the interrupted run's pause after that activity ends.
                active.add(key); held.discard(key); failed_at = None
            elif state in {'completed', 'cancelled', 'blocked', 'failed'}:
                active.discard(key)
                if state in {'blocked', 'failed'}:
                    held.add(key); inactive_latch = True
                    if state == 'failed' and not active: failed_at = at
                elif run.get('supervisor_version'):
                    # Explicitly closing an operational interruption retires
                    # its hold. A real work start still has to clear the latch.
                    activity = run['activities'][event['activity_id']]
                    if activity.get('failure', {}).get('kind') != 'analytical_validation':
                        held.discard(key)
        elif action in {'block', 'fail', 'classify_blocker'}:
            active.discard(key); held.add(key); inactive_latch = True
            if event['category'] == 'infrastructure_interruption' or event['failure_kind'] == 'infrastructure_interruption':
                quality = 'estimated'
                note = ('Estimated from recorded lifecycle observations. Actual host outage boundaries and recovery work before its first recorded signal are unknown.')
            if action == 'fail' and not active: failed_at = at
        elif action == 'complete':
            active.discard(key)
            if stage == 'scenario_validation':
                approval = True
        elif action == 'resolve_blocker':
            # Resolving a cause neither resumes its still-blocked invocation nor
            # records a coordinator execution interval. Only explicit running
            # work, activation or verified output recovery can resume that clock.
            pass
        elif (action in {'retry', 'invalidate', 'evidence_amendment', 'correction_candidate'}
              or run.get('supervisor_version') and action == 'cancel_reservation'):
            from review_continuation import descendants
            from review_runs import STAGES
            # A material amendment retires every stage, even when a client
            # includes the coordinator's stage on the journal event.
            reset_all = stage in (None, 'all') or (run.get('supervisor_version') and action == 'evidence_amendment')
            affected = (descendants('evidence_verifier', STAGES) if action == 'correction_candidate' else
                        set(STAGES) if reset_all else
                        {stage} if action in {'retry', 'cancel_reservation'} else descendants(stage, STAGES))
            if approval and 'scenario_validation' in affected:
                # The previous validated candidate no longer awaits approval.
                # Retain the pause until actual execution resumes; subsequent
                # interstage work must not inherit the superseded approval wait.
                approval = False
                inactive_latch = True
            active = {k for k in active if not k.startswith('stage:') or k[6:] not in affected}
            held = {k for k in held if not k.startswith('stage:') or k[6:] not in affected}
            # Use preserve_attempts' original retirement markers. Its closure
            # includes dependencies and file handoffs, not just explicit stages.
            # Activity IDs are immutable per invocation and cannot be reused.
            retired = {'activity:' + id for id, node in run.get('activities', {}).items()
                       if node.get('historical') and node.get('retired_at') == at}
            active -= retired; held -= retired
            if action == 'invalidate' and stage == 'all':
                active.clear(); held.clear()  # retire_all also includes unbound activities.
        elif action in {'cancel_reservation', 'reconcile_reservation'}:
            active.discard(key)
    paused = bool(infrastructure_hold or (held or inactive_latch or approval) and not active)
    if paused:
        excluded += cutoff - cursor
    if failed_at is not None and run.get('presentation_status') == 'failed' and end is None:
        # Failure is resumable in the legacy journal. Freeze the displayed clock
        # until an explicit work event; a later recovery retains wall-clock age.
        total = max(0, failed_at - run['created_at'])
    return dict(execution_elapsed_seconds=max(0, elapsed - excluded), total_elapsed_seconds=total,
        execution_time_quality=quality, execution_time_note=note,
        execution_excluded_seconds=excluded, execution_clock_running=not paused and end is None)


def stage_start_records(run, names=None):
    # A reservation is waiting, not an execution. Retired attempts retain their
    # original starts so retry/invalidation cannot silently restart the clock.
    never_activated = {(record['binding']['stage'], record['binding']['lease_id'])
                       for record in run.get('reservation_reconciliations', [])
                       if record['action'] in {'cancel_reservation', 'reconcile_reservation'}}
    stages = [state for name, state in [*run.get('stages', {}).items(),
              *((entry['stage'], entry['state']) for entry in run.get('stage_history', []))]
              if (names is None or name in names) and (name, state.get('lease_id')) not in never_activated]
    for node in stages:
        if (node.get('started_at') is not None
                or node.get('execution_attempts', node.get('attempt', 0)) > 0
                or node.get('status') in {'running', 'completed'}):
            yield node.get('started_at'), node.get('status') not in {'pending', 'reserved'}


def execution_state(run, now, end, stage_names, closed_activity_updates=None):
    # Stage start/activation timestamps have explicit lifecycle meaning. Activity
    # started_at does not: record_activity also synthesizes it on direct closure.
    records = list(stage_start_records(run))
    for name, node in run.get('activities', {}).items():
        updates, status = node.get('updates', []), node.get('status')
        if closed_activity_updates is not None:
            if name not in closed_activity_updates:
                continue  # This activity was first recorded after journal closure.
            updates = closed_activity_updates[name]
            status = updates[-1]['status']
            if updates[0]['status'] is None:
                records.append((None, True))  # Imported activity-origin gap.
                continue
        running = [update.get('at') for update in updates if update.get('status') == 'running']
        if running:
            # Use the first running event in journal order, not a synthetic block/
            # closure timestamp or a later progress event after clock rollback.
            records.append((running[0], True))
        elif status == 'running':
            # Older running activity records may predate the update history.
            records.append((node.get('started_at') if not updates else None, True))
        elif (status in {'completed', 'failed', 'blocked'}
              and (node.get('kind') == 'agent' or (isinstance(node.get('stage'), str) and node['stage'] in stage_names))):
            records.append((None, True))  # Work recorded; original start unknown.
        # A never-running pending/cancelled activity and standalone administrative
        # completion are not execution, even if the producer assigned started_at.
    starts = []
    work_recorded = run['status'] == 'completed'
    unknown_start = False
    inconsistent_clock = False
    cutoff = end if end is not None else now
    for started, missing_is_unknown in records:
        work_recorded = True
        valid = type(started) in (int, float) and math.isfinite(started)
        if valid and run['created_at'] <= started:
            starts.append(started)
            if started > cutoff:
                inconsistent_clock = True
        elif missing_is_unknown:
            # Missing/invalid historical starts remain unknown, never creation time.
            unknown_start = True
    started = min(starts) if starts and not unknown_start else None
    prepared = not work_recorded and run['status'] == 'running'
    elapsed = (0 if not work_recorded else None if started is None or inconsistent_clock or
               (run['status'] in {'completed', 'cancelled'} and end is None) else cutoff - started)
    return dict(execution_status='prepared' if prepared else run['status'],
                execution_started_at=started, execution_elapsed_seconds=elapsed)


def closed_activity_updates(connection, run):
    """Use immutable closure event order, even after clock rollback."""
    if run['status'] not in {'completed', 'cancelled'} or not run.get('activities'):
        return None
    final = 'readback' if run['save_required'] else 'scenario_validation'
    closed = connection.execute("""SELECT revision FROM work_review_events
        WHERE run_id=? AND revision<=? AND (
            json_extract(data,'$.action') IN ('cancel','abandon_and_replace') OR
            (json_extract(data,'$.action') IN ('complete','reconcile_validation','reconcile_readback')
             AND json_extract(data,'$.stage')=?) OR
            (json_extract(data,'$.action') IN ('challenge_decision','targeted_final') AND
             json_extract(data,'$.decision') IN ('no_change','supplement_only')))
        ORDER BY revision DESC LIMIT 1""", (run['id'], run['revision'], final)).fetchone()
    if closed is None:
        return None  # Historical closure evidence missing; retain unknowns.
    rows = connection.execute("""SELECT json_extract(data,'$.activity.id'),
            json_extract(data,'$.activity.status'), json_extract(data,'$.at')
        FROM work_review_events WHERE run_id=? AND revision<=?
            AND json_extract(data,'$.action')='activity'
        ORDER BY revision""", (run['id'], closed[0])).fetchall()
    updates = {}
    for name, status, at in rows:
        history = updates.setdefault(name, [])
        prior_status = history[-1]['status'] if history else None
        history.append(dict(status=status if status is not None else prior_status, at=at))
    return updates
