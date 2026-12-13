"""Copy explicit evaluation mappings into BakingMoney, or prepare a local inventory.

This never saves/recalculates a valuation and never accepts a historical baseline.
Use the same endpoints through MCP when loopback HTTP is unavailable in Work.
"""
import argparse
import base64
import hashlib
import json
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from evaluation_archive import CHUNK_BYTES, token
from tools.review_run import HTTPStore


def inventory(root):
    root = Path(root).resolve()
    return [{'source': p.relative_to(root).as_posix(), 'bytes': p.stat().st_size,
             'sha256': hashlib.sha256(p.read_bytes()).hexdigest()}
            for p in sorted(root.rglob('*')) if p.is_file() and not p.is_symlink()
            and p.suffix.lower() in {'.md', '.json', '.zip'}]


def sync(mapping, source, request):
    root = Path(source).resolve()
    # Validate all sources and hashes before uploading any mapping.
    checked = []
    for evaluation in mapping['evaluations']:
        symbol, run = token(evaluation['symbol'].upper()), token(evaluation['run_id'])
        files = []
        for item in evaluation['files']:
            path = (root / item['source']).resolve()
            if not path.is_relative_to(root) or not path.is_file():
                raise ValueError('Mapped source missing or outside source folder')
            raw = path.read_bytes()
            if hashlib.sha256(raw).hexdigest() != item['sha256']:
                raise ValueError('Mapped source hash changed: ' + item['source'])
            token(item['path'])
            files.append((item, raw))
        checked.append((evaluation, symbol, run, files))
    receipts = []
    for evaluation, symbol, run, files in checked:
        prefix = f'/api/evaluations/{symbol}/{run}'
        request(prefix, {k: evaluation[k] for k in ('base_version_id', 'research_cutoff', 'methodology_hashes', 'historical') if k in evaluation})
        for item, raw in files:
            for offset in range(0, max(1, len(raw)), CHUNK_BYTES):
                body = dict(path=item['path'], sha256=item['sha256'], total_bytes=len(raw),
                            offset=offset, role=item.get('role', 'other'),
                            content_base64=base64.b64encode(raw[offset:offset+CHUNK_BYTES]).decode())
                receipt = request(prefix + '/files', body)
            if not receipt.get('complete') or receipt['sha256'] != item['sha256']:
                raise ValueError('Incomplete upload receipt')
            receipts.append(dict(symbol=symbol, run_id=run, **receipt))
    return receipts


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('command', choices=['inventory', 'sync'])
    p.add_argument('--source', required=True)
    p.add_argument('--mapping')
    p.add_argument('--api', default='http://127.0.0.1:8080')
    args = p.parse_args()
    if args.command == 'inventory':
        result = inventory(args.source)
    else:
        if not args.mapping:
            p.error('sync requires --mapping')
        result = sync(json.loads(Path(args.mapping).read_text(encoding='utf-8')), args.source, HTTPStore(args.api).request)
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
