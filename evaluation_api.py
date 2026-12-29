"""HTTP adapter for the managed evaluation archive (no model or valuation calls)."""
import base64
import re
import sqlite3
from evaluation_archive import ArchiveConflict, MAX_FILE_BYTES, LOCK


def dispatch(handler, method, path, query, archive, validate_base, verify_version, latest_version, verify_source=None, record_acceptance=None, validate_upload=None):
    if not path.startswith('/api/evaluations/'):
        return False
    try:
        match = re.fullmatch(r'/api/evaluations/([A-Za-z0-9._-]+)(?:/([A-Za-z0-9._-]+)(?:/(files|accept|files-batch|read-batch)(?:/([A-Za-z0-9._-]+))?)?)?', path)
        if not match:
            raise KeyError('Unknown evaluation route')
        symbol, run, action, filename = match.groups()
        symbol = symbol.upper()
        if method == 'GET':
            if filename and action == 'files':
                raw, receipt = archive.read(symbol, run, filename)
                if (query.get('download') or ['0'])[0] == '1':
                    handler.send_response(200)
                    handler.send_header('Content-Type', 'application/octet-stream')
                    handler.send_header('Content-Disposition', f'attachment; filename="{filename}"')
                    handler.send_header('Content-Length', str(len(raw)))
                    handler.end_headers()
                    handler.wfile.write(raw)
                else:
                    offset = int((query.get('offset') or ['0'])[0])
                    limit = int((query.get('limit') or ['1048576'])[0])
                    if offset < 0 or offset > len(raw) or not 1 <= limit <= 1048576:
                        raise ValueError('Invalid read range')
                    chunk = raw[offset:offset + limit]
                    handler._send_json(dict(receipt, offset=offset, content_base64=base64.b64encode(chunk).decode(), next_offset=offset+len(chunk), complete=offset+len(chunk)==len(raw)))
            elif run and not action:
                handler._send_json({'evaluation': archive.get(symbol, run)})
            elif not run:
                index = archive.index(symbol)
                context = latest_version(symbol)
                if isinstance(context, dict):
                    latest = context['latest_saved_version_id']
                    versions = context['versions']
                    invalid = {}
                    for m in index['evaluations']:
                        if m['status'] != 'accepted':
                            continue
                        binding = versions.get(str(m['saved_version_id']))
                        valid = binding == {'submission_hash': m['submission_hash'], 'base_version_id': m['base_version_id']}
                        m['binding_status'] = 'verified' if valid else 'unverified'
                        if not valid:
                            key = str(m['saved_version_id'])
                            invalid[key] = index['accepted_versions'].pop(key)
                    index['unverified_accepted_versions'] = invalid
                    index['external_overlay_version_ids'] = context['external_overlay_version_ids']
                else:
                    latest = context
                    index['external_overlay_version_ids'] = []
                index['coverage_scope'] = 'base_version'
                index['latest_saved_version_id'] = latest
                index['current_accepted'] = (index['accepted_versions'].get(str(latest))
                    if latest not in index['external_overlay_version_ids'] else None)
                handler._send_json(index)
            else:
                raise KeyError('Unknown evaluation route')
        elif method == 'POST':
            # Bound the envelope before BaseHTTPRequestHandler reads/decodes it.
            if int(handler.headers.get('Content-Length', '0')) > 1500000:
                raise ValueError('Upload request exceeds 1.5 MB; send smaller chunks')
            body = handler._read_json_body()
            if not isinstance(body, dict):
                raise ValueError('JSON object required')
            if run and action in {'files-batch', 'read-batch'} and not filename:
                from evaluation_transfer import upload_batch, read_batch
                if action == 'read-batch':
                    handler._send_json(read_batch(archive, symbol, run, body))
                else:
                    result, status = upload_batch(archive, symbol, run, body, validate_upload)
                    handler._send_json(result, status)
            elif run and action == 'files' and not filename:
                identity=body.pop('output_binding',None)
                with LOCK:
                    check_original = None
                    if validate_upload: check_original = validate_upload(symbol,run,body,identity)
                    elif identity is not None: raise ValueError('Output binding validation is unavailable')
                    result=archive.upload(symbol, run, check_original=check_original, **body)
                handler._send_json(result)
            elif run and action == 'accept' and not filename:
                accepted = archive.accept(symbol, run, verify_version=verify_version, verify_source=verify_source, **body)
                response = {'evaluation': accepted}
                if record_acceptance:
                    try:
                        record_acceptance(accepted)
                    except (ValueError, KeyError, OSError, sqlite3.Error):
                        response['workflow_trace_warning'] = 'Archive accepted; activity trace could not be recorded. Reconcile this journal without saving another valuation.'
                handler._send_json(response)
            elif run and not action:
                try:
                    archive.get(symbol, run)
                except KeyError:
                    if not body.get('historical', False):
                        validate_base(symbol, body.get('base_version_id'))
                    else:
                        verify_version({'symbol': symbol, 'historical': True}, body.get('base_version_id'), None)
                # Existing runs reconcile their original pins even after valuation save.
                handler._send_json({'evaluation': archive.create(symbol, run, **body)}, 201)
            else:
                raise KeyError('Unknown evaluation route')
        else:
            raise KeyError('Unsupported evaluation method')
    except ArchiveConflict as exc:
        handler._send_json({'error': str(exc)}, 409)
    except (KeyError, FileNotFoundError) as exc:
        handler._send_json({'error': str(exc)}, 404)
    except (ValueError, TypeError, AttributeError) as exc:
        handler._send_json({'error': str(exc)}, 400)
    return True
