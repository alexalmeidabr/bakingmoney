"""Opt-in status projection. Full journals remain the authority for recovery."""
from copy import deepcopy

VERSION = 'review_status_v1'
RUN_FIELDS = ('id', 'symbol', 'base_version_id', 'input_hashes', 'save_required', 'revision',
              'review_kind', 'parent_run_id', 'status', 'review_outcome', 'created_at',
              'updated_at', 'finished_at', 'elapsed_seconds', 'execution_status',
              'execution_started_at', 'execution_elapsed_seconds', 'warning_seconds',
              'blocked_seconds', 'restore_reconciliation_required', 'abandonment', 'replaces_run_id')
NODE_FIELDS = ('status', 'health', 'attempt', 'execution_attempts', 'lease_id', 'agent_id',
               'input_hash', 'required_input_hash', 'stage', 'kind', 'phase', 'label',
               'message', 'failure_kind', 'reason', 'reserved_at', 'started_at',
               'progress_at', 'heartbeat_at', 'finished_at', 'no_progress_seconds',
               'saved_version_id', 'submission_hash', 'historical', 'retired_at',
               'recorded_status', 'elapsed_seconds')


def compact_status(run):
    # Full snapshots already normalize activity health and historical status at
    # one server observation time. Do not copy raw records or invent a new clock.
    activities = {node['id']: node for node in run.get('workflow', {}).get('nodes', [])
                  if node.get('origin') == 'activity'}
    if set(activities) != set(run.get('activities', {})):
        raise ValueError('Compact activity status requires the full normalized workflow snapshot')
    result = {k: deepcopy(run[k]) for k in RUN_FIELDS if k in run}
    result.update(view=VERSION, detail_url='/api/review-runs/' + run['id'],
                  scope='Status only; retrieve full detail for contracts, recovery and analytical validation.')
    from review_continuation import summary
    result['continuation'] = summary(run)
    for group in ('stages', 'activities'):
        result[group] = {name: {k: deepcopy(node[k]) for k in NODE_FIELDS if k in node}
                         for name, node in (activities if group == 'activities' else run.get(group, {})).items()}
    return result
