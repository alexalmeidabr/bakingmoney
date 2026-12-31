"""Explicit abandonment fences old Work publications; it never stops a host."""
import hashlib
import json
import re

from evaluation_archive import LOCK
from review_saved_results import company_reviews, require_current_review
# Preserve the existing import path for callers validating Work submissions.
from review_saved_results import check_submission as check_submission

VERSION = 'review_replacement_v1'


def check_news_publication(c, symbol, story_id, body):
    # News and review journals share the operations database. Recheck under the
    # News writer transaction, so replacement cannot pass a stale lineage check.
    run_id = body.get('review_run_id')
    if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='work_review_runs'").fetchone():
        row = c.execute('SELECT data FROM work_review_runs WHERE id=?', (run_id,)).fetchone()
        if row and json.loads(row[0]).get('targeted'):
            run = json.loads(row[0])
            t = run['targeted']
            if (t['intent'] != 'news' or t['issue_id'] != story_id or run['symbol'] != symbol
                    or body.get('base_version_id') != run['base_version_id']
                    or body.get('expected_revision', 0) < t['revision'] or body.get('saved_version_id') is not None):
                raise ValueError('Targeted news must preserve the reviewed story, revision, Base and read-only status')
            # Only workflow updates may carry the decision forward. Check the
            # entire intervening history so a stale writer cannot undo new facts.
            rows = c.execute("""SELECT revision,digest,data,overview FROM news_story_revisions
                                WHERE symbol=? AND story_id=? AND revision>=? ORDER BY revision""",
                             (symbol, story_id, t['revision']))
            original = rows.fetchone()
            if not original or original[0] != t['revision'] or original[1] != run['story_digest']:
                raise ValueError('Restore the original targeted news revision')
            from company_news import disclosure
            material = json.loads(original[3])['material_at']
            base = run['base_version_id']
            pinned = disclosure(json.loads(original[2]), material, base)
            if (disclosure(body, material, base) != pinned or any(
                    disclosure(json.loads(r[2]), json.loads(r[3])['material_at'], base) != pinned for r in rows)):
                raise ValueError('A changed disclosure requires its own targeted decision')
        if row and json.loads(row[0]).get('abandonment'):
            raise ValueError('Abandoned review publications are historical; late News cannot publish')
        # A full replacement snapshot must not erase the old story's fence by
        # omitting its optional lineage field. Inspect immutable history too:
        # older clients may already have omitted it in an intermediate revision.
        abandoned_history = c.execute("""SELECT 1 FROM news_story_revisions n
            JOIN work_review_runs r ON r.id=json_extract(n.data,'$.review_run_id')
            WHERE n.symbol=? AND n.story_id=? AND json_extract(r.data,'$.abandonment') IS NOT NULL
            LIMIT 1""", (symbol,story_id)).fetchone()
        if abandoned_history:
            require_current_review(company_reviews(c, symbol), run_id, body.get('base_version_id'))


