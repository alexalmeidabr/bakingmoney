"""HTTP adapter for durable journals and detached in-app JSON jobs."""
import re
import uuid
import sqlite3
import time
from database_monitoring import monitor
from background_jobs import JobCapacity, JobConflict
from review_runs import RunConflict
from review_status import compact_status

def ai_operation(path):
    fixed = {'/api/analysis': ('handle_analysis_post', ()), '/api/analysis/rerun-scenarios': ('handle_analysis_rerun_scenarios_batch', ()), '/api/alerts/check-recent-events': ('handle_alerts_check_recent_events', ())}
    if path in fixed:
        return fixed[path]
    m = re.fullmatch('/api/analysis/([A-Za-z0-9._-]+)/rerun-scenarios', path)
    if m:
        return ('handle_analysis_rerun_scenarios', (m[1].upper(),))
    m = re.fullmatch('/api/earnings-review/([A-Za-z0-9._-]+)/(\\d+)/(generate-watchpoints|analyse-watchpoints)', path)
    if m:
        return ('handle_earnings_review_generate_watchpoints' if m[3] == 'generate-watchpoints' else 'handle_earnings_review_analyse_watchpoints', (m[1].upper(), int(m[2])))
    return None


def ai_resources(path, payload):
    match = re.match(r'/api/(analysis|earnings-review)/([A-Za-z0-9._-]+)/', path)
    if match:
        symbols = [match[2]]
    else:
        symbols = payload.get('symbols') or [payload.get('symbol')]
    resources = ['configuration']
    for symbol in symbols:
        normalized = str(symbol or '').strip().upper()
        resources.append('analysis:' + normalized if normalized else 'analysis:*')
        resources.append('earnings:' + normalized if normalized else 'earnings:*')
    if path == '/api/alerts/check-recent-events':
        resources.append('alerts')
    return tuple(resources)

