"""Opt-in bounded uploads with independent byte readback; emit compact receipts only.

No retries, journal transitions, recovery approval, valuation writes or file edits.
The request callback may use loopback HTTP or translate the same bodies to MCP.
"""
import argparse
import base64
import hashlib
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from evaluation_archive import CHUNK_BYTES, ROLES, token
from evaluation_transfer import MAX_ENTRIES, VERSION
from review_preparation import _read
from tools.review_run import HTTPStore


def _upload(prefix, entries, request):
    body = {'files': entries}
    if len(json.dumps(body).encode()) > 1500000:
        raise ValueError('Upload envelope exceeds 1.5 MB; supply fewer files per call')
    result = request(prefix + '/files-batch', body)
    receipts = result.get('receipts')
    if (result.get('version') != VERSION or result.get('request_complete') is not True
            or not isinstance(receipts, list) or len(receipts) != len(entries)):
        raise ValueError('Incomplete batch acknowledgement; reconcile before retrying')
    for entry, receipt in zip(entries, receipts):
        if (any(receipt.get(k) != entry[k] for k in ('path', 'sha256', 'role'))
                or receipt.get('bytes') != entry['total_bytes']):
            raise ValueError('Archive upload receipt identity mismatch')
        size = receipt.get('uploaded_bytes')
        end = entry['offset'] + len(base64.b64decode(entry['content_base64'], validate=True))
        if (type(size) is not int or not end <= size <= entry['total_bytes']
                or type(receipt.get('complete')) is not bool
                or receipt['complete'] != (size == entry['total_bytes'])):
            raise ValueError('Archive upload receipt range mismatch')
    return receipts


def _readback(prefix, originals, request):
    pending = []
    budget = 0
    digests = {pin['path']: hashlib.sha256() for pin, _ in originals}

    def flush():
        result = request(prefix + '/read-batch', {'files': [entry for entry, _ in pending]})
        files = result.get('files')
        if result.get('version') != VERSION or not isinstance(files, list) or len(files) != len(pending):
            raise ValueError('Incomplete independent readback')
        for (entry, original), received in zip(pending, files):
            if any(received.get(k) != entry[k] for k in ('path', 'sha256', 'bytes', 'offset')):
                raise ValueError('Independent readback identity mismatch')
            raw = base64.b64decode(received['content_base64'], validate=True)
            end = entry['offset'] + len(raw)
            expected_end = min(entry['bytes'], entry['offset'] + entry['limit'])
            if (end != expected_end or received.get('next_offset') != end
                    or type(received.get('complete')) is not bool
                    or received['complete'] != (end == entry['bytes'])
                    or raw != original[entry['offset']:end]):
                raise ValueError('Independent readback bytes/range mismatch')
            digests[entry['path']].update(raw)

    for pin, raw in originals:
        for offset in range(0, max(1, len(raw)), CHUNK_BYTES):
            limit = max(1, min(CHUNK_BYTES, len(raw) - offset))
            if pending and (len(pending) == MAX_ENTRIES or budget + limit > CHUNK_BYTES):
                flush()
                pending, budget = [], 0
            pending.append((dict(pin, offset=offset, limit=limit), raw))
            budget += limit
    if pending:
        flush()
    for pin, _ in originals:
        if digests[pin['path']].hexdigest() != pin['sha256']:
            raise ValueError('Independent whole-file readback checksum mismatch')


def preserve_files(prefix, root, files, request, *, output_binding=None, roles=None):
    """Preserve only the supplied finished originals. A receipt is not a role pass."""
    match = re.fullmatch(r'/api/evaluations/([A-Za-z0-9._-]+)/([A-Za-z0-9._-]+)', prefix)
    if not match:
        raise ValueError('Exact managed company/run archive path required')
    for part in match.groups():
        token(part)
    if not isinstance(files, list) or not files:
        raise ValueError('Finished original receipts required')
    names = set()
    for pin in files:
        if not isinstance(pin, dict) or set(pin) != {'path', 'sha256', 'bytes'}:
            raise ValueError('Each original requires path, SHA256 and bytes only')
        name = token(pin['path']).casefold()
        if name in names:
            raise ValueError('Duplicate original filename')
        names.add(name)
    root = Path(root).resolve()
    roles = roles or {}
    pending, budget = [], 0

    def entry(pin, raw, offset=0):
        role = roles.get(pin['path'], 'other')
        if role not in ROLES:
            raise ValueError('Unknown archive role')
        result = dict(path=pin['path'], sha256=pin['sha256'], total_bytes=pin['bytes'],
                      offset=offset, content_base64=base64.b64encode(raw).decode(), role=role)
        if output_binding is not None:
            result['output_binding'] = output_binding
        return result

    def flush():
        _upload(prefix, [entry(pin, raw) for pin, raw in pending], request)
        _readback(prefix, pending, request)

    # Keep a bounded group in memory; finish each group before reading more
    # originals. Large originals are independently checked before the next file.
    for pin in files:
        # Published pins declare the byte budget; flush a complete group before
        # touching another original (which can have disappeared or changed).
        if pending and (len(pending) == MAX_ENTRIES or budget == CHUNK_BYTES
                        or (type(pin['bytes']) is int and budget + pin['bytes'] > CHUNK_BYTES)):
            flush()
            pending, budget = [], 0
        try:
            raw = _read(root, pin)
        except (ValueError, OSError):
            # Only already-validated originals may be flushed. Any ownership,
            # transport or independent-readback failure still propagates, with
            # this local error as context; never retry or skip the bad file.
            if pending:
                flush()
            raise
        if len(raw) > CHUNK_BYTES:
            offset = 0
            while offset < len(raw):
                receipts = _upload(prefix, [entry(pin, raw[offset:offset + CHUNK_BYTES], offset)], request)
                offset = receipts[0]['uploaded_bytes']
            _readback(prefix, [(pin, raw)], request)
        else:
            pending.append((pin, raw))
            budget += len(raw)
    if pending:
        flush()
    return dict(status='files_preserved', version=VERSION, files=files,
                scope='Independent archive byte readback only; analytical gates and journal completion remain required.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--api', default='http://127.0.0.1:8080')
    parser.add_argument('--symbol', required=True)
    parser.add_argument('--run', required=True)
    parser.add_argument('--root', required=True)
    parser.add_argument('--files', required=True, help='JSON array of finished original path/SHA256/byte receipts')
    parser.add_argument('--binding', help='Exact existing output invocation binding JSON; never inferred')
    parser.add_argument('--roles', help='Optional explicit archive path-to-role JSON')
    args = parser.parse_args()
    def read_json(path):
        return json.loads(Path(path).read_text(encoding='utf-8-sig')) if path else None
    result = preserve_files('/api/evaluations/' + token(args.symbol.upper()) + '/' + token(args.run),
                            args.root, read_json(args.files), HTTPStore(args.api).request,
                            output_binding=read_json(args.binding), roles=read_json(args.roles))
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