def replace(store, run_id, body, validate_new=None, validate_old=None):
    from review_runs import RunConflict, TERMINAL
    allowed = {'event_id', 'expected_revision', 'reason', 'acknowledge_unverified_workers', 'replacement'}
    if not isinstance(body, dict) or set(body) != allowed:
        raise ValueError('Complete explicit replacement request required')
    event_id = body['event_id']
    if not isinstance(event_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,100}', event_id):
        raise ValueError('Stable replacement event ID required')
    if (body['acknowledge_unverified_workers'] is not True or not isinstance(body['reason'], str)
            or not 1 <= len(body['reason'].strip()) <= 2000):
        raise ValueError('Reason and acknowledgement that external workers are not stopped required')
    fingerprint = hashlib.sha256(json.dumps(body, sort_keys=True, allow_nan=False).encode()).hexdigest()
    with LOCK, store.connect() as c:
        c.execute('BEGIN IMMEDIATE')
        row = c.execute('SELECT data FROM work_review_runs WHERE id=?', (run_id,)).fetchone()
        if not row:
            raise KeyError('Review run not found')
        old = json.loads(row[0])
        replay = c.execute('SELECT digest FROM work_review_events WHERE run_id=? AND event_id=?', (run_id,event_id)).fetchone()
        if replay:
            if replay[0] != fingerprint or old.get('abandonment',{}).get('event_id') != event_id:
                raise RunConflict('Replacement event ID belongs to different content')
            return dict(abandoned=store.get(run_id), replacement=store.get(old['abandonment']['replacement_run_id']))
        if type(body['expected_revision']) is not int or old['revision'] != body['expected_revision']:
            raise RunConflict('Review changed; refresh before abandoning it')
        if old['status'] in TERMINAL or old['stages']['save'].get('status') == 'completed':
            raise RunConflict('Only an unfinished unsaved review can be abandoned and replaced')
        from review_correction import check_dispatch_certainty
        check_dispatch_certainty(old)
        spec = body['replacement']
        required = {'run_id','symbol','base_version_id','input_hashes','review_kind','save_required'}
        if (not isinstance(spec,dict) or set(spec) - {'supervised', 'full_intent', 'fresh'} != required
                or spec.get('symbol') != old['symbol'] or spec.get('save_required') is not False
                or not isinstance(spec.get('run_id'),str)
                or re.fullmatch(r'[A-Za-z0-9_-]{1,100}',spec['run_id']) is None
                or spec.get('run_id') == run_id):
            raise ValueError('A distinct same-company read-only replacement specification is required')
        spec = dict(spec)
        full_intent = spec.pop('full_intent', None)
        fresh = spec.pop('fresh', None)
        if bool(old.get('fresh')) != bool(fresh):
            raise RunConflict('Preserve the review route at replacement. Never downgrade isolated work')
        new = store._prepare_run(**spec, parent_run_id=run_id)
        from targeted_review import admit
        if old.get('targeted'):
            raise RunConflict('Targeted decisions cannot be relabeled through replacement')
        # A newer saved Base may have no prior journals in its admission history.
        if old.get('full_intent') and (not isinstance(full_intent, dict) or
                full_intent.get('authorization_id') == old['full_intent']['authorization_id']):
            raise RunConflict('Obtain fresh authorization for the replacement full review')
        admit(store, c, new, None, full_intent, replacing_full=old.get('review_kind', 'full') == 'full')
        if fresh:
            from fresh_review import admit as fresh_admit
            fresh_admit(store, new, fresh, replacement=True)
        if c.execute('SELECT 1 FROM work_review_runs WHERE id=?', (new['id'],)).fetchone():
            raise RunConflict('Replacement ID already exists; choose a fresh ID')
        store.check_archive_slot(c, new, replacing_supervised=bool(old.get('supervisor_version')))
        if validate_old:
            validate_old(old)
        if validate_new:
            validate_new(new)
        now = store.clock()
        old.update(status='cancelled', review_outcome='abandoned', finished_at=now, updated_at=now,
                   revision=old['revision']+1)
        old['abandonment'] = dict(version=VERSION, event_id=event_id, at=now, reason=body['reason'].strip(),
            replacement_run_id=new['id'], worker_termination='unverified', outputs='historical_only')
        new['replaces_run_id'] = run_id
        # Preserve every original stage/lease/attempt, activity, output and pin.
        c.execute('UPDATE work_review_runs SET data=?,terminal=1,updated=? WHERE id=?', (json.dumps(old),now,run_id))
        c.execute('INSERT INTO work_review_runs VALUES(?,?,?,?,?)', (new['id'],new['symbol'],0,now,json.dumps(new)))
        event = dict(body, action='abandon_and_replace', at=now, revision=old['revision'])
        c.execute('INSERT INTO work_review_events VALUES(?,?,?,?,?)', (run_id,event_id,fingerprint,old['revision'],json.dumps(event)))
    return dict(abandoned=store.get(run_id), replacement=store.get(new['id']))
