"""File-based Work checkpoint utility. Does not generate analysis or control agents."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import time
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from urllib.parse import urlparse
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from review_runs import ReviewRunStore, relative_artifact

class HTTPStatusError(ValueError):

    def __init__(self, status_code, message):
        super().__init__(message)
        self.status_code = status_code

class HTTPStore:

    def __init__(self, url):
        u = urlparse(url)
        if u.scheme != 'http' or u.hostname not in ('127.0.0.1', 'localhost', '::1') or u.path not in ('', '/') or u.username or u.password or u.query or u.fragment:
            raise ValueError('Use the local BakingMoney HTTP origin')
        self.url = url.rstrip('/')

    def request(self, path, body=None):
        request = Request(self.url + path, data=json.dumps(body).encode() if body is not None else None, headers={'Content-Type': 'application/json'})
        try:
            with urlopen(request, timeout=20) as response:
                return json.load(response)
        except HTTPError as e:
            try:
                message = json.load(e).get('error', str(e))
            except Exception:
                message = str(e)
            raise HTTPStatusError(e.code, message) from e

    def create(self, **body):
        return self.request('/api/review-runs', body)['run']

    def get(self, id):
        if not id or not all((c.isalnum() or c in '_-' for c in id)):
            raise ValueError('Invalid run ID')
        return self.request('/api/review-runs/' + id)['run']

    def update(self, id, event):
        if not id or not all((c.isalnum() or c in '_-' for c in id)):
            raise ValueError('Invalid run ID')
        return self.request('/api/review-runs/' + id + '/events', event)['run']

def print_cli_json(value, *, allow_nan=True):
    """Keep terminal text readable and redirected JSON safe for Windows and UTF-8 readers."""
    try:
        isatty = getattr(sys.stdout, 'isatty', None)
        interactive = callable(isatty) and isatty()
    except (OSError, ValueError, NotImplementedError):
        # A writable capture stream may not support terminal detection.
        interactive = False
    print(json.dumps(value, ensure_ascii=not interactive, allow_nan=allow_nan))

def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix='.' + path.name + '.', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as f:
            json.dump(value, f, ensure_ascii=False, allow_nan=False, indent=2)
            f.write('\n')
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)

def artifact_record(root, relative, *, require_json=True):
    relative_artifact(relative)
    root = Path(root).resolve()
    path = (root / relative).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise ValueError('Artifact missing or outside run directory')
    data = path.read_bytes()
    if require_json:
        json.loads(data.decode('utf-8'))
    return {'path': relative, 'sha256': hashlib.sha256(data).hexdigest(), 'bytes': len(data)}

def verify_artifacts(root, records, *, require_json=True):
    for record in records:
        if artifact_record(root, record['path'], require_json=require_json) != record:
            raise ValueError('Accepted artifact changed: ' + record['path'])
    return True

def reconcile_create(store, body):
    """An exact existing create is a status read, not new analytical dispatch."""
    fields = {'symbol', 'base_version_id', 'input_hashes', 'run_id', 'save_required', 'warning_seconds', 'blocked_seconds', 'review_kind', 'parent_run_id'}
    fields.update({'supervised', 'targeted', 'full_intent', 'fresh'})
    if not isinstance(body, dict) or set(body) - fields:
        raise ValueError('Run create requires an object with supported fields')
    run_id = body.get('run_id')
    if not run_id:
        return None
    try:
        existing = store.get(run_id)
    except HTTPStatusError as exc:
        if exc.status_code == 404:
            return None
        raise
    expected = dict(symbol=body.get('symbol'), base_version_id=body.get('base_version_id'),
                    input_hashes=body.get('input_hashes'), save_required=body.get('save_required', True),
                    warning_seconds=body.get('warning_seconds', 180), blocked_seconds=body.get('blocked_seconds', 300))
    expected.update(review_kind=body.get('review_kind','full'),parent_run_id=body.get('parent_run_id'))
    existing = dict(existing,review_kind=existing.get('review_kind','full'),parent_run_id=existing.get('parent_run_id'))
    expected.update(supervised=body.get('supervised', False), targeted=body.get('targeted'), fresh=body.get('fresh'), full_intent=body.get('full_intent'))
    existing['supervised'] = bool(existing.get('supervisor_version'))
    if isinstance(expected['symbol'], str):
        expected['symbol'] = expected['symbol'].upper()
    from review_recovery import same_binding
    if existing.get('id') != run_id or any(not same_binding(existing.get(key), value)
                                           for key, value in expected.items()):
        raise ValueError('Run ID already belongs to a different request; preserve original create identity')
    return existing

def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['create', 'event', 'status', 'resume', 'supervise', 'write'])
    storage = parser.add_mutually_exclusive_group(required=True)
    storage.add_argument('--db')
    storage.add_argument('--api')
    parser.add_argument('--run')
    parser.add_argument('--file')
    parser.add_argument('--requirements', help='Declared contract versions and ten adopted methodology hashes for API create')
    parser.add_argument('--root', default='.')
    parser.add_argument('--output')
    parser.add_argument('--timeout', type=int, default=300)
    args = parser.parse_args(argv)
    store = HTTPStore(args.api) if args.api else ReviewRunStore(args.db)
    if args.command == 'write':
        if not args.file or not args.output:
            parser.error('write needs --file and --output')
        root = Path(args.root).resolve()
        target = (root / relative_artifact(args.output)).resolve()
        if not target.is_relative_to(root):
            raise ValueError('Output escapes run directory')
        atomic_json(target, json.loads(Path(args.file).read_text(encoding='utf-8')))
        print(json.dumps(artifact_record(root, args.output)))
        return 0
    if args.command == 'create':
        body = json.loads(Path(args.file).read_text(encoding='utf-8'))
        if args.api:
            existing = reconcile_create(store, body)
            if existing is not None:
                print_cli_json(existing)
                return 0 if existing.get('status') not in ('failed', 'blocked') else 2
            if not args.requirements:
                parser.error('New API create requires --requirements; reconcile deployed contracts before starting work')
            from work_review_preflight import check_startup
            requirements = json.loads(Path(args.requirements).read_text(encoding='utf-8-sig'))
            receipt = check_startup(store.request('/api/work-review/capabilities'), requirements)
            if body.get('fresh') is not None and 'fresh_review_v1' not in requirements.get('required_features', []):
                raise ValueError('Fresh review requires explicit fresh_review_v1 startup checks')
            if body.get('targeted') is not None and 'targeted_review_v1' not in requirements.get('required_features', []):
                raise ValueError('Targeted review requires explicit targeted_review_v1 startup checks')
            pins = body.get('input_hashes')
            if not isinstance(pins, dict) or any(pins.get(k) != v for k, v in receipt['methodology_hashes'].items()):
                raise ValueError('Run input_hashes must include the same ten canonical methodology pins as startup requirements')
        result = store.create(**body)
    elif args.command == 'event':
        event = json.loads(Path(args.file).read_text(encoding='utf-8'))
        if event.get('action') in {'complete','challenge_decision','measurement'}:
            verify_artifacts(args.root, event.get('artifacts', []),
                             require_json=event['action'] == 'complete')
        result = store.update(args.run, event)
    else:
        result = store.get(args.run)
        if args.command == 'resume':
            for stage in result['stages'].values():
                if stage['status'] == 'completed':
                    verify_artifacts(args.root, stage['artifacts'])
        if args.command == 'supervise':
            deadline = time.monotonic() + max(1, args.timeout)
            while result['status'] not in ('completed', 'cancelled', 'failed', 'blocked'):
                print(json.dumps({'id': result['id'], 'status': result['status'], 'stages': {k: v['health'] for k, v in result['stages'].items() if v['status'] != 'pending'}}), flush=True)
                if time.monotonic() >= deadline:
                    return 2
                time.sleep(min(10, max(0, deadline - time.monotonic())))
                result = store.get(args.run)
    print_cli_json(result)
    return 0 if result.get('status') not in ('failed', 'blocked') else 2
if __name__ == '__main__':
    try:
        sys.exit(main())
    except (ValueError, KeyError) as e:
        print(str(e), file=sys.stderr)
        sys.exit(2)
