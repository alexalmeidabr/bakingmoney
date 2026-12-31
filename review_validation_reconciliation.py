"""One explicit closure of a sealed, read-only validation after a JSON transport mismatch."""
import review_continuation as continuation
from review_preparation import _json
from review_recovery import check_file, same_binding
from review_runs import RunConflict, STAGES
from review_workflow import receipt

STAGE = 'scenario_validation'
VERSION = 'review_validation_reconciliation_v1'


def candidate(run):
    """Journal shape only. Never authorize execution from recovery guidance."""
    from work_supervisor import VERSION as supervisor_version, global_hold
    state = run['stages'].get(STAGE, {})
    if (run.get('supervisor_version') != supervisor_version or run.get('save_required') is not False
            or run.get('review_kind') != 'full' or global_hold(run)
            or run.get('continuation', {}).get('policy_version') != continuation.VERSION
            or state.get('status') != 'blocked' or not state.get('lease_id')
            or not state.get('output_contract') or not state.get('checkpoint', {}).get('manifest')
            or state.get('failure') or state.get('proposal') or state.get('artifacts')
            or any(d['binding']['stage'] == STAGE for d in run.get('recovery_dispatches', {}).values())
            or any(run['stages'][s]['status'] != 'pending' or run['stages'][s]['attempt']
                   for s in ('save', 'readback'))
            or any(not a.get('historical') and (a.get('status') != 'completed' or
                   a.get('stage') == STAGE and a.get('finished_at', 0) > state['finished_at'])
                   for a in run.get('activities', {}).values())):
        return None
    pending = [b for b in run.get('blockers', {}).values() if b['status'] != 'resolved']
    if len(pending) != 1:
        return None
    blocker = pending[0]
    if any(b is not blocker and b.get('stage') == STAGE and b.get('lease_id') == state['lease_id']
           for b in run.get('blockers', {}).values()):
        return None
    if (blocker['status'] == 'open' and blocker['category'] == 'unsupported_contract'
            and blocker['stage'] == STAGE and blocker['lease_id'] == state['lease_id']
            and blocker['created_at'] == state.get('finished_at') and len(blocker['evidence']) == 3):
        return blocker
    return None


def _check_history(journal, run, blocker, doc):
    """Bound the rejected request by the committed events around it."""
    from review_proposal import fingerprint

    rejected = doc['expected_revision']
    if journal.execute('SELECT 1 FROM work_review_events WHERE run_id=? AND event_id=?',
                       (run['id'], doc['rejected_event_id'])).fetchone():
        raise RunConflict('The reported rejection is already committed')
    rows = journal.execute("""
        SELECT revision, json_extract(data, '$.action'), json_extract(data, '$.blocker.id')
        FROM work_review_events WHERE run_id=? AND json_extract(data, '$.stage')=?
            AND json_extract(data, '$.lease_id')=?
            AND (json_extract(data, '$.action')!='checkpoint_assignment'
                 OR coalesce(json_extract(data, '$.activity_id'), '')='')
            AND json_extract(data, '$.action') IN ('checkpoint_assignment','classify_blocker','block','fail')
        ORDER BY revision
    """, (run['id'], STAGE, blocker['lease_id'])).fetchall()
    if (len(rows) != 2 or rows[0][1] != 'checkpoint_assignment' or rows[0][0] > rejected
            or rows[1][1] != 'classify_blocker' or rows[1][2] != blocker['id']
            or rows[1][0] != rejected + 1):
        raise RunConflict('Rejected completion must follow this checkpoint and precede its sole blocker')

    # A restored snapshot and archive can agree even when the journal was
    # partially restored. Check the original events under the same writer lock.
    state = run['stages'][STAGE]
    original = {k: blocker[k] for k in ('id', 'category', 'owner', 'reason', 'remediation',
                                         'completion_criteria', 'evidence')}
    expected = rows[0][0]
    for rev, event_id, digest, raw in journal.execute("""
            SELECT revision, event_id, digest, data FROM work_review_events
            WHERE run_id=? AND revision>=? ORDER BY revision
            """, (run['id'], expected)):
        record = _json(raw.encode())
        at = record.pop('at', None)
        if (rev != expected or record.pop('revision', None) != rev
                or record.get('expected_revision') != rev - 1 or record.get('event_id') != event_id
                or fingerprint(record) != digest):
            raise RunConflict('Incomplete or inconsistent validation event history')
        if rev == rows[0][0] and (at != state['checkpoint']['verified_at']
                                 or not same_binding(record.get('files'), state['output_bundle']['files'])):
            raise RunConflict('Journal checkpoint differs from the sealed validation bundle')
        if rev == rejected + 1 and (at != blocker['created_at']
                                    or not same_binding(record.get('blocker'), original)):
            raise RunConflict('Journal classification differs from the original validation blocker')
        expected += 1
    if expected != run['revision'] + 1:
        raise RunConflict('Validation history does not reach the current revision')


