"""Opt-in status projection. Full journals remain the authority for recovery."""
from copy import deepcopy

VERSION = 'review_status_v1'
RUN_FIELDS = ('supervisor_version', 'supervision', 'id', 'symbol', 'base_version_id', 'input_hashes', 'save_required', 'revision',
              'review_kind', 'parent_run_id', 'status', 'review_outcome', 'created_at',
              'updated_at', 'finished_at', 'elapsed_seconds', 'execution_status',
              'execution_started_at', 'execution_elapsed_seconds', 'warning_seconds',
              'blocked_seconds', 'restore_reconciliation_required', 'abandonment', 'replaces_run_id',
              'presentation_status', 'presentation_label', 'unresolved_blockers', 'active_work_count',
              'progress_warning_nodes', 'validation_context', 'total_elapsed_seconds', 'execution_time_quality',
              'execution_time_note', 'execution_excluded_seconds', 'execution_clock_running',
              'infrastructure_recovery', 'routing', 'full_intent')
NODE_FIELDS = ('status', 'health', 'attempt', 'execution_attempts', 'lease_id', 'agent_id',
               'input_hash', 'required_input_hash', 'stage', 'kind', 'phase', 'label',
               'message', 'failure_kind', 'reason', 'reserved_at', 'started_at',
               'progress_at', 'heartbeat_at', 'finished_at', 'no_progress_seconds',
               'saved_version_id', 'submission_hash', 'historical', 'retired_at',
               'recorded_status', 'elapsed_seconds', 'phase_running_seconds', 'presentation_status')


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
    if run.get('economic_contract'):
        result['economic_contract'] = {key: deepcopy(run['economic_contract'][key]) for key in (
            'version', 'contract_version', 'event_id', 'revision', 'adopted_at', 'manifest', 'document')}
    from review_correction import current
    correction = current(run)
    if correction:
        result['evidence_correction'] = {key: deepcopy(correction[key]) for key in (
            'id', 'status', 'reason', 'finding_id', 'path', 'verification_outcome') if key in correction}
    for group in ('stages', 'activities'):
        result[group] = {name: {k: deepcopy(node[k]) for k in NODE_FIELDS if k in node}
                         for name, node in (activities if group == 'activities' else run.get(group, {})).items()}
    return result
