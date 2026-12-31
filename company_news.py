"""Publisher-supplied news observations, not an orchestration or valuation API."""
import hashlib
import json
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from database_monitoring import connect
from news_presentation import present

MAX_BODY = 2 * 1024 * 1024
STATUSES = {'new', 'reviewing', 'covered', 'immaterial', 'watching', 'no_change',
            'awaiting_approval', 'updated', 'blocked', 'failed'}
DEVELOPMENT = {'developing', 'resolved', 'closed'}
AGENT_STATES = {'running', 'completed', 'blocked', 'failed', 'stopped'}


class NewsConflict(ValueError):
    """The event is stale or already exists with different content."""


def identifier(value, size=100):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9._-]*', value) or len(value) > size:
        raise ValueError('Invalid news identifier')
    return value


def string(value, maximum, required=True):
    if not isinstance(value, str) or len(value.encode('utf-8')) > maximum or (required and not value.strip()):
        raise ValueError('Invalid or oversized news text')
    return value


def fields(body, allowed):
    if not isinstance(body, dict) or set(body) - set(allowed.split()):
        raise ValueError('Unexpected news data fields')


def items(value, maximum):
    if not isinstance(value, list) or len(value) > maximum:
        raise ValueError('Invalid or oversized news list')
    return value


def choice(value, options):
    if not isinstance(value, str) or value not in options:
        raise ValueError('Invalid news status')
    return value


def timestamp(value):
    dt = datetime.fromisoformat(string(value, 40).replace('Z', '+00:00'))
    if dt.tzinfo is None:
        raise ValueError('Timestamp must include a time zone')
    return dt.astimezone(timezone.utc).isoformat(timespec='microseconds').replace('+00:00', 'Z')


def packed(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(',', ':'))


def digest(body):
    return hashlib.sha256(string(packed(body), MAX_BODY).encode()).hexdigest()


def disclosure(data, material_at, base):
    """Compare normalized facts independently of the workflow and decision text."""
    return (data['title'], data.get('news_summary', data.get('summary')), data.get('sources', []),
            data.get('material_at', material_at), data.get('base_version_id', base))


