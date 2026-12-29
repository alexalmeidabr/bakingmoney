"""Bounded archive transport only. No journal transitions or analytical shortcuts."""
import base64
import re

from evaluation_archive import ArchiveConflict, CHUNK_BYTES, LOCK, MAX_FILE_BYTES, ROLES, token

VERSION = 'evaluation_transfer_v1'
MAX_ENTRIES = 32


def entries(body):
    if not isinstance(body, dict) or set(body) != {'files'}:
        raise ValueError('Batch requires only a files array')
    files = body['files']
    if not isinstance(files, list) or not 1 <= len(files) <= MAX_ENTRIES:
        raise ValueError('Batch requires between 1 and 32 entries')
    return files


def identity(item, size_key):
    if not isinstance(item, dict):
        raise ValueError('Batch entry must be an object')
    token(item.get('path'))
    if not re.fullmatch('[0-9a-f]{64}', str(item.get('sha256'))):
        raise ValueError('Whole-file SHA256 required')
    size, offset = item.get(size_key), item.get('offset')
    if (type(size) is not int or not 0 <= size <= MAX_FILE_BYTES
            or type(offset) is not int or not 0 <= offset <= size):
        raise ValueError('Invalid file size or offset')


def upload_batch(archive, symbol, run, body, validate_upload):
    files = entries(body)
    total = 0
    allowed = {'path', 'sha256', 'total_bytes', 'offset', 'content_base64', 'role', 'output_binding'}
    # Validate envelope and resource bounds before publishing any entry.
    for item in files:
        identity(item, 'total_bytes')
        if set(item) - allowed or item.get('role', 'other') not in ROLES:
            raise ValueError('Unknown upload fields or role')
        encoded = item.get('content_base64')
        if not isinstance(encoded, str) or len(encoded) > (CHUNK_BYTES + 2) // 3 * 4:
            raise ValueError('Upload chunk exceeds 1 MiB')
        raw = base64.b64decode(encoded, validate=True)
        if item['offset'] + len(raw) > item['total_bytes']:
            raise ValueError('Chunk exceeds declared bounds')
        total += len(raw)
    if total > CHUNK_BYTES:
        raise ValueError('Batch bytes exceed 1 MiB')
    receipts = []
    for index, item in enumerate(files):
        upload = {k: v for k, v in item.items() if k != 'output_binding'}
        try:
            # Identical lock/guard order as the single-chunk route. Each chunk
            # rechecks live ownership; a batch never grants blanket permission.
            with LOCK:
                check_original = None
                if validate_upload:
                    check_original = validate_upload(symbol, run, upload, item.get('output_binding'))
                elif item.get('output_binding') is not None:
                    raise ValueError('Output binding validation is unavailable')
                receipts.append(archive.upload(symbol, run, check_original=check_original, **upload))
        except (ArchiveConflict, KeyError, FileNotFoundError, ValueError, TypeError) as exc:
            status = 409 if isinstance(exc, ArchiveConflict) else 404 if isinstance(exc, (KeyError, FileNotFoundError)) else 400
            return dict(version=VERSION, error=str(exc), receipts=receipts,
                        failed_index=index, request_complete=False), status
    return dict(version=VERSION, receipts=receipts, request_complete=True), 200


def read_batch(archive, symbol, run, body):
    files = entries(body)
    total = 0
    for item in files:
        identity(item, 'bytes')
        if set(item) != {'path', 'sha256', 'bytes', 'offset', 'limit'}:
            raise ValueError('Read requires exact file identity, offset and limit')
        limit = item['limit']
        if type(limit) is not int or not 1 <= limit <= CHUNK_BYTES:
            raise ValueError('Invalid read range')
        total += limit
    if total > CHUNK_BYTES:
        raise ValueError('Batch read budget exceeds 1 MiB')
    result = []
    for item in files:
        # This is a separate read of actual stored bytes, including whole-file
        # integrity verification. No upload receipt or cached digest substitutes.
        raw, receipt = archive.read(symbol, run, item['path'])
        if any(receipt[k] != item[k] for k in ('path', 'sha256', 'bytes')):
            raise ArchiveConflict('Readback identity differs from requested original')
        offset = item['offset']
        chunk = raw[offset:offset + item['limit']]
        end = offset + len(chunk)
        result.append(dict(receipt, offset=offset, next_offset=end, complete=end == len(raw),
                           content_base64=base64.b64encode(chunk).decode()))
    return dict(version=VERSION, files=result)
