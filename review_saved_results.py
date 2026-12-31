"""Read actual committed Work results; caller supplies the protected DB read.

Shared by bounded evidence amendments and administrative replacement.
"""
import copy
import json
from datetime import datetime


def require_unsaved(conn, run):
    """Require reconciliation before any mutation of a committed review.

    Caller holds archive lock then operations writer transaction, matching the
    Work submission lock order. Missing attribution/time is held conservatively.
    """
    from review_runs import RunConflict
    def obj(value):
        try:
            value = json.loads(value or '{}')
        except (ValueError,TypeError):
            return {}
        return value if isinstance(value,dict) else {}
    def recorded_at(value):
        try:
            stamp = datetime.fromisoformat(value.replace('Z','+00:00'))
            return stamp.timestamp() if stamp.tzinfo is not None else None
        except (ValueError,TypeError,AttributeError):
            return None
    proposal = run.get('stages', {}).get('scenario_validation', {}).get('proposal', {})
    approved = (proposal.get('submission_hash') if run.get('supervisor_version')
                and proposal.get('decision', {}).get('outcome') == 'approve' else None)
    versions = conn.execute("""SELECT v.id,v.created_at,v.agent_submission_hash,v.agent_submission_preview_json,v.raw_ai_response
        FROM analysis_versions v JOIN analysis_roots r ON r.id=v.analysis_root_id
        WHERE r.symbol=? AND (v.agent_submission_hash IS NOT NULL
            OR (? AND v.agent_submission_preview_json IS NOT NULL))""",
        (run['symbol'], bool(run.get('supervisor_version')))).fetchall()
    overlays = conn.execute("""SELECT e.id,e.created_at,e.analysis_version_id,e.agent_submission_preview_json
        FROM analysis_external_scenarios e JOIN analysis_versions v ON v.id=e.analysis_version_id
        JOIN analysis_roots r ON r.id=v.analysis_root_id
        WHERE r.symbol=? AND e.agent_submission_hash IS NOT NULL""", (run['symbol'],)).fetchall()
    for kind,rows in [('version',versions),('external set',overlays)]:
        for row in rows:
            # The approved request hash includes the run ID. A damaged preview
            # must never override this independent evidence of a committed save.
            preview = obj(row['agent_submission_preview_json'])
            if kind == 'version' and approved and approved in (row['agent_submission_hash'], preview.get('submission_hash')):
                raise RunConflict(f'Committed Work version {row["id"]} matches the approved submission. Reconcile it first')
            raw = obj(row['raw_ai_response']) if kind=='version' else {}
            binding = preview.get('work_review_run_id',raw.get('work_review_run_id'))
            if isinstance(binding,str) and binding:
                if binding != run['id']:
                    continue
                raise RunConflict(f'Committed Work {kind} {row["id"]} exists for this review; reconcile its save/readback before changing review inputs or abandoning it')
            if kind == 'version' and row['agent_submission_hash'] is None:
                # A preview without a submission hash is relevant only when
                # explicitly attributed to this run (checked above).
                continue
            base = preview.get('base_version_id',raw.get('base_version_id')) if kind=='version' else row['analysis_version_id']
            when = recorded_at(row['created_at'])
            if base is not None and base != run['base_version_id']:
                continue
            if when is not None and when < run['created_at']:
                continue
            # Older unbound results cannot safely be attributed to another
            # author. Keep the existing run and its exact save replay usable.
            raise RunConflict(f'Unattributed committed Work {kind} {row["id"]} may belong to this review; reconcile it before changing review inputs or abandoning it')


def company_reviews(c, symbol):
    # Journal insertion order is stable. updated_at also changes for legitimate
    # historical system observations and must never select a superseded review.
    rows = c.execute('SELECT data FROM work_review_runs WHERE symbol=? ORDER BY rowid DESC', (symbol,)).fetchall()
    from review_runs import RunConflict
    runs = {r['id']:r for r in (json.loads(row[0]) for row in rows)}
    from review_infrastructure import ACTIVE
    held = [r for r in runs.values() if not r.get('abandonment') and
            r['status'] not in {'cancelled', 'completed'} and
            r.get('infrastructure_recovery', {}).get('state') in ACTIVE]
    if held:
        raise RunConflict('Infrastructure recovery hold: reconcile original host before Work submission')
    return runs