def validate_story(body):
    fields(body, 'expected_revision title summary news_summary decision_summary execution_log status development reason next_check sources agents '
                 'material_at base_version_id saved_version_id review_run_id')
    if type(body.get('expected_revision')) is not int or body['expected_revision'] < 0:
        raise ValueError('Nonnegative expected_revision required')
    result = {'title': string(body.get('title'), 400)}
    for key, maximum in [('news_summary', 600), ('decision_summary', 500)]:
        try:
            result[key] = string(body.get(key), maximum)
        except ValueError as exc:
            raise ValueError(f'{key} is required (nonempty, at most {maximum} UTF-8 bytes). '
                             'Describe the news event and decision in plain language; put execution details in execution_log.') from exc
    result['summary'] = string(body.get('summary', ''), 3000, False)
    result['execution_log'] = string(body.get('execution_log', ''), 12000, False)
    result.update(status=choice(body.get('status'), STATUSES), development=choice(body.get('development'), DEVELOPMENT))
    for k in ('reason', 'next_check'):
        result[k] = string(body.get(k, ''), 3000, False)
    if body.get('material_at') is not None:
        result['material_at'] = timestamp(body['material_at'])
    for k in ('base_version_id', 'saved_version_id'):
        if k in body:
            if type(body[k]) is not int or body[k] <= 0:
                raise ValueError('Analysis version ID must be a positive integer')
            result[k] = body[k]
    if 'review_run_id' in body:
        result['review_run_id'] = identifier(body['review_run_id'])
    if result['status'] == 'updated' and not all(k in result for k in ('base_version_id','saved_version_id','review_run_id')):
        raise ValueError('An updated story requires a saved evaluation and review run')
    sources = []
    for source in items(body.get('sources', []), 30):
        fields(source, 'url label evidence published_at')
        url = string(source.get('url'), 2500)
        try:
            parsed = urlsplit(url)
            # urlsplit is lazy: accessing .port validates numeric syntax and range.
            _ = parsed.port
        except ValueError as exc:
            raise ValueError('Invalid news source URL') from exc
        if (parsed.scheme not in {'http', 'https'} or not parsed.hostname or parsed.username is not None
                or any(c.isspace() or ord(c) < 32 or c == '\\' for c in url)):
            raise ValueError('Source must be a public-facing HTTP(S) link without credentials')
        entry = dict(url=url, label=string(source.get('label'), 300),
                     evidence=choice(source.get('evidence'), {'confirmed','reported','inferred','disputed'}))
        if source.get('published_at') is not None:
            entry['published_at'] = timestamp(source['published_at'])
        sources.append(entry)
    result['sources'] = sources

    agents = {}
    for agent in items(body.get('agents', []), 60):
        fields(agent, 'id label stage state summary inputs artifacts started_at ended_at kind')
        aid = identifier(agent.get('id'))
        if aid in agents:
            raise ValueError('Duplicate agent ID')
        row = dict(id=aid, label=string(agent.get('label'),200), stage=string(agent.get('stage'),80),
                   state=choice(agent.get('state'), AGENT_STATES),
                   summary=string(agent.get('summary',''),2500,False), inputs=[], artifacts=[])
        if 'kind' in agent:
            row['kind'] = choice(agent['kind'], {'agent', 'coordinator', 'system'})
        for key in ('started_at', 'ended_at'):
            if agent.get(key) is not None:
                row[key] = timestamp(agent[key])
        if row.get('started_at','') > row.get('ended_at', row.get('started_at','')):
            raise ValueError('Agent completion precedes start')
        names = set()
        for artifact in items(agent.get('artifacts', []), 10):
            fields(artifact, 'name content')
            name = identifier(artifact.get('name'), 128)
            if name in names or not name.lower().endswith(('.md','.json','.txt')):
                raise ValueError('Artifact must have a unique Markdown, JSON or text filename')
            names.add(name)
            content = string(artifact.get('content'), 256 * 1024, False)
            raw = content.encode()
            row['artifacts'].append(dict(name=name, content=content, bytes=len(raw),
                                         sha256=hashlib.sha256(raw).hexdigest()))
        incoming = set()
        for ref in items(agent.get('inputs', []), 20):
            fields(ref, 'agent_id artifact_names')
            parent = identifier(ref.get('agent_id'))
            names = [identifier(n,128) for n in items(ref.get('artifact_names',[]),10)]
            if parent in incoming or len(set(names)) != len(names):
                raise ValueError('Duplicate input reference')
            incoming.add(parent)
            row['inputs'].append(dict(agent_id=parent, artifact_names=names))
        agents[aid] = row
    active, visited = set(), set()
    def visit(aid):
        if aid in active:
            raise ValueError('Agent dependency graph contains a cycle')
        if aid in visited:
            return
        active.add(aid)
        for ref in agents[aid]['inputs']:
            parent = agents.get(ref['agent_id'])
            if not parent or not set(ref['artifact_names']) <= {a['name'] for a in parent['artifacts']}:
                raise ValueError('Handoff does not match a recorded agent output')
            visit(parent['id'])
        active.remove(aid)
        visited.add(aid)
    for aid in agents:
        visit(aid)
    result['agents'] = list(agents.values())
    return result


