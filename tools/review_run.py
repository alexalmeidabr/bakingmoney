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
            raise ValueError(message) from e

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

def artifact_record(root, relative):
    relative_artifact(relative)
    root = Path(root).resolve()
    path = (root / relative).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise ValueError('Artifact missing or outside run directory')
    data = path.read_bytes()
    json.loads(data.decode('utf-8'))
    return {'path': relative, 'sha256': hashlib.sha256(data).hexdigest(), 'bytes': len(data)}

def verify_artifacts(root, records):
    for record in records:
        if artifact_record(root, record['path']) != record:
            raise ValueError('Accepted artifact changed: ' + record['path'])
    return True

def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['create', 'event', 'status', 'resume', 'supervise', 'write'])
    storage = parser.add_mutually_exclusive_group(required=True)
    storage.add_argument('--db')
    storage.add_argument('--api')
    parser.add_argument('--run')
    parser.add_argument('--file')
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
        result = store.create(**json.loads(Path(args.file).read_text(encoding='utf-8')))
    elif args.command == 'event':
        event = json.loads(Path(args.file).read_text(encoding='utf-8'))
        if event.get('action') == 'complete':
            verify_artifacts(args.root, event.get('artifacts', []))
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
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result.get('status') not in ('failed', 'blocked') else 2
if __name__ == '__main__':
    try:
        sys.exit(main())
    except (ValueError, KeyError) as e:
        print(str(e), file=sys.stderr)
        sys.exit(2)