def prepare(store, run, event, now, journal):
    """Derive a completion only inside the journal transaction, before the usual gates."""
    if set(event) != {'action', 'stage', 'event_id', 'expected_revision', 'lease_id', 'blocker_id',
                     'manifest', 'diagnostic', 'reason'} or event['stage'] != STAGE:
        raise ValueError('Provide only the original validation lease, blocker, manifest, diagnostic and reason')
    blocker = candidate(run)
    if not blocker or blocker['id'] != event['blocker_id'] or blocker['lease_id'] != event['lease_id']:
        raise RunConflict('Require the sole current blocked read-only validation and original lease')
    state = run['stages'][STAGE]
    bundle = state.get('output_bundle', {})
    manifest = receipt(event['manifest'])
    pin = receipt(event['diagnostic'])
    if (not store.archive or manifest != state['checkpoint']['manifest'] or manifest != bundle.get('manifest')
            or pin not in blocker['evidence'] or pin in bundle['files']):
        raise RunConflict('Original checkpoint and blocker diagnostic required')
    if check_file(store.archive, run, run['continuation']['document']) != continuation.policy_document():
        raise RunConflict('Restore the original supported continuation policy')
    doc = _json(check_file(store.archive, run, pin))
    if (not isinstance(doc, dict) or doc.get('run_id') != run['id'] or doc.get('stage') != STAGE
            or type(doc.get('status_code')) is not int or doc['status_code'] != 409
            or doc.get('error') != 'Archived preview differs from current dry run'
            or type(doc.get('expected_revision')) is not int
            or not 0 < doc['expected_revision'] < run['revision']
            or not isinstance(doc.get('rejected_event_id'), str) or not doc['rejected_event_id'].strip()
            or len(doc['rejected_event_id']) > 100
            or doc['rejected_event_id'] == event['event_id']):
        raise RunConflict('Expected the original rejected preview comparison diagnostic')
    _check_history(journal, run, blocker, doc)
    request, preview = receipt(doc.get('request')), receipt(doc.get('preview'))
    roles = {item['path']: item['kind'] for item in state['output_contract']['outputs']}
    for original, role in ((request, 'output'), (preview, 'companion')):
        if (roles.get(original['path']) != role or original not in bundle['files']
                or original not in blocker['evidence']):
            raise RunConflict('Diagnostic must identify both sealed validation originals')
    audit = dict(version=VERSION, event_id=event['event_id'], blocker_id=blocker['id'],
                 diagnostic=pin, manifest=manifest, blocked_at=blocker['created_at'], reconciled_at=now,
                 transport_submission_hash=doc.get('submission_hash'))
    # Neither change is persisted unless the complete transition (including
    # archive, provenance and deterministic preview checks) also succeeds.
    continuation.transition(store, run, dict(event, action='resolve_blocker',
                                             evidence=blocker['evidence']), now, STAGES)
    state['status'] = 'running'
    completion = dict(action='complete', stage=STAGE, event_id=event['event_id'], lease_id=state['lease_id'],
                      artifacts=bundle['files'], proposal=dict(request=request, preview=preview),
                      message='Reconciled the original read-only preview')
    return completion, audit


def compare_transport(payload, actual, archived, audit):
    """Prove both fingerprints without substituting a transformed analytical input."""
    from review_proposal import fingerprint
    converted = 0

    def delivered(value):
        nonlocal converted
        if isinstance(value, dict):
            return {k: delivered(v) for k, v in value.items()}
        if isinstance(value, list):
            return [delivered(v) for v in value]
        if type(value) in (float, int) and abs(value) > 2**53 - 1:
            raise RunConflict('Unsafe transport number')
        if type(value) is float and value.is_integer():
            converted += 1
            return int(value)
        return value

    submission = {k: v for k, v in payload.items() if k != 'dry_run'}
    original = fingerprint(submission)
    wire = fingerprint(delivered(submission))
    if (not converted or original == wire or actual.get('submission_hash') != original
            or archived.get('submission_hash') != wire or audit['transport_submission_hash'] != wire):
        raise RunConflict('Cannot reproduce both submission fingerprints from integral JSON delivery')
    audit.update(converted_numbers=converted, original_submission_hash=original)
    # Only the proven hash is accounted for. The caller still compares every
    # other field of the preview and verifies authors against the original.
    return dict(archived, submission_hash=original)
