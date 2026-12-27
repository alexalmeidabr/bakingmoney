"""Read-only execution projection; lifecycle records and journal age stay intact."""
import math


def execution_state(run, now, end, stage_names):
    # A reservation is waiting, not an execution. Retired attempts retain their
    # original starts so retry/invalidation cannot silently restart the clock.
    never_activated = {(record['binding']['stage'], record['binding']['lease_id'])
                       for record in run.get('reservation_reconciliations', [])
                       if record['action'] in {'cancel_reservation', 'reconcile_reservation'}}
    stages = [state for name, state in [*run.get('stages', {}).items(),
              *((entry['stage'], entry['state']) for entry in run.get('stage_history', []))]
              if (name, state.get('lease_id')) not in never_activated]
    activities = [node for node in run.get('activities', {}).values()
                  if node.get('kind') == 'agent' or node.get('stage') in stage_names
                  or node.get('status') == 'running'
                  or any(update.get('status') == 'running' for update in node.get('updates', []))]
    starts = []
    work_recorded = run['status'] == 'completed'
    unknown_start = False
    cutoff = end if end is not None else now
    for node in [*stages, *activities]:
        started = node.get('started_at')
        valid = type(started) in (int, float) and math.isfinite(started)
        # Post-close archival/trace work cannot begin or extend closed execution.
        if valid and end is not None and started > end:
            continue
        executed = (started is not None or node.get('execution_attempts', node.get('attempt', 0)) > 0
                    or node.get('status') in {'running', 'completed'})
        if not executed:
            continue
        work_recorded = True
        if valid and run['created_at'] <= started <= cutoff:
            starts.append(started)
        elif node.get('status') not in {'pending', 'reserved'}:
            # Missing/invalid historical starts remain unknown, never creation time.
            unknown_start = True
    started = min(starts) if starts and not unknown_start else None
    prepared = not work_recorded and run['status'] == 'running'
    elapsed = (0 if not work_recorded else None if started is None or
               (run['status'] in {'completed', 'cancelled'} and end is None) else cutoff - started)
    return dict(execution_status='prepared' if prepared else run['status'],
                execution_started_at=started, execution_elapsed_seconds=elapsed)
