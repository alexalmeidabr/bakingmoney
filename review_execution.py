"""Read-only execution projection; lifecycle records and journal age stay intact."""
import math


def execution_state(run, now, end, stage_names, closed_activity_updates=None):
    # A reservation is waiting, not an execution. Retired attempts retain their
    # original starts so retry/invalidation cannot silently restart the clock.
    never_activated = {(record['binding']['stage'], record['binding']['lease_id'])
                       for record in run.get('reservation_reconciliations', [])
                       if record['action'] in {'cancel_reservation', 'reconcile_reservation'}}
    stages = [state for name, state in [*run.get('stages', {}).items(),
              *((entry['stage'], entry['state']) for entry in run.get('stage_history', []))]
              if (name, state.get('lease_id')) not in never_activated]
    # Stage start/activation timestamps have explicit lifecycle meaning. Activity
    # started_at does not: record_activity also synthesizes it on direct closure.
    records = []
    for node in stages:
        if (node.get('started_at') is not None
                or node.get('execution_attempts', node.get('attempt', 0)) > 0
                or node.get('status') in {'running', 'completed'}):
            records.append((node.get('started_at'), node.get('status') not in {'pending', 'reserved'}))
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
              and (node.get('kind') == 'agent' or node.get('stage') in stage_names)):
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