def require_current_review(runs, supplied, base_version_id):
    """Validate journal identity independently of permission to write a valuation."""
    from review_runs import RunConflict
    run = runs.get(supplied) if isinstance(supplied,str) else None
    active = [r for r in runs.values() if r['status'] not in {'cancelled','completed'}]
    current = active[0] if active else next(iter(runs.values()),None)
    if (not run or current is None or run['id'] != current['id'] or run.get('abandonment')
            or run['status'] == 'cancelled' or run.get('restore_reconciliation_required')
            or run['base_version_id'] != base_version_id):
        raise RunConflict('Work submission requires the current unfinished review ID and matching Base; abandoned work cannot publish')
    return run


def check_supervised_versions(run, payload):
    from review_runs import RunConflict
    base = run['base_version_id']
    versions = (payload.get('base_version_id'), payload.get('expected_latest_version_id', base))
    if any(type(version) is not int or version != base for version in versions):
        raise RunConflict('Supervised version IDs must be integers matching the pinned Base')


def check_submission(c, symbol, payload):
    """Called while holding the operations transaction until submission finishes."""
    from review_runs import RunConflict
    runs = company_reviews(c, symbol)
    supplied = payload.get('work_review_run_id')
    if 'scenario_only_intent' in payload:
        # A *separate* saved-variable request retains the normal financial route.
        # Remove no historical publication, correction, replacement or active-work fence.
        from targeted_review import check_separate_intent
        check_separate_intent(runs, payload)
        runs = {k: r for k, r in runs.items() if not r.get('targeted')}
    fenced = any(r.get('abandonment') for r in runs.values())
    # Match the financial endpoint's accepted Base conversion before deciding
    # that an unbound request targets a different historical generation.
    try:
        requested_base = int(payload.get('base_version_id'))
    except (TypeError, ValueError, OverflowError):
        requested_base = None  # The ordinary financial validator rejects it.
    correction_tracked = any(r.get('evidence_correction', {}).get('cycles') and not r.get('abandonment')
        and (r['status'] not in {'cancelled', 'completed'} or
             (r['status'] == 'completed' and r.get('review_outcome') in {'dry_run_complete', 'awaiting_approval'}
              and r['base_version_id'] == requested_base)) for r in runs.values())
    economic_tracked = any(r.get('economic_contract') and not r.get('abandonment')
        and r['base_version_id'] == requested_base and r['status'] != 'cancelled' for r in runs.values())
    def separate_after_fresh_preview(run):
        # A completed read-only preview cannot authorize or permanently disable
        # a separately authorized unchanged-variable request. Keep every other fence.
        return ('scenario_only_intent' in payload and run.get('fresh') and run['status'] == 'completed'
                and run.get('save_required') is False and run.get('review_outcome') == 'dry_run_complete'
                and run.get('fresh_lineage') and not run.get('fresh_omission')
                and not run.get('restore_reconciliation_required'))

    supervised = any(r.get('supervisor_version') and not r.get('abandonment')
                     and not separate_after_fresh_preview(r)
                     and (r['status'] not in {'cancelled','completed'}
                          or r['base_version_id'] == requested_base)
                     for r in runs.values())
    if supplied is None and not fenced and not correction_tracked and not economic_tracked and not supervised:
        return  # Existing unbound Work submissions remain compatible elsewhere.
    run = require_current_review(runs, supplied, payload.get('base_version_id'))
    if run.get('supervisor_version'):
        check_supervised_versions(run, payload)
    # A new journal ID cannot downgrade the approval requirements for this Base.
    # Include cancelled and abandoned runs, even after a replacement is created.
    protected = any(r.get('supervisor_version') and r['base_version_id'] == requested_base
                    for r in runs.values())
    if protected and payload.get('dry_run') is not True:
        if not run.get('save_required'):
            raise RunConflict('Read-only review cannot publish on a supervised Base')
        if (not run.get('supervisor_version') and payload.get('mode') == 'new_version'
                and payload.get('key_variables') is not None):
            raise RunConflict('Full publication on this Base requires a supervised review and approval')
    return copy.deepcopy(run)