class NewsStore:
    def __init__(self, path):
        self.path = path

    @contextmanager
    def connection(self, write=False):
        if not write:
            if not Path(self.path).is_file():
                yield None
                return
        c = connect(self.path, timeout=2, label='operations')
        try:
            with c:
                if write:
                    c.executescript("""
                    CREATE TABLE IF NOT EXISTS news_story_revisions(
                      symbol TEXT, story_id TEXT, revision INTEGER, event_id TEXT, digest TEXT,
                      updated_at TEXT, overview TEXT, data TEXT,
                      PRIMARY KEY(symbol,story_id,revision), UNIQUE(symbol,story_id,event_id));
                    CREATE TABLE IF NOT EXISTS news_artifact_pins(
                      symbol TEXT, story_id TEXT, agent_id TEXT, name TEXT, sha256 TEXT NOT NULL,
                      origin_revision INTEGER NOT NULL,
                      PRIMARY KEY(symbol,story_id,agent_id,name));
                    CREATE TABLE IF NOT EXISTS news_scan_receipts(
                      symbol TEXT, scan_id TEXT, checked_at TEXT, status TEXT, data TEXT,
                      PRIMARY KEY(symbol,scan_id));
                    CREATE INDEX IF NOT EXISTS news_scan_by_time ON news_scan_receipts(symbol,checked_at);
                    """)
                    c.execute('BEGIN IMMEDIATE')
                else:
                    c.execute('BEGIN')
                yield c
        finally:
            c.close()

    @staticmethod
    def exists(c, table):
        return c is not None and c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(table,)).fetchone()

    def _scan_replay(self, c, symbol, scan_id, data):
        if self.exists(c,'news_scan_receipts'):
            old = c.execute('SELECT data FROM news_scan_receipts WHERE symbol=? AND scan_id=?',
                            (symbol,scan_id)).fetchone()
            if old:
                receipt = json.loads(old[0])
                if receipt != data:
                    raise NewsConflict('Scan ID already has a different receipt')
                return receipt
        return None

    def _story_replay(self, c, symbol, story_id, event_id, fingerprint):
        if self.exists(c,'news_story_revisions'):
            old = c.execute('SELECT digest,overview FROM news_story_revisions WHERE symbol=? AND story_id=? AND event_id=?',
                            (symbol,story_id,event_id)).fetchone()
            if old:
                if old[0] != fingerprint:
                    raise NewsConflict('Event ID already belongs to a different request')
                return json.loads(old[1])
        return None

    def _existing_or_validate(self, replay, validate_lineage, symbol, body):
        with self.connection() as c:
            receipt = replay(c)
        if receipt is not None or not validate_lineage:
            return receipt
        try:
            # Lineage may touch the operations DB itself; do not hold its writer lock.
            validate_lineage(symbol,body)
        except (ValueError, KeyError):
            # A concurrent publisher may have committed between lookup and validation.
            with self.connection() as c:
                receipt = replay(c)
            if receipt is None:
                raise
            return receipt
        return None

    def record_scan(self, symbol, scan_id, body, validate_lineage=None):
        symbol, scan_id = identifier(symbol,30).upper(), identifier(scan_id)
        fields(body, 'checked_at status note')
        data = dict(id=scan_id, checked_at=timestamp(body.get('checked_at')),
                    status=choice(body.get('status'), {'ok','partial','failed'}),
                    note=string(body.get('note',''),1500,False))

        def replay(c):
            return self._scan_replay(c,symbol,scan_id,data)

        receipt = self._existing_or_validate(replay,validate_lineage,symbol,{})
        if receipt is not None:
            return receipt
        with self.connection(True) as c:
            receipt = replay(c)
            if receipt is not None:
                return receipt
            c.execute('INSERT INTO news_scan_receipts VALUES(?,?,?,?,?)',(symbol,scan_id,data['checked_at'],data['status'],packed(data)))
        return data

    def _pin_artifacts(self, c, symbol, story_id, revision, agents):
        pins = {}
        for agent in agents:
            for file in agent['artifacts']:
                key = (symbol,story_id,agent['id'],file['name'])
                old = c.execute("""SELECT sha256,origin_revision FROM news_artifact_pins
                                   WHERE symbol=? AND story_id=? AND agent_id=? AND name=?""",key).fetchone()
                if not old:
                    # Preserve the earliest binding in any database created before pinning.
                    old = c.execute("""SELECT json_extract(f.value,'$.sha256'),r.revision
                        FROM news_story_revisions r, json_each(r.data,'$.agents') a,
                             json_each(a.value,'$.artifacts') f
                        WHERE r.symbol=? AND r.story_id=? AND json_extract(a.value,'$.id')=?
                        AND json_extract(f.value,'$.name')=? ORDER BY r.revision LIMIT 1""",key).fetchone()
                    origin = old[1] if old else revision
                    c.execute('INSERT INTO news_artifact_pins VALUES(?,?,?,?,?,?)',
                              (*key,old[0] if old else file['sha256'],origin))
                else:
                    origin = old[1]
                if old and old[0] != file['sha256']:
                    raise NewsConflict('Artifact bytes are immutable for this agent and name; use a new filename or agent ID')
                file['origin_revision'] = origin
                pins[(agent['id'],file['name'])] = dict(name=file['name'],revision=origin,sha256=file['sha256'])
        for agent in agents:
            for ref in agent['inputs']:
                ref['artifacts'] = [pins[(ref['agent_id'],name)] for name in ref['artifact_names']]

    def record_story(self, symbol, story_id, event_id, body, validate_lineage=None):
        symbol, story_id, event_id = identifier(symbol,30).upper(), identifier(story_id), identifier(event_id)
        fingerprint = digest(body)

        def replay(c):
            return self._story_replay(c,symbol,story_id,event_id,fingerprint)

        with self.connection() as c:
            receipt = replay(c)
        if receipt is not None:
            return receipt
        data = validate_story(body)
        if validate_lineage:
            receipt = self._existing_or_validate(replay,validate_lineage,symbol,body)
            if receipt is not None:
                return receipt
        with self.connection(True) as c:
            receipt = replay(c)
            if receipt is not None:
                return receipt
            latest = c.execute("""SELECT revision,overview FROM news_story_revisions
                                  WHERE symbol=? AND story_id=? ORDER BY revision DESC LIMIT 1""",
                               (symbol,story_id)).fetchone()
            current = latest[0] if latest else 0
            if current != body['expected_revision']:
                raise NewsConflict(f'Story revision is {current}; read it before updating')
            from review_replacement import check_news_publication
            check_news_publication(c, symbol, story_id, dict(data, expected_revision=current))
            self._pin_artifacts(c,symbol,story_id,current+1,data['agents'])
            now = timestamp(datetime.now(timezone.utc).isoformat())
            overview = {k:data[k] for k in ('title','summary','news_summary','decision_summary','status','development')}
            previous = json.loads(latest[1]) if latest else {}
            overview.update(id=story_id, revision=current+1, updated_at=now,
                            first_seen_at=previous.get('first_seen_at',now),
                            material_at=data.get('material_at') or previous.get('material_at',now))
            c.execute('INSERT INTO news_story_revisions VALUES(?,?,?,?,?,?,?,?)',
                      (symbol,story_id,current+1,event_id,fingerprint,now,packed(overview),packed(data)))
        return overview

    def list(self, symbol, status=None, offset=0, limit=30):
        symbol = identifier(symbol,30).upper()
        if status:
            choice(status, STATUSES)
        out = dict(symbol=symbol, stories=[], last_attempt=None, last_success=None, has_more=False)
        with self.connection() as c:
            if self.exists(c,'news_scan_receipts'):
                for k, condition in [('last_attempt',''),('last_success'," AND status='ok'")]:
                    row = c.execute('SELECT data FROM news_scan_receipts WHERE symbol=?'+condition+
                                    ' ORDER BY checked_at DESC, scan_id DESC LIMIT 1',(symbol,)).fetchone()
                    if row:
                        out[k] = json.loads(row[0])
            if self.exists(c,'news_story_revisions'):
                rows = c.execute("""SELECT r.overview FROM news_story_revisions r
                    WHERE r.symbol=? AND r.revision=(SELECT MAX(n.revision) FROM news_story_revisions n
                    WHERE n.symbol=r.symbol AND n.story_id=r.story_id)
                    AND (? IS NULL OR json_extract(r.overview,'$.status')=?)
                    ORDER BY json_extract(r.overview,'$.material_at') DESC,r.story_id
                    LIMIT ? OFFSET ?""", (symbol,status,status,limit+1,offset)).fetchall()
                out.update(stories=[present(symbol,json.loads(r[0])) for r in rows[:limit]],has_more=len(rows)>limit)
        return out

    def _row(self, c, symbol, story_id, revision):
        if self.exists(c,'news_story_revisions'):
            row = c.execute("""SELECT data,overview FROM news_story_revisions WHERE symbol=? AND story_id=?
                               AND (? IS NULL OR revision=?) ORDER BY revision DESC LIMIT 1""",
                            (identifier(symbol,30).upper(),identifier(story_id),revision,revision)).fetchone()
            if row:
                return json.loads(row[0]), json.loads(row[1])
        raise KeyError('News story revision not found')

    def detail(self, symbol, story_id, revision=None, offset=0):
        with self.connection() as c:
            data, overview = self._row(c,symbol,story_id,revision)
            from review_recovery import linked_execution
            data['review_execution']=linked_execution(c,symbol.upper(),data.get('review_run_id'))
            history = c.execute("""SELECT overview FROM news_story_revisions WHERE symbol=? AND story_id=?
                                   ORDER BY revision DESC LIMIT 51 OFFSET ?""",
                                (symbol.upper(),story_id,offset)).fetchall()
        for agent in data['agents']:
            for artifact in agent['artifacts']:
                artifact.pop('content')
        return dict(story=present(symbol,{**data,**overview}),history=[json.loads(r[0]) for r in history[:50]],
                    history_has_more=len(history)>50)

    def artifact(self, symbol, story_id, revision, agent_id, name):
        with self.connection() as c:
            data, _ = self._row(c,symbol,story_id,revision)
        for agent in data['agents']:
            if agent['id'] == agent_id:
                for artifact in agent['artifacts']:
                    if artifact['name'] == name:
                        return artifact
        raise KeyError('News handoff artifact not found')


