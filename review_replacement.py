"""Explicit abandonment fences old Work publications; it never stops a host."""
import copy
import hashlib
import json
import re

from evaluation_archive import LOCK

VERSION = 'review_replacement_v1'


def check_news_publication(c, symbol, story_id, body):
    # News and review journals share the operations database. Recheck under the
    # News writer transaction, so replacement cannot pass a stale lineage check.
    run_id = body.get('review_run_id')
    if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='work_review_runs'").fetchone():
        row = c.execute('SELECT data FROM work_review_runs WHERE id=?', (run_id,)).fetchone()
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
            check_submission(c,symbol,dict(work_review_run_id=run_id,base_version_id=body.get('base_version_id')))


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
        spec = body['replacement']
        if (not isinstance(spec,dict) or set(spec) != {'run_id','symbol','base_version_id','input_hashes','review_kind','save_required'}
                or spec.get('symbol') != old['symbol'] or spec.get('save_required') is not False
                or not isinstance(spec.get('run_id'),str)
                or re.fullmatch(r'[A-Za-z0-9_-]{1,100}',spec['run_id']) is None
                or spec.get('run_id') == run_id):
            raise ValueError('A distinct same-company read-only replacement specification is required')
        new = store._prepare_run(**spec, parent_run_id=run_id)
        if c.execute('SELECT 1 FROM work_review_runs WHERE id=?', (new['id'],)).fetchone():
            raise RunConflict('Replacement ID already exists; choose a fresh ID')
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


def check_submission(c, symbol, payload):
    """Called while holding the operations transaction until submission finishes."""
    from review_runs import RunConflict
    # Journal insertion order is stable. updated_at also changes for legitimate
    # historical system observations and must never select a superseded review.
    rows = c.execute('SELECT data FROM work_review_runs WHERE symbol=? ORDER BY rowid DESC', (symbol,)).fetchall()
    runs = {r['id']:r for r in (json.loads(row[0]) for row in rows)}
    supplied = payload.get('work_review_run_id')
    fenced = any(r.get('abandonment') for r in runs.values())
    if supplied is None and not fenced:
        return  # Existing unbound Work submissions remain compatible elsewhere.
    run = runs.get(supplied) if isinstance(supplied,str) else None
    active = [r for r in runs.values() if r['status'] not in {'cancelled','completed'}]
    current = active[0] if active else next(iter(runs.values()),None)
    if (not run or current is None or run['id'] != current['id'] or run.get('abandonment')
            or run['status'] == 'cancelled' or run.get('restore_reconciliation_required')
            or run['base_version_id'] != payload.get('base_version_id')):
        raise RunConflict('Work submission requires the current unfinished review ID and matching Base; abandoned work cannot publish')
    return copy.deepcopy(run)
