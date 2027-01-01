"""Released methodology inputs in disposable synthetic company fixtures."""
import base64
import hashlib
import json
from pathlib import Path
from economic_review import METHOD_FILES


def existing_challenge(store, *args, **kwargs):
    """Seed an already admitted pre-routing journal on a disposable test database."""
    run = store._prepare_run(*args, **kwargs)
    assert run['review_kind'] == 'challenge'
    with store.connect() as c:
        c.execute('INSERT INTO work_review_runs VALUES(?,?,?,?,?)',
                  (run['id'], run['symbol'], 0, run['created_at'], json.dumps(run)))
    return store.get(run['id'])


def methods(root):
    hashes={};refs=[]
    for name in sorted(METHOD_FILES):
        path = Path(__file__).parent / 'docs' / name
        if not path.exists():
            path = path.parent / 'methodology' / name
        raw = path.read_bytes()
        (root/name).write_bytes(raw)
        sha=hashlib.sha256(raw).hexdigest();hashes[name]=sha
        refs.append(dict(path=name,sha256=sha,bytes=len(raw)))
    return hashes,refs


def upload_methods(root, refs, request, prefix):
    for pin in refs:
        raw=(root/pin['path']).read_bytes()
        request(prefix+'/files',dict(path=pin['path'],sha256=pin['sha256'],total_bytes=len(raw),offset=0,
            content_base64=base64.b64encode(raw).decode()))