def dispatch(handler, method, path, query, store_factory, jobs_factory, validate_base, validate_readback, validate_artifacts=None, validate_replacement=None):
    """Return True only when this adapter handled a request."""
    is_run = path == '/api/review-runs' or path.startswith('/api/review-runs/')
    is_job = path == '/api/jobs' or path.startswith('/api/jobs/')
    operation = ai_operation(path) if method == 'POST' else None
    if not (is_run or is_job or operation):
        return False
    try:
        if operation:
            payload = handler._read_json_body()
            if payload is None and operation[0] in ('handle_earnings_review_generate_watchpoints', 'handle_earnings_review_analyse_watchpoints'):
                payload = {}
            if not isinstance(payload, dict):
                raise ValueError('JSON object required')
            name, args = operation
            detached = object.__new__(type(handler))
            detached.path = handler.path
            detached.headers = dict(handler.headers)
            detached._read_json_body = lambda: payload
            captured = {}
            detached._send_json = lambda data, status=200: captured.update(status_code=status, data=data)

            queued_at = time.perf_counter()
            def execute():
                started = time.perf_counter()
                monitor.record('worker', 'ai:queue', (started - queued_at) * 1000)
                failed = True
                try:
                    getattr(detached, name)(*args)
                    failed = captured.get('status_code', 500) >= 400
                    return captured
                finally:
                    monitor.record('worker', 'ai:execution', (time.perf_counter() - started) * 1000, failed)
            key = handler.headers.get('X-Request-ID') or payload.get('request_id') or str(uuid.uuid4())
            job = jobs_factory().submit(key, path, payload, execute, resources=ai_resources(path, payload))
            handler._send_json({'ok': True, 'job': job, 'status_url': '/api/jobs/' + job['id']}, 202)
        elif is_job:
            if method != 'GET':
                raise ValueError('Job status is read-only; interrupted jobs require explicit reconciliation')
            jobs = jobs_factory()
            if path == '/api/jobs' and query.get('request_id'):
                handler._send_json({'job': jobs.get_by_request(query['request_id'][0])})
            else:
                handler._send_json({'jobs': jobs.list()} if path == '/api/jobs' else {'job': jobs.get(path[len('/api/jobs/'):])})
        else:
            store = store_factory()
            match = re.fullmatch('/api/review-runs/([A-Za-z0-9_-]+)(/events|/recovery|/replace|/economic-contract)?', path)
            if path == '/api/review-runs':
                if method == 'GET':
                    version = (query.get('version_id') or [None])[0]
                    options = {'version_id': int(version)} if version is not None else {}
                    if query.get('limit'):
                        options['limit'] = int(query['limit'][0])
                    if query.get('status'):
                        options['status'] = query['status'][0]
                    if query.get('include_workflow'):
                        options['include_workflow'] = query['include_workflow'][0] == '1'
                    if query.get('summary'):
                        options['summary'] = query['summary'][0] == '1'
                        if version is not None and options['summary']:
                            raise ValueError('Summary history cannot claim saved-version provenance')
                    runs = store.list((query.get('symbol') or [None])[0], **options)
                    if version is not None:
                        for run in runs:
                            try:
                                validate_readback(run, int(version))
                                run['version_binding_status'] = 'verified'
                            except (ValueError, KeyError):
                                run['version_binding_status'] = 'unverified'
                    handler._send_json({'runs': runs})
                else:
                    body = handler._read_json_body()
                    if not isinstance(body, dict):
                        raise ValueError('JSON object required')
                    validate_base(body.get('symbol'), body.get('base_version_id'))
                    handler._send_json({'run': store.create(**body)}, 201)
            elif match and method == 'POST' and match[2] == '/replace':
                from review_replacement import replace
                from work_review_preflight import capabilities
                if validate_replacement is None:
                    raise ValueError('Durable saved-result verification is unavailable; no review was replaced')
                def validate_new(run):
                    validate_base(run['symbol'], run['base_version_id'])
                    if run['input_hashes'] != capabilities()['methodology_hashes']:
                        raise ValueError('Declare the current ten methodology hashes for the new review; historical pins remain unchanged')
                result = replace(store,match[1],handler._read_json_body(),validate_new,validate_old=validate_replacement)
                handler._send_json(result,201)
            elif match and method == 'GET' and match[2] == '/recovery':
                from review_recovery import recovery_plan
                handler._send_json({'recovery': recovery_plan(store.archive, store.get(match[1]))})
            elif match and method == 'GET' and match[2] == '/economic-contract':
                from economic_contract_compatibility import compatibility
                handler._send_json({'compatibility': compatibility(store.get(match[1]))})
            elif match and method == 'GET' and (not match[2]):
                run = store.get(match[1])
                handler._send_json({'run': compact_status(run) if query.get('summary') == ['1'] else run})
            elif match and method == 'POST' and match[2] == '/events':
                body = handler._read_json_body()
                if isinstance(body, dict) and body.get('action') == 'complete' and (body.get('stage') == 'readback'):
                    validate_readback(store.get(match[1]), body.get('saved_version_id'))
                if validate_artifacts and isinstance(body, dict) and body.get('action') in {'complete', 'reconcile_save', 'reconcile_readback'}:
                    validate_artifacts(store.get(match[1]), body)
                if validate_artifacts and isinstance(body, dict) and body.get('action') == 'activity':
                    activity = body.get('activity')
                    if not isinstance(activity, dict):
                        raise ValueError('Invalid activity')
                    validate_artifacts(store.get(match[1]), {'artifacts': activity.get('artifacts', [])})
                if validate_artifacts and isinstance(body, dict) and body.get('action') in {'challenge_decision', 'measurement'}:
                    validate_artifacts(store.get(match[1]), body)
                run = store.update(match[1], body)
                if query.get('compact_receipt') == ['1']:
                    handler._send_json({'run': compact_status(run), 'event_receipt': {
                        'event_id': body.get('event_id'), 'action': body.get('action'),
                        'current_revision': run['revision']}})
                else:
                    handler._send_json({'run': run})
            else:
                raise KeyError('Unknown review route')
    except (RunConflict, JobConflict) as e:
        handler._send_json({'error': str(e)}, 409)
    except JobCapacity as e:
        handler._send_json({'error': str(e)}, 429)
    except (KeyError, FileNotFoundError) as e:
        handler._send_json({'error': str(e)}, 404)
    except (ValueError, TypeError) as e:
        handler._send_json({'error': str(e)}, 400)
    except sqlite3.OperationalError:
        handler._send_json({'error': 'Operational status is temporarily unavailable; no work was replayed'}, 503)
    return True