ROUTE = re.compile(r'/api/company-news/([^/]+)(?:/(scan|stories)/([^/]+)(?:/artifacts/([^/]+)/([^/]+))?)?')


def dispatch(handler, method, path, query, path_factory, validate_lineage, followed_companies=None):
    if path != '/api/company-news' and not path.startswith('/api/company-news/'):
        return False

    def number(key, default, low, high):
        value = int((query.get(key) or [default])[0])
        if not low <= value <= high:
            raise ValueError(f'Invalid {key}')
        return value

    try:
        if path == '/api/company-news':
            if method != 'GET' or followed_companies is None:
                raise KeyError('Unknown company News route')
            from news_monitor import dashboard
            response = dashboard(NewsStore(path_factory()), followed_companies(),
                symbol=(query.get('symbol') or [None])[0], status=(query.get('status') or [None])[0],
                development=(query.get('development') or [None])[0], q=(query.get('q') or [''])[0],
                offset=number('offset',0,0,1000000), limit=number('limit',30,1,100))
            handler._send_json(response)
            return True
        match = ROUTE.fullmatch(path)
        if not match:
            raise KeyError('Unknown company News route')
        symbol, section, object_id, agent, name = match.groups()
        symbol = identifier(symbol,30).upper()
        store = NewsStore(path_factory())
        if method == 'GET' and section is None:
            response = store.list(symbol,(query.get('status') or [None])[0],
                                  number('offset',0,0,1000000),number('limit',30,1,100))
        elif method == 'GET' and section == 'stories':
            revision = number('revision',0,0,2**31-1) or None
            if agent:
                if revision is None:
                    raise ValueError('A pinned revision is required for artifact readback')
                response = store.artifact(symbol,object_id,revision,identifier(agent),identifier(name,128))
            else:
                response = store.detail(symbol,object_id,revision,number('offset',0,0,1000000))
        elif method == 'POST' and section in {'scan','stories'} and not agent:
            length = int(handler.headers.get('Content-Length','0'))
            if handler.headers.get('Content-Type','').split(';',1)[0].strip().lower() != 'application/json':
                handler.close_connection = True
                handler._send_json({'error':'Content-Type must be application/json'}, 415)
                return True
            if length > MAX_BODY:
                handler.close_connection = True
                handler._send_json({'error':'News payload exceeds 2 MiB'}, 413)
                return True
            body = handler._read_json_body() if length > 0 else None
            if not isinstance(body, dict):
                raise ValueError('JSON object required')
            if section == 'scan':
                response = store.record_scan(symbol,object_id,body,validate_lineage)
            else:
                event_id = identifier(body.pop('event_id',None))
                response = store.record_story(symbol,object_id,event_id,body,validate_lineage)
        else:
            raise KeyError('Unknown company News route')
        handler._send_json(response)
    except NewsConflict as e:
        handler._send_json({'error':str(e)},409)
    except KeyError as e:
        handler._send_json({'error':str(e.args[0])},404)
    except (ValueError,TypeError,OverflowError,RecursionError) as e:
        handler._send_json({'error':str(e)},400)
    except sqlite3.OperationalError:
        handler._send_json({'error':'Company News is temporarily unavailable'},503)
    return True

