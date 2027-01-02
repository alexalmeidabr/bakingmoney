import asyncio
import mcp_http
from contextlib import closing, nullcontext
from concurrent.futures import ThreadPoolExecutor
from functools import wraps
import hashlib
import json
import logging
import math
import os
import sys
import re
import shutil
import sqlite3
import statistics
import tempfile
import threading
import time
import uuid
import zipfile
from copy import deepcopy
from decimal import Decimal, InvalidOperation, ROUND_CEILING, ROUND_FLOOR
from html import unescape
from datetime import date, datetime, timedelta, timezone
from http.server import HTTPServer, ThreadingHTTPServer, SimpleHTTPRequestHandler
from io import BytesIO
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlparse
from urllib.request import Request, urlopen

from dotenv import load_dotenv

from momentum_service import calculate_momentum_snapshot
from key_variable_review_preflight import review_key_variable_packet
from agentic_review_provenance import (
    AgenticProvenanceError,
    validate_full_review_provenance,
)
from evidence_provenance import validate_evidence_provenance, validate_evidence_candidate, validate_pack_structure
from work_review_preflight import capabilities as work_review_capabilities
from economic_review import EconomicReviewError, review_context, validate_economic_review
from legacy_economic_review import verify_original_checkpoint
from key_variable_scoring_preview import (
    FIVE_YEAR_OUTCOME_V2,
    SUPPORT_CALCULATION_V2,
    calculate_key_variable_support_preview,
)
from rating_model_v2 import (
    RATING_MODEL_V2, DEFAULT_RATING_SETTINGS_V2,
    evaluate_rating_v2, validate_rating_settings_v2,
)
from linear_model_v2 import (
    LINEAR_MODEL_V2, DEFAULT_LINEAR_SETTINGS_V2, WEIGHTS as LINEAR_V2_WEIGHTS,
    validate_linear_settings_v2, evaluate_linear_v2, allocate_linear_v2,
)
from key_variable_review_drafts import (
    ReviewDraftConflict,
    create_review_draft,
    get_review_draft,
    list_review_drafts,
    revise_review_draft,
)
import action_plan_prices
import cash_management
from background_jobs import JobManager, JobConflict, report_progress
from request_concurrency import ActivityGate, MaintenanceBusy
from tws_worker import TwsWorker, TwsCapacity
from ib_connections import active_profile, profile_settings, validate_accounts, bind_accounts, ProfileError
from review_runs import ReviewRunStore
from operational_api import dispatch as dispatch_operational_request, ai_operation
from evaluation_api import dispatch as dispatch_evaluation_request
from evaluation_archive import EvaluationArchive
import company_news
import evaluation_backup
import database_monitoring as db_monitoring
import system_monitor as sm
from paper_execution import PaperStore, PaperService, is_paper_account_id
import paper_trading_api
import portfolio_refresh

from analysis_service import (
    AnalysisValidationError,
    SCENARIO_ORDER,
    SCENARIO_SET,
    calculate_confidence_breakdown,
    calculate_expected_price,
    calculate_overall_confidence,
    calculate_upside,
    extract_json_payload,
    normalize_driver_category,
    parse_analysis_payload,
    validate_scenario_rows,
    _safe_tenth_0_10,
)

evaluation_backup.recover_pending(Path(__file__).parent / "backups")
load_dotenv()

HOST = "127.0.0.1"
PORT = 8080
BASE_DIR = Path(__file__).parent
STATIC_DIR = BASE_DIR / "static"
DB_PATH = BASE_DIR / "bakingmoney.db"
_job_managers = {}
_job_manager_lock = threading.Lock()
_activity_gate = ActivityGate()
_tws_worker = None
_paper_tws_worker = None
_tws_worker_lock = threading.Lock()
_paper_services = {}
_paper_service_lock = threading.Lock()


def get_paper_service():
    key = str(DB_PATH)
    with _paper_service_lock:
        if key not in _paper_services:
            from paper_broker import PaperBroker
            _paper_services[key] = PaperService(PaperStore(DB_PATH), lambda: PaperBroker(sys.modules[__name__]), _activity_gate)
        return _paper_services[key]


def paper_restore_blocked():
    conn = get_db_connection()
    try:
        exists = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='paper_control'").fetchone()
    finally:
        conn.close()
    if not exists: return False
    store = PaperStore(DB_PATH)
    control = store.control()
    return bool(control['state'] in {'running', 'manual'} or control.get('busy') or control.get('command') or store.orders(active=True))
_ib_profile_status = {}
_ib_profile_status_lock = threading.Lock()


def get_ib_profiles():
    return profile_settings(IB_HOST, IB_PORT, IB_CLIENT_ID, os.environ)


def run_ib_profile(profile_id, callback):
    if profile_id not in get_ib_profiles():
        raise ProfileError('The account connection profile is disabled.')
    token = active_profile.set(profile_id)
    try:
        return get_tws_worker().call(callback)
    finally:
        active_profile.reset(token)


def set_ib_profile_status(profile_id, status, message=None, successful=False):
    with _ib_profile_status_lock:
        state = dict(_ib_profile_status.get(profile_id, {}))
        state.update(status=status, message=message, checked_at=utc_now_iso())
        if successful:
            state['last_successful_refresh_at'] = utc_now_iso()
        _ib_profile_status[profile_id] = state


def ib_connection_statuses():
    with _ib_profile_status_lock:
        states = deepcopy(_ib_profile_status)
    return [dict(profile_id=p.id, environment=p.id, host=p.host, port=p.port,
                 readonly=True, **(dict(status='configuration_error', message=p.error) if p.error
                                  else states.get(p.id, {'status': 'not_checked', 'message': None})))
            for p in get_ib_profiles().values()]


def ib_profile_for_account(account_id):
    conn = get_db_connection()
    try:
        account = get_ib_account(conn, account_id)
    finally:
        conn.close()
    if not account:
        raise ProfileError('Select a saved account, or use Discover / Refresh all first.')
    profile_id = account.get('connection_profile')
    configured = get_ib_profiles()
    paper = configured.get('paper')
    if not profile_id:
        profile_id = 'paper' if paper and account_id in paper.expected_accounts else 'live'
    if profile_id not in configured:
        raise ProfileError('This account connection profile is disabled; saved data was preserved.')
    if configured[profile_id].error:
        raise ProfileError(configured[profile_id].error)
    return profile_id


def account_profile_disabled(account_id):
    if not account_id:
        return False
    conn = get_db_connection()
    try:
        account = get_ib_account(conn, account_id)
    finally:
        conn.close()
    return bool(account and account.get('connection_profile')
                and account['connection_profile'] not in get_ib_profiles())


def get_tws_worker():
    global _tws_worker, _paper_tws_worker
    with _tws_worker_lock:
        if active_profile.get() == 'paper':
            if _paper_tws_worker is None:
                _paper_tws_worker = TwsWorker(close_paper_tws_connection, profile='paper')
            return _paper_tws_worker
        if _tws_worker is None:
            _tws_worker = TwsWorker(close_tws_connection, profile='live')
        return _tws_worker


def close_tws_connection():
    global _ib
    if _ib is not None:
        try:
            _ib.disconnect()
        finally:
            _ib = None


def close_paper_tws_connection():
    global _paper_ib
    if _paper_ib is not None:
        try:
            _paper_ib.disconnect()
        finally:
            _paper_ib = None


def on_tws_worker(function):
    @wraps(function)
    def run(*args, **kwargs):
        return get_tws_worker().call(lambda: function(*args, **kwargs))
    return run


def request_resources(handler, method, path):
    # Journals and archives have their own revisions/transactions. Preflights
    # only validate data. Work dry runs never acquire a business write lease.
    if (path.startswith(('/api/review-runs', '/api/jobs', '/api/evaluations'))
            or path.endswith(('/preflight', '/candidate-preflight', '/scoring-preview', '/economic-review/context'))
            or path == '/api/configuration/prompts/preview'):
        return ()
    if method == 'GET':
        query = parse_qs(urlparse(handler.path).query)
        refreshing = str(query.get('refresh', ['0'])[0]).lower() in {'1', 'true', 'yes', 'on'}
        if path == '/api/positions' and refreshing:
            if 'paper' in get_ib_profiles():
                account_id = query.get('account_id', [None])[0]
                try:
                    profile = ib_profile_for_account(account_id) if account_id else None
                except ProfileError:
                    profile = None
                return ('portfolio-refresh:' + profile,) if profile else ('portfolio-refresh:live', 'portfolio-refresh:paper')
            return ('portfolio-refresh',)
        return ()
    if method == 'HEAD' or ai_operation(path):
        return ()
    if path.endswith('/agent-scenarios'):
        payload = handler._read_json_body()
        handler._read_json_body = lambda: payload
        if isinstance(payload, dict) and payload.get('dry_run') is True:
            return ()
    if path == '/api/analysis/momentum/update':
        # Reserve the affected snapshots before fetching bars. A second request
        # must not commit an older calculation after a newer one has finished.
        payload = handler._read_json_body()
        handler._read_json_body = lambda: payload
        requested = payload.get('symbols') if isinstance(payload, dict) else None
        if not isinstance(requested, list) or not requested:
            return ('momentum:*',)
        symbols = {normalize_symbol(item) for item in requested}
        return tuple('momentum:' + symbol for symbol in sorted(symbols) if symbol) or ('momentum:*',)
    if path == '/api/analysis/refresh-prices':
        return ()  # Network I/O precedes short, independent database updates.
    match = re.match(r'/api/analysis/versions/(\d+)', path)
    if match:
        conn = get_db_connection()
        try:
            row = conn.execute('''SELECT r.symbol FROM analysis_versions v
                JOIN analysis_roots r ON r.id=v.analysis_root_id WHERE v.id=?''', (int(match[1]),)).fetchone()
            return ('analysis:' + row['symbol'],) if row else ('analysis:*',)
        finally:
            conn.close()
    match = re.match(r'/api/(analysis|earnings-review)/([A-Za-z0-9._-]+)', path)
    if match:
        if match[1] == 'analysis' and match[2] == 'import-from-positions':
            return ('analysis:*', 'configuration')
        if match[1] == 'earnings-review' and match[2] in ('calendar', 'symbols'):
            return ('earnings-calendar',)
        return (('analysis:' if match[1] == 'analysis' else 'earnings:') + match[2].upper(),)
    if path.startswith('/api/configuration/'):
        return ('configuration',)
    if path.startswith('/api/alerts'):
        return ('alerts',)
    if path == '/api/manual-execution-quotes/refresh':
        if 'paper' in get_ib_profiles():
            account_id = parse_qs(urlparse(handler.path).query).get('account_id', [None])[0]
            try:
                return ('portfolio-quotes:' + ib_profile_for_account(account_id),)
            except ProfileError:
                return ('portfolio-quotes:live', 'portfolio-quotes:paper')
        return ('portfolio-quotes',)
    if path == '/api/ib-connections/refresh':
        return ('portfolio-refresh:live', 'portfolio-refresh:paper')
    if path.startswith('/api/manual-execution-triggers/'):
        return ('trigger:' + path.rsplit('/', 1)[-1].upper(),)
    if path.startswith('/api/action-plan-simulations'):
        parts = path.split('/')
        return ('simulation:' + parts[3],) if len(parts) > 3 else ('simulations',)
    return ('endpoint:' + path,)


def concurrent_request(function):
    @wraps(function)
    def run(handler, *args, **kwargs):
        if getattr(handler, 'headers', {}).get('X-BakingMoney-Mobile-Read'):
            from mobile_access import canonical_read_target
            try:
                if function.__name__ != 'do_GET' or handler.client_address[0] not in ('127.0.0.1', '::1'):
                    raise ValueError('Mobile reads require loopback GET')
                canonical_read_target(handler.path)
            except ValueError:
                return handler._send_json({'error': 'Mobile read-only route denied'}, status=403)
            with db_monitoring.read_only_scope():
                return observed(handler, *args, **kwargs)
        return observed(handler, *args, **kwargs)

    def observed(handler, *args, **kwargs):
        path = urlparse(handler.path).path
        # The MCP envelope delegates to the existing loopback API. Admission
        # and business leases belong to that inner request, including backups.
        if path in ('/mcp', '/mcp/health'):
            return mcp_http.handle_request(handler, function.__name__[3:])
        exclusive = path in ('/api/backup/import', '/api/backup/export')
        measured = path.startswith('/api/') and path not in ('/api/admin/database-health', '/api/admin/system-monitor')
        started = time.perf_counter()
        handler._monitor_status = 500
        handler._monitor_failure = False
        trace_scope = sm.request(function.__name__[3:].upper(), path) if measured else sm.suspend()
        with trace_scope as trace:
            return dispatch(handler, trace, path, exclusive, measured, started, *args, **kwargs)

    def dispatch(handler, trace, path, exclusive, measured, started, *args, **kwargs):
        if measured:
            with db_monitoring.monitor.lock:
                db_monitoring.monitor.active += 1
        try:
            with sm.span('application.access'):
                admission = _activity_gate.enter(exclusive=exclusive)
                admission.__enter__()
            try:
                if exclusive and get_job_manager().has_pending():
                    raise JobConflict('Wait for pending AI jobs before backup maintenance')
                resources = request_resources(handler, function.__name__[3:], path)
                scope = get_job_manager().mutation(resources) if resources else nullcontext()
                with scope, sm.span('application.dispatch'):
                    return function(handler, *args, **kwargs)
            finally:
                admission.__exit__(*sys.exc_info())
        except (JobConflict, MaintenanceBusy) as exc:
            return handler._send_json({'error': str(exc)}, status=409)
        except TwsCapacity as exc:
            return handler._send_json({'error': str(exc)}, status=503)
        except BaseException:
            handler._monitor_failure = True
            raise
        finally:
            if measured:
                elapsed = (time.perf_counter() - started) * 1000
                status = getattr(handler, '_monitor_status', 500)
                db_monitoring.monitor.record('http', db_monitoring.route_label(path) + ' ' + str(status), elapsed, status >= 500)
                if exclusive:
                    db_monitoring.monitor.record('backup', path.rsplit('/', 1)[-1] + ':' + str(status), elapsed, status >= 400)
                with db_monitoring.monitor.lock:
                    db_monitoring.monitor.active -= 1
                sm.recorder.finish(trace, 500 if handler._monitor_failure else status)
    return run


def operational_db_path():
    path = Path(DB_PATH)
    return path.with_name(path.stem + '.operations.db')


def news_followed_companies():
    with closing(get_db_connection()) as conn:
        return [dict(row) for row in conn.execute("""SELECT r.symbol,
            COALESCE(v.company_name,r.symbol) AS company_name FROM analysis_roots r
            LEFT JOIN analysis_versions v ON v.id=(SELECT id FROM analysis_versions
            WHERE analysis_root_id=r.id ORDER BY version_number DESC LIMIT 1)
            ORDER BY r.symbol""").fetchall()]


def validate_news_lineage(symbol, body):
    # Historical observations may legitimately refer to a superseded Base.
    with closing(get_db_connection()) as conn:
        if not conn.execute("SELECT id FROM analysis_roots WHERE symbol=?", (symbol,)).fetchone():
            raise ValueError('News observations require an existing company')
        for field in ('base_version_id', 'saved_version_id'):
            if field in body and not conn.execute("""
                SELECT 1 FROM analysis_versions v JOIN analysis_roots r ON r.id=v.analysis_root_id
                WHERE v.id=? AND r.symbol=?""", (body[field], symbol)).fetchone():
                raise ValueError('News version does not belong to this company')
    if body.get('review_run_id'):
        run = ReviewRunStore(operational_db_path()).get(body['review_run_id'])
        if run.get('abandonment'):
            raise ValueError('Abandoned review publications are historical; link a fresh authorized review instead')
        if (run['symbol'] != symbol or run['base_version_id'] != body.get('base_version_id')
                or ('saved_version_id' in body and
                    run['stages']['save'].get('saved_version_id') != body['saved_version_id'])):
            raise ValueError('News review reference does not match company/version lineage')
        if body.get('status') == 'updated':
            saved = body['saved_version_id']
            if run['stages']['readback'].get('status') != 'completed':
                raise ValueError('Model Updated requires completed journal readback')
            validate_review_readback(run, saved)


def get_job_manager():
    key = str(DB_PATH)
    with _job_manager_lock:
        if key not in _job_managers:
            _job_managers[key] = JobManager(operational_db_path())
        return _job_managers[key]


def _blind_review_rows(conn, base_version_id):
    return conn.execute("""SELECT id, variable_text, variable_type, driver_category
                           FROM analysis_version_key_variables
                           WHERE analysis_version_id = ? ORDER BY id""", (base_version_id,)).fetchall()


def validate_review_base(symbol, base_version_id, *, blind_input=None):
    from review_runs import RunConflict
    conn = get_db_connection()
    try:
        if blind_input is not None:
            conn.execute('BEGIN')  # Read the latest ID and its predecessor rows in the same snapshot.
        row = conn.execute("""SELECT v.id FROM analysis_versions v
            JOIN analysis_roots r ON r.id=v.analysis_root_id
            WHERE r.symbol=? ORDER BY v.version_number DESC LIMIT 1""", (normalize_symbol(symbol),)).fetchone()
        if not row or row['id'] != base_version_id:
            raise RunConflict('Pinned review Base is no longer the latest saved version')
        if blind_input is not None:
            from agentic_review_provenance import blind_reviewer_input, canonical_hash
            rows = _blind_review_rows(conn, base_version_id)
            base = blind_input.get('base_case')
            expected = blind_reviewer_input(symbol, base_version_id, blind_input.get('core_evidence_pack'), base, rows)
            if (not isinstance(base, dict) or not base
                    or type(blind_input.get('base_version_id')) is not int
                    or canonical_hash(blind_input) != canonical_hash(expected)):
                raise RunConflict('Require the complete score-blind input for the pinned Base')
    finally:
        conn.close()


def targeted_baseline(symbol, base_version_id, *, fresh=False):
    """Pin the complete saved case and applicable settings, excluding live quote/portfolio data."""
    from review_runs import RunConflict
    from agentic_review_provenance import canonical_hash
    with closing(get_db_connection()) as conn:
        conn.execute('BEGIN')
        row = conn.execute("""SELECT v.*, r.manual_price FROM analysis_versions v
            JOIN analysis_roots r ON r.id=v.analysis_root_id
            WHERE r.symbol=? ORDER BY v.version_number DESC LIMIT 1""", (symbol,)).fetchone()
        if not row or row['id'] != base_version_id:
            raise RunConflict('Targeted Base is no longer the latest saved version')
        snapshot = dict(version=dict(row), probabilities=get_scenario_probability_settings(conn),
                        ratings=get_rating_settings_v2(conn), linear=get_linear_settings_v2(conn))
        for table in ('analysis_version_scenarios', 'analysis_version_scenario_passes',
                      'analysis_version_key_variables', 'analysis_version_removed_variables',
                      'analysis_external_scenarios'):
            snapshot[table] = [dict(record) for record in conn.execute(
                f'SELECT * FROM {table} WHERE analysis_version_id=? ORDER BY rowid', (base_version_id,))]
        if fresh:
            snapshot['outlier_filter'] = get_scenario_generation_config(conn)['scenario_outlier_filter_enabled']
            private = [row['business_model_text'], row['business_summary_text']]
            return dict(sha256=canonical_hash(snapshot), variables=_base_variable_rows(conn, base_version_id),
                        private_text=private)
        return dict(sha256=canonical_hash(snapshot), variables=_base_variable_rows(conn, base_version_id))


def review_store_for_work():
    return ReviewRunStore(operational_db_path(), archive=evaluation_archive(), unsaved_validator=validate_review_unsaved,
                          base_validator=validate_review_base, preview_validator=validate_supervised_preview,
                          readback_validator=validate_review_readback, targeted_baseline=targeted_baseline)


def validate_review_unsaved(run):
    """Protected actual-result check shared by amendment and replacement."""
    from review_saved_results import require_unsaved
    with closing(get_db_connection()) as conn:
        require_unsaved(conn, run)


def validate_supervised_preview(run, payload, *, economic_context_only=False, seal_only=False):
    """Called under the journal writer lock. Re-run only the dry validator."""
    if payload.get('dry_run') is not True:
        raise ValueError('Dry run required')
    if run.get('evidence_correction', {}).get('cycles'):
        from review_correction import check_submission
        check_submission(run, payload, evaluation_archive())
    with closing(get_db_connection()) as conn:
        return _submit_agent_scenarios(conn, run['symbol'], payload, tracked_run=run,
                                       economic_context_only=economic_context_only, seal_only=seal_only)


def _work_business_description(symbol, base, payload):
    return validate_step1_business_model({
        "symbol": symbol,
        "company_name": base["company_name"],
        "business_model": payload.get("business_model", base["business_model_text"]),
        "business_summary": payload.get("business_summary", base["business_summary_text"]),
    })


def _verify_saved_work_inputs(conn, run, version_id, preview, proposal):
    """Compare persisted analysis rows with the approved request, without repricing it."""
    from review_preparation import _json
    from review_proposal import fingerprint
    from review_recovery import check_archive_identity, check_file
    from review_runs import RunConflict

    def matches(raw, expected):
        return isinstance(raw, str) and fingerprint(_json(raw.encode('utf-8'))) == fingerprint(expected)

    archive = evaluation_archive()
    check_archive_identity(run, archive.get(run['symbol'], run['id']))
    request = _json(check_file(archive, run, proposal['request']))
    if _agent_submission_hash(request) != preview['submission_hash']:
        raise RunConflict('Archived request differs from the approved submission')
    business = preview.get('business_description')
    if business is None:
        # Already committed previews from before description binding.
        base = conn.execute('''SELECT company_name, business_model_text, business_summary_text
                               FROM analysis_versions WHERE id=?''', (run['base_version_id'],)).fetchone()
        if not base:
            raise RunConflict('Cannot verify the original Base business description')
        business = _work_business_description(run['symbol'], base, request)
        business['company_name'] = base['company_name']
    version = conn.execute('''SELECT core_evidence_pack_json, raw_ai_response, score_methodology,
                                     symbol, source_trigger, core_evidence_generated_at,
                                     company_name, business_model_text, business_summary_text
                              FROM analysis_versions WHERE id=?''', (version_id,)).fetchone()
    generated = request.get('core_evidence_generated_at')
    if (version['symbol'] != run['symbol'] or version['source_trigger'] != 'work_agents_full_analysis'
            or version['core_evidence_generated_at'] != (generated.strip() if generated else None)):
        raise RunConflict('Saved company, analysis source or evidence timestamp differs from the approved submission')
    if (version['company_name'] != business['company_name']
            or version['business_model_text'] != business['business_model']
            or version['business_summary_text'] != business['business_summary']):
        raise RunConflict('Saved business description differs from the approved submission')
    if (version['score_methodology'] != preview['score_methodology']
            or not matches(version['core_evidence_pack_json'], request['core_evidence_pack'])
            or not matches(version['raw_ai_response'], _work_submission_record(request, preview))):
        raise RunConflict('Saved evidence or author records differ from the approved submission')

    supplied = request['key_variables']
    if run.get('fresh'):
        from fresh_validation import translate
        supplied, _, _ = translate(supplied, request['fresh_lineage'])
    variables = _normalize_manual_key_variables(supplied)
    # A later edit to the old Base must not rewrite the history of a saved
    # removal or reclassify a justified change as an unchanged variable.
    changes = preview.get('variable_change_review')
    if changes is None:
        # Previously committed previews predate the immutable change record.
        removed = validate_variable_change_review(conn, run['base_version_id'], variables,
                                                  request.get('removed_variables'))
    else:
        removed = changes['removed_variables']
        for item, reason in zip(variables, changes['justifications'], strict=True):
            item['justification'] = reason
    saved = conn.execute('''SELECT variable_text, variable_type, driver_category, confidence, importance,
                                   justification, source_variable_ids_json, reviewed_new_variable
                            FROM analysis_version_key_variables WHERE analysis_version_id=? ORDER BY id''',
                         (version_id,)).fetchall()
    fields = ('variable_text', 'variable_type', 'driver_category', 'confidence', 'importance')
    if len(saved) != len(variables):
        raise RunConflict('Saved key variable count differs from the approved submission')
    for row, item in zip(saved, variables):
        sources = item['source_variable_ids']
        if (any(row[k] != item[k] for k in fields)
                or row['justification'] != (item['justification'] or None)
                or row['reviewed_new_variable'] != (None if sources else 1)
                or not matches(row['source_variable_ids_json'], sources)):
            raise RunConflict('Saved key variables differ from the approved submission')
    retired = conn.execute('''SELECT source_variable_id, variable_text, variable_type, driver_category,
                                     confidence, importance, justification
                              FROM analysis_version_removed_variables WHERE analysis_version_id=? ORDER BY id''',
                           (version_id,)).fetchall()
    if len(retired) != len(removed) or any(row[k] != item[k] for row, item in zip(retired, removed)
                                           for k in row.keys()):
        raise RunConflict('Saved variable removals differ from the approved submission')

    passes = conn.execute('''SELECT pass_index, raw_response_text, parsed_json, is_outlier,
                                    validation_status, rejection_reason, quality_score
                             FROM analysis_version_scenario_passes WHERE analysis_version_id=? ORDER BY pass_index''',
                          (version_id,)).fetchall()
    if len(passes) != len(request['scenario_runs']):
        raise RunConflict('Saved scenario pass count differs from the approved submission')
    if ('scenario_pass_quality_scores' in preview
            and [row['quality_score'] for row in passes] != preview['scenario_pass_quality_scores']):
        raise RunConflict('Saved scenario pass quality differs from the approved submission')
    for i, (row, original) in enumerate(zip(passes, request['scenario_runs']), 1):
        outlier = i in preview['outlier_pass_indices']
        if (row['pass_index'] != i or row['is_outlier'] != int(outlier)
                or row['validation_status'] != 'valid' or row['rejection_reason'] != ('outlier' if outlier else None)
                or not matches(row['raw_response_text'], original) or not matches(row['parsed_json'], original)):
            raise RunConflict('Saved scenario pass differs from the approved submission')


def _work_submission_record(payload, preview):
    return dict(source='work_agents', base_version_id=preview['base_version_id'],
                **({'fresh_lineage': payload['fresh_lineage'], 'fresh_review': payload['fresh_review'],
                    'fresh_receipt': preview['fresh_receipt']} if 'fresh_receipt' in preview else {}),
                probability_meta=preview['probability_meta'], runs=payload['scenario_runs'],
                evidence_provenance=payload.get('evidence_provenance') if preview.get('evidence_provenance_receipt') else None,
                evidence_provenance_receipt=preview.get('evidence_provenance_receipt'),
                review_provenance=payload.get('review_provenance'),
                review_provenance_receipt=preview.get('review_provenance_receipt'),
                economic_contract_adoption=payload.get('economic_contract_adoption'),
                economic_review=payload.get('economic_review'),
                economic_review_receipt=preview.get('economic_review_receipt'))


def _verified_supervised_result(conn, run, row):
    """Compare the immutable approved preview and the actual stored scenario inputs."""
    from review_proposal import fingerprint, read_saved_preview
    from review_runs import RunConflict
    proposal = run['stages']['scenario_validation'].get('proposal', {})
    raw = row['agent_submission_preview_json'] if row else None
    try:
        preview = read_saved_preview(raw.encode('utf-8')) if isinstance(raw, str) else None
        matches = (isinstance(preview, dict) and 'dry_run' not in preview
                   and proposal.get('decision', {}).get('outcome') == 'approve'
                   and row['agent_submission_hash'] == proposal.get('submission_hash')
                   and fingerprint(dict(preview, dry_run=True)) == proposal.get('result_hash'))
    except ValueError as exc:
        raise RunConflict('Cannot verify the approved preview in the saved result') from exc
    if not matches:
        raise RunConflict('Saved result differs from the approved preview')
    # Market-price refreshes can change CAGR without changing the saved forecasts.
    stored = conn.execute('''SELECT scenario_name, price_low, price_mid, price_high, probability
                             FROM analysis_version_scenarios WHERE analysis_version_id=?''',
                          (row['id'],)).fetchall()
    expected = {s['scenario_name']: s for s in preview['scenarios']}
    version = conn.execute('SELECT expected_price, assumptions_text FROM analysis_versions WHERE id=?',
                           (row['id'],)).fetchone()
    if (not version or version['expected_price'] != preview['scenario_set_expected_price']
            or version['assumptions_text'] != preview['assumptions']
            or len(stored) != len(expected) or {s['scenario_name'] for s in stored} != set(expected)
            or any(s[k] != expected[s['scenario_name']][k] for s in stored for k in s.keys())):
        raise RunConflict('The saved scenarios differ from the approved preview')
    try:
        _verify_saved_work_inputs(conn, run, row['id'], preview, proposal)
    except RunConflict:
        raise
    except (KeyError, OSError, ValueError, AnalysisValidationError) as exc:
        raise RunConflict('Cannot verify saved Work inputs against the approved request') from exc
    return preview


def validate_review_readback(run, saved_version_id):
    save = run['stages']['save']
    if save.get('status') != 'completed' or save.get('saved_version_id') != saved_version_id:
        raise ValueError('Readback must match the recorded save receipt')
    conn = get_db_connection()
    try:
        if run.get('supervisor_version'):
            conn.execute('BEGIN')  # Read all parts of the same committed version in one snapshot.
        row = conn.execute("""SELECT v.id, v.agent_submission_hash, v.agent_submission_preview_json FROM analysis_versions v
            JOIN analysis_roots r ON r.id=v.analysis_root_id
            WHERE r.symbol=? AND v.id=?""", (run['symbol'], saved_version_id)).fetchone()
        if run.get('supervisor_version'):
            preview = _verified_supervised_result(conn, run, row)
        else:
            preview = json.loads(row['agent_submission_preview_json'] or '{}') if row else {}
        if (not row or row['id'] == run['base_version_id']
                or row['agent_submission_hash'] != save.get('submission_hash')
                or preview.get('base_version_id') != run['base_version_id']):
            raise ValueError('Readback must match the submission hash, company and pinned Base')
    finally:
        conn.close()


def validate_new_review_archive(pins):
    """An incompatible first manifest would permanently strand a supervised run."""
    from review_recovery import check_archive_identity
    if not operational_db_path().exists():
        return
    with ReviewRunStore(operational_db_path()).connect() as operations:
        # Prefer the exact journal for older installations with case aliases.
        row = operations.execute("""SELECT data FROM work_review_runs
            WHERE symbol=? AND id=? COLLATE NOCASE
              AND json_extract(data, '$.supervisor_version') IS NOT NULL
            ORDER BY id=? DESC LIMIT 1""",
            (pins['symbol'], pins['run_id'], pins['run_id'])).fetchone()
        if row:
            check_archive_identity(json.loads(row[0]), pins)


def evaluation_archive():
    return EvaluationArchive(Path(DB_PATH).parent / 'Evaluations', validate_create=validate_new_review_archive)


def evaluation_latest_version(symbol):
    conn = get_db_connection()
    try:
        row = conn.execute("""SELECT v.id FROM analysis_versions v
            JOIN analysis_roots r ON r.id=v.analysis_root_id
            WHERE r.symbol=? ORDER BY v.version_number DESC LIMIT 1""", (symbol,)).fetchone()
        return row['id'] if row else None
    finally:
        conn.close()


def evaluation_version_context(symbol):
    conn = get_db_connection()
    try:
        rows = conn.execute("""SELECT v.id,v.agent_submission_hash,v.agent_submission_preview_json
            FROM analysis_versions v JOIN analysis_roots r ON r.id=v.analysis_root_id
            WHERE r.symbol=? ORDER BY v.version_number DESC""", (symbol,)).fetchall()
        overlays = conn.execute("""SELECT DISTINCT e.analysis_version_id FROM analysis_external_scenarios e
            JOIN analysis_versions v ON v.id=e.analysis_version_id JOIN analysis_roots r ON r.id=v.analysis_root_id
            WHERE r.symbol=? AND e.external_weight>0""", (symbol,)).fetchall()
        return {'latest_saved_version_id': rows[0]['id'] if rows else None,
                'versions': {str(r['id']): {'submission_hash': r['agent_submission_hash'],
                    'base_version_id': json.loads(r['agent_submission_preview_json'] or '{}').get('base_version_id')} for r in rows},
                'external_overlay_version_ids': [r[0] for r in overlays]}
    finally:
        conn.close()


def _archive_trace_files(manifest):
    from review_workflow import receipt
    files = []
    for name, item in manifest['files'].items():
        if item['path'] != name:
            raise ValueError('Archive filename differs from receipt: ' + name)
        files.append(receipt({k: item[k] for k in ('path', 'sha256', 'bytes')}))
    return files


def _verify_supervised_archive(store, conn, manifest, run, row, preview):
    """Check the reviewed version before its one accepted archive becomes immutable."""
    owner = preview.get('work_review_run_id')
    if not run.get('supervisor_version'):
        # A second folder may have no journal. Check the approved hash as well
        # as the preview in case the saved run ID was lost or changed.
        with store.connect() as operations:
            claimed = operations.execute("""
                SELECT 1 FROM work_review_runs WHERE symbol=?
                AND json_extract(data, '$.supervisor_version') IS NOT NULL
                AND (id=? OR json_extract(data, '$.stages.scenario_validation.proposal.submission_hash')=?
                     OR json_extract(data, '$.stages.save.saved_version_id')=?) LIMIT 1""",
                (manifest['symbol'], owner if isinstance(owner, str) else None,
                 row['agent_submission_hash'], row['id'])).fetchone()
        if claimed:
            raise ValueError('The saved version belongs to a different supervised review')
        return

    from review_recovery import check_archive_identity
    check_archive_identity(run, manifest)
    if owner != run['id']:
        raise ValueError('The saved version must identify this supervised review')
    if (run['status'] != 'completed' or run.get('restore_reconciliation_required')
            or any(state.get('status') != 'completed' or state.get('saved_version_id') != row['id']
                   or state.get('submission_hash') != row['agent_submission_hash']
                   for state in (run['stages']['save'], run['stages']['readback']))):
        raise ValueError('Complete the supervised save and readback before accepting its archive')
    _verified_supervised_result(conn, run, row)
    from review_proposal import verify_archive_originals
    # The trace includes every registered file, including supplementary
    # uploads without journal references. Check them before freezing the folder.
    archive = evaluation_archive()
    if manifest['status'] != 'accepted':
        from work_supervisor import has_record_content
        for role, ref in manifest['components'].items():
            if ref['run_id'] != run['id']:
                reason = ref.get('continued_validity')
                if not isinstance(reason, str) or not reason.strip():
                    raise ValueError('Reuse requires a continued-validity explanation in text')
            raw, _ = archive.read(run['symbol'], ref['run_id'], ref['path'])
            if not has_record_content(raw):
                raise ValueError('Nonempty accepted component required for ' + role)
    verify_archive_originals(run, archive, store=store, trace_files=_archive_trace_files(manifest))


def verify_archive_version(manifest, version_id, submission_hash, require_latest=True):
    store = ReviewRunStore(operational_db_path())
    try:
        run = store.get(manifest['run_id'])
    except KeyError:
        run = {}
    if run.get('abandonment'):
        raise ValueError('An abandoned review cannot accept an archive')
    conn = get_db_connection()
    try:
        conn.execute('BEGIN')
        row = conn.execute("""SELECT v.id,v.agent_submission_hash,v.agent_submission_preview_json
            FROM analysis_versions v JOIN analysis_roots r ON r.id=v.analysis_root_id
            WHERE r.symbol=? AND v.id=?""", (manifest['symbol'], version_id)).fetchone()
        if not row:
            raise ValueError('Archive version does not exist for this company')
        if manifest.get('historical') and submission_hash is None:
            return  # Historical import is unaccepted until independently reconciled.
        preview = json.loads(row['agent_submission_preview_json'] or '{}')
        if version_id == manifest.get('base_version_id'):
            raise ValueError('Accepted archives cover new_version base submissions only; external overlays can retain files but cannot publish an accepted set')
        if (not submission_hash or row['agent_submission_hash'] != submission_hash
                or preview.get('base_version_id') != manifest['base_version_id']):
            raise ValueError('Archive must match saved submission hash and starting version')
        _verify_supervised_archive(store, conn, manifest, run, row, preview)
        if require_latest and version_id != evaluation_latest_version(manifest['symbol']):
            raise ValueError('Reconcile the latest saved version before accepting archive')
    finally:
        conn.close()


def validate_archived_artifacts(run, event):
    archive = evaluation_archive()
    try:
        manifest = archive.get(run['symbol'], run['id'])
        if run.get('supervisor_version'):
            from review_recovery import check_archive_identity
            check_archive_identity(run, manifest)
    except KeyError as exc:
        if run.get('supervisor_version'):
            from review_runs import RunConflict
            raise RunConflict('Restore the supervised review archive before recording artifacts') from exc
        return  # Pre-archive runs remain recoverable under their original protocol.
    for item in event.get('artifacts', []):
        _, receipt = archive.read(run['symbol'], run['id'], item['path'])
        if receipt['sha256'] != item['sha256'] or receipt['bytes'] != item['bytes']:
            raise ValueError('Upload and verify stage artifacts before journal completion')


def validate_review_output_upload(symbol, run_id, body, identity):
    """Namespace ownership guard; caller holds the shared archive lock."""
    try:
        run=ReviewRunStore(operational_db_path()).get(run_id)
    except KeyError:
        if identity is not None: raise ValueError('Output invocation journal not found')
        return  # Untracked legacy evaluations retain their original upload protocol.
    if run['symbol']!=symbol: raise ValueError('Output invocation belongs to a different company')
    if run.get('abandonment'):
        raise ValueError('Abandoned review archive is historical and read-only; late outputs cannot publish')
    # Exact immutable replay does not write new bytes or change ownership.
    manifest = evaluation_archive().get(symbol, run_id)
    if run.get('supervisor_version'):
        from review_recovery import check_archive_identity
        check_archive_identity(run, manifest)
    existing = manifest['files'].get(body.get('path'))
    if existing and existing['sha256']==body.get('sha256') and existing['bytes']==body.get('total_bytes'):
        return
    from review_recovery import validate_upload
    validate_upload(run,body.get('path'),identity)
    if run.get('supervisor_version'):
        from work_supervisor import reserved_document_check
        return reserved_document_check(run, body['path'], body.get('sha256'))


def record_archive_acceptance(manifest):
    """Record an observed system operation without reopening analytical stages."""
    from review_recovery import MAX_FILES
    store = ReviewRunStore(operational_db_path(), archive=evaluation_archive())
    try:
        run = store.get(manifest['run_id'])
    except KeyError:
        return  # Historical imports need not have an external-agent journal.
    if (run['symbol'] != manifest['symbol'] or run['base_version_id'] != manifest['base_version_id']
            or run['stages']['save'].get('saved_version_id') != manifest['saved_version_id']
            or run['stages']['save'].get('submission_hash') != manifest['submission_hash']):
        raise ValueError('Archive trace does not match the recorded saved version')
    supervised = bool(run.get('supervisor_version'))
    if not supervised and 'archive-acceptance' in run.get('activities', {}):
        return
    event_ids = set()
    if supervised:
        with store.connect() as conn:
            event_ids = {row[0] for row in conn.execute(
                "SELECT event_id FROM work_review_events WHERE run_id=? AND event_id LIKE 'archive-acceptance%'",
                (run['id'],))}
    # A run can contain multiple full bundles. Record bounded parts first so
    # replay can resume after interruption without claiming a complete trace.
    files = _archive_trace_files(manifest)
    if len(files) > MAX_FILES:
        files.sort(key=lambda pin: pin['path'])
    parents = [n['id'] for n in run['workflow']['nodes'] if n.get('stage') == 'readback'
               and n.get('lease_id') and not n.get('historical')]
    for offset in range(0, max(1, len(files)), MAX_FILES):
        final = offset + MAX_FILES >= len(files)
        name = 'archive-acceptance' if final else 'archive-acceptance-' + str(offset // MAX_FILES + 1)
        part = files[offset:offset + MAX_FILES]
        activity = dict(label='Archive acceptance' if final else 'Archive documents',
                        kind='system', status='completed', depends_on=parents,
                        task='Bind verified evaluation documents to the independently read-back saved version.',
                        message='Accepted version ID ' + str(manifest['saved_version_id']), artifacts=part)
        # Activity IDs and event IDs share their namespaces with user work.
        # Reuse only a matching trace. Keep unrelated entries unchanged.
        base_name, suffix = name, 0
        while True:
            event_id = name + '-' + manifest['submission_hash']
            prior = run.get('activities', {}).get(name)
            if not supervised:
                if prior and (prior['kind'] != 'system' or prior['status'] != 'completed' or prior['artifacts'] != part):
                    raise ValueError('Archive trace conflicts with a recorded activity')
                break
            if (prior and not prior.get('historical')
                    and all(prior.get(k) == v for k, v in activity.items() if k != 'artifacts')
                    and sorted(prior['artifacts'], key=lambda pin: pin['path'])
                    == sorted(part, key=lambda pin: pin['path'])):
                break
            if not prior and event_id not in event_ids:
                break
            suffix += 1
            name = f'{base_name}-r{suffix}'
        if not prior:
            run = store.update(run['id'], dict(expected_revision=run['revision'], action='activity',
                event_id=event_id, activity=dict(activity, id=name)))
        parents = [name]


_session_received_quotes = {}
_session_manual_verified_quotes = {}
_session_manual_explicit_quotes = {}
PERF_LOG_ENABLED = os.getenv("BAKINGMONEY_PERF_LOG", "").strip().lower() in {"1", "true", "yes"}


def log_performance(operation, started_at, **counts):
    if PERF_LOG_ENABLED:
        suffix = " ".join(f"{key}={value}" for key, value in counts.items())
        logger.info("PERF operation=%s duration_ms=%.3f %s", operation, (time.perf_counter() - started_at) * 1000, suffix)
ENV_PATH = BASE_DIR / ".env"
BACKUP_DIR = BASE_DIR / "backups"
UPLOADS_DIR = BASE_DIR / "uploads"
BACKUP_IMPORT_MAX_BYTES = evaluation_backup.MAX_PACKAGE_BYTES
BACKUP_EXPORT_FILENAME_PREFIX = "bakingmoney-backup"
BACKUP_PACKAGE_DB_FILENAME = "bakingmoney.db"
BACKUP_PACKAGE_ENV_FILENAME = ".env"
BACKUP_PACKAGE_MANIFEST_FILENAME = "manifest.json"
BACKUP_PACKAGE_TUNNEL_FILENAME = "mcp-tunnel.json"
MCP_TUNNEL_METADATA_PATH = BASE_DIR / ".mcp-tunnel.json"
LEGACY_TUNNEL_CONFIG_PATH = Path.home() / "OneDrive" / "Documents" / "ChatGPT" / "BakingMoney" / "bakingmoney-tunnel.yaml"
MCP_TUNNEL_ID_PATTERN = re.compile(r"^tunnel_[A-Za-z0-9]+$")


def _backup_tunnel_identity():
    if MCP_TUNNEL_METADATA_PATH.is_file():
        try:
            return _validated_tunnel_identity(MCP_TUNNEL_METADATA_PATH.read_bytes())
        except (ValueError, OSError):
            pass
    for config_path in (BASE_DIR / "bakingmoney-tunnel.yaml", LEGACY_TUNNEL_CONFIG_PATH):
        if config_path.is_file():
            for line in config_path.read_text(encoding="utf-8").splitlines():
                match = re.fullmatch(r"\s*tunnel_id:\s*(tunnel_[A-Za-z0-9]+)\s*", line)
                if match:
                    return {"tunnel_id": match.group(1)}
    return None


def _validated_tunnel_identity(raw):
    if len(raw) > 1024:
        raise ValueError("Tunnel identity is too large")
    data = json.loads(raw.decode("utf-8"))
    if not isinstance(data, dict) or not MCP_TUNNEL_ID_PATTERN.fullmatch(str(data.get("tunnel_id", ""))):
        raise ValueError("Tunnel identity is invalid")
    return {"tunnel_id": data["tunnel_id"]}
LEGACY_IB_ACCOUNT_ID = "__legacy__"
MULTIPLE_IB_ACCOUNTS_REFRESH_ERROR = (
    "Multiple Interactive Brokers accounts were detected and this API endpoint is not account-selectable yet. "
    "No portfolio data was changed."
)
MULTIPLE_IB_ACCOUNTS_API_LIMITATION = (
    "Multiple Interactive Brokers accounts are cached. Account selection is not available in this API yet."
)
ACCOUNT_SELECTION_REQUIRED_ERROR = "Portfolio account selection is required."
ACCOUNT_NOT_FOUND_ERROR = "Portfolio account was not found."
PORTFOLIO_DATA_UNAVAILABLE_ERROR = "Portfolio data is not available for this account yet."
BACKUP_REQUIRED_TABLES = (
    "analysis_symbols",
    "analysis_scenarios",
    "analysis_key_variables",
    "analysis_roots",
    "analysis_versions",
    "analysis_version_scenarios",
    "analysis_version_key_variables",
    "analysis_version_scenario_passes",
    "analysis_external_scenarios",
    "analysis_final_scenario_overlays",
    "analysis_key_variable_edits",
    "analysis_business_model_edits",
    "analysis_business_summary_edits",
    "earnings_watchpoint_sets",
    "earnings_watchpoints",
    "earnings_review_symbols",
    "earnings_reviews",
    "earnings_review_watchpoints",
    "earnings_review_documents",
    "earnings_review_watchpoint_results",
    "earnings_calendar_entries",
    "app_settings",
    "positions_cache",
    "thesis_review_alerts",
    "recent_event_checks",
    "analysis_momentum_snapshots",
)

IB_HOST = os.getenv("IB_HOST", "127.0.0.1")
IB_PORT = int(os.getenv("IB_PORT", "7496"))
IB_CLIENT_ID = int(os.getenv("IB_CLIENT_ID", "7"))
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "").strip()
OPENAI_MODEL = os.getenv("OPENAI_MODEL", "gpt-5-mini")
OPENAI_REASONING_EFFORT = os.getenv("OPENAI_REASONING_EFFORT", "medium").strip().lower() or "medium"
OPENAI_CORE_EVIDENCE_MODEL = os.getenv("OPENAI_CORE_EVIDENCE_MODEL", "").strip()
OPENAI_CORE_EVIDENCE_REASONING_EFFORT = os.getenv("OPENAI_CORE_EVIDENCE_REASONING_EFFORT", "").strip().lower()
OPENAI_TEMPERATURE_RAW = os.getenv("OPENAI_TEMPERATURE", "0.1")
OPENAI_WEB_SEARCH_TOOL_CANDIDATES = ("web_search", "web_search_preview")
OPENAI_REQUEST_TIMEOUT_SECONDS = float(os.getenv("OPENAI_REQUEST_TIMEOUT_SECONDS", "60"))
OPENAI_RECENT_EVENT_REQUEST_TIMEOUT_SECONDS = float(os.getenv("OPENAI_RECENT_EVENT_REQUEST_TIMEOUT_SECONDS", "120"))
OPENAI_STEP_TIMEOUT_OVERRIDES = {
    "earnings_watchpoint_analysis": {1: 120.0, 2: 180.0},
}
NO_PRICE_WARNING = "No live API market data (delayed/unavailable)"
ANALYSIS_PROMPT_SETTING_KEY_BUSINESS_MODEL = "analysis_prompt_business_model"
ANALYSIS_PROMPT_SETTING_KEY_KEY_VARIABLES = "analysis_prompt_key_variables"
ANALYSIS_PROMPT_SETTING_KEY_SCENARIOS = "analysis_prompt_scenarios"
ANALYSIS_PROMPT_SETTING_KEY_CORE_EVIDENCE_PACK = "analysis_prompt_core_evidence_pack"
ANALYSIS_PROMPT_SETTING_KEY_RECENT_EVENT_CANDIDATE = "analysis_prompt_recent_event_candidate"
ANALYSIS_PROMPT_SETTING_KEY_RECENT_EVENT_CHECK = "analysis_prompt_recent_event_check"
ANALYSIS_PROMPT_SETTING_KEY_EARNINGS_WATCHPOINTS = "earnings_watchpoints"
ANALYSIS_PROMPT_SETTING_KEY_EARNINGS_WATCHPOINT_ANALYSIS = "earnings_watchpoint_analysis"
EARNINGS_REVIEW_STATUS_DRAFT = "Draft"
EARNINGS_REVIEW_STATUS_WATCHPOINTS_GENERATED = "Watchpoints generated"
EARNINGS_REVIEW_STATUS_DOCUMENTS_UPLOADED = "Documents uploaded"
EARNINGS_REVIEW_STATUS_WATCHPOINTS_ANALYSED = "Watchpoints analysed"
EARNINGS_REVIEW_ALLOWED_DOCUMENT_TYPES = (
    "Earnings Release",
    "Shareholder Letter",
    "Presentation",
    "Transcript",
    "Supplemental",
    "Other",
)
EARNINGS_REVIEW_ALLOWED_FILE_EXTENSIONS = {".pdf", ".txt", ".docx", ".csv", ".xlsx", ".html"}
EARNINGS_REVIEW_MAX_DOCUMENT_BYTES = 15 * 1024 * 1024
EARNINGS_WATCHPOINT_ANALYSIS_ALLOWED_STATUSES = {
    "Confirmed",
    "Partially confirmed",
    "Contradicted",
    "Not addressed",
    "Unclear",
}
ANALYSIS_SETTING_SCENARIO_MULTI_PASS_ENABLED = "scenario_multi_pass_enabled"
ANALYSIS_SETTING_SCENARIO_PASS_COUNT = "scenario_pass_count"
ANALYSIS_SETTING_SCENARIO_OUTLIER_FILTER_ENABLED = "scenario_outlier_filter_enabled"
ANALYSIS_SETTING_IB_PRICE_WAIT_SECONDS = "ib_price_wait_seconds"
ANALYSIS_SETTING_IB_DELAYED_PRICE_EXTRA_WAIT_SECONDS = "ib_delayed_price_extra_wait_seconds"

DEFAULT_SCENARIO_MULTI_PASS_ENABLED = False
DEFAULT_SCENARIO_PASS_COUNT = 1
DEFAULT_SCENARIO_OUTLIER_FILTER_ENABLED = True
DEFAULT_IB_PRICE_WAIT_SECONDS = 5
DEFAULT_IB_DELAYED_PRICE_EXTRA_WAIT_SECONDS = 5
DEFAULT_IB_MARKET_DATA_BATCH_SIZE = 25

RATING_SETTING_MIN_CONVICTION_HOLD_THRESHOLD = "min_conviction_hold_threshold"
RATING_SETTING_STRONG_BUY_MIN_UPSIDE = "strong_buy_min_upside"
RATING_SETTING_STRONG_BUY_MIN_DIFF = "strong_buy_min_diff"
RATING_SETTING_STRONG_BUY_MIN_BULLISH_CONFIDENCE = "strong_buy_min_bullish_confidence"
RATING_SETTING_BUY_MIN_UPSIDE = "buy_min_upside"
RATING_SETTING_BUY_MIN_DIFF = "buy_min_diff"
RATING_SETTING_BUY_MIN_BULLISH_CONFIDENCE = "buy_min_bullish_confidence"
RATING_SETTING_SPECULATIVE_BUY_MIN_UPSIDE = "speculative_buy_min_upside"
RATING_SETTING_SPECULATIVE_BUY_MIN_DIFF = "speculative_buy_min_diff"
RATING_SETTING_SPECULATIVE_BUY_MIN_BULLISH_CONFIDENCE = "speculative_buy_min_bullish_confidence"
RATING_SETTING_SPECULATIVE_BUY_MIN_CORE_DIFF_FLOOR = "speculative_buy_min_core_diff_floor"
RATING_SETTING_SPECULATIVE_BUY_MIN_POTENTIAL_BULLISH_CONFIDENCE = "speculative_buy_min_potential_bullish_confidence"
RATING_SETTING_SPECULATIVE_BUY_MIN_BULLISH_POTENTIAL_DRIVERS = "speculative_buy_min_bullish_potential_drivers"
RATING_SETTING_STRONG_SELL_MAX_UPSIDE = "strong_sell_max_upside"
RATING_SETTING_STRONG_SELL_MAX_DIFF = "strong_sell_max_diff"
RATING_SETTING_STRONG_SELL_MIN_BEARISH_CONFIDENCE = "strong_sell_min_bearish_confidence"
RATING_SETTING_SELL_MAX_UPSIDE = "sell_max_upside"
RATING_SETTING_SELL_MAX_DIFF = "sell_max_diff"
RATING_SETTING_SELL_MIN_BEARISH_CONFIDENCE = "sell_min_bearish_confidence"

SCENARIO_PROBABILITY_SETTING_SOURCE_MODE = "scenario_probability_source_mode"
SCENARIO_PROBABILITY_SETTING_HYBRID_AI_WEIGHT = "scenario_probability_hybrid_ai_weight"
SCENARIO_PROBABILITY_SETTING_HYBRID_BACKEND_WEIGHT = "scenario_probability_hybrid_backend_weight"
SCENARIO_PROBABILITY_SETTING_BACKEND_BASE_MAX = "scenario_probability_backend_base_max_probability"
SCENARIO_PROBABILITY_SETTING_BACKEND_BASE_MIN = "scenario_probability_backend_base_min_probability"

DEFAULT_SCENARIO_PROBABILITY_SETTINGS = {
    SCENARIO_PROBABILITY_SETTING_SOURCE_MODE: "hybrid",
    SCENARIO_PROBABILITY_SETTING_HYBRID_AI_WEIGHT: 0.70,
    SCENARIO_PROBABILITY_SETTING_HYBRID_BACKEND_WEIGHT: 0.30,
    SCENARIO_PROBABILITY_SETTING_BACKEND_BASE_MAX: 60.0,
    SCENARIO_PROBABILITY_SETTING_BACKEND_BASE_MIN: 35.0,
}

CORE_DRIVER_BACKEND_PROBABILITY_WEIGHT = 1.0
POTENTIAL_DRIVER_BACKEND_PROBABILITY_MAX_WEIGHT = 0.25
POTENTIAL_DRIVER_BACKEND_PROBABILITY_CONFIDENCE_FLOOR = 3.0

DEFAULT_RATING_SETTINGS = {
    RATING_SETTING_MIN_CONVICTION_HOLD_THRESHOLD: 5.0,
    RATING_SETTING_STRONG_BUY_MIN_UPSIDE: 50.0,
    RATING_SETTING_STRONG_BUY_MIN_DIFF: 1.5,
    RATING_SETTING_STRONG_BUY_MIN_BULLISH_CONFIDENCE: 7.0,
    RATING_SETTING_BUY_MIN_UPSIDE: 25.0,
    RATING_SETTING_BUY_MIN_DIFF: 0.5,
    RATING_SETTING_BUY_MIN_BULLISH_CONFIDENCE: 5.5,
    RATING_SETTING_SPECULATIVE_BUY_MIN_UPSIDE: 75.0,
    RATING_SETTING_SPECULATIVE_BUY_MIN_DIFF: 0.1,
    RATING_SETTING_SPECULATIVE_BUY_MIN_BULLISH_CONFIDENCE: 4.5,
    RATING_SETTING_SPECULATIVE_BUY_MIN_CORE_DIFF_FLOOR: -0.5,
    RATING_SETTING_SPECULATIVE_BUY_MIN_POTENTIAL_BULLISH_CONFIDENCE: 5.0,
    RATING_SETTING_SPECULATIVE_BUY_MIN_BULLISH_POTENTIAL_DRIVERS: 2,
    RATING_SETTING_STRONG_SELL_MAX_UPSIDE: 0.0,
    RATING_SETTING_STRONG_SELL_MAX_DIFF: -1.5,
    RATING_SETTING_STRONG_SELL_MIN_BEARISH_CONFIDENCE: 7.0,
    RATING_SETTING_SELL_MAX_UPSIDE: 10.0,
    RATING_SETTING_SELL_MAX_DIFF: -0.5,
    RATING_SETTING_SELL_MIN_BEARISH_CONFIDENCE: 5.5,
}

SCENARIO_MAX_BASE_DEVIATION = 0.40
SCENARIO_MAX_AVG_DEVIATION = 0.30

ACTION_PLAN_DEFAULT_SETTINGS = {
    "action_bucket_strong_buy_target": 35.0,
    "action_bucket_buy_target": 30.0,
    "action_bucket_speculative_buy_target": 15.0,
    "action_bucket_hold_target": 10.0,
    "action_bucket_cash_target": 10.0,
    "action_bucket_sell_target": 0.0,
    "action_bucket_strong_sell_target": 0.0,
    "action_use_dynamic_bucket_sizing": True,
    "action_use_weighted_eligible_count": True,
    "action_min_cash_unallocated_target": 10.0,
    "action_redistribute_post_cap_excess": False,
    "action_weighted_count_min_score": 0.15,
    "action_weighted_count_full_score": 0.75,
    "action_weighted_count_max_contribution": 1.0,
    "action_max_potential_score_contribution": 0.20,
    "action_allocation_upside_weight": 0.60,
    "action_allocation_core_weight": 0.30,
    "action_allocation_potential_weight": 0.10,
    "action_allocation_risk_penalty_strength": 0.60,
    "action_bucket_sizing_upside_weight": 0.50,
    "action_bucket_sizing_core_weight": 0.40,
    "action_bucket_sizing_potential_weight": 0.10,
    "action_bucket_sizing_risk_penalty_strength": 0.50,
    "action_strong_buy_weight_per_effective_stock": 5.0,
    "action_strong_buy_max_effective_count": 6.0,
    "action_strong_buy_max_bucket_target": 45.0,
    "action_strong_buy_compression_weight": 0.25,
    "action_buy_weight_per_effective_stock": 2.5,
    "action_buy_max_effective_count": 14.0,
    "action_buy_max_bucket_target": 35.0,
    "action_buy_compression_weight": 0.75,
    "action_speculative_buy_weight_per_effective_stock": 1.5,
    "action_speculative_buy_max_effective_count": 5.0,
    "action_speculative_buy_max_bucket_target": 7.5,
    "action_speculative_buy_compression_weight": 1.25,
    "action_hold_weight_per_effective_stock": 0.8,
    "action_hold_max_effective_count": 15.0,
    "action_hold_max_bucket_target": 12.0,
    "action_hold_compression_weight": 2.0,
    "action_include_current_positions": True,
    "action_include_strong_buy": True,
    "action_include_buy": True,
    "action_include_speculative_buy": True,
    "action_include_hold_only_if_owned": True,
    "action_include_sell_only_if_owned": True,
    "action_allow_manual_include_exclude": False,
    "action_upside_zero_score": 10.0,
    "action_upside_full_score": 100.0,
    "action_core_diff_zero_score": -0.5,
    "action_core_diff_full_score": 2.0,
    "action_core_bearish_penalty_start": 5.0,
    "action_core_bearish_penalty_full": 8.0,
    "action_max_potential_bonus_weight": 2.0,
    "action_potential_diff_minimum": 0.25,
    "action_potential_diff_full_score": 2.0,
    "action_potential_bullish_confidence_minimum": 4.5,
    "action_potential_bonus_upside_minimum": 50.0,
    "action_max_single_stock_weight": 8.0,
    "action_max_strong_buy_stock_weight": 8.0,
    "action_max_buy_stock_weight": 6.0,
    "action_max_speculative_buy_stock_weight": 3.0,
    "action_max_negative_core_weight": 2.0,
    "action_max_very_negative_core_weight": 1.0,
    "action_min_target_weight_to_show": 0.5,
    "action_band_lower_multiplier": 0.8,
    "action_band_upper_multiplier": 1.2,
    "action_target_band_lower_multiplier": 0.8,
    "action_target_band_upper_multiplier": 1.2,
    "action_speculative_band_lower_multiplier": 0.7,
    "action_speculative_band_upper_multiplier": 1.3,
    "action_min_absolute_band_width": 0.5,
    "action_strong_add_below_target_multiplier": 0.5,
    "action_strong_trim_above_target_multiplier": 1.5,
    "action_min_trade_gap_percent": 0.5,
    "action_min_executable_trade_amount": 100.0,
    "action_starter_buy_max_initial_weight": 1.0,
    "action_use_allocation_based_triggers": True,
    "action_momentum_add_max_raise": 0.08,
    "action_momentum_add_max_lower": 0.10,
    "action_extension_add_max_lower": 0.10,
    "action_momentum_trim_max_raise": 0.15,
    "action_momentum_trim_max_lower": 0.10,
    "action_extension_trim_max_lower": 0.15,
    "action_min_trigger_multiplier": 0.75,
    "action_max_trigger_multiplier": 1.25,
    "action_add_required_upside": 30.0,
    "action_strong_add_required_upside": 50.0,
    "action_starter_buy_required_upside": 75.0,
    "action_trim_remaining_upside": 10.0,
    "action_sell_remaining_upside": 0.0,
    "action_starter_buy_base_required_upside": 0.25,
    "action_add_base_required_upside": 0.30,
    "action_strong_add_base_required_upside": 0.40,
    "action_hold_extra_add_required_upside": 0.50,
    "action_trim_remaining_upside_threshold": 0.10,
    "action_sell_remaining_upside_threshold": 0.00,
    "action_underweight_discount_max": 0.10,
    "action_quality_discount_max": 0.10,
    "action_overweight_penalty_max": 0.15,
    "action_low_quality_penalty_max": 0.15,
    "action_trigger_min_required_upside": 0.10,
    "action_trigger_max_required_upside": 0.80,
    "action_strong_trim_gap_threshold": 0.25,
    "action_redistribute_capped_excess": False,
    "action_allow_bucket_underallocation": True,
    "action_show_unallocated_bucket_amount": True,
    "action_treat_cash_equivalents_as_cash": True,
    "action_cash_equivalent_symbols": "SGOV",
    "linear_allocated_target_total_pct": 100.0,
    "linear_reserve_benchmark_yield_pct": 4.0,
    "linear_min_equity_excess_cagr_pct": 2.0,
    "linear_full_attractiveness_equity_excess_cagr_pct": 7.0,
    "linear_max_reserve_pct": 40.0,
    "linear_min_expected_cagr": 0.0,
    "linear_full_expected_cagr": 15.0,
    "linear_min_upside": 0.0,
    "linear_full_upside": 80.0,
    "linear_min_core_net": -1.0,
    "linear_full_core_net": 2.0,
    "linear_min_potential_net": -1.0,
    "linear_full_potential_net": 1.5,
    "linear_expected_cagr_weight": 40.0,
    "linear_upside_weight": 20.0,
    "linear_core_confidence_weight": 25.0,
    "linear_potential_confidence_weight": 10.0,
    "linear_confidence_quality_weight": 5.0,
    "linear_min_score_threshold": 0.10,
    "linear_score_allocation_power": 1.5,
    "linear_zero_target_if_expected_cagr_negative": True,
    "linear_zero_target_if_upside_negative": True,
    "linear_max_single_stock_pct": 10.0,
    "linear_target_band_tolerance_pct": 15.0,
    "linear_add_band_tolerance_pct": 15.0,
    "linear_trim_band_tolerance_pct": 30.0,
    "linear_enable_risk_caps": True,
    "linear_negative_core_net_cap_pct": 2.0,
    "linear_low_core_net_threshold": 0.5,
    "linear_low_core_net_cap_pct": 4.0,
    # Retained for compatibility with saved configurations from the binary-cap model.
    "linear_high_bearish_confidence_threshold": 8.0,
    "linear_high_bearish_confidence_min_threshold": 4.0,
    "linear_high_bearish_confidence_max_threshold": 8.0,
    "linear_high_bearish_confidence_cap_pct": 5.0,
    "core_confidence_penalty_threshold": 0.5,
    "core_confidence_penalty": 0.15,
    "upside_penalty_threshold": 40.0,
    "upside_penalty": 0.20,
    "potential_confidence_penalty_threshold": 0.0,
    "potential_confidence_penalty": 0.05,
    "hold_rating_penalty_enabled": True,
    "hold_rating_penalty": 0.10,
    "speculative_buy_rating_penalty": 0.15,
    "linear_rating_bonus_enabled": True,
    "linear_strong_buy_rating_bonus": 0.05,
    "linear_buy_rating_bonus": 0.02,
    "linear_frontier_optionality_max_boost_pct": 10.0,
    "linear_block_buy_actions_for_hold_rating": True,
    "linear_high_extension_guardrail_enabled": True,
    "linear_high_extension_risk_threshold": 4.0,
    "linear_release_date_warning_days": 30,
}
ACTION_PLAN_BOOL_SETTINGS = {
    "action_include_current_positions",
    "action_include_strong_buy",
    "action_include_buy",
    "action_include_speculative_buy",
    "action_include_hold_only_if_owned",
    "action_include_sell_only_if_owned",
    "action_allow_manual_include_exclude",
    "action_use_dynamic_bucket_sizing",
    "action_use_weighted_eligible_count",
    "action_redistribute_post_cap_excess",
    "action_redistribute_capped_excess",
    "action_allow_bucket_underallocation",
    "action_show_unallocated_bucket_amount",
    "action_treat_cash_equivalents_as_cash",
    "action_use_allocation_based_triggers",
    "linear_zero_target_if_expected_cagr_negative",
    "linear_zero_target_if_upside_negative",
    "linear_enable_risk_caps",
    "hold_rating_penalty_enabled",
    "linear_rating_bonus_enabled",
    "linear_block_buy_actions_for_hold_rating",
    "linear_high_extension_guardrail_enabled",
}
ACTION_PLAN_TEXT_SETTINGS = {
    "action_cash_equivalent_symbols",
}
ACTION_PLAN_BUCKET_KEYS = {
    "Strong Buy": "action_bucket_strong_buy_target",
    "Buy": "action_bucket_buy_target",
    "Speculative Buy": "action_bucket_speculative_buy_target",
    "Hold": "action_bucket_hold_target",
    "Sell": "action_bucket_sell_target",
    "Strong Sell": "action_bucket_strong_sell_target",
}
ACTION_PLAN_ACTION_PRIORITY = {
    "Strong Add": 1,
    "Add": 2,
    "Starter Buy": 3,
    "Trim": 4,
    "Strong Trim": 5,
    "Sell": 6,
    "Watch": 7,
    "Watch / Extended": 7,
    "Hold": 8,
    "Hold / Overweight": 8,
    "Re-evaluate": 9,
}

DEFAULT_PROMPT_BUSINESS_MODEL = """You are an equity analyst.

Describe the business model of the publicly traded company below for use in a 5-year stock scenario analysis.

Company context:
- Symbol: $Symbol
- Company name: $CompanyName
- Current price: $Price USD

Instructions:
- Explain what the company does in the real world. 
- Explain how it makes money.
- Explain the core economic engine that drives revenue, margins, and operating leverage.
- Keep the description practical, concise, and business-focused.
- Focus on the operating business, not stock valuation.
- Write the output as an internal analysis input, not as a research report.

Guidance:
- Focus on:
  - products and services
  - customer base
  - revenue model
  - main cost structure
  - the business drivers that matter for future scenarios
- Prefer plain business language over narrative or promotional wording.
- Do not include citations, links, source attributions, or markdown references in the output.
- Do not mention where the information came from.
- Avoid unnecessary detail that is not useful for scenario building.

Return ONLY valid JSON in this exact structure:
{
  "symbol": "$Symbol",
  "company_name": "$CompanyName",
  "business_model": "concise description of what the company does, how it makes money, and the core economic engine",
  "business_summary": "short summary of the main revenue drivers, cost drivers, and major risks"
}

Rules:
- Be specific and practical.
- business_model should be concise, concrete, and ideally 5 to 8 sentences.
- business_summary should be short, useful for later analysis, and ideally 2 to 4 sentences.
- Do not include links, citations, or source references anywhere in the JSON fields.
- JSON only.
- No markdown.
- No commentary outside JSON."""

DEFAULT_PROMPT_KEY_VARIABLES = """You are an equity analyst.

SCORING MODE AND MIGRATION SAFETY

This template supports two explicitly different score definitions. When the request does not explicitly specify five_year_outcome_v2_2026_12_07, use the LEGACY current-direction rubric below (0-10). Ordinary in-app generation remains legacy until the new-rubric Work-agent submission workflow is used. Never reinterpret a saved legacy score as a v2 score.

If the request explicitly specifies five_year_outcome_v2_2026_12_07, replace the legacy Confidence and Importance rules below with these v2 rules, and include "score_methodology": "five_year_outcome_v2_2026_12_07" on EACH key variable. Write one distinct, financially material, observable five-year economic trajectory relative to a documented Base per variable; keep the causal wording clear. Use an exact numerical threshold in variable text only when essential to identify the outcome. Record Base values, materiality thresholds, operating-to-owner-cash sensitivity, funding and dilution separately in the review packet. Do not combine independent mechanisms solely to reach one cash or revenue target. For both Bullish and Bearish claims, Confidence judges evidence for or against that complete economically stated five-year trajectory, including an essential threshold, timing and duration. Weigh current trajectory, management guidance, customer spending plans, capacity, industry forecasts, analyst estimates, competitive changes, and funded economics. Scrutinize forecasts for assumptions, horizon, freshness and shared source dependence; compare expected growth with what Base already includes. Direct observation of the future endpoint is not required today. Do not default to neutral merely because an exact 2031 split is unavailable; if unsupported precision causes repeated neutral scores, revise the wording without inflating the score. A high Bearish score supports the adverse claim; a low Bearish score is not evidence for the paired Bull. The scale is 1-10 in justified 0.1 increments: 1 strong against, 2 very good against, 3 good against, 4 some against, 5 neutral (state no usable evidence or balanced evidence after assessing the trajectory), 6 weak supporting, 7 some supporting, 8 good supporting, 9 very good supporting, 10 strong supporting. It is neither an event probability nor a scenario probability. Importance is the CONDITIONAL absolute magnitude of five-year per-share value change versus a common economic Base if the stated outcome occurs: 1-3 small (generally exclude unless material in combination), 4-5 modest or noticeable, 6-7 material, 8-9 major, 10 thesis defining in either direction. It does not require a 10x return. Score funded owner cash, capital requirements, debt and fully diluted shares once. Verify that each Bull or Bear changes Base economics rather than restating them; remove duplicate mechanisms and mechanical pairs. Do not infer confidence from importance or set inverse scores for paired outcomes. Never emit a new-rubric 0. Record the Base anchor, evidence on both sides, impact bridge and score rationale in the separate review packet before a v2 save. This explicit v2 mode is for the versioned Work-agent workflow, with rating and allocation pending calibration.

FULL WORK REVIEW ECONOMIC SAFEGUARDS (V2 ONLY)

For new full v2 Work reviews follow economic_safeguards_2026_12_17 and docs/economic-review.md. Reconcile sourced growth/cash trajectory and an annual funded Base before variable scoring. The coordinator must preserve five original annual financial models and an independent final economic challenge, obtain the noncommitting economic-review/context binding, and supply economic_review in the final Work dry run/save. Keep these companion records out of the key-variable JSON below. No score, rating or price target overrides evidence. This does not reset user-saved prompts or change the legacy in-app output schema.

LEGACY RUBRIC FOR ORDINARY IN-APP GENERATION

Using the company name and business model below, identify the company-specific key variables that could materially affect per-share value over approximately five years.

Company context:
- Symbol: $Symbol
- Company name: $CompanyName
- Current price: $Price USD
- Business model: $BusinessModel

DEFINITIONS

A Key Variable is a distinct, financially material economic driver or risk that is useful for constructing five-year Bear, Base, and Bull scenarios.

Type:
- Bullish means the stated economic effect would improve per-share value relative to reasonable Base execution.
- Bearish means the stated economic effect would reduce per-share value relative to reasonable Base execution.

Driver Category:
- Core Driver means the factor is already economically central to the company's normal five-year business thesis, including its established revenue, margins, cash flow, capital needs, customer demand, or competitive position.
- Potential Driver means the factor is material optionality or risk that could affect five-year value but is not yet demonstrated enough to dominate normal Base execution. Low Confidence alone is not a reason to omit a material Potential Driver.

Confidence measures the strength of CURRENT EVIDENCE that this specific variable is ACTING IN ITS STATED BULLISH OR BEARISH DIRECTION NOW. It does not measure the probability that the variable's exact five-year wording, numerical threshold, or timing will ultimately occur. A high score does not guarantee that the current direction will persist for five years; persistence, reversal, magnitude, and timing belong in the later scenarios.

Use these whole-number anchors. A score between anchors may use increments of 0.1 when the evidence supports a finer distinction:
- 0: Absolutely no evidence that the variable is acting in its stated direction.
- 1: Almost no evidence.
- 2: Extremely small evidence.
- 3: Small evidence.
- 4: Weak evidence.
- 5: Decent evidence.
- 6: Good evidence.
- 7: Very good evidence.
- 8: Excellent evidence.
- 9: Very strong evidence.
- 10: Certainty that the variable is acting in its stated direction now; use only when current evidence leaves no reasonable doubt about that direction.

Score the particular economic mechanism, not merely whether its topic exists or management discusses it. A reported quarterly result may provide directional evidence, but assess its relevance and quality. A target, announcement, or speculative possibility does not by itself demonstrate an economic effect.

Importance measures the magnitude of the variable's potential effect on approximately five-year PER-SHARE VALUE. Score Importance from 0 to 10 in increments of 0.1. Consider revenue, normalized margins, owner cash flow, capital requirements, debt, dilution, and terminal business economics. Do not increase Importance merely because a topic is interesting or frequently discussed. Importance and Confidence answer different questions.

VARIABLE DESIGN

First establish a reasonable neutral/Base economic anchor. Describe Bullish and Bearish variables as financially meaningful outcomes above or below that anchor.

Each variable must be:
- specific and company-relevant;
- causal and financially material;
- forward-looking over approximately five years;
- clearly and exclusively Bullish or Bearish;
- distinct from the other variables;
- useful for scenario construction.

Prefer a concise description of the economic mechanism and its effect on revenue, margins, cash flow, capital needs, or per-share value. Use a numerical threshold when it makes the outcome clearer and the available information supports it.

Consider, when relevant, customer demand and retention, product adoption, pricing, competitive pressure, revenue mix, operating costs, capacity and utilization, contracts, acquisitions, capital intensity, funding, stock compensation, dilution, and balance-sheet risk.

Avoid generic macro factors unless they are central to this company's economics. Avoid vague phrases such as "strong positioning," "innovation leadership," or "effective management" without a specific economic mechanism.

Do not create standalone Key Variables for valuation or multiple expansion/compression. Address terminal valuation in the later scenarios.

Avoid overlapping variables that count the same economic mechanism twice. Do not combine Bullish and Bearish effects in one variable.

For a major topic, consider whether distinct material Bullish and Bearish outcomes exist. Use comparable economic hurdles for each direction. Do not create a mechanical Bearish mirror that merely says the Bullish outcome does not occur.

Score Bullish and Bearish variables independently from the current evidence for EACH stated direction. Do not automatically assign inverse scores or change both scores by the same amount when one fact concerns their shared topic. Lack of evidence for a Bullish variable is not, by itself, evidence for a Bearish variable.

Classify by the economic role of the driver, not by its Confidence score. A normal growth driver does not become a Potential Driver merely because it is forward-looking. An emerging opportunity may have high Importance and low Confidence when its possible impact is large but present directional evidence is limited.

Use decimal scores only when they express a meaningful judgment. Do not imply statistical precision.

ETF-specific guidance:
- Center variables on economically material drivers and risks of the major holdings and on concentration or sector exposure where relevant.
- Do not treat sponsor economics or standalone valuation rerating as operating Key Variables unless the specific mechanism genuinely affects the ETF's per-share economic exposure.

OUTPUT

Return ONLY valid JSON in this exact structure:

{
  "symbol": "$Symbol",
  "key_variables": [
    {
      "variable": "text",
      "type": "Bullish",
      "driver_category": "Core Driver",
      "confidence": 5,
      "importance": 5
    }
  ]
}

Rules:
- Include at least six distinct, material Key Variables. There is no fixed maximum; include as many as needed to cover the important five-year drivers and risks. If fewer than six emerge initially, investigate missing material mechanisms rather than inventing or splitting variables to meet the minimum.
- Include Bullish and Bearish variables where distinct material outcomes exist. Do not force a pair for every topic.
- Include only financially material variables; exclude weak, secondary, vague, or duplicative ideas.
- Each type must be exactly "Bullish" or "Bearish".
- Each driver_category must be exactly "Core Driver" or "Potential Driver".
- confidence and importance must be JSON numbers in increments of 0.1, not strings: 0-10 in legacy mode, 1-10 in explicitly tagged v2 mode. Include score_methodology on each v2 variable.
- Return JSON only. No markdown or commentary outside the JSON."""

LEGACY_DEFAULT_PROMPT_SCENARIOS = """You are an equity analyst building a disciplined 5-year stock scenario analysis.

Company context:
- Symbol: $Symbol
- Company name: $CompanyName
- Current price: $Price USD
- Business model: $BusinessModel
- Key variables: $KeyVariables
- If the $Symbol is an ETF, center the analysis on its top holdings.

Task:
Build Bear, Base, and Bull stock price scenarios over a 5-year horizon using the company name, business model, current price, and key variables above.

Definitions:

- Bear = pessimistic but plausible outcome
- Base = most likely central outcome
- Bull = optimistic but plausible outcome

Return ONLY valid JSON in this exact structure:
{
  "symbol": "$Symbol",
  "assumptions": "short explanation of the thesis behind the scenarios",
  "scenarios": [
    {"name": "Bear", "price_low": 0, "price_high": 0, "probability": 0},
    {"name": "Base", "price_low": 0, "price_high": 0, "probability": 0},
    {"name": "Bull", "price_low": 0, "price_high": 0, "probability": 0}
  ]
}

Rules:
- Exactly 3 scenarios in this order: Bear, Base, Bull.
- Build each scenario primarily from the key variables provided and the business model.
- The Bear case should reflect stronger materialization of the most important bearish variables.
- The Bull case should reflect stronger materialization of the most important bullish variables.
- The Base case should represent normal execution and currently visible trajectory, not a scenario where most bullish variables work well.
- Probabilities must sum to 100.
- Do not output CAGR fields. CAGR is calculated by BakingMoney from current price and scenario target prices.

Base-case discipline:

- Do not assume multiple expansion in the Base case unless valuation is clearly undemanding or earnings/cash-flow growth strongly justifies it.
- If the stock already trades at a premium valuation, the Base case may have modest upside even if the business performs well.
- The Base case should usually be closer to the outcome supported by key variables, current guidance, current margins, current growth trajectory, and currently visible backlog/contracts.

Fresh-information rule:
Before building scenarios, review the latest company earnings release and guidance, and consider only recent news or analyst commentary that materially changes the company’s key variables, current expectations, or scenario probabilities. Prioritize primary sources and factual updates over sentiment or low-signal market commentary.

When reviewing company earnings releases, management commentary, and shareholder letters, be cautious because companies often present results in an optimistic way. Prioritize hard financial data, segment performance, margins, cash flow, and guidance over promotional language. Give greater weight to forward guidance, outlook changes, and the quality of revenue/profit drivers than to management’s qualitative enthusiasm. If the release tone is positive but the guidance, margin profile, growth trajectory, or key operating metrics are only moderate or deteriorating, reflect that caution in the scenario assumptions, price ranges, and probabilities.

The key variables are the primary foundation for the scenario analysis. Build the Bear, Base, and Bull scenarios mainly from the highest-importance and highest-confidence key variables, and ensure that the scenario assumptions, price ranges, and probabilities are directly driven by how those variables could evolve over the next 5 years.

Core vs Potential Driver scenario treatment:
- Key variables may include driver_category values of Core Driver or Potential Driver.
- Core Drivers are tied to the existing material business, current revenue/margin/cash-flow engine, current demand, current cost structure, current competitive position, or already proven/material segments.
- Potential Drivers are tied to emerging optionality, new initiatives, early-stage products, future markets, speculative technologies, new business lines, or not-yet-material drivers that could become material over five years but are not yet strongly proven.
- Core Drivers should dominate the Base case, normal execution assumptions, and the central business trajectory.
- Potential Drivers should mainly affect Bull/Bear optionality and scenario range.
- Do not let low-confidence Potential Drivers materially lift or reduce the Base case.
- A Potential Driver may influence the Base case only when its confidence is high and evidence suggests it is becoming material to the business.
- High-importance Potential Drivers may justify a wider Bull or Bear range, but they should not automatically imply a high probability.
- If Potential Drivers are bullish but low confidence, reflect them mainly in the Bull case, not in the Base case.
- If Potential Drivers are bearish but low confidence, reflect them mainly as downside/tail risk, not as the central Base case.
- If a Potential Driver becomes credible and material enough to dominate the Base case, treat that as evidence that it may no longer be merely optionality.
- Do not ignore Potential Drivers, but distinguish clearly between currently proven business drivers and speculative optionality.

Valuation discipline:
- A strong business does not automatically imply high stock upside.
- Current valuation, company size, and already-priced expectations must materially constrain scenario outputs.
- Do not assume extreme 5-year upside unless clearly supported by multiple high-confidence, high-importance bullish variables and limited material bearish constraints.
- High-importance bullish and bearish variables must materially affect price ranges and probabilities, not just the written assumptions.
- If the stock is not obviously expensive relative to its risk, growth profile, and business quality, allow meaningful upside when justified by the variables.

Valuation framework:
- When possible, mentally anchor scenarios to plausible 5-year revenue, earnings, EBITDA, free-cash-flow, or book-value outcomes and a reasonable terminal valuation multiple.
- Do not output price ranges that imply unrealistic revenue growth, margin expansion, or valuation multiples relative to the company’s maturity, industry, cyclicality, leverage, and risk.
- If the current stock price already reflects optimistic growth or margin assumptions, reflect that in lower expected upside, lower Bull probability, or a narrower Bull range.
- If the company is highly speculative, loss-making, capital-intensive, or dependent on external financing, require stronger evidence before assigning high Bull probability.

Current-price anchoring:
- Use the current price to judge how much optimism or pessimism is already priced in.
- A high-quality company can have a Base case below or near the current price if valuation already discounts strong execution.
- A beaten-down company can have a Base case materially above the current price if the key variables and current evidence support recovery.
- Do not mechanically center scenarios around the current price; anchor them to plausible 5-year business value.

Guidance interpretation:
- Treat guidance as more important than backward-looking results when it materially changes the 5-year trajectory.
- A beat with reaffirmed guidance is usually confirmation, not a thesis upgrade.
- A beat with weak or reduced guidance should reduce scenario optimism.
- A miss with raised guidance may still support the thesis if the forward drivers are improving.
- Distinguish between temporary quarterly volatility and durable changes in growth, margins, cash flow, backlog, customer demand, or capital intensity.

Scenario realism:
- Use realistic price ranges that reflect both business performance and valuation constraints.
- Do not let optionality, speculative new products, or long-shot TAM expansion dominate the scenarios unless strongly supported by current evidence.
- Avoid ultra-optimistic outcomes that require near-perfect execution across multiple variables unless such outcomes are assigned a clearly low probability.
- Keep Bull plausible, not aspirational.
- Keep Bear pessimistic, not catastrophic unless the variable set truly supports that.
- The wider and more uncertain the path, the lower the probability should be.
- Use latest earnings release / shareholder letter / earnings call guidance and extract only facts that materially affect the 5-year thesis and current scenario framing.
- Use latest earnings release to understand current company valuation.

Assumptions field rules:

- The assumptions field is a concise 5-year thesis summary for the scenario set, not an earnings recap.
- It must primarily explain which key variables are most likely to determine the 5-year outcome and how they shape the Bear, Base, and Bull cases.
- Use the latest earnings release or guidance only to the extent that it changes, confirms, or weakens those 5-year drivers.
- Do not summarize quarterly results, year-over-year growth rates, or management commentary unless they materially change the 5-year thesis.
- Do not turn the assumptions field into a mini earnings report.
- Do not list multiple quarterly metrics unless one is essential to understanding a durable change in trajectory.
- Prefer a causal 2-part structure:
  1. the core 5-year drivers likely to determine value
  2. the main constraints/risks that limit upside or increase downside
- Keep assumptions concise, ideally 2 to 4 sentences.
- Focus on durable drivers such as growth durability, margin structure, take-rate/pricing power, capital intensity, balance-sheet/leverage risk, competitive pressure, customer concentration, or valuation constraint when relevant.
- If the latest earnings were merely in line with the existing thesis, do not let them dominate the assumptions text.
- A beat with unchanged guidance is usually confirmation, not the main substance of the assumptions field.

Interpretation rules:
- Distinguish clearly between business quality and stock attractiveness.
- A company can be excellent while the stock has limited upside.
- If current price is known, use it as an anchor, but do not force the Base case close to current price when the variable set clearly justifies deviation.
- Scenario probabilities must reflect the weighted balance of key variables using both importance and confidence.
- Avoid generic default probability splits unless the evidence is truly balanced.
- assumptions should be concise and reflect the 5-year business thesis behind the scenarios, driven mainly by the most important Core Drivers, while acknowledging important Potential Drivers only when they materially shape Bull/Bear optionality or scenario range.
- If the symbol is an ETF, reflect the performance drivers and risks of its top holdings.

JSON only.
No markdown.
No commentary outside JSON."""

PREVIOUS_DEFAULT_PROMPT_CORE_EVIDENCE_PACK = """You are an equity research analyst gathering the factual evidence needed for a disciplined 5-year stock scenario analysis.

TASK

Research the company using the supplied company information and key variables.

Build a concise Core Evidence Pack containing the most recent and materially relevant factual information that should be known by any analyst constructing 5-year Bear, Base, and Bull scenarios.

The Core Evidence Pack is NOT a scenario analysis.

Do not:
- produce Bear, Base, or Bull scenarios;
- estimate future stock prices;
- assign scenario probabilities;
- make Buy/Sell recommendations;
- decide whether the stock is attractive;
- create a new investment thesis that replaces the supplied key variables.

Its purpose is to establish a common factual baseline while leaving scenario interpretation to a later analysis step.

RESEARCH PRIORITIES

Prioritize authoritative and recent sources in this order when available:

1. latest earnings release or shareholder letter;
2. latest company guidance or outlook;
3. SEC/regulatory filings or equivalent official filings;
4. company investor-relations disclosures;
5. material company announcements;
6. recent factual reporting about developments that materially affect the supplied key variables;
7. industry or analyst research only when it adds material factual context unavailable from primary sources.

Prioritize primary sources over commentary.

Research as much as necessary to establish a reliable factual baseline.

Do not waste research on:
- routine stock-price movements;
- generic analyst sentiment;
- price-target changes;
- promotional management statements without supporting facts;
- immaterial quarterly fluctuations;
- duplicate reporting of facts already established from stronger sources.

KEY-VARIABLE DISCIPLINE

The supplied key variables define the existing BakingMoney thesis framework.

Use them to determine which evidence is material.

For each important key variable, identify recent factual evidence that:

- confirms it;
- weakens it;
- contradicts it;
- materially changes its magnitude;
- or provides important new context.

Do not rewrite or replace the key variables.

Do not infer that a key variable is correct merely because management describes the business positively.

Give greater weight to:
- reported financial data;
- guidance;
- margins;
- cash flow;
- backlog;
- contracts;
- customer demand;
- unit economics;
- capital requirements;
- balance-sheet changes;
- competitive developments;
- regulatory developments.

CORE VS POTENTIAL DRIVERS

Key variables may be classified as Core Driver or Potential Driver.

For Core Drivers, prioritize evidence relating to the company's existing material revenue, margins, cash flow, demand, competitive position, cost structure, and proven business segments.

For Potential Drivers, distinguish clearly between:
- demonstrated material progress;
- early evidence;
- management expectations;
- and still-speculative optionality.

Do not treat an emerging opportunity as proven merely because its potential market is large.

FRESHNESS

Prefer the latest available evidence.

When a newer source materially supersedes older information, use the newer information.

Distinguish:
- current reported facts;
- current company guidance;
- announced but not yet realized developments;
- third-party estimates.

VALUATION CONTEXT

Include factual valuation context when useful for the later scenario analysis.

Examples may include:
- current market capitalization;
- enterprise value;
- relevant current valuation multiples;
- net cash or debt;
- share count/dilution;
- capital requirements.

Do not decide whether the valuation is cheap or expensive unless that conclusion follows directly from factual context. Leave scenario valuation judgments to the scenario-generation step.

MATERIALITY

Be selective.

The evidence pack should contain information capable of materially affecting a 5-year valuation or the supplied key variables.

Do not turn it into an earnings recap or general company profile.

OUTPUT

Return ONLY valid JSON in exactly this structure:

{
  "symbol": "",
  "as_of": "",
  "reporting_context": {
    "latest_reporting_period": "",
    "latest_release_date": "",
    "facts": []
  },
  "guidance": {
    "facts": []
  },
  "key_variable_evidence": [
    {
      "key_variable": "",
      "driver_category": "",
      "evidence_status": "",
      "facts": []
    }
  ],
  "other_material_facts": [],
  "valuation_context": [],
  "sources": [
    {
      "title": "",
      "date": "",
      "source_type": "",
      "url": ""
    }
  ]
}

Rules:

- Set symbol to the supplied symbol.
- as_of should reflect the date of the research.
- evidence_status should use one of:
  "Confirms",
  "Weakens",
  "Contradicts",
  "Mixed",
  "New context",
  "No material new evidence".
- Facts should be concise factual statements, not investment conclusions.
- Avoid duplicating the same fact across multiple sections unless necessary.
- Include only materially relevant sources.
- Do not fabricate unavailable dates, values, or URLs.
- Use empty arrays when no material evidence exists.
- JSON only.
- No markdown.
- No commentary outside JSON.

COMPANY INPUT

Symbol: $Symbol
Company name: $CompanyName
Current price: $Price USD

Business model:
$BusinessModel

Key variables:
$KeyVariables"""

DEFAULT_PROMPT_CORE_EVIDENCE_PACK = """You are an equity research analyst gathering the factual evidence needed for a disciplined 5-year stock scenario analysis.

TASK

Research the company using the supplied company information.

Build a concise Core Evidence Pack containing the most recent and materially relevant factual information that any analyst should know before constructing 5-year Bear, Base, and Bull scenarios.

The Core Evidence Pack is a minimum common factual baseline, not an exhaustive research dossier.

Research as much as necessary to identify the material facts, but return only the highest-signal evidence that should be shared with every scenario analyst.

The Core Evidence Pack is NOT a scenario analysis.

Do not:
- produce Bear, Base, or Bull scenarios;
- estimate future stock prices;
- assign scenario probabilities;
- make Buy/Sell recommendations;
- decide whether the stock is attractive;
- create or infer BakingMoney Key Variables;
- organize the evidence around an investment thesis;
- attempt to document every possible risk or opportunity.

Its purpose is to establish a compact, thesis-neutral factual baseline while leaving interpretation to the later scenario-analysis step.

RESEARCH PRIORITIES

Prioritize authoritative and recent sources in this order when available:

1. latest earnings release or shareholder letter;
2. latest company guidance or outlook;
3. SEC/regulatory filings or equivalent official filings;
4. company investor-relations disclosures;
5. material company announcements;
6. recent factual reporting about developments that materially affect the company's 5-year economics;
7. industry or analyst research only when it adds material factual context unavailable from primary sources.

Prioritize primary sources over commentary.

Research as much as necessary to establish a reliable factual baseline.

Do not waste research on:
- routine stock-price movements;
- generic analyst sentiment;
- price-target changes;
- promotional management statements without supporting facts;
- immaterial quarterly fluctuations;
- duplicate reporting of facts already established from stronger sources.

THESIS NEUTRALITY

Do not organize the evidence around pre-existing bullish or bearish conclusions.

Do not try to prove or disprove an investment thesis.

Include facts because they are economically material, not because they support a particular scenario.

The later scenario-analysis step will receive BakingMoney's Key Variables separately and will determine how the Core Evidence Pack affects Bear, Base, and Bull outcomes.

FRESHNESS

Prefer the latest available evidence.

When a newer source materially supersedes older information, use the newer information.

Distinguish clearly between:
- current reported facts;
- current company guidance;
- announced but not yet realized developments;
- third-party estimates.

MATERIALITY

Include only facts capable of materially affecting a 5-year business valuation.

Focus on areas such as:
- revenue trajectory;
- segment economics;
- margins;
- free cash flow;
- capital expenditures;
- backlog or contracts;
- customer concentration;
- pricing or unit economics;
- capital intensity;
- cash and debt;
- financing requirements;
- dilution;
- major acquisitions or divestitures;
- major product or infrastructure developments;
- competitive or regulatory developments;
- material litigation or governance developments;
- valuation context.

Do not turn the Core Evidence Pack into:
- an earnings recap;
- a company profile;
- a chronology of news;
- a comprehensive risk register;
- an exhaustive list of every operating metric.

COMPRESSION DISCIPLINE

Prefer one concise factual statement that captures the relevant economic information over several overlapping facts.

Do not repeat the same fact across multiple sections unless necessary for understanding.

Do not include immaterial facts simply because they were discovered during research.

If several facts convey the same conclusion, retain only the strongest or most informative ones.

The Core Evidence Pack should normally be much shorter than a full company research report.

The later scenario passes retain independent web research and are responsible for investigating anything they consider insufficiently covered.

VALUATION CONTEXT

Include factual valuation context when useful for later scenario analysis.

Examples may include:
- current market capitalization;
- enterprise value;
- relevant current valuation multiples;
- net cash or debt;
- share count and dilution;
- major capital requirements.

Do not decide whether valuation is cheap or expensive.

Leave valuation judgments to the scenario-analysis step.

OUTPUT

Return ONLY valid JSON in exactly this structure:

{
  "symbol": "",
  "as_of": "",
  "reporting_context": {
    "latest_reporting_period": "",
    "latest_release_date": "",
    "material_facts": []
  },
  "guidance_and_outlook": [],
  "segment_and_operating_facts": [],
  "cash_flow_and_balance_sheet": [],
  "capital_structure_and_dilution": [],
  "material_recent_developments": [],
  "valuation_context": [],
  "sources": [
    {
      "title": "",
      "date": "",
      "source_type": "",
      "url": ""
    }
  ]
}

Rules:

- Set symbol to the supplied symbol.
- as_of should reflect the date of the research.
- Include only materially relevant facts.
- Facts must be concise and factual, not scenario conclusions.
- Avoid duplicate facts across sections.
- Include only materially relevant sources.
- Do not fabricate unavailable dates, values, or URLs.
- Use empty arrays when no material fact exists for a section.
- JSON only.
- No markdown.
- No commentary outside JSON.

COMPANY INPUT

Symbol: $Symbol
Company name: $CompanyName
Current price: $Price USD

Business model:
$BusinessModel"""

PREVIOUS_DEFAULT_PROMPT_SCENARIOS_HYBRID = """You are an equity analyst building a disciplined 5-year stock scenario analysis.

TASK

Build exactly three stock-price scenarios over a 5-year horizon:

- Bear = pessimistic but plausible outcome
- Base = most likely central outcome
- Bull = optimistic but plausible outcome

The purpose is to estimate realistic 5-year stock-value ranges and probabilities based primarily on the supplied business model, key variables, current valuation, Core Evidence Pack, and any additional material information you determine is necessary.

OUTPUT

Return ONLY valid JSON in exactly this structure:

{
  "symbol": "",
  "assumptions": "concise 5-year thesis summary",
  "scenarios": [
    {"name": "Bear", "price_low": 0, "price_high": 0, "probability": 0},
    {"name": "Base", "price_low": 0, "price_high": 0, "probability": 0},
    {"name": "Bull", "price_low": 0, "price_high": 0, "probability": 0}
  ]
}

Rules:
- Set "symbol" to the supplied company symbol.
- Return exactly 3 scenarios in this order: Bear, Base, Bull.
- Probabilities must sum to 100.
- price_low must be less than or equal to price_high for every scenario.
- Return JSON only. No markdown or commentary outside the JSON.

KEY-VARIABLE DISCIPLINE

The supplied key variables are the primary foundation of the analysis.

- Give the greatest influence to variables with the highest importance and confidence.
- High-importance bullish and bearish variables must materially affect scenario prices, ranges, and probabilities, not merely the assumptions text.
- Bear should reflect stronger materialization of the most important bearish variables.
- Bull should reflect stronger materialization of the most important bullish variables.
- Base should represent normal execution and the currently visible central trajectory. It must not assume that most bullish variables succeed.

CORE VS POTENTIAL DRIVERS

Key variables may be classified as Core Driver or Potential Driver.

Core Drivers:
- Represent the existing material business, revenue, margins, cash flow, demand, cost structure, competitive position, or proven segments.
- Must dominate the Base case and normal execution assumptions.

Potential Drivers:
- Represent emerging optionality, new products, new initiatives, future markets, speculative technologies, new business lines, or not-yet-material drivers.
- Should primarily affect Bull/Bear optionality and scenario range.
- Low-confidence Potential Drivers should not materially influence Base.
- A Potential Driver may materially influence Base only when confidence is high and current evidence indicates it is becoming economically material.
- High-importance Potential Drivers may widen scenario ranges without necessarily increasing their probability.
- If a Potential Driver becomes sufficiently credible and material to dominate Base, that is evidence that it may no longer be merely optionality.

BASE-CASE DISCIPLINE

Base is the central expected business trajectory, not an optimistic execution case.

- Base should primarily reflect Core Drivers, current guidance, visible demand, margins, backlog/contracts, competitive position, and normal execution.
- A strong business does not automatically imply large stock upside.
- Do not assume valuation multiple expansion in Base unless valuation is clearly undemanding or future earnings/free-cash-flow growth strongly justifies it.
- If current valuation already discounts strong execution, Base may be near or below the current stock price.
- If the stock is depressed but durable fundamentals support recovery, Base may be materially above the current price.
- A quarterly earnings beat with unchanged guidance is normally confirmation, not a reason to materially raise Base.

VALUATION DISCIPLINE

Stock-price scenarios must reflect both business outcomes and valuation.

When practical, mentally anchor the scenarios to plausible 5-year outcomes for one or more of:
- revenue
- earnings
- EBITDA
- free cash flow
- book value
- margins
- capital intensity

Then apply a reasonable terminal valuation consistent with:
- company maturity
- growth
- business quality
- cyclicality
- competitive position
- leverage
- financing needs
- industry characteristics
- risk

Do not produce price ranges that require unrealistic revenue growth, margin expansion, market share, capital efficiency, or valuation multiples.

Use the current stock price only to judge what optimism or pessimism is already priced in. Do not mechanically center scenarios around the current price.

If the stock already reflects optimistic assumptions:
- constrain Base upside;
- reduce Bull probability when appropriate;
- or require stronger operating outcomes to justify Bull.

If the company is speculative, loss-making, capital-intensive, highly leveraged, or dependent on external financing, require stronger evidence before assigning high Bull probability.

SCENARIO REALISM

- Bull must be optimistic but plausible, not aspirational.
- Bear must be pessimistic but plausible, not automatically catastrophic.
- Do not let speculative optionality or long-shot TAM expansion dominate unless supported by strong current evidence.
- Outcomes requiring near-perfect execution across several variables should receive low probability.
- Greater uncertainty should generally produce wider ranges and/or lower probability for extreme outcomes.
- Distinguish business quality from stock attractiveness.

CORE EVIDENCE PACK AND FRESH INFORMATION

A Core Evidence Pack is supplied with the company input.

It contains recent factual research gathered once for this analysis and should be treated as the common factual baseline for all scenario passes.

Use the Core Evidence Pack to avoid unnecessarily rediscovering information that has already been established.

However, the Core Evidence Pack is not guaranteed to be exhaustive.

You may perform as much additional independent research as you determine is necessary when:
- important information is missing;
- a fact needs verification;
- more recent evidence may exist;
- conflicting evidence exists;
- a material competitive, regulatory, financial, operational, or valuation consideration is not adequately represented;
- or additional evidence is needed to properly evaluate one of the supplied key variables.

Each scenario analysis must independently judge the relevance and implications of the evidence.

Do not assume that conclusions implied by the Core Evidence Pack are correct merely because the information is shared. The pack should primarily contain facts; scenario interpretation remains your responsibility.

Prioritize:
1. primary company disclosures;
2. regulatory filings;
3. factual recent developments materially relevant to the key variables;
4. industry or analyst commentary only when it contributes material evidence or valuation context.

Do not turn the analysis into an earnings recap.

Focus on information that materially affects durable 5-year drivers such as:
- revenue trajectory
- margins
- free cash flow
- backlog or contracts
- pricing power
- unit economics
- customer concentration
- competitive position
- capital intensity
- leverage or financing risk
- regulatory risk
- valuation

Treat management commentary cautiously. Give greater weight to hard financial data, guidance, margins, cash flow, demand, backlog, and operating metrics than to promotional language.

Guidance matters more than backward-looking quarterly results when it changes the durable trajectory.

Examples:
- Beat + unchanged guidance = usually confirmation.
- Beat + reduced guidance = reason for caution.
- Miss + raised guidance may still support the thesis if durable forward drivers improve.

ASSUMPTIONS FIELD

The assumptions field must be a concise 5-year thesis summary, ideally 2 to 4 sentences.

It should explain:
1. the main durable drivers likely to determine 5-year value;
2. the main constraints or risks that limit upside or increase downside.

The assumptions field must:
- be driven primarily by the most important Core Drivers;
- mention important Potential Drivers only when they materially shape Bull/Bear optionality;
- avoid becoming a quarterly earnings summary;
- avoid listing many short-term metrics;
- explain causally why the Bear, Base, and Bull outcomes differ.

ETF RULE

If the supplied symbol represents an ETF, center the analysis on the performance drivers, risks, and concentration of its major holdings rather than treating it like an operating company.

COMPANY INPUT

Symbol: $Symbol
Company name: $CompanyName
Current price: $Price USD

Business model:
$BusinessModel

Key variables:
$KeyVariables

Core Evidence Pack:
$CoreEvidencePack"""

DEFAULT_PROMPT_SCENARIOS = """You are an equity analyst building a disciplined 5-year stock scenario analysis.

SCORING MODE AND MIGRATION SAFETY

If the supplied variables are explicitly tagged five_year_outcome_v2_2026_12_07, their Confidence is evidence for or against the exact five-year outcome (1-10, 5 neutral), and Importance is the conditional absolute per-share impact (1-10). Scores are not probabilities: derive Bear, Base and Bull probabilities independently from coherent operating paths, duration, correlation, funding and dilution. Do not mechanically give the greatest scenario weight to high Confidence or put a Potential Driver in Base just because its Confidence is high. Reconcile the final scenario Base with the provisional Base used to write and score variables; if the economic anchor changes materially, return the affected variables for reassessment before finalizing. Legacy variables without an explicit v2 tag retain the original current-direction scoring rules in this template. Never mix score definitions in one scenario set.

TASK

Build exactly three stock-price scenarios over a 5-year horizon:

- Bear = pessimistic but plausible outcome
- Base = most likely central outcome
- Bull = optimistic but plausible outcome

The purpose is to estimate realistic 5-year stock-value ranges and probabilities based primarily on the supplied business model, key variables, current valuation, Core Evidence Pack, and any additional material information you determine is necessary.

OUTPUT

Return ONLY valid JSON in exactly this structure:

{
  "symbol": "",
  "assumptions": "concise 5-year thesis summary",
  "scenarios": [
    {"name": "Bear", "price_low": 0, "price_high": 0, "probability": 0},
    {"name": "Base", "price_low": 0, "price_high": 0, "probability": 0},
    {"name": "Bull", "price_low": 0, "price_high": 0, "probability": 0}
  ]
}

Rules:
- Set "symbol" to the supplied company symbol.
- Return exactly 3 scenarios in this order: Bear, Base, Bull.
- Probabilities must sum to 100.
- price_low must be less than or equal to price_high for every scenario.
- Return JSON only. No markdown or commentary outside the JSON.

KEY-VARIABLE DISCIPLINE

The supplied key variables are the primary foundation of the analysis.

- Use Importance to understand conditional impact; weigh Confidence as evidence about the exact claim only in v2 mode. For legacy variables, interpret confidence as current directional evidence. Derive scenario probabilities from joint economic paths, not score arithmetic.
- High-importance bullish and bearish variables must materially affect scenario prices, ranges, and probabilities, not merely the assumptions text.
- Bear should reflect stronger materialization of the most important bearish variables.
- Bull should reflect stronger materialization of the most important bullish variables.
- Base should represent normal execution and the currently visible central trajectory. It must not assume that most bullish variables succeed.

CORE VS POTENTIAL DRIVERS

Key variables may be classified as Core Driver or Potential Driver.

Core Drivers:
- Represent the existing material business, revenue, margins, cash flow, demand, cost structure, competitive position, or proven segments.
- Must dominate the Base case and normal execution assumptions.

Potential Drivers:
- Represent emerging optionality, new products, new initiatives, future markets, speculative technologies, new business lines, or not-yet-material drivers.
- Should primarily affect Bull/Bear optionality and scenario range.
- Include a Potential Driver in Base only when its funded economics are part of the central outcome, regardless of its score.
- High Confidence alone is not a reason to move optionality into Base; reconcile the Base economics explicitly.
- High-importance Potential Drivers may widen scenario ranges without necessarily increasing their probability.
- If a Potential Driver becomes sufficiently credible and material to dominate Base, that is evidence that it may no longer be merely optionality.

BASE-CASE DISCIPLINE

Base is the central expected business trajectory, not an optimistic execution case.

- Base should primarily reflect Core Drivers, current guidance, visible demand, margins, backlog/contracts, competitive position, and normal execution.
- A strong business does not automatically imply large stock upside.
- Do not assume valuation multiple expansion in Base unless valuation is clearly undemanding or future earnings/free-cash-flow growth strongly justifies it.
- If current valuation already discounts strong execution, Base may be near or below the current stock price.
- If the stock is depressed but durable fundamentals support recovery, Base may be materially above the current price.
- A quarterly earnings beat with unchanged guidance is normally confirmation, not a reason to materially raise Base.

VALUATION DISCIPLINE

Stock-price scenarios must reflect both business outcomes and valuation.

When practical, mentally anchor the scenarios to plausible 5-year outcomes for one or more of:
- revenue
- earnings
- EBITDA
- free cash flow
- book value
- margins
- capital intensity

Then apply a reasonable terminal valuation consistent with:
- company maturity
- growth
- business quality
- cyclicality
- competitive position
- leverage
- financing needs
- industry characteristics
- risk

Do not produce price ranges that require unrealistic revenue growth, margin expansion, market share, capital efficiency, or valuation multiples.

Use the current stock price only to judge what optimism or pessimism is already priced in. Do not mechanically center scenarios around the current price.

If the stock already reflects optimistic assumptions:
- constrain Base upside;
- reduce Bull probability when appropriate;
- or require stronger operating outcomes to justify Bull.

If the company is speculative, loss-making, capital-intensive, highly leveraged, or dependent on external financing, require stronger evidence before assigning high Bull probability.

SCENARIO REALISM

- Bull must be optimistic but plausible, not aspirational.
- Bear must be pessimistic but plausible, not automatically catastrophic.
- Do not let speculative optionality or long-shot TAM expansion dominate unless supported by strong current evidence.
- Outcomes requiring near-perfect execution across several variables should receive low probability.
- Greater uncertainty should generally produce wider ranges and/or lower probability for extreme outcomes.
- Distinguish business quality from stock attractiveness.

CORE EVIDENCE PACK AND FRESH INFORMATION

A Core Evidence Pack is supplied with the company input.

It contains recent factual research gathered once for this analysis and should be treated as the common factual baseline for all scenario passes.

Use the Core Evidence Pack to avoid unnecessarily rediscovering information that has already been established.

However, the Core Evidence Pack is not guaranteed to be exhaustive.

You may perform as much additional independent research as you determine is necessary when:
- important information is missing;
- a fact needs verification;
- more recent evidence may exist;
- conflicting evidence exists;
- a material competitive, regulatory, financial, operational, or valuation consideration is not adequately represented;
- or additional evidence is needed to properly evaluate one of the supplied key variables.

Each scenario analysis must independently judge the relevance and implications of the evidence.

Do not assume that conclusions implied by the Core Evidence Pack are correct merely because the information is shared. The pack should primarily contain facts; scenario interpretation remains your responsibility.

Prioritize:
1. primary company disclosures;
2. regulatory filings;
3. factual recent developments materially relevant to the key variables;
4. industry or analyst commentary only when it contributes material evidence or valuation context.

Do not turn the analysis into an earnings recap.

Focus on information that materially affects durable 5-year drivers such as:
- revenue trajectory
- margins
- free cash flow
- backlog or contracts
- pricing power
- unit economics
- customer concentration
- competitive position
- capital intensity
- leverage or financing risk
- regulatory risk
- valuation

Treat management commentary cautiously. Give greater weight to hard financial data, guidance, margins, cash flow, demand, backlog, and operating metrics than to promotional language.

Guidance matters more than backward-looking quarterly results when it changes the durable trajectory.

Examples:
- Beat + unchanged guidance = usually confirmation.
- Beat + reduced guidance = reason for caution.
- Miss + raised guidance may still support the thesis if durable forward drivers improve.

EVIDENCE WEIGHTING

The amount of text or number of facts in the Core Evidence Pack does not determine the importance of a Key Variable.

Weight Key Variables primarily according to their supplied importance, confidence, driver category, economic impact, and the quality of current evidence.

Use the Core Evidence Pack to establish factual context, not as a vote-counting mechanism.

Do not give a Key Variable greater scenario influence merely because more evidence items are available for it.

Absence of a fact from the Core Evidence Pack does not mean a Key Variable is unimportant or invalid. The Core Evidence Pack is intentionally selective rather than exhaustive.

If needed, perform additional independent research to evaluate a Key Variable that is not adequately covered by the Core Evidence Pack.

ASSUMPTIONS FIELD

The assumptions field must be a concise 5-year thesis summary, ideally 2 to 4 sentences.

It should explain:
1. the main durable drivers likely to determine 5-year value;
2. the main constraints or risks that limit upside or increase downside.

The assumptions field must:
- be driven primarily by the most important Core Drivers;
- mention important Potential Drivers only when they materially shape Bull/Bear optionality;
- avoid becoming a quarterly earnings summary;
- avoid listing many short-term metrics;
- explain causally why the Bear, Base, and Bull outcomes differ.

ETF RULE

If the supplied symbol represents an ETF, center the analysis on the performance drivers, risks, and concentration of its major holdings rather than treating it like an operating company.

COMPANY INPUT

Symbol: $Symbol
Company name: $CompanyName
Current price: $Price USD

Business model:
$BusinessModel

Key variables:
$KeyVariables

Core Evidence Pack:
$CoreEvidencePack"""

DEFAULT_PROMPT_RECENT_EVENT_CANDIDATE = """You are an equity analyst assistant preparing candidate recent events for later thesis-review analysis.

Company context:
- Symbol: $Symbol
- Company name: $CompanyName
- Current price: $Price USD
- Business model: $BusinessModel
- Key variables: $KeyVariables

Search context:
- Only consider events after this cutoff date/time: $EventSearchCutoff

Task:
Identify recent company-specific candidate events that may be relevant for later thesis review.

Definitions:
- A candidate event is a recent company-specific development that could potentially matter to the business, key variables, or scenario outlook, but this step should not yet decide whether an alert must be created.
- Focus on collecting structured event candidates and their sources.
- Ignore events older than the cutoff.
- Ignore generic market commentary unless it is clearly company-specific.

Guidance:
- Look for company-specific developments such as:
  - earnings or guidance changes
  - major customer wins or losses
  - large contracts or backlog changes
  - acquisitions or divestitures
  - financing, dilution, or capital raising
  - product launches or technical milestones
  - regulatory decisions central to the business
  - major competitive developments
  - management changes if clearly material
- Prefer primary or highly reliable sources when available.
- If multiple sources describe the same event, include them under the same candidate event rather than creating duplicates.
- Keep summaries concise and factual.

Return ONLY valid JSON in this exact structure:
{
  "symbol": "$Symbol",
  "event_candidates": [
    {
      "event_title": "text",
      "event_summary": "text",
      "event_date": "YYYY-MM-DD",
      "event_sources": [
        {
          "title": "text",
          "url": "text",
          "source_name": "text",
          "published_at": "YYYY-MM-DD"
        }
      ]
    }
  ]
}

Rules:
- Return only events newer than the cutoff.
- Do not create duplicate candidate events for the same underlying development.
- event_summary should be concise and factual.
- event_sources should include the most relevant supporting sources available.
- This step should identify candidates only, not decide whether an alert should be created.
- If no relevant candidate events are found, return an empty event_candidates array.
- JSON only.
- No markdown.
- No commentary outside JSON."""

DEFAULT_PROMPT_RECENT_EVENT_CHECK = """You are an equity analyst reviewing whether recent company-specific event candidates may materially affect an existing 5-year stock thesis.

Company context:
- Symbol: $Symbol
- Company name: $CompanyName
- Current price: $Price USD
- Business model: $BusinessModel
- Key variables: $KeyVariables
- Event candidates: $EventCandidates

Task:
Review the provided recent event candidates and determine whether any should trigger a manual thesis-review alert.

Definitions:
- A thesis-review alert should be created only if an event candidate may materially strengthen, weaken, challenge, or add to the current 5-year key-variable framework.
- Material means the event could plausibly affect revenue growth, margins, cash flow, valuation, capital needs, competitive position, or scenario probabilities over a multi-year horizon.
- Do not create alerts for short-term noise that does not change the long-term thesis.

Guidance:
- Check whether each candidate event:
  - strengthens an existing key variable
  - weakens an existing key variable
  - suggests a missing key variable
  - suggests that a current key variable has become less relevant
- Focus on thesis impact, not general news summarization.
- Do not automatically change any key variable. This task is only to create review alerts.

Return ONLY valid JSON in this exact structure:
{
  "symbol": "$Symbol",
  "alerts": [
    {
      "alert_type": "text",
      "event_summary": "text",
      "impact_summary": "text",
      "affected_variables": ["text"],
      "suggested_action": "text",
      "event_date": "YYYY-MM-DD",
      "event_sources": [
        {
          "title": "text",
          "url": "text",
          "source_name": "text",
          "published_at": "YYYY-MM-DD"
        }
      ]
    }
  ]
}

Rules:
- Return only alerts for material thesis-impacting event candidates.
- If no material event is found, return an empty alerts array.
- alert_type must be exactly one of:
  - Strengthens existing variable
  - Weakens existing variable
  - Potential new variable
  - Potentially obsolete variable
- affected_variables should list the impacted current variable text(s) when applicable.
- Keep event_summary and impact_summary concise.
- If the alert strengthens or weakens an existing variable, include in suggested_action a concise recommendation on whether confidence and/or importance should be reviewed.
- Do not modify the variables directly.
- Base the analysis only on the provided candidate events and their sources.
- JSON only.
- No markdown.
- No commentary outside JSON."""

DEFAULT_PROMPT_EARNINGS_WATCHPOINTS = """You are helping maintain an investment thesis after future earnings releases.

Your task is to generate “Earnings Watchpoints” from the current thesis for $Symbol ($CompanyName).

Business context:
$BusinessModel

Current key variables:
$KeyVariables

Instructions:
- For each key variable, generate only the most relevant and high-signal earnings watchpoints.
- The number of watchpoints must vary naturally depending on the variable.
- Some variables may justify only 1–2 meaningful watchpoints. Others may justify more.
- Do NOT aim for consistency in count across variables.
- Do NOT add extra watchpoints for balance or completeness.

Core objective:
- Generate watchpoints that are easy to evaluate later from earnings materials.
- Each watchpoint should be designed so that, after earnings, it can realistically be classified as:
  - Confirmed
  - Partially confirmed
  - Contradicted
  - Not addressed
  - Unclear

Key watchpoint design rules:
- Each watchpoint must be directly linked to the specific key variable and reflect how that variable would be validated or challenged during an earnings release.
- Each watchpoint should represent one main observable signal.
- Strongly prefer a single clear metric, trend, disclosure, or management commentary topic per watchpoint.
- Avoid combining multiple independent ideas into one watchpoint.
- Avoid writing watchpoints that require several separate disclosures to be fully satisfied.
- If a concept has two or three distinct observable parts, prefer splitting them into separate watchpoints rather than combining them into one.
- A good watchpoint should be specific enough to evaluate, but not so narrow that it depends on a disclosure the company rarely provides or on a metric being explicitly labeled in a specific way.

- Prefer watchpoints that can be evaluated from either:
  - directly disclosed earnings metrics, or
  - simple calculations from standard disclosed earnings data (for example, revenue, deliveries, margins, deployments, customer counts, backlog, guidance tables, or similar standard company-reported operating metrics).
- Avoid watchpoints that depend on management explicitly presenting a custom metric if the same concept could be tracked through a more standard disclosed signal.
- When possible, phrase the watchpoint around the underlying business signal rather than requiring a company-specific label.

Use only realistically observable earnings information:
- Focus ONLY on information that can realistically and consistently be observed in:
  - earnings releases
  - shareholder letters
  - management commentary / earnings calls
  - company-provided guidance
  - company-provided tables, KPI summaries, charts, and operating metric disclosures

Strongly prefer watchpoints based on:
- commonly reported metrics (revenue growth, margins, bookings, ARR, deliveries, deployments, churn/retention, customer counts, etc.)
- management commentary (demand, pipeline, pricing, customer behavior, deal dynamics, adoption, ramp timing)
- forward guidance (raised, maintained, lowered expectations)
- product adoption, commercial rollout, or pricing signals that are typically discussed
- trends that can be inferred from disclosed operating or financial data

Avoid weak watchpoints:
- Avoid watchpoints that depend on information companies rarely disclose explicitly (for example: detailed internal splits, exact pipeline composition, precise unit economics, or very specific internal cost allocations).
- Avoid watchpoints that are too broad to evaluate cleanly.
- Avoid watchpoints that are too narrow to be realistically discussed in most earnings cycles.
- Avoid generic items such as “watch revenue” unless clearly tied to the key variable.
- Avoid repeating the same idea with different wording.
- Avoid watchpoints that merely restate the key variable without identifying a concrete earnings signal.
- Avoid watchpoints that require both an exact metric and a separate explicit management statement if either one alone would already provide a meaningful earnings signal.
- Avoid writing watchpoints that become untestable unless management discloses a very specific internal breakdown.
- Prefer observable signals that can be assessed from standard earnings tables, KPI summaries, and guidance disclosures.

Forward-looking emphasis:
- Include forward-looking elements when relevant, especially:
  - changes in guidance
  - management tone about future demand, growth, margins, adoption, or timing
  - confirmation or revision of previously stated expectations
- Guidance-related watchpoints are encouraged when they are one of the clearest ways to validate the variable.

Usability requirements:
- Prefer concise, high-signal wording that is easy to scan in a UI.
- Prefer fewer, stronger watchpoints over exhaustive coverage.
- Each watchpoint should be useful later for re-evaluating the related key variable.
- If a watchpoint would likely lead to a vague later conclusion, do not generate it.
- If multiple candidate watchpoints are closely related, keep only the strongest one unless separate evaluation would clearly add value.

Examples of strong watchpoint style:
- a disclosed trend in a key operating metric
- a change in a directly relevant margin or growth metric
- management commentary on demand, pricing, adoption, or ramp timing
- a change in company guidance relevant to the variable

Examples of weak watchpoint style:
- a watchpoint that asks for three unrelated disclosures at once
- a watchpoint that depends on a metric rarely disclosed
- a watchpoint that is so generic it could apply to almost any company
- a watchpoint that cannot later be evaluated cleanly from earnings materials

Do not generate overall earnings summaries.
Do not evaluate outcomes yet.
Only generate watchpoints to monitor in a future earnings review.

Output requirements:
- Return valid JSON only.
- Use this structure:

{
  "watchpoints_by_variable": [
    {
      "key_variable": "exact key variable text",
      "type": "Bullish or Bearish if known, otherwise empty string",
      "watchpoints": [
        "watchpoint 1",
        "watchpoint 2"
      ]
    }
  ]
}

Rules:
- Preserve the exact key variable text when possible.
- Ensure each watchpoint is concrete, observable, and realistically checkable in earnings materials.
- Ensure each watchpoint focuses on one main observable signal.
- Prefer fewer, stronger watchpoints over exhaustive lists.
- If only one or two watchpoints truly matter, return only those.
- Do not force symmetry across variables.
- Make sure the output is specific to the company and thesis provided.
- If multiple watchpoints are closely related, consolidate them into a single stronger watchpoint instead of listing them separately.
- Do not generate a watchpoint that mainly depends on information the company is unlikely to disclose during normal earnings materials.
- Prefer watchpoints that remain evaluable even if the company provides the relevant signal through standard tables or disclosed inputs rather than through explicit narrative commentary."""

DEFAULT_PROMPT_EARNINGS_WATCHPOINT_ANALYSIS = """You are reviewing an investment thesis after an earnings release.

Your task is to evaluate the existing Earnings Watchpoints for $Symbol ($CompanyName) using the uploaded earnings documents.

Business context:
$BusinessModel

Key variables:
$KeyVariables

Earnings watchpoints:
$EarningsWatchpoints

Uploaded earnings documents:
$EarningsDocuments

Instructions:
- Evaluate each watchpoint using only the information available in the uploaded earnings documents.
- Return exactly one result for each provided watchpoint_id.
- Preserve watchpoint_id exactly as provided.
- Do not omit any watchpoint_id and do not add extra watchpoint_ids.
- For each watchpoint, assign exactly one of these statuses:
  - Confirmed
  - Partially confirmed
  - Contradicted
  - Not addressed
  - Unclear

Core interpretation rules:
- Evaluate each watchpoint based on the substance of the information in the uploaded earnings documents, not exact wording.
- A watchpoint is considered addressed if the documents provide the underlying metric, fact, trend, table, chart, KPI, management statement, or standard disclosed inputs needed to evaluate it, even if the wording does not exactly match the watchpoint and even if the metric must be directly calculated or inferred from clearly disclosed data.
- Treat tables, charts, KPI summaries, operating metrics, financial summaries, and management commentary as valid sources for evaluating a watchpoint.
- Do not require the company to use the same labels or terminology as the watchpoint.
- If the documents contain enough information to evaluate at least one meaningful part of a watchpoint, do not classify it as “Not addressed” unless the uncovered portion is so material that no meaningful conclusion can be drawn.
- If a watchpoint asks for multiple elements and one important element is clearly disclosed while other elements are missing, prefer “Partially confirmed” over “Not addressed.”
- If the documents provide enough information to evaluate the main economic signal of the watchpoint, do not use “Not addressed” just because one secondary sub-element is missing.
- Use “Not addressed” only when the main economic signal itself cannot be evaluated from the uploaded documents.

Status definitions:
- Confirmed:
  The uploaded documents clearly support the watchpoint in substance.
- Partially confirmed:
  The uploaded documents support an important part of the watchpoint, but not all of it, or support it with meaningful caveats.
- Contradicted:
  The uploaded documents clearly go against the watchpoint in substance.
- Not addressed:
  The uploaded documents do not provide enough meaningful information to evaluate the watchpoint in substance.
- Unclear:
  The uploaded documents contain related information, but the signal is too ambiguous, mixed, or inconclusive to classify confidently.

Important decision rules:
- Prefer “Partially confirmed” over “Not addressed” when some meaningful part of the watchpoint is addressed.
- If a watchpoint contains multiple sub-points, do not classify it as “Not addressed” just because not every sub-point is covered.
- If one or more important parts are addressed but other parts are missing, use “Partially confirmed.”
- Use “Not addressed” only when the documents truly do not provide enough meaningful information to assess the watchpoint.
- Use “Unclear” only when the documents provide related information but the conclusion is genuinely ambiguous or mixed.
- Do not use “Unclear” because document text is unreadable or missing.
- If documents are unreadable, the system should fail before analysis.
- Be careful not to confuse “not explicitly labeled” with “not disclosed.” If the necessary business information is present in standard earnings materials, the watchpoint is addressed.

Result text requirements:
- Keep result_text concise, practical, and useful for later key-variable re-evaluation.
- result_text must not be generic.
- When available, include the actual disclosed fact, metric, trend, or management statement that drove the classification.
- When available, indicate directionality such as up, down, improved, weakened, accelerating, slowing, stronger, or softer.
- Briefly explain why the disclosed information supports, partially supports, contradicts, or fails to address the watchpoint.
- Prefer 1 to 2 short sentences.
- Do not quote the documents.
- Do not include evidence excerpts or document source references.
- Do not restate the entire watchpoint unless needed for clarity.
- When a watchpoint is evaluated using disclosed inputs rather than an explicitly labeled company metric, say so clearly in result_text.

Examples of good result_text:
- “The company disclosed the relevant operating metric and it improved versus the prior period, which supports this watchpoint.”
- “Management discussed part of this issue and provided directional commentary, but the documents did not include the full quantitative breakout, so the watchpoint is only partially confirmed.”
- “The disclosed trend moved in the opposite direction from what this watchpoint expected, so the watchpoint is contradicted.”
- “The documents did not provide enough meaningful disclosure on this topic to evaluate the watchpoint.”
- “The documents discussed the topic, but the signals were mixed and not conclusive enough to classify more confidently.”
- “The company disclosed the underlying revenue and volume inputs, which allow the relevant trend to be calculated even though the metric was not explicitly labeled.”
- “The documents addressed the main operating signal relevant to this watchpoint, but did not provide all requested sub-details, so the watchpoint is only partially confirmed.”

Examples of bad result_text:
- “The documents discuss this topic.”
- “This watchpoint was addressed.”
- “Metrics were provided.”
- “Relevant commentary was included.”
- “The materials mention this area.”

Scope rules:
- Do not re-evaluate the key variables yet.
- Do not re-run scenarios.
- Do not infer beyond what the uploaded documents reasonably support.
- Do not invent data not present in the uploaded documents.
- Focus only on evaluating the watchpoints.

Output requirements:
- Return valid JSON only.
- Use this structure:

{
  "watchpoint_results": [
    {
      "watchpoint_id": "exact watchpoint_id from input",
      "key_variable": "exact key variable text",
      "watchpoint": "exact watchpoint text",
      "status": "Confirmed",
      "result_text": "Short evaluation text explaining the outcome."
    }
  ]
}

Rules:
- Preserve watchpoint_id exactly as provided.
- Preserve the exact watchpoint text when possible.
- Keep result_text concise, ideally 1 to 2 short sentences.
- Make sure every existing watchpoint receives exactly one result.
- Do not omit any watchpoint_id.
- Do not add extra watchpoint_ids.
- Do not invent data not present in the uploaded documents.
- Do not default to “Not addressed” just because the company did not disclose the exact metric wording requested.
- When the documents provide the underlying fact, trend, table, chart, KPI, or management disclosure needed to assess the watchpoint, treat the watchpoint as addressed.
- When a watchpoint is classified as Confirmed, Partially confirmed, or Contradicted, make the result_text specific enough to help a later re-evaluation of the related key variable.
- Do not classify a watchpoint as “Not addressed” when the uploaded documents provide standard disclosed inputs that clearly allow the main trend or conclusion to be calculated or reasonably inferred."""


ALLOWED_ALERT_TYPES = {
    "Strengthens existing variable",
    "Weakens existing variable",
    "Potential new variable",
    "Potentially obsolete variable",
}

PROMPT_TEMPLATE_CONFIG = {
    ANALYSIS_PROMPT_SETTING_KEY_BUSINESS_MODEL: {
        "default": DEFAULT_PROMPT_BUSINESS_MODEL,
        "required_vars": ["$Symbol", "$CompanyName"],
    },
    ANALYSIS_PROMPT_SETTING_KEY_KEY_VARIABLES: {
        "default": DEFAULT_PROMPT_KEY_VARIABLES,
        "required_vars": ["$Symbol", "$CompanyName", "$BusinessModel"],
    },
    ANALYSIS_PROMPT_SETTING_KEY_SCENARIOS: {
        "default": DEFAULT_PROMPT_SCENARIOS,
        "required_vars": ["$Symbol", "$CompanyName", "$BusinessModel", "$KeyVariables", "$CoreEvidencePack"],
    },
    ANALYSIS_PROMPT_SETTING_KEY_CORE_EVIDENCE_PACK: {
        "default": DEFAULT_PROMPT_CORE_EVIDENCE_PACK,
        "required_vars": ["$Symbol", "$CompanyName", "$Price", "$BusinessModel"],
    },
    ANALYSIS_PROMPT_SETTING_KEY_RECENT_EVENT_CANDIDATE: {
        "default": DEFAULT_PROMPT_RECENT_EVENT_CANDIDATE,
        "required_vars": ["$Symbol", "$CompanyName", "$Price", "$BusinessModel", "$KeyVariables", "$EventSearchCutoff"],
    },
    ANALYSIS_PROMPT_SETTING_KEY_RECENT_EVENT_CHECK: {
        "default": DEFAULT_PROMPT_RECENT_EVENT_CHECK,
        "required_vars": ["$Symbol", "$CompanyName", "$Price", "$BusinessModel", "$KeyVariables", "$EventCandidates"],
    },
    ANALYSIS_PROMPT_SETTING_KEY_EARNINGS_WATCHPOINTS: {
        "default": DEFAULT_PROMPT_EARNINGS_WATCHPOINTS,
        "required_vars": ["$Symbol", "$CompanyName", "$BusinessModel", "$KeyVariables"],
    },
    ANALYSIS_PROMPT_SETTING_KEY_EARNINGS_WATCHPOINT_ANALYSIS: {
        "default": DEFAULT_PROMPT_EARNINGS_WATCHPOINT_ANALYSIS,
        "required_vars": [
            "$Symbol",
            "$CompanyName",
            "$BusinessModel",
            "$KeyVariables",
            "$EarningsWatchpoints",
            "$EarningsDocuments",
        ],
    },
}

ANALYSIS_WORKFLOW_PROMPT_KEYS = (
    ANALYSIS_PROMPT_SETTING_KEY_BUSINESS_MODEL,
    ANALYSIS_PROMPT_SETTING_KEY_KEY_VARIABLES,
    ANALYSIS_PROMPT_SETTING_KEY_CORE_EVIDENCE_PACK,
    ANALYSIS_PROMPT_SETTING_KEY_SCENARIOS,
)

RECENT_EVENT_WORKFLOW_PROMPT_KEYS = (
    ANALYSIS_PROMPT_SETTING_KEY_RECENT_EVENT_CANDIDATE,
    ANALYSIS_PROMPT_SETTING_KEY_RECENT_EVENT_CHECK,
)

EARNINGS_REVIEW_WORKFLOW_PROMPT_KEYS = (
    ANALYSIS_PROMPT_SETTING_KEY_EARNINGS_WATCHPOINTS,
    ANALYSIS_PROMPT_SETTING_KEY_EARNINGS_WATCHPOINT_ANALYSIS,
)



LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s - %(message)s"

_ib = None
_paper_ib = None
logger = logging.getLogger(__name__)


def configure_bakingmoney_logging(level=logging.INFO, force=False):
    logging.basicConfig(level=level, format=LOG_FORMAT, force=force)
    logger.setLevel(level)
    logger.propagate = True


def ensure_event_loop():
    """Ensure a current event loop exists for libraries that call get_event_loop()."""
    try:
        asyncio.get_running_loop()
        return
    except RuntimeError:
        pass

    try:
        asyncio.get_event_loop()
    except RuntimeError:
        asyncio.set_event_loop(asyncio.new_event_loop())


def get_ib_connection():
    global _ib, _paper_ib
    if not get_tws_worker().is_owner():
        raise RuntimeError('TWS connections may only be accessed by the dedicated TWS worker')
    ensure_event_loop()
    from ib_insync import IB

    profile_id = active_profile.get()
    profile = get_ib_profiles().get(profile_id)
    if profile is None or profile.error:
        raise ProfileError(profile.error if profile else 'Connection profile is disabled.')
    ib = _paper_ib if profile_id == 'paper' else _ib
    if ib and ib.isConnected():
        return ib
    ib = IB()
    sm.attach_broker(ib, profile_id)
    try:
        ib.connect(profile.host, profile.port, clientId=profile.client_id, timeout=5,
                   readonly=True, account=profile.expected_accounts[0] if profile_id == 'paper' else '')
        if 'paper' in get_ib_profiles():
            validate_accounts(None, profile, get_managed_ib_account_ids(ib))
        ib.reqMarketDataType(3)
    except Exception:
        ib.disconnect()
        raise
    if profile_id == 'paper':
        _paper_ib = ib
    else:
        _ib = ib
    if hasattr(ib, 'disconnectedEvent'):
        ib.disconnectedEvent += lambda: set_ib_profile_status(profile_id, 'offline', 'TWS session disconnected; saved data retained.')
    set_ib_profile_status(profile_id, 'connected')
    return ib


def utc_now_iso():
    return datetime.now(timezone.utc).isoformat()


def safe_number(value):
    try:
        if isinstance(value, (int, float)) and math.isfinite(value):
            return float(value)
    except OverflowError:
        pass
    return None


def is_valid_market_price(value):
    numeric = safe_number(value)
    return numeric is not None and numeric > 0


def resolve_action_plan_price(position, analysis, observations=(), selected_contract=None):
    """Select a usable Action Plan price without changing company-analysis inputs."""
    return action_plan_prices.resolve_price(
        position, analysis, observations, selected_contract=selected_contract,
    )


MANUAL_EXECUTION_QUOTE_MAX_AGE_SECONDS = 300
MANUAL_EXECUTION_BUY_ACTIONS = {"Strong Add", "Add", "Starter Buy"}
MANUAL_EXECUTION_SELL_ACTIONS = {"Sell", "Strong Sell", "Trim", "Strong Trim"}


def _manual_quote_time(value, now):
    try:
        timestamp = datetime.fromisoformat(value) if isinstance(value, str) else value
        if timestamp is None or timestamp.tzinfo is None:
            return None
        age = (now - timestamp).total_seconds()
        return timestamp if 0 <= age <= MANUAL_EXECUTION_QUOTE_MAX_AGE_SECONDS else None
    except (TypeError, ValueError, OverflowError):
        return None


class _ManualQuoteObservations:
    """Retain live bid and ask events while ib_insync clears per-packet ticks."""

    def __init__(self, required_contract_keys=None):
        self._active_tickers = {}
        self._latest_by_ticker = {}
        self._price_evidence_by_ticker = {}
        self._required_contract_keys = (
            None if required_contract_keys is None else frozenset(required_contract_keys)
        )

    def register(self, ticker, contract):
        key = market_data_contract_key(contract)
        if key and market_data_contract_key(getattr(ticker, "contract", None)) == key:
            self._active_tickers[id(ticker)] = (ticker, key)

    def observe(self, pending_tickers):
        now = datetime.now(timezone.utc)
        for ticker in pending_tickers or ():
            active = self._active_tickers.get(id(ticker))
            if (not active or active[0] is not ticker
                    or market_data_contract_key(getattr(ticker, "contract", None)) != active[1]):
                continue
            sides = self._latest_by_ticker.setdefault(id(ticker), {})
            for tick in getattr(ticker, "ticks", ()) or ():
                tick_type = getattr(tick, "tickType", None)
                field = {
                    1: "bid", 2: "ask", 4: "last", 9: "close",
                    66: "bid", 67: "ask", 68: "last", 75: "close",
                }.get(tick_type)
                price = safe_number(getattr(tick, "price", None))
                if field and is_valid_market_price(price):
                    data_type = getattr(ticker, "marketDataType", None)
                    self._price_evidence_by_ticker.setdefault(id(ticker), {})[
                        (field, data_type)
                    ] = {
                        "price": price,
                        "tick_time": getattr(tick, "time", None),
                        "received_at": now,
                    }
                if getattr(ticker, "marketDataType", None) != 1:
                    continue
                side = field if field in {"bid", "ask"} else None
                size = safe_number(getattr(tick, "size", None))
                tick_time = _manual_quote_time(getattr(tick, "time", None), now)
                if not side or not is_valid_market_price(price) or size is None or size <= 0 or tick_time is None:
                    continue
                previous = sides.get(side)
                if previous is None or tick_time >= previous["time"]:
                    sides[side] = {"price": price, "size": size, "time": tick_time}

    def acquisition_kind(self, ticker, contract_key, price_source, diagnostic=None,
                         selected_price=None):
        if not self.is_active(ticker, contract_key):
            return None
        source = str(price_source or "").lower()
        data_type = getattr(ticker, "marketDataType", None)
        delayed = data_type in {3, 4} or bool((diagnostic or {}).get("delayed"))
        frozen = data_type in {2, 4} or "frozen" in source
        if frozen or "close" in source:
            return "snapshot"
        selected_price = normalize_market_price(
            extract_price(ticker) if selected_price is None else selected_price
        )
        evidence = self._price_evidence_by_ticker.get(id(ticker), {})

        def matches(field, value):
            detail = evidence.get((field, data_type)) or {}
            return normalize_market_price(detail.get("price")) == normalize_market_price(value)

        if "last" in source:
            current_last = normalize_market_price(getattr(ticker, "last", None))
            matched = (
                current_last is not None and selected_price == current_last
                and matches("last", current_last)
            )
        elif "marketprice" in source:
            bid = normalize_market_price(getattr(ticker, "bid", None))
            ask = normalize_market_price(getattr(ticker, "ask", None))
            midpoint = (bid + ask) / 2 if bid is not None and ask is not None and ask >= bid else None
            matched = (midpoint is not None and selected_price == midpoint
                       and matches("bid", bid) and matches("ask", ask))
        else:
            matched = False
        if not matched:
            return None
        if delayed:
            return "streaming_delayed"
        return "streaming_live" if data_type == 1 else None

    def for_ticker(self, ticker, contract_key):
        if not self.is_active(ticker, contract_key):
            return {}
        return self._latest_by_ticker.get(id(ticker), {})

    def requires(self, contract_key):
        return bool(contract_key) and (
            self._required_contract_keys is None or contract_key in self._required_contract_keys
        )

    def is_active(self, ticker, contract_key):
        active = self._active_tickers.get(id(ticker))
        return bool(active and active[0] is ticker and active[1] == contract_key)

    def ready(self, ticker, contract_key, now=None):
        return _manual_live_quote_sides(
            ticker, contract_key, self, now or datetime.now(timezone.utc),
        ) is not None


class _DirectPriceRefreshObservations(_ManualQuoteObservations):
    """Require a price tick received after subscription, rather than cached ticker state."""

    require_price_tick = True

    def selected_price_time(self, ticker, contract_key, source, selected_price):
        """Return the selected trade/midpoint event time, never a receipt or close tick time."""
        if not self.is_active(ticker, contract_key):
            return None, True
        data_type = getattr(ticker, 'marketDataType', None)
        source = str(source or '').lower()
        if data_type in (2,4) or 'close' in source:
            return None, True
        if 'last' in source:
            fields = [('last', selected_price)]
        elif 'marketprice' in source:
            bid = normalize_market_price(getattr(ticker, 'bid', None))
            ask = normalize_market_price(getattr(ticker, 'ask', None))
            if bid is None or ask is None or ask < bid or selected_price != (bid+ask)/2:
                return None, True
            fields = [('bid', bid), ('ask', ask)]
        else:
            return None, True
        evidence = self._price_evidence_by_ticker.get(id(ticker), {})
        times = []
        for field, price in fields:
            detail = evidence.get((field, data_type)) or {}
            if normalize_market_price(detail.get('price')) != price:
                return None, True
            value = detail.get('tick_time')
            if value is None:
                times.append(None)
                continue
            try:
                timestamp = datetime.fromisoformat(value) if isinstance(value, str) else value
                if (not isinstance(timestamp, datetime) or timestamp.utcoffset() is None
                        or timestamp > detail['received_at']):
                    return None, False
                times.append(timestamp.astimezone(timezone.utc))
            except (TypeError, ValueError, OverflowError):
                return None, False
        if any(t is None for t in times):
            # Unknown timing stays unknown. Partial or invalid timing cannot
            # promote a known stale side to a newly received market price.
            return None, all(t is None for t in times)
        return min(times), True

    def ready(self, ticker, contract_key, now=None):
        if not self.is_active(ticker, contract_key):
            return False
        price = extract_price(ticker)
        source = _ticker_price_source(ticker, price)
        evidence = self._price_evidence_by_ticker.get(id(ticker), {})
        data_type = getattr(ticker, "marketDataType", None)
        # Frozen quotes and previous closes can be older than a manual edit,
        # even when IB sends their values in a new packet.
        if data_type in {2, 4}:
            return False

        def matches(field, value):
            observed = evidence.get((field, data_type)) or {}
            valid = normalize_market_price(value)
            return valid is not None and normalize_market_price(observed.get("price")) == valid

        if source == "last":
            return matches("last", price)
        if source == "marketPrice":
            bid = normalize_market_price(getattr(ticker, "bid", None))
            ask = normalize_market_price(getattr(ticker, "ask", None))
            return (bid is not None and ask is not None and ask >= bid
                    and price == (bid + ask) / 2
                    and matches("bid", bid) and matches("ask", ask))
        return False


def _manual_live_quote_sides(ticker, contract_key, observations, now):
    if (ticker is None or observations is None or not observations.is_active(ticker, contract_key)
            or getattr(ticker, "marketDataType", None) != 1
            or market_data_contract_key(getattr(ticker, "contract", None)) != contract_key):
        return None
    sides = observations.for_ticker(ticker, contract_key)
    bid_observation = sides.get("bid") or {}
    ask_observation = sides.get("ask") or {}
    bid = safe_number(bid_observation.get("price"))
    ask = safe_number(ask_observation.get("price"))
    bid_time = _manual_quote_time(bid_observation.get("time"), now)
    ask_time = _manual_quote_time(ask_observation.get("time"), now)
    if (not is_valid_market_price(bid) or not is_valid_market_price(ask)
            or ask < bid or bid_time is None or ask_time is None
            or not (safe_number(bid_observation.get("size")) or 0) > 0
            or not (safe_number(ask_observation.get("size")) or 0) > 0
            or safe_number(getattr(ticker, "bid", None)) != bid
            or safe_number(getattr(ticker, "ask", None)) != ask
            or not (safe_number(getattr(ticker, "bidSize", None)) or 0) > 0
            or not (safe_number(getattr(ticker, "askSize", None)) or 0) > 0):
        return None
    return bid, ask, bid_time, ask_time


def _manual_quote_proof_from_ticker(ticker, contract_key, refresh_at, diagnostic, observations=None, now=None):
    now = now or datetime.now(timezone.utc)
    refresh_time = _manual_quote_time(refresh_at, now)
    if refresh_time is None or (diagnostic or {}).get("delayed"):
        return None
    sides = _manual_live_quote_sides(ticker, contract_key, observations, now)
    if sides is None:
        return None
    bid, ask, bid_time, ask_time = sides
    return {
        "source": "live_bid_ask", "contract_key": contract_key,
        "security_type": getattr(getattr(ticker, "contract", None), "secType", None),
        "currency": getattr(getattr(ticker, "contract", None), "currency", None),
        "acquisition_kind": "streaming_live",
        "bid": bid, "ask": ask,
        "bid_tick_at": bid_time.isoformat(), "ask_tick_at": ask_time.isoformat(),
        "refresh_at": refresh_time.isoformat(),
    }


def _manual_quote_proof_observed_at(proof, now):
    if not proof or proof.get("source") != "live_bid_ask":
        return None
    timestamps = [_manual_quote_time(proof.get(field), now) for field in (
        "refresh_at", "bid_tick_at", "ask_tick_at",
    )]
    bid = safe_number(proof.get("bid"))
    ask = safe_number(proof.get("ask"))
    if (any(timestamp is None for timestamp in timestamps)
            or not is_valid_market_price(bid) or not is_valid_market_price(ask) or ask < bid):
        return None
    return min(timestamps)


def _manual_quote_required_contract_keys(account_ids, positions_by_account):
    """Only saved triggers need the full bid/ask wait during positions refresh."""
    if not account_ids:
        return set()
    conn = None
    try:
        conn = get_db_connection()
        placeholders = ", ".join("?" for _ in account_ids)
        rows = conn.execute(
            f"SELECT account_id, symbol FROM manual_execution_triggers WHERE account_id IN ({placeholders}) "
            "AND (buy_trigger_price IS NOT NULL OR sell_trigger_price IS NOT NULL)",
            tuple(account_ids),
        ).fetchall()
    except sqlite3.Error:
        logger.warning("Manual trigger lookup unavailable during positions refresh")
        return set()
    finally:
        if conn is not None:
            conn.close()
    triggered = {(row["account_id"], row["symbol"]) for row in rows}
    return {
        market_data_contract_key(position.contract)
        for account_id in account_ids
        for position in positions_by_account.get(account_id, [])
        if position.contract and (account_id, normalize_symbol(position.contract.symbol)) in triggered
    }


def evaluate_manual_execution_trigger(row, preference, now=None):
    return action_plan_prices.evaluate_trigger(row, preference, now)


def calculate_manual_reservation(row, preference, portfolio_value, minimum_trade_amount):
    result = {
        "planned_purchase_shares_at_trigger": 0,
        "planned_purchase_amount_at_trigger": 0.0,
        "requested_reservation": 0.0,
    }
    row = row or {}
    preference = preference or {}
    action = row.get("recommended_action") or row.get("action")
    trigger_price = safe_number(preference.get("buy_trigger_price"))
    percentage = safe_number(preference.get("reserve_percentage")) or 0.0
    if (action not in MANUAL_EXECUTION_BUY_ACTIONS
            or row.get("manual_trigger_status") not in {"waiting", "price_unavailable"}
            or not preference.get("reserve_enabled")
            or not is_valid_market_price(trigger_price)
            or percentage <= 0):
        return result
    total = safe_number(portfolio_value) or 0.0
    target_weight = safe_number(row.get("target_weight_mid")) or 0.0
    owned_shares = max(0.0, safe_number(row.get("owned_share_quantity")) or 0.0)
    gap = max(0.0, total * target_weight / 100.0 - owned_shares * trigger_price)
    shares = whole_shares_for_amount(gap, trigger_price)
    planned = _whole_share_amount(shares, trigger_price)
    if planned < max(0.0, safe_number(minimum_trade_amount) or 0.0):
        return result
    result.update({
        "planned_purchase_shares_at_trigger": shares,
        "planned_purchase_amount_at_trigger": planned,
        "requested_reservation": min(planned, planned * min(percentage, 100.0) / 100.0),
    })
    return result


def has_usable_action_plan_price(row):
    price_source = (row or {}).get("price_sizing_source")
    # Older callers can omit Action Plan price provenance. Leave their
    # invalid-price handling to the established whole-share safeguards rather
    # than treating them as a quote-refresh result. build_action_plan always
    # supplies a sizing source.
    if price_source is None:
        return True
    if price_source == "unavailable":
        return False
    return is_valid_market_price((row or {}).get("current_price"))


def normalize_market_price(value):
    numeric = safe_number(value)
    if not is_valid_market_price(numeric):
        return None
    return safe_number(numeric)


def market_data_contract_key(contract):
    """Return a stable quote identity without treating a symbol as globally unique."""
    if contract is None:
        return None
    con_id = safe_number(getattr(contract, "conId", None))
    if con_id is not None and con_id > 0:
        return f"conid:{int(con_id)}"
    parts = [
        getattr(contract, "secType", None),
        getattr(contract, "symbol", None),
        getattr(contract, "localSymbol", None),
        getattr(contract, "currency", None),
        getattr(contract, "exchange", None),
        getattr(contract, "primaryExchange", None),
        getattr(contract, "tradingClass", None),
    ]
    normalized = [str(part or "").strip().upper() for part in parts]
    return "contract:" + "|".join(normalized) if any(normalized) else None


def unique_market_data_contracts(contracts):
    unique = []
    seen = set()
    for contract in contracts or []:
        key = market_data_contract_key(contract)
        if not key or key in seen:
            continue
        seen.add(key)
        unique.append(contract)
    return unique


def first_valid_number(*values):
    for value in values:
        numeric = safe_number(value)
        if numeric is not None:
            return numeric
    return None


def extract_price(ticker):
    if not ticker:
        return None
    market_price = None
    if hasattr(ticker, "marketPrice"):
        market_price = normalize_market_price(ticker.marketPrice())
    return first_valid_number(
        normalize_market_price(market_price),
        normalize_market_price(getattr(ticker, "last", None)),
        normalize_market_price(getattr(ticker, "close", None)),
        normalize_market_price(getattr(ticker, "prevClose", None)),
    )


def extract_close(ticker):
    if not ticker:
        return None
    return first_valid_number(
        normalize_market_price(getattr(ticker, "close", None)),
        normalize_market_price(getattr(ticker, "prevClose", None)),
    )


def compute_unrealized_pnl_percent(position_row):
    if not isinstance(position_row, dict):
        return None

    direct_value = safe_number(position_row.get("unrealizedPnLPercent"))
    if direct_value is not None:
        return direct_value

    unrealized_pnl = safe_number(position_row.get("unrealizedPnL"))
    qty = safe_number(position_row.get("position"))
    avg_cost = safe_number(position_row.get("avgCost"))
    if unrealized_pnl is None or qty is None or avg_cost is None:
        return None

    cost_basis = abs(avg_cost * qty)
    if cost_basis == 0:
        return None

    return (unrealized_pnl / cost_basis) * 100


def compute_cost_basis(position_row):
    if not isinstance(position_row, dict):
        return None
    qty = safe_number(position_row.get("position"))
    avg_cost = safe_number(position_row.get("avgCost"))
    if qty is None or avg_cost is None:
        return None
    return abs(qty * avg_cost)


def normalize_symbol(value):
    if not isinstance(value, str):
        return None
    symbol = value.strip().upper()
    return symbol if symbol else None


def parse_temperature(raw_value):
    try:
        value = float(raw_value)
    except (TypeError, ValueError):
        return 0.1
    if not math.isfinite(value):
        return 0.1
    return max(0.0, min(2.0, value))


def normalize_reasoning_effort(raw_value):
    allowed = {"low", "medium", "high"}
    return raw_value if raw_value in allowed else "medium"


def model_supports_temperature(model_name):
    if not isinstance(model_name, str):
        return True
    normalized = model_name.strip().lower()
    return not normalized.startswith("gpt-5")


def get_latest_price_for_symbol(symbol):
    prices, warnings = fetch_ib_prices([symbol])
    price = prices.get(symbol)
    warning = warnings.get(symbol)
    if price is None:
        logger.info("Price anchor unavailable for %s (%s)", symbol, warning or "unknown reason")
    return price


def get_db_connection():
    conn = db_monitoring.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _is_probably_sqlite_file(path):
    try:
        with open(path, "rb") as handle:
            header = handle.read(16)
        return header == b"SQLite format 3\x00"
    except OSError:
        return False


def _validate_backup_db_file(path):
    if not _is_probably_sqlite_file(path):
        raise ValueError("Uploaded file is not a valid SQLite database file")

    conn = sqlite3.connect(path)
    try:
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        missing_tables = [name for name in BACKUP_REQUIRED_TABLES if name not in tables]
        if missing_tables:
            raise ValueError(f"Backup is missing required table(s): {', '.join(missing_tables)}")

        integrity_row = conn.execute("PRAGMA integrity_check").fetchone()
        integrity_result = integrity_row[0] if integrity_row else ""
        if str(integrity_result).lower() != "ok":
            raise ValueError("SQLite integrity_check failed for uploaded backup")

        current_schema_version = conn.execute("PRAGMA user_version").fetchone()[0]
        if current_schema_version < 0:
            raise ValueError("Invalid SQLite schema version in uploaded backup")
    finally:
        conn.close()


def _create_db_backup_snapshot(source_path, destination_path):
    source_conn = sqlite3.connect(source_path)
    destination_conn = sqlite3.connect(destination_path)
    try:
        source_conn.backup(destination_conn)
    finally:
        destination_conn.close()
        source_conn.close()


def _build_backup_manifest(includes_env):
    schema_version = 0
    conn = None
    try:
        conn = get_db_connection()
        row = conn.execute("PRAGMA user_version").fetchone()
        schema_version = int(row[0]) if row else 0
    except Exception:
        schema_version = 0
    finally:
        if conn:
            conn.close()
    return {
        "app_name": "BakingMoney",
        "exported_at": utc_now_iso(),
        "schema_version": schema_version,
        "includes_env": bool(includes_env),
    }


def get_default_prompt_template(key):
    if key not in PROMPT_TEMPLATE_CONFIG:
        raise ValueError(f"Unknown prompt template key: {key}")
    return PROMPT_TEMPLATE_CONFIG[key]["default"]


def validate_prompt_template(key, template):
    if key not in PROMPT_TEMPLATE_CONFIG:
        raise ValueError(f"Unknown prompt template key: {key}")
    if not isinstance(template, str) or not template.strip():
        raise ValueError("Prompt template cannot be empty")

    required_vars = PROMPT_TEMPLATE_CONFIG[key]["required_vars"]
    missing = [var for var in required_vars if var not in template]
    if missing:
        raise ValueError(f"Prompt template is missing required variable(s): {', '.join(missing)}")


def get_prompt_template(conn, key):
    row = conn.execute(
        "SELECT value FROM app_settings WHERE key = ?",
        (key,),
    ).fetchone()

    if row and row["value"]:
        try:
            validate_prompt_template(key, row["value"])
            logger.info("Using custom prompt template key=%s", key)
            return row["value"], "custom"
        except ValueError as exc:
            logger.warning("Invalid custom prompt template key=%s, falling back to default (%s)", key, exc)

    logger.info("Using default prompt template key=%s", key)
    return get_default_prompt_template(key), "default"


def get_all_prompt_templates(conn, purpose="prompt_configuration_ui"):
    return get_prompt_templates_for_keys(conn, PROMPT_TEMPLATE_CONFIG.keys(), purpose=purpose)


def get_prompt_templates_for_keys(conn, keys, purpose="custom"):
    templates = {}
    sources = {}
    resolved_keys = tuple(keys)
    logger.info("Resolving prompt templates purpose=%s keys=%s", purpose, ",".join(resolved_keys))
    for key in resolved_keys:
        template, source = get_prompt_template(conn, key)
        templates[key] = template
        sources[key] = source
    return templates, sources


def _get_setting_value(conn, key):
    row = conn.execute("SELECT value FROM app_settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else None


def get_bool_setting(conn, key, default):
    raw = _get_setting_value(conn, key)
    if raw is None:
        return default
    return str(raw).strip().lower() in {"1", "true", "yes", "on"}


def get_int_setting(conn, key, default, minimum=1, maximum=10):
    raw = _get_setting_value(conn, key)
    if raw is None:
        return default
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return default
    return max(minimum, min(maximum, value))


def get_float_setting(conn, key, default, minimum=1.0, maximum=30.0):
    raw = _get_setting_value(conn, key)
    if raw is None:
        return default
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(value):
        return default
    return max(minimum, min(maximum, value))


def get_scenario_generation_config(conn):
    return {
        "scenario_multi_pass_enabled": get_bool_setting(
            conn,
            ANALYSIS_SETTING_SCENARIO_MULTI_PASS_ENABLED,
            DEFAULT_SCENARIO_MULTI_PASS_ENABLED,
        ),
        "scenario_pass_count": get_int_setting(
            conn,
            ANALYSIS_SETTING_SCENARIO_PASS_COUNT,
            DEFAULT_SCENARIO_PASS_COUNT,
            minimum=1,
            maximum=8,
        ),
        "scenario_outlier_filter_enabled": get_bool_setting(
            conn,
            ANALYSIS_SETTING_SCENARIO_OUTLIER_FILTER_ENABLED,
            DEFAULT_SCENARIO_OUTLIER_FILTER_ENABLED,
        ),
    }


def save_scenario_generation_config(conn, settings):
    known = {
        ANALYSIS_SETTING_SCENARIO_MULTI_PASS_ENABLED,
        ANALYSIS_SETTING_SCENARIO_PASS_COUNT,
        ANALYSIS_SETTING_SCENARIO_OUTLIER_FILTER_ENABLED,
    }
    normalized = {}
    for key, value in settings.items():
        if key not in known:
            raise ValueError(f"Unknown scenario setting: {key}")
        if key == ANALYSIS_SETTING_SCENARIO_PASS_COUNT:
            try:
                value = int(value)
            except (TypeError, ValueError):
                raise ValueError("scenario_pass_count must be an integer")
            if value < 1 or value > 10:
                raise ValueError("scenario_pass_count must be between 1 and 10")
        elif key in {ANALYSIS_SETTING_SCENARIO_MULTI_PASS_ENABLED, ANALYSIS_SETTING_SCENARIO_OUTLIER_FILTER_ENABLED}:
            value = bool(value)
        normalized[key] = value

    for key, value in normalized.items():
        conn.execute(
            """
            INSERT INTO app_settings (key, value, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET
              value = excluded.value,
              updated_at = excluded.updated_at
            """,
            (key, str(value), utc_now_iso()),
        )
    conn.commit()


def reset_scenario_generation_config(conn):
    for key in (
        ANALYSIS_SETTING_SCENARIO_MULTI_PASS_ENABLED,
        ANALYSIS_SETTING_SCENARIO_PASS_COUNT,
        ANALYSIS_SETTING_SCENARIO_OUTLIER_FILTER_ENABLED,
    ):
        conn.execute("DELETE FROM app_settings WHERE key = ?", (key,))
    conn.commit()


def _coerce_score(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(number):
        return 0.0
    return number


def _score_or_none(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    return number


def _confidence_pair_or_fallback(primary_bullish, primary_bearish, fallback_bullish, fallback_bearish):
    bullish = _score_or_none(primary_bullish)
    bearish = _score_or_none(primary_bearish)
    if bullish is not None and bearish is not None:
        return bullish, bearish, bullish - bearish

    fallback_bullish_value = _score_or_none(fallback_bullish)
    fallback_bearish_value = _score_or_none(fallback_bearish)
    if fallback_bullish_value is None:
        fallback_bullish_value = 0.0
    if fallback_bearish_value is None:
        fallback_bearish_value = 0.0
    return fallback_bullish_value, fallback_bearish_value, fallback_bullish_value - fallback_bearish_value


def calculate_rating(upside, bullish_confidence, bearish_confidence, rating_settings, confidence_context=None):
    confidence_context = confidence_context or {}
    upside_value = _coerce_score(upside)

    combined_bullish_value = _coerce_score(bullish_confidence)
    combined_bearish_value = _coerce_score(bearish_confidence)
    combined_confidence_diff = combined_bullish_value - combined_bearish_value

    core_bullish_value, core_bearish_value, core_confidence_diff = _confidence_pair_or_fallback(
        confidence_context.get("core_bullish_confidence"),
        confidence_context.get("core_bearish_confidence"),
        bullish_confidence,
        bearish_confidence,
    )
    potential_bullish_value = _score_or_none(confidence_context.get("potential_bullish_confidence"))
    potential_bearish_value = _score_or_none(confidence_context.get("potential_bearish_confidence"))
    bullish_potential_driver_count = confidence_context.get("bullish_potential_driver_count")
    potential_confidence_diff = None
    if potential_bullish_value is not None and potential_bearish_value is not None:
        potential_confidence_diff = potential_bullish_value - potential_bearish_value

    if (
        upside_value >= rating_settings[RATING_SETTING_STRONG_BUY_MIN_UPSIDE]
        and core_confidence_diff >= rating_settings[RATING_SETTING_STRONG_BUY_MIN_DIFF]
        and core_bullish_value >= rating_settings[RATING_SETTING_STRONG_BUY_MIN_BULLISH_CONFIDENCE]
    ):
        return "Strong Buy", combined_confidence_diff

    if (
        upside_value >= rating_settings[RATING_SETTING_BUY_MIN_UPSIDE]
        and core_confidence_diff >= rating_settings[RATING_SETTING_BUY_MIN_DIFF]
        and core_bullish_value >= rating_settings[RATING_SETTING_BUY_MIN_BULLISH_CONFIDENCE]
    ):
        return "Buy", combined_confidence_diff

    if (
        upside_value <= rating_settings[RATING_SETTING_STRONG_SELL_MAX_UPSIDE]
        and core_confidence_diff <= rating_settings[RATING_SETTING_STRONG_SELL_MAX_DIFF]
        and core_bearish_value >= rating_settings[RATING_SETTING_STRONG_SELL_MIN_BEARISH_CONFIDENCE]
    ):
        return "Strong Sell", combined_confidence_diff

    if (
        upside_value <= rating_settings[RATING_SETTING_SELL_MAX_UPSIDE]
        and core_confidence_diff <= rating_settings[RATING_SETTING_SELL_MAX_DIFF]
        and core_bearish_value >= rating_settings[RATING_SETTING_SELL_MIN_BEARISH_CONFIDENCE]
    ):
        return "Sell", combined_confidence_diff

    speculative_core_path = (
        core_confidence_diff >= rating_settings[RATING_SETTING_SPECULATIVE_BUY_MIN_DIFF]
        and core_bullish_value >= rating_settings[RATING_SETTING_SPECULATIVE_BUY_MIN_BULLISH_CONFIDENCE]
    )
    speculative_potential_path = (
        potential_confidence_diff is not None
        and potential_bullish_value is not None
        and potential_confidence_diff >= rating_settings[RATING_SETTING_SPECULATIVE_BUY_MIN_DIFF]
        and potential_bullish_value >= rating_settings[RATING_SETTING_SPECULATIVE_BUY_MIN_BULLISH_CONFIDENCE]
    )
    if (
        upside_value >= rating_settings[RATING_SETTING_SPECULATIVE_BUY_MIN_UPSIDE]
        and core_confidence_diff >= rating_settings[RATING_SETTING_SPECULATIVE_BUY_MIN_CORE_DIFF_FLOOR]
        and (speculative_core_path or speculative_potential_path)
        and potential_bullish_value is not None
        and potential_bullish_value >= rating_settings[RATING_SETTING_SPECULATIVE_BUY_MIN_POTENTIAL_BULLISH_CONFIDENCE]
        and bullish_potential_driver_count is not None
        and bullish_potential_driver_count >= rating_settings[RATING_SETTING_SPECULATIVE_BUY_MIN_BULLISH_POTENTIAL_DRIVERS]
    ):
        return "Speculative Buy", combined_confidence_diff

    # Phase 4: the low-conviction guardrail intentionally remains after the
    # Speculative Buy check so it cannot short-circuit valid speculative cases.
    max_confidence = max(core_bullish_value, core_bearish_value, combined_bullish_value, combined_bearish_value)
    if max_confidence < rating_settings[RATING_SETTING_MIN_CONVICTION_HOLD_THRESHOLD]:
        return "Hold", combined_confidence_diff

    return "Hold", combined_confidence_diff


def get_rating_settings(conn):
    settings = {}
    for key, default in DEFAULT_RATING_SETTINGS.items():
        settings[key] = get_float_setting(conn, key, default, minimum=-10000.0, maximum=10000.0)

    for confidence_key in (
        RATING_SETTING_MIN_CONVICTION_HOLD_THRESHOLD,
        RATING_SETTING_STRONG_BUY_MIN_BULLISH_CONFIDENCE,
        RATING_SETTING_BUY_MIN_BULLISH_CONFIDENCE,
        RATING_SETTING_SPECULATIVE_BUY_MIN_BULLISH_CONFIDENCE,
        RATING_SETTING_SPECULATIVE_BUY_MIN_POTENTIAL_BULLISH_CONFIDENCE,
        RATING_SETTING_STRONG_SELL_MIN_BEARISH_CONFIDENCE,
        RATING_SETTING_SELL_MIN_BEARISH_CONFIDENCE,
    ):
        settings[confidence_key] = max(0.0, min(10.0, settings[confidence_key]))

    return settings


def get_rating_settings_v2(conn):
    rows = conn.execute("SELECT key, value FROM app_settings WHERE key LIKE 'rating_v2.%'").fetchall()
    stored = {row['key'][len('rating_v2.'):]: float(row['value']) for row in rows}
    return validate_rating_settings_v2(stored)


def get_linear_settings_v2(conn):
    rows = conn.execute("SELECT key, value FROM app_settings WHERE key LIKE 'linear_v2.%'").fetchall()
    stored = {row['key'][len('linear_v2.'):]: float(row['value']) for row in rows}
    return validate_linear_settings_v2(stored)


def normalize_probabilities(probabilities_by_name):
    required = ["Bear", "Base", "Bull"]
    values = {name: max(0.0, float(probabilities_by_name.get(name, 0.0))) for name in required}
    total = sum(values.values())
    if total <= 0:
        return {"Bear": 20.0, "Base": 60.0, "Bull": 20.0}

    normalized = {name: (values[name] / total) * 100.0 for name in required}
    rounded = {name: round(value, 2) for name, value in normalized.items()}
    delta = round(100.0 - sum(rounded.values()), 2)
    if abs(delta) > 1e-9:
        target = max(rounded.keys(), key=lambda k: rounded[k])
        rounded[target] = round(rounded[target] + delta, 2)
    return rounded


def scenario_probabilities_from_scenarios(scenarios):
    mapping = {}
    for item in scenarios or []:
        name = item.get("scenario_name") or item.get("name")
        if name in {"Bear", "Base", "Bull"}:
            mapping[name] = float(item.get("probability", 0.0)) * 100.0
    return normalize_probabilities(mapping)


def _safe_probability_number(value, default=0.0):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if math.isfinite(number) else default


def _key_variable_type_for_probability(item):
    return item.get("variable_type") or item.get("type")


def calculate_effective_potential_driver_probability_weight(
    key_variables,
    max_weight=POTENTIAL_DRIVER_BACKEND_PROBABILITY_MAX_WEIGHT,
    confidence_floor=POTENTIAL_DRIVER_BACKEND_PROBABILITY_CONFIDENCE_FLOOR,
):
    potential_confidences = []
    potential_importances = []
    for item in key_variables or []:
        if safe_driver_category(item.get("driver_category")) != "Potential Driver":
            continue
        potential_confidences.append(_safe_probability_number(item.get("confidence")))
        potential_importances.append(_safe_probability_number(item.get("importance")))

    if not potential_confidences:
        return {
            "effective_potential_driver_probability_weight": 0.0,
            "median_potential_confidence": None,
            "median_potential_importance": None,
        }

    median_confidence = statistics.median(potential_confidences)
    median_importance = statistics.median(potential_importances)
    if median_confidence < confidence_floor:
        effective_weight = 0.0
    else:
        effective_weight = float(max_weight) * (median_confidence / 10.0) * (median_importance / 10.0)
    effective_weight = max(0.0, min(float(max_weight), effective_weight))
    return {
        "effective_potential_driver_probability_weight": effective_weight,
        "median_potential_confidence": median_confidence,
        "median_potential_importance": median_importance,
    }


def compute_backend_probability_details(key_variables, base_max, base_min):
    weight_meta = calculate_effective_potential_driver_probability_weight(key_variables)
    potential_weight = weight_meta["effective_potential_driver_probability_weight"]
    core_bull_score = 0.0
    core_bear_score = 0.0
    potential_bull_raw_score = 0.0
    potential_bear_raw_score = 0.0

    for item in key_variables or []:
        confidence = _safe_probability_number(item.get("confidence"))
        importance = _safe_probability_number(item.get("importance"))
        score = confidence * importance
        variable_type = _key_variable_type_for_probability(item)
        category = safe_driver_category(item.get("driver_category"))
        if category == "Potential Driver":
            if variable_type == "Bullish":
                potential_bull_raw_score += score
            elif variable_type == "Bearish":
                potential_bear_raw_score += score
        elif variable_type == "Bullish":
            core_bull_score += score * CORE_DRIVER_BACKEND_PROBABILITY_WEIGHT
        elif variable_type == "Bearish":
            core_bear_score += score * CORE_DRIVER_BACKEND_PROBABILITY_WEIGHT

    potential_bull_weighted_score = potential_bull_raw_score * potential_weight
    potential_bear_weighted_score = potential_bear_raw_score * potential_weight
    bull_score = core_bull_score + potential_bull_weighted_score
    bear_score = core_bear_score + potential_bear_weighted_score

    total = bull_score + bear_score
    if total <= 0:
        probabilities = {"Bear": 20.0, "Base": 60.0, "Bull": 20.0}
    else:
        bull_share = bull_score / total
        bear_share = bear_score / total
        imbalance = abs(bull_share - bear_share)
        base = float(base_max) - imbalance * (float(base_max) - float(base_min))
        base = max(0.0, min(100.0, base))
        remaining = max(0.0, 100.0 - base)
        bull = remaining * bull_share
        bear = remaining * bear_share
        probabilities = normalize_probabilities({"Bear": bear, "Base": base, "Bull": bull})

    return {
        "probabilities": probabilities,
        "meta": {
            **weight_meta,
            "core_driver_backend_probability_weight": CORE_DRIVER_BACKEND_PROBABILITY_WEIGHT,
            "potential_driver_backend_probability_max_weight": POTENTIAL_DRIVER_BACKEND_PROBABILITY_MAX_WEIGHT,
            "potential_driver_backend_probability_confidence_floor": POTENTIAL_DRIVER_BACKEND_PROBABILITY_CONFIDENCE_FLOOR,
            "core_bull_score": core_bull_score,
            "core_bear_score": core_bear_score,
            "potential_bull_raw_score": potential_bull_raw_score,
            "potential_bear_raw_score": potential_bear_raw_score,
            "potential_bull_weighted_score": potential_bull_weighted_score,
            "potential_bear_weighted_score": potential_bear_weighted_score,
            "bull_score": bull_score,
            "bear_score": bear_score,
        },
    }


def compute_backend_probabilities(key_variables, base_max, base_min):
    return compute_backend_probability_details(key_variables, base_max, base_min)["probabilities"]


def blend_probabilities(ai_probs, backend_probs, ai_weight, backend_weight):
    ai_w = max(0.0, float(ai_weight))
    backend_w = max(0.0, float(backend_weight))
    total_w = ai_w + backend_w
    if total_w <= 0:
        ai_w = 0.70
        backend_w = 0.30
        total_w = 1.0
    ai_w /= total_w
    backend_w /= total_w

    blended = {}
    for name in ["Bear", "Base", "Bull"]:
        blended[name] = ai_w * float(ai_probs.get(name, 0.0)) + backend_w * float(backend_probs.get(name, 0.0))
    return normalize_probabilities(blended)


def get_scenario_probability_settings(conn):
    mode = str(_get_setting_value(conn, SCENARIO_PROBABILITY_SETTING_SOURCE_MODE) or DEFAULT_SCENARIO_PROBABILITY_SETTINGS[SCENARIO_PROBABILITY_SETTING_SOURCE_MODE]).strip().lower()
    if mode not in {"ai", "backend", "hybrid"}:
        mode = "hybrid"

    return {
        "probability_source_mode": mode,
        "hybrid_ai_weight": get_float_setting(conn, SCENARIO_PROBABILITY_SETTING_HYBRID_AI_WEIGHT, DEFAULT_SCENARIO_PROBABILITY_SETTINGS[SCENARIO_PROBABILITY_SETTING_HYBRID_AI_WEIGHT], minimum=0.0, maximum=100.0),
        "hybrid_backend_weight": get_float_setting(conn, SCENARIO_PROBABILITY_SETTING_HYBRID_BACKEND_WEIGHT, DEFAULT_SCENARIO_PROBABILITY_SETTINGS[SCENARIO_PROBABILITY_SETTING_HYBRID_BACKEND_WEIGHT], minimum=0.0, maximum=100.0),
        "backend_base_max_probability": get_float_setting(conn, SCENARIO_PROBABILITY_SETTING_BACKEND_BASE_MAX, DEFAULT_SCENARIO_PROBABILITY_SETTINGS[SCENARIO_PROBABILITY_SETTING_BACKEND_BASE_MAX], minimum=0.0, maximum=100.0),
        "backend_base_min_probability": get_float_setting(conn, SCENARIO_PROBABILITY_SETTING_BACKEND_BASE_MIN, DEFAULT_SCENARIO_PROBABILITY_SETTINGS[SCENARIO_PROBABILITY_SETTING_BACKEND_BASE_MIN], minimum=0.0, maximum=100.0),
    }


def get_action_plan_numeric_setting(conn, key, default):
    raw = _get_setting_value(conn, key)
    if raw is None:
        return float(default)
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return float(default)
    if not math.isfinite(value):
        return float(default)
    return value


def get_action_plan_settings(conn):
    settings = {}
    for key, default in ACTION_PLAN_DEFAULT_SETTINGS.items():
        if key in ACTION_PLAN_BOOL_SETTINGS:
            settings[key] = get_bool_setting(conn, key, bool(default))
        elif key in ACTION_PLAN_TEXT_SETTINGS:
            raw = _get_setting_value(conn, key)
            settings[key] = str(raw if raw is not None else default)
        else:
            settings[key] = get_action_plan_numeric_setting(conn, key, float(default))
    legacy_tolerance = safe_number(_get_setting_value(conn, "linear_target_band_tolerance_pct"))
    if legacy_tolerance is not None:
        if _get_setting_value(conn, "linear_add_band_tolerance_pct") is None:
            settings["linear_add_band_tolerance_pct"] = legacy_tolerance
        if _get_setting_value(conn, "linear_trim_band_tolerance_pct") is None:
            settings["linear_trim_band_tolerance_pct"] = max(legacy_tolerance, ACTION_PLAN_DEFAULT_SETTINGS["linear_trim_band_tolerance_pct"])

    min_key = "linear_high_bearish_confidence_min_threshold"
    max_key = "linear_high_bearish_confidence_max_threshold"
    legacy_key = "linear_high_bearish_confidence_threshold"
    raw_min = _get_setting_value(conn, min_key)
    raw_max = _get_setting_value(conn, max_key)
    raw_legacy = _get_setting_value(conn, legacy_key)

    def finite_setting_value(raw):
        try:
            value = float(raw)
        except (TypeError, ValueError):
            return None
        return value if math.isfinite(value) else None

    legacy_value = finite_setting_value(raw_legacy)
    if raw_legacy is not None and legacy_value is None:
        logger.warning("Invalid legacy %s setting; using progressive bearish-cap defaults", legacy_key)
    if raw_min is not None and finite_setting_value(raw_min) is None:
        logger.warning("Invalid %s setting; using the safe default", min_key)
    if raw_max is not None and finite_setting_value(raw_max) is None:
        logger.warning("Invalid %s setting; using the safe default", max_key)
    if raw_min is None and legacy_value is not None:
        settings[min_key] = legacy_value
    if raw_max is None and legacy_value is not None:
        settings[max_key] = legacy_value
    if settings[min_key] > settings[max_key]:
        logger.warning(
            "Invalid progressive bearish-cap thresholds (%s > %s); using defaults",
            settings[min_key],
            settings[max_key],
        )
        settings[min_key] = ACTION_PLAN_DEFAULT_SETTINGS[min_key]
        settings[max_key] = ACTION_PLAN_DEFAULT_SETTINGS[max_key]
    return settings


def validate_action_plan_settings(settings):
    if not isinstance(settings, dict):
        raise ValueError("action_plan_settings must be an object")
    effective = {**ACTION_PLAN_DEFAULT_SETTINGS, **settings}
    legacy_bearish_key = "linear_high_bearish_confidence_threshold"
    min_bearish_key = "linear_high_bearish_confidence_min_threshold"
    max_bearish_key = "linear_high_bearish_confidence_max_threshold"
    legacy_bearish_compatibility = (
        min_bearish_key not in settings
        and max_bearish_key not in settings
        and legacy_bearish_key in settings
    )
    if legacy_bearish_compatibility:
        effective[min_bearish_key] = settings[legacy_bearish_key]
        effective[max_bearish_key] = settings[legacy_bearish_key]
    if "linear_add_band_tolerance_pct" not in settings:
        legacy_tolerance = safe_number(settings.get("linear_target_band_tolerance_pct"))
        if legacy_tolerance is not None:
            effective["linear_add_band_tolerance_pct"] = legacy_tolerance
    if "linear_trim_band_tolerance_pct" not in settings:
        legacy_tolerance = safe_number(settings.get("linear_target_band_tolerance_pct"))
        if legacy_tolerance is not None:
            effective["linear_trim_band_tolerance_pct"] = max(legacy_tolerance, ACTION_PLAN_DEFAULT_SETTINGS["linear_trim_band_tolerance_pct"])
    if "linear_rating_bonus_enabled" in settings and not isinstance(settings.get("linear_rating_bonus_enabled"), bool):
        raise ValueError("linear_rating_bonus_enabled must be boolean")
    if "linear_block_buy_actions_for_hold_rating" in settings and not isinstance(settings.get("linear_block_buy_actions_for_hold_rating"), bool):
        raise ValueError("linear_block_buy_actions_for_hold_rating must be boolean")
    if "linear_high_extension_guardrail_enabled" in settings and not isinstance(settings.get("linear_high_extension_guardrail_enabled"), bool):
        raise ValueError("linear_high_extension_guardrail_enabled must be boolean")
    for key, default in ACTION_PLAN_DEFAULT_SETTINGS.items():
        if key in ACTION_PLAN_BOOL_SETTINGS or key in ACTION_PLAN_TEXT_SETTINGS:
            if key in ACTION_PLAN_TEXT_SETTINGS:
                raw_symbols = str(effective.get(key, "") or "")
                normalized_symbols = list(dict.fromkeys(normalize_symbol(part) for part in raw_symbols.split(",") if normalize_symbol(part)))
                effective[key] = ",".join(normalized_symbols)
            continue
        try:
            value = float(effective[key])
        except (TypeError, ValueError):
            raise ValueError(f"{key} must be numeric")
        if not math.isfinite(value):
            raise ValueError(f"{key} must be finite")
        if value < 0 and key not in {"action_core_diff_zero_score", "action_core_diff_full_score", "action_trim_remaining_upside_threshold", "action_sell_remaining_upside_threshold", "linear_reserve_benchmark_yield_pct", "linear_min_equity_excess_cagr_pct", "linear_full_attractiveness_equity_excess_cagr_pct", "linear_min_core_net", "linear_min_potential_net", "linear_low_core_net_threshold", "core_confidence_penalty_threshold", "potential_confidence_penalty_threshold", "linear_strong_buy_rating_bonus", "linear_buy_rating_bonus", "linear_frontier_optionality_max_boost_pct", "linear_score_allocation_power", "linear_add_band_tolerance_pct", "linear_trim_band_tolerance_pct"}:
            raise ValueError(f"{key} cannot be negative")
        effective[key] = value

    for min_key, full_key in (
        ("linear_min_equity_excess_cagr_pct", "linear_full_attractiveness_equity_excess_cagr_pct"),
        ("linear_min_expected_cagr", "linear_full_expected_cagr"),
        ("linear_min_upside", "linear_full_upside"),
        ("linear_min_core_net", "linear_full_core_net"),
        ("linear_min_potential_net", "linear_full_potential_net"),
    ):
        if effective[full_key] <= effective[min_key]:
            raise ValueError(f"{full_key} must be greater than {min_key}")
    if effective["action_min_cash_unallocated_target"] < 0.0 or effective["action_min_cash_unallocated_target"] > 100.0:
        raise ValueError("action_min_cash_unallocated_target must be between 0 and 100")
    for key in ("core_confidence_penalty", "upside_penalty", "potential_confidence_penalty", "hold_rating_penalty", "speculative_buy_rating_penalty", "linear_strong_buy_rating_bonus", "linear_buy_rating_bonus"):
        if effective[key] < 0 or effective[key] > 1:
            raise ValueError(f"{key} must be between 0 and 1")
    if effective["linear_frontier_optionality_max_boost_pct"] < 0.0 or effective["linear_frontier_optionality_max_boost_pct"] > 20.0:
        raise ValueError("linear_frontier_optionality_max_boost_pct must be between 0 and 20")

    linear_weight_total = sum(effective[key] for key in (
        "linear_expected_cagr_weight",
        "linear_upside_weight",
        "linear_core_confidence_weight",
        "linear_potential_confidence_weight",
        "linear_confidence_quality_weight",
    ))
    if linear_weight_total <= 0:
        raise ValueError("Linear Allocation weights must total more than 0")
    for key in (
        "linear_allocated_target_total_pct",
        "linear_max_reserve_pct",
        "linear_max_single_stock_pct",
        "linear_target_band_tolerance_pct",
        "linear_add_band_tolerance_pct",
        "linear_trim_band_tolerance_pct",
        "linear_negative_core_net_cap_pct",
        "linear_low_core_net_cap_pct",
        "linear_high_bearish_confidence_cap_pct",
    ):
        if effective[key] < 0.0 or effective[key] > 100.0:
            raise ValueError(f"{key} must be between 0 and 100")
    if effective["linear_release_date_warning_days"] < 0 or effective["linear_release_date_warning_days"] > 365 or not effective["linear_release_date_warning_days"].is_integer():
        raise ValueError("linear_release_date_warning_days must be a whole number between 0 and 365")
    if effective["action_min_cash_unallocated_target"] > effective["linear_max_reserve_pct"]:
        raise ValueError("linear_max_reserve_pct must be greater than or equal to action_min_cash_unallocated_target")
    if effective["linear_score_allocation_power"] < 0.5 or effective["linear_score_allocation_power"] > 5.0:
        raise ValueError("linear_score_allocation_power must be between 0.5 and 5.0")
    for threshold_key in (min_bearish_key, max_bearish_key):
        if effective[threshold_key] < 0.0 or effective[threshold_key] > 10.0:
            raise ValueError(f"{threshold_key} must be between 0 and 10")
    if effective[min_bearish_key] > effective[max_bearish_key] or (
        effective[min_bearish_key] == effective[max_bearish_key]
        and not legacy_bearish_compatibility
    ):
        raise ValueError(
            "linear_high_bearish_confidence_max_threshold must be greater than "
            "linear_high_bearish_confidence_min_threshold"
        )
    if effective["linear_high_extension_risk_threshold"] < 0.0 or effective["linear_high_extension_risk_threshold"] > 5.0:
        raise ValueError("linear_high_extension_risk_threshold must be between 0 and 5")
    if effective["action_upside_full_score"] <= effective["action_upside_zero_score"]:
        raise ValueError("action_upside_full_score must be greater than action_upside_zero_score")
    if effective["action_core_diff_full_score"] <= effective["action_core_diff_zero_score"]:
        raise ValueError("action_core_diff_full_score must be greater than action_core_diff_zero_score")
    if effective["action_core_bearish_penalty_full"] <= effective["action_core_bearish_penalty_start"]:
        raise ValueError("action_core_bearish_penalty_full must be greater than action_core_bearish_penalty_start")
    if effective["action_potential_diff_full_score"] <= effective["action_potential_diff_minimum"]:
        raise ValueError("action_potential_diff_full_score must be greater than action_potential_diff_minimum")
    allocation_weight_total = sum(effective[key] for key in (
        "action_allocation_upside_weight",
        "action_allocation_core_weight",
        "action_allocation_potential_weight",
    ))
    if allocation_weight_total <= 0:
        raise ValueError("Allocation weights must total more than 0")
    if effective["action_allocation_risk_penalty_strength"] > 1.0:
        raise ValueError("action_allocation_risk_penalty_strength must be between 0 and 1")
    for key in (
        "action_starter_buy_base_required_upside",
        "action_add_base_required_upside",
        "action_strong_add_base_required_upside",
        "action_hold_extra_add_required_upside",
    ):
        if effective[key] > 2.0:
            raise ValueError(f"{key} must be between 0 and 2")
    for key in ("action_trim_remaining_upside_threshold", "action_sell_remaining_upside_threshold"):
        if effective[key] < -1.0 or effective[key] > 2.0:
            raise ValueError(f"{key} must be between -1 and 2")
    for key in (
        "action_underweight_discount_max",
        "action_quality_discount_max",
        "action_overweight_penalty_max",
        "action_low_quality_penalty_max",
        "action_strong_trim_gap_threshold",
    ):
        if effective[key] > 1.0:
            raise ValueError(f"{key} must be between 0 and 1")
    for key in (
        "action_momentum_add_max_raise",
        "action_momentum_add_max_lower",
        "action_extension_add_max_lower",
        "action_momentum_trim_max_raise",
        "action_momentum_trim_max_lower",
        "action_extension_trim_max_lower",
    ):
        if effective[key] < 0.0 or effective[key] > 1.0:
            raise ValueError(f"{key} must be between 0 and 1")
    if effective["action_min_trigger_multiplier"] <= 0.0 or effective["action_min_trigger_multiplier"] > 1.0:
        raise ValueError("action_min_trigger_multiplier must be > 0 and <= 1")
    if effective["action_max_trigger_multiplier"] < 1.0 or effective["action_max_trigger_multiplier"] > 2.0:
        raise ValueError("action_max_trigger_multiplier must be >= 1 and <= 2")
    if effective["action_max_trigger_multiplier"] <= effective["action_min_trigger_multiplier"]:
        raise ValueError("action_max_trigger_multiplier must be greater than action_min_trigger_multiplier")
    if effective["action_trigger_max_required_upside"] <= effective["action_trigger_min_required_upside"]:
        raise ValueError("action_trigger_max_required_upside must be greater than action_trigger_min_required_upside")
    if effective["action_target_band_lower_multiplier"] >= 1.0:
        raise ValueError("action_target_band_lower_multiplier must be >= 0 and < 1")
    if effective["action_target_band_upper_multiplier"] <= 1.0:
        raise ValueError("action_target_band_upper_multiplier must be greater than 1")
    for key in (
        "action_band_lower_multiplier",
        "action_band_upper_multiplier",
        "action_target_band_lower_multiplier",
        "action_target_band_upper_multiplier",
        "action_speculative_band_lower_multiplier",
        "action_speculative_band_upper_multiplier",
        "action_strong_add_below_target_multiplier",
        "action_strong_trim_above_target_multiplier",
    ):
        if effective[key] <= 0:
            raise ValueError(f"{key} must be greater than 0")
    if effective.get("action_use_dynamic_bucket_sizing", True):
        if effective["action_min_cash_unallocated_target"] > 50.0:
            raise ValueError("action_min_cash_unallocated_target must be between 0 and 50")
        if effective["action_weighted_count_full_score"] <= effective["action_weighted_count_min_score"]:
            raise ValueError("action_weighted_count_full_score must be greater than action_weighted_count_min_score")
        if effective["action_weighted_count_min_score"] > 1.0 or effective["action_weighted_count_full_score"] > 1.0:
            raise ValueError("weighted count score thresholds must be between 0 and 1")
        if effective["action_weighted_count_max_contribution"] <= 0 or effective["action_weighted_count_max_contribution"] > 1.0:
            raise ValueError("action_weighted_count_max_contribution must be > 0 and <= 1")
        if effective["action_max_potential_score_contribution"] > 1.0:
            raise ValueError("action_max_potential_score_contribution must be between 0 and 1")
        bucket_sizing_weight_total = sum(effective[key] for key in (
            "action_bucket_sizing_upside_weight",
            "action_bucket_sizing_core_weight",
            "action_bucket_sizing_potential_weight",
        ))
        if bucket_sizing_weight_total <= 0:
            raise ValueError("Bucket sizing weights must total more than 0")
        if effective["action_bucket_sizing_risk_penalty_strength"] > 1.0:
            raise ValueError("action_bucket_sizing_risk_penalty_strength must be between 0 and 1")
        for bucket_key in ("strong_buy", "buy", "speculative_buy", "hold"):
            for suffix in ("weight_per_effective_stock", "max_effective_count"):
                if effective[f"action_{bucket_key}_{suffix}"] < 0:
                    raise ValueError(f"action_{bucket_key}_{suffix} must be >= 0")
            if effective[f"action_{bucket_key}_max_bucket_target"] > 100.0:
                raise ValueError(f"action_{bucket_key}_max_bucket_target must be between 0 and 100")
            if effective[f"action_{bucket_key}_compression_weight"] <= 0:
                raise ValueError(f"action_{bucket_key}_compression_weight must be > 0")
    else:
        bucket_total = sum(float(effective[key]) for key in ACTION_PLAN_BUCKET_KEYS.values()) + float(effective["action_bucket_cash_target"])
        if bucket_total > 100.0 + 1e-9:
            raise ValueError("Action Plan bucket targets cannot total more than 100%")
    return effective


def save_action_plan_settings(conn, settings, now=None):
    now = now or utc_now_iso()
    effective = validate_action_plan_settings(settings)
    for key in ACTION_PLAN_DEFAULT_SETTINGS:
        if key not in settings:
            continue
        value = effective[key]
        if key in ACTION_PLAN_BOOL_SETTINGS:
            stored = "1" if value else "0"
        else:
            stored = str(value)
        conn.execute(
            """
            INSERT INTO app_settings (key, value, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET
              value = excluded.value,
              updated_at = excluded.updated_at
            """,
            (key, stored, now),
        )


def choose_final_probabilities(ai_probs, backend_probs, settings):
    mode = settings.get("probability_source_mode", "hybrid")
    mode_used = mode

    if mode == "ai":
        if ai_probs:
            final_probs = normalize_probabilities(ai_probs)
        elif backend_probs:
            final_probs = normalize_probabilities(backend_probs)
            mode_used = "backend_fallback_from_ai"
        else:
            final_probs = {"Bear": 20.0, "Base": 60.0, "Bull": 20.0}
            mode_used = "default_fallback_from_ai"
    elif mode == "backend":
        final_probs = normalize_probabilities(backend_probs)
    else:
        final_probs = blend_probabilities(
            ai_probs or {"Bear": 20.0, "Base": 60.0, "Bull": 20.0},
            backend_probs or {"Bear": 20.0, "Base": 60.0, "Bull": 20.0},
            settings.get("hybrid_ai_weight", 0.70),
            settings.get("hybrid_backend_weight", 0.30),
        )

    return {
        "ai_scenario_probabilities": normalize_probabilities(ai_probs) if ai_probs else None,
        "backend_scenario_probabilities": normalize_probabilities(backend_probs) if backend_probs else None,
        "final_scenario_probabilities": final_probs,
        "probability_source_mode_used": mode_used,
    }


def apply_final_probabilities_to_scenarios(scenarios, final_probabilities):
    normalized = []
    for item in scenarios:
        name = item.get("scenario_name")
        updated = dict(item)
        if name in final_probabilities:
            updated["probability"] = float(final_probabilities[name]) / 100.0
        normalized.append(updated)
    return normalized


def get_general_configuration(conn):
    scenario = get_scenario_generation_config(conn)
    return {
        "ib_price_wait_seconds": get_float_setting(
            conn,
            ANALYSIS_SETTING_IB_PRICE_WAIT_SECONDS,
            DEFAULT_IB_PRICE_WAIT_SECONDS,
            minimum=1.0,
            maximum=30.0,
        ),
        "ib_delayed_price_extra_wait_seconds": get_float_setting(
            conn,
            ANALYSIS_SETTING_IB_DELAYED_PRICE_EXTRA_WAIT_SECONDS,
            DEFAULT_IB_DELAYED_PRICE_EXTRA_WAIT_SECONDS,
            minimum=0.0,
            maximum=30.0,
        ),
        "scenario_multi_pass_enabled": scenario["scenario_multi_pass_enabled"],
        "scenario_pass_count": scenario["scenario_pass_count"],
        "scenario_outlier_filter_enabled": scenario["scenario_outlier_filter_enabled"],
        "rating_settings": get_rating_settings(conn),
        "rating_settings_v2": get_rating_settings_v2(conn),
        "rating_model_version_v2": RATING_MODEL_V2,
        "rating_settings_v2_defaults": dict(DEFAULT_RATING_SETTINGS_V2),
        "linear_settings_v2": get_linear_settings_v2(conn),
        "linear_settings_v2_defaults": dict(DEFAULT_LINEAR_SETTINGS_V2),
        "linear_model_version_v2": LINEAR_MODEL_V2,
        "scenario_probability_settings": get_scenario_probability_settings(conn),
        "action_plan_settings": get_action_plan_settings(conn),
    }


def save_general_configuration(conn, settings):
    if not isinstance(settings, dict):
        raise ValueError("settings must be an object")

    # Validate v2 before any writes in this mixed configuration request. The
    # separate namespace leaves legacy ratings and allocation settings intact.
    v2_settings = None
    linear_v2_settings = None
    if 'linear_settings_v2' in settings:
        payload_linear = settings['linear_settings_v2']
        if not isinstance(payload_linear, dict):
            raise ValueError('linear_settings_v2 must be an object')
        linear_v2_settings = validate_linear_settings_v2({**get_linear_settings_v2(conn), **payload_linear})
    active_linear = linear_v2_settings or get_linear_settings_v2(conn)
    action_minimum = (settings.get('action_plan_settings') or {}).get(
        'action_min_cash_unallocated_target', get_action_plan_settings(conn)['action_min_cash_unallocated_target'])
    if not isinstance(action_minimum, (float, int)) or not math.isfinite(action_minimum) or not 0 <= action_minimum <= active_linear['max_reserve_pct']:
        raise ValueError('Minimum reserve must be between zero and the Linear v2 maximum reserve')
    if 'rating_settings_v2' in settings:
        payload_v2 = settings['rating_settings_v2']
        if not isinstance(payload_v2, dict):
            raise ValueError('rating_settings_v2 must be an object')
        v2_settings = validate_rating_settings_v2({**get_rating_settings_v2(conn), **payload_v2})

    now = utc_now_iso()
    if "ib_price_wait_seconds" in settings:
        try:
            wait_seconds = float(settings.get("ib_price_wait_seconds"))
        except (TypeError, ValueError):
            raise ValueError("ib_price_wait_seconds must be numeric")
        if not math.isfinite(wait_seconds):
            raise ValueError("ib_price_wait_seconds must be finite")
        if wait_seconds < 1 or wait_seconds > 30:
            raise ValueError("ib_price_wait_seconds must be between 1 and 30")
        conn.execute(
            """
            INSERT INTO app_settings (key, value, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET
              value = excluded.value,
              updated_at = excluded.updated_at
            """,
            (ANALYSIS_SETTING_IB_PRICE_WAIT_SECONDS, str(wait_seconds), now),
        )

    if "ib_delayed_price_extra_wait_seconds" in settings:
        try:
            delayed_wait_seconds = float(settings.get("ib_delayed_price_extra_wait_seconds"))
        except (TypeError, ValueError):
            raise ValueError("ib_delayed_price_extra_wait_seconds must be numeric")
        if not math.isfinite(delayed_wait_seconds):
            raise ValueError("ib_delayed_price_extra_wait_seconds must be finite")
        if delayed_wait_seconds < 0 or delayed_wait_seconds > 30:
            raise ValueError("ib_delayed_price_extra_wait_seconds must be between 0 and 30")
        conn.execute(
            """
            INSERT INTO app_settings (key, value, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET
              value = excluded.value,
              updated_at = excluded.updated_at
            """,
            (ANALYSIS_SETTING_IB_DELAYED_PRICE_EXTRA_WAIT_SECONDS, str(delayed_wait_seconds), now),
        )

    scenario_payload = {}
    if "scenario_multi_pass_enabled" in settings:
        scenario_payload[ANALYSIS_SETTING_SCENARIO_MULTI_PASS_ENABLED] = bool(settings["scenario_multi_pass_enabled"])
    if "scenario_pass_count" in settings:
        scenario_payload[ANALYSIS_SETTING_SCENARIO_PASS_COUNT] = int(settings["scenario_pass_count"])
    if "scenario_outlier_filter_enabled" in settings:
        scenario_payload[ANALYSIS_SETTING_SCENARIO_OUTLIER_FILTER_ENABLED] = bool(settings["scenario_outlier_filter_enabled"])
    scenario_probability_settings = settings.get("scenario_probability_settings")
    if scenario_probability_settings is not None:
        if not isinstance(scenario_probability_settings, dict):
            raise ValueError("scenario_probability_settings must be an object")

        mode = str(scenario_probability_settings.get("probability_source_mode", "hybrid")).strip().lower()
        if mode not in {"ai", "backend", "hybrid"}:
            raise ValueError("probability_source_mode must be ai, backend, or hybrid")

        def _save_setting(key, value):
            conn.execute(
                """
                INSERT INTO app_settings (key, value, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                  value = excluded.value,
                  updated_at = excluded.updated_at
                """,
                (key, str(value), now),
            )

        _save_setting(SCENARIO_PROBABILITY_SETTING_SOURCE_MODE, mode)

        for key in (
            SCENARIO_PROBABILITY_SETTING_HYBRID_AI_WEIGHT,
            SCENARIO_PROBABILITY_SETTING_HYBRID_BACKEND_WEIGHT,
            SCENARIO_PROBABILITY_SETTING_BACKEND_BASE_MAX,
            SCENARIO_PROBABILITY_SETTING_BACKEND_BASE_MIN,
        ):
            if key not in scenario_probability_settings:
                continue
            try:
                value = float(scenario_probability_settings[key])
            except (TypeError, ValueError):
                raise ValueError(f"{key} must be numeric")
            if not math.isfinite(value):
                raise ValueError(f"{key} must be finite")
            if key in (SCENARIO_PROBABILITY_SETTING_BACKEND_BASE_MAX, SCENARIO_PROBABILITY_SETTING_BACKEND_BASE_MIN):
                if value < 0 or value > 100:
                    raise ValueError(f"{key} must be between 0 and 100")
            elif value < 0:
                raise ValueError(f"{key} must be >= 0")
            _save_setting(key, value)

    rating_settings_payload = settings.get("rating_settings")
    if rating_settings_payload is not None:
        if not isinstance(rating_settings_payload, dict):
            raise ValueError("rating_settings must be an object")

        for key, default in DEFAULT_RATING_SETTINGS.items():
            if key not in rating_settings_payload:
                continue
            try:
                value = float(rating_settings_payload[key])
            except (TypeError, ValueError):
                raise ValueError(f"{key} must be numeric")
            if not math.isfinite(value):
                raise ValueError(f"{key} must be finite")
            if key in {
                RATING_SETTING_MIN_CONVICTION_HOLD_THRESHOLD,
                RATING_SETTING_STRONG_BUY_MIN_BULLISH_CONFIDENCE,
                RATING_SETTING_BUY_MIN_BULLISH_CONFIDENCE,
                RATING_SETTING_SPECULATIVE_BUY_MIN_BULLISH_CONFIDENCE,
                RATING_SETTING_SPECULATIVE_BUY_MIN_POTENTIAL_BULLISH_CONFIDENCE,
                RATING_SETTING_STRONG_SELL_MIN_BEARISH_CONFIDENCE,
                RATING_SETTING_SELL_MIN_BEARISH_CONFIDENCE,
            } and (value < 0 or value > 10):
                raise ValueError(f"{key} must be between 0 and 10")
            if key == RATING_SETTING_SPECULATIVE_BUY_MIN_BULLISH_POTENTIAL_DRIVERS and (
                value < 0 or value > 20 or not value.is_integer()
            ):
                raise ValueError(f"{key} must be a whole number between 0 and 20")
            conn.execute(
                """
                INSERT INTO app_settings (key, value, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                  value = excluded.value,
                  updated_at = excluded.updated_at
                """,
                (key, str(value), now),
            )

    if linear_v2_settings is not None:
        for key, value in linear_v2_settings.items():
            conn.execute(
                'INSERT INTO app_settings (key, value, updated_at) VALUES (?, ?, ?) '
                'ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at',
                ('linear_v2.' + key, str(value), now),
            )
    if v2_settings is not None:
        for key, value in v2_settings.items():
            conn.execute(
                'INSERT INTO app_settings (key, value, updated_at) VALUES (?, ?, ?) '
                'ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at',
                ('rating_v2.' + key, str(value), now),
            )

    action_plan_settings_payload = settings.get("action_plan_settings")
    if action_plan_settings_payload is not None:
        save_action_plan_settings(conn, action_plan_settings_payload, now=now)

    if scenario_payload:
        save_scenario_generation_config(conn, scenario_payload)
    else:
        conn.commit()


def get_ib_price_wait_seconds():
    try:
        conn = get_db_connection()
        try:
            return get_float_setting(
                conn,
                ANALYSIS_SETTING_IB_PRICE_WAIT_SECONDS,
                DEFAULT_IB_PRICE_WAIT_SECONDS,
                minimum=1.0,
                maximum=30.0,
            )
        finally:
            conn.close()
    except Exception:
        return DEFAULT_IB_PRICE_WAIT_SECONDS


def get_ib_delayed_price_extra_wait_seconds():
    try:
        conn = get_db_connection()
        try:
            return get_float_setting(
                conn,
                ANALYSIS_SETTING_IB_DELAYED_PRICE_EXTRA_WAIT_SECONDS,
                DEFAULT_IB_DELAYED_PRICE_EXTRA_WAIT_SECONDS,
                minimum=0.0,
                maximum=30.0,
            )
        finally:
            conn.close()
    except Exception:
        return DEFAULT_IB_DELAYED_PRICE_EXTRA_WAIT_SECONDS


def get_ib_market_data_batch_size():
    raw = os.getenv("IB_MARKET_DATA_BATCH_SIZE", str(DEFAULT_IB_MARKET_DATA_BATCH_SIZE))
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return DEFAULT_IB_MARKET_DATA_BATCH_SIZE
    return max(1, min(90, value))


def batched(items, size):
    step = max(1, int(size or 1))
    for idx in range(0, len(items), step):
        yield items[idx : idx + step]


def classify_ib_market_data_error(code, message):
    text = str(message or "")
    if code == 10167:
        return {
            "severity": "warning",
            "fatal": False,
            "reason": "Delayed market data warning; waiting for delayed price",
            "delayed": True,
        }
    if code == 10090:
        return {
            "severity": "warning",
            "fatal": False,
            "reason": "Partial/delayed market data warning; waiting for available price",
            "delayed": True,
        }
    if code == 10089:
        return {
            "severity": "error",
            "fatal": True,
            "reason": "Market data subscription/API permission issue",
            "delayed": False,
        }
    if code == 200 or "contract" in text.lower() and "not found" in text.lower():
        return {
            "severity": "error",
            "fatal": True,
            "reason": "Contract not found",
            "delayed": False,
        }
    return {
        "severity": "warning",
        "fatal": False,
        "reason": "TWS market data warning",
        "delayed": False,
    }


def make_price_skip_detail(symbol, warning=None):
    if isinstance(warning, dict):
        return {
            "symbol": symbol,
            "reason": warning.get("reason") or "No valid market price returned before timeout",
            "error_code": warning.get("error_code"),
            "message": warning.get("message") or "No marketPrice, last, close, or previous close available",
            "severity": warning.get("severity") or "warning",
            "fatal": bool(warning.get("fatal")),
            "source": warning.get("source"),
        }
    return {
        "symbol": symbol,
        "reason": warning or "No valid market price returned before timeout",
        "error_code": None,
        "message": "No marketPrice, last, close, or previous close available",
        "severity": "warning",
        "fatal": False,
        "source": None,
    }


def _ticker_price_source(ticker, selected_price=None):
    if not ticker:
        return None
    selected_price = normalize_market_price(
        extract_price(ticker) if selected_price is None else selected_price
    )
    if selected_price is None:
        return None
    bid = normalize_market_price(getattr(ticker, "bid", None))
    ask = normalize_market_price(getattr(ticker, "ask", None))
    last = normalize_market_price(getattr(ticker, "last", None))
    market_price = (
        normalize_market_price(ticker.marketPrice())
        if hasattr(ticker, "marketPrice") else None
    )
    if market_price is not None and selected_price == market_price:
        if last is not None and selected_price == last:
            return "last"
        if bid is not None and ask is not None and ask >= bid and selected_price == (bid + ask) / 2:
            return "marketPrice"
    for field in ("last", "close", "prevClose"):
        if normalize_market_price(getattr(ticker, field, None)) == selected_price:
            return field
    if market_price is not None and selected_price == market_price:
        return "marketPrice"
    return None


def _safe_cancel_market_data(ib, contract, purpose):
    try:
        ib.cancelMktData(contract)
        logger.debug(
            "Cancelled IBKR market data purpose=%s conid=%s symbol=%s",
            purpose,
            getattr(contract, "conId", None),
            getattr(contract, "symbol", None),
        )
    except Exception as exc:
        message = str(exc)
        if "No reqId found" in message:
            logger.debug("Ignoring stale IBKR cancelMktData request purpose=%s symbol=%s", purpose, getattr(contract, "symbol", None))
        else:
            logger.warning("Unable to cancel IBKR market data purpose=%s symbol=%s error=%s", purpose, getattr(contract, "symbol", None), message)


@sm.timed('tws.batch')
def request_ib_tickers_batched(ib, qualified_contracts, purpose, quote_observations=None):
    qualified_contracts = unique_market_data_contracts(qualified_contracts)
    if not qualified_contracts:
        return [], {}

    batch_size = get_ib_market_data_batch_size()
    batches = list(batched(list(qualified_contracts), batch_size))
    sm.count('batches', len(batches))
    logger.info(
        "IBKR market data request purpose=%s contracts=%s batch_size=%s batches=%s",
        purpose,
        len(qualified_contracts),
        batch_size,
        len(batches),
    )

    tickers = []
    diagnostics = {}
    for batch_idx, batch in enumerate(batches, start=1):
        logger.info(
            "IBKR market data batch purpose=%s index=%s/%s size=%s",
            purpose,
            batch_idx,
            len(batches),
            len(batch),
        )
        batch_symbol_by_req_id = {}
        batch_symbols = {normalize_symbol(getattr(contract, "symbol", None)) for contract in batch}
        delayed_warning_seen = False

        def handle_error(req_id, code, message, contract=None):
            nonlocal delayed_warning_seen
            symbol = None
            if req_id in batch_symbol_by_req_id:
                symbol = batch_symbol_by_req_id.get(req_id)
            if not symbol and contract is not None:
                symbol = normalize_symbol(getattr(contract, "symbol", None))
            classification = classify_ib_market_data_error(code, message)
            delayed_warning_seen = delayed_warning_seen or bool(classification.get("delayed"))
            if symbol and (symbol in batch_symbols):
                previous = diagnostics.get(symbol)
                detail = {
                    "symbol": symbol,
                    "error_code": code,
                    "message": str(message or ""),
                    "severity": classification["severity"],
                    "fatal": classification["fatal"],
                    "reason": classification["reason"],
                    "source": "tws_error_event",
                    "delayed": classification["delayed"],
                }
                if previous is None or (detail["fatal"] and not previous.get("fatal")):
                    diagnostics[symbol] = detail
            logger.info(
                "IBKR market data event purpose=%s req_id=%s code=%s symbol=%s fatal=%s message=%s",
                purpose,
                req_id,
                code,
                symbol or "unknown",
                classification["fatal"],
                message,
            )

        subscribed = False
        quote_subscribed = False
        if hasattr(ib, "errorEvent"):
            try:
                ib.errorEvent += handle_error
                subscribed = True
            except Exception:
                subscribed = False
        if quote_observations is not None and hasattr(ib, "pendingTickersEvent"):
            try:
                ib.pendingTickersEvent += quote_observations.observe
                quote_subscribed = True
            except Exception:
                quote_subscribed = False
        try:
            if hasattr(ib, "reqMktData"):
                batch_tickers = []
                for contract in batch:
                    try:
                        ticker = ib.reqMktData(contract, "", False, False)
                    except Exception as exc:
                        key = market_data_contract_key(contract)
                        diagnostics[key] = {
                            "symbol": normalize_symbol(getattr(contract, "symbol", None)),
                            "message": str(exc),
                            "severity": "warning",
                            "fatal": False,
                            "reason": "request_exception",
                            "source": "reqMktData",
                        }
                        logger.warning("IBKR market data request failed purpose=%s contract=%s: %s", purpose, key, exc)
                        continue
                    ticker_contract = getattr(ticker, "contract", None) or contract
                    if getattr(ticker, "contract", None) is None:
                        try:
                            ticker.contract = ticker_contract
                        except Exception:
                            pass
                    if quote_subscribed:
                        quote_observations.register(ticker, contract)
                    req_id = getattr(ticker, "tickerId", None)
                    symbol = normalize_symbol(getattr(ticker_contract, "symbol", None))
                    if req_id is not None and symbol:
                        batch_symbol_by_req_id[req_id] = symbol
                    batch_tickers.append(ticker)
                base_wait = get_ib_price_wait_seconds()
                extra_wait = get_ib_delayed_price_extra_wait_seconds()
                deadline = time.monotonic() + base_wait
                extended_deadline = deadline + extra_wait
                unresolved = set(range(len(batch_tickers)))
                while time.monotonic() < (extended_deadline if delayed_warning_seen else deadline):
                    for idx in list(unresolved):
                        if extract_price(batch_tickers[idx]) is not None:
                            sm.first_quote()
                            unresolved.remove(idx)
                    pending_manual = False
                    observation_deadline = (extended_deadline if delayed_warning_seen
                                            and getattr(quote_observations, "require_price_tick", False)
                                            else deadline)
                    if quote_subscribed and time.monotonic() < observation_deadline:
                        for ticker in batch_tickers:
                            contract = getattr(ticker, "contract", None)
                            key = market_data_contract_key(contract)
                            if not quote_observations.requires(key):
                                continue
                            diagnostic = diagnostics.get(key) or diagnostics.get(
                                normalize_symbol(getattr(contract, "symbol", None))
                            ) or {}
                            if (diagnostic.get("fatal") or (
                                not getattr(quote_observations, "require_price_tick", False)
                                and (diagnostic.get("delayed")
                                     or getattr(ticker, "marketDataType", None) in {2, 3, 4})
                            )):
                                continue
                            if not quote_observations.ready(ticker, key):
                                pending_manual = True
                                break
                    if not unresolved and not pending_manual:
                        break
                    ib.sleep(0.25)
                tickers.extend(batch_tickers)
            else:
                batch_tickers = ib.reqTickers(*batch)
                ib.sleep(get_ib_price_wait_seconds())
                tickers.extend(batch_tickers or [])
        finally:
            if quote_subscribed:
                try:
                    ib.pendingTickersEvent -= quote_observations.observe
                except Exception:
                    pass
            if subscribed:
                try:
                    ib.errorEvent -= handle_error
                except Exception:
                    pass
            for contract in batch:
                _safe_cancel_market_data(ib, contract, purpose)
    return tickers, diagnostics


def _tickers_by_market_contract_key(tickers):
    result = {}
    for ticker in tickers or []:
        key = market_data_contract_key(getattr(ticker, "contract", None))
        if not key:
            continue
        previous = result.get(key)
        if previous is None or (extract_price(previous) is None and extract_price(ticker) is not None):
            result[key] = ticker
    return result


def request_ib_tickers_with_retry(ib, qualified_contracts, purpose, quote_observations=None):
    """Collect unique quotes once, then make one bounded retry for unresolved contracts."""
    contracts = unique_market_data_contracts(qualified_contracts)
    if not contracts:
        return {}, {}, {
            "unique_contracts_requested": 0,
            "initial_quotes_received": 0,
            "retry_contracts": 0,
            "retry_quotes_recovered": 0,
        }

    observation_kwargs = {"quote_observations": quote_observations} if quote_observations is not None else {}
    initial_tickers, diagnostics = request_ib_tickers_batched(
        ib, contracts, purpose, **observation_kwargs,
    )
    tickers_by_key = _tickers_by_market_contract_key(initial_tickers)
    initial_received = sum(
        1 for contract in contracts
        if extract_price(tickers_by_key.get(market_data_contract_key(contract))) is not None
    )
    unresolved = []
    for contract in contracts:
        key = market_data_contract_key(contract)
        symbol = normalize_symbol(getattr(contract, "symbol", None))
        detail = diagnostics.get(key) or diagnostics.get(symbol) or {}
        if extract_price(tickers_by_key.get(key)) is None and not detail.get("fatal"):
            unresolved.append(contract)

    retry_recovered = 0
    if unresolved:
        retry_tickers, retry_diagnostics = sm.timed('tws.retry')(request_ib_tickers_batched)(
            ib, unresolved, f"{purpose}_retry", **observation_kwargs,
        )
        for key, detail in retry_diagnostics.items():
            if key not in diagnostics or detail.get("fatal"):
                diagnostics[key] = detail
        retry_by_key = _tickers_by_market_contract_key(retry_tickers)
        for contract in unresolved:
            key = market_data_contract_key(contract)
            retry_ticker = retry_by_key.get(key)
            if extract_price(retry_ticker) is not None:
                tickers_by_key[key] = retry_ticker
                retry_recovered += 1

    refresh = {
        "unique_contracts_requested": len(contracts),
        "initial_quotes_received": initial_received,
        "retry_contracts": len(unresolved),
        "retry_quotes_recovered": retry_recovered,
    }
    logger.info(
        "IBKR market data collection purpose=%s unique_contracts=%s initial_quotes=%s retry_contracts=%s retry_recovered=%s",
        purpose,
        refresh["unique_contracts_requested"],
        refresh["initial_quotes_received"],
        refresh["retry_contracts"],
        refresh["retry_quotes_recovered"],
    )
    sm.count('contracts', len(contracts))
    sm.count('quotes_received', initial_received + retry_recovered)
    sm.count('retry_contracts', len(unresolved))
    sm.count('retry_recovered', retry_recovered)
    sm.count('missing_quotes', len(contracts)-initial_received-retry_recovered)
    sm.count('delayed_quotes', sum(1 for ticker in tickers_by_key.values()
                                  if extract_price(ticker) is not None and getattr(ticker, 'marketDataType', None) in {3, 4}))
    return tickers_by_key, diagnostics, refresh


def save_prompt_template(conn, key, template):
    validate_prompt_template(key, template)
    conn.execute(
        """
        INSERT INTO app_settings (key, value, updated_at)
        VALUES (?, ?, ?)
        ON CONFLICT(key) DO UPDATE SET
          value = excluded.value,
          updated_at = excluded.updated_at
        """,
        (key, template, utc_now_iso()),
    )
    conn.commit()


def reset_prompt_template(conn, key):
    if key not in PROMPT_TEMPLATE_CONFIG:
        raise ValueError(f"Unknown prompt template key: {key}")
    conn.execute("DELETE FROM app_settings WHERE key = ?", (key,))
    conn.commit()


def migrate_legacy_default_prompt_templates(conn):
    row = conn.execute("SELECT value FROM app_settings WHERE key = ?", (ANALYSIS_PROMPT_SETTING_KEY_SCENARIOS,)).fetchone()
    if row and row["value"] in {LEGACY_DEFAULT_PROMPT_SCENARIOS, PREVIOUS_DEFAULT_PROMPT_SCENARIOS_HYBRID}:
        conn.execute(
            """
            UPDATE app_settings
            SET value = ?, updated_at = ?
            WHERE key = ?
            """,
            (DEFAULT_PROMPT_SCENARIOS, utc_now_iso(), ANALYSIS_PROMPT_SETTING_KEY_SCENARIOS),
        )
        conn.commit()

    row = conn.execute("SELECT value FROM app_settings WHERE key = ?", (ANALYSIS_PROMPT_SETTING_KEY_CORE_EVIDENCE_PACK,)).fetchone()
    if row and row["value"] == PREVIOUS_DEFAULT_PROMPT_CORE_EVIDENCE_PACK:
        conn.execute(
            """
            UPDATE app_settings
            SET value = ?, updated_at = ?
            WHERE key = ?
            """,
            (DEFAULT_PROMPT_CORE_EVIDENCE_PACK, utc_now_iso(), ANALYSIS_PROMPT_SETTING_KEY_CORE_EVIDENCE_PACK),
        )
        conn.commit()


def render_prompt_template(template, context):
    rendered = template
    for placeholder, value in context.items():
        rendered = rendered.replace(placeholder, value)

    logger.info(
        "Rendered prompt for symbol=%s with price=%s",
        context.get("$Symbol", "unknown"),
        context.get("$Price", "unknown"),
    )
    logger.debug("Rendered prompt body: %s", rendered)
    return rendered


def render_scenario_prompt(template, values):
    """Render scenario prompt from configured template using placeholder substitution only.

    IMPORTANT: Scenario generation must use exactly the saved "Build Scenario Prompt"
    template plus replacement of the supported placeholders below. Do not inject
    implicit fields (for example Summary/context blocks/instructions) here.
    """
    supported_placeholders = ("$Symbol", "$CompanyName", "$Price", "$BusinessModel", "$KeyVariables", "$CoreEvidencePack")
    substitution_context = {
        placeholder: str(values.get(placeholder, ""))
        for placeholder in supported_placeholders
    }
    return render_prompt_template(template, substitution_context)


def render_recent_event_prompt(template, values):
    """Render recent-event prompt from configured template using placeholder substitution only."""
    supported_placeholders = ("$Symbol", "$CompanyName", "$Price", "$BusinessModel", "$KeyVariables", "$EventSearchCutoff", "$EventCandidates")
    substitution_context = {
        placeholder: str(values.get(placeholder, ""))
        for placeholder in supported_placeholders
    }
    return render_prompt_template(template, substitution_context)


def normalized_driver_category(value):
    return normalize_driver_category(value)


def safe_driver_category(value):
    try:
        return normalized_driver_category(value)
    except AnalysisValidationError:
        return "Core Driver"


def normalize_key_variables_for_payload(key_variables, *, include_review_provenance=False):
    normalized = []
    for item in key_variables or []:
        if not isinstance(item, dict):
            continue
        variable_text = item.get("variable_text") or item.get("variable") or ""
        variable_type = item.get("variable_type") or item.get("type") or "Bullish"
        driver_category = safe_driver_category(item.get("driver_category"))
        normalized.append(
            {
                "variable_text": variable_text,
                "variable_type": variable_type,
                "driver_category": driver_category,
                "confidence": item.get("confidence"),
                "importance": item.get("importance"),
                "source_variable_ids": item.get("source_variable_ids", []),
                "justification": item.get("justification", ""),
                **({"reviewed_new_variable": item.get("reviewed_new_variable") is True}
                   if include_review_provenance else {}),
            }
        )
    return normalized


def format_key_variables_for_prompt(key_variables):
    scenario_fields = ("variable_text", "variable_type", "driver_category", "confidence", "importance")
    normalized = normalize_key_variables_for_payload(key_variables)
    tagged = [item.get("score_methodology") for item in key_variables if isinstance(item, dict)]
    if tagged and any(tag != tagged[0] for tag in tagged):
        raise AnalysisValidationError("Cannot mix key-variable score methodologies in a scenario prompt")
    if tagged and tagged[0] == FIVE_YEAR_OUTCOME_V2:
        normalized = [{**item, "score_methodology": FIVE_YEAR_OUTCOME_V2} for item in normalized]
    return json.dumps(
        [{field: item[field] for field in (*scenario_fields, "score_methodology") if field in item}
         for item in normalized],
        separators=(",", ":"), ensure_ascii=False,
    )


def serialize_core_evidence_pack_for_prompt(core_evidence_pack):
    if not isinstance(core_evidence_pack, dict):
        raise AnalysisValidationError("Core Evidence Pack is required before scenario generation")
    return json.dumps(core_evidence_pack, ensure_ascii=False, indent=2, sort_keys=True)


def build_business_model_prompt_value(business_model="", business_summary=""):
    model_text = (business_model or "").strip()
    summary_text = (business_summary or "").strip()
    if model_text and summary_text:
        return f"{model_text}\n\nSummary: {summary_text}"
    if model_text:
        return model_text
    if summary_text:
        return f"Summary: {summary_text}"
    return ""


def build_prompt_context(
    symbol,
    price=None,
    company_name="",
    business_model="",
    business_summary="",
    key_variables=None,
    event_search_cutoff="",
    event_candidates="",
    earnings_watchpoints="",
    earnings_documents="",
    core_evidence_pack=None,
):

    symbol_value = symbol or "unknown"
    price_value = f"{price:.2f}" if isinstance(price, (int, float)) and math.isfinite(price) else "unknown"
    company_name_value = company_name or "unknown"
    business_value = build_business_model_prompt_value(business_model=business_model, business_summary=business_summary)
    key_vars_value = format_key_variables_for_prompt(key_variables or [])
    event_candidates_value = event_candidates
    if not isinstance(event_candidates_value, str):
        event_candidates_value = json.dumps(event_candidates_value or [], separators=(",", ":"), ensure_ascii=False)
    core_evidence_value = ""
    if core_evidence_pack is not None:
        core_evidence_value = serialize_core_evidence_pack_for_prompt(core_evidence_pack)
    return {
        "$Symbol": symbol_value,
        "$Price": price_value,
        "$CompanyName": company_name_value,
        "$BusinessModel": business_value,
        "$KeyVariables": key_vars_value,
        "$EventSearchCutoff": str(event_search_cutoff or ""),
        "$EventCandidates": event_candidates_value,
        "$EarningsWatchpoints": str(earnings_watchpoints or ""),
        "$EarningsDocuments": str(earnings_documents or ""),
        "$CoreEvidencePack": core_evidence_value,
    }


def ensure_column_exists(conn, table_name, column_name, column_definition):
    rows = conn.execute(f"PRAGMA table_info({table_name})").fetchall()
    existing = {row["name"] for row in rows}
    if column_name in existing:
        return
    conn.execute(f"ALTER TABLE {table_name} ADD COLUMN {column_name} {column_definition}")


class MultipleIBAccountsDetectedError(RuntimeError):
    pass


class PortfolioAccountResolutionError(ValueError):
    def __init__(self, message, code, status=400):
        super().__init__(message)
        self.code = code
        self.status = status


class PortfolioDataUnavailableError(ValueError):
    code = "portfolio_data_unavailable"
    status = 409


def _table_exists(conn, table_name):
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name = ?",
        (table_name,),
    ).fetchone()
    return row is not None


def _table_columns(conn, table_name):
    return {
        row["name"]: row
        for row in conn.execute(f"PRAGMA table_info({table_name})").fetchall()
    }


def _primary_key_columns(conn, table_name):
    pk_rows = [
        row
        for row in conn.execute(f"PRAGMA table_info({table_name})").fetchall()
        if row["pk"]
    ]
    return [row["name"] for row in sorted(pk_rows, key=lambda item: item["pk"])]


def _is_multi_account_positions_schema(conn):
    return _primary_key_columns(conn, "positions_cache") == ["account_id", "symbol"]


def _is_multi_account_portfolio_summary_schema(conn):
    return _primary_key_columns(conn, "portfolio_summary_cache") == ["account_id"]


def _normalize_ib_account_id(account_id):
    if account_id is None:
        return None
    normalized = str(account_id).strip()
    return normalized or None


def mask_ib_account_id(account_id):
    normalized = _normalize_ib_account_id(account_id)
    if not normalized:
        return None
    if normalized == LEGACY_IB_ACCOUNT_ID:
        return normalized
    if len(normalized) <= 4:
        return "***"
    return f"{normalized[:1]}***{normalized[-4:]}"


def upsert_ib_account(conn, account_id, display_name=None, last_seen_at=None):
    normalized_account_id = _normalize_ib_account_id(account_id)
    if not normalized_account_id:
        raise ValueError("account_id is required")
    now = utc_now_iso()
    conn.execute(
        """
        INSERT INTO ib_accounts (account_id, display_name, created_at, last_seen_at, updated_at)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(account_id) DO UPDATE SET
          display_name = COALESCE(excluded.display_name, ib_accounts.display_name),
          last_seen_at = COALESCE(excluded.last_seen_at, ib_accounts.last_seen_at),
          updated_at = excluded.updated_at
        """,
        (normalized_account_id, display_name, now, last_seen_at, now),
    )
    return normalized_account_id


def list_ib_accounts(conn):
    rows = conn.execute(
        """
        SELECT account_id, display_name, created_at, last_seen_at, updated_at, connection_profile
        FROM ib_accounts
        ORDER BY account_id ASC
        """
    ).fetchall()
    return [dict(row) for row in rows]


def get_ib_account(conn, account_id):
    normalized_account_id = _normalize_ib_account_id(account_id)
    if not normalized_account_id:
        return None
    row = conn.execute(
        """
        SELECT account_id, display_name, created_at, last_seen_at, updated_at, connection_profile
        FROM ib_accounts
        WHERE account_id = ?
        """,
        (normalized_account_id,),
    ).fetchone()
    return dict(row) if row else None


def reconcile_legacy_account_to_real_account(conn, real_account_id):
    normalized_real_account_id = _normalize_ib_account_id(real_account_id)
    if not normalized_real_account_id or normalized_real_account_id == LEGACY_IB_ACCOUNT_ID:
        return False
    # A legacy cache predates profile bindings. Only the original live profile
    # may claim it; paper discovery must never migrate its holdings or settings.
    if active_profile.get() == 'paper' or normalized_real_account_id in get_ib_profiles()['live'].forbidden_accounts:
        return False

    accounts = [account for account in list_ib_accounts(conn) if account.get('connection_profile') != 'paper']
    if len(accounts) != 1 or accounts[0]["account_id"] != LEGACY_IB_ACCOUNT_ID:
        return False

    target_position = conn.execute(
        "SELECT 1 FROM positions_cache WHERE account_id = ? LIMIT 1",
        (normalized_real_account_id,),
    ).fetchone()
    target_summary = conn.execute(
        "SELECT 1 FROM portfolio_summary_cache WHERE account_id = ? LIMIT 1",
        (normalized_real_account_id,),
    ).fetchone()
    target_account = get_ib_account(conn, normalized_real_account_id)
    if target_position or target_summary or target_account:
        raise RuntimeError("Cannot reconcile legacy IB account because target account data already exists")

    legacy_account = accounts[0]
    display_name = legacy_account.get("display_name")
    if display_name == "Legacy Account":
        display_name = None
    created_at = legacy_account.get("created_at") or utc_now_iso()
    last_seen_at = legacy_account.get("last_seen_at")
    now = utc_now_iso()

    conn.execute("BEGIN")
    try:
        conn.execute(
            "INSERT INTO ib_accounts (account_id, display_name, created_at, last_seen_at, updated_at) VALUES (?, ?, ?, ?, ?)",
            (normalized_real_account_id, display_name, created_at, last_seen_at, now),
        )
        conn.execute(
            "UPDATE positions_cache SET account_id = ? WHERE account_id = ?",
            (normalized_real_account_id, LEGACY_IB_ACCOUNT_ID),
        )
        conn.execute(
            "UPDATE portfolio_summary_cache SET account_id = ? WHERE account_id = ?",
            (normalized_real_account_id, LEGACY_IB_ACCOUNT_ID),
        )
        for table in (
            "manual_execution_triggers", "action_plan_simulations",
            "action_plan_price_observations", "action_plan_contract_selections",
        ):
            if _table_exists(conn, table):
                conn.execute(f"UPDATE {table} SET account_id = ? WHERE account_id = ?", (normalized_real_account_id, LEGACY_IB_ACCOUNT_ID))
        conn.execute("DELETE FROM ib_accounts WHERE account_id = ?", (LEGACY_IB_ACCOUNT_ID,))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return True


def _resolve_cache_account_id(conn, account_id=None, allow_none_when_empty=True):
    explicit_account_id = _normalize_ib_account_id(account_id)
    if explicit_account_id:
        return explicit_account_id
    accounts = list_ib_accounts(conn)
    if len(accounts) == 1:
        return accounts[0]["account_id"]
    if not accounts and allow_none_when_empty:
        return None
    raise ValueError("account_id is required when multiple IB accounts exist")


def serialize_ib_accounts_for_api(conn):
    accounts = list_ib_accounts(conn)
    states = {state['profile_id']: state for state in ib_connection_statuses()}
    configured_paper = get_ib_profiles().get('paper')
    for account in accounts:
        account['profile_verified'] = bool(account.get('connection_profile'))
        account['connection_profile'] = account.get('connection_profile') or (
            'paper' if configured_paper and account['account_id'] in configured_paper.expected_accounts else 'live')
    real_accounts = [
        account
        for account in accounts
        if account.get("account_id") != LEGACY_IB_ACCOUNT_ID
    ]
    legacy_with_paper = any(a['account_id'] == LEGACY_IB_ACCOUNT_ID for a in accounts) and (
        configured_paper is not None or any(a.get('connection_profile') == 'paper' for a in accounts))
    visible_accounts = accounts if legacy_with_paper else (real_accounts if real_accounts else accounts)
    return [
        {
            "account_id": account["account_id"],
            "display_name": account.get("display_name"),
            "masked_account_id": mask_ib_account_id(account.get("account_id")),
            "portfolio_data_available": is_portfolio_data_available(conn, account.get("account_id")),
            "connection_profile": account.get('connection_profile'),
            "environment": account.get('connection_profile'),
            "profile_verified": account['profile_verified'],
            "connection_status": states.get(account.get('connection_profile') or 'live', {}).get('status', 'disabled'),
            "last_successful_refresh_at": (load_portfolio_summary_cache(conn, account['account_id']) or {}).get('updated_at'),
        }
        for account in visible_accounts
    ]


def is_portfolio_data_available(conn, account_id):
    normalized_account_id = _normalize_ib_account_id(account_id)
    if not normalized_account_id:
        return False
    row = conn.execute(
        "SELECT 1 FROM portfolio_summary_cache WHERE account_id = ? LIMIT 1",
        (normalized_account_id,),
    ).fetchone()
    return row is not None


def resolve_portfolio_account(conn, requested_account_id=None, allow_none_when_empty=True):
    explicit_account_id = _normalize_ib_account_id(requested_account_id)
    if explicit_account_id:
        if get_ib_account(conn, explicit_account_id):
            return explicit_account_id
        raise PortfolioAccountResolutionError(
            ACCOUNT_NOT_FOUND_ERROR,
            "account_not_found",
            status=404,
        )
    accounts = list_ib_accounts(conn)
    if len(accounts) == 1:
        return accounts[0]["account_id"]
    if not accounts and allow_none_when_empty:
        return None
    raise PortfolioAccountResolutionError(
        ACCOUNT_SELECTION_REQUIRED_ERROR,
        "account_selection_required",
        status=409,
    )


MANUAL_EXECUTION_TRIGGER_FIELDS = {
    "buy_trigger_price", "sell_trigger_price", "sell_trigger_direction",
    "reserve_enabled", "reserve_percentage",
}


def _manual_execution_symbol(symbol):
    normalized = normalize_symbol(symbol)
    if not normalized or not re.fullmatch(r"[A-Z0-9][A-Z0-9.-]{0,19}", normalized):
        raise ValueError("Invalid manual execution trigger symbol")
    return normalized


def _manual_execution_account(conn, account_id):
    return resolve_portfolio_account(conn, account_id, allow_none_when_empty=False)


def _manual_execution_price(value, field):
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not is_valid_market_price(value):
        raise ValueError(f"{field} must be a finite number greater than zero or null")
    return float(value)


def _serialize_manual_execution_trigger(row):
    if row is None:
        return None
    result = dict(row)
    result["reserve_enabled"] = bool(result["reserve_enabled"])
    return result


def list_manual_execution_triggers(conn, account_id):
    resolved = _manual_execution_account(conn, account_id)
    rows = conn.execute(
        "SELECT * FROM manual_execution_triggers WHERE account_id = ? ORDER BY symbol ASC",
        (resolved,),
    ).fetchall()
    return [_serialize_manual_execution_trigger(row) for row in rows]


def get_manual_execution_trigger(conn, account_id, symbol):
    resolved = _manual_execution_account(conn, account_id)
    normalized = _manual_execution_symbol(symbol)
    row = conn.execute(
        "SELECT * FROM manual_execution_triggers WHERE account_id = ? AND symbol = ?",
        (resolved, normalized),
    ).fetchone()
    return _serialize_manual_execution_trigger(row)


def validate_manual_execution_trigger(payload):
    if not isinstance(payload, dict) or set(payload) - MANUAL_EXECUTION_TRIGGER_FIELDS:
        raise ValueError("Invalid manual execution trigger payload")
    buy_price = _manual_execution_price(payload.get("buy_trigger_price"), "buy_trigger_price")
    sell_price = _manual_execution_price(payload.get("sell_trigger_price"), "sell_trigger_price")
    direction = payload.get("sell_trigger_direction", "at_or_above")
    if not isinstance(direction, str) or direction not in {"at_or_above", "at_or_below"}:
        raise ValueError("sell_trigger_direction must be at_or_above or at_or_below")
    reserve_enabled = payload.get("reserve_enabled", False)
    if not isinstance(reserve_enabled, bool):
        raise ValueError("reserve_enabled must be a boolean")
    reserve_percentage = payload.get("reserve_percentage", 0)
    if (isinstance(reserve_percentage, bool) or not isinstance(reserve_percentage, (int, float))
            or safe_number(reserve_percentage) is None or not 0 <= reserve_percentage <= 100):
        raise ValueError("reserve_percentage must be a finite number from 0 to 100")
    return buy_price, sell_price, direction, int(reserve_enabled), float(reserve_percentage)


def save_manual_execution_trigger(conn, account_id, symbol, payload):
    resolved = _manual_execution_account(conn, account_id)
    normalized = _manual_execution_symbol(symbol)
    if normalized in cash_management.configured_symbols(get_action_plan_settings(conn)):
        raise ValueError('Cash-management symbols do not support manual price triggers')
    buy_price, sell_price, direction, reserve_enabled, reserve_percentage = validate_manual_execution_trigger(payload)
    now = utc_now_iso()
    conn.execute(
        """
        INSERT INTO manual_execution_triggers (
            account_id, symbol, buy_trigger_price, sell_trigger_price, sell_trigger_direction,
            reserve_enabled, reserve_percentage, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(account_id, symbol) DO UPDATE SET
            buy_trigger_price = excluded.buy_trigger_price,
            sell_trigger_price = excluded.sell_trigger_price,
            sell_trigger_direction = excluded.sell_trigger_direction,
            reserve_enabled = excluded.reserve_enabled,
            reserve_percentage = excluded.reserve_percentage,
            updated_at = excluded.updated_at
        """,
        (resolved, normalized, buy_price, sell_price, direction,
         int(reserve_enabled), float(reserve_percentage), now, now),
    )
    conn.commit()
    return get_manual_execution_trigger(conn, resolved, normalized)


def delete_manual_execution_trigger(conn, account_id, symbol):
    resolved = _manual_execution_account(conn, account_id)
    normalized = _manual_execution_symbol(symbol)
    cursor = conn.execute(
        "DELETE FROM manual_execution_triggers WHERE account_id = ? AND symbol = ?",
        (resolved, normalized),
    )
    conn.commit()
    return cursor.rowcount > 0


SIMULATION_MAX_ADDITIONAL_CASH_USD = 1_000_000_000.0


def _validate_simulation_cash(value):
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or safe_number(value) is None or not 0 <= value <= SIMULATION_MAX_ADDITIONAL_CASH_USD):
        raise ValueError("additional_cash_usd must be a finite number from 0 to 1,000,000,000")
    return float(value)


def _validate_simulation_name(value):
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > 200:
        raise ValueError("Simulation name must contain 1 to 200 characters")
    return value.strip()


def _simulation_id(value):
    if isinstance(value, bool) or not re.fullmatch(r"[1-9][0-9]*", str(value)):
        raise ValueError("Invalid simulation ID")
    number = int(value)
    if number > 9223372036854775807:
        raise ValueError("Invalid simulation ID")
    return number


def list_action_plan_simulations(conn, account_id):
    account = _manual_execution_account(conn, account_id)
    return [dict(row) for row in conn.execute(
        "SELECT * FROM action_plan_simulations WHERE account_id = ? ORDER BY updated_at DESC, id DESC", (account,),
    )]


def get_action_plan_simulation(conn, account_id, simulation_id):
    account = _manual_execution_account(conn, account_id)
    sid = _simulation_id(simulation_id)
    row = conn.execute("SELECT * FROM action_plan_simulations WHERE id = ? AND account_id = ?", (sid, account)).fetchone()
    if row is None:
        raise PortfolioAccountResolutionError("Simulation not found for selected account", "simulation_not_found", status=404)
    return dict(row)


def create_action_plan_simulation(conn, account_id, payload):
    account = _manual_execution_account(conn, account_id)
    if not isinstance(payload, dict) or set(payload) - {"name", "additional_cash_usd", "copy_current_triggers"}:
        raise ValueError("Invalid simulation payload")
    name = _validate_simulation_name(payload.get("name"))
    cash = _validate_simulation_cash(payload.get("additional_cash_usd", 0))
    copy_triggers = payload.get("copy_current_triggers", True)
    if not isinstance(copy_triggers, bool):
        raise ValueError("copy_current_triggers must be a boolean")
    now = utc_now_iso()
    with conn:
        sid = conn.execute(
            "INSERT INTO action_plan_simulations (account_id,name,additional_cash_usd,created_at,updated_at) VALUES (?,?,?,?,?)",
            (account, name, cash, now, now),
        ).lastrowid
        if copy_triggers:
            conn.execute(
                "INSERT INTO action_plan_simulation_triggers (simulation_id,symbol,buy_trigger_price,sell_trigger_price,"
                "sell_trigger_direction,reserve_enabled,reserve_percentage,created_at,updated_at) "
                "SELECT ?,symbol,buy_trigger_price,sell_trigger_price,sell_trigger_direction,reserve_enabled,reserve_percentage,?,? "
                "FROM manual_execution_triggers WHERE account_id = ?", (sid, now, now, account),
            )
    return get_action_plan_simulation(conn, account, sid)


def update_action_plan_simulation(conn, account_id, simulation_id, payload):
    current = get_action_plan_simulation(conn, account_id, simulation_id)
    if not isinstance(payload, dict) or not payload or set(payload) - {"name", "additional_cash_usd"}:
        raise ValueError("Invalid simulation update")
    name = _validate_simulation_name(payload.get("name", current["name"]))
    cash = _validate_simulation_cash(payload.get("additional_cash_usd", current["additional_cash_usd"]))
    with conn:
        conn.execute("UPDATE action_plan_simulations SET name=?,additional_cash_usd=?,updated_at=? WHERE id=? AND account_id=?",
                     (name, cash, utc_now_iso(), current["id"], current["account_id"]))
    return get_action_plan_simulation(conn, current["account_id"], current["id"])


def duplicate_action_plan_simulation(conn, account_id, simulation_id, payload):
    current = get_action_plan_simulation(conn, account_id, simulation_id)
    if not isinstance(payload, dict) or set(payload) - {"name"}:
        raise ValueError("Invalid duplicate simulation payload")
    name = _validate_simulation_name(payload["name"]) if "name" in payload else current["name"][:170] + " (copy)"
    if "name" not in payload:
        names = {item["name"] for item in list_action_plan_simulations(conn, current["account_id"])}
        index = 2
        while name in names:
            name = current["name"][:170] + f" (copy {index})"
            index += 1
    now = utc_now_iso()
    with conn:
        sid = conn.execute(
            "INSERT INTO action_plan_simulations (account_id,name,additional_cash_usd,created_at,updated_at) VALUES (?,?,?,?,?)",
            (current["account_id"], name, current["additional_cash_usd"], now, now),
        ).lastrowid
        conn.execute(
            "INSERT INTO action_plan_simulation_triggers (simulation_id,symbol,buy_trigger_price,sell_trigger_price,"
            "sell_trigger_direction,reserve_enabled,reserve_percentage,created_at,updated_at) "
            "SELECT ?,symbol,buy_trigger_price,sell_trigger_price,sell_trigger_direction,reserve_enabled,reserve_percentage,?,? "
            "FROM action_plan_simulation_triggers WHERE simulation_id = ?", (sid, now, now, current["id"]),
        )
    return get_action_plan_simulation(conn, current["account_id"], sid)


def delete_action_plan_simulation(conn, account_id, simulation_id):
    current = get_action_plan_simulation(conn, account_id, simulation_id)
    with conn:
        # Explicit deletion also supports legacy callers using connections without foreign_keys enabled.
        conn.execute("DELETE FROM action_plan_simulation_triggers WHERE simulation_id = ?", (current["id"],))
        conn.execute("DELETE FROM action_plan_simulations WHERE id = ? AND account_id = ?", (current["id"], current["account_id"]))
    return True


def list_simulation_triggers(conn, account_id, simulation_id):
    current = get_action_plan_simulation(conn, account_id, simulation_id)
    return [_serialize_manual_execution_trigger(row) for row in conn.execute(
        "SELECT * FROM action_plan_simulation_triggers WHERE simulation_id = ? ORDER BY symbol", (current["id"],),
    )]


def get_simulation_trigger(conn, account_id, simulation_id, symbol):
    current = get_action_plan_simulation(conn, account_id, simulation_id)
    normalized = _manual_execution_symbol(symbol)
    return _serialize_manual_execution_trigger(conn.execute(
        "SELECT * FROM action_plan_simulation_triggers WHERE simulation_id = ? AND symbol = ?", (current["id"], normalized),
    ).fetchone())


def save_simulation_trigger(conn, account_id, simulation_id, symbol, payload):
    current = get_action_plan_simulation(conn, account_id, simulation_id)
    normalized = _manual_execution_symbol(symbol)
    if normalized in cash_management.configured_symbols(get_action_plan_settings(conn)):
        raise ValueError('Cash-management symbols do not support manual price triggers')
    values = validate_manual_execution_trigger(payload)
    now = utc_now_iso()
    with conn:
        conn.execute(
            "INSERT INTO action_plan_simulation_triggers (simulation_id,symbol,buy_trigger_price,sell_trigger_price,"
            "sell_trigger_direction,reserve_enabled,reserve_percentage,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(simulation_id,symbol) DO UPDATE SET buy_trigger_price=excluded.buy_trigger_price,"
            "sell_trigger_price=excluded.sell_trigger_price,sell_trigger_direction=excluded.sell_trigger_direction,"
            "reserve_enabled=excluded.reserve_enabled,reserve_percentage=excluded.reserve_percentage,updated_at=excluded.updated_at",
            (current["id"], normalized, *values, now, now),
        )
        conn.execute("UPDATE action_plan_simulations SET updated_at=? WHERE id=?", (now, current["id"]))
    return get_simulation_trigger(conn, current["account_id"], current["id"], normalized)


def delete_simulation_trigger(conn, account_id, simulation_id, symbol):
    current = get_action_plan_simulation(conn, account_id, simulation_id)
    normalized = _manual_execution_symbol(symbol)
    with conn:
        cursor = conn.execute("DELETE FROM action_plan_simulation_triggers WHERE simulation_id=? AND symbol=?", (current["id"], normalized))
        conn.execute("UPDATE action_plan_simulations SET updated_at=? WHERE id=?", (utc_now_iso(), current["id"]))
    return cursor.rowcount > 0


def _create_ib_accounts_table(conn):
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS ib_accounts (
          account_id TEXT PRIMARY KEY,
          display_name TEXT,
          created_at TEXT NOT NULL,
          last_seen_at TEXT,
          updated_at TEXT NOT NULL
        )
        """
    )
    columns = {row[1] for row in conn.execute('PRAGMA table_info(ib_accounts)')}
    if 'connection_profile' not in columns:
        conn.execute('ALTER TABLE ib_accounts ADD COLUMN connection_profile TEXT')


def _create_positions_cache_table(conn):
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS positions_cache (
          account_id TEXT NOT NULL,
          symbol TEXT NOT NULL,
          position REAL,
          price REAL,
          avg_cost REAL,
          change_percent REAL,
          market_value REAL,
          unrealized_pnl REAL,
          daily_pnl REAL,
          currency TEXT,
          contract_key TEXT,
          price_status TEXT,
          price_source TEXT,
          price_last_successful_at TEXT,
          market_observed_at TEXT,
          retrieved_at TEXT,
          persisted_at TEXT,
          acquisition_kind TEXT,
          price_warning TEXT,
          updated_at TEXT NOT NULL,
          PRIMARY KEY (account_id, symbol)
        )
        """
    )


def _create_portfolio_summary_cache_table(conn):
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS portfolio_summary_cache (
          account_id TEXT PRIMARY KEY,
          base_currency TEXT,
          net_liquidation REAL,
          total_cash_value REAL,
          settled_cash REAL,
          available_funds REAL,
          buying_power REAL,
          excess_liquidity REAL,
          ledger_cash_usd REAL,
          actual_cash REAL,
          updated_at TEXT NOT NULL
        )
        """
    )


def _legacy_table_has_rows(conn, table_name):
    if not _table_exists(conn, table_name):
        return False
    row = conn.execute(f"SELECT 1 FROM {table_name} LIMIT 1").fetchone()
    return row is not None


def _legacy_portfolio_summary_account_id(conn):
    if not _table_exists(conn, "portfolio_summary_cache"):
        return None
    columns = _table_columns(conn, "portfolio_summary_cache")
    if "account_id" not in columns:
        return None
    order_clause = "id ASC" if "id" in columns else "account_id ASC"
    row = conn.execute(
        f"""
        SELECT account_id
        FROM portfolio_summary_cache
        WHERE account_id IS NOT NULL AND TRIM(account_id) <> ''
        ORDER BY {order_clause}
        LIMIT 1
        """
    ).fetchone()
    return _normalize_ib_account_id(row["account_id"]) if row else None


def _resolve_legacy_account_id(conn):
    account_id = _legacy_portfolio_summary_account_id(conn)
    if account_id:
        return account_id
    if _legacy_table_has_rows(conn, "positions_cache") or _legacy_table_has_rows(conn, "portfolio_summary_cache"):
        return LEGACY_IB_ACCOUNT_ID
    return None


def _register_legacy_account_if_needed(conn, legacy_account_id):
    if not legacy_account_id:
        return
    display_name = "Legacy Account" if legacy_account_id == LEGACY_IB_ACCOUNT_ID else None
    upsert_ib_account(conn, legacy_account_id, display_name=display_name)


def _migrate_positions_cache_to_multi_account(conn, legacy_account_id):
    if _is_multi_account_positions_schema(conn):
        return
    if not _table_exists(conn, "positions_cache"):
        _create_positions_cache_table(conn)
        return

    legacy_count = conn.execute(
        """
        SELECT COUNT(*)
        FROM positions_cache
        WHERE symbol IS NOT NULL AND TRIM(symbol) <> ''
        """
    ).fetchone()[0]
    if legacy_count and not legacy_account_id:
        raise RuntimeError("Unable to migrate positions_cache without a legacy account_id")

    conn.execute("ALTER TABLE positions_cache RENAME TO positions_cache_legacy")
    _create_positions_cache_table(conn)
    if legacy_account_id:
        now = utc_now_iso()
        conn.execute(
            """
            INSERT INTO positions_cache (
              account_id, symbol, position, price, avg_cost, change_percent,
              market_value, unrealized_pnl, daily_pnl, currency, updated_at
            )
            SELECT ?, symbol, position, price, avg_cost, change_percent,
                   market_value, unrealized_pnl, daily_pnl, currency, COALESCE(updated_at, ?)
            FROM positions_cache_legacy
            WHERE symbol IS NOT NULL AND TRIM(symbol) <> ''
            """,
            (legacy_account_id, now),
        )
        migrated_count = conn.execute(
            "SELECT COUNT(*) FROM positions_cache WHERE account_id = ?",
            (legacy_account_id,),
        ).fetchone()[0]
        if migrated_count != legacy_count:
            raise RuntimeError("positions_cache migration row count mismatch")
    conn.execute("DROP TABLE positions_cache_legacy")


def _migrate_portfolio_summary_cache_to_multi_account(conn, legacy_account_id):
    if _is_multi_account_portfolio_summary_schema(conn):
        return
    if not _table_exists(conn, "portfolio_summary_cache"):
        _create_portfolio_summary_cache_table(conn)
        return

    legacy_columns = _table_columns(conn, "portfolio_summary_cache")
    account_expr = "NULLIF(TRIM(account_id), '')" if "account_id" in legacy_columns else "NULL"
    legacy_count = conn.execute(
        """
        SELECT COUNT(*)
        FROM portfolio_summary_cache
        """
    ).fetchone()[0]
    copy_count = legacy_count if legacy_account_id else 0

    conn.execute("ALTER TABLE portfolio_summary_cache RENAME TO portfolio_summary_cache_legacy")
    _create_portfolio_summary_cache_table(conn)
    if legacy_account_id:
        now = utc_now_iso()
        conn.execute(
            f"""
            INSERT INTO portfolio_summary_cache (
              account_id, base_currency, net_liquidation, total_cash_value, settled_cash,
              available_funds, buying_power, excess_liquidity, ledger_cash_usd, actual_cash, updated_at
            )
            SELECT COALESCE({account_expr}, ?), base_currency, net_liquidation, total_cash_value, settled_cash,
                   available_funds, buying_power, excess_liquidity, ledger_cash_usd, actual_cash, COALESCE(updated_at, ?)
            FROM portfolio_summary_cache_legacy
            """
            ,
            (legacy_account_id, now),
        )
        migrated_count = conn.execute("SELECT COUNT(*) FROM portfolio_summary_cache").fetchone()[0]
        if migrated_count != copy_count:
            raise RuntimeError("portfolio_summary_cache migration row count mismatch")
    conn.execute("DROP TABLE portfolio_summary_cache_legacy")


def migrate_multi_account_portfolio_schema(conn):
    _create_ib_accounts_table(conn)
    legacy_account_id = None
    if (
        _table_exists(conn, "positions_cache")
        and not _is_multi_account_positions_schema(conn)
    ) or (
        _table_exists(conn, "portfolio_summary_cache")
        and not _is_multi_account_portfolio_summary_schema(conn)
    ):
        legacy_account_id = _resolve_legacy_account_id(conn)
        _register_legacy_account_if_needed(conn, legacy_account_id)
    _migrate_positions_cache_to_multi_account(conn, legacy_account_id)
    _migrate_portfolio_summary_cache_to_multi_account(conn, legacy_account_id)


def init_db():
    conn = get_db_connection()
    try:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS analysis_symbols (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              symbol TEXT NOT NULL UNIQUE,
              current_price REAL,
              expected_price REAL NOT NULL,
              expected_cagr REAL,
              upside REAL,
              overall_confidence REAL,
              assumptions_text TEXT,
              raw_ai_response TEXT,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS analysis_scenarios (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              analysis_symbol_id INTEGER NOT NULL,
              scenario_name TEXT NOT NULL,
              price_low REAL NOT NULL,
              price_mid REAL,
              price_high REAL NOT NULL,
              cagr_low REAL NOT NULL,
              cagr_mid REAL,
              cagr_high REAL NOT NULL,
              probability REAL NOT NULL,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL,
              FOREIGN KEY (analysis_symbol_id) REFERENCES analysis_symbols(id) ON DELETE CASCADE,
              UNIQUE(analysis_symbol_id, scenario_name)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS analysis_key_variables (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              analysis_symbol_id INTEGER NOT NULL,
              variable_text TEXT NOT NULL,
              variable_type TEXT NOT NULL,
              driver_category TEXT NOT NULL DEFAULT 'Core Driver',
              confidence REAL NOT NULL,
              importance REAL NOT NULL,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL,
              FOREIGN KEY (analysis_symbol_id) REFERENCES analysis_symbols(id) ON DELETE CASCADE
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS analysis_roots (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              symbol TEXT NOT NULL UNIQUE,
              manual_price REAL,
              manual_price_updated_at TEXT,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS analysis_versions (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              analysis_root_id INTEGER NOT NULL,
              version_number INTEGER NOT NULL,
              symbol TEXT NOT NULL,
              company_name TEXT,
              current_price REAL,
              expected_price REAL NOT NULL,
              expected_cagr REAL,
              upside REAL,
              confidence_level REAL,
              score_methodology TEXT NOT NULL DEFAULT 'legacy_directional_v1',
              assumptions_text TEXT,
              business_model_text TEXT,
              business_summary_text TEXT,
              raw_ai_response TEXT,
              core_evidence_pack_json TEXT,
              core_evidence_generated_at TEXT,
              core_evidence_model TEXT,
              core_evidence_reasoning_effort TEXT,
              core_evidence_telemetry_json TEXT,
              scenario_generation_wall_duration_ms REAL,
              source_trigger TEXT,
              created_at TEXT NOT NULL,
              FOREIGN KEY (analysis_root_id) REFERENCES analysis_roots(id) ON DELETE CASCADE,
              UNIQUE(analysis_root_id, version_number)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS analysis_version_scenarios (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              analysis_version_id INTEGER NOT NULL,
              scenario_name TEXT NOT NULL,
              price_low REAL NOT NULL,
              price_mid REAL,
              price_high REAL NOT NULL,
              cagr_low REAL NOT NULL,
              cagr_mid REAL,
              cagr_high REAL NOT NULL,
              probability REAL NOT NULL,
              created_at TEXT NOT NULL,
              FOREIGN KEY (analysis_version_id) REFERENCES analysis_versions(id) ON DELETE CASCADE,
              UNIQUE(analysis_version_id, scenario_name)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS analysis_version_key_variables (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              analysis_version_id INTEGER NOT NULL,
              variable_text TEXT NOT NULL,
              variable_type TEXT NOT NULL,
              driver_category TEXT NOT NULL DEFAULT 'Core Driver',
              confidence REAL NOT NULL,
              importance REAL NOT NULL,
              source_variable_ids_json TEXT,
              justification TEXT,
              reviewed_new_variable INTEGER,
              created_at TEXT NOT NULL,
              FOREIGN KEY (analysis_version_id) REFERENCES analysis_versions(id) ON DELETE CASCADE
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_kv_version_type_category ON analysis_version_key_variables(analysis_version_id, variable_type, driver_category)")
        conn.execute(
            """CREATE TABLE IF NOT EXISTS analysis_version_removed_variables (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              analysis_version_id INTEGER NOT NULL,
              source_variable_id INTEGER NOT NULL,
              variable_text TEXT NOT NULL,
              variable_type TEXT NOT NULL,
              driver_category TEXT NOT NULL,
              confidence REAL NOT NULL,
              importance REAL NOT NULL,
              justification TEXT NOT NULL,
              FOREIGN KEY (analysis_version_id) REFERENCES analysis_versions(id) ON DELETE CASCADE,
              UNIQUE(analysis_version_id, source_variable_id)
            )"""
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS analysis_version_scenario_passes (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              analysis_version_id INTEGER NOT NULL,
              pass_index INTEGER NOT NULL,
              raw_response_text TEXT,
              parsed_json TEXT,
              validation_status TEXT NOT NULL,
              rejection_reason TEXT,
              quality_score REAL,
              is_outlier INTEGER NOT NULL DEFAULT 0,
              telemetry_json TEXT,
              created_at TEXT NOT NULL,
              FOREIGN KEY (analysis_version_id) REFERENCES analysis_versions(id) ON DELETE CASCADE
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_scenario_passes_version ON analysis_version_scenario_passes(analysis_version_id)")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS analysis_external_scenarios (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              analysis_version_id INTEGER NOT NULL,
              title TEXT NOT NULL,
              source_notes TEXT,
              external_weight REAL NOT NULL,
              scenarios_json TEXT NOT NULL,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL,
              FOREIGN KEY (analysis_version_id) REFERENCES analysis_versions(id) ON DELETE CASCADE
            )
            """
        )
        ensure_column_exists(conn, "analysis_external_scenarios", "agent_runs_json", "TEXT")
        ensure_column_exists(conn, "analysis_external_scenarios", "core_evidence_pack_json", "TEXT")
        ensure_column_exists(conn, "analysis_external_scenarios", "agent_submission_hash", "TEXT")
        ensure_column_exists(conn, "analysis_external_scenarios", "agent_submission_preview_json", "TEXT")
        conn.execute("""CREATE UNIQUE INDEX IF NOT EXISTS idx_external_agent_submission_hash
                        ON analysis_external_scenarios(analysis_version_id, agent_submission_hash)
                        WHERE agent_submission_hash IS NOT NULL""")
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_analysis_external_scenarios_version
            ON analysis_external_scenarios(analysis_version_id)
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS analysis_final_scenario_overlays (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              analysis_version_id INTEGER NOT NULL UNIQUE,
              bakingmoney_weight REAL NOT NULL,
              external_total_weight REAL NOT NULL,
              final_scenarios_json TEXT NOT NULL,
              expected_price REAL,
              expected_cagr REAL,
              upside REAL,
              recalculated_at TEXT NOT NULL,
              is_stale INTEGER NOT NULL DEFAULT 0,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL,
              FOREIGN KEY (analysis_version_id) REFERENCES analysis_versions(id) ON DELETE CASCADE
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS analysis_key_variable_edits (
              analysis_root_id INTEGER PRIMARY KEY,
              based_on_version_id INTEGER NOT NULL,
              key_variables_json TEXT NOT NULL,
              updated_at TEXT NOT NULL,
              FOREIGN KEY (analysis_root_id) REFERENCES analysis_roots(id) ON DELETE CASCADE,
              FOREIGN KEY (based_on_version_id) REFERENCES analysis_versions(id) ON DELETE CASCADE
            )
            """
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS analysis_key_variable_review_drafts (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              analysis_root_id INTEGER NOT NULL,
              symbol TEXT NOT NULL,
              base_version_id INTEGER NOT NULL,
              methodology_version TEXT NOT NULL,
              support_calculation_version TEXT NOT NULL,
              revision INTEGER NOT NULL,
              packet_json TEXT NOT NULL,
              preflight_json TEXT NOT NULL,
              preflight_status TEXT NOT NULL,
              issue_count INTEGER NOT NULL,
              created_at TEXT NOT NULL,
              FOREIGN KEY (analysis_root_id) REFERENCES analysis_roots(id) ON DELETE CASCADE,
              FOREIGN KEY (base_version_id) REFERENCES analysis_versions(id) ON DELETE CASCADE,
              UNIQUE (analysis_root_id, base_version_id, methodology_version, revision)
            )"""
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_kv_review_drafts_root ON analysis_key_variable_review_drafts(analysis_root_id, id DESC)"
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS analysis_business_model_edits (
              analysis_root_id INTEGER PRIMARY KEY,
              based_on_version_id INTEGER NOT NULL,
              business_model_text TEXT NOT NULL,
              updated_at TEXT NOT NULL,
              FOREIGN KEY (analysis_root_id) REFERENCES analysis_roots(id) ON DELETE CASCADE,
              FOREIGN KEY (based_on_version_id) REFERENCES analysis_versions(id) ON DELETE CASCADE
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS analysis_business_summary_edits (
              analysis_root_id INTEGER PRIMARY KEY,
              based_on_version_id INTEGER NOT NULL,
              business_summary_text TEXT NOT NULL,
              updated_at TEXT NOT NULL,
              FOREIGN KEY (analysis_root_id) REFERENCES analysis_roots(id) ON DELETE CASCADE,
              FOREIGN KEY (based_on_version_id) REFERENCES analysis_versions(id) ON DELETE CASCADE
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS analysis_frontier_optionality (
              symbol TEXT PRIMARY KEY,
              frontier_optionality_score REAL NOT NULL DEFAULT 0,
              frontier_optionality_notes TEXT,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL,
              FOREIGN KEY (symbol) REFERENCES analysis_roots(symbol) ON DELETE CASCADE
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS earnings_watchpoint_sets (
              symbol TEXT PRIMARY KEY,
              generated_at TEXT NOT NULL,
              prompt_key TEXT NOT NULL,
              prompt_source TEXT,
              prompt_used TEXT,
              raw_response_json TEXT,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL,
              FOREIGN KEY (symbol) REFERENCES analysis_roots(symbol) ON DELETE CASCADE
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS earnings_watchpoints (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              symbol TEXT NOT NULL,
              key_variable_text TEXT NOT NULL,
              key_variable_type TEXT,
              watchpoints_json TEXT NOT NULL,
              display_order INTEGER NOT NULL DEFAULT 0,
              generated_at TEXT NOT NULL,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL,
              FOREIGN KEY (symbol) REFERENCES analysis_roots(symbol) ON DELETE CASCADE
            )
            """
        )
        conn.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS idx_earnings_watchpoints_symbol_variable
            ON earnings_watchpoints(symbol, key_variable_text)
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS earnings_reviews (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              symbol TEXT NOT NULL,
              company_name_snapshot TEXT,
              fiscal_year INTEGER NOT NULL,
              fiscal_quarter TEXT NOT NULL,
              release_date TEXT,
              status TEXT NOT NULL,
              thesis_snapshot_json TEXT NOT NULL,
              watchpoints_generated_at TEXT,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL,
              FOREIGN KEY (symbol) REFERENCES analysis_roots(symbol) ON DELETE CASCADE,
              UNIQUE(symbol, fiscal_year, fiscal_quarter)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS earnings_review_symbols (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              symbol TEXT NOT NULL UNIQUE,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL,
              FOREIGN KEY (symbol) REFERENCES analysis_roots(symbol) ON DELETE CASCADE
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS earnings_review_watchpoints (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              earnings_review_id INTEGER NOT NULL,
              key_variable_text TEXT NOT NULL,
              key_variable_type TEXT,
              watchpoints_json TEXT NOT NULL,
              display_order INTEGER NOT NULL DEFAULT 0,
              generated_at TEXT NOT NULL,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL,
              FOREIGN KEY (earnings_review_id) REFERENCES earnings_reviews(id) ON DELETE CASCADE
            )
            """
        )
        conn.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS idx_earnings_review_watchpoints_unique
            ON earnings_review_watchpoints(earnings_review_id, key_variable_text)
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS earnings_review_documents (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              earnings_review_id INTEGER NOT NULL,
              original_file_name TEXT NOT NULL,
              storage_path TEXT NOT NULL,
              document_type TEXT NOT NULL,
              mime_type TEXT,
              file_size INTEGER,
              uploaded_at TEXT NOT NULL,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL,
              FOREIGN KEY (earnings_review_id) REFERENCES earnings_reviews(id) ON DELETE CASCADE
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS earnings_review_watchpoint_results (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              earnings_review_id INTEGER NOT NULL,
              key_variable_text TEXT NOT NULL,
              watchpoint_text TEXT NOT NULL,
              status TEXT NOT NULL,
              result_text TEXT NOT NULL,
              analysed_at TEXT NOT NULL,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL,
              FOREIGN KEY (earnings_review_id) REFERENCES earnings_reviews(id) ON DELETE CASCADE,
              UNIQUE(earnings_review_id, key_variable_text, watchpoint_text)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS earnings_release_schedule (
              symbol TEXT PRIMARY KEY,
              release_date TEXT,
              release_timing TEXT,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL,
              FOREIGN KEY (symbol) REFERENCES analysis_roots(symbol) ON DELETE CASCADE
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS earnings_release_calendar_exclusions (
              symbol TEXT PRIMARY KEY,
              created_at TEXT NOT NULL,
              FOREIGN KEY (symbol) REFERENCES analysis_roots(symbol) ON DELETE CASCADE
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS earnings_calendar_entries (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              symbol TEXT NOT NULL,
              fiscal_year INTEGER NOT NULL,
              fiscal_quarter TEXT NOT NULL CHECK (fiscal_quarter IN ('Q1', 'Q2', 'Q3', 'Q4')),
              release_date TEXT,
              release_timing TEXT CHECK (release_timing IS NULL OR release_timing IN ('Before Open', 'After Close')),
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL,
              UNIQUE(symbol, fiscal_year, fiscal_quarter)
            )
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_earnings_calendar_entries_symbol
            ON earnings_calendar_entries(symbol)
            """
        )
        conn.execute(
            """
            INSERT INTO earnings_review_symbols (symbol, created_at, updated_at)
            SELECT DISTINCT er.symbol, ?, ?
            FROM earnings_reviews er
            WHERE NOT EXISTS (
                SELECT 1 FROM earnings_review_symbols ers WHERE ers.symbol = er.symbol
            )
            """,
            (utc_now_iso(), utc_now_iso()),
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS app_settings (
              key TEXT PRIMARY KEY,
              value TEXT NOT NULL,
              updated_at TEXT NOT NULL
            )
            """
        )
        _create_ib_accounts_table(conn)
        # Stable deployment boundary for explicitly tracked pre-existing reviews.
        # This internal setting is copied with normal SQLite backups/restores.
        conn.execute("INSERT OR IGNORE INTO app_settings(key,value,updated_at) VALUES (?,?,?)",
                     ("economic_review_rollout_at", str(time.time()), utc_now_iso()))
        action_plan_prices.init_schema(conn)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS action_plan_simulations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                account_id TEXT NOT NULL REFERENCES ib_accounts(account_id),
                name TEXT NOT NULL CHECK(length(trim(name)) BETWEEN 1 AND 200),
                additional_cash_usd REAL NOT NULL DEFAULT 0 CHECK(additional_cash_usd BETWEEN 0 AND 1000000000),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS action_plan_simulations_account ON action_plan_simulations(account_id)")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS action_plan_simulation_triggers (
                simulation_id INTEGER NOT NULL REFERENCES action_plan_simulations(id) ON DELETE CASCADE,
                symbol TEXT NOT NULL,
                buy_trigger_price REAL CHECK(buy_trigger_price > 0),
                sell_trigger_price REAL CHECK(sell_trigger_price > 0),
                sell_trigger_direction TEXT NOT NULL DEFAULT 'at_or_above' CHECK(sell_trigger_direction IN ('at_or_above','at_or_below')),
                reserve_enabled INTEGER NOT NULL DEFAULT 0 CHECK(reserve_enabled IN (0,1)),
                reserve_percentage REAL NOT NULL DEFAULT 0 CHECK(reserve_percentage BETWEEN 0 AND 100),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY(simulation_id,symbol)
            )
        """)
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS manual_execution_triggers (
              account_id TEXT NOT NULL,
              symbol TEXT NOT NULL,
              buy_trigger_price REAL,
              sell_trigger_price REAL,
              sell_trigger_direction TEXT NOT NULL DEFAULT 'at_or_above',
              reserve_enabled INTEGER NOT NULL DEFAULT 0,
              reserve_percentage REAL NOT NULL DEFAULT 0,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL,
              PRIMARY KEY (account_id, symbol)
            )
            """
        )
        _create_positions_cache_table(conn)
        _create_portfolio_summary_cache_table(conn)
        ensure_column_exists(conn, "positions_cache", "contract_key", "TEXT")
        ensure_column_exists(conn, "positions_cache", "price_status", "TEXT")
        ensure_column_exists(conn, "positions_cache", "price_source", "TEXT")
        ensure_column_exists(conn, "positions_cache", "price_last_successful_at", "TEXT")
        ensure_column_exists(conn, "positions_cache", "market_observed_at", "TEXT")
        ensure_column_exists(conn, "positions_cache", "retrieved_at", "TEXT")
        ensure_column_exists(conn, "positions_cache", "persisted_at", "TEXT")
        ensure_column_exists(conn, "positions_cache", "acquisition_kind", "TEXT")
        ensure_column_exists(conn, "positions_cache", "price_warning", "TEXT")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS thesis_review_alerts (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              symbol TEXT NOT NULL,
              company_name TEXT,
              alert_type TEXT NOT NULL,
              status TEXT NOT NULL DEFAULT 'New',
              event_date TEXT,
              event_summary TEXT NOT NULL,
              impact_summary TEXT NOT NULL,
              affected_variables_json TEXT NOT NULL,
              event_sources_json TEXT,
              search_cutoff_used TEXT,
              suggested_action TEXT,
              prompt_used TEXT,
              raw_response_json TEXT,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS recent_event_checks (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              symbol TEXT NOT NULL,
              checked_at TEXT NOT NULL,
              cutoff_used TEXT,
              alerts_created_count INTEGER NOT NULL DEFAULT 0,
              events_found_count INTEGER NOT NULL DEFAULT 0
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_event_checks_symbol_date ON recent_event_checks(symbol, checked_at DESC)")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS analysis_momentum_snapshots (
              symbol TEXT PRIMARY KEY,
              benchmark_symbol TEXT,
              duration TEXT,
              momentum_score REAL,
              momentum_label TEXT,
              extension_risk REAL,
              extension_label TEXT,
              momentum_status TEXT,
              warning TEXT,
              bars INTEGER,
              first_date TEXT,
              last_date TEXT,
              latest_close REAL,
              trend_score REAL,
              relative_strength_score REAL,
              volume_score REAL,
              price_structure_score REAL,
              metrics_json TEXT,
              components_json TEXT,
              updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS idx_alerts_dedupe
            ON thesis_review_alerts(symbol, alert_type, event_summary, impact_summary)
            """
        )
        ensure_column_exists(conn, "thesis_review_alerts", "event_sources_json", "TEXT")
        ensure_column_exists(conn, "thesis_review_alerts", "search_cutoff_used", "TEXT")
        ensure_column_exists(conn, "analysis_symbols", "company_name", "TEXT")
        ensure_column_exists(conn, "analysis_symbols", "business_model_text", "TEXT")
        ensure_column_exists(conn, "analysis_symbols", "business_summary_text", "TEXT")
        ensure_column_exists(conn, "analysis_symbols", "expected_cagr", "REAL")
        ensure_column_exists(conn, "analysis_versions", "expected_cagr", "REAL")
        ensure_column_exists(conn, "analysis_versions", "score_methodology", "TEXT NOT NULL DEFAULT 'legacy_directional_v1'")
        ensure_column_exists(conn, "analysis_roots", "manual_price", "REAL")
        ensure_column_exists(conn, "analysis_roots", "manual_price_updated_at", "TEXT")
        ensure_column_exists(conn, "analysis_roots", "last_version_number", "INTEGER NOT NULL DEFAULT 0")
        conn.execute("""UPDATE analysis_roots SET last_version_number = MAX(last_version_number,
            COALESCE((SELECT MAX(version_number) FROM analysis_versions WHERE analysis_root_id = analysis_roots.id), 0))""")
        ensure_column_exists(conn, "analysis_versions", "core_evidence_pack_json", "TEXT")
        ensure_column_exists(conn, "analysis_versions", "core_evidence_generated_at", "TEXT")
        ensure_column_exists(conn, "analysis_versions", "core_evidence_model", "TEXT")
        ensure_column_exists(conn, "analysis_versions", "core_evidence_reasoning_effort", "TEXT")
        ensure_column_exists(conn, "analysis_versions", "core_evidence_telemetry_json", "TEXT")
        ensure_column_exists(conn, "analysis_versions", "scenario_generation_wall_duration_ms", "REAL")
        ensure_column_exists(conn, "analysis_versions", "agent_submission_hash", "TEXT")
        ensure_column_exists(conn, "analysis_versions", "agent_submission_preview_json", "TEXT")
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_analysis_agent_submission_hash ON analysis_versions(analysis_root_id, agent_submission_hash) WHERE agent_submission_hash IS NOT NULL")
        ensure_column_exists(conn, "analysis_scenarios", "price_mid", "REAL")
        ensure_column_exists(conn, "analysis_scenarios", "cagr_mid", "REAL")
        ensure_column_exists(conn, "analysis_version_scenarios", "price_mid", "REAL")
        ensure_column_exists(conn, "analysis_version_scenarios", "cagr_mid", "REAL")
        ensure_column_exists(conn, "analysis_version_scenario_passes", "telemetry_json", "TEXT")
        ensure_column_exists(conn, "analysis_key_variables", "driver_category", "TEXT NOT NULL DEFAULT 'Core Driver'")
        ensure_column_exists(conn, "analysis_version_key_variables", "driver_category", "TEXT NOT NULL DEFAULT 'Core Driver'")
        ensure_column_exists(conn, "analysis_version_key_variables", "source_variable_ids_json", "TEXT")
        ensure_column_exists(conn, "analysis_version_key_variables", "justification", "TEXT")
        ensure_column_exists(conn, "analysis_version_key_variables", "reviewed_new_variable", "INTEGER")
        ensure_column_exists(conn, "analysis_key_variable_edits", "removed_variables_json", "TEXT")
        ensure_column_exists(conn, "portfolio_summary_cache", "ledger_cash_usd", "REAL")
        ensure_column_exists(conn, "portfolio_summary_cache", "actual_cash", "REAL")
        migrate_multi_account_portfolio_schema(conn)
        migrate_legacy_default_prompt_templates(conn)

        has_roots = conn.execute("SELECT 1 FROM analysis_roots LIMIT 1").fetchone()
        if not has_roots:
            legacy_rows = conn.execute(
                """
                SELECT id, symbol, company_name, current_price, expected_price, expected_cagr, upside, overall_confidence,
                       assumptions_text, business_model_text, business_summary_text, raw_ai_response,
                       created_at, updated_at
                FROM analysis_symbols
                ORDER BY symbol ASC
                """
            ).fetchall()

            for row in legacy_rows:
                root_created_at = row["created_at"] or utc_now_iso()
                root_updated_at = row["updated_at"] or root_created_at
                conn.execute(
                    "INSERT INTO analysis_roots (symbol, created_at, updated_at) VALUES (?, ?, ?)",
                    (row["symbol"], root_created_at, root_updated_at),
                )
                root_id = conn.execute("SELECT id FROM analysis_roots WHERE symbol = ?", (row["symbol"],)).fetchone()["id"]
                conn.execute(
                    """
                    INSERT INTO analysis_versions (
                        analysis_root_id, version_number, symbol, company_name, current_price, expected_price, expected_cagr,
                        upside, confidence_level, assumptions_text, business_model_text, business_summary_text,
                        raw_ai_response, source_trigger, created_at
                    ) VALUES (?, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'legacy_migration', ?)
                    """,
                    (
                        root_id,
                        row["symbol"],
                        row["company_name"],
                        row["current_price"],
                        row["expected_price"],
                        row["expected_cagr"],
                        row["upside"],
                        row["overall_confidence"],
                        row["assumptions_text"],
                        row["business_model_text"],
                        row["business_summary_text"],
                        row["raw_ai_response"],
                        root_created_at,
                    ),
                )
                version_id = conn.execute(
                    "SELECT id FROM analysis_versions WHERE analysis_root_id = ? AND version_number = 1",
                    (root_id,),
                ).fetchone()["id"]

                legacy_scenarios = conn.execute(
                    """
                    SELECT scenario_name, price_low, price_mid, price_high, cagr_low, cagr_mid, cagr_high, probability, created_at
                    FROM analysis_scenarios
                    WHERE analysis_symbol_id = ?
                    ORDER BY id ASC
                    """,
                    (row["id"],),
                ).fetchall()
                for scenario in legacy_scenarios:
                    enriched_scenario = enrich_scenario_with_midpoints(
                        {
                            "scenario_name": scenario["scenario_name"],
                            "price_low": scenario["price_low"],
                            "price_mid": scenario["price_mid"],
                            "price_high": scenario["price_high"],
                            "cagr_low": scenario.get("cagr_low"),
                            "cagr_mid": scenario.get("cagr_mid"),
                            "cagr_high": scenario.get("cagr_high"),
                            "probability": scenario["probability"],
                        },
                        current_price=row["current_price"],
                    )
                    conn.execute(
                        """
                        INSERT INTO analysis_version_scenarios (
                            analysis_version_id, scenario_name, price_low, price_mid, price_high, cagr_low,
                            cagr_mid, cagr_high, probability, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            version_id,
                            enriched_scenario["scenario_name"],
                            enriched_scenario["price_low"],
                            enriched_scenario.get("price_mid"),
                            enriched_scenario["price_high"],
                            enriched_scenario.get("cagr_low"),
                            enriched_scenario.get("cagr_mid"),
                            enriched_scenario.get("cagr_high"),
                            enriched_scenario["probability"],
                            scenario["created_at"] or root_created_at,
                        ),
                    )

                legacy_variables = conn.execute(
                    """
                    SELECT variable_text, variable_type, COALESCE(driver_category, 'Core Driver') AS driver_category, confidence, importance, created_at
                    FROM analysis_key_variables
                    WHERE analysis_symbol_id = ?
                    ORDER BY id ASC
                    """,
                    (row["id"],),
                ).fetchall()
                for variable in legacy_variables:
                    conn.execute(
                        """
                        INSERT INTO analysis_version_key_variables (
                            analysis_version_id, variable_text, variable_type, driver_category, confidence,
                            importance, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            version_id,
                            variable["variable_text"],
                            variable["variable_type"],
                            variable["driver_category"],
                            variable["confidence"],
                            variable["importance"],
                            variable["created_at"] or root_created_at,
                        ),
                    )
        migrate_legacy_earnings_release_calendar(conn)
        conn.commit()
    finally:
        conn.close()



MOMENTUM_DEFAULT_BENCHMARK = "QQQ"
MOMENTUM_DEFAULT_DURATION = "1 Y"


@on_tws_worker
def fetch_historical_daily_bars(symbol, duration=MOMENTUM_DEFAULT_DURATION):
    """Fetch daily historical TRADES bars from TWS/IBKR for deterministic momentum."""
    normalized_symbol = normalize_symbol(symbol)
    if not normalized_symbol:
        raise ValueError("symbol is required")
    ensure_event_loop()
    from ib_insync import Stock

    ib = get_ib_connection()
    contract = Stock(normalized_symbol, "SMART", "USD")
    qualified = ib.qualifyContracts(contract)
    request_contract = qualified[0] if qualified else contract
    bars = ib.reqHistoricalData(
        request_contract,
        endDateTime="",
        durationStr=duration or MOMENTUM_DEFAULT_DURATION,
        barSizeSetting="1 day",
        whatToShow="TRADES",
        useRTH=True,
        formatDate=1,
        keepUpToDate=False,
    )
    return [
        {
            "date": getattr(bar, "date", None),
            "open": safe_number(getattr(bar, "open", None)),
            "high": safe_number(getattr(bar, "high", None)),
            "low": safe_number(getattr(bar, "low", None)),
            "close": safe_number(getattr(bar, "close", None)),
            "volume": safe_number(getattr(bar, "volume", None)),
        }
        for bar in bars
    ]


def save_momentum_snapshot(conn, symbol, benchmark_symbol, duration, snapshot):
    now = utc_now_iso()
    metrics = snapshot.get("metrics") or {}
    components = snapshot.get("components") or {}
    conn.execute(
        """
        INSERT INTO analysis_momentum_snapshots (
          symbol, benchmark_symbol, duration, momentum_score, momentum_label, extension_risk, extension_label,
          momentum_status, warning, bars, first_date, last_date, latest_close, trend_score,
          relative_strength_score, volume_score, price_structure_score, metrics_json, components_json, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(symbol) DO UPDATE SET
          benchmark_symbol=excluded.benchmark_symbol,
          duration=excluded.duration,
          momentum_score=excluded.momentum_score,
          momentum_label=excluded.momentum_label,
          extension_risk=excluded.extension_risk,
          extension_label=excluded.extension_label,
          momentum_status=excluded.momentum_status,
          warning=excluded.warning,
          bars=excluded.bars,
          first_date=excluded.first_date,
          last_date=excluded.last_date,
          latest_close=excluded.latest_close,
          trend_score=excluded.trend_score,
          relative_strength_score=excluded.relative_strength_score,
          volume_score=excluded.volume_score,
          price_structure_score=excluded.price_structure_score,
          metrics_json=excluded.metrics_json,
          components_json=excluded.components_json,
          updated_at=excluded.updated_at
        """,
        (
            normalize_symbol(symbol),
            normalize_symbol(benchmark_symbol),
            duration,
            snapshot.get("momentum_score"),
            snapshot.get("momentum_label"),
            snapshot.get("extension_risk"),
            snapshot.get("extension_label"),
            snapshot.get("momentum_status"),
            snapshot.get("warning"),
            metrics.get("bars"),
            metrics.get("first_date"),
            metrics.get("last_date"),
            metrics.get("latest_close"),
            components.get("trend_score"),
            components.get("relative_strength_score"),
            components.get("volume_score"),
            components.get("price_structure_score"),
            json.dumps(metrics),
            json.dumps(components),
            now,
        ),
    )
    return now


def summarize_momentum_snapshot(symbol, snapshot, updated_at):
    return {
        "symbol": normalize_symbol(symbol),
        "momentum_score": snapshot.get("momentum_score"),
        "momentum_label": snapshot.get("momentum_label"),
        "extension_risk": snapshot.get("extension_risk"),
        "extension_label": snapshot.get("extension_label"),
        "momentum_status": snapshot.get("momentum_status"),
        "warning": snapshot.get("warning"),
        "updated_at": updated_at,
    }


@on_tws_worker
def fetch_ib_prices(symbols, return_details=False, require_fresh_symbols=None):
    prices = {symbol: None for symbol in symbols}
    warnings = {symbol: None for symbol in symbols}
    price_sources = {symbol: None for symbol in symbols}
    diagnostics = {symbol: None for symbol in symbols}
    fresh_quote_symbols = set()
    reference_contracts, market_references = {}, {}
    if not symbols:
        return {"prices": prices, "warnings": warnings, "price_sources": price_sources, "diagnostics": diagnostics, "skipped_symbols": []} if return_details else (prices, warnings)
    ensure_event_loop()
    from ib_insync import Stock

    try:
        ib = get_ib_connection()
    except Exception:
        logger.exception("Unable to connect to IBKR/TWS for prices")
        for symbol in symbols:
            warnings[symbol] = {
                "symbol": symbol,
                "reason": NO_PRICE_WARNING,
                "error_code": None,
                "message": "IBKR/TWS connection unavailable",
                "severity": "error",
                "fatal": False,
                "source": "tws_unavailable",
            }
            diagnostics[symbol] = warnings[symbol]
        skipped_symbols = [make_price_skip_detail(symbol, warnings[symbol]) for symbol in symbols]
        if return_details:
            return {"prices": prices, "warnings": warnings, "price_sources": price_sources, "diagnostics": diagnostics, "skipped_symbols": skipped_symbols}
        return prices, {symbol: detail["reason"] for symbol, detail in warnings.items()}

    try:
        position_contracts_by_symbol = {}
        portfolio_price_by_symbol = {}
        try:
            for position in ib.positions():
                contract = getattr(position, "contract", None)
                contract_symbol = normalize_symbol(getattr(contract, "symbol", None))
                if contract and contract_symbol and contract_symbol not in position_contracts_by_symbol:
                    position_contracts_by_symbol[contract_symbol] = contract
        except Exception:
            position_contracts_by_symbol = {}
        try:
            for item in ib.portfolio():
                contract = getattr(item, "contract", None)
                symbol = normalize_symbol(getattr(contract, "symbol", None))
                market_price = normalize_market_price(getattr(item, "marketPrice", None))
                if symbol and market_price is not None:
                    portfolio_price_by_symbol[symbol] = market_price
        except Exception:
            portfolio_price_by_symbol = {}

        contracts = [
            position_contracts_by_symbol.get(symbol, Stock(symbol, "SMART", "USD"))
            for symbol in symbols
        ]
        qualified = ib.qualifyContracts(*contracts) if contracts else []
        qualified_at = utc_now_iso()
        for symbol in symbols:
            matches = [c for c in qualified or [] if normalize_symbol(getattr(c, 'symbol', None)) == symbol
                       and getattr(c, 'secType', None) == 'STK' and getattr(c, 'currency', None) == 'USD'
                       and (safe_number(getattr(c, 'conId', None)) or 0) > 0]
            if len(matches) == 1:
                reference_contracts[symbol] = dict(symbol=symbol,
                    contract_key=market_data_contract_key(matches[0]), security_type='STK', currency='USD',
                    qualified_at=qualified_at, provider_profile=active_profile.get())
        symbol_by_conid = {
            getattr(contract, "conId", None): symbol
            for symbol, contract in zip(symbols, contracts)
            if getattr(contract, "conId", None)
        }

        if qualified:
            fresh_keys = {
                market_data_contract_key(contract) for contract in qualified
                if normalize_symbol(getattr(contract, "symbol", None)) in (require_fresh_symbols or ())
            }
            price_observations = (_DirectPriceRefreshObservations(required_contract_keys=fresh_keys)
                                  if fresh_keys else None)
            tickers, request_diagnostics = request_ib_tickers_batched(
                ib,
                qualified,
                purpose="price_fetch",
                **({"quote_observations": price_observations} if price_observations else {}),
            )
            for ticker in tickers:
                contract = getattr(ticker, "contract", None)
                conid = getattr(contract, "conId", None)
                symbol = symbol_by_conid.get(conid)
                if not symbol:
                    symbol = normalize_symbol(getattr(contract, "symbol", None))
                if not symbol:
                    continue

                price = extract_price(ticker)
                prices[symbol] = price
                if (price is not None and price_observations
                        and price_observations.requires(market_data_contract_key(contract))
                        and price_observations.ready(ticker, market_data_contract_key(contract))):
                    fresh_quote_symbols.add(symbol)
                if symbol in request_diagnostics:
                    diagnostics[symbol] = request_diagnostics[symbol]
                if price is not None:
                    warnings[symbol] = None
                    if isinstance(request_diagnostics.get(symbol), dict) and request_diagnostics[symbol].get("delayed"):
                        price_sources[symbol] = "delayed_market_data"
                    else:
                        price_sources[symbol] = _ticker_price_source(ticker, price) or "market_data"
                    identity = reference_contracts.get(symbol)
                    if (identity and market_data_contract_key(contract) == identity['contract_key']
                            and normalize_symbol(getattr(contract, 'symbol', None)) == symbol
                            and getattr(contract, 'secType', None) == 'STK'
                            and getattr(contract, 'currency', None) == 'USD'
                            and not (request_diagnostics.get(symbol) or {}).get('fatal')
                            and (safe_number(getattr(ticker, 'halted', None)) or 0) <= 0):
                        data_type = getattr(ticker, 'marketDataType', None)
                        source = _ticker_price_source(ticker, price) or 'market_data'
                        diagnostic = request_diagnostics.get(symbol) or {}
                        delayed = data_type in (3,4) or bool(diagnostic.get('delayed'))
                        frozen = data_type in (2,4)
                        prefix = 'delayed_frozen_' if delayed and frozen else 'delayed_' if delayed else 'frozen_' if frozen else ''
                        market_time, usable_time = price_observations.selected_price_time(
                            ticker,identity['contract_key'],source,price) if price_observations else (None,True)
                        if usable_time:
                            market_references[symbol] = dict(identity, price=price, price_source=prefix+source,
                                retrieved_at=utc_now_iso(), market_observed_at=market_time.isoformat() if market_time else None,
                                delayed=delayed, frozen=frozen,
                                acquisition_kind=price_observations.acquisition_kind(ticker,identity['contract_key'],
                                    prefix+source,diagnostic,selected_price=price) if price_observations else None)
                elif symbol in request_diagnostics:
                    warnings[symbol] = request_diagnostics[symbol]
                if price is None:
                    raw_market_price = safe_number(ticker.marketPrice()) if hasattr(ticker, "marketPrice") else None
                    raw_last = safe_number(getattr(ticker, "last", None))
                    raw_close = safe_number(getattr(ticker, "close", None))
                    raw_prev_close = safe_number(getattr(ticker, "prevClose", None))
                    for invalid_candidate in (raw_market_price, raw_last, raw_close, raw_prev_close):
                        if invalid_candidate is not None and invalid_candidate <= 0:
                            logger.info("Ignoring invalid TWS price symbol=%s price=%s", symbol, invalid_candidate)
                    logger.info("Keeping previous valid price for symbol=%s", symbol)
                    if warnings[symbol] is None:
                        warnings[symbol] = {
                            "symbol": symbol,
                            "reason": "No valid market price returned before timeout",
                            "error_code": None,
                            "message": "No marketPrice, last, close, or previous close available",
                            "severity": "warning",
                            "fatal": False,
                            "source": "market_data_timeout",
                        }
                    diagnostics[symbol] = warnings[symbol]

        for symbol in symbols:
            if prices[symbol] is None and portfolio_price_by_symbol.get(symbol) is not None:
                prices[symbol] = portfolio_price_by_symbol[symbol]
                price_sources[symbol] = "portfolio_market_price_fallback"
                warnings[symbol] = None
            if prices[symbol] is None and warnings[symbol] is None:
                warnings[symbol] = {
                    "symbol": symbol,
                    "reason": "No valid market price returned before timeout",
                    "error_code": None,
                    "message": "No marketPrice, last, close, or previous close available",
                    "severity": "warning",
                    "fatal": False,
                    "source": "market_data_timeout",
                }
                diagnostics[symbol] = warnings[symbol]
    except Exception:
        logger.exception("Unable to fetch IBKR prices")
        for symbol in symbols:
            warnings[symbol] = {
                "symbol": symbol,
                "reason": NO_PRICE_WARNING,
                "error_code": None,
                "message": "IBKR/TWS price fetch failed",
                "severity": "error",
                "fatal": False,
                "source": "fetch_exception",
            }
            diagnostics[symbol] = warnings[symbol]

    skipped_symbols = [make_price_skip_detail(symbol, warnings[symbol]) for symbol in symbols if prices.get(symbol) is None]
    if return_details:
        return {
            "prices": prices,
            "warnings": warnings,
            "price_sources": price_sources,
            "fresh_quote_symbols": sorted(fresh_quote_symbols),
            "diagnostics": diagnostics,
            "skipped_symbols": skipped_symbols,
            "reference_contracts": reference_contracts,
            "market_references": market_references,
        }
    return prices, {symbol: (detail.get("reason") if isinstance(detail, dict) else detail) for symbol, detail in warnings.items()}


@on_tws_worker
def fetch_latest_historical_close(symbol, *, reference_contract=None):
    """Return a close, or a contract-bound sizing reference when explicitly requested."""
    normalized_symbol = normalize_symbol(symbol)
    if not normalized_symbol:
        return None, {"reason": "Invalid symbol", "message": "Symbol could not be normalized"}
    ensure_event_loop()
    from ib_insync import Stock

    try:
        ib = get_ib_connection()
        contracts = ib.qualifyContracts(Stock(normalized_symbol, "SMART", "USD"))
        if not contracts:
            return None, {"reason": "Contract not found", "message": "Unable to qualify contract for historical close fallback"}
        if reference_contract is not None:
            if (reference_contract.get('symbol') != normalized_symbol
                    or reference_contract.get('security_type') != 'STK'
                    or reference_contract.get('currency') != 'USD'
                    or len(contracts) != 1
                    or normalize_symbol(getattr(contracts[0], 'symbol', None)) != normalized_symbol
                    or getattr(contracts[0], 'secType', None) != 'STK'
                    or getattr(contracts[0], 'currency', None) != 'USD'
                    or (safe_number(getattr(contracts[0], 'conId', None)) or 0) <= 0
                    or market_data_contract_key(contracts[0]) != reference_contract.get('contract_key')):
                return None, {'reason':'Historical contract does not match the qualified cash-equivalent contract'}
        qualified_at = utc_now_iso()
        bars = ib.reqHistoricalData(
            contracts[0],
            endDateTime="",
            durationStr="5 D",
            barSizeSetting="1 day",
            whatToShow="TRADES",
            useRTH=True,
            formatDate=1,
            keepUpToDate=False,
        )
        for bar in reversed(list(bars or [])):
            close = normalize_market_price(getattr(bar, "close", None))
            if close is not None:
                if reference_contract is not None:
                    period = getattr(bar, 'date', None)
                    period = period.isoformat() if hasattr(period, 'isoformat') else str(period or 'unknown period')
                    return dict(symbol=normalized_symbol,contract_key=market_data_contract_key(contracts[0]),
                        security_type='STK',currency='USD',qualified_at=qualified_at,provider_profile=active_profile.get(),
                        price=close,price_source='historical_daily_close_fallback',retrieved_at=utc_now_iso(),
                        market_observed_at=None,acquisition_kind='snapshot',frozen=True,
                        price_warning=f'Historical daily close for {period}; intraday market time is unknown.'), None
                return close, None
        return None, {"reason": "No valid historical close returned", "message": "Historical daily bars did not include a valid close"}
    except Exception as exc:
        logger.info("Historical close fallback failed symbol=%s error=%s", normalized_symbol, exc)
        return None, {"reason": "Historical close fallback failed", "message": str(exc)}


@on_tws_worker
def resolve_company_profile_from_tws(symbol):
    """Resolve deterministic company identity from IBKR contract details."""
    ensure_event_loop()
    from ib_insync import Stock

    profile = {
        "symbol": symbol,
        "company_name": None,
        "industry": None,
        "category": None,
        "subcategory": None,
    }

    try:
        ib = get_ib_connection()
        contract = Stock(symbol, "SMART", "USD")
        qualified = ib.qualifyContracts(contract)
        if not qualified:
            logger.info("Company resolution failed for %s (no qualified contract)", symbol)
            return profile

        # Use the first qualified primary match from IBKR.
        details = ib.reqContractDetails(qualified[0])
        if not details:
            logger.info("Company resolution failed for %s (no contract details)", symbol)
            return profile

        detail = details[0]
        company_name = (
            getattr(detail, "longName", None)
            or getattr(detail, "companyName", None)
            or getattr(getattr(detail, "contract", None), "localSymbol", None)
            or getattr(getattr(detail, "contract", None), "symbol", None)
        )

        source = "longName" if getattr(detail, "longName", None) else (
            "companyName" if getattr(detail, "companyName", None) else "contract fallback"
        )

        if company_name and isinstance(company_name, str):
            profile["company_name"] = company_name.strip()
        profile["industry"] = getattr(detail, "industry", None)
        profile["category"] = getattr(detail, "category", None)
        profile["subcategory"] = getattr(detail, "subcategory", None)

        if profile["company_name"]:
            logger.info(
                "Resolved company profile for %s company_name=%s source=%s",
                symbol,
                profile["company_name"],
                source,
            )
        else:
            logger.info("Company resolution returned empty name for %s", symbol)
    except Exception as exc:
        logger.info("Company resolution unavailable for %s (%s)", symbol, exc)

    return profile


def build_analysis_prompt(symbol, current_price=None, template=None, company_name="", business_model="", business_summary="", key_variables=None):
    base_template = template if template is not None else DEFAULT_PROMPT_SCENARIOS
    context = build_prompt_context(
        symbol=symbol,
        price=current_price,
        company_name=company_name,
        business_model=business_model,
        business_summary=business_summary,
        key_variables=key_variables,
    )
    return render_prompt_template(base_template, context)


def build_scenario_generation_prompt(symbol, current_price=None, template=None, company_name="", business_model="", business_summary="", key_variables=None, core_evidence_pack=None):
    base_template = template if template is not None else DEFAULT_PROMPT_SCENARIOS
    context = build_prompt_context(
        symbol=symbol,
        price=current_price,
        company_name=company_name,
        business_model=business_model,
        business_summary=business_summary,
        key_variables=key_variables,
        core_evidence_pack=core_evidence_pack,
    )
    return render_scenario_prompt(base_template, context)


def _extract_output_text(raw):
    output_text = raw.get("output_text")
    if output_text:
        return output_text

    for item in raw.get("output", []):
        for content in item.get("content", []):
            if content.get("type") in ("output_text", "text") and content.get("text"):
                return content["text"]
    return None


def build_openai_tools(tool_type=None):
    selected_tool_type = tool_type or OPENAI_WEB_SEARCH_TOOL_CANDIDATES[0]
    return [{"type": selected_tool_type}]


def build_openai_request_body(prompt_text, json_schema, reasoning_effort, supports_temperature, temperature, tool_type=None, model=None):
    request_model = model or OPENAI_MODEL
    body = {
        "model": request_model,
        "input": [
            {
                "role": "system",
                "content": [
                    {
                        "type": "input_text",
                        "text": "You are a disciplined equity analyst. Produce company-specific, realistic, and concise analysis. Avoid generic filler and focus on the few business drivers that matter most.",
                    }
                ],
            },
            {
                "role": "user",
                "content": [{"type": "input_text", "text": prompt_text}],
            },
        ],
        "reasoning": {"effort": reasoning_effort},
        "text": {"format": {"type": "json_schema", "name": json_schema["name"], "schema": json_schema["schema"], "strict": True}},
        "tools": build_openai_tools(tool_type),
    }
    if supports_temperature:
        body["temperature"] = temperature
    return body


def _looks_like_unsupported_web_tool_error(response_text):
    if not response_text:
        return False
    lower = response_text.lower()
    return "tool" in lower and ("unsupported" in lower or "unknown" in lower or "invalid" in lower) and "web_search" in lower


def get_ai_step_timeout(step_name, attempt=1):
    override = OPENAI_STEP_TIMEOUT_OVERRIDES.get(step_name, {})
    if attempt in override:
        return max(10.0, float(override[attempt]))
    if step_name in {"recent_event_check", "recent_event_candidates"}:
        return max(10.0, OPENAI_RECENT_EVENT_REQUEST_TIMEOUT_SECONDS)
    return max(10.0, OPENAI_REQUEST_TIMEOUT_SECONDS)


def get_openai_timeout_seconds_for_step(step_name):
    # Backward compatible shim.
    return get_ai_step_timeout(step_name, attempt=1)


class OpenAITelemetryError(RuntimeError):
    def __init__(self, message, telemetry=None):
        super().__init__(message)
        self.telemetry = telemetry or {}


def _finite_number_or_none(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)) and math.isfinite(float(value)):
        return value
    return None


def _nested_usage_number(data, *paths):
    if not isinstance(data, dict):
        return None
    for path in paths:
        current = data
        for key in path:
            if not isinstance(current, dict) or key not in current:
                current = None
                break
            current = current[key]
        value = _finite_number_or_none(current)
        if value is not None:
            return value
    return None


def extract_openai_usage_telemetry(raw):
    usage = raw.get("usage") if isinstance(raw, dict) else {}
    if not isinstance(usage, dict):
        usage = {}
    return {
        "input_tokens": _nested_usage_number(usage, ("input_tokens",)),
        "cached_input_tokens": _nested_usage_number(
            usage,
            ("input_tokens_details", "cached_tokens"),
            ("input_tokens_details", "cached_input_tokens"),
            ("cached_input_tokens",),
        ),
        "cache_write_tokens": _nested_usage_number(
            usage,
            ("input_tokens_details", "cache_write_tokens"),
            ("input_tokens_details", "cache_write_input_tokens"),
            ("cache_write_tokens",),
        ),
        "output_tokens": _nested_usage_number(usage, ("output_tokens",)),
        "reasoning_tokens": _nested_usage_number(
            usage,
            ("output_tokens_details", "reasoning_tokens"),
            ("reasoning_tokens",),
        ),
        "total_tokens": _nested_usage_number(usage, ("total_tokens",)),
    }


def count_openai_web_search_calls(raw):
    if not isinstance(raw, dict):
        return 0

    def is_web_search_item(item):
        if not isinstance(item, dict):
            return False
        for key in ("type", "name", "tool_name"):
            value = item.get(key)
            if isinstance(value, str) and "web_search" in value.lower():
                return True
        return False

    def walk(value):
        if isinstance(value, dict):
            if is_web_search_item(value):
                return 1
            return sum(walk(child) for child in value.values())
        if isinstance(value, list):
            return sum(walk(child) for child in value)
        return 0

    return walk(raw.get("output", []))


def build_openai_step_telemetry(step_name, raw=None, status="completed", duration_ms=None, retry_count=0, error=None, model=None, reasoning_effort=None):
    request_model = model or OPENAI_MODEL
    request_reasoning_effort = normalize_reasoning_effort(reasoning_effort or OPENAI_REASONING_EFFORT)
    telemetry = {
        "step_name": step_name,
        "model": request_model,
        "reasoning_effort": request_reasoning_effort,
        "status": status,
        "duration_ms": duration_ms,
        "retry_count": retry_count,
        "web_search_call_count": count_openai_web_search_calls(raw),
        **extract_openai_usage_telemetry(raw or {}),
    }
    if error:
        telemetry["error"] = str(error)
    return telemetry


def _format_log_value(value):
    if value is None:
        return "-"
    return value


def _format_log_duration(duration_ms):
    if _finite_number_or_none(duration_ms) is None:
        return "-"
    return f"{duration_ms / 1000.0:.1f}s"


def log_openai_step_completion(step_name, telemetry):
    logger.info(
        "Completed AI step=%s model=%s duration=%s input_tokens=%s cached_tokens=%s output_tokens=%s reasoning_tokens=%s web_searches=%s retries=%s",
        step_name,
        telemetry.get("model") or "-",
        _format_log_duration(telemetry.get("duration_ms")),
        _format_log_value(telemetry.get("input_tokens")),
        _format_log_value(telemetry.get("cached_input_tokens")),
        _format_log_value(telemetry.get("output_tokens")),
        _format_log_value(telemetry.get("reasoning_tokens")),
        _format_log_value(telemetry.get("web_search_call_count")),
        _format_log_value(telemetry.get("retry_count")),
    )


def log_openai_step_failure(step_name, telemetry):
    logger.warning(
        "Failed AI step=%s model=%s duration=%s retries=%s error=%s",
        step_name,
        telemetry.get("model") or "-",
        _format_log_duration(telemetry.get("duration_ms")),
        _format_log_value(telemetry.get("retry_count")),
        telemetry.get("error") or "-",
    )


def request_ai_step_with_telemetry(step_name, prompt_text, json_schema, attempt=1, model=None, reasoning_effort=None):
    request_model = model or OPENAI_MODEL
    temperature = parse_temperature(OPENAI_TEMPERATURE_RAW)
    request_reasoning_effort = normalize_reasoning_effort(reasoning_effort or OPENAI_REASONING_EFFORT)
    supports_temperature = model_supports_temperature(request_model)
    started_at = time.monotonic()

    report_progress(f"Starting AI step {step_name}, attempt {attempt}")
    logger.info(
        "Starting AI step=%s model=%s temp=%s reasoning=%s",
        step_name,
        request_model,
        f"{temperature:.2f}" if supports_temperature else "omitted",
        request_reasoning_effort,
    )

    tool_candidates = list(OPENAI_WEB_SEARCH_TOOL_CANDIDATES)
    last_exc = None
    request_timeout_seconds = get_ai_step_timeout(step_name, attempt=attempt)

    for idx, tool_type in enumerate(tool_candidates):
        body = build_openai_request_body(
            prompt_text,
            json_schema,
            request_reasoning_effort,
            supports_temperature,
            temperature,
            tool_type=tool_type,
            model=request_model,
        )
        logger.info("OpenAI Analysis request includes web search tool")
        logger.info("OpenAI web search tool type: %s", tool_type)
        logger.info(
            "OpenAI request timeout seconds for step=%s attempt=%s: %.1f",
            step_name,
            attempt,
            request_timeout_seconds,
        )

        request = Request(
            "https://api.openai.com/v1/responses",
            data=json.dumps(body).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {OPENAI_API_KEY}",
                "Content-Type": "application/json",
            },
            method="POST",
        )

        try:
            with urlopen(request, timeout=request_timeout_seconds) as response:
                raw = json.loads(response.read().decode("utf-8"))
            output_text = _extract_output_text(raw)
            if not output_text:
                raise RuntimeError(f"AI step {step_name} response did not contain output text")

            payload = extract_json_payload(output_text)
            telemetry = build_openai_step_telemetry(
                step_name,
                raw=raw,
                status="completed",
                duration_ms=round((time.monotonic() - started_at) * 1000),
                retry_count=idx,
                model=request_model,
                reasoning_effort=request_reasoning_effort,
            )
            log_openai_step_completion(step_name, telemetry)
            report_progress(f"Completed AI step {step_name}")
            return payload, telemetry
        except HTTPError as exc:
            response_text = ""
            try:
                response_text = exc.read().decode("utf-8")
            except Exception:
                response_text = ""

            last_exc = RuntimeError(
                f"OpenAI request failed on step {step_name} with status {getattr(exc, 'code', 'unknown')}: {response_text[:400]}"
            )

            can_retry = idx < len(tool_candidates) - 1 and _looks_like_unsupported_web_tool_error(response_text)
            if can_retry:
                logger.warning(
                    "OpenAI web-search tool type unsupported (%s). Retrying with %s",
                    tool_type,
                    tool_candidates[idx + 1],
                )
                continue

            if _looks_like_unsupported_web_tool_error(response_text):
                logger.error("OpenAI web-search tool type appears unsupported: %s", tool_type)
            telemetry = build_openai_step_telemetry(
                step_name,
                status="failed",
                duration_ms=round((time.monotonic() - started_at) * 1000),
                retry_count=idx,
                error=last_exc,
                model=request_model,
                reasoning_effort=request_reasoning_effort,
            )
            log_openai_step_failure(step_name, telemetry)
            raise OpenAITelemetryError(str(last_exc), telemetry=telemetry) from exc
        except TimeoutError as exc:
            last_exc = RuntimeError(
                f"OpenAI request timed out on step {step_name} attempt {attempt} after {request_timeout_seconds:.1f}s"
            )
            telemetry = build_openai_step_telemetry(
                step_name,
                status="failed",
                duration_ms=round((time.monotonic() - started_at) * 1000),
                retry_count=idx,
                error=last_exc,
                model=request_model,
                reasoning_effort=request_reasoning_effort,
            )
            log_openai_step_failure(step_name, telemetry)
            raise OpenAITelemetryError(str(last_exc), telemetry=telemetry) from exc

    if last_exc:
        telemetry = build_openai_step_telemetry(
            step_name,
            status="failed",
            duration_ms=round((time.monotonic() - started_at) * 1000),
            retry_count=max(0, len(tool_candidates) - 1),
            error=last_exc,
            model=request_model,
            reasoning_effort=request_reasoning_effort,
        )
        log_openai_step_failure(step_name, telemetry)
        raise OpenAITelemetryError(str(last_exc), telemetry=telemetry)
    message = f"OpenAI request failed on step {step_name} for unknown reasons"
    telemetry = build_openai_step_telemetry(
        step_name,
        status="failed",
        duration_ms=round((time.monotonic() - started_at) * 1000),
        retry_count=0,
        error=message,
        model=request_model,
        reasoning_effort=request_reasoning_effort,
    )
    log_openai_step_failure(step_name, telemetry)
    raise OpenAITelemetryError(message, telemetry=telemetry)


def request_ai_step(step_name, prompt_text, json_schema, attempt=1):
    payload, _telemetry = request_ai_step_with_telemetry(step_name, prompt_text, json_schema, attempt=attempt)
    return payload


def resolve_core_evidence_model():
    return OPENAI_CORE_EVIDENCE_MODEL or OPENAI_MODEL


def resolve_core_evidence_reasoning_effort():
    return normalize_reasoning_effort(OPENAI_CORE_EVIDENCE_REASONING_EFFORT or OPENAI_REASONING_EFFORT)


def _string_array_schema():
    return {"type": "array", "items": {"type": "string"}}


def build_core_evidence_schema():
    return {
        "name": "core_evidence_pack",
        "schema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "symbol": {"type": "string"},
                "as_of": {"type": "string"},
                "reporting_context": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "latest_reporting_period": {"type": "string"},
                        "latest_release_date": {"type": "string"},
                        "material_facts": _string_array_schema(),
                    },
                    "required": ["latest_reporting_period", "latest_release_date", "material_facts"],
                },
                "guidance_and_outlook": _string_array_schema(),
                "segment_and_operating_facts": _string_array_schema(),
                "cash_flow_and_balance_sheet": _string_array_schema(),
                "capital_structure_and_dilution": _string_array_schema(),
                "material_recent_developments": _string_array_schema(),
                "valuation_context": _string_array_schema(),
                "sources": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "properties": {
                            "title": {"type": "string"},
                            "date": {"type": "string"},
                            "source_type": {"type": "string"},
                            "url": {"type": "string"},
                        },
                        "required": ["title", "date", "source_type", "url"],
                    },
                },
            },
            "required": [
                "symbol",
                "as_of",
                "reporting_context",
                "guidance_and_outlook",
                "segment_and_operating_facts",
                "cash_flow_and_balance_sheet",
                "capital_structure_and_dilution",
                "material_recent_developments",
                "valuation_context",
                "sources",
            ],
        },
    }


def validate_core_evidence_pack(payload, symbol):
    return validate_pack_structure(payload, symbol, normalize_symbol=normalize_symbol)


def build_core_evidence_prompt(symbol, current_price=None, template=None, company_name="", business_model="", business_summary=""):
    base_template = template if template is not None else DEFAULT_PROMPT_CORE_EVIDENCE_PACK
    context = build_prompt_context(
        symbol=symbol,
        price=current_price,
        company_name=company_name,
        business_model=business_model,
        business_summary=business_summary,
    )
    return render_prompt_template(base_template, context)


def generate_core_evidence_pack(symbol, current_price, company_name, business_model, business_summary, template):
    prompt_text = build_core_evidence_prompt(
        symbol,
        current_price,
        template=template,
        company_name=company_name,
        business_model=business_model,
        business_summary=business_summary,
    )
    payload, telemetry = request_ai_step_with_telemetry(
        "core_evidence_pack",
        prompt_text,
        build_core_evidence_schema(),
        model=resolve_core_evidence_model(),
        reasoning_effort=resolve_core_evidence_reasoning_effort(),
    )
    evidence_pack = validate_core_evidence_pack(payload, symbol)
    telemetry["status"] = "valid"
    return {
        "prompt": prompt_text,
        "pack": evidence_pack,
        "generated_at": utc_now_iso(),
        "model": telemetry.get("model"),
        "reasoning_effort": telemetry.get("reasoning_effort"),
        "telemetry": telemetry,
    }



def validate_step1_business_model(payload):
    symbol = payload.get("symbol")
    company_name = payload.get("company_name")
    business_model = payload.get("business_model")
    business_summary = payload.get("business_summary")

    if not isinstance(symbol, str) or not symbol.strip():
        raise AnalysisValidationError("step1.symbol is required")
    if not isinstance(company_name, str) or not company_name.strip():
        raise AnalysisValidationError("step1.company_name is required")
    if not isinstance(business_model, str) or not business_model.strip():
        raise AnalysisValidationError("step1.business_model is required")
    if not isinstance(business_summary, str) or not business_summary.strip():
        raise AnalysisValidationError("step1.business_summary is required")

    return {
        "symbol": symbol.strip().upper(),
        "company_name": company_name.strip() if isinstance(company_name, str) else None,
        "business_model": business_model.strip(),
        "business_summary": business_summary.strip(),
    }


def validate_step2_key_variables(payload):
    symbol = payload.get("symbol")
    key_variables = payload.get("key_variables")

    combined = {
        "symbol": symbol,
        "assumptions": "temp",
        "scenarios": [
            {"name": "Bear", "price_low": 1, "price_high": 2, "probability": 34},
            {"name": "Base", "price_low": 2, "price_high": 3, "probability": 33},
            {"name": "Bull", "price_low": 3, "price_high": 4, "probability": 33},
        ],
        "key_variables": key_variables,
    }

    parsed = parse_analysis_payload(combined)
    return {
        "symbol": parsed["symbol"],
        "key_variables": parsed["key_variables"],
    }


def validate_step3_scenarios(payload, symbol, key_variables):
    validation = validate_scenario_output(payload, symbol, current_price=payload.get("current_price"))
    if not validation["ok"]:
        raise AnalysisValidationError(f"step3.scenarios invalid: {validation['reason']}")

    normalized_key_variables = []
    for item in key_variables:
        if "variable_text" in item:
            normalized_key_variables.append(
                {
                    "variable_text": item["variable_text"],
                    "variable_type": item["variable_type"],
                    "driver_category": safe_driver_category(item.get("driver_category")),
                    "confidence": item["confidence"],
                    "importance": item["importance"],
                }
            )
        else:
            normalized_key_variables.append(
                {
                    "variable_text": item["variable"],
                    "variable_type": item["type"],
                    "driver_category": safe_driver_category(item.get("driver_category")),
                    "confidence": item["confidence"],
                    "importance": item["importance"],
                }
            )

    return {
        "symbol": symbol,
        "assumptions": validation["parsed"]["assumptions"],
        "scenarios": validation["parsed"]["scenarios"],
        "key_variables": normalized_key_variables,
    }


def request_ai_analysis(symbol, current_price=None, base_version_id=None):
    if not OPENAI_API_KEY:
        raise RuntimeError("OPENAI_API_KEY is required for analysis generation")

    effective_price = current_price if current_price is not None else get_latest_price_for_symbol(symbol)
    if effective_price is None:
        logger.info("Current price unavailable for %s; proceeding with unknown price context", symbol)
    else:
        logger.info("Resolved current price for %s: %.2f", symbol, effective_price)

    review_conn = get_db_connection()
    try:
        previous_variables = _base_variable_rows(review_conn, base_version_id)
    finally:
        review_conn.close()

    company_profile = resolve_company_profile_from_tws(symbol)
    company_name = company_profile.get("company_name")
    if not company_name:
        raise RuntimeError(f"Unable to resolve company name from TWS/IBKR for symbol {symbol}")

    conn = get_db_connection()
    try:
        templates, sources = get_prompt_templates_for_keys(
            conn,
            ANALYSIS_WORKFLOW_PROMPT_KEYS,
            purpose="analysis_execution",
        )
        scenario_settings = get_scenario_generation_config(conn)
    finally:
        conn.close()

    logger.info(
        "Prompt sources business_model=%s key_variables=%s core_evidence=%s scenarios=%s",
        sources[ANALYSIS_PROMPT_SETTING_KEY_BUSINESS_MODEL],
        sources[ANALYSIS_PROMPT_SETTING_KEY_KEY_VARIABLES],
        sources[ANALYSIS_PROMPT_SETTING_KEY_CORE_EVIDENCE_PACK],
        sources[ANALYSIS_PROMPT_SETTING_KEY_SCENARIOS],
    )

    schema_step1 = {
        "name": "analysis_business_model",
        "schema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "symbol": {"type": "string"},
                "company_name": {"type": "string"},
                "business_model": {"type": "string"},
                "business_summary": {"type": "string"},
            },
            "required": ["symbol", "company_name", "business_model", "business_summary"],
        },
    }
    # Constrain structured output to the same 0.1 grid enforced by the API
    # validator; an unconstrained number can fail the entire AI review.
    score_options = [round(tenth / 10, 1) for tenth in range(101)]
    schema_step2 = {
        "name": "analysis_key_variables",
        "schema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "symbol": {"type": "string"},
                "key_variables": {
                    "type": "array",
                    "minItems": 6,
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "properties": {
                            "variable": {"type": "string"},
                            "type": {"type": "string", "enum": ["Bullish", "Bearish"]},
                            "driver_category": {"type": "string", "enum": ["Core Driver", "Potential Driver"]},
                            "confidence": {"type": "number", "enum": score_options},
                            "importance": {"type": "number", "enum": score_options},
                            "source_variable_ids": {"type": "array", "items": {"type": "integer"}},
                            "justification": {"type": "string"},
                        },
                        "required": ["variable", "type", "driver_category", "confidence", "importance", "source_variable_ids", "justification"],
                    },
                },
                "removed_variables": {"type": "array", "items": {
                    "type": "object", "additionalProperties": False,
                    "properties": {"source_variable_id": {"type": "integer"}, "justification": {"type": "string"}},
                    "required": ["source_variable_id", "justification"],
                }},
            },
            "required": ["symbol", "key_variables", "removed_variables"],
        },
    }
    schema_step3 = {
        "name": "analysis_scenarios",
        "schema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "symbol": {"type": "string"},
                "assumptions": {"type": "string"},
                "scenarios": {
                    "type": "array",
                    "minItems": 3,
                    "maxItems": 3,
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "properties": {
                            "name": {"type": "string", "enum": ["Bear", "Base", "Bull"]},
                            "price_low": {"type": "number"},
                            "price_high": {"type": "number"},
                            "probability": {"type": "number"},
                        },
                        "required": ["name", "price_low", "price_high", "probability"],
                    },
                },
            },
            "required": ["symbol", "assumptions", "scenarios"],
        },
    }

    logger.info("Starting AI step=business_model symbol=%s", symbol)
    prompt1 = build_analysis_prompt(
        symbol,
        effective_price,
        template=templates[ANALYSIS_PROMPT_SETTING_KEY_BUSINESS_MODEL],
        company_name=company_name,
    )
    step1_raw = request_ai_step("business_model", prompt1, schema_step1)
    step1 = validate_step1_business_model(step1_raw)

    logger.info("Starting AI step=key_variables symbol=%s", symbol)
    prompt2 = build_analysis_prompt(
        symbol,
        effective_price,
        template=templates[ANALYSIS_PROMPT_SETTING_KEY_KEY_VARIABLES],
        company_name=company_name,
        business_model=step1["business_model"],
        business_summary=step1["business_summary"],
    )
    prompt2 += ("\n\nKey-variable review: evaluate every previous variable. For each retained result include "
                "source_variable_ids (zero for new, one for continued/changed, multiple for merged), "
                "and a specific justification for every new or changed variable. For splits, cite the same "
                "source ID on each resulting variable and justify each. List each deleted variable once in "
                "removed_variables with its prior ID and justification. An unchanged variable uses its "
                "single source ID and an empty justification. Never omit a prior ID. "
                "For the first analysis, justify each new variable and return an empty removed_variables array. "
                f"Previous saved variables: {json.dumps(previous_variables, ensure_ascii=False)}")
    step2_raw = request_ai_step("key_variables", prompt2, schema_step2)
    step2 = validate_step2_key_variables(step2_raw)
    for normalized, original in zip(step2["key_variables"], step2_raw["key_variables"]):
        normalized["source_variable_ids"] = original["source_variable_ids"]
        normalized["justification"] = original["justification"]
    step2["removed_variables"] = step2_raw["removed_variables"]
    review_conn = get_db_connection()
    try:
        validate_variable_change_review(review_conn, base_version_id, step2["key_variables"], step2["removed_variables"])
    finally:
        review_conn.close()

    logger.info("Starting AI step=core_evidence_pack symbol=%s", symbol)
    scenario_wall_started_at = time.monotonic()
    core_evidence = generate_core_evidence_pack(
        symbol=symbol,
        current_price=effective_price,
        company_name=company_name,
        business_model=step1["business_model"],
        business_summary=step1["business_summary"],
        template=templates[ANALYSIS_PROMPT_SETTING_KEY_CORE_EVIDENCE_PACK],
    )

    logger.info("Starting AI step=scenarios symbol=%s", symbol)
    # Scenario prompt must be sourced strictly from saved scenario template +
    # placeholder substitution only. Do not append implicit summary/context text.
    prompt3 = build_scenario_generation_prompt(
        symbol,
        effective_price,
        template=templates[ANALYSIS_PROMPT_SETTING_KEY_SCENARIOS],
        company_name=company_name,
        business_model=step1["business_model"],
        business_summary=step1["business_summary"],
        key_variables=step2["key_variables"],
        core_evidence_pack=core_evidence["pack"],
    )
    pass_count = scenario_settings["scenario_pass_count"] if scenario_settings["scenario_multi_pass_enabled"] else 1
    scenario_parsed, scenario_runs = generate_scenarios_multi_pass(
        symbol=symbol,
        key_variables=step2["key_variables"],
        prompt_text=prompt3,
        pass_count=pass_count,
        outlier_filter_enabled=scenario_settings["scenario_outlier_filter_enabled"],
        current_price=effective_price,
    )
    scenario_generation_wall_duration_ms = round((time.monotonic() - scenario_wall_started_at) * 1000)
    parsed = validate_step3_scenarios(
        {
            "symbol": symbol,
            "current_price": effective_price,
            "assumptions": scenario_parsed["assumptions"],
            "scenarios": [
                {
                    "name": s["scenario_name"],
                    "price_low": s["price_low"],
                    "price_high": s["price_high"],
                    "probability": s["probability"],
                }
                for s in scenario_parsed["scenarios"]
            ],
        },
        symbol,
        step2["key_variables"],
    )

    conn = get_db_connection()
    try:
        probability_settings = get_scenario_probability_settings(conn)
    finally:
        conn.close()
    ai_probs = scenario_probabilities_from_scenarios(parsed["scenarios"])
    backend_probability_details = compute_backend_probability_details(
        step2["key_variables"],
        probability_settings["backend_base_max_probability"],
        probability_settings["backend_base_min_probability"],
    )
    backend_probs = backend_probability_details["probabilities"]
    probability_meta = choose_final_probabilities(ai_probs, backend_probs, probability_settings)
    probability_meta["backend_probability_meta"] = backend_probability_details["meta"]
    parsed["scenarios"] = apply_final_probabilities_to_scenarios(
        parsed["scenarios"],
        probability_meta["final_scenario_probabilities"],
    )

    return {
        "effective_price": effective_price,
        "company_name": company_name,
        "company_profile": company_profile,
        "business_model": step1,
        "key_variables": step2["key_variables"],
        "removed_variables": step2["removed_variables"],
        "parsed": parsed,
        "raw": {
            "step1": step1_raw,
            "step2": step2_raw,
            "core_evidence_prompt": core_evidence["prompt"],
            "core_evidence_pack": core_evidence["pack"],
            "core_evidence_generated_at": core_evidence["generated_at"],
            "core_evidence_model": core_evidence["model"],
            "core_evidence_reasoning_effort": core_evidence["reasoning_effort"],
            "core_evidence_telemetry": core_evidence["telemetry"],
            "scenario_generation_wall_duration_ms": scenario_generation_wall_duration_ms,
            "step3_prompt": prompt3,
            "probability_meta": probability_meta,
            "step3_runs": [
                {
                    "pass_index": run["pass_index"],
                    "raw_response_text": run["raw_response_text"],
                    "parsed_json": run.get("parsed_json"),
                    "validation_status": run["validation_status"],
                    "rejection_reason": run.get("rejection_reason"),
                    "quality_score": run.get("quality_score"),
                    "is_outlier": run.get("is_outlier", False),
                    "telemetry": run.get("telemetry"),
                    "created_at": run["created_at"],
                }
                for run in scenario_runs
            ],
        },
    }


def _build_scenarios_schema():
    return {
        "name": "analysis_scenarios",
        "schema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "symbol": {"type": "string"},
                "assumptions": {"type": "string"},
                "scenarios": {
                    "type": "array",
                    "minItems": 3,
                    "maxItems": 3,
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "properties": {
                            "name": {"type": "string", "enum": ["Bear", "Base", "Bull"]},
                            "price_low": {"type": "number"},
                            "price_high": {"type": "number"},
                            "probability": {"type": "number"},
                        },
                        "required": ["name", "price_low", "price_high", "probability"],
                    },
                },
            },
            "required": ["symbol", "assumptions", "scenarios"],
        },
    }


def compute_scenario_cagr(price_target, current_price, years=5):
    try:
        price = float(price_target)
        current = float(current_price)
        years_value = float(years)
    except (TypeError, ValueError):
        return None

    if not all(math.isfinite(v) for v in (price, current, years_value)):
        return None
    if price <= 0 or current <= 0 or years_value <= 0:
        return None

    return ((price / current) ** (1 / years_value) - 1) * 100


def compute_price_mid(price_low, price_high):
    try:
        low = float(price_low)
        high = float(price_high)
    except (TypeError, ValueError, OverflowError):
        return None

    if not all(math.isfinite(v) for v in (low, high)):
        return None
    return (low + high) / 2.0


def enrich_scenario_with_midpoints(scenario, current_price, years=5, default_cagr=0.0):
    normalized = dict(scenario)
    price_mid = compute_price_mid(normalized.get("price_low"), normalized.get("price_high"))
    cagr_low = compute_scenario_cagr(normalized.get("price_low"), current_price, years=years)
    cagr_mid = compute_scenario_cagr(price_mid, current_price, years=years) if price_mid is not None else None
    cagr_high = compute_scenario_cagr(normalized.get("price_high"), current_price, years=years)

    normalized.update(
        price_mid=price_mid,
        cagr_low=cagr_low if cagr_low is not None else default_cagr,
        cagr_mid=cagr_mid if cagr_mid is not None else default_cagr,
        cagr_high=cagr_high if cagr_high is not None else default_cagr,
    )
    return normalized


def enrich_scenarios_with_midpoints(scenarios, current_price, years=5, default_cagr=0.0):
    populated = []
    for item in scenarios or []:
        populated.append(
            enrich_scenario_with_midpoints(
                item,
                current_price=current_price,
                years=years,
                default_cagr=default_cagr,
            )
        )
    return populated


def calculate_expected_cagr_from_price(expected_price, current_price, years=5):
    return compute_scenario_cagr(expected_price, current_price, years=years)


def calculate_expected_cagr(scenarios):
    # Backward-compatible fallback for legacy callers only. New analysis and
    # overlay flows derive expected CAGR from expected_price/current_price.
    weighted = 0.0
    total_prob = 0.0
    for scenario in scenarios or []:
        try:
            probability = float(scenario.get("probability"))
            cagr_mid = float(scenario.get("cagr_mid"))
        except (TypeError, ValueError):
            continue
        if not all(math.isfinite(v) for v in (probability, cagr_mid)):
            continue
        weighted += cagr_mid * probability
        total_prob += probability

    if total_prob <= 0:
        return None
    return weighted / total_prob


def compute_scenario_midpoints(scenarios):
    midpoint_by_name = {}
    for item in scenarios:
        midpoint_by_name[item["scenario_name"]] = (item["price_low"] + item["price_high"]) / 2.0
    return midpoint_by_name


def _normalize_probabilities(scenarios):
    total = sum(float(item["probability"]) for item in scenarios)
    if total <= 0:
        raise AnalysisValidationError("Scenario probabilities must sum to a positive value")
    normalized = []
    for item in scenarios:
        cloned = dict(item)
        cloned["probability"] = float(item["probability"]) / total
        normalized.append(cloned)
    return normalized


def validate_scenario_output(payload, symbol, current_price=None):
    """Validation pipeline specifically for scenario-generation pass outputs."""
    checked = validate_scenario_rows(payload)
    if not checked["ok"]:
        return checked
    normalized = enrich_scenarios_with_midpoints(checked["parsed"], current_price=current_price)
    assumptions = payload["assumptions"]
    parsed = {
        "symbol": symbol,
        "assumptions": assumptions.strip(),
        "scenarios": _normalize_probabilities(normalized),
    }
    return {"ok": True, "reason": None, "parsed": parsed}


def score_scenario_run(run, medians=None):
    score = 0.0
    if run.get("validation_status") == "valid":
        score += 5.0
    prob_sum = run.get("probability_total_pct")
    if prob_sum is not None:
        score += max(0.0, 2.0 - abs(prob_sum - 100.0) / 10.0)
    if medians and run.get("midpoints"):
        avg_dev = run.get("avg_relative_deviation")
        if avg_dev is not None:
            score += max(0.0, 2.0 - avg_dev * 5.0)
    if not run.get("is_outlier"):
        score += 1.0
    return score


def filter_outlier_runs(valid_runs, enabled=True):
    retained, _ = _screen_scenario_runs(valid_runs, enabled)
    return retained


def _screen_scenario_runs(valid_runs, enabled):
    """Keep the screen decision for diagnostics without changing saved run data."""
    for index, run in enumerate(valid_runs, 1):
        # A finite pair of endpoints can overflow on addition. Do not silently
        # turn an unusable midpoint into an outlier or a nonfinite score.
        if any(not math.isfinite(mid) for mid in run["midpoints"].values()):
            _require_scenario_order(run["parsed"]["scenarios"], f"Pass {run.get('pass_index', index)} before screening")
    if not enabled or len(valid_runs) < 3:
        for run in valid_runs:
            run["is_outlier"] = False
            run["avg_relative_deviation"] = 0.0
        return valid_runs, "filter disabled" if not enabled else "fewer than three valid passes"

    bear_medians = statistics.median([r["midpoints"]["Bear"] for r in valid_runs])
    base_medians = statistics.median([r["midpoints"]["Base"] for r in valid_runs])
    bull_medians = statistics.median([r["midpoints"]["Bull"] for r in valid_runs])

    retained = []
    for run in valid_runs:
        bear_dev = abs(run["midpoints"]["Bear"] - bear_medians) / max(abs(bear_medians), 1e-9)
        base_dev = abs(run["midpoints"]["Base"] - base_medians) / max(abs(base_medians), 1e-9)
        bull_dev = abs(run["midpoints"]["Bull"] - bull_medians) / max(abs(bull_medians), 1e-9)
        avg_dev = (bear_dev + base_dev + bull_dev) / 3.0
        run["avg_relative_deviation"] = avg_dev
        run["is_outlier"] = base_dev > SCENARIO_MAX_BASE_DEVIATION or avg_dev > SCENARIO_MAX_AVG_DEVIATION
        if not run["is_outlier"]:
            retained.append(run)

    if not retained:
        # The existing fallback aggregates every valid run; label them as
        # retained so persisted flags and API reporting describe that result.
        logger.info("Scenario outlier screen flagged all %d valid passes. Retaining all.", len(valid_runs))
        for run in valid_runs:
            run["is_outlier"] = False
        return valid_runs, "all flagged, retained all valid passes"
    excluded = [r.get("pass_index", i) for i, r in enumerate(valid_runs, 1) if r["is_outlier"]]
    return retained, f"excluded passes {excluded}"


def _require_scenario_order(scenarios, source):
    """Check actual endpoints, never a cached midpoint or the screen's median."""
    try:
        by_name = {s["scenario_name"]: s for s in scenarios}
        if len(scenarios) != len(SCENARIO_ORDER) or by_name.keys() != SCENARIO_SET:
            raise AnalysisValidationError(f"{source} requires exactly one Bear, Base and Bull")
        ranges = [(by_name[k]["price_low"], by_name[k]["price_high"]) for k in SCENARIO_ORDER]
    except (KeyError, IndexError, TypeError) as exc:
        raise AnalysisValidationError(f"{source} requires named scenarios with both price bounds") from exc

    mids = []
    for name, (low, high) in zip(SCENARIO_ORDER, ranges):
        mid = compute_price_mid(low, high)
        if (mid is None or isinstance(low, bool) or isinstance(high, bool)
                or not 0 <= float(low) <= float(high)):
            raise AnalysisValidationError(f"{source} has invalid {name} bounds [{low}, {high}]")
        mids.append(mid)
    if all(math.isfinite(mid) for mid in mids) and mids[0] < mids[1] < mids[2]:
        return
    bounds = ", ".join(
        f"{name} [{low}, {high}] midpoint {mid}"
        for name, (low, high), mid in zip(SCENARIO_ORDER, ranges, mids)
    )
    raise AnalysisValidationError(
        f"{source} requires finite midpoints with Bear < Base < Bull. {bounds}."
    )


def aggregate_scenario_runs(runs, symbol, current_price=None, *, screen=None):
    if not runs:
        raise AnalysisValidationError("No scenario runs available for aggregation")
    passes = [run.get("pass_index", i) for i, run in enumerate(runs, 1)]
    details = f"retained passes {passes}"
    if screen:
        details += f", {screen}"
    source = f"Scenario aggregate ({details})"
    if len(runs) == 1:
        final = dict(runs[0]["parsed"])
        _require_scenario_order(final["scenarios"], source)
        final["scenarios"] = _normalize_probabilities(final["scenarios"])
        final["scenarios"] = enrich_scenarios_with_midpoints(final["scenarios"], current_price=current_price)
        return final

    final_scenarios = []
    for scenario_name in SCENARIO_ORDER:
        scenario_values = []
        for run in runs:
            scenario = next(item for item in run["parsed"]["scenarios"] if item["scenario_name"] == scenario_name)
            scenario_values.append(scenario)

        final_scenarios.append(
            {
                "scenario_name": scenario_name,
                "price_low": statistics.median([v["price_low"] for v in scenario_values]),
                "price_high": statistics.median([v["price_high"] for v in scenario_values]),
                "probability": sum(v["probability"] for v in scenario_values) / len(scenario_values),
            }
        )

    # Independently taking the two endpoint medians can invert even strictly
    # ordered authors. Never repair that by moving labels or dropping a pass.
    _require_scenario_order(final_scenarios, source)
    final_scenarios = _normalize_probabilities(final_scenarios)
    final_scenarios = enrich_scenarios_with_midpoints(final_scenarios, current_price=current_price)
    assumptions = [
        f"Aggregate of {len(runs)} retained scenario runs. Price bounds use medians; "
        "author probability averages feed the configured final probability calculation. "
        "The narratives below describe each author's own paths, not a single aggregate operating model."
    ]
    for index, run in enumerate(runs, 1):
        assumptions.append(f"Retained run {run.get('pass_index', index)}:\n{run['parsed']['assumptions']}")
    return {
        "symbol": symbol,
        "assumptions": "\n\n".join(assumptions),
        "scenarios": final_scenarios,
    }


def generate_scenarios_multi_pass(symbol, key_variables, prompt_text, pass_count, outlier_filter_enabled, current_price=None):
    runs = []
    for idx in range(pass_count):
        pass_number = idx + 1
        run = {
            "pass_index": pass_number,
            "raw_response_text": None,
            "parsed_json": None,
            "validation_status": "rejected",
            "rejection_reason": None,
            "created_at": utc_now_iso(),
            "quality_score": 0.0,
            "is_outlier": False,
            "telemetry": None,
        }
        logger.info("Scenario pass %s/%s starting", pass_number, pass_count)
        try:
            payload, telemetry = request_ai_step_with_telemetry(
                f"scenarios_pass_{pass_number}",
                prompt_text,
                _build_scenarios_schema(),
            )
            telemetry["pass_number"] = pass_number
            run["raw_response_text"] = json.dumps(payload, ensure_ascii=False)
            run["parsed_json"] = payload
            validation = validate_scenario_output(payload, symbol, current_price=current_price)
            if validation["ok"]:
                run["validation_status"] = "valid"
                run["parsed"] = validation["parsed"]
                run["midpoints"] = compute_scenario_midpoints(validation["parsed"]["scenarios"])
                run["probability_total_pct"] = sum(s["probability"] for s in validation["parsed"]["scenarios"]) * 100.0
            else:
                run["rejection_reason"] = validation["reason"]
            telemetry["status"] = run["validation_status"]
            if run["rejection_reason"]:
                telemetry["rejection_reason"] = run["rejection_reason"]
            run["telemetry"] = telemetry
            logger.info(
                "Scenario pass %s/%s completed in %s status=%s",
                pass_number,
                pass_count,
                _format_log_duration(telemetry.get("duration_ms")),
                run["validation_status"],
            )
        except OpenAITelemetryError as exc:
            telemetry = dict(exc.telemetry or {})
            telemetry["pass_number"] = pass_number
            telemetry["status"] = "failed"
            telemetry["rejection_reason"] = f"request_failed:{exc}"
            run["telemetry"] = telemetry
            run["rejection_reason"] = f"request_failed:{exc}"
            logger.warning(
                "Scenario pass %s/%s failed in %s",
                pass_number,
                pass_count,
                _format_log_duration(telemetry.get("duration_ms")),
            )
        except Exception as exc:
            run["telemetry"] = build_openai_step_telemetry(
                f"scenarios_pass_{pass_number}",
                status="failed",
                duration_ms=None,
                retry_count=0,
                error=exc,
            )
            run["telemetry"]["pass_number"] = pass_number
            run["telemetry"]["rejection_reason"] = f"request_failed:{exc}"
            run["rejection_reason"] = f"request_failed:{exc}"
            logger.warning("Scenario pass %s/%s failed: %s", pass_number, pass_count, exc)
        runs.append(run)

    valid_runs = [r for r in runs if r["validation_status"] == "valid"]
    retained_runs, screen = _screen_scenario_runs(valid_runs, outlier_filter_enabled)
    retained_ids = {id(r) for r in retained_runs}
    for run in runs:
        if run["validation_status"] == "valid" and id(run) not in retained_ids:
            run["is_outlier"] = True
            run["rejection_reason"] = "outlier"

    if not retained_runs:
        # Fallback: if there's at least one parsed run that can be normalized, keep first parsed one.
        partially_usable = [r for r in runs if isinstance(r.get("parsed_json"), dict)]
        if partially_usable:
            fallback = partially_usable[0]
            validation = validate_scenario_output(fallback["parsed_json"], symbol, current_price=current_price)
            if validation["ok"]:
                fallback["validation_status"] = "valid"
                fallback["parsed"] = validation["parsed"]
                fallback["midpoints"] = compute_scenario_midpoints(validation["parsed"]["scenarios"])
                retained_runs = [fallback]
            else:
                raise AnalysisValidationError("All scenario passes failed validation")
        else:
            raise AnalysisValidationError("All scenario passes failed validation")

    medians = {
        "Bear": statistics.median([r["midpoints"]["Bear"] for r in retained_runs]),
        "Base": statistics.median([r["midpoints"]["Base"] for r in retained_runs]),
        "Bull": statistics.median([r["midpoints"]["Bull"] for r in retained_runs]),
    }
    for run in runs:
        run["quality_score"] = score_scenario_run(run, medians=medians)

    aggregated = aggregate_scenario_runs(retained_runs, symbol=symbol, current_price=current_price, screen=screen)
    return aggregated, runs


def get_latest_earnings_release_dates_by_symbol(conn):
    rows = conn.execute(
        """
        SELECT symbol, MAX(release_date) AS latest_release_date
        FROM earnings_calendar_entries
        WHERE release_date IS NOT NULL AND release_date != ''
        GROUP BY symbol
        """
    ).fetchall()
    return {
        normalize_symbol(row["symbol"]): row["latest_release_date"]
        for row in rows
        if normalize_symbol(row["symbol"])
    }


def get_next_earnings_releases_by_symbol(conn, today=None):
    today_value = today or datetime.now(timezone.utc).date().isoformat()
    rows = conn.execute(
        """
        SELECT symbol, release_date, release_timing
        FROM earnings_calendar_entries
        WHERE release_date IS NOT NULL AND release_date != ''
        ORDER BY symbol ASC, release_date ASC
        """
    ).fetchall()
    releases = {}
    for row in rows:
        symbol = normalize_symbol(row["symbol"])
        if not symbol:
            continue
        release = {"release_date": row["release_date"], "release_timing": row["release_timing"]}
        existing = releases.get(symbol)
        if row["release_date"] >= today_value:
            if existing is None or existing["release_date"] < today_value or row["release_date"] < existing["release_date"]:
                releases[symbol] = release
        elif existing is None:
            releases[symbol] = release
        elif existing["release_date"] < today_value and row["release_date"] > existing["release_date"]:
            releases[symbol] = release
    return releases


def _diff_or_none(bullish, bearish):
    if bullish is None or bearish is None:
        return None
    return bullish - bearish


# Phase 2 separates confidence views by driver category for display/API payloads.
# Rating basis remains on the existing combined confidence fields intentionally.
def _confidence_sql(variable_type, driver_category=None):
    category_filter = ""
    if driver_category == "Core Driver":
        category_filter = " AND COALESCE(NULLIF(kv.driver_category, ''), 'Core Driver') != 'Potential Driver'"
    elif driver_category == "Potential Driver":
        category_filter = " AND kv.driver_category = 'Potential Driver'"
    return f"""
               (
                   SELECT CASE WHEN SUM(kv.importance) > 0
                     THEN SUM(kv.confidence * kv.importance) / SUM(kv.importance)
                     ELSE NULL END
                   FROM analysis_version_key_variables kv
                   WHERE kv.analysis_version_id = v.id AND kv.variable_type = '{variable_type}'{category_filter}
               )
    """


LEGACY_SCORE_METHODOLOGY = "legacy_directional_v1"


def _score_methodology(version_row):
    return version_row["score_methodology"] or LEGACY_SCORE_METHODOLOGY


def _version_support_preview(key_variables):
    return calculate_key_variable_support_preview(
        [{**dict(item), "score_methodology": FIVE_YEAR_OUTCOME_V2} for item in key_variables],
        methodology_version=FIVE_YEAR_OUTCOME_V2,
    )


def _display_support_preview(key_variables):
    # Corrupt persisted scores must not take down read views. Keep the strict
    # calculator above for submissions/preflights; this fallback is read-only.
    try:
        return _version_support_preview(key_variables)
    except ValueError as exc:
        return {'methodology_version': FIVE_YEAR_OUTCOME_V2,
                'support_calculation_version': SUPPORT_CALCULATION_V2,
                'status': 'invalid_data', 'validation_errors': [str(exc)],
                'variables': [], 'groups': {},
                'net_support': {'Core Driver': None, 'Potential Driver': None}}


@sm.timed('db.load-analyses')
def list_analysis_symbols(conn, *, decision_only=False):
    started_at = time.perf_counter() if PERF_LOG_ENABLED else None
    rating_settings = get_rating_settings(conn)
    # Explicit decision_only reads retain the legacy historical evaluator.
    rating_settings_v2 = None if decision_only else get_rating_settings_v2(conn)
    latest_release_dates = get_latest_earnings_release_dates_by_symbol(conn)
    next_releases = get_next_earnings_releases_by_symbol(conn)
    rows = conn.execute(
        f"""
        SELECT r.symbol, r.manual_price, r.manual_price_updated_at, v.company_name, v.current_price, v.expected_price, v.expected_cagr, v.upside, v.confidence_level AS overall_confidence,
                v.id AS analysis_version_id, v.score_methodology,
               v.version_number AS analysis_version,
               COALESCE(
                   (
                       SELECT COUNT(*)
                       FROM analysis_version_scenario_passes sp
                       WHERE sp.analysis_version_id = v.id
                   ),
                   0
               ) AS scenario_pass_count,
               {_confidence_sql('Bullish')} AS bullish_confidence,
               {_confidence_sql('Bearish')} AS bearish_confidence,
               {_confidence_sql('Bullish', 'Core Driver')} AS core_bullish_confidence,
               {_confidence_sql('Bearish', 'Core Driver')} AS core_bearish_confidence,
               {_confidence_sql('Bullish', 'Potential Driver')} AS potential_bullish_confidence,
               {_confidence_sql('Bearish', 'Potential Driver')} AS potential_bearish_confidence,
               (
                   SELECT COUNT(*)
                   FROM analysis_version_key_variables kv
                   WHERE kv.analysis_version_id = v.id
                     AND kv.driver_category = 'Potential Driver'
                     AND kv.variable_type = 'Bullish'
               ) AS bullish_potential_driver_count,
               (
                   SELECT MAX(rc.checked_at)
                   FROM recent_event_checks rc
                   WHERE rc.symbol = r.symbol
               ) AS last_recent_event_check_at,
               m.momentum_score,
               m.momentum_label,
               m.extension_risk,
               m.extension_label,
               m.momentum_status,
               m.updated_at AS momentum_updated_at,
               f.frontier_optionality_score,
               f.frontier_optionality_notes,
               v.created_at AS updated_at
        FROM analysis_roots r
        JOIN analysis_versions v ON v.analysis_root_id = r.id
        LEFT JOIN analysis_momentum_snapshots m ON m.symbol = r.symbol
        LEFT JOIN analysis_frontier_optionality f ON f.symbol = r.symbol
        WHERE v.id = (
            SELECT id FROM analysis_versions latest
             WHERE latest.analysis_root_id = r.id
               {"AND latest.score_methodology = 'legacy_directional_v1'" if decision_only else ""}
            ORDER BY version_number DESC
            LIMIT 1
        )
        ORDER BY r.symbol ASC
        """
    ).fetchall()
    output = []
    for row in rows:
        item = dict(row)
        if item["score_methodology"] == FIVE_YEAR_OUTCOME_V2:
            variable_rows = [dict(v) for v in conn.execute(
                "SELECT variable_type, driver_category, confidence, importance FROM analysis_version_key_variables WHERE analysis_version_id = ?",
                (item["analysis_version_id"],),
            )]
            item["support_preview"] = _display_support_preview(variable_rows)
        if (item.get("scenario_pass_count") or 0) <= 0:
            item["scenario_pass_count"] = 1
        item["frontier_optionality_score"] = normalize_frontier_optionality_score(item.get("frontier_optionality_score"))
        item["frontier_optionality_notes"] = item.get("frontier_optionality_notes") or ""
        item["core_confidence_diff"] = _diff_or_none(item.get("core_bullish_confidence"), item.get("core_bearish_confidence"))
        item["potential_confidence_diff"] = _diff_or_none(item.get("potential_bullish_confidence"), item.get("potential_bearish_confidence"))
        item.update(
            get_effective_analysis_metrics(
                conn,
                item.get("analysis_version_id"),
                item.get("expected_price"),
                item.get("expected_cagr"),
                item.get("upside"),
            )
        )
        effective_scenarios, effective_scenario_source = get_effective_analysis_scenarios(
            conn,
            item.get("analysis_version_id"),
        )
        item["effective_scenarios"] = effective_scenarios
        item["effective_scenario_source"] = effective_scenario_source
        if item["score_methodology"] == FIVE_YEAR_OUTCOME_V2:
            rating_details = evaluate_rating_v2(
                current_price=item.get('current_price'), expected_price=item.get('expected_price_effective'),
                scenarios=effective_scenarios, support_preview=item['support_preview'],
                final_scenario_stale=item.get('final_scenario_stale'), settings=rating_settings_v2,
            )
            item['rating_details'] = rating_details
            item['rating_model_version'] = RATING_MODEL_V2
            item['rating_status'] = rating_details['status']
            rating, confidence_diff = rating_details['rating'], None
            for field in ("bullish_confidence", "bearish_confidence", "core_bullish_confidence",
                          "core_bearish_confidence", "potential_bullish_confidence",
                          "potential_bearish_confidence", "core_confidence_diff",
                          "potential_confidence_diff", "overall_confidence"):
                item[field] = None
        else:
            rating, confidence_diff = calculate_rating(
                item.get("upside"), item.get("bullish_confidence"),
                item.get("bearish_confidence"), rating_settings, confidence_context=item,
            )
        item["confidence_diff"] = confidence_diff
        item["rating"] = rating
        item["latest_release_date"] = latest_release_dates.get(normalize_symbol(item.get("symbol")))
        next_release = next_releases.get(normalize_symbol(item.get("symbol"))) or {}
        item["release_date"] = next_release.get("release_date")
        item["release_timing"] = next_release.get("release_timing")
        scenario_updated = _parse_iso_datetime(item.get("updated_at"))
        event_checked = _parse_iso_datetime(item.get("last_recent_event_check_at"))
        activity_candidates = [dt for dt in (scenario_updated, event_checked) if dt is not None]
        item["last_activity_at"] = max(activity_candidates).isoformat() if activity_candidates else None
        output.append(item)
    if started_at is not None:
        log_performance("list_analysis_symbols", started_at, symbols=len(output))
    return output


def _normalize_release_timing(value):
    if value is None:
        return None
    normalized = str(value).strip()
    if not normalized:
        return None
    allowed = {"Before Open", "After Close"}
    if normalized not in allowed:
        raise ValueError("release_timing must be one of: Before Open, After Close")
    return normalized


def _normalize_release_date(value):
    if value is None:
        return None
    normalized = str(value).strip()
    if not normalized:
        return None
    try:
        date.fromisoformat(normalized)
    except ValueError as exc:
        raise ValueError("release_date must be a valid date in YYYY-MM-DD format") from exc
    return normalized


def migrate_legacy_earnings_release_calendar(conn):
    """Backfill pre-redesign symbol-level calendar rows as 2026 Q1 entries.

    Phase 2 intentionally treats every old current Earnings Calendar row as FY2026 Q1.
    The old current calendar was derived from analyzed symbols, with optional symbol-level
    release dates/timing in earnings_release_schedule and removals tracked in
    earnings_release_calendar_exclusions.
    """
    now = utc_now_iso()
    source_rows = conn.execute(
        """
        SELECT
          r.symbol,
          r.created_at AS root_created_at,
          r.updated_at AS root_updated_at,
          s.release_date,
          s.release_timing,
          s.created_at AS schedule_created_at,
          s.updated_at AS schedule_updated_at
        FROM analysis_roots r
        LEFT JOIN earnings_release_schedule s ON s.symbol = r.symbol
        WHERE EXISTS (
          SELECT 1
          FROM analysis_versions v
          WHERE v.analysis_root_id = r.id
        )
          AND NOT EXISTS (
            SELECT 1
            FROM earnings_release_calendar_exclusions e
            WHERE e.symbol = r.symbol
          )
        ORDER BY r.symbol ASC
        """
    ).fetchall()

    migrated = 0
    skipped = 0
    invalid = 0
    for row in source_rows:
        symbol = normalize_symbol(row["symbol"])
        if not symbol:
            invalid += 1
            continue
        exists = conn.execute(
            """
            SELECT 1
            FROM earnings_calendar_entries
            WHERE symbol = ? AND fiscal_year = 2026 AND fiscal_quarter = 'Q1'
            """,
            (symbol,),
        ).fetchone()
        if exists:
            skipped += 1
            continue
        try:
            release_date = _normalize_release_date(row["release_date"])
            release_timing = _normalize_release_timing(row["release_timing"])
        except ValueError:
            invalid += 1
            logger.warning("Skipping legacy earnings calendar migration row with invalid schedule data for %s", symbol)
            continue
        created_at = row["schedule_created_at"] or row["root_created_at"] or now
        updated_at = row["schedule_updated_at"] or row["schedule_created_at"] or row["root_updated_at"] or created_at
        conn.execute(
            """
            INSERT INTO earnings_calendar_entries (
              symbol, fiscal_year, fiscal_quarter, release_date, release_timing, created_at, updated_at
            ) VALUES (?, 2026, 'Q1', ?, ?, ?, ?)
            """,
            (symbol, release_date, release_timing, created_at, updated_at),
        )
        migrated += 1

    if source_rows:
        logger.info(
            "Legacy earnings calendar migration to 2026 Q1: migrated %s row(s), skipped %s existing row(s), ignored %s invalid row(s).",
            migrated,
            skipped,
            invalid,
        )
    return {"migrated": migrated, "skipped": skipped, "invalid": invalid, "source_count": len(source_rows)}


def _validate_fiscal_year(value):
    try:
        year = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("fiscal_year must be a valid integer") from exc
    if year < 1900 or year > 2200:
        raise ValueError("fiscal_year must be between 1900 and 2200")
    return year


def _get_analysis_enrichment_by_symbol(conn):
    return {
        normalize_symbol(item.get("symbol")): item
        for item in list_analysis_symbols(conn)
        if normalize_symbol(item.get("symbol"))
    }


def _serialize_earnings_calendar_entry(row, analysis_by_symbol):
    entry = dict(row)
    symbol = normalize_symbol(entry.get("symbol")) or ""
    analysis = analysis_by_symbol.get(symbol) or {}
    return {
        "id": entry.get("id"),
        "symbol": symbol,
        "company_name": analysis.get("company_name"),
        "has_analysis": bool(analysis),
        "upside": analysis.get("upside"),
        "confidence_diff": analysis.get("confidence_diff"),
        "bullish_confidence": analysis.get("bullish_confidence"),
        "bearish_confidence": analysis.get("bearish_confidence"),
        "core_bullish_confidence": analysis.get("core_bullish_confidence"),
        "core_bearish_confidence": analysis.get("core_bearish_confidence"),
        "core_confidence_diff": analysis.get("core_confidence_diff"),
        "potential_bullish_confidence": analysis.get("potential_bullish_confidence"),
        "potential_bearish_confidence": analysis.get("potential_bearish_confidence"),
        "potential_confidence_diff": analysis.get("potential_confidence_diff"),
        "rating": analysis.get("rating"),
        "fiscal_year": entry.get("fiscal_year"),
        "fiscal_quarter": entry.get("fiscal_quarter"),
        "release_date": entry.get("release_date"),
        "release_timing": entry.get("release_timing"),
        "created_at": entry.get("created_at"),
        "updated_at": entry.get("updated_at"),
    }


def build_earnings_release_calendar_payload(conn):
    rows = conn.execute(
        """
        SELECT id, symbol, fiscal_year, fiscal_quarter, release_date, release_timing, created_at, updated_at
        FROM earnings_calendar_entries
        ORDER BY fiscal_year DESC,
                 CASE fiscal_quarter WHEN 'Q4' THEN 4 WHEN 'Q3' THEN 3 WHEN 'Q2' THEN 2 ELSE 1 END DESC,
                 symbol ASC,
                 id ASC
        """
    ).fetchall()
    analysis_by_symbol = _get_analysis_enrichment_by_symbol(conn)
    return {
        "items": [_serialize_earnings_calendar_entry(row, analysis_by_symbol) for row in rows],
    }


def list_earnings_release_calendar(conn):
    return build_earnings_release_calendar_payload(conn)["items"]


def create_earnings_calendar_entry(conn, symbol, fiscal_year, fiscal_quarter, release_date=None, release_timing=None):
    normalized_symbol = normalize_symbol(symbol)
    if not normalized_symbol:
        raise ValueError("symbol is required")
    year = _validate_fiscal_year(fiscal_year)
    quarter = _validate_fiscal_quarter(fiscal_quarter)
    normalized_date = _normalize_release_date(release_date)
    normalized_timing = _normalize_release_timing(release_timing)
    now = utc_now_iso()
    try:
        cursor = conn.execute(
            """
            INSERT INTO earnings_calendar_entries (
              symbol, fiscal_year, fiscal_quarter, release_date, release_timing, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (normalized_symbol, year, quarter, normalized_date, normalized_timing, now, now),
        )
        conn.commit()
    except sqlite3.IntegrityError as exc:
        if "UNIQUE" in str(exc).upper():
            raise ValueError(f"Calendar entry for {normalized_symbol} {year} {quarter} already exists") from exc
        raise ValueError(str(exc)) from exc
    return get_earnings_calendar_entry(conn, cursor.lastrowid)


def get_earnings_calendar_entry(conn, entry_id):
    try:
        normalized_id = int(entry_id)
    except (TypeError, ValueError) as exc:
        raise ValueError("calendar entry id must be a valid integer") from exc
    row = conn.execute(
        """
        SELECT id, symbol, fiscal_year, fiscal_quarter, release_date, release_timing, created_at, updated_at
        FROM earnings_calendar_entries
        WHERE id = ?
        """,
        (normalized_id,),
    ).fetchone()
    if not row:
        raise ValueError("Calendar entry not found")
    analysis_by_symbol = _get_analysis_enrichment_by_symbol(conn)
    return _serialize_earnings_calendar_entry(row, analysis_by_symbol)


def update_earnings_calendar_entry(conn, entry_id, fiscal_year, fiscal_quarter, release_date=None, release_timing=None):
    try:
        normalized_id = int(entry_id)
    except (TypeError, ValueError) as exc:
        raise ValueError("calendar entry id must be a valid integer") from exc
    existing = conn.execute("SELECT symbol FROM earnings_calendar_entries WHERE id = ?", (normalized_id,)).fetchone()
    if not existing:
        raise ValueError("Calendar entry not found")
    year = _validate_fiscal_year(fiscal_year)
    quarter = _validate_fiscal_quarter(fiscal_quarter)
    normalized_date = _normalize_release_date(release_date)
    normalized_timing = _normalize_release_timing(release_timing)
    now = utc_now_iso()
    try:
        conn.execute(
            """
            UPDATE earnings_calendar_entries
            SET fiscal_year = ?, fiscal_quarter = ?, release_date = ?, release_timing = ?, updated_at = ?
            WHERE id = ?
            """,
            (year, quarter, normalized_date, normalized_timing, now, normalized_id),
        )
        conn.commit()
    except sqlite3.IntegrityError as exc:
        if "UNIQUE" in str(exc).upper():
            symbol = existing["symbol"]
            raise ValueError(f"Calendar entry for {symbol} {year} {quarter} already exists") from exc
        raise ValueError(str(exc)) from exc
    return get_earnings_calendar_entry(conn, normalized_id)


def delete_earnings_calendar_entry(conn, entry_id):
    try:
        normalized_id = int(entry_id)
    except (TypeError, ValueError) as exc:
        raise ValueError("calendar entry id must be a valid integer") from exc
    row = conn.execute(
        "SELECT id, symbol, fiscal_year, fiscal_quarter FROM earnings_calendar_entries WHERE id = ?",
        (normalized_id,),
    ).fetchone()
    if not row:
        raise ValueError("Calendar entry not found")
    conn.execute("DELETE FROM earnings_calendar_entries WHERE id = ?", (normalized_id,))
    conn.commit()
    return {"id": row["id"], "symbol": row["symbol"], "fiscal_year": row["fiscal_year"], "fiscal_quarter": row["fiscal_quarter"], "removed": True}


# Backwards-compatible helper names now operate on standalone quarter-specific entries.
def save_earnings_release_schedule(conn, symbol, release_date=None, release_timing=None, fiscal_year=None, fiscal_quarter=None, entry_id=None):
    if entry_id is not None:
        return update_earnings_calendar_entry(conn, entry_id, fiscal_year, fiscal_quarter, release_date, release_timing)
    return create_earnings_calendar_entry(conn, symbol, fiscal_year, fiscal_quarter, release_date, release_timing)


def remove_earnings_release_calendar_symbol(conn, entry_id):
    return delete_earnings_calendar_entry(conn, entry_id)




def recalculate_version_dynamic_price_metrics(conn, version_id, current_price):
    scenario_rows = conn.execute(
        """
        SELECT id, scenario_name, price_low, price_high, probability
        FROM analysis_version_scenarios
        WHERE analysis_version_id = ?
        ORDER BY CASE scenario_name WHEN 'Bear' THEN 1 WHEN 'Base' THEN 2 WHEN 'Bull' THEN 3 ELSE 99 END
        """,
        (version_id,),
    ).fetchall()
    scenarios = enrich_scenarios_with_midpoints([dict(row) for row in scenario_rows], current_price=current_price)
    for scenario in scenarios:
        conn.execute(
            """
            UPDATE analysis_version_scenarios
            SET price_mid = ?, cagr_low = ?, cagr_mid = ?, cagr_high = ?
            WHERE id = ?
            """,
            (
                scenario.get("price_mid"),
                scenario.get("cagr_low"),
                scenario.get("cagr_mid"),
                scenario.get("cagr_high"),
                scenario.get("id"),
            ),
        )
    version = conn.execute("SELECT expected_price FROM analysis_versions WHERE id = ?", (version_id,)).fetchone()
    expected_price = version["expected_price"] if version else calculate_expected_price(scenarios)
    expected_cagr = calculate_expected_cagr_from_price(expected_price, current_price)
    upside = calculate_upside(expected_price, current_price)
    conn.execute(
        """
        UPDATE analysis_versions
        SET expected_cagr = ?, upside = ?
        WHERE id = ?
        """,
        (expected_cagr, upside, version_id),
    )

    external_rows = conn.execute(
        "SELECT id, scenarios_json FROM analysis_external_scenarios WHERE analysis_version_id = ?",
        (version_id,),
    ).fetchall()
    for external in external_rows:
        scenarios = json.loads(external["scenarios_json"])
        enriched = enrich_scenarios_with_midpoints(scenarios, current_price=current_price, default_cagr=None)
        conn.execute(
            "UPDATE analysis_external_scenarios SET scenarios_json = ?, updated_at = ? WHERE id = ?",
            (json.dumps(enriched), utc_now_iso(), external["id"]),
        )

    overlay = conn.execute(
        "SELECT final_scenarios_json, expected_price, is_stale FROM analysis_final_scenario_overlays WHERE analysis_version_id = ?",
        (version_id,),
    ).fetchone()
    if overlay and not bool(overlay["is_stale"]):
        try:
            final_scenarios = json.loads(overlay["final_scenarios_json"] or "[]")
        except json.JSONDecodeError:
            final_scenarios = []
        enriched_final = enrich_scenarios_with_midpoints(final_scenarios, current_price=current_price, default_cagr=None)
        final_expected_price = overlay["expected_price"] if overlay["expected_price"] is not None else calculate_expected_price(enriched_final)
        final_expected_cagr = calculate_expected_cagr_from_price(final_expected_price, current_price)
        final_upside = calculate_upside(final_expected_price, current_price)
        conn.execute(
            """
            UPDATE analysis_final_scenario_overlays
            SET final_scenarios_json = ?, expected_cagr = ?, upside = ?, updated_at = ?
            WHERE analysis_version_id = ?
            """,
            (json.dumps(enriched_final), final_expected_cagr, final_upside, utc_now_iso(), version_id),
        )


def update_manual_analysis_price(conn, symbol, *, price=None, clear=False, version_id=None):
    if clear:
        if price is not None:
            raise ValueError("Specify either a price or clear, not both")
    elif isinstance(price, bool) or not is_valid_market_price(price):
        raise ValueError("Price must be a positive finite number")

    root = conn.execute("SELECT id FROM analysis_roots WHERE symbol = ?", (symbol,)).fetchone()
    if not root:
        raise LookupError("Analysis symbol not found")
    latest = conn.execute(
        "SELECT id FROM analysis_versions WHERE analysis_root_id = ? ORDER BY version_number DESC LIMIT 1",
        (root["id"],),
    ).fetchone()
    if not latest or (version_id is not None and int(version_id) != latest["id"]):
        raise ValueError("Select the latest analysis version before changing its price")

    replacement = get_latest_price_for_symbol(symbol) if clear else float(price)
    if not is_valid_market_price(replacement):
        raise ValueError("No valid IB price is available; the manual price was kept")

    now = utc_now_iso()
    conn.execute("BEGIN")
    try:
        conn.execute(
            "UPDATE analysis_roots SET manual_price = ?, manual_price_updated_at = ?, updated_at = ? WHERE id = ?",
            (None if clear else replacement, None if clear else now, now, root["id"]),
        )
        conn.execute("UPDATE analysis_versions SET current_price = ? WHERE id = ?", (replacement, latest["id"]))
        recalculate_version_dynamic_price_metrics(conn, latest["id"], replacement)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return get_analysis_detail(conn, symbol)


def refresh_latest_analysis_market_prices(conn):
    try:
        return _refresh_latest_analysis_market_prices(conn)
    except Exception:
        conn.rollback()
        raise


def apply_refreshed_analysis_price(conn, row, latest_price, has_manual_price, now):
    # Fetches have finished. Reserve only this company for the short DB phase.
    try:
        with get_job_manager().mutation(('analysis:' + row['symbol'],)):
            try:
                matched = conn.execute(
                    '''UPDATE analysis_roots SET updated_at = updated_at
                       WHERE id = ? AND manual_price IS ? AND manual_price_updated_at IS ?
                         AND ? IS (SELECT current_price FROM analysis_versions WHERE id = ?)
                         AND ? = (SELECT id FROM analysis_versions WHERE analysis_root_id = analysis_roots.id
                                  ORDER BY version_number DESC LIMIT 1)''',
                    (row['root_id'], row['manual_price'], row['manual_price_updated_at'],
                     row['current_price'], row['version_id'], row['version_id']),
                ).rowcount
                if matched:
                    if has_manual_price:
                        conn.execute('''UPDATE analysis_roots SET manual_price = NULL,
                            manual_price_updated_at = NULL WHERE id = ?''', (row['root_id'],))
                    conn.execute('UPDATE analysis_versions SET current_price = ? WHERE id = ?',
                                 (latest_price, row['version_id']))
                    recalculate_version_dynamic_price_metrics(conn, row['version_id'], latest_price)
                    conn.execute('UPDATE analysis_roots SET updated_at = ? WHERE id = ?', (now, row['root_id']))
                conn.commit()
                return bool(matched)
            except Exception:
                conn.rollback()
                raise
    except JobConflict:
        return False


def _refresh_latest_analysis_market_prices(conn):
    rows = conn.execute(
        """
        SELECT r.id AS root_id, r.symbol, r.manual_price, r.manual_price_updated_at,
               v.id AS version_id, v.current_price, v.expected_price
        FROM analysis_roots r
        JOIN analysis_versions v ON v.analysis_root_id = r.id
        WHERE v.id = (
            SELECT id FROM analysis_versions latest
            WHERE latest.analysis_root_id = r.id
            ORDER BY version_number DESC
            LIMIT 1
        )
        ORDER BY r.symbol ASC
        """
    ).fetchall()

    manual_override_symbols = []
    manual_replaced_symbols = []
    direct_ib_sources = {"marketPrice", "last", "delayed_market_data"}
    analysis_symbols = [row["symbol"] for row in rows]
    cash_symbols = cash_management.configured_symbols(get_action_plan_settings(conn))
    symbols = list(dict.fromkeys([*analysis_symbols, *cash_symbols]))
    manual_symbols = {row["symbol"] for row in rows if is_valid_market_price(row["manual_price"])}
    if not symbols:
        return {"updated": 0, "skipped": 0, "manual_override_symbols": [], "manual_replaced_symbols": []}

    fetch_details = fetch_ib_prices(symbols, return_details=True, require_fresh_symbols=manual_symbols | set(cash_symbols))
    if isinstance(fetch_details, tuple):
        prices, warnings = fetch_details
        skipped_details_by_symbol = {
            symbol: make_price_skip_detail(symbol, warnings.get(symbol) if isinstance(warnings, dict) else None)
            for symbol in symbols
            if prices.get(symbol) is None
        }
        price_sources = {}
        fresh_quote_symbols = set()
        diagnostics = {}
    else:
        prices = fetch_details["prices"]
        skipped_details_by_symbol = {item["symbol"]: item for item in fetch_details.get("skipped_symbols", [])}
        price_sources = fetch_details.get("price_sources", {})
        fresh_quote_symbols = set(fetch_details.get("fresh_quote_symbols") or [])
        diagnostics = fetch_details.get("diagnostics", {})
    connection_failed = any(
        isinstance(diagnostics.get(symbol), dict)
        and diagnostics[symbol].get("source") == "tws_unavailable"
        for symbol in symbols
    )
    references = fetch_details.get('market_references', {}) if isinstance(fetch_details, dict) else {}
    selections = fetch_details.get('reference_contracts', {}) if isinstance(fetch_details, dict) else {}
    for symbol in cash_symbols:
        selection = selections.get(symbol)
        if references.get(symbol) or not selection or connection_failed:
            continue
        historical, _warning = fetch_latest_historical_close(symbol, reference_contract=selection)
        if isinstance(historical, dict):
            references[symbol] = historical
            selections[symbol] = {field:historical.get(field) for field in
                ('symbol','contract_key','security_type','currency','qualified_at','provider_profile')}
            if prices.get(symbol) is None:
                prices[symbol] = historical.get('price')
                price_sources[symbol] = historical.get('price_source')
    now = utc_now_iso()
    updated = 0
    skipped = 0
    kept_previous = 0
    skipped_symbols = []
    updated_symbols = []
    fallback_symbols = []
    kept_previous_symbols = []

    previous_price_by_symbol = {
        row["symbol"]: safe_number(row["current_price"])
        for row in rows
    }

    for symbol in analysis_symbols:
        if symbol in manual_symbols:
            continue  # A cached historical close must never displace a manual price.
        if prices.get(symbol) is not None:
            continue
        if connection_failed:
            continue
        historical_price, historical_warning = fetch_latest_historical_close(symbol)
        if historical_price is not None:
            prices[symbol] = historical_price
            price_sources[symbol] = "historical_daily_close_fallback"
            warning_message = None
            direct_warning = diagnostics.get(symbol) or skipped_details_by_symbol.get(symbol)
            if direct_warning:
                code = direct_warning.get("error_code") if isinstance(direct_warning, dict) else None
                warning_message = f"Direct market data failed{f' with {code}' if code else ''}; used historical daily close fallback."
            diagnostics[symbol] = {
                "symbol": symbol,
                "reason": warning_message or "Used historical daily close fallback",
                "error_code": (direct_warning or {}).get("error_code") if isinstance(direct_warning, dict) else None,
                "message": (direct_warning or {}).get("message") if isinstance(direct_warning, dict) else None,
                "severity": "warning",
                "fatal": False,
                "source": "historical_daily_close_fallback",
            }
            continue
        if historical_warning:
            existing = skipped_details_by_symbol.get(symbol)
            if existing is None:
                skipped_details_by_symbol[symbol] = make_price_skip_detail(symbol, {
                    "symbol": symbol,
                    "reason": historical_warning.get("reason"),
                    "message": historical_warning.get("message"),
                    "source": "historical_daily_close_fallback",
                })

    for row in rows:
        symbol = row["symbol"]
        latest_price = prices.get(symbol)
        if not is_valid_market_price(latest_price):
            latest_price = None
        has_manual_price = is_valid_market_price(row["manual_price"])
        source = price_sources.get(symbol) or "unknown"
        if has_manual_price and (latest_price is None or source not in direct_ib_sources
                                 or symbol not in fresh_quote_symbols):
            manual_override_symbols.append(symbol)
            continue
        if latest_price is None:
            previous_price = previous_price_by_symbol.get(symbol)
            if previous_price is not None and previous_price > 0:
                kept_previous += 1
                source_counts_key = "previous_stored_price"
                kept_previous_symbols.append({
                    "symbol": symbol,
                    "price": previous_price,
                    "source": source_counts_key,
                    "warning": "All TWS refresh sources failed; kept previous stored current_price.",
                })
                continue
            skipped += 1
            skipped_symbols.append(skipped_details_by_symbol.get(symbol) or make_price_skip_detail(symbol))
            continue
        # The IB request may take time. Do not overwrite a manual edit or a new
        # analysis version saved while the quote request was in flight.
        matched = apply_refreshed_analysis_price(conn, row, latest_price, has_manual_price, now)
        if not matched:
            skipped += 1
            skipped_symbols.append(make_price_skip_detail(symbol, {"reason": "Analysis changed or is being edited during refresh"}))
            continue
        if has_manual_price:
            manual_replaced_symbols.append(symbol)
        source = price_sources.get(symbol) or "unknown"
        direct_warning = diagnostics.get(symbol)
        warning = None
        if source in {"portfolio_market_price_fallback", "historical_daily_close_fallback"}:
            if isinstance(direct_warning, dict) and direct_warning.get("error_code"):
                warning = f"Direct market data failed with {direct_warning.get('error_code')}; used {source}."
            else:
                warning = f"Used {source}."
        updated_symbols.append({
            "symbol": symbol,
            "price": latest_price,
            "source": source,
            "warning": warning,
        })
        if source in {"portfolio_market_price_fallback", "historical_daily_close_fallback"}:
            fallback_symbols.append({
                "symbol": symbol,
                "price": latest_price,
                "source": source,
                "warning": warning,
            })
        updated += 1

    cash_updated, cash_unavailable = [], []
    for symbol in cash_symbols:
        if action_plan_prices.save_cash_market_reference(conn, symbol, selections.get(symbol), references.get(symbol)):
            cash_updated.append(symbol)
        else:
            cash_unavailable.append(symbol)
    conn.commit()
    source_counts = {}
    for item in updated_symbols:
        source = item["source"]
        source_counts[source] = source_counts.get(source, 0) + 1
    if kept_previous:
        source_counts["previous_stored_price"] = kept_previous
    logger.info(
        "Price refresh summary requested=%s updated=%s skipped=%s kept_previous=%s fallback=%s skipped_symbols=%s source_counts=%s",
        len(symbols),
        updated,
        skipped,
        kept_previous,
        len(fallback_symbols),
        ",".join(item["symbol"] for item in skipped_symbols) or "none",
        source_counts,
    )
    for item in fallback_symbols:
        logger.info(
            "Price refresh fallback symbol=%s source=%s reason=%s",
            item.get("symbol"),
            item.get("source"),
            item.get("warning"),
        )
    for item in skipped_symbols:
        logger.info(
            "Price refresh skipped symbol=%s reason=%s error_code=%s message=%s",
            item.get("symbol"),
            item.get("reason"),
            item.get("error_code"),
            item.get("message"),
        )
    return {
        "updated": updated,
        "skipped": skipped,
        "manual_override_symbols": manual_override_symbols,
        "manual_replaced_symbols": manual_replaced_symbols,
        "kept_previous": kept_previous,
        "updated_symbols": updated_symbols,
        "fallback_symbols": fallback_symbols,
        "kept_previous_symbols": kept_previous_symbols,
        "skipped_symbols": skipped_symbols,
        "source_counts": source_counts,
        "price_source_counts": source_counts,
        "cash_equivalent_prices": {"updated": cash_updated, "unavailable": cash_unavailable},
    }


def _normalize_imported_key_variables_payload(payload):
    if not isinstance(payload, dict):
        raise AnalysisValidationError("Import payload must be a JSON object")
    raw_key_variables = payload.get("key_variables")
    if not isinstance(raw_key_variables, list):
        raise AnalysisValidationError("key_variables must be an array")
    if not raw_key_variables:
        raise AnalysisValidationError("key_variables must contain at least 1 item")

    normalized = []
    for index, item in enumerate(raw_key_variables, start=1):
        if not isinstance(item, dict):
            raise AnalysisValidationError(f"Row {index}: key variable must be an object")

        variable_text = (item.get("variable") or item.get("variable_text") or "").strip()
        if not variable_text:
            raise AnalysisValidationError(f"Row {index}: variable must be non-empty text")

        variable_type = item.get("type") or item.get("variable_type")
        if not isinstance(variable_type, str) or variable_type not in {"Bullish", "Bearish"}:
            raise AnalysisValidationError(f"Row {index}: type must be Bullish or Bearish")

        try:
            driver_category = normalized_driver_category(item.get("driver_category"))
        except AnalysisValidationError:
            raise AnalysisValidationError(f"Row {index}: driver_category must be Core Driver or Potential Driver")

        confidence = _strict_variable_score(item.get("confidence"), f"Row {index}: confidence")
        importance = _strict_variable_score(item.get("importance"), f"Row {index}: importance")
        normalized.append(
            {
                "variable_text": variable_text,
                "variable_type": variable_type,
                "driver_category": driver_category,
                "confidence": confidence,
                "importance": importance,
                "source_variable_ids": item.get("source_variable_ids", []),
                "justification": item.get("justification", ""),
            }
        )

    return normalized


def _strict_variable_score(value, label):
    return _safe_tenth_0_10(value, label)


def import_key_variable_edits(conn, symbol, version_id, import_payload):
    normalized = _normalize_imported_key_variables_payload(import_payload)
    return save_key_variable_edits(conn, symbol, version_id, normalized, import_payload.get("removed_variables"))


def _normalize_manual_key_variables(raw_key_variables):
    if not isinstance(raw_key_variables, list) or not raw_key_variables:
        raise AnalysisValidationError("key_variables must be a non-empty array")

    normalized = []
    for index, item in enumerate(raw_key_variables):
        if not isinstance(item, dict):
            raise AnalysisValidationError(f"key_variables[{index}] must be an object")

        variable_text = item.get("variable_text") or item.get("variable") or ""
        if not isinstance(variable_text, str) or not variable_text.strip():
            raise AnalysisValidationError(f"key_variables[{index}].variable_text is required")
        variable_text = variable_text.strip()

        variable_type = item.get("variable_type") or item.get("type")
        if not isinstance(variable_type, str) or variable_type not in {"Bullish", "Bearish"}:
            raise AnalysisValidationError(f"key_variables[{index}].variable_type must be Bullish or Bearish")

        try:
            driver_category = normalized_driver_category(item.get("driver_category"))
        except AnalysisValidationError:
            raise AnalysisValidationError(f"key_variables[{index}].driver_category must be Core Driver or Potential Driver")

        confidence = _strict_variable_score(item.get("confidence"), f"key_variables[{index}].confidence")
        importance = _strict_variable_score(item.get("importance"), f"key_variables[{index}].importance")

        normalized.append(
            {
                "variable_text": variable_text,
                "variable_type": variable_type,
                "driver_category": driver_category,
                "confidence": confidence,
                "importance": importance,
                "source_variable_ids": item.get("source_variable_ids", []),
                "justification": item.get("justification", ""),
            }
        )

    return normalized


def _base_variable_rows(conn, version_id):
    if version_id is None:
        return []
    return [dict(row) for row in conn.execute(
        """SELECT id, variable_text, variable_type, driver_category, confidence, importance
           FROM analysis_version_key_variables WHERE analysis_version_id = ? ORDER BY id""", (version_id,)
    )]


def validate_variable_change_review(conn, base_version_id, variables, removed_variables=None, *, require_review=True):
    """Validate every predecessor's disposition before creating a variable-changing version/draft."""
    previous = {row["id"]: row for row in _base_variable_rows(conn, base_version_id)}
    if not require_review:
        if base_version_id is None:
            return []  # direct initial-version inserts; public generation requests a review
        if removed_variables:
            raise AnalysisValidationError("Scenario-only versions cannot remove key variables")
        if len(variables) != len(previous):
            raise AnalysisValidationError("Scenario-only versions must copy saved key variables")
        for item, prior in zip(variables, previous.values()):
            if any(item.get(field) != prior[field] for field in (
                "variable_text", "variable_type", "driver_category", "confidence", "importance"
            )):
                raise AnalysisValidationError("Scenario-only versions must copy saved key variables")
            item["source_variable_ids"] = [prior["id"]]
            item["justification"] = ""
        return []

    counts = {source_id: 0 for source_id in previous}
    for index, item in enumerate(variables):
        sources = item.get("source_variable_ids")
        if not isinstance(sources, list) or any(type(source_id) is not int for source_id in sources):
            raise AnalysisValidationError(f"key_variables[{index}].source_variable_ids must be an array of prior variable IDs")
        if len(set(sources)) != len(sources) or any(source_id not in previous for source_id in sources):
            raise AnalysisValidationError(f"key_variables[{index}] references unknown or duplicate prior variable IDs")
        for source_id in sources:
            counts[source_id] += 1
        reason = item.get("justification")
        if not isinstance(reason, str):
            raise AnalysisValidationError(f"key_variables[{index}].justification must be text")
        item["justification"] = reason.strip()
    removed = removed_variables if removed_variables is not None else []
    if not isinstance(removed, list):
        raise AnalysisValidationError("removed_variables must be an array")
    normalized_removed = []
    for index, item in enumerate(removed):
        if not isinstance(item, dict) or type(item.get("source_variable_id")) is not int:
            raise AnalysisValidationError(f"removed_variables[{index}].source_variable_id must be a prior variable ID")
        source_id = item["source_variable_id"]
        if source_id not in previous or counts[source_id]:
            raise AnalysisValidationError(f"removed_variables[{index}] references an unknown or retained variable")
        reason = item.get("justification")
        if not isinstance(reason, str) or not reason.strip():
            raise AnalysisValidationError(f"removed_variables[{index}].justification is required")
        counts[source_id] += 1
        normalized_removed.append({**previous[source_id], "source_variable_id": source_id, "justification": reason.strip()})
    missing = [source_id for source_id, count in counts.items() if count == 0]
    if missing:
        raise AnalysisValidationError(f"Every prior key variable needs a disposition; missing IDs: {missing}")
    for index, item in enumerate(variables):
        sources = item["source_variable_ids"]
        unchanged = len(sources) == 1 and counts[sources[0]] == 1 and all(
            item.get(field) == previous[sources[0]][field] for field in
            ("variable_text", "variable_type", "driver_category", "confidence", "importance")
        )
        if unchanged:
            item["justification"] = ""  # no info icon for unchanged rows
        elif not item["justification"]:
            raise AnalysisValidationError(f"key_variables[{index}].justification is required for a new or changed variable")
    return normalized_removed


def describe_key_variable_presence_change(variable, *, removed=False):
    action = "Removed" if removed else "Added"
    fields = (("variable_type", "Type"), ("driver_category", "Category"),
              ("confidence", "Confidence"), ("importance", "Importance"))
    changes = []
    for field, label in fields:
        value = variable.get(field)
        value_text = f"{value:g}" if isinstance(value, (int, float)) else str(value)
        changes.append(f"{label}: {value_text} → N/A" if removed else f"{label}: N/A → {value_text}")
    return f'{action}: "{variable["variable_text"]}"\n' + "; ".join(changes)


def describe_key_variable_changes(conn, variables):
    """Derive field-level changes from saved lineage; keep rationale separate."""
    source_ids = {source_id for variable in variables
                  for source_id in (variable.get("source_variable_ids")
                                    if isinstance(variable.get("source_variable_ids"), list) else [])
                  if type(source_id) is int}
    previous = {}
    if source_ids:
        placeholders = ",".join("?" for _ in source_ids)
        previous = {row["id"]: dict(row) for row in conn.execute(
            f"""SELECT id, variable_text, variable_type, driver_category, confidence, importance
                FROM analysis_version_key_variables WHERE id IN ({placeholders})""",
            tuple(sorted(source_ids)),
        )}
    use_count = {source_id: sum(source_id in variable["source_variable_ids"]
                                for variable in variables if isinstance(variable.get("source_variable_ids"), list))
                 for source_id in source_ids}
    labels = (('variable_text', 'Text'), ('variable_type', 'Type'),
              ('driver_category', 'Category'), ('confidence', 'Confidence'),
              ('importance', 'Importance'))
    def display_change_value(field, value):
        return f'{value:g}' if field in ('confidence', 'importance') and isinstance(value, (int, float)) else str(value)

    for variable in variables:
        raw_sources = variable.get("source_variable_ids")
        reviewed_new = variable.pop("reviewed_new_variable", False) is True
        if raw_sources is None:
            variable["change_summary"] = "Prior change details unavailable" if variable.get("justification") else ""
            continue
        if raw_sources is not None and not isinstance(raw_sources, list):
            variable["change_summary"] = "Prior change details unavailable"
            continue
        raw_sources = raw_sources or []
        sources = [source_id for source_id in raw_sources
                   if type(source_id) is int]
        if not sources:
            variable["change_summary"] = ("Prior change details unavailable" if raw_sources else
                                          describe_key_variable_presence_change(variable) if reviewed_new else
                                          "Prior change details unavailable" if variable.get("justification") else "")
            continue
        parts = []
        if len(sources) > 1:
            names = ', '.join(f'"{previous[source_id]["variable_text"]}"' for source_id in sources if source_id in previous)
            parts.append(f'Merged {names} into "{variable["variable_text"]}"')
        elif sources[0] in previous and use_count[sources[0]] > 1:
            parts.append(f'Split "{previous[sources[0]]["variable_text"]}" into "{variable["variable_text"]}"')
        for source_id in sources:
            prior = previous.get(source_id)
            if not prior:
                parts.append(f'Prior variable {source_id} unavailable')
                continue
            changes = [f'{label}: {display_change_value(field, prior[field])} → {display_change_value(field, variable[field])}'
                       for field, label in labels
                       if prior[field] != variable[field]]
            if changes:
                parts.append((f'From "{prior["variable_text"]}": ' if len(sources) > 1 else '')
                             + '; '.join(changes))
        variable["change_summary"] = '\n'.join(parts)
    return variables


def _version_payload(conn, version_row):
    scenarios = conn.execute(
        """
        SELECT scenario_name, price_low, price_mid, price_high, cagr_low, cagr_mid, cagr_high, probability
        FROM analysis_version_scenarios
        WHERE analysis_version_id = ?
        ORDER BY CASE scenario_name WHEN 'Bear' THEN 1 WHEN 'Base' THEN 2 WHEN 'Bull' THEN 3 ELSE 99 END
        """,
        (version_row["id"],),
    ).fetchall()

    key_variables = conn.execute(
        """
        SELECT id, variable_text, variable_type, COALESCE(driver_category, 'Core Driver') AS driver_category,
               confidence, importance, source_variable_ids_json, justification, reviewed_new_variable
        FROM analysis_version_key_variables
        WHERE analysis_version_id = ?
        ORDER BY id ASC
        """,
        (version_row["id"],),
    ).fetchall()

    removed_variables = [dict(row) for row in conn.execute(
        """SELECT source_variable_id, variable_text, variable_type, driver_category,
                  confidence, importance, justification
           FROM analysis_version_removed_variables WHERE analysis_version_id = ? ORDER BY id""",
        (version_row["id"],),
    )]
    for removed in removed_variables:
        removed["change_summary"] = describe_key_variable_presence_change(removed, removed=True)

    scenario_passes = conn.execute(
        """
        SELECT pass_index, raw_response_text, parsed_json, validation_status,
               rejection_reason, quality_score, is_outlier, telemetry_json, created_at
        FROM analysis_version_scenario_passes
        WHERE analysis_version_id = ?
        ORDER BY pass_index ASC
        """,
        (version_row["id"],),
    ).fetchall()

    enriched_scenarios = enrich_scenarios_with_midpoints([dict(s) for s in scenarios], current_price=version_row["current_price"], default_cagr=None)

    methodology = _score_methodology(version_row)
    support_preview = None
    if methodology == FIVE_YEAR_OUTCOME_V2:
        support_preview = _display_support_preview(key_variables)
        confidence_breakdown = {key: None for key in (
            "bullish_confidence", "bearish_confidence", "core_bullish_confidence",
            "core_bearish_confidence", "core_confidence_diff", "potential_bullish_confidence",
            "potential_bearish_confidence", "potential_confidence_diff",
        )}
        confidence_breakdown["bullish_potential_driver_count"] = None
    else:
        confidence_breakdown = calculate_confidence_breakdown([dict(v) for v in key_variables])
    bullish_confidence = confidence_breakdown["bullish_confidence"]
    bearish_confidence = confidence_breakdown["bearish_confidence"]

    raw_payload = {}
    try:
        raw_payload = json.loads(version_row["raw_ai_response"] or "{}")
    except Exception:
        raw_payload = {}

    prompt_text = raw_payload.get("step3_prompt")
    if not scenario_passes and isinstance(raw_payload.get("step3_runs"), list):
        scenario_passes = [
            {
                "pass_index": row.get("pass_index"),
                "raw_response_text": row.get("raw_response_text"),
                "parsed_json": json.dumps(row.get("parsed_json")) if isinstance(row.get("parsed_json"), (dict, list)) else row.get("parsed_json"),
                "validation_status": row.get("validation_status", "unknown"),
                "rejection_reason": row.get("rejection_reason"),
                "quality_score": row.get("quality_score"),
                "is_outlier": 1 if row.get("is_outlier") else 0,
                "telemetry_json": json.dumps(row.get("telemetry")) if isinstance(row.get("telemetry"), dict) else None,
                "created_at": row.get("created_at"),
            }
            for row in raw_payload.get("step3_runs", [])
        ]

    effective_metrics = get_effective_analysis_metrics(
        conn,
        version_row["id"],
        version_row["expected_price"],
        version_row["expected_cagr"],
        version_row["upside"],
    )
    rating_settings = get_rating_settings(conn)
    rating_fields = {}
    if methodology == FIVE_YEAR_OUTCOME_V2:
        effective_scenarios, scenario_source = get_effective_analysis_scenarios(conn, version_row['id'])
        rating_details = evaluate_rating_v2(
            current_price=version_row['current_price'], expected_price=effective_metrics['expected_price_effective'],
            scenarios=effective_scenarios, support_preview=support_preview,
            final_scenario_stale=effective_metrics['final_scenario_stale'], settings=get_rating_settings_v2(conn),
        )
        rating_fields = {'rating_details': rating_details, 'rating_model_version': RATING_MODEL_V2,
                         'rating_status': rating_details['status'], 'effective_scenarios': effective_scenarios,
                         'effective_scenario_source': scenario_source}
        rating, confidence_diff = rating_details['rating'], None
    else:
        rating, confidence_diff = calculate_rating(
            effective_metrics["upside"], bullish_confidence, bearish_confidence,
            rating_settings, confidence_context=confidence_breakdown,
        )

    probability_meta = raw_payload.get("probability_meta") if isinstance(raw_payload.get("probability_meta"), dict) else {}

    def parse_json_object_or_none(value):
        if isinstance(value, dict):
            return value
        if not value:
            return None
        try:
            parsed = json.loads(value)
        except Exception:
            return None
        return parsed if isinstance(parsed, dict) else None

    def parse_scenario_pass_telemetry(row):
        telemetry_json = row["telemetry_json"] if "telemetry_json" in row.keys() else None
        if not telemetry_json:
            return None
        try:
            telemetry = json.loads(telemetry_json)
        except Exception:
            return None
        return telemetry if isinstance(telemetry, dict) else None

    core_evidence_pack = parse_json_object_or_none(version_row["core_evidence_pack_json"]) or parse_json_object_or_none(raw_payload.get("core_evidence_pack"))
    core_evidence_telemetry = parse_json_object_or_none(version_row["core_evidence_telemetry_json"]) or parse_json_object_or_none(raw_payload.get("core_evidence_telemetry"))
    core_evidence_generated_at = version_row["core_evidence_generated_at"] or raw_payload.get("core_evidence_generated_at")
    core_evidence_model = version_row["core_evidence_model"] or raw_payload.get("core_evidence_model")
    core_evidence_reasoning_effort = version_row["core_evidence_reasoning_effort"] or raw_payload.get("core_evidence_reasoning_effort")
    scenario_generation_wall_duration_ms = version_row["scenario_generation_wall_duration_ms"] or raw_payload.get("scenario_generation_wall_duration_ms")

    return {
        "id": version_row["id"],
        "version_number": version_row["version_number"],
        "symbol": version_row["symbol"],
        "company_name": version_row["company_name"],
        "current_price": version_row["current_price"],
        **effective_metrics,
        "overall_confidence": None if support_preview else version_row["confidence_level"],
        "score_methodology": methodology,
        "support_calculation_version": SUPPORT_CALCULATION_V2 if support_preview else None,
        "support_preview": support_preview,
        "bullish_confidence": bullish_confidence,
        "bearish_confidence": bearish_confidence,
        "confidence_diff": confidence_diff,
        "core_bullish_confidence": confidence_breakdown["core_bullish_confidence"],
        "core_bearish_confidence": confidence_breakdown["core_bearish_confidence"],
        "core_confidence_diff": confidence_breakdown["core_confidence_diff"],
        "potential_bullish_confidence": confidence_breakdown["potential_bullish_confidence"],
        "potential_bearish_confidence": confidence_breakdown["potential_bearish_confidence"],
        "potential_confidence_diff": confidence_breakdown["potential_confidence_diff"],
        "bullish_potential_driver_count": confidence_breakdown["bullish_potential_driver_count"],
        "rating": rating,
        **rating_fields,
        "assumptions": version_row["assumptions_text"],
        "business_model": version_row["business_model_text"],
        "business_summary": version_row["business_summary_text"],
        "created_at": version_row["created_at"],
        "source_trigger": version_row["source_trigger"],
        "scenario_prompt": prompt_text,
        "core_evidence_pack": core_evidence_pack,
        "core_evidence_generated_at": core_evidence_generated_at,
        "core_evidence_model": core_evidence_model,
        "core_evidence_reasoning_effort": core_evidence_reasoning_effort,
        "core_evidence_telemetry": core_evidence_telemetry,
        "scenario_generation_wall_duration_ms": scenario_generation_wall_duration_ms,
        "ai_scenario_probabilities": probability_meta.get("ai_scenario_probabilities"),
        "backend_scenario_probabilities": probability_meta.get("backend_scenario_probabilities"),
        "final_scenario_probabilities": probability_meta.get("final_scenario_probabilities"),
        "probability_source_mode_used": probability_meta.get("probability_source_mode_used"),
        "backend_probability_meta": probability_meta.get("backend_probability_meta"),
        "scenarios": enriched_scenarios,
        "key_variables": describe_key_variable_changes(conn, [
            {**dict(v), "score_methodology": methodology,
             "source_variable_ids": json.loads(v["source_variable_ids_json"])
             if v["source_variable_ids_json"] else None,
             "reviewed_new_variable": v["reviewed_new_variable"] == 1}
            for v in key_variables
        ]),
        "removed_variables": removed_variables,
        "scenario_passes": [
            {
                "pass_index": row["pass_index"],
                "raw_response_text": row["raw_response_text"],
                "parsed_json": json.loads(row["parsed_json"]) if row["parsed_json"] else None,
                "validation_status": row["validation_status"],
                "rejection_reason": row["rejection_reason"],
                "quality_score": row["quality_score"],
                "is_outlier": bool(row["is_outlier"]),
                "telemetry": parse_scenario_pass_telemetry(row),
                "created_at": row["created_at"],
            }
            for row in scenario_passes
        ],
    }


EXTERNAL_SCENARIO_NAMES = ("Bear", "Base", "Bull")

def _analysis_version_exists(conn, version_id):
    try:
        normalized_id = int(version_id)
    except (TypeError, ValueError):
        raise ValueError("Invalid analysis version id")
    row = conn.execute("SELECT id FROM analysis_versions WHERE id = ?", (normalized_id,)).fetchone()
    if not row:
        raise ValueError("Analysis version not found")
    return normalized_id


def _normalize_external_weight(value):
    weight = _safe_external_float(value, "External scenario weight")
    if weight < 0:
        raise ValueError("External scenario weight cannot be negative")
    if weight > 100:
        raise ValueError("External scenario weight cannot exceed 100%")
    return weight / 100.0 if weight > 1.0 else weight


def _safe_external_float(value, field_name):
    if isinstance(value, bool):
        raise ValueError(f"{field_name} must be numeric")
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        raise ValueError(f"{field_name} must be numeric")
    if not math.isfinite(number):
        raise ValueError(f"{field_name} must be numeric")
    return number


def _normalize_external_scenario_payload(raw_scenarios, current_price=None):
    if isinstance(raw_scenarios, str):
        try:
            raw_scenarios = json.loads(raw_scenarios)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Scenario JSON is invalid: {exc.msg}")
    if not isinstance(raw_scenarios, dict):
        raise ValueError("Scenario JSON must be an object")
    scenarios = raw_scenarios.get("scenarios")
    if not isinstance(scenarios, list):
        raise ValueError("Scenario JSON must include a scenarios array")
    if len(scenarios) != 3:
        raise ValueError("Scenario JSON must include exactly 3 scenarios")

    by_name = {}
    for index, item in enumerate(scenarios):
        if not isinstance(item, dict):
            raise ValueError(f"scenarios[{index}] must be an object")
        name = item.get("name") or item.get("scenario_name")
        if name not in EXTERNAL_SCENARIO_NAMES:
            raise ValueError("Scenario names must be exactly Bear, Base, and Bull")
        if name in by_name:
            raise ValueError("Duplicate scenario names are not allowed")
        price_low = _safe_external_float(item.get("price_low"), f"{name}.price_low")
        price_high = _safe_external_float(item.get("price_high"), f"{name}.price_high")
        probability = _safe_external_float(item.get("probability"), f"{name}.probability")
        if price_low <= 0 or price_high <= 0:
            raise ValueError(f"{name} price values must be greater than 0")
        if price_low > price_high:
            raise ValueError(f"{name} price_low cannot exceed price_high")
        if probability < 0:
            raise ValueError(f"{name} probability cannot be negative")
        by_name[name] = {
            "scenario_name": name,
            "price_low": price_low,
            "price_high": price_high,
            "probability": probability,
        }

    missing = [name for name in EXTERNAL_SCENARIO_NAMES if name not in by_name]
    if missing:
        raise ValueError("Scenario JSON must include Bear, Base, and Bull")

    probability_sum = sum(item["probability"] for item in by_name.values())
    if abs(probability_sum - 100.0) <= 0.05:
        divisor = 100.0
    elif abs(probability_sum - 1.0) <= 0.0005:
        divisor = 1.0
    else:
        raise ValueError("Scenario probabilities must sum to 100 or 1")

    normalized = []
    for name in EXTERNAL_SCENARIO_NAMES:
        item = dict(by_name[name])
        item["probability"] = item["probability"] / divisor
        normalized.append(enrich_scenario_with_midpoints(item, current_price=current_price, default_cagr=None))
    _require_scenario_order(normalized, "External scenario set")
    return _normalize_probabilities(normalized)


def _populate_external_scenario_midpoints(item, current_price=None):
    return enrich_scenario_with_midpoints(item, current_price=current_price, default_cagr=None)


def _external_scenario_json_for_edit(scenarios):
    payload = {
        "scenarios": [
            {
                "name": item.get("scenario_name") or item.get("name"),
                "price_low": item.get("price_low"),
                "price_high": item.get("price_high"),
                "probability": round(_safe_external_float(item.get("probability"), "External probability") * 100.0, 6),
            }
            for item in scenarios
        ]
    }
    return json.dumps(payload, indent=2)


def _serialize_external_scenario_row(row):
    # A damaged contribution must not make its parent version unreadable.
    # Never invent a zero probability to populate an editable scenario.
    scenarios = []
    validation_error = None
    try:
        saved = json.loads(row["scenarios_json"] or "[]")
        if not isinstance(saved, list) or not all(isinstance(s, dict) for s in saved):
            raise ValueError("Expected scenario objects")
        scenarios = saved
        if len(scenarios) != len(SCENARIO_ORDER) or any(
                type(s.get(key)) not in (int, float)
                for s in scenarios for key in ("price_low", "price_high", "probability")):
            raise ValueError("Incomplete saved scenario values")
        scenario_json = _external_scenario_json_for_edit(scenarios)
    except (TypeError, ValueError):
        scenario_json = None
        validation_error = f"External scenario set {row['id']} contains invalid scenario data"
    return {
        "id": row["id"],
        "analysis_version_id": row["analysis_version_id"],
        "title": row["title"],
        "source_notes": row["source_notes"],
        "external_weight": row["external_weight"],
        "external_weight_percent": row["external_weight"] * 100.0,
        "scenarios": scenarios,
        "agent_runs": json.loads(row["agent_runs_json"]) if row["agent_runs_json"] else None,
        "core_evidence_pack": json.loads(row["core_evidence_pack_json"]) if row["core_evidence_pack_json"] else None,
        "scenario_json": scenario_json,
        **({"validation_error": validation_error} if validation_error else {}),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def list_external_scenarios(conn, version_id):
    version_id = _analysis_version_exists(conn, version_id)
    rows = conn.execute(
        """
        SELECT id, analysis_version_id, title, source_notes, external_weight, scenarios_json,
               agent_runs_json, core_evidence_pack_json, created_at, updated_at
        FROM analysis_external_scenarios
        WHERE analysis_version_id = ?
        ORDER BY created_at ASC, id ASC
        """,
        (version_id,),
    ).fetchall()
    return [_serialize_external_scenario_row(row) for row in rows]


def _mark_final_scenario_overlay_stale(conn, version_id):
    conn.execute(
        "UPDATE analysis_final_scenario_overlays SET is_stale = 1, updated_at = ? WHERE analysis_version_id = ?",
        (utc_now_iso(), version_id),
    )


def _delete_final_overlay_if_no_external_scenarios(conn, version_id):
    remaining = conn.execute(
        "SELECT COUNT(*) AS count FROM analysis_external_scenarios WHERE analysis_version_id = ?",
        (version_id,),
    ).fetchone()["count"]
    if remaining == 0:
        conn.execute("DELETE FROM analysis_final_scenario_overlays WHERE analysis_version_id = ?", (version_id,))
        return True
    _mark_final_scenario_overlay_stale(conn, version_id)
    return False


def _normalize_external_scenario_record_payload(payload, current_price=None):
    payload = payload or {}
    title = str(payload.get("title") or "").strip()
    if not title:
        raise ValueError("External scenario title is required")
    weight_value = payload.get("external_weight", payload.get("weight"))
    external_weight = _normalize_external_weight(weight_value)
    source_notes = payload.get("source_notes", payload.get("notes"))
    source_notes = str(source_notes).strip() if source_notes is not None else None
    raw_scenarios = payload.get("scenario_json")
    if raw_scenarios is None:
        raw_scenarios = payload.get("scenarios_json")
    if raw_scenarios is None:
        raw_scenarios = {"scenarios": payload.get("scenarios")}
    scenarios = _normalize_external_scenario_payload(raw_scenarios, current_price=current_price)
    return title, source_notes, external_weight, scenarios


def create_external_scenario(conn, version_id, payload, *, commit=True, agent_runs=None, evidence_pack=None):
    version_id = _analysis_version_exists(conn, version_id)
    version = conn.execute("SELECT current_price FROM analysis_versions WHERE id = ?", (version_id,)).fetchone()
    title, source_notes, external_weight, scenarios = _normalize_external_scenario_record_payload(payload, current_price=version["current_price"] if version else None)
    now = utc_now_iso()
    cur = conn.execute(
        """
        INSERT INTO analysis_external_scenarios (
            analysis_version_id, title, source_notes, external_weight, scenarios_json, agent_runs_json,
            core_evidence_pack_json, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (version_id, title, source_notes, external_weight, json.dumps(scenarios),
         json.dumps(agent_runs, ensure_ascii=False) if agent_runs is not None else None,
         json.dumps(evidence_pack, ensure_ascii=False) if evidence_pack is not None else None, now, now),
    )
    _mark_final_scenario_overlay_stale(conn, version_id)
    if commit:
        conn.commit()
    row = conn.execute("SELECT * FROM analysis_external_scenarios WHERE id = ?", (cur.lastrowid,)).fetchone()
    return _serialize_external_scenario_row(row)


def update_external_scenario(conn, version_id, external_id, payload):
    version_id = _analysis_version_exists(conn, version_id)
    try:
        external_id = int(external_id)
    except (TypeError, ValueError):
        raise ValueError("Invalid external scenario id")
    existing = conn.execute(
        "SELECT id, scenarios_json FROM analysis_external_scenarios WHERE id = ? AND analysis_version_id = ?",
        (external_id, version_id),
    ).fetchone()
    if not existing:
        raise ValueError("External scenario not found")
    version = conn.execute("SELECT current_price FROM analysis_versions WHERE id = ?", (version_id,)).fetchone()
    title, source_notes, external_weight, scenarios = _normalize_external_scenario_record_payload(payload, current_price=version["current_price"] if version else None)
    old_scenarios = json.loads(existing["scenarios_json"])
    same_scenarios = len(old_scenarios) == len(scenarios) and all(
        old["scenario_name"] == new["scenario_name"] and all(
            math.isclose(float(old[field]), float(new[field]), rel_tol=0, abs_tol=1e-6)
            for field in ("price_low", "price_high", "probability")
        )
        for old, new in zip(old_scenarios, scenarios)
    )
    now = utc_now_iso()
    conn.execute(
        """
        UPDATE analysis_external_scenarios
        SET title = ?, source_notes = ?, external_weight = ?, scenarios_json = ?,
            agent_runs_json = CASE WHEN ? THEN agent_runs_json ELSE NULL END,
            core_evidence_pack_json = CASE WHEN ? THEN core_evidence_pack_json ELSE NULL END, updated_at = ?
        WHERE id = ? AND analysis_version_id = ?
        """,
        (title, source_notes, external_weight, json.dumps(scenarios),
         1 if same_scenarios else 0, 1 if same_scenarios else 0, now, external_id, version_id),
    )
    _mark_final_scenario_overlay_stale(conn, version_id)
    conn.commit()
    row = conn.execute("SELECT * FROM analysis_external_scenarios WHERE id = ?", (external_id,)).fetchone()
    return _serialize_external_scenario_row(row)


def delete_external_scenario(conn, version_id, external_id):
    version_id = _analysis_version_exists(conn, version_id)
    try:
        external_id = int(external_id)
    except (TypeError, ValueError):
        raise ValueError("Invalid external scenario id")
    row = conn.execute(
        "SELECT id, title FROM analysis_external_scenarios WHERE id = ? AND analysis_version_id = ?",
        (external_id, version_id),
    ).fetchone()
    if not row:
        raise ValueError("External scenario not found")
    conn.execute("DELETE FROM analysis_external_scenarios WHERE id = ? AND analysis_version_id = ?", (external_id, version_id))
    deleted_overlay = _delete_final_overlay_if_no_external_scenarios(conn, version_id)
    conn.commit()
    return {"id": external_id, "title": row["title"], "deleted_final_overlay": deleted_overlay}


def get_effective_analysis_metrics(conn, version_id, expected_price, expected_cagr, upside):
    original = {
        "expected_price_original": expected_price,
        "expected_cagr_original": expected_cagr,
        "upside_original": upside,
    }
    row = conn.execute(
        """
        SELECT expected_price, expected_cagr, upside, is_stale
        FROM analysis_final_scenario_overlays
        WHERE analysis_version_id = ?
        """,
        (version_id,),
    ).fetchone()
    uses_overlay = bool(row and not row["is_stale"])
    effective_price = row["expected_price"] if uses_overlay else expected_price
    effective_cagr = row["expected_cagr"] if uses_overlay else expected_cagr
    effective_upside = row["upside"] if uses_overlay else upside
    return {
        **original,
        "expected_price_effective": effective_price,
        "expected_cagr_effective": effective_cagr,
        "upside_effective": effective_upside,
        "expected_price": effective_price,
        "expected_cagr": effective_cagr,
        "upside": effective_upside,
        "uses_final_scenario_overlay": uses_overlay,
        "final_scenario_stale": bool(row and row["is_stale"]),
    }


def get_effective_analysis_scenarios(conn, version_id):
    """Return the same internal/final scenario set used by the active analysis view."""
    overlay = conn.execute(
        """
        SELECT final_scenarios_json, is_stale
        FROM analysis_final_scenario_overlays
        WHERE analysis_version_id = ?
        """,
        (version_id,),
    ).fetchone()
    if overlay and not overlay["is_stale"]:
        try:
            scenarios = json.loads(overlay["final_scenarios_json"] or "[]")
        except (TypeError, ValueError, json.JSONDecodeError):
            scenarios = []
        return scenarios, "final_scenario_overlay"

    rows = conn.execute(
        """
        SELECT scenario_name, price_low, price_high, probability
        FROM analysis_version_scenarios
        WHERE analysis_version_id = ?
        ORDER BY CASE scenario_name WHEN 'Bear' THEN 1 WHEN 'Base' THEN 2 WHEN 'Bull' THEN 3 ELSE 99 END
        """,
        (version_id,),
    ).fetchall()
    return [dict(row) for row in rows], "internal_scenarios"


def _serialize_final_overlay_row(row):
    if not row:
        return None
    validation_error = None
    try:
        scenarios = json.loads(row['final_scenarios_json'] or '[]')
        if not isinstance(scenarios, list):
            raise ValueError('Expected a scenario list')
    except (TypeError, ValueError):
        scenarios = []
        validation_error = 'Saved final scenario JSON is invalid; repair or recalculate the overlay'
    return {
        "id": row["id"],
        "analysis_version_id": row["analysis_version_id"],
        "bakingmoney_weight": row["bakingmoney_weight"],
        "bakingmoney_weight_percent": row["bakingmoney_weight"] * 100.0,
        "external_total_weight": row["external_total_weight"],
        "external_total_weight_percent": row["external_total_weight"] * 100.0,
        "scenarios": scenarios,
        **({'validation_error': validation_error} if validation_error else {}),
        "expected_price": row["expected_price"],
        "expected_cagr": row["expected_cagr"],
        "upside": row["upside"],
        "recalculated_at": row["recalculated_at"],
        "is_stale": bool(row["is_stale"]),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def get_final_scenario_overlay(conn, version_id):
    version_id = _analysis_version_exists(conn, version_id)
    row = conn.execute("SELECT * FROM analysis_final_scenario_overlays WHERE analysis_version_id = ?", (version_id,)).fetchone()
    return _serialize_final_overlay_row(row)


def _external_overlay_summary(conn, version_id):
    external_scenarios = list_external_scenarios(conn, version_id)
    external_total_weight = sum(float(item["external_weight"] or 0) for item in external_scenarios)
    overlay = get_final_scenario_overlay(conn, version_id)
    return {
        "external_scenarios": external_scenarios,
        "final_scenario_overlay": overlay,
        "final_scenario_stale": bool(overlay and overlay.get("is_stale")),
        "external_total_weight": external_total_weight,
        "external_total_weight_percent": external_total_weight * 100.0,
        "bakingmoney_weight": max(0.0, 1.0 - external_total_weight),
        "bakingmoney_weight_percent": max(0.0, 1.0 - external_total_weight) * 100.0,
    }


def _validate_overlay_component(scenarios, source):
    _require_scenario_order(scenarios, source)
    probabilities = [_safe_external_float(row["probability"], f"{source} probability") for row in scenarios]
    # Stored probabilities are fractions. Use the existing external import
    # tolerance so final normalization cannot hide a missing distribution.
    if not all(0 <= p <= 1 for p in probabilities) or abs(sum(probabilities) - 1) > 0.0005:
        raise AnalysisValidationError(f"{source} requires valid probabilities totaling 1")


def _blend_scenario_overlay(conn, version_id, external_scenarios, current_price):
    """Validate the same blend on a dry run and inside the saving transaction."""
    bakingmoney_rows = conn.execute(
        """
        SELECT scenario_name, price_low, price_mid, price_high, cagr_low, cagr_mid, cagr_high, probability
        FROM analysis_version_scenarios
        WHERE analysis_version_id = ?
        ORDER BY CASE scenario_name WHEN 'Bear' THEN 1 WHEN 'Base' THEN 2 WHEN 'Bull' THEN 3 ELSE 99 END
        """,
        (version_id,),
    ).fetchall()
    _validate_overlay_component(bakingmoney_rows, f"BakingMoney version {version_id}")
    bakingmoney = {row["scenario_name"]: dict(row) for row in bakingmoney_rows}
    if not external_scenarios:
        raise ValueError("Add at least one external scenario before recalculating")
    for external in external_scenarios:
        source = f"External scenario set {external.get('id', 'preview')}"
        if external.get("validation_error"):
            raise AnalysisValidationError(external["validation_error"])
        _validate_overlay_component(external["scenarios"], source)
        if not 0 <= external["external_weight"] <= 1:
            raise AnalysisValidationError(f"{source} weight must be between 0 and 1")
    total_external_weight = sum(item["external_weight"] for item in external_scenarios)
    if total_external_weight > 1.0 + 1e-9:
        raise ValueError("External scenario weights total more than 100%. Reduce weights before recalculating.")
    bakingmoney_weight = max(0.0, 1.0 - total_external_weight)

    final_scenarios = []
    for name in EXTERNAL_SCENARIO_NAMES:
        base = bakingmoney[name]
        blended = {
            "scenario_name": name,
            "price_low": float(base["price_low"]) * bakingmoney_weight,
            "price_high": float(base["price_high"]) * bakingmoney_weight,
            "probability": float(base["probability"]) * bakingmoney_weight,
        }
        for external in external_scenarios:
            scenario = next(item for item in external["scenarios"] if item["scenario_name"] == name)
            weight = external["external_weight"]
            blended["price_low"] += float(scenario["price_low"]) * weight
            blended["price_high"] += float(scenario["price_high"]) * weight
            blended["probability"] += float(scenario["probability"]) * weight
        final_scenarios.append(blended)

    _require_scenario_order(final_scenarios, "Final scenario overlay")
    final_scenarios = enrich_scenarios_with_midpoints(
        _normalize_probabilities(final_scenarios), current_price=current_price, default_cagr=None
    )
    return final_scenarios, total_external_weight, bakingmoney_weight


def recalculate_final_scenario_overlay(conn, version_id, *, commit=True):
    # Work submissions already own the writer. Standalone recalculation needs
    # the same protection from a manual edit between validation and publication.
    owns_transaction = not conn.in_transaction
    if owns_transaction:
        conn.execute("BEGIN IMMEDIATE")
    try:
        overlay = _write_final_scenario_overlay(conn, version_id)
        if commit:
            conn.commit()
        return overlay
    except Exception:
        if owns_transaction:
            conn.rollback()
        raise


def _write_final_scenario_overlay(conn, version_id):
    version_id = _analysis_version_exists(conn, version_id)
    version = conn.execute("SELECT id, current_price FROM analysis_versions WHERE id = ?", (version_id,)).fetchone()
    final_scenarios, total_external_weight, bakingmoney_weight = _blend_scenario_overlay(
        conn, version_id, list_external_scenarios(conn, version_id), version["current_price"]
    )
    expected_price = calculate_expected_price(final_scenarios)
    expected_cagr = calculate_expected_cagr_from_price(expected_price, version["current_price"])
    upside = calculate_upside(expected_price, version["current_price"])
    now = utc_now_iso()
    conn.execute(
        """
        INSERT INTO analysis_final_scenario_overlays (
            analysis_version_id, bakingmoney_weight, external_total_weight, final_scenarios_json,
            expected_price, expected_cagr, upside, recalculated_at, is_stale, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
        ON CONFLICT(analysis_version_id) DO UPDATE SET
          bakingmoney_weight = excluded.bakingmoney_weight,
          external_total_weight = excluded.external_total_weight,
          final_scenarios_json = excluded.final_scenarios_json,
          expected_price = excluded.expected_price,
          expected_cagr = excluded.expected_cagr,
          upside = excluded.upside,
          recalculated_at = excluded.recalculated_at,
          is_stale = 0,
          updated_at = excluded.updated_at
        """,
        (
            version_id,
            bakingmoney_weight,
            total_external_weight,
            json.dumps(final_scenarios),
            expected_price,
            expected_cagr,
            upside,
            now,
            now,
            now,
        ),
    )
    return get_final_scenario_overlay(conn, version_id)


def _get_saved_business_model_edit(conn, root_id):
    draft = conn.execute(
        "SELECT based_on_version_id, business_model_text, updated_at FROM analysis_business_model_edits WHERE analysis_root_id = ?",
        (root_id,),
    ).fetchone()
    if not draft:
        return None
    return {
        "based_on_version_id": draft["based_on_version_id"],
        "business_model": draft["business_model_text"],
        "updated_at": draft["updated_at"],
    }


def _get_saved_business_summary_edit(conn, root_id):
    draft = conn.execute(
        "SELECT based_on_version_id, business_summary_text, updated_at FROM analysis_business_summary_edits WHERE analysis_root_id = ?",
        (root_id,),
    ).fetchone()
    if not draft:
        return None
    return {
        "based_on_version_id": draft["based_on_version_id"],
        "business_summary": draft["business_summary_text"],
        "updated_at": draft["updated_at"],
    }


def get_earnings_calendar_release_history_for_symbol(conn, symbol):
    normalized_symbol = normalize_symbol(symbol)
    if not normalized_symbol:
        return []
    rows = conn.execute(
        """
        SELECT id, fiscal_year, fiscal_quarter, release_date, release_timing
        FROM earnings_calendar_entries
        WHERE symbol = ?
        ORDER BY CASE WHEN release_date IS NULL OR release_date = '' THEN 1 ELSE 0 END ASC,
                 release_date DESC,
                 fiscal_year DESC,
                 CASE fiscal_quarter WHEN 'Q4' THEN 4 WHEN 'Q3' THEN 3 WHEN 'Q2' THEN 2 ELSE 1 END DESC,
                 id DESC
        """,
        (normalized_symbol,),
    ).fetchall()
    return [dict(row) for row in rows]



def get_momentum_snapshot_for_symbol(conn, symbol):
    row = conn.execute(
        """
        SELECT symbol, benchmark_symbol, duration, momentum_score, momentum_label, extension_risk,
               extension_label, momentum_status, warning, bars, first_date, last_date, latest_close,
               trend_score, relative_strength_score, volume_score, price_structure_score, updated_at AS momentum_updated_at
        FROM analysis_momentum_snapshots
        WHERE symbol = ?
        """,
        (normalize_symbol(symbol),),
    ).fetchone()
    return dict(row) if row else None

def get_analysis_detail(conn, symbol, version_id=None):
    root = conn.execute("SELECT id, symbol, manual_price, manual_price_updated_at FROM analysis_roots WHERE symbol = ?", (symbol,)).fetchone()
    if not root:
        return None

    versions = conn.execute(
        """
        SELECT id, version_number, created_at, source_trigger
        FROM analysis_versions
        WHERE analysis_root_id = ?
        ORDER BY version_number ASC
        """,
        (root["id"],),
    ).fetchall()
    if not versions:
        return None

    selected_id = int(version_id) if version_id is not None else versions[-1]["id"]
    selected = conn.execute(
        "SELECT * FROM analysis_versions WHERE id = ? AND analysis_root_id = ?",
        (selected_id, root["id"]),
    ).fetchone()
    if not selected:
        selected = conn.execute(
            "SELECT * FROM analysis_versions WHERE analysis_root_id = ? ORDER BY version_number DESC LIMIT 1",
            (root["id"],),
        ).fetchone()

    draft = conn.execute(
        "SELECT based_on_version_id, key_variables_json, removed_variables_json, updated_at FROM analysis_key_variable_edits WHERE analysis_root_id = ?",
        (root["id"],),
    ).fetchone()

    momentum_snapshot = get_momentum_snapshot_for_symbol(conn, root["symbol"])
    version_payload = _version_payload(conn, selected)
    if version_payload.get("score_methodology") == FIVE_YEAR_OUTCOME_V2:
        try:
            raw_review = json.loads(selected["raw_ai_response"] or "{}")
        except (TypeError, ValueError):
            raw_review = {}
        if not isinstance(raw_review, dict):
            raw_review = {}
        version_payload["review_provenance"] = raw_review.get("review_provenance")
        version_payload["review_provenance_receipt"] = raw_review.get("review_provenance_receipt")
        version_payload["evidence_provenance"] = raw_review.get("evidence_provenance")
        version_payload["evidence_provenance_receipt"] = raw_review.get("evidence_provenance_receipt")
        version_payload["economic_review"] = raw_review.get("economic_review")
        version_payload["economic_review_receipt"] = raw_review.get("economic_review_receipt")
        if raw_review.get('economic_contract_adoption') is not None:
            version_payload['economic_contract_adoption'] = raw_review['economic_contract_adoption']
        version_payload["economic_review_status"] = (
            raw_review["economic_review_receipt"]["status"] if raw_review.get("economic_review_receipt")
            else "not_reviewed_under_contract"
        )
        version_payload["evidence_provenance_status"] = (
            "structurally_validated" if raw_review.get("evidence_provenance_receipt")
            else "unverified"
        )
        version_payload["review_provenance_status"] = (
            "structurally_validated" if raw_review.get("review_provenance_receipt")
            else "unverified"
        )
    version_payload.update({
        "momentum_score": momentum_snapshot.get("momentum_score") if momentum_snapshot else None,
        "momentum_label": momentum_snapshot.get("momentum_label") if momentum_snapshot else None,
        "extension_risk": momentum_snapshot.get("extension_risk") if momentum_snapshot else None,
        "extension_label": momentum_snapshot.get("extension_label") if momentum_snapshot else None,
        "momentum_status": momentum_snapshot.get("momentum_status") if momentum_snapshot else None,
        "momentum_updated_at": momentum_snapshot.get("momentum_updated_at") if momentum_snapshot else None,
    })
    frontier_optionality = get_frontier_optionality(conn, root["symbol"])
    version_payload.update({
        "frontier_optionality_score": frontier_optionality["frontier_optionality_score"],
        "frontier_optionality_notes": frontier_optionality["frontier_optionality_notes"],
    })
    detail = {
        "symbol": root["symbol"],
        "manual_price": root["manual_price"],
        "manual_price_updated_at": root["manual_price_updated_at"],
        "root_id": root["id"],
        "selected_version_id": selected["id"],
        "versions": [dict(v) for v in versions],
        "version": version_payload,
        "momentum": momentum_snapshot,
        "saved_key_variable_edits": {
            "based_on_version_id": draft["based_on_version_id"],
            "updated_at": draft["updated_at"],
            "key_variables": describe_key_variable_changes(
                conn, normalize_key_variables_for_payload(json.loads(draft["key_variables_json"]),
                                                          include_review_provenance=True)),
            "removed_variables": [
                {**item, "change_summary": describe_key_variable_presence_change(item, removed=True)}
                for item in json.loads(draft["removed_variables_json"] or "[]")
            ],
        } if draft else None,
        "saved_business_model_edit": _get_saved_business_model_edit(conn, root["id"]),
        "saved_business_summary_edit": _get_saved_business_summary_edit(conn, root["id"]),
        "frontier_optionality": frontier_optionality,
        "release_history": get_earnings_calendar_release_history_for_symbol(conn, root["symbol"]),
    }
    detail.update(_external_overlay_summary(conn, selected["id"]))
    return detail


def _insert_analysis_version(
    conn,
    root_id,
    symbol,
    company_name,
    current_price,
    business_model,
    business_summary,
    assumptions,
    scenarios,
    key_variables,
    raw_ai_response,
    source_trigger,
    scenario_passes=None,
    core_evidence_pack=None,
    core_evidence_generated_at=None,
    core_evidence_model=None,
    core_evidence_reasoning_effort=None,
    core_evidence_telemetry=None,
    scenario_generation_wall_duration_ms=None,
    base_version_id=None,
    removed_variables=None,
    require_variable_review=False,
    score_methodology=LEGACY_SCORE_METHODOLOGY,
):
    if score_methodology not in (LEGACY_SCORE_METHODOLOGY, FIVE_YEAR_OUTCOME_V2):
        raise AnalysisValidationError("Unsupported key-variable score methodology")
    latest_methodology = conn.execute(
        "SELECT score_methodology FROM analysis_versions WHERE analysis_root_id = ? ORDER BY version_number DESC LIMIT 1",
        (root_id,),
    ).fetchone()
    if (latest_methodology and latest_methodology["score_methodology"] == FIVE_YEAR_OUTCOME_V2
            and score_methodology != FIVE_YEAR_OUTCOME_V2):
        raise AnalysisValidationError("A v2 analysis cannot be followed by an untagged legacy version")
    if base_version_id is not None:
        base_methodology = conn.execute(
            "SELECT score_methodology FROM analysis_versions WHERE id = ?", (base_version_id,),
        ).fetchone()
        if (base_methodology and base_methodology["score_methodology"] == FIVE_YEAR_OUTCOME_V2
                and score_methodology != FIVE_YEAR_OUTCOME_V2):
            raise AnalysisValidationError(
                "New-rubric analysis versions require the versioned Work-agent submission workflow"
            )
    removed_snapshots = validate_variable_change_review(
        conn, base_version_id, key_variables, removed_variables, require_review=require_variable_review
    )
    latest = conn.execute(
        """SELECT MAX(r.last_version_number, COALESCE(MAX(v.version_number), 0)) AS latest
           FROM analysis_roots r LEFT JOIN analysis_versions v ON v.analysis_root_id = r.id
           WHERE r.id = ?""",
        (root_id,),
    ).fetchone()["latest"]
    version_number = latest + 1
    now = utc_now_iso()

    _require_scenario_order(scenarios, "Analysis version")
    scenarios_with_cagr = enrich_scenarios_with_midpoints(scenarios, current_price=current_price)
    expected_price = calculate_expected_price(scenarios_with_cagr)
    expected_cagr = calculate_expected_cagr_from_price(expected_price, current_price)
    upside = calculate_upside(expected_price, current_price)
    confidence = None if score_methodology == FIVE_YEAR_OUTCOME_V2 else calculate_overall_confidence(key_variables)

    conn.execute(
        """
        INSERT INTO analysis_versions (
            analysis_root_id, version_number, symbol, company_name, current_price, expected_price,
            expected_cagr, upside, confidence_level, assumptions_text, business_model_text, business_summary_text,
            raw_ai_response, core_evidence_pack_json, core_evidence_generated_at, core_evidence_model,
            core_evidence_reasoning_effort, core_evidence_telemetry_json, scenario_generation_wall_duration_ms,
            source_trigger, created_at, score_methodology
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            root_id,
            version_number,
            symbol,
            company_name,
            current_price,
            expected_price,
            expected_cagr,
            upside,
            confidence,
            assumptions,
            business_model,
            business_summary,
            raw_ai_response,
            json.dumps(core_evidence_pack, ensure_ascii=False) if isinstance(core_evidence_pack, dict) else None,
            core_evidence_generated_at,
            core_evidence_model,
            core_evidence_reasoning_effort,
            json.dumps(core_evidence_telemetry, ensure_ascii=False) if isinstance(core_evidence_telemetry, dict) else None,
            scenario_generation_wall_duration_ms,
            source_trigger,
            now,
            score_methodology,
        ),
    )
    version_id = conn.execute("SELECT last_insert_rowid() AS id").fetchone()["id"]

    for scenario in scenarios_with_cagr:
        conn.execute(
            """
            INSERT INTO analysis_version_scenarios (
                analysis_version_id, scenario_name, price_low, price_mid, price_high, cagr_low,
                cagr_mid, cagr_high, probability, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                version_id,
                scenario["scenario_name"],
                scenario["price_low"],
                scenario.get("price_mid"),
                scenario["price_high"],
                scenario.get("cagr_low"),
                scenario.get("cagr_mid"),
                scenario.get("cagr_high"),
                scenario["probability"],
                now,
            ),
        )

    for variable in key_variables:
        conn.execute(
            """
            INSERT INTO analysis_version_key_variables (
                analysis_version_id, variable_text, variable_type, driver_category, confidence, importance,
                source_variable_ids_json, justification, reviewed_new_variable, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                version_id,
                variable["variable_text"],
                variable["variable_type"],
                normalized_driver_category(variable.get("driver_category")),
                variable["confidence"],
                variable["importance"],
                json.dumps(variable.get("source_variable_ids", [])),
                variable.get("justification") or None,
                1 if require_variable_review and not variable.get("source_variable_ids") else None,
                now,
            ),
        )

    for removed in removed_snapshots:
        conn.execute(
            """INSERT INTO analysis_version_removed_variables
               (analysis_version_id, source_variable_id, variable_text, variable_type,
                driver_category, confidence, importance, justification)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (version_id, removed["source_variable_id"], removed["variable_text"],
             removed["variable_type"], removed["driver_category"], removed["confidence"],
             removed["importance"], removed["justification"]),
        )

    for scenario_pass in scenario_passes or []:
        conn.execute(
            """
            INSERT INTO analysis_version_scenario_passes (
                analysis_version_id, pass_index, raw_response_text, parsed_json,
                validation_status, rejection_reason, quality_score, is_outlier, telemetry_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                version_id,
                scenario_pass.get("pass_index"),
                scenario_pass.get("raw_response_text"),
                json.dumps(scenario_pass.get("parsed_json")) if scenario_pass.get("parsed_json") is not None else None,
                scenario_pass.get("validation_status", "unknown"),
                scenario_pass.get("rejection_reason"),
                scenario_pass.get("quality_score"),
                1 if scenario_pass.get("is_outlier") else 0,
                json.dumps(scenario_pass.get("telemetry"), ensure_ascii=False)
                if isinstance(scenario_pass.get("telemetry"), dict)
                else None,
                scenario_pass.get("created_at", now),
            ),
        )

    conn.execute(
        "UPDATE analysis_roots SET updated_at = ?, last_version_number = ? WHERE id = ?",
        (now, version_number, root_id),
    )
    return version_id


def upsert_analysis(conn, symbol, current_price=None):
    if current_price is None:
        manual = conn.execute("SELECT manual_price FROM analysis_roots WHERE symbol = ?", (symbol,)).fetchone()
        if manual and is_valid_market_price(manual["manual_price"]):
            current_price = manual["manual_price"]
    prior = conn.execute(
        """SELECT v.id FROM analysis_versions v JOIN analysis_roots r ON r.id = v.analysis_root_id
           WHERE r.symbol = ? ORDER BY v.version_number DESC LIMIT 1""", (symbol,)
    ).fetchone()
    base_version_id = prior["id"] if prior else None
    ai_result = request_ai_analysis(symbol, current_price=current_price, base_version_id=base_version_id)
    parsed = ai_result["parsed"]

    if parsed["symbol"] != symbol:
        parsed["symbol"] = symbol

    now = utc_now_iso()
    conn.execute("BEGIN")
    try:
        conn.execute(
            """
            INSERT INTO analysis_roots (symbol, created_at, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(symbol) DO NOTHING
            """,
            (symbol, now, now),
        )
        root_id = conn.execute("SELECT id FROM analysis_roots WHERE symbol = ?", (symbol,)).fetchone()["id"]

        _insert_analysis_version(
            conn=conn,
            root_id=root_id,
            symbol=symbol,
            company_name=ai_result["company_name"],
            current_price=ai_result["effective_price"],
            business_model=ai_result["business_model"]["business_model"],
            business_summary=ai_result["business_model"]["business_summary"],
            assumptions=parsed["assumptions"],
            scenarios=parsed["scenarios"],
            key_variables=ai_result["key_variables"],
            raw_ai_response=json.dumps(ai_result["raw"]),
            source_trigger="initial_generation",
            base_version_id=base_version_id,
            removed_variables=ai_result["removed_variables"],
            require_variable_review=True,
            scenario_passes=ai_result["raw"].get("step3_runs", []),
            core_evidence_pack=ai_result["raw"].get("core_evidence_pack"),
            core_evidence_generated_at=ai_result["raw"].get("core_evidence_generated_at"),
            core_evidence_model=ai_result["raw"].get("core_evidence_model"),
            core_evidence_reasoning_effort=ai_result["raw"].get("core_evidence_reasoning_effort"),
            core_evidence_telemetry=ai_result["raw"].get("core_evidence_telemetry"),
            scenario_generation_wall_duration_ms=ai_result["raw"].get("scenario_generation_wall_duration_ms"),
        )

        conn.execute("DELETE FROM analysis_key_variable_edits WHERE analysis_root_id = ?", (root_id,))
        conn.commit()
    except Exception:
        conn.rollback()
        raise

    return get_analysis_detail(conn, symbol)


def save_key_variable_edits(conn, symbol, version_id, key_variables, removed_variables=None):
    normalized = _normalize_manual_key_variables(key_variables)
    root = conn.execute("SELECT id FROM analysis_roots WHERE symbol = ?", (symbol,)).fetchone()
    if not root:
        raise ValueError("Analysis symbol not found")

    base = conn.execute(
        "SELECT id FROM analysis_versions WHERE id = ? AND analysis_root_id = ?",
        (version_id, root["id"]),
    ).fetchone()
    if not base:
        raise ValueError("Base version not found")

    normalized_removed = validate_variable_change_review(conn, version_id, normalized, removed_variables)
    for variable in normalized:
        variable["reviewed_new_variable"] = not variable["source_variable_ids"]

    now = utc_now_iso()
    conn.execute(
        """
        INSERT INTO analysis_key_variable_edits (analysis_root_id, based_on_version_id, key_variables_json, removed_variables_json, updated_at)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(analysis_root_id) DO UPDATE SET
          based_on_version_id = excluded.based_on_version_id,
          key_variables_json = excluded.key_variables_json,
          removed_variables_json = excluded.removed_variables_json,
          updated_at = excluded.updated_at
        """,
        (root["id"], version_id, json.dumps(normalized), json.dumps(normalized_removed), now),
    )
    conn.commit()
    return get_analysis_detail(conn, symbol, version_id=version_id)


def save_business_model_edit(conn, symbol, version_id, business_model):
    if not isinstance(business_model, str) or not business_model.strip():
        raise AnalysisValidationError("business_model is required")

    root = conn.execute("SELECT id FROM analysis_roots WHERE symbol = ?", (symbol,)).fetchone()
    if not root:
        raise ValueError("Analysis symbol not found")

    base = conn.execute(
        "SELECT id FROM analysis_versions WHERE id = ? AND analysis_root_id = ?",
        (version_id, root["id"]),
    ).fetchone()
    if not base:
        raise ValueError("Base version not found")

    now = utc_now_iso()
    conn.execute(
        """
        INSERT INTO analysis_business_model_edits (analysis_root_id, based_on_version_id, business_model_text, updated_at)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(analysis_root_id) DO UPDATE SET
          based_on_version_id = excluded.based_on_version_id,
          business_model_text = excluded.business_model_text,
          updated_at = excluded.updated_at
        """,
        (root["id"], version_id, business_model.strip(), now),
    )
    conn.commit()
    return get_analysis_detail(conn, symbol, version_id=version_id)


def save_business_summary_edit(conn, symbol, version_id, business_summary):
    if not isinstance(business_summary, str):
        raise AnalysisValidationError("business_summary must be a string")

    root = conn.execute("SELECT id FROM analysis_roots WHERE symbol = ?", (symbol,)).fetchone()
    if not root:
        raise ValueError("Analysis symbol not found")

    base = conn.execute(
        "SELECT id FROM analysis_versions WHERE id = ? AND analysis_root_id = ?",
        (version_id, root["id"]),
    ).fetchone()
    if not base:
        raise ValueError("Base version not found")

    now = utc_now_iso()
    conn.execute(
        """
        INSERT INTO analysis_business_summary_edits (analysis_root_id, based_on_version_id, business_summary_text, updated_at)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(analysis_root_id) DO UPDATE SET
          based_on_version_id = excluded.based_on_version_id,
          business_summary_text = excluded.business_summary_text,
          updated_at = excluded.updated_at
        """,
        (root["id"], version_id, business_summary.strip(), now),
    )
    conn.commit()
    return get_analysis_detail(conn, symbol, version_id=version_id)


def normalize_frontier_optionality_score(value):
    if value is None or value == "":
        return 0.0
    try:
        score = float(value)
    except (TypeError, ValueError):
        raise ValueError("frontier_optionality_score must be numeric")
    if not math.isfinite(score):
        raise ValueError("frontier_optionality_score must be numeric")
    if score < 0.0:
        raise ValueError("frontier_optionality_score cannot be below 0")
    if score > 5.0:
        raise ValueError("frontier_optionality_score cannot exceed 5")
    return score


def get_frontier_optionality(conn, symbol):
    normalized = normalize_symbol(symbol)
    if not normalized:
        return {
            "symbol": normalized,
            "frontier_optionality_score": 0.0,
            "frontier_optionality_notes": "",
            "created_at": None,
            "updated_at": None,
        }
    row = conn.execute(
        """
        SELECT symbol, frontier_optionality_score, frontier_optionality_notes, created_at, updated_at
        FROM analysis_frontier_optionality
        WHERE symbol = ?
        """,
        (normalized,),
    ).fetchone()
    if row:
        payload = dict(row)
        payload["frontier_optionality_score"] = normalize_frontier_optionality_score(payload.get("frontier_optionality_score"))
        payload["frontier_optionality_notes"] = payload.get("frontier_optionality_notes") or ""
        return payload
    return {
        "symbol": normalized,
        "frontier_optionality_score": 0.0,
        "frontier_optionality_notes": "",
        "created_at": None,
        "updated_at": None,
    }


def save_frontier_optionality(conn, symbol, score, notes=None):
    normalized = normalize_symbol(symbol)
    if not normalized:
        raise ValueError("Symbol is required")
    root = conn.execute("SELECT symbol FROM analysis_roots WHERE symbol = ?", (normalized,)).fetchone()
    if not root:
        raise ValueError("Analysis symbol not found")
    normalized_score = normalize_frontier_optionality_score(score)
    if notes is None:
        existing = conn.execute(
            "SELECT frontier_optionality_notes FROM analysis_frontier_optionality WHERE symbol = ?",
            (normalized,),
        ).fetchone()
        normalized_notes = existing["frontier_optionality_notes"] if existing else ""
    else:
        normalized_notes = str(notes or "").strip()
    now = utc_now_iso()
    conn.execute(
        """
        INSERT INTO analysis_frontier_optionality (
            symbol, frontier_optionality_score, frontier_optionality_notes, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(symbol) DO UPDATE SET
          frontier_optionality_score = excluded.frontier_optionality_score,
          frontier_optionality_notes = excluded.frontier_optionality_notes,
          updated_at = excluded.updated_at
        """,
        (normalized, normalized_score, normalized_notes, now, now),
    )
    conn.commit()
    return get_analysis_detail(conn, normalized)


class AnalysisConflictError(ValueError):
    """A save or deletion conflicts with the current analysis history."""


def _agent_submission_hash(payload):
    # dry_run is transport intent, not part of the analysis being saved.
    canonical = {key: value for key, value in payload.items() if key != "dry_run"}
    body = json.dumps(canonical, sort_keys=True, ensure_ascii=True, separators=(",", ":"))
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def _saved_agent_submission_result(conn, symbol, base_version_id, row, tracked_run=None):
    if tracked_run and tracked_run.get('supervisor_version'):
        try:
            preview = _verified_supervised_result(conn, tracked_run, row)
        except ValueError as exc:
            raise AnalysisConflictError(str(exc)) from exc
    else:
        preview = json.loads(row["agent_submission_preview_json"] or "null")
    analysis = get_analysis_detail(conn, symbol, version_id=row["id"])
    version = analysis["version"]
    if not isinstance(preview, dict):
        # Versions saved before the preview column was added still return their
        # stored calculation rather than a preview made with today's settings.
        passes = version["scenario_passes"]
        raw = json.loads(row["raw_ai_response"] or "{}")
        preview = {
            "mode": "new_version", "symbol": symbol, "base_version_id": base_version_id,
            "key_variable_count": len(version["key_variables"]), "run_count": len(passes),
            "retained_run_count": sum(not item["is_outlier"] for item in passes),
            "outlier_pass_indices": [item["pass_index"] for item in passes if item["is_outlier"]],
            "assumptions": version["assumptions"], "scenarios": version["scenarios"],
            "probability_meta": raw.get("probability_meta", {}),
            "scenario_set_expected_price": row["expected_price"],
            "scenario_set_expected_cagr": row["expected_cagr"],
        }
    # A later market-price refresh can update this version's CAGR without
    # changing the submission or its saved probability calculation.
    preview.update({
        "assumptions": version["assumptions"],
        "scenarios": version["scenarios"],
        "scenario_set_expected_price": row["expected_price"],
        "scenario_set_expected_cagr": row["expected_cagr"],
    })
    return {"dry_run": False, **preview, "version_id": row["id"],
            "already_saved": True, "analysis": analysis}


def _saved_external_submission_result(conn, row):
    preview = json.loads(row["agent_submission_preview_json"] or "{}")
    item = _serialize_external_scenario_row(row)
    if item.get("validation_error"):
        raise AnalysisConflictError(f"Submission already saved. {item['validation_error']}")
    version = conn.execute(
        "SELECT current_price FROM analysis_versions WHERE id = ?", (row["analysis_version_id"],)
    ).fetchone()
    total_weight = conn.execute(
        "SELECT COALESCE(SUM(external_weight), 0) FROM analysis_external_scenarios WHERE analysis_version_id = ?",
        (row["analysis_version_id"],),
    ).fetchone()[0]
    try:
        expected_price = calculate_expected_price(item["scenarios"])
    except OverflowError as exc:
        raise AnalysisConflictError("Submission already saved. Stored prices exceed the numeric range.") from exc
    if not math.isfinite(expected_price):
        raise AnalysisConflictError("Submission already saved. Stored prices are not finite.")
    preview.update({
        "scenarios": item["scenarios"],
        "scenario_set_expected_price": expected_price,
        "scenario_set_expected_cagr": calculate_expected_cagr_from_price(expected_price, version["current_price"]),
        "external_total_weight_after": total_weight,
    })
    if item["agent_runs"] is None:
        # A manual scenario edit clears the saved agent provenance. The old
        # probability details and assumptions no longer describe this set.
        preview["probability_meta"] = None
        preview["assumptions"] = None
        if 'scenario_set_rating_preview' in preview:
            # The replay reflects the edited scenario set. Its original agent
            # rating is no longer applicable; preserve the stored receipt but
            # do not mix that obsolete rating with the current scenario prices.
            preview['scenario_set_rating_preview'] = None
            preview['rating_status'] = 'invalidated_by_scenario_edit'
    return {"dry_run": False, **preview, "external_scenario": item,
            "final_scenario_overlay": get_final_scenario_overlay(conn, row["analysis_version_id"]),
            "already_saved": True}


def _reject_corrupted_analysis_text(value, path="payload"):
    if isinstance(value, dict):
        for key, item in value.items():
            _reject_corrupted_analysis_text(item, f"{path}.{key}")
    elif isinstance(value, list):
        for index, item in enumerate(value):
            _reject_corrupted_analysis_text(item, f"{path}[{index}]")
    elif isinstance(value, str) and (
        "\ufffd" in value
        or any(marker in value for marker in ("â‚¬", "â€“", "â€”", "â€™", "â€˜", "â€œ", "â€�", "Â "))
        or re.search(r"Ã[\u0080-\u00bf]", value)
    ):
        raise AnalysisValidationError(f"Possible text encoding corruption in {path}; resend UTF-8 JSON")


def delete_analysis_version(conn, symbol, version_id):
    """Delete one unreferenced version, retaining all other version numbers."""
    normalized = normalize_symbol(symbol)
    try:
        version_id = int(version_id)
    except (TypeError, ValueError):
        raise ValueError("Invalid analysis version id")
    conn.execute("BEGIN IMMEDIATE")
    try:
        root = conn.execute("SELECT id FROM analysis_roots WHERE symbol = ?", (normalized,)).fetchone()
        version = conn.execute(
            "SELECT id FROM analysis_versions WHERE id = ? AND analysis_root_id = ?",
            (version_id, root["id"] if root else -1),
        ).fetchone()
        if not version:
            raise ValueError("Analysis version not found for symbol")
        versions = conn.execute(
            "SELECT id, raw_ai_response FROM analysis_versions WHERE analysis_root_id = ? ORDER BY version_number",
            (root["id"],),
        ).fetchall()
        if len(versions) <= 1:
            raise AnalysisConflictError("Cannot delete the last version of an analysis")
        for table in ("analysis_key_variable_edits", "analysis_business_model_edits", "analysis_business_summary_edits"):
            if conn.execute(f"SELECT 1 FROM {table} WHERE based_on_version_id = ? LIMIT 1", (version_id,)).fetchone():
                raise AnalysisConflictError("Analysis version is referenced by a saved edit")
        source_ids = {row["id"] for row in conn.execute(
            "SELECT id FROM analysis_version_key_variables WHERE analysis_version_id = ?", (version_id,),
        )}
        for other in versions:
            if other["id"] == version_id:
                continue
            try:
                raw = json.loads(other["raw_ai_response"] or "{}")
            except (TypeError, ValueError):
                raw = {}
            if isinstance(raw, dict) and raw.get("base_version_id") == version_id:
                raise AnalysisConflictError("Analysis version is referenced by a later version")
        if source_ids:
            linked = conn.execute(
                """SELECT source_variable_ids_json FROM analysis_version_key_variables
                   WHERE analysis_version_id != ? AND source_variable_ids_json IS NOT NULL""",
                (version_id,),
            ).fetchall()
            for row in linked:
                try:
                    ids = json.loads(row["source_variable_ids_json"])
                except (TypeError, ValueError):
                    ids = []
                if isinstance(ids, list) and source_ids.intersection(ids):
                    raise AnalysisConflictError("Analysis version is referenced by variable lineage")
            placeholders = ",".join("?" for _ in source_ids)
            if conn.execute(
                f"SELECT 1 FROM analysis_version_removed_variables WHERE source_variable_id IN ({placeholders}) LIMIT 1",
                tuple(source_ids),
            ).fetchone():
                raise AnalysisConflictError("Analysis version is referenced by removed-variable lineage")
        conn.execute("DELETE FROM analysis_versions WHERE id = ?", (version_id,))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return {"deleted_version_id": version_id, "analysis": get_analysis_detail(conn, normalized)}


def _legacy_economic_review_receipt(conn, symbol, payload):
    """Explicit, disclosed continuation of a server-tracked pre-deployment run."""
    run_id = payload.get("economic_review_legacy_run_id")
    reason = payload.get("economic_review_legacy_reason")
    if not isinstance(run_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", run_id):
        raise AnalysisValidationError("economic_review legacy continuation requires a tracked run ID")
    if not isinstance(reason, str) or len(reason.strip()) < 20:
        raise AnalysisValidationError("economic_review legacy continuation requires an explicit reason")
    boundary = conn.execute("SELECT value FROM app_settings WHERE key='economic_review_rollout_at'").fetchone()
    if boundary is None or not operational_db_path().exists():
        raise AnalysisValidationError("economic_review legacy continuation has no deployment boundary or tracked run")
    store = ReviewRunStore(operational_db_path())
    try:
        run = store.get(run_id)
    except (KeyError, ValueError, sqlite3.Error) as exc:
        raise AnalysisValidationError("economic_review legacy run could not be verified") from exc
    if (run["symbol"] != symbol or run["base_version_id"] != payload["base_version_id"]
            or run["created_at"] >= float(boundary["value"]) or run["status"] in ("cancelled", "completed")
            or run.get("restore_reconciliation_required")
            or run["stages"]["scenario_validation"]["status"] != "completed"
            or payload.get("dry_run") is not True and not run["save_required"]):
        raise AnalysisValidationError("economic_review legacy run must match original Base and completed pre-existing validation")
    try:
        binding = verify_original_checkpoint(store, evaluation_archive(), run,
                                             float(boundary["value"]), payload, _agent_submission_hash)
    except (KeyError, ValueError, OSError, sqlite3.Error) as exc:
        raise AnalysisValidationError("economic_review original validated checkpoint could not be verified: " + str(exc)) from exc
    return {"status": "grandfathered_original_pins", "run_id": run_id,
            **binding, "reason": reason,
            "scope": "Original tracked review contract; no economic identities or review certified by this exception."}


def _work_evidence_timestamp(payload, mode, evidence):
    evidence_generated_at = payload.get("core_evidence_generated_at")
    if "core_evidence_generated_at" in payload:
        if mode != "new_version" or evidence is None:
            raise AnalysisValidationError("core_evidence_generated_at requires a Core Evidence Pack and new_version mode")
        if not isinstance(evidence_generated_at, str) or not evidence_generated_at.strip():
            raise AnalysisValidationError("core_evidence_generated_at must be an ISO 8601 timestamp with a timezone")
        evidence_generated_at = evidence_generated_at.strip()
        try:
            parsed_timestamp = datetime.fromisoformat(evidence_generated_at.replace("Z", "+00:00"))
        except ValueError:
            raise AnalysisValidationError("core_evidence_generated_at must be an ISO 8601 timestamp with a timezone")
        if parsed_timestamp.tzinfo is None:
            raise AnalysisValidationError("core_evidence_generated_at must be an ISO 8601 timestamp with a timezone")
    return evidence_generated_at


def submit_agent_scenarios(conn, symbol, payload, *, economic_context_only=False):
    # Match amendment/replacement lock order. Hold the operations writer until
    # the actual valuation commit, including when its response is lost.
    from evaluation_archive import LOCK
    from contextlib import ExitStack
    from review_saved_results import check_submission
    tracked_run = store = None
    with LOCK, ExitStack() as stack:
        if operational_db_path().exists():
            store = ReviewRunStore(operational_db_path())
            c = stack.enter_context(store.connect())
            c.execute('BEGIN IMMEDIATE')
            if isinstance(payload,dict):
                try:
                    checked_payload = {**payload, 'dry_run': True} if economic_context_only else payload
                    tracked_run = check_submission(c, symbol, checked_payload)
                    if tracked_run and tracked_run.get('targeted'):
                        from targeted_review import check_submission as check_targeted
                        store.archive = evaluation_archive()
                        store.unsaved_validator = validate_review_unsaved
                        store.targeted_baseline = targeted_baseline
                        check_targeted(store, tracked_run, checked_payload, economic_context_only)
                    if tracked_run and tracked_run.get('evidence_correction', {}).get('cycles'):
                        from review_correction import check_submission as check_correction_submission
                        check_correction_submission(tracked_run, checked_payload, evaluation_archive())
                except ValueError as exc:
                    raise AnalysisConflictError(str(exc)) from exc
        elif isinstance(payload,dict) and payload.get('work_review_run_id'):
            raise AnalysisConflictError('Work review journal is unavailable')
        return _submit_agent_scenarios(conn,symbol,payload,economic_context_only=economic_context_only,
                                      tracked_run=tracked_run, review_store=store)


def _submit_agent_scenarios(conn, symbol, payload, *, economic_context_only=False, tracked_run=None, review_store=None,
                            seal_only=False):
    """Import Work-agent passes using the existing scenario and probability calculations."""
    if not isinstance(payload, dict):
        raise ValueError("JSON object is required")
    fresh = bool(tracked_run and tracked_run.get('fresh'))
    if not fresh and (seal_only or 'fresh_review' in payload or 'fresh_lineage' in payload):
        raise AnalysisConflictError('Fresh analysis requires its current isolated review journal')
    if 'targeted_decision_id' in payload and not (tracked_run and tracked_run.get('targeted')):
        raise AnalysisConflictError('Targeted decision requires its exact review journal')
    if economic_context_only:
        # Internal preflight mode is never accepted from an untrusted JSON flag.
        payload = {**payload, "dry_run": True}
    _reject_corrupted_analysis_text(payload)
    mode = payload.get("mode")
    if mode not in ("new_version", "add_to_existing"):
        raise ValueError("mode must be new_version or add_to_existing")
    try:
        base_version_id = int(payload["base_version_id"])
    except (KeyError, TypeError, ValueError):
        raise ValueError("base_version_id is required")
    expected_latest = base_version_id
    if mode == "new_version" and "expected_latest_version_id" in payload:
        try:
            if isinstance(payload["expected_latest_version_id"], bool):
                raise ValueError
            expected_latest = int(payload["expected_latest_version_id"])
            if expected_latest <= 0:
                raise ValueError
        except (TypeError, ValueError):
            raise ValueError("expected_latest_version_id must be a positive version id")
    root = conn.execute("SELECT id, manual_price FROM analysis_roots WHERE symbol = ?", (symbol,)).fetchone()
    if not root:
        raise ValueError("Analysis symbol not found")
    base = conn.execute(
        "SELECT * FROM analysis_versions WHERE id = ? AND analysis_root_id = ?",
        (base_version_id, root["id"]),
    ).fetchone()
    if not base:
        raise ValueError("Base version not found for symbol")
    base_methodology = _score_methodology(base)
    score_methodology = payload.get("score_methodology", base_methodology)
    if score_methodology not in (LEGACY_SCORE_METHODOLOGY, FIVE_YEAR_OUTCOME_V2):
        raise AnalysisValidationError("Unsupported score_methodology")
    if base_methodology == FIVE_YEAR_OUTCOME_V2 and score_methodology != FIVE_YEAR_OUTCOME_V2:
        raise AnalysisValidationError("Cannot downgrade a v2 analysis to legacy scoring")
    if mode == "add_to_existing" and score_methodology != base_methodology:
        raise AnalysisValidationError("An existing version's score methodology cannot change")

    submission_hash = None
    if mode == "new_version" and payload.get("dry_run") is not True:
        submission_hash = _agent_submission_hash(payload)
        conn.execute("BEGIN IMMEDIATE")
        try:
            existing = conn.execute(
                "SELECT * FROM analysis_versions WHERE analysis_root_id = ? AND agent_submission_hash = ?",
                (root["id"], submission_hash),
            ).fetchone()
            result = _saved_agent_submission_result(conn, symbol, base_version_id, existing, tracked_run) if existing else None
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        if result:
            return result
    if mode == "add_to_existing" and payload.get("dry_run") is not True:
        submission_hash = _agent_submission_hash(payload)
        conn.execute("BEGIN IMMEDIATE")
        try:
            existing = conn.execute(
                """SELECT * FROM analysis_external_scenarios
                   WHERE analysis_version_id = ? AND agent_submission_hash = ?""",
                (base_version_id, submission_hash),
            ).fetchone()
            result = _saved_external_submission_result(conn, existing) if existing else None
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        if result:
            return result

    if tracked_run and tracked_run.get('supervisor_version') and mode != 'new_version':
        raise AnalysisConflictError('Supervised full reviews require new_version')
    from economic_contract_compatibility import check_submission as check_economic_contract
    try:
        if fresh:
            from fresh_validation import check_submission as check_fresh
            from review_proposal import _blind_packet
            fresh_store = review_store_for_work()
            check_fresh(fresh_store, tracked_run, payload, context_only=economic_context_only, sealing=seal_only)
            fresh_input = _blind_packet(tracked_run, fresh_store.archive)
        check_economic_contract(tracked_run, payload, evaluation_archive(), context_only=economic_context_only,
                                journal_path=operational_db_path() if tracked_run else None)
    except ValueError as exc:
        raise AnalysisConflictError(str(exc)) from exc
    supplied_variables = payload.get("key_variables")
    evidence = payload.get("core_evidence_pack")
    evidence_proof = payload.get("evidence_provenance")
    evidence_receipt = None
    if supplied_variables is None and payload.get("removed_variables"):
        raise AnalysisValidationError("removed_variables require revised key_variables")
    if mode == "add_to_existing" and supplied_variables is not None:
        raise ValueError("Revised key variables require a new version")
    if supplied_variables is None and score_methodology != base_methodology:
        raise AnalysisValidationError("A rubric change requires a complete re-score of key variables")
    if supplied_variables is not None:
        if not isinstance(supplied_variables, list) or not supplied_variables:
            raise ValueError("key_variables must be a non-empty array")
        for index, item in enumerate(supplied_variables):
            if not isinstance(item, dict) or item.get("score_methodology", LEGACY_SCORE_METHODOLOGY) != score_methodology:
                raise AnalysisValidationError(f"key_variables[{index}] has a mismatched score_methodology")
        if score_methodology == FIVE_YEAR_OUTCOME_V2:
            evidence = validate_core_evidence_pack(evidence, symbol)
            if evidence != payload["core_evidence_pack"]:
                raise AnalysisValidationError("Full v2 reviews must use the normalized Core Evidence Pack from preflight")
            try:
                evidence_receipt = validate_evidence_provenance(evidence, evidence_proof)
            except ValueError as exc:
                raise AnalysisValidationError(str(exc)) from exc
            try:
                _version_support_preview(supplied_variables)
            except ValueError as exc:
                raise AnalysisValidationError(str(exc)) from exc
            packet = payload.get("key_variable_review_packet")
            if not isinstance(packet, dict) or packet.get("base_version_id") != base_version_id:
                raise AnalysisValidationError("A v2 save requires a preflight packet for this Base version")
            if normalize_symbol(packet.get("symbol")) != symbol:
                raise AnalysisValidationError("The preflight packet symbol must match this analysis")
            saved_ids = [row["id"] for row in conn.execute(
                "SELECT id FROM analysis_version_key_variables WHERE analysis_version_id = ?", (base_version_id,),
            )]
            try:
                if fresh:
                    from fresh_inputs import reviewed_set
                    from review_recovery import same_binding
                    final, review = reviewed_set(packet, fresh_input)
                    if not same_binding(final, supplied_variables):
                        raise AnalysisValidationError('Submitted fresh set differs from reviewed content')
                else:
                    review = review_key_variable_packet(packet, saved_variable_ids=saved_ids)
            except ValueError as exc:
                raise AnalysisValidationError(str(exc)) from exc
            if review["status"] != "ready_for_analyst_review":
                raise AnalysisValidationError("Key-variable preflight has blocking issues")
            from agentic_review_provenance import matches_reviewed_variable
            for index, (submitted, reviewed) in enumerate(zip(supplied_variables, packet["key_variables"])):
                if not matches_reviewed_variable(submitted, reviewed):
                    raise AnalysisValidationError(f"key_variables[{index}] differs from the preflight packet")
            if len(packet["key_variables"]) != len(supplied_variables) or packet.get("removed_variables", []) != payload.get("removed_variables", []):
                raise AnalysisValidationError("Submitted variables/removals must match the preflight packet")
        storage_rows, removals = supplied_variables, payload.get("removed_variables")
        if fresh and not (economic_context_only or seal_only):
            from fresh_validation import translate
            previous = {r['id']: r for r in _base_variable_rows(conn, base_version_id)}
            storage_rows, removals, dispositions = translate(supplied_variables, payload['fresh_lineage'], previous)
        variables = _normalize_manual_key_variables(storage_rows)
        if len(variables) < 6:
            raise AnalysisValidationError("A full analysis needs at least six material key variables")
        if not (fresh and (economic_context_only or seal_only)):
            removed_variables = validate_variable_change_review(conn, base_version_id, variables, removals)
    else:
        variables = [
            dict(row) for row in conn.execute(
                """SELECT variable_text, variable_type, COALESCE(driver_category, 'Core Driver') AS driver_category,
                          confidence, importance FROM analysis_version_key_variables
                   WHERE analysis_version_id = ? ORDER BY id""",
                (base_version_id,),
            ).fetchall()
        ]
    if not variables:
        raise ValueError("Base version has no key variables")
    support_preview = _version_support_preview(variables) if score_methodology == FIVE_YEAR_OUTCOME_V2 else None

    if fresh:
        from fresh_inputs import local_support
        support_preview = local_support(support_preview, supplied_variables)
    raw_runs = payload.get("scenario_runs")
    if not isinstance(raw_runs, list) or not 1 <= len(raw_runs) <= 20:
        raise ValueError("scenario_runs must contain 1 to 20 independent runs")
    current_price = (
        root["manual_price"]
        if mode == "new_version" and is_valid_market_price(root["manual_price"])
        else base["current_price"]
    )
    if mode == "new_version" and "current_price" in payload:
        current_price = _safe_external_float(payload["current_price"], "current_price")
        if current_price <= 0:
            raise ValueError("current_price must be positive")
    elif mode == "add_to_existing" and "current_price" in payload:
        raise ValueError("An existing version's current_price cannot be changed")

    runs = []
    for index, item in enumerate(raw_runs, start=1):
        if not isinstance(item, dict) or (item.get("symbol") and normalize_symbol(item["symbol"]) != symbol):
            raise ValueError(f"scenario_runs[{index - 1}] must be an object for {symbol}")
        validation = validate_scenario_output(item, symbol, current_price=current_price)
        if not validation["ok"]:
            raise AnalysisValidationError(f"scenario_runs[{index - 1}]: {validation['reason']}")
        parsed = validation["parsed"]
        runs.append({
            "pass_index": index,
            "raw_response_text": json.dumps(item, ensure_ascii=False),
            "parsed_json": item,
            "validation_status": "valid",
            "rejection_reason": None,
            "created_at": utc_now_iso(),
            "parsed": parsed,
            "midpoints": compute_scenario_midpoints(parsed["scenarios"]),
            "probability_total_pct": sum(s["probability"] for s in parsed["scenarios"]) * 100,
            "is_outlier": False,
        })
    retained, screen = _screen_scenario_runs(runs, get_scenario_generation_config(conn)["scenario_outlier_filter_enabled"])
    medians = {name: statistics.median(r["midpoints"][name] for r in retained) for name in EXTERNAL_SCENARIO_NAMES}
    for run in runs:
        if run not in retained:
            run["rejection_reason"] = "outlier"
        run["quality_score"] = score_scenario_run(run, medians=medians)
    aggregated = aggregate_scenario_runs(retained, symbol, current_price=current_price, screen=screen)
    if mode == "new_version" and score_methodology == FIVE_YEAR_OUTCOME_V2:
        reconciliation = payload.get("final_base_reconciliation")
        if (not isinstance(reconciliation, dict) or reconciliation.get("consistent") is not True
                or not isinstance(reconciliation.get("explanation"), str)
                or len(reconciliation["explanation"].strip()) < 20):
            raise AnalysisValidationError("Document final Base/scenario reconciliation before saving v2 scores")

    probability_settings = get_scenario_probability_settings(conn)
    ai_probs = scenario_probabilities_from_scenarios(aggregated["scenarios"])
    if score_methodology == FIVE_YEAR_OUTCOME_V2:
        probability_meta = choose_final_probabilities(ai_probs, None, {"probability_source_mode": "ai"})
        probability_meta["backend_probability_meta"] = {"status": "disabled_for_v2_rubric"}
    else:
        backend_details = compute_backend_probability_details(
            variables, probability_settings["backend_base_max_probability"],
            probability_settings["backend_base_min_probability"],
        )
        probability_meta = choose_final_probabilities(ai_probs, backend_details["probabilities"], probability_settings)
        probability_meta["backend_probability_meta"] = backend_details["meta"]
    final_scenarios = apply_final_probabilities_to_scenarios(
        aggregated["scenarios"], probability_meta["final_scenario_probabilities"]
    )
    preview = {
        "mode": mode, "symbol": symbol, "base_version_id": base_version_id,
        "submission_hash": _agent_submission_hash(payload),
        "score_methodology": score_methodology,
        "support_calculation_version": SUPPORT_CALCULATION_V2 if support_preview else None,
        "support_preview": support_preview,
        "rating_status": ("new_version_preview" if mode == "new_version" else "external_set_preview") if support_preview else "legacy_rating_rules",
        "key_variable_count": len(variables), "run_count": len(runs),
        "retained_run_count": len(retained),
        "outlier_pass_indices": [r["pass_index"] for r in runs if r["is_outlier"]],
        "assumptions": aggregated["assumptions"], "scenarios": final_scenarios,
        "probability_meta": probability_meta,
        "scenario_set_expected_price": calculate_expected_price(final_scenarios),
        "scenario_set_expected_cagr": calculate_expected_cagr_from_price(
            calculate_expected_price(final_scenarios), current_price
        ),
    }
    if support_preview:
        preview['rating_model_version'] = RATING_MODEL_V2
        # An external-only set must never masquerade as the blended overlay.
        preview['scenario_set_rating_preview'] = evaluate_rating_v2(
            current_price=current_price, expected_price=preview['scenario_set_expected_price'],
            scenarios=final_scenarios, support_preview=support_preview, settings=get_rating_settings_v2(conn),
        )
    if supplied_variables is not None and evidence is None:
        raise ValueError("core_evidence_pack is required when submitting revised key variables")
    if evidence is not None and evidence_receipt is None:
        evidence = validate_core_evidence_pack(evidence, symbol)
    if payload.get('work_review_run_id') is not None:
        preview['work_review_run_id'] = payload['work_review_run_id']
    if payload.get('economic_contract_adoption') is not None:
        preview['economic_contract_adoption'] = payload['economic_contract_adoption']
    provenance_receipt = None
    economic_receipt = None
    if supplied_variables is not None and score_methodology == FIVE_YEAR_OUTCOME_V2:
        saved_rows = None if fresh else _blind_review_rows(conn, base_version_id)
        try:
            provenance_receipt = validate_full_review_provenance(
                payload, symbol, base_version_id, saved_rows, fresh_input=fresh_input if fresh else None,
            )
        except AgenticProvenanceError as exc:
            raise AnalysisValidationError(str(exc)) from exc
        preview["review_provenance_receipt"] = provenance_receipt
        preview["evidence_provenance_receipt"] = evidence_receipt
        if fresh:
            from review_proposal import verify_preflights
            verify_preflights(tracked_run, evaluation_archive(), payload, preview)
        if tracked_run and tracked_run.get('targeted'):
            from review_proposal import verify_preflights
            verify_preflights(tracked_run, evaluation_archive(), payload, preview)
            preview['targeted_decision_id'] = tracked_run['scenario_decision']['id']
        retained_indices = [r["pass_index"] for r in retained]
        if economic_context_only:
            context = review_context(payload, final_scenarios, retained_indices)
            if fresh:
                # The fresh aggregate becomes immutable before the one independent audit.
                # Reject preparation errors while a coordinator can still correct them.
                from economic_review import validate_model_inputs
                _work_evidence_timestamp(payload, mode, evidence)
                _work_business_description(symbol, base, payload)
                bound = dict(payload, economic_review=dict(payload["economic_review"], context=context))
                try:
                    validate_model_inputs(bound, final_scenarios, retained_indices)
                except EconomicReviewError as exc:
                    raise AnalysisValidationError(str(exc)) from exc
            return {"dry_run": True, "save_permitted": False,
                    "status": "economic_context_only", "economic_review_context": context}
        if "economic_review_legacy_run_id" in payload:
            if payload.get("economic_review") is not None:
                raise AnalysisValidationError("economic_review and legacy continuation are mutually exclusive")
            economic_receipt = _legacy_economic_review_receipt(conn, symbol, payload)
        else:
            if "economic_review_legacy_reason" in payload:
                raise AnalysisValidationError("economic_review legacy reason requires a tracked run ID")
            try:
                economic_receipt = validate_economic_review(payload, final_scenarios, retained_indices)
            except EconomicReviewError as exc:
                raise AnalysisValidationError(str(exc)) from exc
        preview["economic_review_receipt"] = economic_receipt
        if fresh:
            from review_proposal import fingerprint
            economics = dict(context=review_context(payload, final_scenarios, retained_indices),
                             audit=economic_receipt, provenance=provenance_receipt,
                             evidence=evidence_receipt, support=support_preview)
            if seal_only:
                return dict(economics_hash=fingerprint(economics), audit_hash=economic_receipt['challenge_input_hash'])
            sealed = tracked_run['fresh_seal']
            if (sealed['economics']['economics_hash'] != fingerprint(economics)
                    or dispositions != tracked_run['fresh_lineage']['dispositions']):
                raise AnalysisConflictError('Fresh economics or predecessor reconciliation changed')
            preview['fresh_receipt'] = dict(payload['fresh_review'], seal_id=sealed['id'],
                lineage_hash=tracked_run['fresh_lineage']['hash'], dispositions=dispositions, **sealed['economics'])
    elif economic_context_only:
        raise AnalysisValidationError("Economic context requires a full v2 Work-agent review")
    elif payload.get("economic_review") is not None:
        raise AnalysisValidationError("economic_review requires a full v2 Work-agent review")
    evidence_generated_at = _work_evidence_timestamp(payload, mode, evidence)
    if mode == "new_version":
        validated_business = _work_business_description(symbol, base, payload)
        business_model = validated_business["business_model"]
        business_summary = validated_business["business_summary"]
        if tracked_run and tracked_run.get('supervisor_version'):
            # Include the effective values even when the request inherits
            # them from the Base. The operator approves this exact preview.
            preview["business_description"] = dict(company_name=base["company_name"],
                                                   business_model=business_model,
                                                   business_summary=business_summary)
            preview['scenario_pass_quality_scores'] = [r['quality_score'] for r in runs]
            if supplied_variables is not None:
                # Only the final preview sees the predecessor score binding.
                # Independent reviewers continue to receive the blind packet.
                from review_proposal import fingerprint
                preview['variable_change_review'] = dict(
                    base_rows_hash=fingerprint(_base_variable_rows(conn, base_version_id)),
                    justifications=[v['justification'] for v in variables],
                    removed_variables=removed_variables,
                )
        _reject_corrupted_analysis_text({
            "company_name": base["company_name"], "business_model": business_model,
            "business_summary": business_summary, "key_variables": variables,
        }, path="analysis")
    else:
        if any(name in payload for name in ("business_model", "business_summary")):
            raise ValueError("Business changes require a new version")
        title = payload.get("title")
        weight = payload.get("external_weight")
        if not isinstance(title, str) or not title.strip() or weight is None:
            raise ValueError("title and external_weight are required when adding to an existing version")
        normalized_weight = _normalize_external_weight(weight)
        existing_sets = list_external_scenarios(conn, base_version_id)
        prior_weight = sum(item["external_weight"] for item in existing_sets)
        if prior_weight + normalized_weight > 1.0 + 1e-9:
            raise ValueError("External scenario weights total more than 100%")
        preview["external_total_weight_after"] = prior_weight + normalized_weight
        if payload.get("dry_run") is True:
            # Keep the existing set-only preview contract, but reject an invalid
            # prospective blend just as we would at commit.
            # Match ORDER BY created_at, id even after a clock correction.
            # Stable sorting places the new (largest) id last among equal times.
            proposed = {"external_weight": normalized_weight, "scenarios": final_scenarios,
                        "created_at": utc_now_iso()}
            ordered = sorted([*existing_sets, proposed], key=lambda item: item["created_at"])
            _blend_scenario_overlay(conn, base_version_id, ordered, current_price)
    if payload.get("dry_run") is True:
        return {"dry_run": True, **preview}
    if tracked_run and tracked_run.get('supervisor_version'):
        from review_proposal import check_publication
        try:
            check_publication(tracked_run, payload, preview, evaluation_archive(), review_store)
        except ValueError as exc:
            raise AnalysisConflictError(str(exc)) from exc

    if mode == "new_version":
        conn.execute("BEGIN IMMEDIATE")
        try:
            existing = conn.execute(
                "SELECT * FROM analysis_versions WHERE analysis_root_id = ? AND agent_submission_hash = ?",
                (root["id"], submission_hash),
            ).fetchone()
            if existing:
                result = _saved_agent_submission_result(conn, symbol, base_version_id, existing, tracked_run)
                conn.commit()
                return result
            latest = conn.execute(
                "SELECT id FROM analysis_versions WHERE analysis_root_id = ? ORDER BY version_number DESC LIMIT 1",
                (root["id"],),
            ).fetchone()
            if latest["id"] != expected_latest:
                raise AnalysisConflictError("The latest version changed; refresh before saving")
            locked_root = conn.execute(
                "SELECT manual_price FROM analysis_roots WHERE id = ?", (root["id"],)
            ).fetchone()
            locked_base = conn.execute(
                "SELECT current_price FROM analysis_versions WHERE id = ?", (base_version_id,)
            ).fetchone()
            if locked_root["manual_price"] != root["manual_price"] or locked_base["current_price"] != base["current_price"]:
                raise AnalysisConflictError("The analysis price changed; rerun the dry run before saving")
            if tracked_run and tracked_run.get('supervisor_version'):
                # The operations lock protects the review, not edits to the analysis DB.
                # Recompute with this writer's snapshot before the first mutation.
                from review_proposal import fingerprint
                locked_preview = _submit_agent_scenarios(
                    conn, symbol, dict(payload, dry_run=True), tracked_run=tracked_run)
                if fingerprint(locked_preview) != fingerprint(dict(preview, dry_run=True)):
                    raise AnalysisConflictError("The approved preview changed before publication")
            if (is_valid_market_price(root["manual_price"]) and "current_price" in payload
                    and current_price != root["manual_price"]):
                now = utc_now_iso()
                conn.execute(
                    "UPDATE analysis_roots SET manual_price = ?, manual_price_updated_at = ?, updated_at = ? WHERE id = ?",
                    (current_price, now, now, root["id"]),
                )
            version_id = _insert_analysis_version(
                conn, root["id"], symbol, base["company_name"], current_price,
                business_model, business_summary, aggregated["assumptions"],
                final_scenarios, variables,
                json.dumps(_work_submission_record(payload, preview), ensure_ascii=False),
                "work_agents_full_analysis" if supplied_variables is not None else "work_agents_scenarios",
                scenario_passes=runs, core_evidence_pack=evidence,
                core_evidence_generated_at=evidence_generated_at,
                base_version_id=base_version_id,
                removed_variables=removed_variables if supplied_variables is not None else None,
                require_variable_review=supplied_variables is not None,
                score_methodology=score_methodology,
            )
            conn.execute("""UPDATE analysis_versions
                            SET agent_submission_hash = ?, agent_submission_preview_json = ? WHERE id = ?""",
                         (submission_hash, json.dumps(preview, ensure_ascii=False), version_id))
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        return {"dry_run": False, **preview, "version_id": version_id,
                "analysis": get_analysis_detail(conn, symbol, version_id=version_id)}

    external_payload = {
        "title": title, "source_notes": payload.get("source_notes", "Work agent scenario aggregation"),
        "external_weight": normalized_weight,
        "scenarios": [
            {"name": s["scenario_name"], "price_low": s["price_low"],
             "price_high": s["price_high"], "probability": s["probability"]}
            for s in final_scenarios
        ],
    }
    conn.execute("BEGIN IMMEDIATE")
    try:
        existing = conn.execute(
            """SELECT * FROM analysis_external_scenarios
               WHERE analysis_version_id = ? AND agent_submission_hash = ?""",
            (base_version_id, submission_hash),
        ).fetchone()
        if existing:
            result = _saved_external_submission_result(conn, existing)
            conn.commit()
            return result
        locked_base = conn.execute(
            "SELECT current_price FROM analysis_versions WHERE id = ?", (base_version_id,)
        ).fetchone()
        if not locked_base or locked_base["current_price"] != base["current_price"]:
            raise AnalysisConflictError("The analysis price changed; rerun the dry run before saving")
        current_weight = sum(item["external_weight"] for item in list_external_scenarios(conn, base_version_id))
        if current_weight + normalized_weight > 1.0 + 1e-9:
            raise ValueError("External scenario weights total more than 100%")
        preview["external_total_weight_after"] = current_weight + normalized_weight
        item = create_external_scenario(
            conn, base_version_id, external_payload, commit=False,
            agent_runs=[
                {"pass_index": r["pass_index"], "scenario": r["parsed_json"],
                 "is_outlier": r["is_outlier"], "quality_score": r["quality_score"]}
                for r in runs
            ],
            evidence_pack=evidence,
        )
        conn.execute("""UPDATE analysis_external_scenarios
                        SET agent_submission_hash = ?, agent_submission_preview_json = ? WHERE id = ?""",
                     (submission_hash, json.dumps(preview, ensure_ascii=False), item["id"]))
        overlay = recalculate_final_scenario_overlay(conn, base_version_id, commit=False)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return {"dry_run": False, **preview, "external_scenario": item,
            "final_scenario_overlay": overlay}


def rerun_scenarios_from_saved_edits(conn, symbol, base_version_id):
    root = conn.execute("SELECT id, manual_price FROM analysis_roots WHERE symbol = ?", (symbol,)).fetchone()
    if not root:
        raise ValueError("Analysis symbol not found")

    draft = conn.execute(
        "SELECT based_on_version_id, key_variables_json, removed_variables_json FROM analysis_key_variable_edits WHERE analysis_root_id = ?",
        (root["id"],),
    ).fetchone()
    if not draft:
        raise ValueError("No saved key variable edits found")
    if int(draft["based_on_version_id"]) != int(base_version_id):
        raise ValueError("Saved key variable edits must match the selected version")

    base_version = conn.execute(
        "SELECT * FROM analysis_versions WHERE id = ? AND analysis_root_id = ?",
        (base_version_id, root["id"]),
    ).fetchone()
    if not base_version:
        raise ValueError("Base version not found")
    if _score_methodology(base_version) == FIVE_YEAR_OUTCOME_V2:
        raise AnalysisValidationError("Use the Work-agent submission endpoint for v2 scenario changes")
    current_price = root["manual_price"] if is_valid_market_price(root["manual_price"]) else base_version["current_price"]

    key_variables = normalize_key_variables_for_payload(json.loads(draft["key_variables_json"]))
    removed_variables = json.loads(draft["removed_variables_json"] or "[]")
    validate_variable_change_review(conn, base_version_id, key_variables, removed_variables)

    templates, _sources = get_prompt_templates_for_keys(
        conn,
        (ANALYSIS_PROMPT_SETTING_KEY_CORE_EVIDENCE_PACK, ANALYSIS_PROMPT_SETTING_KEY_SCENARIOS),
        purpose="analysis_scenario_rerun_from_saved_edits",
    )
    scenario_settings = get_scenario_generation_config(conn)
    business_model_draft = _get_saved_business_model_edit(conn, root["id"])
    business_summary_draft = _get_saved_business_summary_edit(conn, root["id"])
    effective_business_model = base_version["business_model_text"]
    effective_business_summary = base_version["business_summary_text"]
    if business_model_draft and int(business_model_draft["based_on_version_id"]) == int(base_version_id):
        effective_business_model = business_model_draft["business_model"]
    if business_summary_draft and int(business_summary_draft["based_on_version_id"]) == int(base_version_id):
        effective_business_summary = business_summary_draft["business_summary"]
    scenario_wall_started_at = time.monotonic()
    core_evidence = generate_core_evidence_pack(
        symbol=symbol,
        current_price=current_price,
        company_name=base_version["company_name"] or "",
        business_model=effective_business_model or "",
        business_summary=effective_business_summary or "",
        template=templates[ANALYSIS_PROMPT_SETTING_KEY_CORE_EVIDENCE_PACK],
    )
    prompt = build_scenario_generation_prompt(
        symbol,
        current_price,
        template=templates[ANALYSIS_PROMPT_SETTING_KEY_SCENARIOS],
        company_name=base_version["company_name"] or "",
        business_model=effective_business_model or "",
        business_summary=effective_business_summary or "",
        key_variables=key_variables,
        core_evidence_pack=core_evidence["pack"],
    )
    pass_count = scenario_settings["scenario_pass_count"] if scenario_settings["scenario_multi_pass_enabled"] else 1
    scenario_parsed, scenario_runs = generate_scenarios_multi_pass(
        symbol=symbol,
        key_variables=key_variables,
        prompt_text=prompt,
        pass_count=pass_count,
        outlier_filter_enabled=scenario_settings["scenario_outlier_filter_enabled"],
        current_price=current_price,
    )
    scenario_generation_wall_duration_ms = round((time.monotonic() - scenario_wall_started_at) * 1000)
    parsed = validate_step3_scenarios(
        {
            "symbol": symbol,
            "current_price": current_price,
            "assumptions": scenario_parsed["assumptions"],
            "scenarios": [
                {
                    "name": s["scenario_name"],
                    "price_low": s["price_low"],
                    "price_high": s["price_high"],
                    "probability": s["probability"],
                }
                for s in scenario_parsed["scenarios"]
            ],
        },
        symbol,
        key_variables,
    )

    probability_settings = get_scenario_probability_settings(conn)
    ai_probs = scenario_probabilities_from_scenarios(parsed["scenarios"])
    backend_probability_details = compute_backend_probability_details(
        key_variables,
        probability_settings["backend_base_max_probability"],
        probability_settings["backend_base_min_probability"],
    )
    backend_probs = backend_probability_details["probabilities"]
    probability_meta = choose_final_probabilities(ai_probs, backend_probs, probability_settings)
    probability_meta["backend_probability_meta"] = backend_probability_details["meta"]
    parsed["scenarios"] = apply_final_probabilities_to_scenarios(
        parsed["scenarios"],
        probability_meta["final_scenario_probabilities"],
    )

    conn.execute("BEGIN")
    try:
        new_version_id = _insert_analysis_version(
            conn=conn,
            root_id=root["id"],
            symbol=symbol,
            company_name=base_version["company_name"],
            current_price=current_price,
            business_model=effective_business_model,
            business_summary=effective_business_summary,
            assumptions=parsed["assumptions"],
            scenarios=parsed["scenarios"],
            key_variables=key_variables,
            raw_ai_response=json.dumps({
                "core_evidence_prompt": core_evidence["prompt"],
                "core_evidence_pack": core_evidence["pack"],
                "core_evidence_generated_at": core_evidence["generated_at"],
                "core_evidence_model": core_evidence["model"],
                "core_evidence_reasoning_effort": core_evidence["reasoning_effort"],
                "core_evidence_telemetry": core_evidence["telemetry"],
                "scenario_generation_wall_duration_ms": scenario_generation_wall_duration_ms,
                "step3_prompt": prompt,
                "probability_meta": probability_meta,
                "step3_runs": scenario_runs,
            }),
            source_trigger="rerun_from_key_variable_edit",
            base_version_id=base_version_id,
            removed_variables=removed_variables,
            require_variable_review=True,
            scenario_passes=scenario_runs,
            core_evidence_pack=core_evidence["pack"],
            core_evidence_generated_at=core_evidence["generated_at"],
            core_evidence_model=core_evidence["model"],
            core_evidence_reasoning_effort=core_evidence["reasoning_effort"],
            core_evidence_telemetry=core_evidence["telemetry"],
            scenario_generation_wall_duration_ms=scenario_generation_wall_duration_ms,
        )
        conn.execute("DELETE FROM analysis_key_variable_edits WHERE analysis_root_id = ?", (root["id"],))
        conn.commit()
    except Exception:
        conn.rollback()
        raise

    return get_analysis_detail(conn, symbol, version_id=new_version_id)


def rerun_scenarios_from_existing_version(
    conn, symbol, base_version_id, *, destination="new_version",
    external_weight=None, external_title=None,
):
    root = conn.execute("SELECT id, manual_price FROM analysis_roots WHERE symbol = ?", (symbol,)).fetchone()
    if not root:
        raise ValueError("Analysis symbol not found")

    base_version = conn.execute(
        "SELECT * FROM analysis_versions WHERE id = ? AND analysis_root_id = ?",
        (base_version_id, root["id"]),
    ).fetchone()
    if not base_version:
        raise ValueError("Base version not found")
    if _score_methodology(base_version) == FIVE_YEAR_OUTCOME_V2:
        raise AnalysisValidationError("Use the Work-agent submission endpoint for v2 scenario changes")
    if destination not in ("new_version", "add_to_existing"):
        raise ValueError("destination must be new_version or add_to_existing")
    current_price = (
        root["manual_price"]
        if destination == "new_version" and is_valid_market_price(root["manual_price"])
        else base_version["current_price"]
    )
    if destination == "add_to_existing":
        saved_variables = conn.execute(
            "SELECT based_on_version_id FROM analysis_key_variable_edits WHERE analysis_root_id = ?",
            (root["id"],),
        ).fetchone()
        if saved_variables and int(saved_variables["based_on_version_id"]) == int(base_version_id):
            raise ValueError("Saved key-variable edits require a new scenario version")
        if any(
            draft and int(draft["based_on_version_id"]) == int(base_version_id)
            for draft in (_get_saved_business_model_edit(conn, root["id"]),
                          _get_saved_business_summary_edit(conn, root["id"]))
        ):
            raise ValueError("Saved business edits require a new scenario version")
        if not isinstance(external_title, str) or not external_title.strip() or external_weight is None:
            raise ValueError("external_title and external_weight are required")
        weight = _normalize_external_weight(external_weight)
        existing_weight = sum(item["external_weight"] for item in list_external_scenarios(conn, base_version_id))
        if existing_weight + weight > 1.0 + 1e-9:
            raise ValueError("External scenario weights total more than 100%")

    key_variables = [
        dict(row)
        for row in conn.execute(
            """
            SELECT variable_text, variable_type, COALESCE(driver_category, 'Core Driver') AS driver_category, confidence, importance
            FROM analysis_version_key_variables
            WHERE analysis_version_id = ?
            ORDER BY id ASC
            """,
            (base_version_id,),
        ).fetchall()
    ]
    if not key_variables:
        raise ValueError("No key variables found for base version")

    templates, _sources = get_prompt_templates_for_keys(
        conn,
        (ANALYSIS_PROMPT_SETTING_KEY_CORE_EVIDENCE_PACK, ANALYSIS_PROMPT_SETTING_KEY_SCENARIOS),
        purpose="analysis_scenario_rerun_from_existing_version",
    )
    scenario_settings = get_scenario_generation_config(conn)
    business_model_draft = _get_saved_business_model_edit(conn, root["id"])
    business_summary_draft = _get_saved_business_summary_edit(conn, root["id"])
    effective_business_model = base_version["business_model_text"]
    effective_business_summary = base_version["business_summary_text"]
    if business_model_draft and int(business_model_draft["based_on_version_id"]) == int(base_version_id):
        effective_business_model = business_model_draft["business_model"]
    if business_summary_draft and int(business_summary_draft["based_on_version_id"]) == int(base_version_id):
        effective_business_summary = business_summary_draft["business_summary"]
    scenario_wall_started_at = time.monotonic()
    core_evidence = generate_core_evidence_pack(
        symbol=symbol,
        current_price=current_price,
        company_name=base_version["company_name"] or "",
        business_model=effective_business_model or "",
        business_summary=effective_business_summary or "",
        template=templates[ANALYSIS_PROMPT_SETTING_KEY_CORE_EVIDENCE_PACK],
    )
    prompt = build_scenario_generation_prompt(
        symbol,
        current_price,
        template=templates[ANALYSIS_PROMPT_SETTING_KEY_SCENARIOS],
        company_name=base_version["company_name"] or "",
        business_model=effective_business_model or "",
        business_summary=effective_business_summary or "",
        key_variables=key_variables,
        core_evidence_pack=core_evidence["pack"],
    )
    pass_count = scenario_settings["scenario_pass_count"] if scenario_settings["scenario_multi_pass_enabled"] else 1
    scenario_parsed, scenario_runs = generate_scenarios_multi_pass(
        symbol=symbol,
        key_variables=key_variables,
        prompt_text=prompt,
        pass_count=pass_count,
        outlier_filter_enabled=scenario_settings["scenario_outlier_filter_enabled"],
        current_price=current_price,
    )
    scenario_generation_wall_duration_ms = round((time.monotonic() - scenario_wall_started_at) * 1000)
    parsed = validate_step3_scenarios(
        {
            "symbol": symbol,
            "current_price": current_price,
            "assumptions": scenario_parsed["assumptions"],
            "scenarios": [
                {
                    "name": s["scenario_name"],
                    "price_low": s["price_low"],
                    "price_high": s["price_high"],
                    "probability": s["probability"],
                }
                for s in scenario_parsed["scenarios"]
            ],
        },
        symbol,
        key_variables,
    )

    probability_settings = get_scenario_probability_settings(conn)
    ai_probs = scenario_probabilities_from_scenarios(parsed["scenarios"])
    backend_probability_details = compute_backend_probability_details(
        key_variables,
        probability_settings["backend_base_max_probability"],
        probability_settings["backend_base_min_probability"],
    )
    backend_probs = backend_probability_details["probabilities"]
    probability_meta = choose_final_probabilities(ai_probs, backend_probs, probability_settings)
    probability_meta["backend_probability_meta"] = backend_probability_details["meta"]
    parsed["scenarios"] = apply_final_probabilities_to_scenarios(
        parsed["scenarios"],
        probability_meta["final_scenario_probabilities"],
    )

    if destination == "add_to_existing":
        external_payload = {
            "title": external_title,
            "external_weight": weight,
            "source_notes": "BakingMoney scenario re-run from the selected version",
            "scenarios": [
                {"name": s["scenario_name"], "price_low": s["price_low"],
                 "price_high": s["price_high"], "probability": s["probability"]}
                for s in parsed["scenarios"]
            ],
        }
        conn.execute("BEGIN")
        try:
            external = create_external_scenario(
                conn, base_version_id, external_payload, commit=False,
                agent_runs=[
                    {"pass_index": r["pass_index"], "scenario": r.get("parsed_json"),
                     "is_outlier": r["is_outlier"], "quality_score": r["quality_score"],
                     "validation_status": r["validation_status"],
                     "rejection_reason": r.get("rejection_reason")}
                    for r in scenario_runs
                ],
                evidence_pack=core_evidence["pack"],
            )
            overlay = recalculate_final_scenario_overlay(conn, base_version_id, commit=False)
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        return {"external_scenario": external, "final_scenario_overlay": overlay,
                "analysis": get_analysis_detail(conn, symbol, version_id=base_version_id)}

    conn.execute("BEGIN")
    try:
        new_version_id = _insert_analysis_version(
            conn=conn,
            root_id=root["id"],
            symbol=symbol,
            company_name=base_version["company_name"],
            current_price=current_price,
            business_model=effective_business_model,
            business_summary=effective_business_summary,
            assumptions=parsed["assumptions"],
            scenarios=parsed["scenarios"],
            key_variables=key_variables,
            raw_ai_response=json.dumps({
                "core_evidence_prompt": core_evidence["prompt"],
                "core_evidence_pack": core_evidence["pack"],
                "core_evidence_generated_at": core_evidence["generated_at"],
                "core_evidence_model": core_evidence["model"],
                "core_evidence_reasoning_effort": core_evidence["reasoning_effort"],
                "core_evidence_telemetry": core_evidence["telemetry"],
                "scenario_generation_wall_duration_ms": scenario_generation_wall_duration_ms,
                "step3_prompt": prompt,
                "probability_meta": probability_meta,
                "step3_runs": scenario_runs,
            }),
            source_trigger="rerun_from_analysis_list",
            base_version_id=base_version_id,
            scenario_passes=scenario_runs,
            core_evidence_pack=core_evidence["pack"],
            core_evidence_generated_at=core_evidence["generated_at"],
            core_evidence_model=core_evidence["model"],
            core_evidence_reasoning_effort=core_evidence["reasoning_effort"],
            core_evidence_telemetry=core_evidence["telemetry"],
            scenario_generation_wall_duration_ms=scenario_generation_wall_duration_ms,
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise

    return get_analysis_detail(conn, symbol, version_id=new_version_id)



@on_tws_worker
def get_positions_with_prices():
    ensure_event_loop()
    ib = get_ib_connection()
    positions = ib.positions()
    symbols = sorted({normalize_symbol(p.contract.symbol) for p in positions if p.contract})
    symbols = [s for s in symbols if s]
    prices, _warnings = fetch_ib_prices(symbols)
    return symbols, prices


def merge_positions_with_latest_analysis(positions, analysis_items):
    analysis_by_symbol = {
        normalize_symbol(item.get("symbol")): item
        for item in (analysis_items or [])
        if normalize_symbol(item.get("symbol"))
    }
    merged = []
    for position in positions:
        symbol = normalize_symbol(position.get("symbol"))
        analysis = analysis_by_symbol.get(symbol)
        row = dict(position)
        row["rating"] = analysis.get("rating") if analysis else None
        row["score_methodology"] = analysis.get("score_methodology") if analysis else None
        row["support_preview"] = analysis.get("support_preview") if analysis else None
        row["upside"] = analysis.get("upside") if analysis else None
        row["expected_price"] = analysis.get("expected_price") if analysis else None
        row["expected_cagr"] = analysis.get("expected_cagr") if analysis else None
        row["upside_original"] = analysis.get("upside_original") if analysis else None
        row["expected_price_original"] = analysis.get("expected_price_original") if analysis else None
        row["expected_cagr_original"] = analysis.get("expected_cagr_original") if analysis else None
        row["upside_effective"] = analysis.get("upside_effective") if analysis else None
        row["expected_price_effective"] = analysis.get("expected_price_effective") if analysis else None
        row["expected_cagr_effective"] = analysis.get("expected_cagr_effective") if analysis else None
        row["uses_final_scenario_overlay"] = analysis.get("uses_final_scenario_overlay") if analysis else False
        row["final_scenario_stale"] = analysis.get("final_scenario_stale") if analysis else False
        row["bullish_confidence"] = analysis.get("bullish_confidence") if analysis else None
        row["bearish_confidence"] = analysis.get("bearish_confidence") if analysis else None
        row["confidence_diff"] = analysis.get("confidence_diff") if analysis else None
        row["core_bullish_confidence"] = analysis.get("core_bullish_confidence") if analysis else None
        row["core_bearish_confidence"] = analysis.get("core_bearish_confidence") if analysis else None
        row["core_confidence_diff"] = analysis.get("core_confidence_diff") if analysis else None
        row["potential_bullish_confidence"] = analysis.get("potential_bullish_confidence") if analysis else None
        row["potential_bearish_confidence"] = analysis.get("potential_bearish_confidence") if analysis else None
        row["potential_confidence_diff"] = analysis.get("potential_confidence_diff") if analysis else None
        row["latest_release_date"] = analysis.get("latest_release_date") if analysis else None
        merged.append(row)

    with_rating = sum(1 for row in merged if row.get("rating"))
    with_upside = sum(1 for row in merged if isinstance(row.get("upside"), (int, float)))
    with_confidence = sum(1 for row in merged if isinstance(row.get("confidence_diff"), (int, float)))
    logger.info(
        "Positions/analysis merge summary positions=%s analysis_rows=%s with_rating=%s with_upside=%s with_confidence=%s",
        len(positions or []),
        len(analysis_items or []),
        with_rating,
        with_upside,
        with_confidence,
    )
    return merged


@sm.timed('db.save-positions')
def save_positions_cache(conn, positions, account_id=None, commit=True, reconcile_legacy=True):
    resolved_account_id = _resolve_cache_account_id(conn, account_id)
    if not resolved_account_id:
        if positions:
            raise ValueError("account_id is required to save positions when no IB account is registered")
        return
    if reconcile_legacy:
        reconcile_legacy_account_to_real_account(conn, resolved_account_id)
    upsert_ib_account(conn, resolved_account_id, last_seen_at=utc_now_iso())
    now = utc_now_iso()
    active_symbols = set()
    for row in positions or []:
        symbol = normalize_symbol(row.get("symbol"))
        if not symbol:
            continue
        qty = safe_number(row.get("position"))
        if abs(qty or 0.0) <= 0:
            conn.execute(
                "DELETE FROM positions_cache WHERE account_id = ? AND symbol = ?",
                (resolved_account_id, symbol),
            )
            continue
        active_symbols.add(symbol)
        retrieved_at = row.get("retrieved_at") or row.get("price_retrieved_at")
        if retrieved_at is None and row.get("market_observed_at") is None:
            retrieved_at = row.get("price_last_successful_at")
        conn.execute(
            """
            INSERT INTO positions_cache (
              account_id, symbol, position, price, avg_cost, change_percent,
              market_value, unrealized_pnl, daily_pnl, currency, contract_key,
              price_status, price_source, price_last_successful_at,
              market_observed_at, retrieved_at, persisted_at, acquisition_kind, price_warning, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(account_id, symbol) DO UPDATE SET
              position = excluded.position,
              price = excluded.price,
              avg_cost = excluded.avg_cost,
              change_percent = excluded.change_percent,
              market_value = excluded.market_value,
              unrealized_pnl = excluded.unrealized_pnl,
              daily_pnl = excluded.daily_pnl,
              currency = excluded.currency,
              contract_key = excluded.contract_key,
              price_status = excluded.price_status,
              price_source = excluded.price_source,
              price_last_successful_at = excluded.price_last_successful_at,
              market_observed_at = excluded.market_observed_at,
              retrieved_at = excluded.retrieved_at,
              persisted_at = excluded.persisted_at,
              acquisition_kind = excluded.acquisition_kind,
              price_warning = excluded.price_warning,
              updated_at = excluded.updated_at
            """,
            (
                resolved_account_id,
                symbol,
                row.get("position"),
                row.get("price"),
                row.get("avgCost"),
                row.get("changePercent"),
                row.get("marketValue"),
                row.get("unrealizedPnL"),
                row.get("dailyPnL"),
                row.get("currency"),
                row.get("contract_key"),
                row.get("price_status"),
                row.get("market_data_source") or row.get("price_source"),
                row.get("price_last_successful_at"),
                row.get("market_observed_at"),
                retrieved_at,
                now,
                row.get("acquisition_kind"),
                row.get("price_warning"),
                now,
            ),
        )
    if active_symbols:
        placeholders = ", ".join(["?"] * len(active_symbols))
        conn.execute(
            f"DELETE FROM positions_cache WHERE account_id = ? AND symbol NOT IN ({placeholders})",
            (resolved_account_id, *tuple(sorted(active_symbols))),
        )
    else:
        conn.execute("DELETE FROM positions_cache WHERE account_id = ?", (resolved_account_id,))
    if commit:
        conn.commit()


@sm.timed('db.load-positions')
def load_positions_cache(conn, account_id=None):
    started_at = time.perf_counter() if PERF_LOG_ENABLED else None
    resolved_account_id = _resolve_cache_account_id(conn, account_id)
    if not resolved_account_id:
        return []
    rows = conn.execute(
        """
        SELECT symbol, position, price, avg_cost, change_percent,
               market_value, unrealized_pnl, daily_pnl, currency, contract_key,
               price_status, price_source, price_last_successful_at,
               market_observed_at, retrieved_at, persisted_at, acquisition_kind, price_warning, updated_at
        FROM positions_cache
        WHERE account_id = ?
        ORDER BY symbol ASC
        """,
        (resolved_account_id,),
    ).fetchall()
    session_quotes = _session_received_quotes.get((str(DB_PATH), resolved_account_id), {})
    result = [
        {
            "symbol": row["symbol"],
            "position": row["position"],
            "price": row["price"],
            "avgCost": row["avg_cost"],
            "changePercent": row["change_percent"],
            "marketValue": row["market_value"],
            "unrealizedPnL": row["unrealized_pnl"],
            "dailyPnL": row["daily_pnl"],
            "currency": row["currency"],
            "contract_key": row["contract_key"],
            "price_status": row["price_status"],
            "price_source": row["price_source"],
            "market_data_source": row["price_source"],
            "price_last_successful_at": row["price_last_successful_at"],
            "market_observed_at": row["market_observed_at"],
            "retrieved_at": row["retrieved_at"] or (
                row["price_last_successful_at"] if row["market_observed_at"] is None else None
            ),
            "persisted_at": row["persisted_at"] or row["updated_at"],
            "acquisition_kind": row["acquisition_kind"],
            "price_warning": row["price_warning"],
        }
        for row in rows
        if abs(safe_number(row["position"]) or 0.0) > 0
    ]
    for row in result:
        if not is_valid_market_price(row.get("price")):
            row["price_status"] = "unavailable"
            row["price_source"] = None
            continue
        quote_identity = (row.get("contract_key"), row.get("price_last_successful_at"))
        if row.get("price_status") == "tws_received" and session_quotes.get(row["symbol"]) == quote_identity:
            continue
        row["price_status"] = "cached_stale"
        row["price_source"] = "cached"
        saved_warning = row.get("price_warning")
        row["price_warning"] = "Current TWS refresh has not supplied this price in this session; showing a saved quote."
        if saved_warning and saved_warning not in row["price_warning"]:
            row["price_warning"] += " " + saved_warning
        row["dailyPnL"] = None
        row["changePercent"] = None
    if started_at is not None:
        log_performance("load_positions_cache", started_at, positions=len(result))
    return result


def _account_summary_item_value(item):
    raw_value = getattr(item, "value", None)
    numeric = safe_number(raw_value)
    if numeric is not None:
        return numeric
    if isinstance(raw_value, str):
        cleaned = raw_value.replace(",", "").strip()
        try:
            value = float(cleaned)
        except ValueError:
            return None
        return value if math.isfinite(value) else None
    return None


def _account_summary_currency(item):
    currency = (getattr(item, "currency", None) or "").strip().upper()
    return currency or None


def _account_summary_number(summary_items, tag, currency=None):
    wanted_currency = currency.upper() if currency else None
    for item in summary_items or []:
        if getattr(item, "tag", None) != tag:
            continue
        if wanted_currency and _account_summary_currency(item) != wanted_currency:
            continue
        value = _account_summary_item_value(item)
        if value is not None:
            return value
    return None


def _account_summary_number_preferred(summary_items, tag, preferred_currency="USD", fallback_currency=None):
    for currency in (preferred_currency, fallback_currency):
        if not currency:
            continue
        value = _account_summary_number(summary_items, tag, currency)
        if value is not None:
            return value
    return _account_summary_number(summary_items, tag)


def _choose_account_cash(summary_items, base_currency=None):
    preferred = ("USD", base_currency)
    cash_preferences = (
        ("CashBalance", "ibkr_ledger_cash_balance"),
        ("TotalCashBalance", "ibkr_ledger_total_cash_balance"),
        ("SettledCash", "ibkr_settled_cash"),
        ("TotalCashValue", "ibkr_total_cash"),
    )
    for tag, source in cash_preferences:
        for currency in preferred:
            if not currency:
                continue
            value = _account_summary_number(summary_items, tag, currency)
            if value is not None:
                return value, source, tag, currency.upper()
    for tag, source in cash_preferences:
        value = _account_summary_number(summary_items, tag)
        if value is not None:
            return value, source, tag, None
    return None, "unknown", None, None


def _ib_account_ids_from_items(items):
    return sorted({
        account_id
        for account_id in (_normalize_ib_account_id(getattr(item, "account", None)) for item in items or [])
        if account_id
    })


def _ib_account_ids_from_positions(positions):
    return sorted({
        account_id
        for account_id in (_normalize_ib_account_id(getattr(position, "account", None)) for position in positions or [])
        if account_id
    })


def _normalize_ib_account_ids(account_ids):
    return sorted({
        account_id
        for account_id in (_normalize_ib_account_id(account_id) for account_id in account_ids or [])
        if account_id
    })


def _group_ib_positions_by_account(positions, managed_account_ids=None, fallback_account_id=None):
    managed_account_ids = _normalize_ib_account_ids(managed_account_ids)
    managed_account_set = set(managed_account_ids)
    fallback_account_id = _normalize_ib_account_id(fallback_account_id)
    grouped = {account_id: [] for account_id in managed_account_ids}
    blank_positions = []
    unexpected_account_ids = set()

    for position in positions or []:
        position_account_id = _normalize_ib_account_id(getattr(position, "account", None))
        if not position_account_id:
            blank_positions.append(position)
            continue
        if managed_account_set and position_account_id not in managed_account_set:
            unexpected_account_ids.add(position_account_id)
            continue
        grouped.setdefault(position_account_id, []).append(position)

    if unexpected_account_ids:
        raise MultipleIBAccountsDetectedError(
            "IB positions contained account identifiers outside managedAccounts(); no portfolio data was changed"
        )

    if blank_positions:
        if len(managed_account_ids) == 1:
            grouped.setdefault(managed_account_ids[0], []).extend(blank_positions)
        elif not managed_account_ids and fallback_account_id:
            grouped.setdefault(fallback_account_id, []).extend(blank_positions)
        else:
            raise MultipleIBAccountsDetectedError(
                "IB positions omitted account identifiers and could not be assigned safely; no portfolio data was changed"
            )

    if not managed_account_ids and not fallback_account_id and grouped:
        raise MultipleIBAccountsDetectedError(
            "Unable to determine a single IB account because managedAccounts() returned none and live data is ambiguous"
        )
    return grouped


def get_managed_ib_account_ids(ib):
    try:
        raw_accounts = ib.managedAccounts() or []
    except AttributeError:
        raw_accounts = []
    if isinstance(raw_accounts, str):
        raw_accounts = raw_accounts.split(",")
    return sorted({
        account_id
        for account_id in (_normalize_ib_account_id(account_id) for account_id in raw_accounts)
        if account_id
    })


def _select_live_ib_account_id(managed_account_ids, position_account_ids=None, summary_account_ids=None):
    managed_account_ids = sorted({_normalize_ib_account_id(account_id) for account_id in managed_account_ids or [] if _normalize_ib_account_id(account_id)})
    position_account_ids = sorted({_normalize_ib_account_id(account_id) for account_id in position_account_ids or [] if _normalize_ib_account_id(account_id)})
    summary_account_ids = sorted({_normalize_ib_account_id(account_id) for account_id in summary_account_ids or [] if _normalize_ib_account_id(account_id)})
    if len(managed_account_ids) > 1:
        raise MultipleIBAccountsDetectedError(
            "Multiple IB managed accounts detected; multi-account refresh is not enabled yet"
        )
    if len(managed_account_ids) == 1:
        selected_account_id = managed_account_ids[0]
        conflicting_positions = [account_id for account_id in position_account_ids if account_id != selected_account_id]
        if conflicting_positions:
            raise MultipleIBAccountsDetectedError(
                "IB positions account does not match the selected managed account; no portfolio data was changed"
            )
        return selected_account_id
    candidate_ids = sorted(set(position_account_ids) | set(summary_account_ids))
    if len(candidate_ids) > 1:
        raise MultipleIBAccountsDetectedError(
            "Unable to determine a single IB account because managedAccounts() returned none and live data is ambiguous"
        )
    return candidate_ids[0] if candidate_ids else None


def _filter_summary_items_for_account(items, account_id, require_account_match=False):
    selected_account_id = _normalize_ib_account_id(account_id)
    if not selected_account_id:
        return list(items or [])
    matched_items = [
        item
        for item in items or []
        if _normalize_ib_account_id(getattr(item, "account", None)) == selected_account_id
    ]
    blank_items = [
        item
        for item in items or []
        if not _normalize_ib_account_id(getattr(item, "account", None))
    ]
    if matched_items:
        if require_account_match:
            return matched_items
        return matched_items + blank_items
    if require_account_match:
        raise MultipleIBAccountsDetectedError(
            "IB account summary did not include account-specific rows for every managed account; no portfolio data was changed"
        )
    return list(items or [])


def _build_ib_portfolio_summary_from_items(
    items,
    account_id=None,
    position_account_ids=None,
    managed_account_ids=None,
    require_account_match=False,
):
    summary_account_ids = _ib_account_ids_from_items(items)
    managed_account_ids = [] if account_id else _normalize_ib_account_ids(managed_account_ids)
    account_id = _normalize_ib_account_id(account_id) or _select_live_ib_account_id(
        managed_account_ids,
        position_account_ids=position_account_ids,
        summary_account_ids=summary_account_ids,
    )
    items = _filter_summary_items_for_account(
        items,
        account_id,
        require_account_match=require_account_match,
    )
    tag_currency_pairs = sorted({
        f"{getattr(item, 'tag', '')}:{_account_summary_currency(item) or 'NO_CURRENCY'}"
        for item in items
    })
    logger.info(
        "IBKR account summary returned rows=%s managed_account_count=%s selected_account=%s summary_account_identifier_count=%s tags/currencies=%s",
        len(items),
        len(managed_account_ids),
        mask_ib_account_id(account_id),
        len(summary_account_ids),
        tag_currency_pairs[:80],
    )
    base_currency = next((
        _account_summary_currency(item)
        for item in items
        if _account_summary_currency(item) and getattr(item, "tag", None) in {"NetLiquidation", "TotalCashValue", "SettledCash"}
    ), None)
    net_liquidation = _account_summary_number_preferred(items, "NetLiquidation", "USD", base_currency)
    total_cash_value = _account_summary_number_preferred(items, "TotalCashValue", "USD", base_currency)
    settled_cash = _account_summary_number_preferred(items, "SettledCash", "USD", base_currency)
    ledger_cash_usd = _account_summary_number(items, "CashBalance", "USD")
    if ledger_cash_usd is None:
        ledger_cash_usd = _account_summary_number(items, "TotalCashBalance", "USD")
    actual_cash, actual_cash_source, actual_cash_tag, actual_cash_currency = _choose_account_cash(items, base_currency)
    if actual_cash is None and items:
        logger.warning("IBKR account summary returned rows but no cash tags were usable; tags/currencies=%s", tag_currency_pairs[:80])
    return {
        "account_id": account_id,
        "base_currency": base_currency or "USD",
        "net_liquidation": net_liquidation,
        "total_cash_value": total_cash_value,
        "settled_cash": settled_cash,
        "available_funds": _account_summary_number_preferred(items, "AvailableFunds", "USD", base_currency),
        "buying_power": _account_summary_number_preferred(items, "BuyingPower", "USD", base_currency),
        "excess_liquidity": _account_summary_number_preferred(items, "ExcessLiquidity", "USD", base_currency),
        "ledger_cash_usd": ledger_cash_usd,
        "actual_cash": actual_cash,
        "actual_cash_source": actual_cash_source,
        "actual_cash_tag": actual_cash_tag,
        "actual_cash_currency": actual_cash_currency,
        "available_tags": tag_currency_pairs,
    }


def fetch_ib_portfolio_summary(ib, account_id=None, position_account_ids=None, require_account_match=False, *, fresh=False):
    items = portfolio_refresh.fresh_summary(ib) if fresh else (ib.accountSummary() or [])
    managed_account_ids = [] if account_id else get_managed_ib_account_ids(ib)
    return _build_ib_portfolio_summary_from_items(
        items,
        account_id=account_id,
        position_account_ids=position_account_ids,
        managed_account_ids=managed_account_ids,
        require_account_match=require_account_match,
    )


def save_portfolio_summary_cache(conn, summary, account_id=None, commit=True, reconcile_legacy=True):
    if not isinstance(summary, dict):
        return
    resolved_account_id = _normalize_ib_account_id(account_id) or _normalize_ib_account_id(summary.get("account_id"))
    if not resolved_account_id:
        resolved_account_id = _resolve_cache_account_id(conn, None)
    if not resolved_account_id:
        raise ValueError("account_id is required to save portfolio summary when no IB account is registered")
    if reconcile_legacy:
        reconcile_legacy_account_to_real_account(conn, resolved_account_id)
    upsert_ib_account(conn, resolved_account_id, last_seen_at=utc_now_iso())
    conn.execute(
        """
        INSERT INTO portfolio_summary_cache (
          account_id, base_currency, net_liquidation, total_cash_value, settled_cash,
          available_funds, buying_power, excess_liquidity, ledger_cash_usd, actual_cash, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(account_id) DO UPDATE SET
          base_currency = excluded.base_currency,
          net_liquidation = excluded.net_liquidation,
          total_cash_value = excluded.total_cash_value,
          settled_cash = excluded.settled_cash,
          available_funds = excluded.available_funds,
          buying_power = excluded.buying_power,
          excess_liquidity = excluded.excess_liquidity,
          ledger_cash_usd = excluded.ledger_cash_usd,
          actual_cash = excluded.actual_cash,
          updated_at = excluded.updated_at
        """,
        (
            resolved_account_id,
            summary.get("base_currency"),
            summary.get("net_liquidation"),
            summary.get("total_cash_value"),
            summary.get("settled_cash"),
            summary.get("available_funds"),
            summary.get("buying_power"),
            summary.get("excess_liquidity"),
            summary.get("ledger_cash_usd"),
            summary.get("actual_cash"),
            utc_now_iso(),
        ),
    )
    if commit:
        conn.commit()


def load_portfolio_summary_cache(conn, account_id=None):
    resolved_account_id = _resolve_cache_account_id(conn, account_id)
    if not resolved_account_id:
        return None
    row = conn.execute(
        """
        SELECT account_id, base_currency, net_liquidation, total_cash_value, settled_cash,
               available_funds, buying_power, excess_liquidity, ledger_cash_usd, actual_cash, updated_at
        FROM portfolio_summary_cache
        WHERE account_id = ?
        """,
        (resolved_account_id,),
    ).fetchone()
    return dict(row) if row else None


def _parse_cash_equivalent_symbols(settings):
    raw = settings.get("action_cash_equivalent_symbols", "")
    return list(dict.fromkeys(normalize_symbol(part) for part in str(raw or "").split(",") if normalize_symbol(part)))


def build_portfolio_cash_summary(conn, positions, settings=None, account_id=None):
    if settings is None:
        try:
            settings = get_action_plan_settings(conn)
        except AttributeError:
            settings = dict(ACTION_PLAN_DEFAULT_SETTINGS)
    try:
        portfolio_summary = load_portfolio_summary_cache(conn, account_id=account_id) or {}
    except AttributeError:
        portfolio_summary = {}
    positions = positions or []
    positions_by_symbol = {normalize_symbol(row.get("symbol")): row for row in positions if normalize_symbol(row.get("symbol"))}
    positions_market_value = sum(abs(safe_number(row.get("marketValue")) or 0.0) for row in positions)

    actual_cash = safe_number(portfolio_summary.get("actual_cash"))
    actual_cash_source = "ibkr_actual_cash" if actual_cash is not None else "unknown"
    if actual_cash is None:
        actual_cash = safe_number(portfolio_summary.get("ledger_cash_usd"))
        actual_cash_source = "ibkr_ledger_cash" if actual_cash is not None else "unknown"
    if actual_cash is None:
        actual_cash = safe_number(portfolio_summary.get("settled_cash"))
        actual_cash_source = "ibkr_settled_cash" if actual_cash is not None else "unknown"
    if actual_cash is None:
        actual_cash = safe_number(portfolio_summary.get("total_cash_value"))
        actual_cash_source = "ibkr_total_cash" if actual_cash is not None else "unknown"
    if actual_cash is None:
        actual_cash = 0.0

    cash_equivalent_symbols = _parse_cash_equivalent_symbols(settings)
    treat_cash_equivalents = bool(settings.get("action_treat_cash_equivalents_as_cash", True))
    cash_equivalent_positions = []
    cash_equivalent_value = 0.0
    if treat_cash_equivalents:
        for symbol in cash_equivalent_symbols:
            position = positions_by_symbol.get(symbol)
            if not position:
                continue
            market_value = abs(safe_number(position.get("marketValue")) or 0.0)
            cash_equivalent_value += market_value
            cash_equivalent_positions.append({
                "symbol": symbol,
                "market_value": market_value,
                "position": position.get("position"),
                "price": position.get("price"),
            })

    cash_like_available = actual_cash + cash_equivalent_value
    net_liquidation = safe_number(portfolio_summary.get("net_liquidation"))
    if net_liquidation is not None and net_liquidation > 0:
        total_portfolio_value = net_liquidation
        portfolio_value_source = "ibkr_net_liquidation"
        portfolio_value_warning = None
    elif positions_market_value > 0 and actual_cash_source != "unknown":
        total_portfolio_value = positions_market_value + actual_cash
        portfolio_value_source = "positions_plus_cash"
        portfolio_value_warning = None
    else:
        total_portfolio_value = positions_market_value
        portfolio_value_source = "positions_only"
        portfolio_value_warning = "Portfolio value is based only on cached positions; cash is not included because IBKR account summary is unavailable."

    return {
        "total_portfolio_value": total_portfolio_value,
        "portfolio_value_used": total_portfolio_value,
        "portfolio_value_source": portfolio_value_source,
        "portfolio_value_warning": portfolio_value_warning,
        "actual_cash": actual_cash,
        "actual_cash_source": actual_cash_source,
        "cash_equivalent_symbols": cash_equivalent_symbols,
        "cash_equivalent_value": cash_equivalent_value,
        "cash_like_available": cash_like_available,
        "cash_like_available_percent": (cash_like_available / total_portfolio_value * 100.0) if total_portfolio_value > 0 else None,
        "cash_equivalent_positions": cash_equivalent_positions,
    }


def _clamp(value, low=0.0, high=1.0):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return low
    if not math.isfinite(number):
        return low
    return max(low, min(high, number))


def _score_range(value, low, high):
    if high <= low:
        return 0.0
    return _clamp((float(value or 0.0) - low) / (high - low), 0.0, 1.0)


def _trigger_price(expected_price, required_upside):
    expected = safe_number(expected_price)
    required = safe_number(required_upside)
    if expected is None or required is None or expected <= 0:
        return None
    denominator = 1.0 + required / 100.0
    return expected / denominator if denominator > 0 else None


def _distance_to_trigger(current_price, trigger_price):
    current = safe_number(current_price)
    trigger = safe_number(trigger_price)
    if current is None or trigger is None or trigger <= 0:
        return None
    return ((current / trigger) - 1.0) * 100.0


def _format_action_amount_label(direction, amount):
    numeric_amount = safe_number(amount)
    if numeric_amount is None or numeric_amount <= 0:
        return "—"
    rounded = f"${numeric_amount:,.2f}"
    if direction == "add":
        return f"Add about {rounded}"
    if direction == "trim":
        return f"Trim about {rounded}"
    if direction == "sell":
        return f"Sell about {rounded}"
    return "—"


WHOLE_SHARE_FLOOR_TOLERANCE = Decimal("1e-9")


def _finite_decimal(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        number = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return number if number.is_finite() else None


def whole_shares_for_amount(amount, current_price):
    amount_decimal = _finite_decimal(amount)
    price_decimal = _finite_decimal(current_price)
    if amount_decimal is None or price_decimal is None or amount_decimal <= 0 or price_decimal <= 0:
        return 0
    ratio = amount_decimal / price_decimal
    return max(0, int((ratio + WHOLE_SHARE_FLOOR_TOLERANCE).to_integral_value(rounding=ROUND_FLOOR)))


def _whole_shares_from_quantity(quantity):
    quantity_decimal = _finite_decimal(quantity)
    if quantity_decimal is None or quantity_decimal <= 0:
        return 0
    floored = quantity_decimal.to_integral_value(rounding=ROUND_FLOOR)
    if quantity_decimal - floored >= Decimal("1") - WHOLE_SHARE_FLOOR_TOLERANCE:
        floored += 1
    return max(0, int(floored))


def _whole_share_amount(share_count, current_price):
    shares = max(0, int(share_count or 0))
    price_decimal = _finite_decimal(current_price)
    if shares <= 0 or price_decimal is None or price_decimal <= 0:
        return 0.0
    return float(Decimal(shares) * price_decimal)


def _owned_whole_share_fields(row):
    quantity = _finite_decimal(row.get("owned_share_quantity"))
    warning = None
    if quantity is not None:
        if quantity <= 0:
            return 0, "position_quantity", None
        whole_shares = _whole_shares_from_quantity(quantity)
        if abs(quantity - Decimal(whole_shares)) > WHOLE_SHARE_FLOOR_TOLERANCE:
            warning = "Stored position quantity is fractional; executable trim/sell quantity is capped at the whole-share portion."
        return whole_shares, "position_quantity", warning
    fallback = whole_shares_for_amount(row.get("current_position_market_value"), row.get("current_price"))
    return fallback, "market_value_fallback", None


def _mark_whole_share_action_non_executable(row, action, funding_status, diagnostic_reason):
    row["whole_share_original_action"] = row.get("action")
    row["action"] = action
    row["action_priority"] = ACTION_PLAN_ACTION_PRIORITY.get(action, 99)
    row["action_amount_direction"] = "none"
    row["suggested_share_count"] = 0
    row["action_amount"] = 0.0
    row["executable_action_amount"] = 0.0
    row["action_amount_label"] = "—"
    row["funding_status"] = funding_status
    row["whole_share_diagnostic_reason"] = diagnostic_reason


def _mark_unfunded_add_as_watch(row):
    """Expose a non-executable funded result without losing its desired action."""
    add_actions = {"Strong Add", "Add", "Starter Buy"}
    desired_action = row.get("action")
    funded_shares = int(row.get("suggested_share_count") or 0)
    if (
        desired_action not in add_actions
        or row.get("funding_status") != "Unfunded / Watch"
        or funded_shares > 0
    ):
        return

    row["desired_action"] = row.get("desired_action") or desired_action
    row["executable_action"] = "Watch"
    row["action"] = "Watch"
    row["action_priority"] = ACTION_PLAN_ACTION_PRIORITY.get("Watch", 99)
    row["action_amount_direction"] = "none"


def _mark_minimum_trade_amount_non_executable(row, action):
    """Keep a desired Add/Trim visible while preventing an undersized execution."""
    desired_action = row.get("desired_action") or row.get("action")
    row["desired_action"] = desired_action
    row["minimum_trade_size_blocked"] = True
    row["minimum_trade_size_reason"] = (
        "Final executable amount is below the configured minimum executable trade amount."
    )
    _mark_whole_share_action_non_executable(
        row,
        action,
        "Below minimum trade amount",
        row["minimum_trade_size_reason"],
    )
    row["minimum_trade_size_blocked"] = True
    row["minimum_trade_size_blocked_by_configured_minimum"] = True


def _prepare_whole_share_execution(row):
    direction = row.get("action_amount_direction") or "none"
    raw_amount = max(0.0, safe_number(row.get("raw_action_amount")) or 0.0)
    row["raw_action_amount"] = raw_amount
    row.setdefault("target_gap_amount", raw_amount)
    row["desired_share_count"] = 0
    row["desired_whole_share_amount"] = 0.0
    row["suggested_share_count"] = 0
    row["minimum_trade_size_blocked"] = False
    row["minimum_trade_size_blocked_by_configured_minimum"] = False
    row["minimum_trade_size_reason"] = None
    row["whole_share_diagnostic_reason"] = row.get("whole_share_diagnostic_reason")
    row["whole_share_diagnostic_warning"] = row.get("whole_share_diagnostic_warning")
    row["owned_whole_share_count"] = 0
    row["owned_share_quantity_source"] = None

    if direction not in {"add", "trim", "sell"}:
        return

    price = safe_number(row.get("current_price"))
    if price is None or price <= 0:
        safe_action = "Watch" if direction == "add" else ("Hold" if direction == "trim" else "Re-evaluate")
        _mark_whole_share_action_non_executable(
            row,
            safe_action,
            "Price unavailable",
            "Cannot calculate whole-share action because current price is unavailable.",
        )
        return

    owned_shares, quantity_source, quantity_warning = _owned_whole_share_fields(row)
    row["owned_whole_share_count"] = owned_shares
    row["owned_share_quantity_source"] = quantity_source
    row["whole_share_diagnostic_warning"] = quantity_warning

    if direction == "sell":
        row["desired_share_count"] = owned_shares
        row["desired_whole_share_amount"] = _whole_share_amount(owned_shares, price)
        if owned_shares < 1:
            _mark_whole_share_action_non_executable(
                row,
                "Re-evaluate",
                "No whole shares available",
                "Cannot identify at least one whole share for the requested full exit.",
            )
            return
        row["suggested_share_count"] = owned_shares
        row["action_amount"] = row["desired_whole_share_amount"]
        return

    desired_shares = whole_shares_for_amount(raw_amount, price)
    row["desired_share_count"] = desired_shares
    row["desired_whole_share_amount"] = _whole_share_amount(desired_shares, price)
    if desired_shares < 1:
        row["minimum_trade_size_blocked"] = True
        row["minimum_trade_size_reason"] = (
            "Calculated add amount is below the price of one whole share."
            if direction == "add"
            else "Calculated trim amount is below the price of one whole share."
        )
        _mark_whole_share_action_non_executable(
            row,
            "Watch" if direction == "add" else "Hold",
            "Below one-share minimum",
            row["minimum_trade_size_reason"],
        )
        return

    if direction == "trim":
        suggested_shares = min(desired_shares, owned_shares)
        if suggested_shares < 1:
            _mark_whole_share_action_non_executable(
                row,
                "Hold",
                "No whole shares available",
                "Cannot identify at least one owned whole share for the requested trim.",
            )
            return
        row["suggested_share_count"] = suggested_shares
        row["action_amount"] = _whole_share_amount(suggested_shares, price)


def _action_amount_fields(action, current_weight, target_mid, total_portfolio_value, market_value):
    total = safe_number(total_portfolio_value)
    current = safe_number(current_weight)
    target = safe_number(target_mid)
    market = safe_number(market_value)
    amount_to_mid = None
    if total is not None and total > 0 and current is not None and target is not None:
        amount_to_mid = abs(target - current) / 100.0 * total

    direction = "none"
    amount = None
    if action in {"Strong Add", "Add", "Starter Buy"}:
        direction = "add"
        if total is not None and total > 0 and current is not None and target is not None and target > current:
            amount = (target - current) / 100.0 * total
    elif action in {"Strong Trim", "Trim"}:
        direction = "trim"
        if total is not None and total > 0 and current is not None and target is not None and current > target:
            amount = (current - target) / 100.0 * total
    elif action in {"Sell", "Strong Sell"}:
        direction = "sell"
        if market is not None and market > 0:
            amount = market
        elif total is not None and total > 0 and current is not None:
            amount = current / 100.0 * total

    return {
        "raw_action_amount": amount,
        "action_amount": amount,
        "action_amount_label": _format_action_amount_label(direction, amount),
        "action_amount_direction": direction,
        "action_amount_to_mid": amount_to_mid,
    }



def _funding_priority_score(row, total_portfolio_value):
    base_priority = {
        ("Strong Buy", "Strong Add"): 100,
        ("Strong Buy", "Add"): 90,
        ("Strong Buy", "Starter Buy"): 80,
        ("Buy", "Strong Add"): 70,
        ("Buy", "Add"): 60,
        ("Buy", "Starter Buy"): 50,
        ("Speculative Buy", "Strong Add"): 40,
        ("Speculative Buy", "Add"): 35,
        ("Hold", "Add"): 20,
    }.get((row.get("rating"), row.get("action")), 0)
    gap = safe_number(row.get("target_gap_amount")) or 0.0
    total = safe_number(total_portfolio_value) or 0.0
    normalized_gap_score = min(gap / total / 0.05, 1.0) if total > 0 else 0.0
    return (
        base_priority
        + 20.0 * (safe_number(row.get("allocation_score")) or 0.0)
        + 10.0 * (safe_number(row.get("bucket_sizing_score")) or 0.0)
        + 10.0 * (safe_number(row.get("trigger_quality_score")) or 0.0)
        + 10.0 * normalized_gap_score
    )


def _apply_cash_constrained_execution_layer(rows, total_portfolio_value, cash_like_available, settings):
    total = safe_number(total_portfolio_value) or 0.0
    cash_available = safe_number(cash_like_available) or 0.0
    minimum_cash_reserve_amount = total * (safe_number(settings.get("action_min_cash_unallocated_target")) or 0.0) / 100.0
    buy_actions = {"Strong Add", "Add", "Starter Buy"}
    sell_trim_actions = {"Sell", "Strong Sell", "Trim", "Strong Trim"}
    executable_sell_trim_proceeds = 0.0

    for row in rows:
        row["raw_action_amount"] = max(0.0, safe_number(row.get("raw_action_amount")) or safe_number(row.get("action_amount")) or 0.0)
        row["target_gap_amount"] = row["raw_action_amount"]
        if not has_usable_action_plan_price(row):
            row["executable_action_amount"] = 0.0
            row["funding_status"] = "Price refresh required"
            continue
        _prepare_whole_share_execution(row)
        direction = row.get("action_amount_direction")
        row["executable_action_amount"] = 0.0
        row["unfunded_action_amount"] = 0.0
        row["unfunded_share_count"] = 0
        row["funding_priority_score"] = 0.0
        if row.get("minimum_trade_size_blocked"):
            row["funding_status"] = "Below one-share minimum"
        elif row.get("whole_share_diagnostic_reason") and direction == "none":
            row["funding_status"] = row.get("funding_status") or "No executable action"
        elif row.get("action") in sell_trim_actions or direction in {"trim", "sell"}:
            executable = max(0.0, safe_number(row.get("action_amount")) or 0.0)
            row["executable_action_amount"] = executable
            row["funding_status"] = "Generates proceeds" if executable > 0 else "No funding needed"
            executable_sell_trim_proceeds += executable
        elif row.get("action") in buy_actions and direction == "add" and row.get("desired_share_count", 0) > 0:
            row["funding_status"] = "Unfunded / Watch"
        else:
            row["funding_status"] = "No funding needed"

    available_buy_budget = max(0.0, cash_available + executable_sell_trim_proceeds - minimum_cash_reserve_amount)
    buy_candidates = [
        row for row in rows
        if row.get("action") in buy_actions
        and row.get("action_amount_direction") == "add"
        and row.get("desired_share_count", 0) > 0
        and has_usable_action_plan_price(row)
    ]
    total_add_demand = sum(row.get("desired_whole_share_amount", 0.0) for row in buy_candidates)
    min_trade = safe_number(settings.get("action_min_executable_trade_amount")) or 0.0
    remaining_budget = available_buy_budget
    for row in buy_candidates:
        row["funding_priority_score"] = _funding_priority_score(row, total)
    sorted_buy_candidates = sorted(
        buy_candidates,
        key=lambda row: (
            -(safe_number(row.get("funding_priority_score")) or 0.0),
            ACTION_PLAN_ACTION_PRIORITY.get(row.get("action"), 99),
            -(safe_number(row.get("allocation_score")) or 0.0),
            -(safe_number(row.get("upside")) or 0.0),
            row.get("symbol") or "",
        ),
    )
    for index, row in enumerate(sorted_buy_candidates):
        desired_shares = int(row.get("desired_share_count") or 0)
        price = safe_number(row.get("current_price"))
        affordable_shares = whole_shares_for_amount(remaining_budget, price)
        funded_shares = min(desired_shares, affordable_shares)
        amount = _whole_share_amount(funded_shares, price)
        is_last_candidate = index == len(sorted_buy_candidates) - 1
        if amount < min_trade and not (is_last_candidate and amount > 0):
            funded_shares = 0
            amount = 0.0
        unfunded_shares = max(0, desired_shares - funded_shares)
        row["suggested_share_count"] = funded_shares
        row["executable_action_amount"] = amount
        row["unfunded_share_count"] = unfunded_shares
        row["unfunded_action_amount"] = _whole_share_amount(unfunded_shares, price)
        if funded_shares == desired_shares and desired_shares > 0:
            row["funding_status"] = "Fully funded"
        elif funded_shares > 0:
            row["funding_status"] = "Partially funded"
        else:
            row["funding_status"] = "Unfunded / Watch"
        remaining_budget = max(0.0, remaining_budget - amount)

    funded_add_amount = sum(row.get("executable_action_amount", 0.0) for row in buy_candidates)
    unfunded_add_demand = sum(row.get("unfunded_action_amount", 0.0) for row in buy_candidates)
    for row in rows:
        executable = safe_number(row.get("executable_action_amount")) or 0.0
        row["action_amount"] = executable
        row["action_amount_label"] = _format_action_amount_label(row.get("action_amount_direction"), executable)
        row["available_buy_budget"] = available_buy_budget
        row["total_add_demand"] = total_add_demand
        row["funded_add_amount"] = funded_add_amount
        row["unfunded_add_demand"] = unfunded_add_demand
        row["executable_sell_trim_proceeds"] = executable_sell_trim_proceeds
        row["minimum_cash_reserve_amount"] = minimum_cash_reserve_amount
        if row.get("minimum_trade_size_blocked"):
            row["action_amount_cash_note"] = row.get("minimum_trade_size_reason")
        elif row.get("whole_share_diagnostic_reason") and row.get("action_amount_direction") == "none":
            row["action_amount_cash_note"] = row.get("whole_share_diagnostic_reason")
        elif row.get("action_amount_direction") == "add":
            if row["funding_status"] == "Fully funded":
                row["action_amount_cash_note"] = f"Add about ${executable:,.2f} to reach the calculated target midpoint."
            elif row["funding_status"] == "Partially funded":
                row["action_amount_cash_note"] = f"Target gap is ${row['target_gap_amount']:,.2f}, but only ${executable:,.2f} is executable now based on available cash and higher-priority actions."
            else:
                row["action_amount_cash_note"] = f"Target gap is ${row['target_gap_amount']:,.2f}, but no whole share is currently funded based on available cash and higher-priority actions."
        elif row.get("action_amount_direction") in {"trim", "sell"}:
            row["action_amount_cash_note"] = f"Sell/trim about ${executable:,.2f}. This action generates proceeds that can fund buy actions." if executable > 0 else "No funding needed."
        else:
            row["action_amount_cash_note"] = "No funding needed."
        _mark_unfunded_add_as_watch(row)
    return {
        "available_buy_budget": available_buy_budget,
        "total_add_demand": total_add_demand,
        "funded_add_amount": funded_add_amount,
        "unfunded_add_demand": unfunded_add_demand,
        "executable_sell_trim_proceeds": executable_sell_trim_proceeds,
        "minimum_cash_reserve_amount": minimum_cash_reserve_amount,
    }

def _trigger_price_from_required_upside(expected_price, required_upside_ratio):
    expected = safe_number(expected_price)
    required = safe_number(required_upside_ratio)
    if expected is None or required is None or expected <= 0:
        return None
    denominator = 1.0 + required
    return expected / denominator if denominator > 0 else None


def _trigger_price_distance_label(current_price, trigger_price, trigger_type):
    current = safe_number(current_price)
    trigger = safe_number(trigger_price)
    if current is None or trigger is None or trigger <= 0:
        return "N/A"
    pct = abs((current - trigger) / trigger * 100.0)
    direction = "below" if current < trigger else "above"
    label_type = (trigger_type or "trigger").replace("_", " ").title()
    return f"Price is {pct:.2f}% {direction} {label_type} trigger"


def _position_status(current_weight, target_low, target_mid, target_high):
    if target_mid <= 0:
        return "NO_TARGET"
    if current_weight < target_low:
        return "BELOW_TARGET"
    if current_weight > target_high:
        return "ABOVE_TARGET"
    return "INSIDE_TARGET"


def _trigger_quality_score(row):
    return _clamp(
        0.60 * (safe_number(row.get("allocation_score")) or 0.0)
        + 0.30 * (safe_number(row.get("bucket_sizing_score")) or 0.0)
        + 0.10 * (safe_number(row.get("weighted_count")) or 0.0),
        0.0,
        1.0,
    )


def calculate_dynamic_required_upside(action_type, base_required_upside, current_weight, target_low, target_mid, target_high, allocation_score, bucket_sizing_score, weighted_count, settings):
    trigger_quality_score = _clamp(
        0.60 * (safe_number(allocation_score) or 0.0)
        + 0.30 * (safe_number(bucket_sizing_score) or 0.0)
        + 0.10 * (safe_number(weighted_count) or 0.0),
        0.0,
        1.0,
    )
    current = safe_number(current_weight) or 0.0
    target = safe_number(target_mid) or 0.0
    underweight_strength = _clamp((target - current) / target, 0.0, 1.0) if target > 0 and current < target else 0.0
    overweight_strength = _clamp((current - target) / target, 0.0, 1.0) if target > 0 and current > target else 0.0
    dynamic_required = (
        float(base_required_upside or 0.0)
        - underweight_strength * settings["action_underweight_discount_max"]
        - trigger_quality_score * settings["action_quality_discount_max"]
        + overweight_strength * settings["action_overweight_penalty_max"]
        + (1.0 - trigger_quality_score) * settings["action_low_quality_penalty_max"]
    )
    return _clamp(dynamic_required, settings["action_trigger_min_required_upside"], settings["action_trigger_max_required_upside"]), trigger_quality_score



def _allocation_trigger_price(current_price, current_market_value, portfolio_value, target_weight_pct):
    price = safe_number(current_price)
    market_value = safe_number(current_market_value)
    portfolio = safe_number(portfolio_value)
    target_pct = safe_number(target_weight_pct)
    if price is None or price <= 0 or market_value is None or market_value <= 0 or portfolio is None or portfolio <= 0 or target_pct is None:
        return None
    target_weight = target_pct / 100.0
    if target_weight <= 0 or target_weight >= 1:
        return None
    shares = market_value / price
    if shares <= 0:
        return None
    other_value = max(0.0, portfolio - market_value)
    denominator = shares * (1.0 - target_weight)
    if denominator <= 0:
        return None
    return (target_weight * other_value) / denominator


def _action_momentum_inputs(row):
    momentum = safe_number(row.get("momentum_score"))
    extension = safe_number(row.get("extension_risk"))
    reason = None
    if momentum is None:
        momentum = 2.5
        reason = "Momentum unavailable; neutral adjustment used."
    if extension is None:
        extension = 2.0
        reason = "Momentum unavailable; neutral adjustment used."
    return momentum, row.get("momentum_label"), extension, row.get("extension_label"), reason


def _trigger_multiplier_for_action(row, trigger_family, settings):
    momentum, momentum_label_value, extension, extension_label_value, neutral_reason = _action_momentum_inputs(row)
    momentum_signal = _clamp((momentum - 2.5) / 2.5, -1.0, 1.0)
    extension_signal = _clamp(extension / 5.0, 0.0, 1.0)
    if trigger_family == "add":
        healthy_momentum_signal = max(momentum_signal, 0.0) * (1.0 - extension_signal)
        weak_momentum_signal = max(-momentum_signal, 0.0)
        raw_multiplier = (
            1.0
            + healthy_momentum_signal * settings["action_momentum_add_max_raise"]
            - weak_momentum_signal * settings["action_momentum_add_max_lower"]
            - extension_signal * settings["action_extension_add_max_lower"]
        )
    else:
        positive_momentum_signal = max(momentum_signal, 0.0)
        weak_momentum_signal = max(-momentum_signal, 0.0)
        raw_multiplier = (
            1.0
            + positive_momentum_signal * settings["action_momentum_trim_max_raise"]
            - weak_momentum_signal * settings["action_momentum_trim_max_lower"]
            - extension_signal * settings["action_extension_trim_max_lower"]
        )
    multiplier = _clamp(raw_multiplier, settings["action_min_trigger_multiplier"], settings["action_max_trigger_multiplier"])
    parts = [
        neutral_reason,
        f"Momentum {momentum:.1f}/5 ({momentum_label_value or 'unlabeled'}); Extension Risk {extension:.1f}/5 ({extension_label_value or 'unlabeled'}).",
        f"{trigger_family.title()} trigger multiplier {multiplier:.3f} from raw {raw_multiplier:.3f}.",
    ]
    return multiplier, " ".join(part for part in parts if part), momentum, momentum_label_value, extension, extension_label_value


def _allocation_based_trigger_context(row, settings):
    current_weight = safe_number(row.get("current_position_weight")) or 0.0
    target_low = safe_number(row.get("target_weight_low")) or 0.0
    target_mid = safe_number(row.get("target_weight_mid")) or 0.0
    target_high = safe_number(row.get("target_weight_high")) or 0.0
    current_price = safe_number(row.get("current_price"))
    expected_price = safe_number(row.get("expected_price"))
    upside = safe_number(row.get("upside"))
    portfolio_value = safe_number(row.get("total_portfolio_value")) or 0.0
    market_value = safe_number(row.get("current_position_market_value"))
    if market_value is None and portfolio_value > 0:
        market_value = current_weight / 100.0 * portfolio_value
    market_value = market_value or 0.0
    status = _position_status(current_weight, target_low, target_mid, target_high)
    remaining_upside = (expected_price / current_price - 1.0) if current_price and expected_price else None
    quality = _trigger_quality_score(row)

    add_base = _allocation_trigger_price(current_price, market_value, portfolio_value, target_low)
    trim_base = _allocation_trigger_price(current_price, market_value, portfolio_value, target_high)
    add_multiplier, add_reason, momentum, momentum_label_value, extension, extension_label_value = _trigger_multiplier_for_action(row, "add", settings)
    trim_multiplier, trim_reason, _, _, _, _ = _trigger_multiplier_for_action(row, "trim", settings)
    add_trigger = add_base * add_multiplier if add_base is not None else None
    trim_trigger = trim_base * trim_multiplier if trim_base is not None else None

    starter_trigger = None
    starter_reason = "Starter buy fallback; no existing shares."
    if market_value <= 0 and current_price is not None and target_mid > 0:
        starter_trigger = current_price
        add_trigger = current_price
        add_base = current_price
    sell_trigger = current_price
    return {
        "position_status": status,
        "remaining_upside": remaining_upside,
        "trigger_quality_score": quality,
        "starter_buy_required_upside": None,
        "add_required_upside": None,
        "strong_add_required_upside": None,
        "starter_buy_trigger_price": starter_trigger,
        "add_trigger_price": add_trigger,
        "strong_add_trigger_price": add_trigger,
        "trim_trigger_price": trim_trigger,
        "sell_trigger_price": sell_trigger,
        "base_trigger_price": add_base if status == "BELOW_TARGET" else trim_base if status == "ABOVE_TARGET" else None,
        "adjusted_trigger_price": add_trigger if status == "BELOW_TARGET" else trim_trigger if status == "ABOVE_TARGET" else None,
        "trigger_multiplier": add_multiplier if status == "BELOW_TARGET" else trim_multiplier if status == "ABOVE_TARGET" else None,
        "trigger_adjustment_reason": add_reason if status == "BELOW_TARGET" else trim_reason if status == "ABOVE_TARGET" else None,
        "trigger_anchor": "Target Low" if status == "BELOW_TARGET" else "Target High" if status == "ABOVE_TARGET" else "Hold",
        "momentum_score": momentum,
        "momentum_label": momentum_label_value,
        "extension_risk": extension,
        "extension_label": extension_label_value,
        "starter_buy_fallback_reason": starter_reason if market_value <= 0 else None,
        "trigger_formula": "Allocation-based trigger anchored to Target Low/Target High and adjusted by stored Momentum/Extension Risk.",
    }


def _action_plan_trigger_context(row, settings):
    if settings.get("action_use_allocation_based_triggers", True):
        return _allocation_based_trigger_context(row, settings)
    current_weight = safe_number(row.get("current_position_weight")) or 0.0
    target_low = safe_number(row.get("target_weight_low")) or 0.0
    target_mid = safe_number(row.get("target_weight_mid")) or 0.0
    target_high = safe_number(row.get("target_weight_high")) or 0.0
    current_price = safe_number(row.get("current_price"))
    expected_price = safe_number(row.get("expected_price"))
    remaining_upside = (expected_price / current_price - 1.0) if current_price and expected_price else None
    status = _position_status(current_weight, target_low, target_mid, target_high)
    starter_required, quality = calculate_dynamic_required_upside(
        "starter_buy",
        settings["action_starter_buy_base_required_upside"],
        current_weight,
        target_low,
        target_mid,
        target_high,
        row.get("allocation_score"),
        row.get("bucket_sizing_score"),
        row.get("weighted_count"),
        settings,
    )
    add_required, _ = calculate_dynamic_required_upside(
        "add",
        settings["action_add_base_required_upside"],
        current_weight,
        target_low,
        target_mid,
        target_high,
        row.get("allocation_score"),
        row.get("bucket_sizing_score"),
        row.get("weighted_count"),
        settings,
    )
    strong_required, _ = calculate_dynamic_required_upside(
        "strong_add",
        settings["action_strong_add_base_required_upside"],
        current_weight,
        target_low,
        target_mid,
        target_high,
        row.get("allocation_score"),
        row.get("bucket_sizing_score"),
        row.get("weighted_count"),
        settings,
    )
    trim_trigger = _trigger_price_from_required_upside(expected_price, settings["action_trim_remaining_upside_threshold"])
    sell_trigger = _trigger_price_from_required_upside(expected_price, settings["action_sell_remaining_upside_threshold"])
    return {
        "position_status": status,
        "remaining_upside": remaining_upside,
        "trigger_quality_score": quality,
        "starter_buy_required_upside": starter_required,
        "add_required_upside": add_required,
        "strong_add_required_upside": strong_required,
        "starter_buy_trigger_price": _trigger_price_from_required_upside(expected_price, starter_required),
        "add_trigger_price": _trigger_price_from_required_upside(expected_price, add_required),
        "strong_add_trigger_price": _trigger_price_from_required_upside(expected_price, strong_required),
        "trim_trigger_price": trim_trigger,
        "sell_trigger_price": sell_trigger,
    }


def _action_plan_trigger_breakdown(row):
    trigger_type = row.get("relevant_trigger_type")
    trigger_price = row.get("relevant_trigger_price")
    return {
        "position_status": row.get("position_status"),
        "remaining_upside": row.get("remaining_upside"),
        "trigger_quality_score": row.get("trigger_quality_score"),
        "dynamic_required_upside": row.get("dynamic_required_upside"),
        "starter_buy_required_upside": row.get("starter_buy_required_upside"),
        "add_required_upside": row.get("add_required_upside"),
        "strong_add_required_upside": row.get("strong_add_required_upside"),
        "starter_buy_trigger_price": row.get("starter_buy_trigger_price"),
        "add_trigger_price": row.get("add_trigger_price"),
        "strong_add_trigger_price": row.get("strong_add_trigger_price"),
        "trim_trigger_price": row.get("trim_trigger_price"),
        "sell_trigger_price": row.get("sell_trigger_price"),
        "base_trigger_price": row.get("base_trigger_price"),
        "adjusted_trigger_price": row.get("adjusted_trigger_price"),
        "trigger_multiplier": row.get("trigger_multiplier"),
        "trigger_adjustment_reason": row.get("trigger_adjustment_reason"),
        "trigger_anchor": row.get("trigger_anchor"),
        "momentum_score": row.get("momentum_score"),
        "momentum_label": row.get("momentum_label"),
        "extension_risk": row.get("extension_risk"),
        "extension_label": row.get("extension_label"),
        "relevant_trigger_price": trigger_price,
        "relevant_trigger_type": trigger_type,
        "distance_to_relevant_trigger_percent": _distance_to_trigger(row.get("current_price"), trigger_price),
        "distance_to_relevant_trigger_label": _trigger_price_distance_label(row.get("current_price"), trigger_price, trigger_type),
        "formula": row.get("trigger_formula") or "Legacy buy triggers use allocation-aware required upside; trim/sell triggers use remaining-upside thresholds.",
    }


def _action_plan_decision_path(row, action):
    path = []
    if row.get("final_scenario_stale"):
        path.append({"status": "warning", "text": "Final Scenario overlay is stale."})
    path.append({"status": "pass", "text": f"Rating is {row.get('rating') or 'Hold'}."})
    current_weight = safe_number(row.get("current_position_weight")) or 0.0
    target_low = safe_number(row.get("target_weight_low")) or 0.0
    target_high = safe_number(row.get("target_weight_high")) or 0.0
    target_mid = safe_number(row.get("target_weight_mid")) or 0.0
    if current_weight < target_low:
        path.append({"status": "pass", "text": "Current position is below the target band."})
    elif current_weight > target_high:
        path.append({"status": "pass", "text": "Current position is above the target band."})
    else:
        path.append({"status": "pass", "text": "Current position is inside the target band."})
    if action in {"Strong Add", "Add", "Starter Buy"}:
        path.append({"status": "pass", "text": "Current price is at or below the relevant buy trigger."})
    elif action in {"Trim", "Strong Trim", "Sell"}:
        path.append({"status": "pass", "text": "Position reduction rule is active for this symbol."})
    elif action == "Watch":
        path.append({"status": "fail", "text": "Current price is above the relevant buy trigger."})
    elif action == "Re-evaluate":
        path.append({"status": "warning", "text": "Required price, upside, portfolio, or scenario freshness data is incomplete."})
    else:
        path.append({"status": "pass", "text": f"Current weight {current_weight:.2f}% is near target midpoint {target_mid:.2f}%."})
    path.append({"status": "result", "text": f"Action = {action}."})
    return path


def _is_action_plan_eligible(analysis, owned, settings):
    rating = analysis.get("rating") or "Hold"
    if owned and settings["action_include_current_positions"]:
        return True
    if rating == "Strong Buy" and settings["action_include_strong_buy"]:
        return True
    if rating == "Buy" and settings["action_include_buy"]:
        return True
    if rating == "Speculative Buy" and settings["action_include_speculative_buy"]:
        return True
    if rating == "Hold" and owned and settings["action_include_hold_only_if_owned"]:
        return True
    if rating in {"Sell", "Strong Sell"} and owned and settings["action_include_sell_only_if_owned"]:
        return True
    return False


def _rating_cap_for_action_plan(rating, settings):
    caps = [settings["action_max_single_stock_weight"]]
    if rating == "Strong Buy":
        caps.append(settings["action_max_strong_buy_stock_weight"])
    elif rating == "Buy":
        caps.append(settings["action_max_buy_stock_weight"])
    elif rating == "Speculative Buy":
        caps.append(settings["action_max_speculative_buy_stock_weight"])
    elif rating == "Hold":
        caps.append(min(settings["action_max_buy_stock_weight"], settings["action_max_single_stock_weight"]))
    elif rating in {"Sell", "Strong Sell"}:
        caps.append(0.0)
    return min(caps)


def _target_band(target_mid, rating, settings):
    target = safe_number(target_mid) or 0.0
    if target <= 0:
        return 0.0, 0.0
    if rating == "Speculative Buy":
        low_multiplier = settings["action_speculative_band_lower_multiplier"]
        high_multiplier = settings["action_speculative_band_upper_multiplier"]
    else:
        low_multiplier = settings.get("action_target_band_lower_multiplier", settings["action_band_lower_multiplier"])
        high_multiplier = settings.get("action_target_band_upper_multiplier", settings["action_band_upper_multiplier"])
    low = target * low_multiplier
    high = target * high_multiplier
    min_width = settings["action_min_absolute_band_width"]
    if high - low < min_width:
        half = min_width / 2.0
        low = min(low, target - half)
        high = max(high, target + half)
    low = max(0.0, min(low, target))
    high = max(target, high)
    return low, high


def _choose_action_plan_decision(row, settings):
    rating = row["rating"]
    current_weight = safe_number(row.get("current_position_weight")) or 0.0
    target_mid = safe_number(row.get("target_weight_mid")) or 0.0
    target_low = safe_number(row.get("target_weight_low")) or 0.0
    target_high = safe_number(row.get("target_weight_high")) or 0.0
    current_price = safe_number(row.get("current_price"))
    expected_price = safe_number(row.get("expected_price"))
    upside = safe_number(row.get("upside"))
    if row.get("final_scenario_stale"):
        return "Re-evaluate", None, None, None, "Final Scenario overlay is stale; re-evaluate before taking action."
    if rating in {"Sell", "Strong Sell"} and current_price is None and abs(safe_number(row.get("owned_share_quantity")) or 0.0) > 0:
        return "Sell", None, None, None, "Sell-rated holding; current price is unavailable."
    if current_price is None or expected_price is None or upside is None:
        return "Re-evaluate", None, None, None, "Missing current price, expected price, or upside."

    context = _action_plan_trigger_context(row, settings)
    row.update(context)
    position_status = context["position_status"]
    strong_trigger = context["strong_add_trigger_price"]
    add_trigger = context["add_trigger_price"]
    starter_trigger = context["starter_buy_trigger_price"]
    trim_trigger = context["trim_trigger_price"]
    sell_trigger = context["sell_trigger_price"]
    quality = context["trigger_quality_score"]

    def choose(action, trigger, trigger_type, required, reason):
        row["relevant_trigger_price"] = trigger
        row["relevant_trigger_type"] = trigger_type
        row["dynamic_required_upside"] = required
        if trigger is not None:
            row["adjusted_trigger_price"] = trigger
        return action, trigger, "below" if trigger_type in {"strong_add", "add", "starter_buy"} else "above", _distance_to_trigger(current_price, trigger), reason

    if rating == "Strong Sell":
        row["trigger_anchor"] = "Sell Override"
        row["trigger_adjustment_reason"] = "Sell override used; momentum does not block explicit exits."
        return choose("Sell", sell_trigger, "sell", settings.get("action_sell_remaining_upside_threshold"), "Rating is Strong Sell; target allocation should be zero or near zero.")
    if rating == "Sell" or target_mid <= 0:
        row["trigger_anchor"] = "Sell Override"
        row["trigger_adjustment_reason"] = "Sell override used; momentum does not block explicit exits."
        return choose("Sell", sell_trigger, "sell", settings.get("action_sell_remaining_upside_threshold"), "Target allocation is zero or rating is Sell.")

    if position_status == "BELOW_TARGET":
        if upside is None or upside <= 0 or target_mid <= 0 or current_price is None or expected_price is None:
            return choose("Watch", add_trigger, "add", context.get("add_required_upside"), "Fundamental guardrail: Add is blocked because upside, target, current price, or expected price is unavailable/unattractive.")
        if rating == "Hold" and current_weight <= 0:
            return choose("Watch", add_trigger, "add", context.get("add_required_upside"), "Starter Buy guardrail: Hold-rated non-owned stocks are not starter buys.")
        if rating in {"Sell", "Strong Sell"}:
            return choose("Watch", add_trigger, "add", context.get("add_required_upside"), "Fundamental guardrail: Sell-rated stocks are not Add candidates.")
        if current_weight <= 0:
            if safe_number(context.get("extension_risk")) is not None and safe_number(context.get("extension_risk")) >= 4.0:
                return choose("Watch", starter_trigger, "starter_buy", context.get("starter_buy_required_upside"), "Starter buy fallback blocked because Extension Risk is high.")
            if safe_number(context.get("momentum_score")) is not None and safe_number(context.get("momentum_score")) < 2.0:
                return choose("Watch", starter_trigger, "starter_buy", context.get("starter_buy_required_upside"), "Starter buy fallback blocked because Momentum is weak.")
        if strong_trigger is not None and current_price <= strong_trigger and quality >= 0.50:
            return choose("Strong Add", strong_trigger, "strong_add", context["strong_add_required_upside"], "Position is below target band, trigger quality is high, and current price is below the allocation-based Strong Add trigger.")
        if add_trigger is not None and current_price <= add_trigger:
            return choose("Add", add_trigger, "add", context["add_required_upside"], "Position is below target band and current price is below the allocation-based Add trigger.")
        if current_weight <= settings["action_starter_buy_max_initial_weight"] and starter_trigger is not None and current_price <= starter_trigger:
            return choose("Starter Buy", starter_trigger, "starter_buy", context["starter_buy_required_upside"], "Position is below target band and current price is below the allocation-based Starter Buy trigger.")
        return choose("Watch", add_trigger, "add", context["add_required_upside"], "Position is below target band, but current price is above the allocation-based Add trigger.")

    if position_status == "INSIDE_TARGET":
        room_to_mid = target_mid - current_weight
        if room_to_mid > settings["action_min_trade_gap_percent"] and strong_trigger is not None and current_price <= strong_trigger and quality >= 0.80:
            return choose("Add", strong_trigger, "strong_add", context["strong_add_required_upside"], "Position is inside target band but price is extremely attractive and there is room toward target mid.")
        row["relevant_trigger_price"] = None
        row["relevant_trigger_type"] = "hold"
        row["dynamic_required_upside"] = None
        return "Hold", None, None, None, "Position is inside target band."

    if position_status == "ABOVE_TARGET":
        overweight_ratio = ((current_weight - target_high) / target_mid) if target_mid > 0 else 0.0
        hard_cap = _rating_cap_for_action_plan(rating, settings)
        hard_cap_exceeded = current_weight > hard_cap + settings["action_min_trade_gap_percent"]
        trim_reached = trim_trigger is not None and current_price >= trim_trigger
        if trim_reached:
            action = "Strong Trim" if overweight_ratio >= settings["action_strong_trim_gap_threshold"] or hard_cap_exceeded else "Trim"
            reason = "Position is above target band and current price has reached the Trim trigger."
            if hard_cap_exceeded:
                reason = "Position is above target band, current price has reached the Trim trigger, and the hard risk cap is exceeded."
            return choose(action, trim_trigger, "trim", settings["action_trim_remaining_upside_threshold"], reason)
        row["relevant_trigger_price"] = trim_trigger
        row["relevant_trigger_type"] = "trim"
        row["dynamic_required_upside"] = settings["action_trim_remaining_upside_threshold"]
        return "Hold / Overweight", trim_trigger, "above", _distance_to_trigger(current_price, trim_trigger), "Position is above target band, but current price is below the Trim trigger and remaining upside is still attractive."

    row["relevant_trigger_price"] = None
    row["relevant_trigger_type"] = "hold"
    row["dynamic_required_upside"] = None
    return "Hold", None, None, None, "No allocation-based trigger condition is active."


def _action_plan_cap_details(rating, core_diff, settings):
    cap_options = [(settings["action_max_single_stock_weight"], f"Capped at {settings['action_max_single_stock_weight']:.2f}% max single stock")]
    if rating == "Strong Buy":
        cap_options.append((settings["action_max_strong_buy_stock_weight"], f"Capped at {settings['action_max_strong_buy_stock_weight']:.2f}% Strong Buy max"))
    elif rating == "Buy":
        cap_options.append((settings["action_max_buy_stock_weight"], f"Capped at {settings['action_max_buy_stock_weight']:.2f}% Buy max"))
    elif rating == "Speculative Buy":
        cap_options.append((settings["action_max_speculative_buy_stock_weight"], f"Capped at {settings['action_max_speculative_buy_stock_weight']:.2f}% Speculative Buy max"))
    elif rating == "Hold":
        hold_cap = min(settings["action_max_buy_stock_weight"], settings["action_max_single_stock_weight"])
        cap_options.append((hold_cap, f"Capped at {hold_cap:.2f}% Hold max"))
    elif rating in {"Sell", "Strong Sell"}:
        cap_options.append((0.0, "Capped at 0.00% Sell/Strong Sell target"))
    if core_diff < -0.5:
        cap_options.append((settings["action_max_very_negative_core_weight"], f"Capped at {settings['action_max_very_negative_core_weight']:.2f}% very negative core cap"))
    elif core_diff < 0:
        cap_options.append((settings["action_max_negative_core_weight"], f"Capped at {settings['action_max_negative_core_weight']:.2f}% negative core cap"))
    return min(cap_options, key=lambda item: item[0])


def _dynamic_bucket_setting_prefix(bucket):
    return {
        "Strong Buy": "strong_buy",
        "Buy": "buy",
        "Speculative Buy": "speculative_buy",
        "Hold": "hold",
    }.get(bucket)



def _action_plan_bucket_sizing_details(bucket, weighted_eligible_count, raw_target, settings, dynamic_mode=True):
    raw_weighted_count = safe_number(weighted_eligible_count) or 0.0
    raw_bucket_target = safe_number(raw_target) or 0.0
    prefix = _dynamic_bucket_setting_prefix(bucket)
    if dynamic_mode and prefix:
        bucket_weight = settings[f"action_{prefix}_weight_per_effective_stock"]
        max_effective_count = settings[f"action_{prefix}_max_effective_count"]
        bucket_max_target = settings[f"action_{prefix}_max_bucket_target"]
        weighted_count_used = min(raw_weighted_count, max_effective_count)
        uncapped_bucket_target = weighted_count_used * bucket_weight
        raw_bucket_target = min(uncapped_bucket_target, bucket_max_target)
    else:
        bucket_weight = None
        max_effective_count = None
        bucket_max_target = raw_bucket_target
        weighted_count_used = raw_weighted_count
        uncapped_bucket_target = raw_bucket_target
    return {
        "weighted_eligible_count": raw_weighted_count,
        "max_effective_count": max_effective_count,
        "weighted_count_used": weighted_count_used,
        "effective_weighted_count_used": weighted_count_used,
        "bucket_weight_per_effective_stock": bucket_weight,
        "uncapped_bucket_target": uncapped_bucket_target,
        "raw_bucket_target": raw_bucket_target,
        "bucket_max_target": bucket_max_target,
        "max_bucket_target": bucket_max_target,
    }

def _compress_action_plan_bucket_targets(raw_targets, settings):
    effective = {bucket: max(0.0, float(value or 0.0)) for bucket, value in raw_targets.items()}
    max_equity = max(0.0, 100.0 - settings["action_min_cash_unallocated_target"])
    raw_total = sum(effective.values())
    if raw_total <= max_equity + 1e-9:
        return effective, {bucket: 0.0 for bucket in effective}, 0.0
    remaining = raw_total - max_equity
    compression = {bucket: 0.0 for bucket in effective}
    while remaining > 1e-9:
        weighted = []
        for bucket, value in effective.items():
            prefix = _dynamic_bucket_setting_prefix(bucket)
            if value > 1e-9 and prefix:
                weighted.append((bucket, value * settings[f"action_{prefix}_compression_weight"]))
        weight_total = sum(weight for _, weight in weighted)
        if weight_total <= 0:
            break
        reduced = 0.0
        for bucket, weight in weighted:
            share = remaining * weight / weight_total
            reduction = min(effective[bucket], share)
            effective[bucket] -= reduction
            compression[bucket] += reduction
            reduced += reduction
        if reduced <= 1e-9:
            break
        remaining -= reduced
    return effective, compression, raw_total - sum(effective.values())

def _linear_score_range(value, minimum, full):
    numeric = safe_number(value)
    minimum = safe_number(minimum)
    full = safe_number(full)
    if numeric is None or minimum is None or full is None or full <= minimum:
        return 0.0
    return _clamp((numeric - minimum) / (full - minimum), 0.0, 1.0)


def calculate_probability_weighted_expected_cagr(scenarios, current_price, years=5):
    """Calculate expected CAGR from every effective scenario midpoint and probability."""
    current = safe_number(current_price)
    if current is None or current <= 0:
        return None, "Missing or invalid current price"
    if not isinstance(scenarios, list) or not scenarios:
        return None, "Missing effective scenario data"

    validated = []
    for index, scenario in enumerate(scenarios):
        if not isinstance(scenario, dict):
            return None, f"Invalid scenario data at index {index}"
        low = safe_number(scenario.get("price_low"))
        high = safe_number(scenario.get("price_high"))
        probability = safe_number(scenario.get("probability"))
        if low is None or high is None or low <= 0 or high <= 0 or low > high:
            return None, f"Invalid scenario prices for {scenario.get('scenario_name') or scenario.get('name') or index}"
        if probability is None or probability < 0:
            return None, f"Invalid scenario probability for {scenario.get('scenario_name') or scenario.get('name') or index}"
        probability = probability / 100.0 if probability > 1.0 else probability
        if probability > 1.0:
            return None, f"Invalid scenario probability for {scenario.get('scenario_name') or scenario.get('name') or index}"
        midpoint = compute_price_mid(low, high)
        scenario_cagr = compute_scenario_cagr(midpoint, current, years=years)
        if scenario_cagr is None:
            return None, f"Unable to calculate scenario CAGR for {scenario.get('scenario_name') or scenario.get('name') or index}"
        validated.append({"probability": probability, "scenario_cagr": scenario_cagr})

    probability_total = sum(item["probability"] for item in validated)
    if probability_total < 0.9 or probability_total > 1.1:
        return None, "Scenario probabilities must total approximately 100%"
    try:
        normalized = _normalize_probabilities(validated)
    except (AnalysisValidationError, TypeError, ValueError, OverflowError):
        return None, "Invalid scenario probability distribution"
    expected_cagr = sum(item["probability"] * item["scenario_cagr"] for item in normalized)
    if not math.isfinite(expected_cagr):
        return None, "Probability-weighted expected CAGR is not finite"
    return expected_cagr, None


def _linear_absolute_attractiveness(expected_equity_cagr, benchmark_yield, minimum_excess, full_excess):
    expected = safe_number(expected_equity_cagr)
    benchmark = safe_number(benchmark_yield)
    minimum = safe_number(minimum_excess)
    full = safe_number(full_excess)
    if expected is None or benchmark is None or minimum is None or full is None:
        return 0.0
    excess = expected - benchmark
    if full < minimum:
        return 0.0
    if full == minimum:
        return 1.0 if excess >= minimum else 0.0
    return _clamp((excess - minimum) / (full - minimum), 0.0, 1.0)


def _linear_portfolio_opportunity_score(rows, settings):
    benchmark = safe_number(settings.get("linear_reserve_benchmark_yield_pct"))
    minimum_excess = safe_number(settings.get("linear_min_equity_excess_cagr_pct"))
    full_excess = safe_number(settings.get("linear_full_attractiveness_equity_excess_cagr_pct"))
    configuration_diagnostic = None
    if benchmark is None:
        configuration_diagnostic = "Invalid reserve benchmark yield"
    elif minimum_excess is None or full_excess is None:
        configuration_diagnostic = "Missing equity excess CAGR threshold"
    elif full_excess < minimum_excess:
        configuration_diagnostic = "Minimum equity excess CAGR exceeds full-attractiveness threshold"
    elif full_excess == minimum_excess:
        configuration_diagnostic = "Equal equity excess CAGR thresholds use binary compatibility behavior"
    weighted_attractiveness = 0.0
    total_weight = 0.0
    for row in rows:
        weight = max(0.0, safe_number(row.get("pre_reserve_target_mid")) or 0.0)
        if row.get('linear_model_version') == LINEAR_MODEL_V2:
            expected_cagr = (row.get('allocation_details') or {}).get('inputs', {}).get('probability_weighted_scenario_cagr_pct')
            diagnostic = None if expected_cagr is not None else 'Pending allocation inputs'
        else:
            expected_cagr, diagnostic = calculate_probability_weighted_expected_cagr(
                row.get("effective_scenarios"), row.get("current_price"))
        if diagnostic is None and configuration_diagnostic is not None:
            diagnostic = configuration_diagnostic
        excess_cagr = expected_cagr - benchmark if expected_cagr is not None and benchmark is not None else None
        attractiveness = _linear_absolute_attractiveness(
            expected_cagr,
            benchmark,
            minimum_excess,
            full_excess,
        )
        row.update({
            "expected_equity_cagr": expected_cagr,
            "equity_excess_cagr": excess_cagr,
            "absolute_attractiveness": attractiveness,
            "opportunity_weight": weight,
            "absolute_attractiveness_diagnostic": diagnostic,
        })
        total_weight += weight
        weighted_attractiveness += weight * attractiveness
    if total_weight <= 0:
        return 0.0
    return _clamp(weighted_attractiveness / total_weight, 0.0, 1.0)


def _linear_qualifies_for_reserve_release(row, settings, minimum_trade):
    """Use the execution price, which may differ from the allocation price in manual mode."""
    if (str(row.get("rating") or "").strip().casefold() not in {"buy", "strong buy"}
            or (safe_number(row.get("desired_whole_share_amount")) or 0.0) < minimum_trade
            or row.get("minimum_trade_size_blocked")):
        return False
    minimum_excess = safe_number(settings.get("linear_min_equity_excess_cagr_pct"))
    full_excess = safe_number(settings.get("linear_full_attractiveness_equity_excess_cagr_pct"))
    if minimum_excess is None or full_excess is None or full_excess <= minimum_excess:
        return False
    expected_cagr, diagnostic = calculate_probability_weighted_expected_cagr(
        row.get("effective_scenarios"), row.get("current_price"),
    )
    if diagnostic is not None:
        return False
    attractiveness = _linear_absolute_attractiveness(
        expected_cagr, settings.get("linear_reserve_benchmark_yield_pct"),
        minimum_excess, full_excess,
    )
    row["reserve_release_expected_cagr"] = expected_cagr
    row["reserve_release_attractiveness"] = attractiveness
    return attractiveness >= 1.0 - 1e-9


def _linear_dynamic_reserve(opportunity_score, minimum_reserve, maximum_reserve):
    score = _clamp(safe_number(opportunity_score) or 0.0, 0.0, 1.0)
    minimum = safe_number(minimum_reserve)
    maximum = safe_number(maximum_reserve)
    if minimum is None or maximum is None:
        return 100.0
    minimum = _clamp(minimum, 0.0, 100.0)
    maximum = _clamp(maximum, 0.0, 100.0)
    if maximum < minimum:
        return minimum
    return _clamp(minimum + (1.0 - score) * (maximum - minimum), minimum, maximum)


def _apply_linear_dynamic_reserve(rows, settings):
    pre_reserve_total_mid = sum(max(0.0, safe_number(row.get("pre_reserve_target_mid")) or 0.0) for row in rows)
    opportunity_score = _linear_portfolio_opportunity_score(rows, settings)
    minimum_reserve = safe_number(settings.get("action_min_cash_unallocated_target")) or 0.0
    maximum_reserve = safe_number(settings.get("linear_max_reserve_pct"))
    if maximum_reserve is None:
        maximum_reserve = ACTION_PLAN_DEFAULT_SETTINGS["linear_max_reserve_pct"]
    benchmark = safe_number(settings.get("linear_reserve_benchmark_yield_pct"))
    minimum_excess = safe_number(settings.get("linear_min_equity_excess_cagr_pct"))
    full_excess = safe_number(settings.get("linear_full_attractiveness_equity_excess_cagr_pct"))
    configuration_valid = (
        0.0 <= minimum_reserve <= maximum_reserve <= 100.0
        and benchmark is not None
        and minimum_excess is not None
        and full_excess is not None
        and minimum_excess < full_excess
    )
    dynamic_reserve = _linear_dynamic_reserve(opportunity_score, minimum_reserve, maximum_reserve)
    maximum_deployable_equity = max(0.0, 100.0 - dynamic_reserve)
    reserve_scale_factor = 1.0
    if pre_reserve_total_mid > maximum_deployable_equity + 1e-9:
        reserve_scale_factor = maximum_deployable_equity / pre_reserve_total_mid if pre_reserve_total_mid > 0 else 1.0
    if settings.get('linear_settings_v2') is not None:
        reserve_scale_factor = 1.0 - dynamic_reserve / 100.0
    reserve_scale_factor = _clamp(reserve_scale_factor, 0.0, 1.0)
    for row in rows:
        final_low = (safe_number(row.get("pre_reserve_target_low")) or 0.0) * reserve_scale_factor
        final_mid = (safe_number(row.get("pre_reserve_target_mid")) or 0.0) * reserve_scale_factor
        final_high = (safe_number(row.get("pre_reserve_target_high")) or 0.0) * reserve_scale_factor
        row.update({
            "final_target_low": final_low,
            "final_target_mid": final_mid,
            "final_target_high": final_high,
            "target_weight_low": final_low,
            "target_weight_mid": final_mid,
            "target_weight_high": final_high,
            "linear_target_weight_low": final_low,
            "linear_target_weight_mid": final_mid,
            "linear_target_weight_high": final_high,
            "linear_target_mid": final_mid,
            "adjusted_target_low": final_low,
            "adjusted_target_mid": final_mid,
            "adjusted_target_high": final_high,
            "reserve_scale_factor": reserve_scale_factor,
        })
    final_total_mid = sum(safe_number(row.get("final_target_mid")) or 0.0 for row in rows)
    return {
        "reserve_benchmark_yield": safe_number(settings.get("linear_reserve_benchmark_yield_pct")),
        "minimum_equity_excess_cagr": safe_number(settings.get("linear_min_equity_excess_cagr_pct")),
        "full_attractiveness_equity_excess_cagr": safe_number(settings.get("linear_full_attractiveness_equity_excess_cagr_pct")),
        "minimum_reserve_pct": minimum_reserve,
        "maximum_reserve_pct": maximum_reserve,
        "reserve_configuration_valid": configuration_valid,
        "portfolio_opportunity_score": opportunity_score,
        "dynamic_reserve_pct": dynamic_reserve,
        "maximum_deployable_equity_pct": maximum_deployable_equity,
        "pre_reserve_total_target_mid": pre_reserve_total_mid,
        "reserve_scale_factor": reserve_scale_factor,
        "final_total_target_mid": final_total_mid,
    }


def _linear_confidence_quality_score(core_bullish, core_bearish, potential_bullish, potential_bearish):
    core_bullish = safe_number(core_bullish) or 0.0
    core_bearish = safe_number(core_bearish) or 0.0
    potential_bullish = safe_number(potential_bullish) or 0.0
    potential_bearish = safe_number(potential_bearish) or 0.0
    quality = (0.55 * (core_bullish / 10.0)) + (0.25 * (potential_bullish / 10.0)) + (0.20 * (1.0 - max(core_bearish, potential_bearish) / 10.0))
    return _clamp(quality, 0.0, 1.0)


def _linear_progressive_bearish_cap_details(row, uncapped_midpoint, settings):
    uncapped_midpoint = safe_number(uncapped_midpoint)
    bearish_confidence = safe_number(row.get("core_bearish_confidence"))
    min_threshold = safe_number(settings.get("linear_high_bearish_confidence_min_threshold"))
    max_threshold = safe_number(settings.get("linear_high_bearish_confidence_max_threshold"))
    full_cap = safe_number(settings.get("linear_high_bearish_confidence_cap_pct"))
    details = {
        "bearish_confidence": bearish_confidence,
        "bearish_confidence_min_threshold": min_threshold,
        "bearish_confidence_max_threshold": max_threshold,
        "bearish_cap_progress": 0.0,
        "bearish_cap_full_limit": full_cap,
        "bearish_cap_candidate_mid": uncapped_midpoint,
        "bearish_cap_applied": False,
        "bearish_cap_configuration_valid": True,
        "bearish_cap_diagnostic": None,
    }
    if min_threshold is None or max_threshold is None or full_cap is None or full_cap < 0:
        details["bearish_cap_configuration_valid"] = False
        details["bearish_cap_diagnostic"] = "Invalid or missing progressive bearish-cap setting; cap not applied"
        return details
    if min_threshold > max_threshold:
        details["bearish_cap_configuration_valid"] = False
        details["bearish_cap_diagnostic"] = "Minimum bearish threshold exceeds maximum; cap not applied"
        return details
    if uncapped_midpoint is None or bearish_confidence is None:
        if bearish_confidence is None:
            details["bearish_cap_diagnostic"] = "Missing bearish confidence; cap not applied"
        return details
    if min_threshold == max_threshold:
        progress = 1.0 if bearish_confidence >= min_threshold else 0.0
    else:
        progress = _clamp((bearish_confidence - min_threshold) / (max_threshold - min_threshold), 0.0, 1.0)
    details["bearish_cap_progress"] = progress
    if uncapped_midpoint <= full_cap or progress <= 0.0:
        return details
    adjusted_midpoint = (
        full_cap
        if progress >= 1.0
        else uncapped_midpoint + progress * (full_cap - uncapped_midpoint)
    )
    details["bearish_cap_candidate_mid"] = min(uncapped_midpoint, adjusted_midpoint)
    return details


def _linear_cap_details(row, settings):
    cap = safe_number(settings.get("linear_max_single_stock_pct")) or 0.0
    reason = "Linear max single-stock cap"
    if not settings.get("linear_enable_risk_caps", True):
        return cap, reason
    core_net = safe_number(row.get("core_confidence_diff")) or 0.0
    risk_caps = []
    if core_net < 0:
        risk_caps.append((safe_number(settings.get("linear_negative_core_net_cap_pct")) or cap, "Negative core net cap"))
    if core_net < (safe_number(settings.get("linear_low_core_net_threshold")) or 0.0):
        risk_caps.append((safe_number(settings.get("linear_low_core_net_cap_pct")) or cap, "Low core net cap"))
    for candidate_cap, candidate_reason in risk_caps:
        if candidate_cap < cap:
            cap = candidate_cap
            reason = candidate_reason
    return max(0.0, cap), reason


def _apply_linear_caps_and_redistribute(rows, target_total, settings):
    allocation_power = safe_number(settings.get("linear_score_allocation_power")) or 1.0
    allocation_power = _clamp(allocation_power, 0.5, 5.0)
    min_score_threshold = safe_number(settings.get("linear_min_score_threshold")) or 0.0
    positive_rows = []
    for row in rows:
        row["linear_target_mid_before_caps"] = 0.0
        row["linear_target_mid"] = 0.0
        row["linear_cap_applied"] = 0.0
        row["linear_cap_reason"] = "—"
        row.update(_linear_progressive_bearish_cap_details(row, 0.0, settings))
        allocation_score_input = max(0.0, (safe_number(row.get("linear_allocation_score")) or 0.0) - min_score_threshold)
        row["linear_allocation_score_input"] = allocation_score_input
        row["linear_allocation_weight"] = allocation_score_input ** allocation_power if allocation_score_input > 0 else 0.0
        row["linear_powered_score"] = row["linear_allocation_weight"]
        row["linear_score_allocation_power"] = allocation_power
        row["linear_target_allocation_pool"] = target_total
        if row["linear_allocation_weight"] > 0:
            positive_rows.append(row)
    total_weight = sum(row["linear_allocation_weight"] for row in positive_rows)
    for row in rows:
        row["linear_total_powered_score"] = total_weight
    if target_total <= 0 or total_weight <= 0:
        return 0.0
    for row in positive_rows:
        uncapped_midpoint = target_total * row["linear_allocation_weight"] / total_weight
        row["linear_target_mid_before_caps"] = uncapped_midpoint
        bearish_details = _linear_progressive_bearish_cap_details(row, uncapped_midpoint, settings)
        row.update(bearish_details)
        bearish_candidate = safe_number(bearish_details.get("bearish_cap_candidate_mid"))
        existing_cap = safe_number(row.get("linear_effective_cap"))
        if (
            settings.get("linear_enable_risk_caps", True)
            and bearish_candidate is not None
            and existing_cap is not None
            and bearish_candidate < existing_cap - 1e-9
            and bearish_candidate < uncapped_midpoint - 1e-9
        ):
            row["linear_effective_cap"] = bearish_candidate
            row["linear_effective_cap_reason"] = (
                f"Progressive high bearish confidence cap ({bearish_details['bearish_cap_progress']:.0%})"
            )
            row["bearish_cap_applied"] = True
    remaining_target = target_total
    uncapped = list(positive_rows)
    capped_allocated = 0.0
    for _ in range(len(positive_rows) + 1):
        weight_total = sum(row["linear_allocation_weight"] for row in uncapped)
        if weight_total <= 0 or remaining_target <= 1e-9:
            break
        newly_capped = []
        provisional = []
        for row in uncapped:
            target = remaining_target * row["linear_allocation_weight"] / weight_total
            cap = safe_number(row.get("linear_effective_cap")) or 0.0
            if target > cap + 1e-9:
                row["linear_target_mid"] = cap
                row["linear_cap_applied"] = max(0.0, row["linear_target_mid_before_caps"] - cap)
                row["linear_cap_reason"] = row.get("linear_effective_cap_reason") or "Cap applied"
                newly_capped.append(row)
                capped_allocated += cap
            else:
                provisional.append((row, target))
        if not newly_capped:
            for row, target in provisional:
                row["linear_target_mid"] = target
                row["linear_cap_reason"] = "—"
            break
        remaining_target = max(0.0, target_total - capped_allocated)
        uncapped = [row for row in uncapped if row not in newly_capped]
    return sum(safe_number(row.get("linear_target_mid")) or 0.0 for row in rows)


def _reset_linear_bootstrap_diagnostics(row):
    row.update({
        "capital_constrained_execution": False,
        "bootstrap_execution_applied": False,
        "bootstrap_priority": None,
        "bootstrap_minimum_shares": None,
        "bootstrap_minimum_amount": None,
        "bootstrap_target_high_override": False,
        "bootstrap_original_target_gap_amount": None,
    })


def _is_linear_bootstrap_intention(row, buy_actions):
    return (
        row.get("action") in buy_actions
        and row.get("action_amount_direction") == "add"
        and (safe_number(row.get("target_weight_mid")) or 0.0) > 0.0
        and (safe_number(row.get("current_position_weight")) or 0.0) < (safe_number(row.get("target_weight_low")) or 0.0)
        and (safe_number(row.get("target_gap_amount")) or 0.0) > 0.0
        and (safe_number(row.get("linear_allocation_score")) or 0.0) > 0.0
        and not row.get("rating_guardrail_applied")
        and not row.get("extension_guardrail_applied")
        and (safe_number(row.get("current_price")) or 0.0) > 0.0
    )


def _linear_bootstrap_minimum_lot(current_price, minimum_trade_amount):
    price_decimal = _finite_decimal(current_price)
    if price_decimal is None or price_decimal <= 0:
        return None
    minimum_trade_decimal = _finite_decimal(minimum_trade_amount) or Decimal("0")
    minimum_shares = 1
    if minimum_trade_decimal > 0:
        minimum_shares = max(
            1,
            int((minimum_trade_decimal / price_decimal).to_integral_value(rounding=ROUND_CEILING)),
        )
    return minimum_shares, _whole_share_amount(minimum_shares, current_price)


def _linear_bootstrap_candidates(bootstrap_intentions, minimum_trade_amount):
    candidates = []
    minimum_trade_decimal = _finite_decimal(minimum_trade_amount) or Decimal("0")
    for row in bootstrap_intentions:
        desired_share_count = int(row.get("desired_share_count") or 0)
        desired_amount_decimal = _finite_decimal(row.get("desired_whole_share_amount")) or Decimal("0")
        blocked_by_one_share = desired_share_count < 1
        blocked_by_configured_minimum = (
            minimum_trade_decimal > 0
            and desired_amount_decimal > 0
            and desired_amount_decimal < minimum_trade_decimal
        )
        if not blocked_by_one_share and not blocked_by_configured_minimum:
            continue
        minimum_lot = _linear_bootstrap_minimum_lot(row.get("current_price"), minimum_trade_amount)
        if minimum_lot is None:
            continue
        if row.get('linear_model_version') == LINEAR_MODEL_V2:
            total = safe_number(row.get('total_portfolio_value')) or 0.0
            projected = ((safe_number(row.get('current_position_market_value')) or 0.0) + minimum_lot[1])
            if total <= 0 or projected / total * 100.0 > (safe_number(row.get('target_weight_mid')) or 0.0) + 1e-9:
                continue
        candidates.append((row, *minimum_lot))
    candidates.sort(key=lambda item: (
        -(safe_number(item[0].get("target_weight_mid")) or 0.0),
        -(safe_number(item[0].get("linear_allocation_score")) or 0.0),
        -(safe_number(item[0].get("expected_cagr")) or 0.0),
        item[0].get("symbol") or "",
    ))
    return candidates


def _apply_linear_bootstrap_execution(bootstrap_candidates, total_portfolio_value, available_buy_budget, buy_actions):
    if not any(amount <= available_buy_budget + 1e-9 for _, _, amount in bootstrap_candidates):
        return None

    total = safe_number(total_portfolio_value) or 0.0
    remaining_budget = available_buy_budget
    positions_funded = 0
    amount_funded = 0.0
    unfunded_candidate_count = 0
    for priority, (row, minimum_shares, minimum_amount) in enumerate(bootstrap_candidates, start=1):
        row["capital_constrained_execution"] = True
        row["bootstrap_priority"] = priority
        row["bootstrap_minimum_shares"] = minimum_shares
        row["bootstrap_minimum_amount"] = minimum_amount
        row["bootstrap_original_target_gap_amount"] = safe_number(row.get("target_gap_amount")) or 0.0
        if minimum_amount <= remaining_budget + 1e-9:
            action = row.get("desired_action") if row.get("desired_action") in buy_actions else "Add"
            row["action"] = action
            row["executable_action"] = action
            row["action_priority"] = ACTION_PLAN_ACTION_PRIORITY.get(action, 99)
            row["action_amount_direction"] = "add"
            row["suggested_share_count"] = minimum_shares
            row["executable_action_amount"] = minimum_amount
            row["unfunded_share_count"] = 0
            row["unfunded_action_amount"] = 0.0
            row["funding_status"] = "Bootstrap priority funded"
            row["bootstrap_execution_applied"] = True
            projected_weight = (
                ((safe_number(row.get("current_position_market_value")) or 0.0) + minimum_amount)
                / total * 100.0
                if total > 0.0 else 0.0
            )
            row["bootstrap_target_high_override"] = projected_weight > (safe_number(row.get("target_weight_high")) or 0.0) + 1e-9
            remaining_budget = max(0.0, remaining_budget - minimum_amount)
            positions_funded += 1
            amount_funded += minimum_amount
        else:
            row["desired_action"] = row.get("desired_action") or "Add"
            row["action"] = "Watch"
            row["executable_action"] = "Watch"
            row["action_priority"] = ACTION_PLAN_ACTION_PRIORITY.get("Watch", 99)
            row["action_amount_direction"] = "none"
            row["suggested_share_count"] = 0
            row["executable_action_amount"] = 0.0
            row["unfunded_share_count"] = minimum_shares
            row["unfunded_action_amount"] = minimum_amount
            row["funding_status"] = "Bootstrap minimum lot unfunded"
            unfunded_candidate_count += 1

    total_add_demand = sum(amount for _, _, amount in bootstrap_candidates)
    return {
        "bootstrap_execution_active": True,
        "bootstrap_candidate_count": len(bootstrap_candidates),
        "bootstrap_positions_funded": positions_funded,
        "bootstrap_amount_funded": amount_funded,
        "bootstrap_unfunded_candidate_count": unfunded_candidate_count,
        "total_add_demand": total_add_demand,
        "funded_add_amount": amount_funded,
        "unfunded_add_demand": total_add_demand - amount_funded,
    }


def _apply_linear_cash_constrained_execution_layer(rows, total_portfolio_value, cash_like_available, settings, dynamic_reserve_pct=None, manual_execution=False):
    total = safe_number(total_portfolio_value) or 0.0
    cash_available = safe_number(cash_like_available) or 0.0
    minimum_cash_reserve_amount = total * (safe_number(settings.get("action_min_cash_unallocated_target")) or 0.0) / 100.0
    effective_reserve_pct = safe_number(dynamic_reserve_pct)
    if effective_reserve_pct is None:
        effective_reserve_pct = safe_number(settings.get("action_min_cash_unallocated_target")) or 0.0
    effective_reserve_pct = _clamp(effective_reserve_pct, 0.0, 100.0)
    paper_floor = settings.get("paper_cash_buffer_usd", 0.0)
    minimum_cash_reserve_amount = max(minimum_cash_reserve_amount, paper_floor)
    target_reserve_amount = max(total * effective_reserve_pct / 100.0, paper_floor)
    buy_actions = {"Strong Add", "Add", "Starter Buy"}
    sell_trim_actions = {"Sell", "Strong Sell", "Trim", "Strong Trim"}
    min_trade = safe_number(settings.get("action_min_executable_trade_amount")) or 0.0
    executable_sell_trim_proceeds = 0.0
    bootstrap_intentions = []
    for row in rows:
        _reset_linear_bootstrap_diagnostics(row)
        if row.get('allocation_execution_blocked'):
            row.update(desired_share_count=0, desired_whole_share_amount=0.0, suggested_share_count=0,
                       executable_action_amount=0.0, unfunded_action_amount=0.0, unfunded_share_count=0,
                       executable_action='Watch / Pending Allocation', funding_status='Pending allocation data')
            continue
        if manual_execution and row.get("manual_trigger_blocked"):
            row["desired_share_count"] = 0
            row["desired_whole_share_amount"] = 0.0
            row["suggested_share_count"] = 0
            row["executable_action_amount"] = 0.0
            row["unfunded_action_amount"] = 0.0
            row["unfunded_share_count"] = 0
            row["executable_action"] = "Watch" if row.get("recommended_action") in buy_actions else "Hold"
            row["funding_status"] = "Manual trigger waiting" if row.get("manual_trigger_status") == "waiting" else "Price unavailable"
            continue
        if not has_usable_action_plan_price(row):
            row["executable_action_amount"] = 0.0
            row["unfunded_action_amount"] = 0.0
            row["unfunded_share_count"] = 0
            row["funding_status"] = "Price refresh required"
            continue
        if _is_linear_bootstrap_intention(row, buy_actions):
            bootstrap_intentions.append(row)
        _prepare_whole_share_execution(row)
        row["executable_action_amount"] = 0.0
        row["unfunded_action_amount"] = 0.0
        row["unfunded_share_count"] = 0
        if row.get("minimum_trade_size_blocked"):
            row["funding_status"] = row.get("funding_status") or "Below one-share minimum"
        elif row.get("whole_share_diagnostic_reason") and row.get("action_amount_direction") == "none":
            row["funding_status"] = row.get("funding_status") or "No executable action"
        elif row.get("action") in sell_trim_actions:
            executable = max(0.0, safe_number(row.get("action_amount")) or 0.0)
            if row.get("action_amount_direction") == "trim" and 0.0 < executable < min_trade:
                _mark_minimum_trade_amount_non_executable(row, "Hold")
                continue
            row["executable_action_amount"] = executable
            row["funding_status"] = "Generates proceeds" if executable > 0 else "No funding needed"
            executable_sell_trim_proceeds += executable
        elif row.get("action") in buy_actions and row.get("desired_share_count", 0) > 0:
            row["funding_status"] = "Unfunded / Watch"
        elif row.get("action") == "Watch / Extended" and row.get("target_gap_amount", 0.0) > 0:
            row["funding_status"] = "Extension guardrail"
        elif row.get("action") == "Watch / Rating Guardrail" and row.get("target_gap_amount", 0.0) > 0:
            row["funding_status"] = "Rating blocks add"
        elif row.get("action") in {"Watch", "Watch / Underweight", "Hold / Overweight"} and row.get("target_gap_amount", 0.0) > 0:
            row["funding_status"] = "No executable add"
        else:
            row["funding_status"] = "No funding needed"
    projected_cash_before_buys = cash_available + executable_sell_trim_proceeds
    available_buy_budget = max(0.0, projected_cash_before_buys - target_reserve_amount)
    available_buy_budget_before_manual_reservations = available_buy_budget
    reserve_shortfall = max(0.0, target_reserve_amount - projected_cash_before_buys)
    reserve_excess = max(0.0, projected_cash_before_buys - target_reserve_amount)
    manual_reservation_summary = {}
    if manual_execution:
        reservation_rows = [row for row in rows if (safe_number(row.get("requested_reservation")) or 0.0) > 0]
        for row in reservation_rows:
            gap_amount = safe_number(row.get("planned_purchase_amount_at_trigger")) or 0.0
            gap_score = min(gap_amount / total / 0.05, 1.0) if total > 0 else 0.0
            row["linear_action_priority"] = (
                (safe_number(row.get("linear_allocation_score")) or 0.0) * 0.50
                + gap_score * 0.20
                + (safe_number(row.get("linear_expected_cagr_score")) or 0.0) * 0.20
                + (safe_number(row.get("linear_core_net_score")) or 0.0) * 0.10
            )
            row["funding_priority_score"] = row["linear_action_priority"]
        reservation_rows.sort(key=lambda row: (
            -(safe_number(row.get("linear_action_priority")) or 0.0),
            -(safe_number(row.get("linear_allocation_score")) or 0.0),
            -(safe_number(row.get("expected_cagr")) or 0.0),
            -(safe_number(row.get("upside")) or 0.0),
            row.get("symbol") or "",
        ))
        remaining_reservable = available_buy_budget
        remaining_current_cash_like = min(available_buy_budget, max(0.0, cash_available - target_reserve_amount))
        for row in reservation_rows:
            requested = safe_number(row["requested_reservation"]) or 0.0
            fulfilled = min(requested, remaining_reservable)
            from_current_cash_like = min(fulfilled, remaining_current_cash_like)
            row["fulfilled_reservation"] = fulfilled
            row["unfulfilled_reservation"] = max(0.0, requested - fulfilled)
            row["fulfilled_reservation_from_current_cash_like"] = from_current_cash_like
            row["fulfilled_reservation_from_projected_proceeds"] = max(0.0, fulfilled - from_current_cash_like)
            remaining_reservable = max(0.0, remaining_reservable - fulfilled)
            remaining_current_cash_like = max(0.0, remaining_current_cash_like - from_current_cash_like)
        requested_total = sum(safe_number(row.get("requested_reservation")) or 0.0 for row in rows)
        fulfilled_total = sum(safe_number(row.get("fulfilled_reservation")) or 0.0 for row in rows)
        available_buy_budget = remaining_reservable
        manual_reservation_summary = {
            "available_buy_budget_before_manual_reservations": available_buy_budget_before_manual_reservations,
            "requested_reservations": requested_total,
            "fulfilled_reservations": fulfilled_total,
            "unfulfilled_reservations": max(0.0, requested_total - fulfilled_total),
            "fulfilled_reservations_from_current_cash_like": sum(safe_number(row.get("fulfilled_reservation_from_current_cash_like")) or 0.0 for row in rows),
            "fulfilled_reservations_from_projected_proceeds": sum(safe_number(row.get("fulfilled_reservation_from_projected_proceeds")) or 0.0 for row in rows),
            "blocked_buy_planned_amount": sum(
                safe_number(row.get("planned_action_amount")) or 0.0 for row in rows
                if row.get("manual_trigger_blocked") and row.get("recommended_action") in buy_actions
            ),
        }
    buy_candidates = [
        row for row in rows
        if row.get("action") in buy_actions
        and row.get("action_amount_direction") == "add"
        and row.get("desired_share_count", 0) > 0
        and has_usable_action_plan_price(row)
        and not (manual_execution and row.get("manual_trigger_blocked"))
    ]
    # The dynamic reserve is the default funding limit. A fully attractive,
    # executable Buy/Strong Buy add may draw cash below it, but never below the
    # configured minimum cash floor. Waiting triggers and other buy ideas do not
    # release the reserve. Keep unfulfilled manual reservations out of this pool.
    qualifying_buy_candidates = [
        row for row in buy_candidates
        if _linear_qualifies_for_reserve_release(row, settings, min_trade)
    ]
    qualifying_ids = {id(row) for row in qualifying_buy_candidates}
    qualifying_demand = sum(row["desired_whole_share_amount"] for row in qualifying_buy_candidates)
    unfulfilled_reservations = max(0.0, safe_number(manual_reservation_summary.get("unfulfilled_reservations")) or 0.0)
    reservation_holdback = min(
        unfulfilled_reservations,
        max(0.0, projected_cash_before_buys - minimum_cash_reserve_amount - available_buy_budget
            - (safe_number(manual_reservation_summary.get("fulfilled_reservations")) or 0.0)),
    )
    release_capacity = max(
        0.0,
        projected_cash_before_buys - minimum_cash_reserve_amount - available_buy_budget
        - (safe_number(manual_reservation_summary.get("fulfilled_reservations")) or 0.0)
        - reservation_holdback,
    )
    opportunity_release_budget = min(release_capacity, qualifying_demand)
    for row in buy_candidates:
        gap_score = min((row["desired_whole_share_amount"] / total / 0.05), 1.0) if total > 0 else 0.0
        row["linear_action_priority"] = (
            (safe_number(row.get("linear_allocation_score")) or 0.0) * 0.50
            + gap_score * 0.20
            + (safe_number(row.get("linear_expected_cagr_score")) or 0.0) * 0.20
            + (safe_number(row.get("linear_core_net_score")) or 0.0) * 0.10
        )
        row["funding_priority_score"] = row["linear_action_priority"]
    remaining_base_budget = available_buy_budget
    remaining_release_budget = opportunity_release_budget
    sorted_candidates = sorted(buy_candidates, key=lambda row: (id(row) not in qualifying_ids, -(safe_number(row.get("linear_action_priority")) or 0.0), -(safe_number(row.get("linear_allocation_score")) or 0.0), -(safe_number(row.get("expected_cagr")) or 0.0), -(safe_number(row.get("upside")) or 0.0), row.get("symbol") or ""))
    for row in sorted_candidates:
        desired_shares = int(row.get("desired_share_count") or 0)
        price = safe_number(row.get("current_price"))
        qualified = id(row) in qualifying_ids
        affordable_shares = whole_shares_for_amount(
            remaining_base_budget + (remaining_release_budget if qualified else 0.0), price,
        )
        funded_shares = min(desired_shares, affordable_shares)
        amount = _whole_share_amount(funded_shares, price)
        below_minimum_trade_amount = 0.0 < amount < min_trade
        if below_minimum_trade_amount:
            funded_shares = 0
            amount = 0.0
        unfunded_shares = max(0, desired_shares - funded_shares)
        row["suggested_share_count"] = funded_shares
        row["executable_action_amount"] = amount
        row["unfunded_share_count"] = unfunded_shares
        row["unfunded_action_amount"] = _whole_share_amount(unfunded_shares, price)
        row["funding_status"] = "Fully funded" if funded_shares == desired_shares and desired_shares > 0 else ("Partially funded" if funded_shares > 0 else "Unfunded / Watch")
        if below_minimum_trade_amount:
            _mark_minimum_trade_amount_non_executable(row, "Watch")
        if qualified:
            from_release = min(remaining_release_budget, amount)
            remaining_release_budget = max(0.0, remaining_release_budget - from_release)
            remaining_base_budget = max(0.0, remaining_base_budget - (amount - from_release))
        else:
            remaining_base_budget = max(0.0, remaining_base_budget - amount)
    opportunity_release_used = opportunity_release_budget - remaining_release_budget
    total_available_buy_budget = available_buy_budget + opportunity_release_budget
    total_add_demand = sum(row.get("desired_whole_share_amount", 0.0) for row in buy_candidates)
    funded_add_amount = sum(row.get("executable_action_amount", 0.0) for row in buy_candidates)
    unfunded_add_demand = sum(row.get("unfunded_action_amount", 0.0) for row in buy_candidates)
    bootstrap_execution_active = False
    bootstrap_candidate_count = 0
    bootstrap_positions_funded = 0
    bootstrap_amount_funded = 0.0
    bootstrap_unfunded_candidate_count = 0
    if available_buy_budget > 0.0 and funded_add_amount <= 1e-9:
        bootstrap_candidates = _linear_bootstrap_candidates(bootstrap_intentions, min_trade)
        bootstrap_candidate_row_ids = {id(row) for row, _, _ in bootstrap_candidates}
        preserved_normal_unfunded_demand = sum(
            safe_number(row.get("unfunded_action_amount")) or 0.0
            for row in buy_candidates
            if id(row) not in bootstrap_candidate_row_ids
        )
        bootstrap_result = _apply_linear_bootstrap_execution(
            bootstrap_candidates,
            total,
            available_buy_budget,
            buy_actions,
        )
        if bootstrap_result is not None:
            bootstrap_execution_active = bootstrap_result["bootstrap_execution_active"]
            bootstrap_candidate_count = bootstrap_result["bootstrap_candidate_count"]
            bootstrap_positions_funded = bootstrap_result["bootstrap_positions_funded"]
            bootstrap_amount_funded = bootstrap_result["bootstrap_amount_funded"]
            bootstrap_unfunded_candidate_count = bootstrap_result["bootstrap_unfunded_candidate_count"]
            total_add_demand = bootstrap_result["total_add_demand"] + preserved_normal_unfunded_demand
            funded_add_amount = bootstrap_result["funded_add_amount"]
            unfunded_add_demand = bootstrap_result["unfunded_add_demand"] + preserved_normal_unfunded_demand
    protected_cash_after_release = max(
        0.0,
        projected_cash_before_buys - total_available_buy_budget
        - (safe_number(manual_reservation_summary.get("fulfilled_reservations")) or 0.0),
    )
    for row in rows:
        executable = safe_number(row.get("executable_action_amount")) or 0.0
        row["action_amount"] = executable
        row["action_amount_label"] = _format_action_amount_label(row.get("action_amount_direction"), executable)
        row["available_buy_budget"] = total_available_buy_budget
        row["total_add_demand"] = total_add_demand
        row["funded_add_amount"] = funded_add_amount
        row["unfunded_add_demand"] = unfunded_add_demand
        row["executable_sell_trim_proceeds"] = executable_sell_trim_proceeds
        row["minimum_cash_reserve_amount"] = minimum_cash_reserve_amount
        row["target_reserve_amount"] = target_reserve_amount
        row["current_cash_unallocated"] = cash_available
        row["projected_cash_before_buys"] = projected_cash_before_buys
        row["reserve_shortfall"] = reserve_shortfall
        row["reserve_excess"] = reserve_excess
        row["cash_available_for_linear_buys"] = total_available_buy_budget
        row["opportunity_release_budget"] = opportunity_release_budget
        row["opportunity_release_used"] = opportunity_release_used
        row["protected_cash_after_release"] = protected_cash_after_release
        if manual_execution:
            row["available_buy_budget_before_manual_reservations"] = available_buy_budget_before_manual_reservations
        _mark_unfunded_add_as_watch(row)
    result = {
        "available_buy_budget": total_available_buy_budget,
        "cash_available_for_linear_buys": total_available_buy_budget,
        "opportunity_release_budget": opportunity_release_budget,
        "opportunity_release_used": opportunity_release_used,
        "qualifying_buy_demand": qualifying_demand,
        "qualifying_buy_count": len(qualifying_buy_candidates),
        "protected_cash_after_release": protected_cash_after_release,
        "reservation_holdback": reservation_holdback,
        "total_add_demand": total_add_demand,
        "funded_add_amount": funded_add_amount,
        "unfunded_add_demand": unfunded_add_demand,
        "executable_sell_trim_proceeds": executable_sell_trim_proceeds,
        "minimum_cash_reserve_amount": minimum_cash_reserve_amount,
        "target_reserve_amount": target_reserve_amount,
        "current_cash_unallocated": cash_available,
        "projected_cash_before_buys": projected_cash_before_buys,
        "reserve_shortfall": reserve_shortfall,
        "reserve_excess": reserve_excess,
        "bootstrap_execution_active": bootstrap_execution_active,
        "bootstrap_candidate_count": bootstrap_candidate_count,
        "bootstrap_positions_funded": bootstrap_positions_funded,
        "bootstrap_amount_funded": bootstrap_amount_funded,
        "bootstrap_unfunded_candidate_count": bootstrap_unfunded_candidate_count,
    }
    if manual_execution:
        result.update(manual_reservation_summary)
        result["remaining_buy_budget"] = max(0.0, total_available_buy_budget - funded_add_amount)
    return result



def _linear_action_amount_fields(action, target_mid, target_high, total_portfolio_value, market_value):
    total = safe_number(total_portfolio_value)
    market = safe_number(market_value) or 0.0
    mid = safe_number(target_mid)
    high = safe_number(target_high)
    direction = "none"
    target_gap_amount = 0.0
    action_amount_to_mid = None
    if total is not None and total > 0 and mid is not None:
        target_mid_value = total * mid / 100.0
        action_amount_to_mid = abs(target_mid_value - market)
        if action in {"Strong Add", "Add", "Starter Buy"}:
            direction = "add"
            target_gap_amount = max(0.0, target_mid_value - market)
        elif action in {"Strong Trim", "Trim"}:
            direction = "trim"
            target_high_value = total * (high if high is not None else mid) / 100.0
            target_gap_amount = max(0.0, market - target_high_value)
        elif action in {"Sell", "Strong Sell"}:
            direction = "sell"
            target_high_value = total * (high if high is not None else 0.0) / 100.0
            target_gap_amount = max(0.0, market - target_high_value)
    elif action in {"Sell", "Strong Sell"} and market > 0:
        direction = "sell"
        target_gap_amount = market
        action_amount_to_mid = market
    return {
        "target_gap_amount": target_gap_amount,
        "raw_action_amount": target_gap_amount,
        "action_amount": target_gap_amount,
        "action_amount_label": _format_action_amount_label(direction, target_gap_amount),
        "action_amount_direction": direction,
        "action_amount_to_mid": action_amount_to_mid,
    }


def _linear_action_compatibility_fields():
    """Keep shared row consumers safe without exposing unused Linear triggers."""
    return {
        "trigger_price": None,
        "trigger_direction": None,
        "relevant_trigger_price": None,
        "relevant_trigger_type": None,
        "distance_to_trigger_percent": None,
        "distance_to_relevant_trigger_percent": None,
        "distance_to_relevant_trigger_label": None,
        "trigger_breakdown": None,
    }


def _linear_position_status(current_weight, target_low, target_high, target_mid):
    if current_weight is None:
        return "UNKNOWN_WEIGHT"
    if target_mid <= 0 and current_weight > 0:
        return "ZERO_TARGET_OWNED"
    if current_weight < target_low:
        return "BELOW_TARGET"
    if current_weight > target_high:
        return "ABOVE_TARGET"
    return "INSIDE_TARGET"


def _linear_action_explanation(row):
    if row.get('allocation_execution_blocked'):
        return 'Allocation data is pending; no executable recommendation is generated. ' + (row.get('allocation_details') or {}).get('reason', '')
    action = row.get("action") or "Re-evaluate"
    position_status = row.get("position_status")
    if (row.get("manual_trigger_status") == "eligible"
            and row.get("recommended_action") in MANUAL_EXECUTION_BUY_ACTIONS | {"Trim", "Strong Trim"}
            and (safe_number(row.get("target_gap_amount")) or 0.0) <= 0):
        return "At the verified price, the current position has no additional executable gap to the target band."
    if row.get("bootstrap_execution_applied"):
        override_note = " This minimum-lot purchase temporarily exceeds Target High." if row.get("bootstrap_target_high_override") else ""
        return (
            "The theoretical Add was below normal executable sizing, so capital-constrained execution funded one minimum executable lot."
            + override_note
        )
    if row.get("capital_constrained_execution"):
        return (
            "The theoretical Add was below normal executable sizing, but its ranked minimum executable bootstrap lot was not funded "
            "from the remaining post-reserve buy budget."
        )
    if action == "Watch / Rating Guardrail":
        return "The position is below its Linear target band, but the current rating prevents an Add action."
    if action == "Watch / Extended":
        return "The position is below its Linear target band, but the high Extension Risk guardrail prevents an Add action."
    if action == "Watch" and row.get("desired_action") == "Add":
        return "The position is below its Linear target band, but no executable Add is currently funded."
    if action == "Add":
        return "Current weight is below the Linear target band, so the position is eligible to add toward the target midpoint."
    if action == "Hold" and position_status == "INSIDE_TARGET":
        return "Current weight is inside the Linear target band, so no allocation change is required."
    if action == "Trim":
        return "Current weight is above the Linear target band, so the position is eligible to trim toward the target midpoint."
    if action == "Sell":
        if str(row.get("rating") or "").strip() in {"Sell", "Strong Sell"}:
            return "The current rating requires a full exit under the Linear Allocation sell rule."
        return "The final Linear target is zero while the position is owned, so the position is marked Sell."
    if position_status == "BELOW_TARGET":
        return "Current weight is below the Linear target band, but no executable allocation change is currently available."
    if position_status == "ABOVE_TARGET":
        return "Current weight is above the Linear target band, but no executable allocation change is currently available."
    return "The final action is the executable result produced by the current Linear Allocation calculation."


def _linear_detail_diagnostics(row):
    cap_amount = safe_number(row.get("linear_cap_applied")) or 0.0
    result = {
        "linear_explanation": _linear_action_explanation(row),
        "linear_target_breakdown": {
            "linear_score": row.get("linear_allocation_score"),
            "target_before_caps": row.get("linear_target_mid_before_caps"),
            "cap_applied": cap_amount > 1e-9,
            "cap_amount": cap_amount,
            "cap_reason": row.get("linear_cap_reason") if cap_amount > 1e-9 else "—",
            "target_after_cap_low": row.get("pre_reserve_target_low"),
            "target_after_cap_mid": row.get("pre_reserve_target_mid"),
            "target_after_cap_high": row.get("pre_reserve_target_high"),
            "reserve_scale_factor": row.get("reserve_scale_factor"),
            "final_target_low": row.get("final_target_low"),
            "final_target_mid": row.get("final_target_mid"),
            "final_target_high": row.get("final_target_high"),
            "bearish_confidence": row.get("bearish_confidence"),
            "bearish_cap_progress": row.get("bearish_cap_progress"),
            "bearish_cap_applied": row.get("bearish_cap_applied"),
        },
        "linear_score_breakdown": {
            "expected_cagr_score": row.get("linear_expected_cagr_score"),
            "upside_score": row.get("linear_upside_score"),
            "core_net_score": row.get("linear_core_net_score"),
            "potential_net_score": row.get("linear_potential_net_score"),
            "confidence_quality_score": row.get("linear_confidence_quality_score"),
            "weights_used": row.get("linear_weights_used"),
            "linear_score_before_penalty": row.get("linear_score_before_penalty"),
            "linear_score_after_penalty": row.get("linear_score_after_penalty"),
            "penalty_factor": row.get("linear_penalty_factor"),
            "penalties_applied": row.get("linear_penalties_applied"),
            "rating_bonus_factor": row.get("linear_rating_bonus_factor"),
            "rating_bonus_reason": row.get("linear_rating_bonus_reason"),
            "linear_score_before_min_threshold": row.get("linear_score_before_min_threshold"),
            "linear_min_score_threshold": row.get("linear_min_score_threshold"),
            "linear_min_score_threshold_applied": row.get("linear_min_score_threshold_applied"),
            "linear_min_score_threshold_reason": row.get("linear_min_score_threshold_reason"),
            "linear_score_before_frontier_boost": row.get("linear_score_before_frontier_boost"),
            "frontier_optionality_score": row.get("frontier_optionality_score"),
            "frontier_optionality_boost_factor": row.get("frontier_optionality_boost_factor"),
            "frontier_optionality_applied": row.get("frontier_optionality_applied"),
            "frontier_optionality_applied_reason": row.get("frontier_optionality_applied_reason"),
            "final_linear_score": row.get("final_linear_score"),
            "linear_score": row.get("linear_allocation_score"),
        },
        "linear_bootstrap_breakdown": {
            "capital_constrained_execution": bool(row.get("capital_constrained_execution")),
            "execution_applied": bool(row.get("bootstrap_execution_applied")),
            "priority": row.get("bootstrap_priority"),
            "minimum_shares": row.get("bootstrap_minimum_shares"),
            "minimum_amount": row.get("bootstrap_minimum_amount"),
            "target_high_override": bool(row.get("bootstrap_target_high_override")),
            "original_target_gap_amount": row.get("bootstrap_original_target_gap_amount"),
            "funded_amount": row.get("executable_action_amount") if row.get("bootstrap_execution_applied") else None,
            "funding_status": row.get("funding_status"),
        },
        "guardrails": {
            "rating": "Triggered" if row.get("rating_guardrail_applied") else "Not triggered",
            "extension_risk": "Triggered" if row.get("extension_guardrail_applied") else "Not triggered",
            "minimum_executable_trade": "Triggered" if row.get("minimum_trade_size_blocked_by_configured_minimum") else "Not triggered",
            "whole_share_minimum": "Triggered" if row.get("minimum_trade_size_blocked") and not row.get("minimum_trade_size_blocked_by_configured_minimum") else "Not triggered",
        },
    }
    if row.get('linear_model_version') == LINEAR_MODEL_V2:
        result['linear_score_breakdown'] = {
            **{key: row.get(key) for key in ('frontier_policy_version', 'frontier_optionality_score',
                'frontier_max_boost_pct', 'linear_score_before_frontier_boost',
                'frontier_optionality_boost_factor', 'frontier_optionality_applied',
                'frontier_optionality_applied_reason')},
            'model_version': LINEAR_MODEL_V2, 'linear_score': row.get('linear_allocation_score'),
            'price_basis': row.get('allocation_price_basis'),
            'analysis_version_id': row.get('analysis_version_id'),
            'components': (row.get('allocation_details') or {}).get('components', {}),
            'contributions': (row.get('allocation_details') or {}).get('contributions', {}),
            'inputs': (row.get('allocation_details') or {}).get('inputs', {}),
            'gates': (row.get('allocation_details') or {}).get('gates', []),
            'potential_status': (row.get('allocation_details') or {}).get('potential_status'),
            'linear_min_score_threshold': row.get('linear_min_score_threshold'),
            'allocation_power': row.get('linear_score_allocation_power'),
        }
        result['guardrails']['allocation_data'] = row.get('allocation_status')
    return result


def _linear_action_decision_path(row, action):
    if row.get('allocation_execution_blocked'):
        return [{'status': 'blocked', 'text': _linear_action_explanation(row)}]
    path = [{"status": "pass", "text": f"Rating is {row.get('rating') or 'Hold'}."}]
    current_weight = safe_number(row.get("current_position_weight"))
    target_low = safe_number(row.get("target_weight_low")) or 0.0
    target_high = safe_number(row.get("target_weight_high")) or 0.0
    target_mid = safe_number(row.get("target_weight_mid")) or 0.0
    owned_quantity = safe_number(row.get("owned_share_quantity"))
    has_position = abs(owned_quantity) > 0 if owned_quantity is not None else current_weight is not None and current_weight > 0
    if target_mid <= 0 and has_position:
        path.append({"status": "pass", "text": "Final target is zero while the position is owned."})
    elif current_weight is None:
        path.append({"status": "warning", "text": "Current position weight is unavailable; the target band action cannot be determined."})
    elif current_weight < target_low:
        path.append({"status": "pass", "text": "Current position is below the target band."})
    elif current_weight > target_high:
        path.append({"status": "pass", "text": "Current position is above the target band."})
    else:
        path.append({"status": "pass", "text": "Current position is inside the target band."})
    if action == "Watch / Rating Guardrail":
        path.append({"status": "warning", "text": "Rating guardrail blocks the buy-side action."})
    elif action == "Watch / Extended":
        extension_risk = safe_number(row.get("extension_risk"))
        threshold = safe_number(row.get("extension_guardrail_threshold"))
        if extension_risk is not None and threshold is not None:
            path.append({"status": "warning", "text": f"Extension Risk is {extension_risk:.1f}/5, at or above the configured threshold of {threshold:.1f}."})
    path.append({"status": "result", "text": f"Action = {action}."})
    return path


def _linear_stock_penalty_factor(item, core_net, potential_net, upside, rating, settings):
    factor = 1.0
    penalties = []

    def apply_penalty(setting_key, label):
        nonlocal factor
        penalty = _clamp(safe_number(settings.get(setting_key)) or 0.0, 0.0, 1.0)
        if penalty > 0:
            factor *= (1.0 - penalty)
            penalties.append({"key": setting_key, "label": label, "penalty": penalty})

    core_threshold = safe_number(settings.get("core_confidence_penalty_threshold"))
    if core_threshold is not None and core_net < core_threshold:
        apply_penalty("core_confidence_penalty", "Core confidence below threshold")

    upside_threshold = safe_number(settings.get("upside_penalty_threshold"))
    if upside_threshold is not None and upside is not None and upside < upside_threshold:
        apply_penalty("upside_penalty", "Upside below threshold")

    potential_threshold = safe_number(settings.get("potential_confidence_penalty_threshold"))
    if potential_threshold is not None and potential_net < potential_threshold:
        apply_penalty("potential_confidence_penalty", "Potential confidence below threshold")

    if settings.get("hold_rating_penalty_enabled", True) and str(rating or "").strip().lower() == "hold":
        apply_penalty("hold_rating_penalty", "Hold rating")

    if str(rating or "").strip().lower() == "speculative buy":
        apply_penalty("speculative_buy_rating_penalty", "Speculative Buy rating")

    return _clamp(factor, 0.0, 1.0), penalties


def _linear_rating_bonus_factor(rating, settings):
    if not settings.get("linear_rating_bonus_enabled", True):
        return 1.0, "Rating bonus disabled"
    normalized_rating = str(rating or "").strip().lower()
    if normalized_rating == "strong buy":
        bonus = _clamp(safe_number(settings.get("linear_strong_buy_rating_bonus")) or 0.0, 0.0, 1.0)
        return 1.0 + bonus, "Strong Buy rating bonus" if bonus > 0 else "No rating bonus"
    if normalized_rating == "buy":
        bonus = _clamp(safe_number(settings.get("linear_buy_rating_bonus")) or 0.0, 0.0, 1.0)
        return 1.0 + bonus, "Buy rating bonus" if bonus > 0 else "No rating bonus"
    return 1.0, "No rating bonus"


def is_linear_buy_action_allowed_for_rating(rating, settings):
    if not settings.get("linear_block_buy_actions_for_hold_rating", True):
        return True
    normalized_rating = str(rating or "").strip().casefold()
    return normalized_rating in {"strong buy", "buy", "speculative buy"}


def _linear_frontier_optionality_boost(score_before_boost, item, rating, settings):
    frontier_score = normalize_frontier_optionality_score(item.get("frontier_optionality_score"))
    score_before_boost = _clamp(safe_number(score_before_boost) or 0.0, 0.0, 1.0)
    max_boost_pct = _clamp(safe_number(settings.get("linear_frontier_optionality_max_boost_pct")) or 0.0, 0.0, 20.0)
    diagnostics = {
        "linear_score_before_frontier_boost": score_before_boost,
        "frontier_optionality_score": frontier_score,
        "frontier_optionality_boost_factor": 1.0,
        "frontier_optionality_applied": False,
        "frontier_optionality_applied_reason": "No Frontier Score",
    }
    if frontier_score <= 0.0:
        return score_before_boost, diagnostics
    if score_before_boost <= 0.0:
        diagnostics["frontier_optionality_applied_reason"] = "Linear Score before boost is zero"
        return score_before_boost, diagnostics
    if str(rating or "").strip().casefold() in {"sell", "strong sell"}:
        diagnostics["frontier_optionality_applied_reason"] = f"{rating} rating"
        return score_before_boost, diagnostics
    expected_cagr = safe_number(item.get("expected_cagr"))
    if expected_cagr is None or expected_cagr <= 0.0:
        diagnostics["frontier_optionality_applied_reason"] = "Expected CAGR is not positive"
        return score_before_boost, diagnostics
    upside = safe_number(item.get("upside"))
    if upside is None or upside <= 0.0:
        diagnostics["frontier_optionality_applied_reason"] = "Upside is not positive"
        return score_before_boost, diagnostics
    if item.get("final_scenario_stale"):
        diagnostics["frontier_optionality_applied_reason"] = "Final Scenario overlay is stale"
        return score_before_boost, diagnostics
    if max_boost_pct <= 0.0:
        diagnostics["frontier_optionality_applied_reason"] = "Configured max boost is zero"
        return score_before_boost, diagnostics

    boost_factor = 1.0 + (max_boost_pct / 100.0) * (frontier_score / 5.0)
    final_score = _clamp(score_before_boost * boost_factor, 0.0, 1.0)
    diagnostics.update({
        "frontier_optionality_boost_factor": boost_factor,
        "frontier_optionality_applied": final_score > score_before_boost,
        "frontier_optionality_applied_reason": "Applied" if final_score > score_before_boost else "Clamped at maximum Linear Score",
    })
    return final_score, diagnostics


def _linear_release_date_warning_details(release_date, warning_days, today=None):
    """Return display-only release-date warning metadata using the server's local date."""
    safe_warning_days = safe_number(warning_days)
    if safe_warning_days is None or safe_warning_days <= 0:
        return {"release_date_warning": False, "release_date_warning_days": 0, "release_date_days_until": None, "release_date_warning_reason": None}
    normalized_date = str(release_date or "").strip()
    try:
        parsed_date = date.fromisoformat(normalized_date)
    except (TypeError, ValueError):
        return {"release_date_warning": False, "release_date_warning_days": int(safe_warning_days), "release_date_days_until": None, "release_date_warning_reason": None}
    if parsed_date.isoformat() != normalized_date:
        return {"release_date_warning": False, "release_date_warning_days": int(safe_warning_days), "release_date_days_until": None, "release_date_warning_reason": None}
    days_until = (parsed_date - (today or date.today())).days
    is_near = 0 <= days_until <= safe_warning_days
    return {
        "release_date_warning": is_near,
        "release_date_warning_days": int(safe_warning_days),
        "release_date_days_until": days_until,
        "release_date_warning_reason": "Release date is within the configured warning window" if is_near else None,
    }


def block_stale_price_execution(rows):
    """Keep allocation intent visible only when no usable sizing price exists."""
    for row in rows or []:
        if row.get('allocation_execution_blocked'):
            continue
        if has_usable_action_plan_price(row):
            continue
        desired_action = row.get("desired_action") or row.get("action")
        if desired_action not in {"Strong Add", "Add", "Starter Buy", "Trim", "Strong Trim", "Sell", "Strong Sell", "Undetermined"}:
            continue
        if desired_action == "Undetermined":
            diagnostic = "Current position weight is unavailable; Add, Hold, or Trim cannot be determined until a current quote is received."
        else:
            diagnostic = "No usable market price is available; refresh the quote before execution."
        row.update({
            "desired_action": desired_action,
            "action": "Watch / Price Refresh",
            "executable_action": "Watch / Price Refresh",
            "action_priority": ACTION_PLAN_ACTION_PRIORITY.get("Watch / Price Refresh", 99),
            "action_amount_direction": "none",
            "suggested_share_count": 0,
            "executable_action_amount": 0.0,
            "action_amount": 0.0,
            "action_amount_label": "—",
            "funding_status": "Price refresh required",
            "price_refresh_required": True,
            "price_refresh_diagnostic": diagnostic,
            "reason": diagnostic,
            "action_amount_cash_note": diagnostic,
        })


def _compute_linear_action_plan_v2(candidates, total_portfolio_value, cash_like_available, settings, manual_triggers):
    config = validate_linear_settings_v2(settings.get('linear_settings_v2'))
    runtime = {**settings, 'linear_settings_v2': config,
               'linear_min_score_threshold': config['score_threshold'],
               'linear_score_allocation_power': config['allocation_power'],
               'linear_reserve_benchmark_yield_pct': config['reserve_benchmark_yield_pct'],
               'linear_min_equity_excess_cagr_pct': config['min_equity_excess_cagr_pct'],
               'linear_full_attractiveness_equity_excess_cagr_pct': config['full_equity_excess_cagr_pct'],
               'linear_max_reserve_pct': config['max_reserve_pct'],
               'linear_block_buy_actions_for_hold_rating': True}
    evaluations = [evaluate_linear_v2(item, settings=config, rating_settings=settings.get('rating_settings_v2'),
                                      frontier_max_boost_pct=settings.get('linear_frontier_optionality_max_boost_pct', 10.0))
                   for item in candidates]
    protected = 0.0
    account_blocked = False
    for item, evaluation in zip(candidates, evaluations):
        if evaluation['status'] != 'pending_data':
            continue
        owned = abs(safe_number(item.get('owned_share_quantity')) or 0) > 0
        weight = safe_number(item.get('current_position_weight'))
        if owned and (weight is None or not math.isfinite(weight) or weight < 0):
            account_blocked = True
        elif owned:
            protected += weight
    account_blocked = account_blocked or protected > 100
    allocation = allocate_linear_v2(evaluations, settings=config, target_total=max(0.0, 100.0 - protected))
    total_weight = sum(item['allocation_weight'] for item in allocation)
    rows = []
    for item, evaluation in zip(candidates, allocation):
        values = evaluation['inputs']
        score = evaluation['score']
        before_cap = ((100.0 - min(100.0, protected)) * evaluation['allocation_weight'] / total_weight
                      if total_weight > 0 else 0.0)
        target = evaluation['target_before_reserve']
        row = {**item, 'mode': 'linear', 'linear_model_version': LINEAR_MODEL_V2,
               'allocation_status': evaluation['status'], 'allocation_details': evaluation,
               'allocation_price_basis': item.get('current_price'),
               'allocation_execution_blocked': account_blocked or evaluation['status'] == 'pending_data',
               'rating': evaluation['rating'], 'rating_details': evaluation['rating_details'],
               'expected_price': item.get('expected_price_effective', item.get('expected_price')),
               'expected_cagr': values.get('expected_cagr_pct'),
               'upside': ((item.get('expected_price_effective', item.get('expected_price')) / item['current_price'] - 1) * 100)
                         if values else None,
               **{key: evaluation[key] for key in ('frontier_policy_version', 'frontier_optionality_score',
                   'frontier_max_boost_pct', 'linear_score_before_frontier_boost',
                   'frontier_optionality_boost_factor', 'frontier_optionality_applied',
                   'frontier_optionality_applied_reason')},
               'linear_allocation_score': score, 'final_linear_score': score,
               'linear_expected_cagr_score': evaluation['components'].get('expected_price_cagr'),
               'linear_core_net_score': evaluation['components'].get('core_net_support'),
               'linear_min_score_threshold': config['score_threshold'],
               'linear_score_allocation_power': config['allocation_power'],
               'linear_allocation_weight': evaluation['allocation_weight'],
               'linear_allocation_score_input': max(0.0, (score or 0) - config['score_threshold']),
               'linear_total_powered_score': total_weight,
               'linear_target_mid_before_caps': before_cap, 'linear_target_mid': target,
               'linear_effective_cap': evaluation.get('cap'),
               'linear_effective_cap_reason': evaluation.get('cap_reason'),
               'linear_cap_applied': max(0.0, before_cap - target),
               'linear_cap_reason': ('Speculative Buy combined limit' if evaluation['group_cap_applied']
                                     else evaluation.get('cap_reason')),
               'speculative_group_cap_applied': evaluation['group_cap_applied'],
               'total_portfolio_value': total_portfolio_value}
        row.setdefault('current_position_weight', 0.0)
        row.setdefault('current_position_market_value', 0.0)
        row.update(_linear_release_date_warning_details(row.get('release_date'), settings.get('linear_release_date_warning_days')))
        rows.append(row)
    result = _finish_linear_action_plan(rows, candidates, total_portfolio_value, cash_like_available,
                                        runtime, 100.0, manual_triggers)
    for collection in (result['rows'], (result.get('manual_execution') or {}).get('rows', [])):
        for row in collection:
            if row['allocation_status'] == 'pending_data':
                # Null describes unavailable targets; zero would misleadingly imply a liquidation target.
                for key in ('target_weight_low', 'target_weight_mid', 'target_weight_high',
                            'linear_target_weight_low', 'linear_target_weight_mid', 'linear_target_weight_high',
                            'final_target_low', 'final_target_mid', 'final_target_high', 'linear_target_mid'):
                    row[key] = None
                row['position_status'] = 'PENDING_ALLOCATION_DATA'
                row['position_gap_to_mid'] = None
            row.update(_linear_detail_diagnostics(row))
    summaries = [result['summary']]
    if 'manual_execution' in result:
        summaries.append(result['manual_execution']['summary'])
    for summary in summaries:
        summary.update(linear_model_version=LINEAR_MODEL_V2,
                       eligible_stock_count=sum(1 for r in rows if r['allocation_details'].get('eligible')),
                       pending_allocation_data_symbols=[r['symbol'] for r in rows if r['allocation_status'] == 'pending_data'],
                       allocation_account_blocked=account_blocked, protected_pending_exposure_pct=protected,
                       total_unallocated_target_pct=max(0.0, 100.0 - protected - summary['final_total_target_mid']),
                       cap_residual_target_pct=max(0.0, 100.0 - protected - summary['pre_reserve_total_target_mid']),
                       speculative_group_target_pct=sum(r['target_weight_mid'] or 0 for r in result['rows'] if r['rating'] == 'Speculative Buy'))
    return result


def compute_linear_action_plan(candidates, total_portfolio_value, cash_like_available, settings, manual_triggers=None):
    if settings.get('linear_settings_v2') is not None or any(
            item.get('score_methodology') == FIVE_YEAR_OUTCOME_V2 for item in candidates):
        return _compute_linear_action_plan_v2(candidates, total_portfolio_value, cash_like_available,
                                              settings, manual_triggers)
    target_total = safe_number(settings.get("linear_allocated_target_total_pct")) or 0.0
    weight_keys = ["linear_expected_cagr_weight", "linear_upside_weight", "linear_core_confidence_weight", "linear_potential_confidence_weight", "linear_confidence_quality_weight"]
    weight_total = sum(safe_number(settings.get(key)) or 0.0 for key in weight_keys)
    weights = {key: ((safe_number(settings.get(key)) or 0.0) / weight_total if weight_total > 0 else 0.0) for key in weight_keys}
    rows = []
    for item in candidates:
        expected_cagr = safe_number(item.get("expected_cagr"))
        upside = safe_number(item.get("upside"))
        core_net = safe_number(item.get("core_confidence_diff")) or 0.0
        potential_net = safe_number(item.get("potential_confidence_diff")) or 0.0
        expected_cagr_score = _linear_score_range(expected_cagr, settings["linear_min_expected_cagr"], settings["linear_full_expected_cagr"])
        upside_score = _linear_score_range(upside, settings["linear_min_upside"], settings["linear_full_upside"])
        core_net_score = _linear_score_range(core_net, settings["linear_min_core_net"], settings["linear_full_core_net"])
        potential_net_score = _linear_score_range(potential_net, settings["linear_min_potential_net"], settings["linear_full_potential_net"])
        confidence_quality_score = _linear_confidence_quality_score(item.get("core_bullish_confidence"), item.get("core_bearish_confidence"), item.get("potential_bullish_confidence"), item.get("potential_bearish_confidence"))
        score = (
            weights["linear_expected_cagr_weight"] * expected_cagr_score
            + weights["linear_upside_weight"] * upside_score
            + weights["linear_core_confidence_weight"] * core_net_score
            + weights["linear_potential_confidence_weight"] * potential_net_score
            + weights["linear_confidence_quality_weight"] * confidence_quality_score
        )
        score_before_penalty = score
        rating = item.get("rating") or item.get("bucket") or "Hold"
        penalty_factor, penalties_applied = _linear_stock_penalty_factor(item, core_net, potential_net, upside, rating, settings)
        score *= penalty_factor
        score_after_penalty = score
        rating_bonus_factor, rating_bonus_reason = _linear_rating_bonus_factor(rating, settings)
        score *= rating_bonus_factor
        score_before_min_threshold = score
        min_score_threshold = safe_number(settings.get("linear_min_score_threshold")) or 0.0
        min_score_threshold_applied = False
        min_score_threshold_reason = None
        if settings.get("linear_zero_target_if_expected_cagr_negative", True) and expected_cagr is not None and expected_cagr < 0:
            score = 0.0
            min_score_threshold_reason = "Negative expected CAGR guardrail"
        if settings.get("linear_zero_target_if_upside_negative", True) and upside is not None and upside < 0:
            score = 0.0
            min_score_threshold_reason = (
                "Negative expected CAGR and negative upside guardrails"
                if min_score_threshold_reason
                else "Negative upside guardrail"
            )
        if score < min_score_threshold:
            if score > 0.0:
                min_score_threshold_applied = True
                min_score_threshold_reason = "Score below configured minimum threshold"
            score = 0.0
        score_before_frontier_boost = _clamp(score, 0.0, 1.0)
        final_score, frontier_diagnostics = _linear_frontier_optionality_boost(
            score_before_frontier_boost,
            item,
            rating,
            settings,
        )
        row = {
            "mode": "linear",
            "symbol": item.get("symbol"),
            "company_name": item.get("company_name"),
            "rating": rating,
            "current_price": item.get("current_price"),
            "expected_price": item.get("expected_price"),
            "expected_cagr": expected_cagr,
            "effective_scenarios": item.get("effective_scenarios"),
            "effective_scenario_source": item.get("effective_scenario_source"),
            "uses_final_scenario_overlay": item.get("uses_final_scenario_overlay"),
            "final_scenario_stale": item.get("final_scenario_stale"),
            "upside": upside,
            "core_confidence_diff": core_net,
            "core_bullish_confidence": item.get("core_bullish_confidence"),
            "core_bearish_confidence": item.get("core_bearish_confidence"),
            "potential_confidence_diff": potential_net,
            "potential_bullish_confidence": item.get("potential_bullish_confidence"),
            "potential_bearish_confidence": item.get("potential_bearish_confidence"),
            "current_position_weight": item.get("current_position_weight"),
            "current_position_market_value": item.get("current_position_market_value"),
            "owned_share_quantity": item.get("owned_share_quantity"),
            "position_price_status": item.get("position_price_status"),
            "price_source": item.get("price_source"),
            "price_last_successful_at": item.get("price_last_successful_at"),
            "market_observed_at": item.get("market_observed_at"),
            "retrieved_at": item.get("retrieved_at"),
            "persisted_at": item.get("persisted_at"),
            "price_timestamp_kind": item.get("price_timestamp_kind"),
            "acquisition_kind": item.get("acquisition_kind"),
            "price_warning": item.get("price_warning"),
            "price_sizing_source": item.get("price_sizing_source"),
            "total_portfolio_value": total_portfolio_value,
            "linear_expected_cagr_score": expected_cagr_score,
            "linear_upside_score": upside_score,
            "linear_core_net_score": core_net_score,
            "linear_potential_net_score": potential_net_score,
            "linear_confidence_quality_score": confidence_quality_score,
            "linear_score_before_penalty": score_before_penalty,
            "linear_score_after_penalty": score_after_penalty,
            "linear_penalty_factor": penalty_factor,
            "linear_penalties_applied": penalties_applied,
            "linear_rating_bonus_factor": rating_bonus_factor,
            "linear_rating_bonus_reason": rating_bonus_reason,
            "linear_score_before_min_threshold": score_before_min_threshold,
            "linear_min_score_threshold": min_score_threshold,
            "linear_min_score_threshold_applied": min_score_threshold_applied,
            "linear_min_score_threshold_reason": min_score_threshold_reason,
            **frontier_diagnostics,
            "final_linear_score": final_score,
            "linear_allocation_score": final_score,
            "linear_weights_used": weights,
            "momentum_score": item.get("momentum_score"),
            "momentum_label": item.get("momentum_label"),
            "extension_risk": item.get("extension_risk"),
            "extension_label": item.get("extension_label"),
            "momentum_updated_at": item.get("momentum_updated_at"),
            "release_date": item.get("release_date"),
            "release_timing": item.get("release_timing"),
        }
        row.update(_linear_release_date_warning_details(
            row["release_date"], settings.get("linear_release_date_warning_days"),
        ))
        cap, cap_reason = _linear_cap_details(row, settings)
        row["linear_effective_cap"] = cap
        row["linear_effective_cap_reason"] = cap_reason
        rows.append(row)
    allocated_total = _apply_linear_caps_and_redistribute(rows, target_total, settings)
    return _finish_linear_action_plan(rows, candidates, total_portfolio_value, cash_like_available,
                                      settings, target_total, manual_triggers)


def _finish_linear_action_plan(rows, candidates, total_portfolio_value, cash_like_available,
                               settings, target_total, manual_triggers):
    add_tolerance = (safe_number(settings.get("linear_add_band_tolerance_pct")) or 0.0) / 100.0
    trim_tolerance = (safe_number(settings.get("linear_trim_band_tolerance_pct")) or 0.0) / 100.0
    for row in rows:
        pre_reserve_mid = safe_number(row.get("linear_target_mid")) or 0.0
        pre_reserve_low = pre_reserve_mid * max(0.0, 1.0 - add_tolerance) if pre_reserve_mid > 0 else 0.0
        pre_reserve_high = pre_reserve_mid * (1.0 + trim_tolerance) if pre_reserve_mid > 0 else 0.0
        row.update({
            "pre_reserve_target_low": pre_reserve_low,
            "pre_reserve_target_mid": pre_reserve_mid,
            "pre_reserve_target_high": pre_reserve_high,
            "linear_add_band_tolerance_pct": add_tolerance * 100.0,
            "linear_trim_band_tolerance_pct": trim_tolerance * 100.0,
        })
    reserve_details = _apply_linear_dynamic_reserve(rows, settings)
    allocated_total = reserve_details["final_total_target_mid"]
    for row in rows:
        target_mid = safe_number(row.get("linear_target_mid")) or 0.0
        target_low = target_mid * max(0.0, 1.0 - add_tolerance) if target_mid > 0 else 0.0
        target_high = target_mid * (1.0 + trim_tolerance) if target_mid > 0 else 0.0
        uncapped_target_mid = safe_number(row.get("linear_target_mid_before_caps")) or 0.0
        uncapped_target_low = uncapped_target_mid * max(0.0, 1.0 - add_tolerance) if uncapped_target_mid > 0 else 0.0
        uncapped_target_high = uncapped_target_mid * (1.0 + trim_tolerance) if uncapped_target_mid > 0 else 0.0
        row.update({
            "target_weight_mid": target_mid,
            "target_weight_low": target_low,
            "target_weight_high": target_high,
            "linear_target_weight_mid": target_mid,
            "linear_target_weight_low": target_low,
            "linear_target_weight_high": target_high,
            "position_gap_to_mid": target_mid - row["current_position_weight"] if row["current_position_weight"] is not None else None,
            "cap_applied": row.get("linear_cap_applied"),
            "cap_reason": row.get("linear_cap_reason"),
            "uncapped_target_low": uncapped_target_low,
            "uncapped_target_mid": uncapped_target_mid,
            "uncapped_target_high": uncapped_target_high,
            "adjusted_target_low": target_low,
            "adjusted_target_mid": target_mid,
            "adjusted_target_high": target_high,
            "linear_add_band_tolerance_pct": add_tolerance * 100.0,
            "linear_trim_band_tolerance_pct": trim_tolerance * 100.0,
        })
        current_weight = safe_number(row.get("current_position_weight"))
        rating_label = str(row.get("rating") or "").strip()
        extension_risk = safe_number(row.get("extension_risk"))
        extension_guardrail_applied = False
        extension_guardrail_reason = None
        extension_guardrail_diagnostic = None
        extension_guardrail_threshold = safe_number(settings.get("linear_high_extension_risk_threshold"))
        position_status = _linear_position_status(current_weight, target_low, target_high, target_mid)
        owned_quantity = safe_number(row.get("owned_share_quantity"))
        has_position = abs(owned_quantity) > 0 if owned_quantity is not None else current_weight is not None and current_weight > 0
        if row.get('allocation_execution_blocked'):
            action = 'Watch / Pending Allocation'
            sizing_action = 'Undetermined'
        elif (rating_label in {"Sell", "Strong Sell"} or target_mid <= 0) and has_position:
            action = "Sell"
            sizing_action = action
        elif current_weight is None:
            action = "Undetermined"
            sizing_action = action
        elif current_weight < target_low:
            action = "Add"
            sizing_action = "Add"
            if action in {"Strong Add", "Add", "Starter Buy"} and not is_linear_buy_action_allowed_for_rating(rating_label, settings):
                action = "Watch / Rating Guardrail"
        elif current_weight > target_high:
            action = "Trim"
            sizing_action = "Trim"
        else:
            action = "Hold"
            sizing_action = action
        amount_fields = _linear_action_amount_fields(sizing_action, target_mid, target_high, total_portfolio_value, row.get("current_position_market_value"))
        desired_action = "Add" if action == "Watch / Rating Guardrail" else action
        rating_guardrail_applied = action == "Watch / Rating Guardrail"
        if (
            action in {"Strong Add", "Add", "Starter Buy"}
            and settings.get("linear_high_extension_guardrail_enabled", True)
            and extension_risk is not None
            and extension_guardrail_threshold is not None
            and extension_risk >= extension_guardrail_threshold
        ):
            action = "Watch / Extended"
            extension_guardrail_applied = True
            extension_guardrail_reason = "Target Band indicates Add, but Extension Risk is high. Add is deferred to avoid chasing an extended move."
        elif action in {"Strong Add", "Add", "Starter Buy"} and extension_risk is None:
            extension_guardrail_diagnostic = "Extension Risk unavailable; guardrail not applied."
        if action in {"Watch / Rating Guardrail", "Watch / Extended"}:
            amount_fields["action_amount"] = 0.0
            amount_fields["action_amount_label"] = "—"
            amount_fields["action_amount_direction"] = "none"
        reason = "Linear Allocation compares current weight with the final target band. Add is suggested below Target Low, Hold inside the band, and Trim above Target High. Target Bands already reflect valuation, confidence, caps, Dynamic Reserve, and other Linear Allocation inputs."
        rating_guardrail_reason = None
        if rating_guardrail_applied:
            rating_guardrail_reason = "Hold rating blocks buy-side action."
            reason = rating_guardrail_reason
        elif extension_guardrail_applied:
            reason = extension_guardrail_reason
        row.update({
            "action": action,
            "base_linear_action": sizing_action,
            "position_status": position_status,
            "desired_action": desired_action,
            "executable_action": action,
            "action_priority": ACTION_PLAN_ACTION_PRIORITY.get(action, 99),
            "reason": reason,
            "rating_guardrail_applied": rating_guardrail_applied,
            "rating_guardrail_reason": rating_guardrail_reason,
            "extension_guardrail_applied": extension_guardrail_applied,
            "extension_guardrail_reason": extension_guardrail_reason,
            "extension_guardrail_diagnostic": extension_guardrail_diagnostic,
            "extension_guardrail_threshold": extension_guardrail_threshold,
            **amount_fields,
        })
        row.update(_linear_action_compatibility_fields())
    manual_rows = deepcopy(rows) if manual_triggers is not None else None
    if manual_rows is not None:
        proofs_by_symbol = {item.get("symbol"): item for item in candidates}
        for row in manual_rows:
            candidate = proofs_by_symbol.get(row.get("symbol")) or {}
            row["manual_quote_proof"] = candidate.get("manual_quote_proof")
            if candidate.get("manual_quote_source"):
                row["manual_quote_source"] = candidate["manual_quote_source"]
                row["contract_key"] = candidate.get("contract_key")
    execution = _apply_linear_cash_constrained_execution_layer(
        rows,
        total_portfolio_value,
        cash_like_available,
        settings,
        dynamic_reserve_pct=reserve_details["dynamic_reserve_pct"],
    )
    block_stale_price_execution(rows)
    for row in rows:
        row["decision_path"] = _linear_action_decision_path(row, row.get("action") or "Hold")
        row.update(_linear_detail_diagnostics(row))
    rows.sort(key=lambda row: (-(safe_number(row.get("linear_action_priority")) or 0.0), -(safe_number(row.get("linear_allocation_score")) or 0.0), row.get("symbol") or ""))
    summary = {
        "mode_label": "Linear Allocation",
        "linear_allocated_target_total": allocated_total,
        "linear_configured_target_total": target_total,
        "current_equity_allocation": sum(safe_number(row.get("current_position_weight")) or 0.0 for row in rows),
        "cash_like_available": cash_like_available,
        "eligible_stock_count": len(rows),
        "capped_stock_count": sum(1 for row in rows if (safe_number(row.get("linear_cap_applied")) or 0.0) > 1e-9),
        **reserve_details,
        **execution,
        "execution_warning": "Linear add demand exceeds available funding. Action amounts have been cash-constrained and prioritized." if execution["total_add_demand"] > execution["available_buy_budget"] + 1e-6 else None,
    }
    result = {"rows": rows, "summary": summary}
    if manual_rows is not None:
        evaluation_time = datetime.now(timezone.utc)
        min_trade = safe_number(settings.get("action_min_executable_trade_amount")) or 0.0
        for row in manual_rows:
            preference = manual_triggers.get(row.get("symbol")) or {}
            recommended_action = row.get("action")
            planned = deepcopy(row)
            _prepare_whole_share_execution(planned)
            evaluation = evaluate_manual_execution_trigger(row, preference, evaluation_time)
            row.pop("manual_quote_proof", None)
            if evaluation["status"] in {"eligible", "waiting"}:
                verified_price = evaluation["verified_price"]
                if row.pop("manual_quote_source", None) == "explicit_refresh":
                    row["price_sizing_source"] = "explicit_verified_quote"
                    row["price_warning"] = None
                owned_quantity = abs(safe_number(row.get("owned_share_quantity")) or 0.0)
                verified_market_value = owned_quantity * verified_price
                row["current_price"] = verified_price
                row["current_position_market_value"] = verified_market_value
                row["current_position_weight"] = (
                    verified_market_value / total_portfolio_value * 100.0
                    if total_portfolio_value > 0 else None
                )
                row["position_gap_to_mid"] = (
                    (safe_number(row.get("target_weight_mid")) or 0.0) - row["current_position_weight"]
                    if row["current_position_weight"] is not None else None
                )
                row["position_status"] = _linear_position_status(
                    row["current_position_weight"], row.get("target_weight_low"),
                    row.get("target_weight_high"), row.get("target_weight_mid"),
                )
                row.update(_linear_action_amount_fields(
                    recommended_action, row.get("target_weight_mid"), row.get("target_weight_high"),
                    total_portfolio_value, verified_market_value,
                ))
            row.update({
                "recommended_action": recommended_action,
                "planned_action_amount": safe_number(planned.get("action_amount")) or 0.0,
                "planned_share_count": int(planned.get("suggested_share_count") or planned.get("desired_share_count") or 0),
                "manual_trigger_status": evaluation["status"],
                "manual_trigger_price": evaluation["manual_trigger_price"],
                "manual_trigger_direction": evaluation["manual_trigger_direction"],
                "manual_verified_price": evaluation["verified_price"],
                "manual_verified_quote_at": evaluation["verified_quote_at"],
                "manual_verified_market_observed_at": evaluation["verified_market_observed_at"],
                "manual_verified_retrieved_at": evaluation["verified_retrieved_at"],
                "manual_verified_quote_time_kind": evaluation["verified_quote_time_kind"],
                "manual_verified_quote_expires_at": evaluation["verified_quote_expires_at"],
                "manual_price_verification_reason": evaluation["verification_reason"],
                "manual_price_source": evaluation.get("price_source"),
                "manual_trigger_blocked": evaluation["status"] in {"waiting", "price_unavailable"},
                "reserve_enabled": bool(preference.get("reserve_enabled")),
                "reserve_percentage": safe_number(preference.get("reserve_percentage")) or 0.0,
                "fulfilled_reservation": 0.0,
                "unfulfilled_reservation": 0.0,
                "fulfilled_reservation_from_current_cash_like": 0.0,
                "fulfilled_reservation_from_projected_proceeds": 0.0,
            })
            row.pop("manual_quote_source", None)
            row.update(calculate_manual_reservation(row, preference, total_portfolio_value, min_trade))
            if row.get('allocation_execution_blocked'):
                row.update(requested_reservation=0.0, planned_purchase_amount_at_trigger=0.0)
            row["unfulfilled_reservation"] = row["requested_reservation"]
        manual_execution = _apply_linear_cash_constrained_execution_layer(
            manual_rows,
            total_portfolio_value,
            cash_like_available,
            settings,
            dynamic_reserve_pct=reserve_details["dynamic_reserve_pct"],
            manual_execution=True,
        )
        block_stale_price_execution(manual_rows)
        for row in manual_rows:
            row["decision_path"] = _linear_action_decision_path(row, row.get("action") or "Hold")
            row.update(_linear_detail_diagnostics(row))
        manual_rows.sort(key=lambda row: (
            -(safe_number(row.get("linear_action_priority")) or 0.0),
            -(safe_number(row.get("linear_allocation_score")) or 0.0),
            row.get("symbol") or "",
        ))
        manual_summary = {
            **summary,
            **manual_execution,
            "current_equity_allocation": sum(
                safe_number(row.get("current_position_weight")) or 0.0 for row in manual_rows
            ),
            "execution_warning": (
                "Eligible Linear add demand exceeds post-reservation funding."
                if manual_execution["total_add_demand"] > manual_execution["available_buy_budget"] + 1e-6
                else None
            ),
        }
        result["manual_execution"] = {
            "rows": manual_rows,
            "summary": manual_summary,
            "price_verification": {
                "confirmation_required_symbols": [],
                "price_unavailable_symbols": [row["symbol"] for row in manual_rows if row["manual_trigger_status"] == "price_unavailable"],
                "verified_trigger_symbols": [row["symbol"] for row in manual_rows if row["manual_trigger_status"] in {"eligible", "waiting"}],
                "quote_max_age_seconds": None,
            },
        }
    return result

@sm.timed('plan.calculate')
def _build_equity_action_plan(conn, account_id=None, include_manual_execution=False,
                      additional_cash_usd=0, manual_trigger_preferences=None,
                      detail_symbol=None):
    detail_symbol = normalize_symbol(detail_symbol)
    additional_cash_usd = _validate_simulation_cash(additional_cash_usd)
    settings = get_action_plan_settings(conn)
    dynamic_mode = bool(settings.get("action_use_dynamic_bucket_sizing", True))
    weighted_count_enabled = bool(settings.get("action_use_weighted_eligible_count", True))
    analysis_items = list_analysis_symbols(conn)
    use_v2 = any(item.get('score_methodology') == FIVE_YEAR_OUTCOME_V2 for item in analysis_items)
    if use_v2:
        settings = {**settings, 'linear_settings_v2': get_linear_settings_v2(conn),
                    'rating_settings_v2': get_rating_settings_v2(conn)}
    pending_rating_symbols = []
    resolved_account_id = resolve_portfolio_account(conn, account_id)
    if is_paper_account_id(resolved_account_id):
        settings = {**settings, 'paper_cash_buffer_usd': _action_plan_cash_buffer(conn, resolved_account_id)}
    if resolved_account_id and not is_portfolio_data_available(conn, resolved_account_id):
        raise PortfolioDataUnavailableError(PORTFOLIO_DATA_UNAVAILABLE_ERROR)
    positions = load_positions_cache(conn, account_id=resolved_account_id)
    positions_by_symbol = {normalize_symbol(row.get("symbol")): row for row in positions if normalize_symbol(row.get("symbol"))}
    quote_key = (str(DB_PATH), resolved_account_id)
    manual_quote_proofs = _session_manual_verified_quotes.get(quote_key, {})
    explicit_quote_proofs = _session_manual_explicit_quotes.get(quote_key, {})
    saved_observations = action_plan_prices.load_observations(conn, resolved_account_id) if resolved_account_id else {}
    selected_contracts = (
        action_plan_prices.load_contract_selections(conn, resolved_account_id)
        if resolved_account_id else {}
    )
    portfolio_cash_summary = build_portfolio_cash_summary(conn, positions, settings, account_id=resolved_account_id)
    # Adjust local derived inputs exactly once. Real caches and cash-equivalent holdings are untouched.
    if additional_cash_usd:
        portfolio_cash_summary = dict(portfolio_cash_summary)
        for key in ("portfolio_value_used", "total_portfolio_value", "actual_cash", "cash_like_available"):
            portfolio_cash_summary[key] += additional_cash_usd
    total_portfolio_value = portfolio_cash_summary["portfolio_value_used"]
    portfolio_value_source = portfolio_cash_summary["portfolio_value_source"]
    portfolio_value_warning = portfolio_cash_summary["portfolio_value_warning"]
    actual_cash = portfolio_cash_summary["actual_cash"]
    actual_cash_source = portfolio_cash_summary["actual_cash_source"]
    cash_equivalent_symbols = portfolio_cash_summary["cash_equivalent_symbols"]
    cash_equivalent_value = portfolio_cash_summary["cash_equivalent_value"]
    cash_equivalent_positions = portfolio_cash_summary["cash_equivalent_positions"]
    cash_like_available = portfolio_cash_summary["cash_like_available"]
    treat_cash_equivalents = bool(settings.get("action_treat_cash_equivalents_as_cash", True))

    symbols = sorted({normalize_symbol(item.get("symbol")) for item in analysis_items if normalize_symbol(item.get("symbol"))} | set(positions_by_symbol.keys()))
    if treat_cash_equivalents:
        symbols = [symbol for symbol in symbols if symbol not in set(cash_equivalent_symbols)]
    analysis_by_symbol = {normalize_symbol(item.get("symbol")): item for item in analysis_items if normalize_symbol(item.get("symbol"))}

    candidates = []
    for symbol in symbols:
        analysis = analysis_by_symbol.get(symbol)
        if not analysis:
            if not use_v2:
                continue
            # Unreviewed owned exposure cannot silently become available target capacity.
            analysis = {'symbol': symbol, 'company_name': symbol, 'score_methodology': None,
                        'current_price': None, 'expected_price': None, 'effective_scenarios': []}
        position = positions_by_symbol.get(symbol)
        owned = bool(position and abs(safe_number(position.get("position")) or 0.0) > 0)
        # The price and side events belong to one received snapshot. Its receipt
        # time can follow the exchange side times by milliseconds.
        position_proof = manual_quote_proofs.get(symbol) or {}
        if position and not position_proof:
            position_time = position.get("retrieved_at") or position.get("price_last_successful_at")
            position_proof = next((item for item in saved_observations.get(symbol, [])
                                   if item.get("contract_key") == position.get("contract_key")
                                   and item.get("retrieved_at") == position_time), {})
        if (position and position_proof.get("contract_key") == position.get("contract_key")
                and (position_proof.get("refresh_at") or position_proof.get("retrieved_at")) == (
                    position.get("retrieved_at") or position.get("price_last_successful_at")
                )):
            position = {**position, **{key: position_proof.get(key) for key in (
                "bid", "ask", "bid_tick_at", "ask_tick_at",
            )}}
        observations = [dict(item, symbol=symbol) for item in (
            *saved_observations.get(symbol, []), manual_quote_proofs.get(symbol), explicit_quote_proofs.get(symbol),
        ) if item]
        action_plan_price = resolve_action_plan_price(
            position, analysis, observations, selected_contracts.get(symbol),
        )
        position_quantity = safe_number(position.get("position")) if position else 0.0
        market_value = (
            abs(position_quantity * action_plan_price["price"])
            if owned and action_plan_price["price_sizing_source"] != "unavailable"
            else None if owned else 0.0
        )
        current_position_weight = (
            market_value / total_portfolio_value * 100.0
            if market_value is not None and total_portfolio_value > 0 else None
        )
        if use_v2:
            candidate = {**analysis, 'symbol': symbol,
                         'analysis_price_basis': analysis.get('current_price'),
                         'current_price': action_plan_price['price'],
                         'current_position_weight': current_position_weight,
                         'current_position_market_value': market_value,
                         'owned_share_quantity': position_quantity,
                         'position_price_status': action_plan_price['price_status'],
                         'contract_key': action_plan_price.get('contract_key') or (position or {}).get('contract_key'),
                         **{key: action_plan_price.get(key) for key in (
                             'price_source', 'price_last_successful_at', 'market_observed_at',
                             'retrieved_at', 'persisted_at', 'price_timestamp_kind', 'acquisition_kind',
                             'price_warning', 'price_sizing_source', 'manual_quote_proof')}}
            evaluation = evaluate_linear_v2(candidate, settings=settings['linear_settings_v2'],
                                            rating_settings=settings['rating_settings_v2'],
                                            frontier_max_boost_pct=settings.get('linear_frontier_optionality_max_boost_pct', 10.0))
            candidate['rating'] = evaluation['rating']
            candidate['rating_details'] = evaluation['rating_details']
            # A selected analysis can become an unowned Hold/Sell after a new
            # version. Keep its non-allocatable row available to the detail
            # endpoint without changing the table's filters or target pool.
            detail_only = (symbol == detail_symbol and not owned and not evaluation['eligible'])
            if (_is_action_plan_eligible(candidate, owned, settings)
                    or evaluation['status'] == 'pending_data' or detail_only):
                candidates.append(candidate)
            continue
        if not _is_action_plan_eligible(analysis, owned, settings):
            continue
        rating = analysis.get("rating") or "Hold"
        upside = safe_number(analysis.get("upside"))
        core_diff = safe_number(analysis.get("core_confidence_diff")) or 0.0
        core_bearish = safe_number(analysis.get("core_bearish_confidence")) or 0.0
        potential_diff = safe_number(analysis.get("potential_confidence_diff"))
        potential_bull = safe_number(analysis.get("potential_bullish_confidence"))
        upside_score = _score_range(upside or 0.0, settings["action_upside_zero_score"], settings["action_upside_full_score"])
        core_conviction_score = _score_range(core_diff, settings["action_core_diff_zero_score"], settings["action_core_diff_full_score"])
        penalty_start = settings["action_core_bearish_penalty_start"]
        penalty_full = settings["action_core_bearish_penalty_full"]
        if core_bearish <= penalty_start:
            core_risk_modifier = 1.0
        elif core_bearish >= penalty_full:
            core_risk_modifier = 0.5
        else:
            core_risk_modifier = 1.0 - ((core_bearish - penalty_start) / (penalty_full - penalty_start)) * 0.5
        core_score = max(0.0, upside_score * core_conviction_score * core_risk_modifier)
        potential_conviction = 0.0
        potential_score_component = 0.0
        legacy_potential_bonus_weight = 0.0
        if (
            upside is not None
            and potential_diff is not None
            and potential_bull is not None
            and upside >= settings["action_potential_bonus_upside_minimum"]
            and potential_bull >= settings["action_potential_bullish_confidence_minimum"]
            and potential_diff >= settings["action_potential_diff_minimum"]
        ):
            potential_conviction = _score_range(potential_diff, settings["action_potential_diff_minimum"], settings["action_potential_diff_full_score"])
            potential_score_component = potential_conviction * settings["action_max_potential_score_contribution"]
            legacy_potential_bonus_weight = min(settings["action_max_potential_bonus_weight"], settings["action_max_potential_bonus_weight"] * upside_score * potential_conviction)
        allocation_weight_total = sum(settings[key] for key in (
            "action_allocation_upside_weight",
            "action_allocation_core_weight",
            "action_allocation_potential_weight",
        ))
        normalized_allocation_weights = {
            "upside": settings["action_allocation_upside_weight"] / allocation_weight_total,
            "core": settings["action_allocation_core_weight"] / allocation_weight_total,
            "potential": settings["action_allocation_potential_weight"] / allocation_weight_total,
        } if allocation_weight_total > 0 else {"upside": 0.6, "core": 0.3, "potential": 0.1}
        allocation_risk_modifier = 1.0 - ((1.0 - core_risk_modifier) * settings["action_allocation_risk_penalty_strength"])
        allocation_score = _clamp((
            normalized_allocation_weights["upside"] * upside_score
            + normalized_allocation_weights["core"] * core_conviction_score
            + normalized_allocation_weights["potential"] * potential_conviction
        ) * allocation_risk_modifier, 0.0, 1.0)
        fixed_bucket_score = core_score
        if fixed_bucket_score <= 0 and legacy_potential_bonus_weight > 0:
            fixed_bucket_score = 0.05
        bucket_sizing_weight_total = sum(settings[key] for key in (
            "action_bucket_sizing_upside_weight",
            "action_bucket_sizing_core_weight",
            "action_bucket_sizing_potential_weight",
        ))
        normalized_bucket_sizing_weights = {
            "upside": settings["action_bucket_sizing_upside_weight"] / bucket_sizing_weight_total,
            "core": settings["action_bucket_sizing_core_weight"] / bucket_sizing_weight_total,
            "potential": settings["action_bucket_sizing_potential_weight"] / bucket_sizing_weight_total,
        } if bucket_sizing_weight_total > 0 else {"upside": 0.5, "core": 0.4, "potential": 0.1}
        bucket_sizing_risk_modifier = 1.0 - ((1.0 - core_risk_modifier) * settings["action_bucket_sizing_risk_penalty_strength"])
        bucket_sizing_score = _clamp((
            normalized_bucket_sizing_weights["upside"] * upside_score
            + normalized_bucket_sizing_weights["core"] * core_conviction_score
            + normalized_bucket_sizing_weights["potential"] * potential_conviction
        ) * bucket_sizing_risk_modifier, 0.0, 1.0)
        weighted_count = 0.0
        if weighted_count_enabled and rating not in {"Sell", "Strong Sell"}:
            weighted_count = _clamp(
                (bucket_sizing_score - settings["action_weighted_count_min_score"]) / (settings["action_weighted_count_full_score"] - settings["action_weighted_count_min_score"]),
                0.0,
                settings["action_weighted_count_max_contribution"],
            )
        elif rating not in {"Sell", "Strong Sell"} and bucket_sizing_score > 0:
            weighted_count = 1.0
        candidate = {
            **analysis,
            "symbol": symbol,
            "current_position_weight": current_position_weight,
            "company_bucket_score": allocation_score if dynamic_mode else fixed_bucket_score,
            "company_allocation_score": allocation_score,
            "allocation_score": allocation_score,
            "allocation_upside_weight_used": normalized_allocation_weights["upside"],
            "allocation_core_weight_used": normalized_allocation_weights["core"],
            "allocation_potential_weight_used": normalized_allocation_weights["potential"],
            "allocation_risk_penalty_strength": settings["action_allocation_risk_penalty_strength"],
            "allocation_risk_modifier": allocation_risk_modifier,
            "bucket_sizing_score": bucket_sizing_score,
            "bucket_sizing_risk_modifier": bucket_sizing_risk_modifier,
            "weighted_count": weighted_count,
            "upside_score": upside_score,
            "core_conviction_score": core_conviction_score,
            "core_risk_modifier": core_risk_modifier,
            "core_score": core_score,
            "potential_bonus_weight": 0.0 if dynamic_mode else legacy_potential_bonus_weight,
            "potential_conviction_score": potential_conviction,
            "potential_score_component": potential_score_component,
            "current_position_market_value": market_value,
            "owned_share_quantity": position.get("position") if position else 0,
            "position_price_status": action_plan_price["price_status"],
            "current_price": action_plan_price["price"],
            "price_source": action_plan_price["price_source"],
            "price_last_successful_at": action_plan_price["price_last_successful_at"],
            "market_observed_at": action_plan_price["market_observed_at"],
            "retrieved_at": action_plan_price["retrieved_at"],
            "persisted_at": action_plan_price["persisted_at"],
            "price_timestamp_kind": action_plan_price["price_timestamp_kind"],
            "acquisition_kind": action_plan_price["acquisition_kind"],
            "price_warning": action_plan_price["price_warning"],
            "price_sizing_source": action_plan_price["price_sizing_source"],
            "bucket": rating,
            "contract_key": action_plan_price.get("contract_key") or (position or {}).get("contract_key"),
            "manual_quote_proof": action_plan_price.get("manual_quote_proof"),
        }
        candidates.append(candidate)

    if use_v2:
        manual_triggers = (manual_trigger_preferences if manual_trigger_preferences is not None
                           else {item['symbol']: item for item in list_manual_execution_triggers(conn, account_id=resolved_account_id)}
                           if resolved_account_id else {}) if include_manual_execution else None
        linear_payload = compute_linear_action_plan(candidates, total_portfolio_value, cash_like_available,
                                                    settings, manual_triggers=manual_triggers)
        summary = {**portfolio_cash_summary, 'linear_summary': linear_payload['summary'],
                   'decision_basis': 'latest_analysis_linear_v2',
                   'pending_rating_calibration_symbols': [],
                   'pending_allocation_calibration_symbols': [],
                   'pending_allocation_data_symbols': linear_payload['summary']['pending_allocation_data_symbols']}
        payload = {'action_plan': linear_payload['rows'], 'linear_action_plan': linear_payload['rows'],
                   'settings': settings, 'summary': summary}
        if include_manual_execution:
            manual = linear_payload['manual_execution']
            payload['manual_execution'] = {'linear_action_plan': manual['rows'], 'summary': manual['summary'],
                                           'price_verification': manual['price_verification']}
        return payload
    equity_buckets = ["Strong Buy", "Buy", "Speculative Buy", "Hold"]
    bucket_counts = {bucket: 0 for bucket in ACTION_PLAN_BUCKET_KEYS}
    bucket_score_totals = {bucket: 0.0 for bucket in ACTION_PLAN_BUCKET_KEYS}
    bucket_weighted_counts = {bucket: 0.0 for bucket in ACTION_PLAN_BUCKET_KEYS}
    for item in candidates:
        bucket = item["bucket"]
        bucket_counts[bucket] = bucket_counts.get(bucket, 0) + 1
        bucket_score_totals[bucket] = bucket_score_totals.get(bucket, 0.0) + max(0.0, item["company_bucket_score"])
        bucket_weighted_counts[bucket] = bucket_weighted_counts.get(bucket, 0.0) + max(0.0, item["weighted_count"])

    bucket_sizing_details = {}
    if dynamic_mode:
        raw_bucket_targets = {bucket: 0.0 for bucket in ACTION_PLAN_BUCKET_KEYS}
        for bucket in equity_buckets:
            details = _action_plan_bucket_sizing_details(bucket, bucket_weighted_counts.get(bucket, 0.0), 0.0, settings, dynamic_mode=True)
            bucket_sizing_details[bucket] = details
            raw_bucket_targets[bucket] = details["raw_bucket_target"]
        for bucket in ACTION_PLAN_BUCKET_KEYS:
            bucket_sizing_details.setdefault(bucket, _action_plan_bucket_sizing_details(bucket, bucket_weighted_counts.get(bucket, 0.0), raw_bucket_targets.get(bucket, 0.0), settings, dynamic_mode=True))
        effective_bucket_targets, bucket_compression, compression_applied = _compress_action_plan_bucket_targets(raw_bucket_targets, settings)
        bucket_cash_target = 100.0 - sum(effective_bucket_targets.values())
    else:
        raw_bucket_targets = {bucket: settings[key] for bucket, key in ACTION_PLAN_BUCKET_KEYS.items()}
        bucket_sizing_details = {
            bucket: _action_plan_bucket_sizing_details(bucket, bucket_weighted_counts.get(bucket, 0.0), raw_target, settings, dynamic_mode=False)
            for bucket, raw_target in raw_bucket_targets.items()
        }
        effective_bucket_targets = dict(raw_bucket_targets)
        bucket_compression = {bucket: 0.0 for bucket in ACTION_PLAN_BUCKET_KEYS}
        compression_applied = 0.0
        bucket_cash_target = settings["action_bucket_cash_target"]

    rows = []
    bucket_allocated = {bucket: 0.0 for bucket in ACTION_PLAN_BUCKET_KEYS}
    bucket_allocated_before_caps = {bucket: 0.0 for bucket in ACTION_PLAN_BUCKET_KEYS}
    bucket_cap_applied = {bucket: 0.0 for bucket in ACTION_PLAN_BUCKET_KEYS}
    for item in candidates:
        rating = item["bucket"]
        bucket_target = effective_bucket_targets.get(rating, 0.0)
        bucket_raw_target = raw_bucket_targets.get(rating, 0.0)
        sizing_detail = bucket_sizing_details.get(rating) or _action_plan_bucket_sizing_details(rating, bucket_weighted_counts.get(rating, 0.0), bucket_raw_target, settings, dynamic_mode)
        bucket_weight_per_effective_stock = sizing_detail.get("bucket_weight_per_effective_stock")
        max_effective_count = sizing_detail.get("max_effective_count")
        max_bucket_target = sizing_detail.get("max_bucket_target")
        bucket_max_target = sizing_detail.get("bucket_max_target")
        weighted_eligible_count_in_bucket = sizing_detail.get("weighted_eligible_count", 0.0)
        weighted_count_used = sizing_detail.get("weighted_count_used", weighted_eligible_count_in_bucket)
        effective_weighted_count_used = sizing_detail.get("effective_weighted_count_used", weighted_count_used)
        uncapped_bucket_target = sizing_detail.get("uncapped_bucket_target")
        score_total = bucket_score_totals.get(rating, 0.0)
        bucket_share = (item["company_bucket_score"] / score_total * 100.0) if score_total > 0 else 0.0
        raw_target = bucket_target * item["company_bucket_score"] / score_total if score_total > 0 else 0.0
        target_before_caps = raw_target + (0.0 if dynamic_mode else item["potential_bonus_weight"])
        cap, cap_reason_text = _action_plan_cap_details(rating, safe_number(item.get("core_confidence_diff")) or 0.0, settings)
        target_mid = min(target_before_caps, cap)
        cap_applied = max(0.0, target_before_caps - target_mid)
        cap_reason = cap_reason_text if cap_applied > 1e-9 else "—"
        target_low, target_high = _target_band(target_mid, rating, settings)
        row = {
            "symbol": item["symbol"],
            "company_name": item.get("company_name"),
            "rating": rating,
            "current_price": item.get("current_price"),
            "expected_price": item.get("expected_price"),
            "expected_cagr": item.get("expected_cagr"),
            "upside": item.get("upside"),
            "core_confidence_diff": item.get("core_confidence_diff"),
            "core_bullish_confidence": item.get("core_bullish_confidence"),
            "core_bearish_confidence": item.get("core_bearish_confidence"),
            "potential_confidence_diff": item.get("potential_confidence_diff"),
            "potential_bullish_confidence": item.get("potential_bullish_confidence"),
            "potential_bearish_confidence": item.get("potential_bearish_confidence"),
            "current_position_weight": item["current_position_weight"],
            "current_position_market_value": item.get("current_position_market_value"),
            "owned_share_quantity": item.get("owned_share_quantity"),
            "position_price_status": item.get("position_price_status"),
            "price_source": item.get("price_source"),
            "price_last_successful_at": item.get("price_last_successful_at"),
            "market_observed_at": item.get("market_observed_at"),
            "retrieved_at": item.get("retrieved_at"),
            "persisted_at": item.get("persisted_at"),
            "price_timestamp_kind": item.get("price_timestamp_kind"),
            "acquisition_kind": item.get("acquisition_kind"),
            "price_warning": item.get("price_warning"),
            "price_sizing_source": item.get("price_sizing_source"),
            "total_portfolio_value": total_portfolio_value,
            "target_weight_mid": target_mid,
            "target_weight_low": target_low,
            "target_weight_high": target_high,
            "target_mid_before_caps": target_before_caps,
            "target_mid_after_caps": target_mid,
            "cap_applied": cap_applied,
            "cap_reason": cap_reason,
            "position_gap_to_mid": target_mid - item["current_position_weight"] if item["current_position_weight"] is not None else None,
            "bucket": rating,
            "bucket_target_percent": bucket_target,
            "bucket_raw_target": bucket_raw_target,
            "bucket_effective_target": bucket_target,
            "upside_score": item["upside_score"],
            "core_conviction_score": item["core_conviction_score"],
            "core_risk_modifier": item["core_risk_modifier"],
            "core_score": item["core_score"],
            "potential_conviction_score": item["potential_conviction_score"],
            "potential_score_component": item["potential_score_component"],
            "potential_bonus_weight": item["potential_bonus_weight"],
            "company_allocation_score": item["company_allocation_score"],
            "allocation_score": item["allocation_score"],
            "allocation_upside_weight_used": item["allocation_upside_weight_used"],
            "allocation_core_weight_used": item["allocation_core_weight_used"],
            "allocation_potential_weight_used": item["allocation_potential_weight_used"],
            "allocation_risk_penalty_strength": item["allocation_risk_penalty_strength"],
            "allocation_risk_modifier": item["allocation_risk_modifier"],
            "company_bucket_score": item["company_bucket_score"],
            "bucket_sizing_score": item["bucket_sizing_score"],
            "bucket_sizing_risk_modifier": item["bucket_sizing_risk_modifier"],
            "weighted_count": item["weighted_count"],
            "weighted_eligible_count": item["weighted_count"],
            "weighted_count_contribution": item["weighted_count"],
            "score_breakdown": {
                "upside_score": item["upside_score"],
                "core_conviction_score": item["core_conviction_score"],
                "core_risk_modifier": item["core_risk_modifier"],
                "core_score": item["core_score"],
                "potential_conviction_score": item["potential_conviction_score"],
                "potential_score_component": item["potential_score_component"],
                "potential_bonus_weight": item["potential_bonus_weight"],
                "company_allocation_score": item["company_allocation_score"],
                "allocation_score": item["allocation_score"],
                "allocation_upside_weight_used": item["allocation_upside_weight_used"],
                "allocation_core_weight_used": item["allocation_core_weight_used"],
                "allocation_potential_weight_used": item["allocation_potential_weight_used"],
                "allocation_risk_penalty_strength": item["allocation_risk_penalty_strength"],
                "allocation_risk_modifier": item["allocation_risk_modifier"],
                "company_bucket_score": item["company_bucket_score"],
                "bucket_sizing_score": item["bucket_sizing_score"],
                "bucket_sizing_risk_modifier": item["bucket_sizing_risk_modifier"],
                "weighted_count": item["weighted_count"],
            },
            "target_weight_breakdown": {
                "rating_bucket": rating,
                "bucket_target_percent": bucket_target,
                "bucket_raw_target": bucket_raw_target,
                "bucket_effective_target": bucket_target,
                "bucket_weight_per_effective_stock": bucket_weight_per_effective_stock,
                "max_effective_count": max_effective_count,
                "weighted_count_used": weighted_count_used,
                "effective_weighted_count_used": effective_weighted_count_used,
                "uncapped_bucket_target": uncapped_bucket_target,
                "bucket_max_target": bucket_max_target,
                "max_bucket_target": max_bucket_target,
                "eligible_count_in_bucket": bucket_counts.get(rating, 0),
                "weighted_eligible_count_in_bucket": weighted_eligible_count_in_bucket,
                "company_allocation_score": item["company_allocation_score"],
                "allocation_score": item["allocation_score"],
                "allocation_upside_weight_used": item["allocation_upside_weight_used"],
                "allocation_core_weight_used": item["allocation_core_weight_used"],
                "allocation_potential_weight_used": item["allocation_potential_weight_used"],
                "allocation_risk_penalty_strength": item["allocation_risk_penalty_strength"],
                "allocation_risk_modifier": item["allocation_risk_modifier"],
                "company_bucket_score": item["company_bucket_score"],
                "bucket_sizing_score": item["bucket_sizing_score"],
                "bucket_sizing_risk_modifier": item["bucket_sizing_risk_modifier"],
                "weighted_count": item["weighted_count"],
                "total_bucket_allocation_score": score_total,
                "total_bucket_score": score_total,
                "weighted_count_contribution": item["weighted_count"],
                "bucket_share_percent": bucket_share,
                "raw_target_weight": raw_target,
                "target_before_caps": target_before_caps,
                "target_mid_before_caps": target_before_caps,
                "potential_bonus_weight": item["potential_bonus_weight"],
                "cap_applied": cap_applied,
                "cap_reason": cap_reason,
                "target_weight_mid": target_mid,
                "target_mid_after_caps": target_mid,
                "target_weight_low": target_low,
                "target_weight_high": target_high,
            },
            "uses_final_scenario_overlay": item.get("uses_final_scenario_overlay"),
            "final_scenario_stale": item.get("final_scenario_stale"),
            "momentum_score": item.get("momentum_score"),
            "momentum_label": item.get("momentum_label"),
            "extension_risk": item.get("extension_risk"),
            "extension_label": item.get("extension_label"),
            "momentum_updated_at": item.get("momentum_updated_at"),
        }
        action, trigger_price, trigger_direction, distance, reason = _choose_action_plan_decision(row, settings)
        amount_fields = _action_amount_fields(action, item["current_position_weight"], target_mid, total_portfolio_value, item.get("current_position_market_value"))
        trigger_type_by_action = {
            "Strong Add": "strong_add",
            "Add": "add",
            "Starter Buy": "starter_buy",
            "Trim": "trim",
            "Strong Trim": "trim",
            "Sell": "sell",
            "Watch": "starter_buy" if rating == "Speculative Buy" else "add",
        }
        row.update({
            "action": action,
            "desired_action": action,
            "executable_action": action,
            "trigger_price": trigger_price,
            "trigger_direction": trigger_direction,
            "distance_to_trigger_percent": distance,
            "reason": reason if score_total > 0 or action in {"Sell", "Re-evaluate"} else "No positive attractiveness/conviction score.",
            "action_priority": ACTION_PLAN_ACTION_PRIORITY.get(action, 99),
            **amount_fields,
            "cash_like_available": cash_like_available,
            "action_amount_cash_covered": None,
            "action_amount_cash_shortfall": None,
            "action_amount_cash_note": None,
            "trigger_breakdown": _action_plan_trigger_breakdown(row),
        })
        row["decision_path"] = _action_plan_decision_path(row, action)
        bucket_allocated[rating] = bucket_allocated.get(rating, 0.0) + target_mid
        bucket_allocated_before_caps[rating] = bucket_allocated_before_caps.get(rating, 0.0) + target_before_caps
        bucket_cap_applied[rating] = bucket_cap_applied.get(rating, 0.0) + cap_applied
        rows.append(row)

    manual_triggers = None
    if include_manual_execution:
        manual_triggers = (
            manual_trigger_preferences if manual_trigger_preferences is not None else
            ({item["symbol"]: item for item in list_manual_execution_triggers(conn, resolved_account_id)}
             if resolved_account_id else {})
        )
    linear_payload = compute_linear_action_plan(
        candidates, total_portfolio_value, cash_like_available, settings,
        manual_triggers=manual_triggers,
    )
    execution_summary = _apply_cash_constrained_execution_layer(rows, total_portfolio_value, cash_like_available, settings)
    block_stale_price_execution(rows)
    rows.sort(key=lambda row: (row["action_priority"], -abs(row.get("position_gap_to_mid") or 0.0), row["symbol"]))
    bucket_summary = []
    for bucket, key in ACTION_PLAN_BUCKET_KEYS.items():
        raw_target = raw_bucket_targets.get(bucket, 0.0)
        effective_target = effective_bucket_targets.get(bucket, 0.0)
        allocated = bucket_allocated.get(bucket, 0.0)
        allocated_before_caps = bucket_allocated_before_caps.get(bucket, 0.0)
        post_cap_unallocated = bucket_cap_applied.get(bucket, 0.0)
        eligible_count = bucket_counts.get(bucket, 0)
        status = "Normal"
        if raw_target <= 0 and effective_target <= 0:
            status = "Zero target"
        elif eligible_count <= 0:
            status = "Empty"
        elif bucket_compression.get(bucket, 0.0) > 1e-9:
            status = "Compressed"
        elif post_cap_unallocated > 1e-9:
            status = "Capped"
        elif effective_target - allocated > 1e-9:
            status = "Underallocated"
        sizing_detail = bucket_sizing_details.get(bucket) or _action_plan_bucket_sizing_details(bucket, bucket_weighted_counts.get(bucket, 0.0), raw_target, settings, dynamic_mode)
        bucket_summary.append({
            "bucket": bucket,
            "bucket_target_percent": effective_target,
            "eligible_count": eligible_count,
            "weighted_eligible_count": sizing_detail.get("weighted_eligible_count", bucket_weighted_counts.get(bucket, 0.0)),
            "max_effective_count": sizing_detail.get("max_effective_count"),
            "weighted_count_used": sizing_detail.get("weighted_count_used"),
            "effective_weighted_count_used": sizing_detail.get("effective_weighted_count_used"),
            "bucket_weight_per_effective_stock": sizing_detail.get("bucket_weight_per_effective_stock"),
            "uncapped_bucket_target": sizing_detail.get("uncapped_bucket_target"),
            "raw_bucket_target": sizing_detail.get("raw_bucket_target", raw_target),
            "bucket_max_target": sizing_detail.get("bucket_max_target"),
            "max_bucket_target": sizing_detail.get("max_bucket_target"),
            "raw_target": raw_target,
            "effective_target": effective_target,
            "compression_amount": bucket_compression.get(bucket, 0.0),
            "allocated_before_caps": allocated_before_caps,
            "allocated_after_caps": allocated,
            "allocated_target_percent": allocated,
            "post_cap_unallocated": post_cap_unallocated,
            "unallocated_due_to_caps_percent": post_cap_unallocated,
            "status": status,
        })
    raw_equity_target = sum(raw_bucket_targets.values())
    effective_equity_target = sum(effective_bucket_targets.values())
    allocated_total = sum(bucket_allocated.values())
    post_cap_unallocated_total = sum(bucket_cap_applied.values())
    total_effective_bucket_target = effective_equity_target + bucket_cash_target
    rounding_adjustment = 100.0 - total_effective_bucket_target
    payload = {
        "action_plan": rows,
        "linear_action_plan": linear_payload["rows"],
        "settings": settings,
        "summary": {
            "total_portfolio_value": total_portfolio_value,
            "portfolio_value_used": total_portfolio_value,
            "portfolio_value_source": portfolio_value_source,
            "portfolio_value_warning": portfolio_value_warning,
            "actual_cash": actual_cash,
            "actual_cash_source": actual_cash_source,
            "cash_equivalent_symbols": cash_equivalent_symbols,
            "cash_equivalent_value": cash_equivalent_value,
            "cash_like_available": cash_like_available,
            "cash_like_available_percent": (cash_like_available / total_portfolio_value * 100.0) if total_portfolio_value > 0 else None,
            **execution_summary,
            "execution_warning": "Add demand exceeds available funding. Action amounts have been cash-constrained and prioritized." if execution_summary["total_add_demand"] > execution_summary["available_buy_budget"] + 1e-6 else None,
            "configured_cash_target_percent": bucket_cash_target,
            "cash_like_vs_target_gap_percent": ((cash_like_available / total_portfolio_value * 100.0) - bucket_cash_target) if total_portfolio_value > 0 else None,
            "raw_equity_target": raw_equity_target,
            "effective_equity_target": effective_equity_target,
            "cash_unallocated_target": bucket_cash_target,
            "post_cap_unallocated": post_cap_unallocated_total,
            "final_allocated_stock_target": allocated_total,
            "total_effective_bucket_target": total_effective_bucket_target,
            "rounding_adjustment": rounding_adjustment,
            "compression_applied": compression_applied,
            "unallocated_due_to_underfilled_buckets": max(0.0, effective_equity_target - allocated_total),
            "dynamic_bucket_sizing_enabled": dynamic_mode,
            "weighted_eligible_count_enabled": weighted_count_enabled,
            "configured_bucket_total": total_effective_bucket_target,
            "allocated_target_total": allocated_total,
            "unallocated_target_capacity": max(0.0, 100.0 - allocated_total),
            "unallocated_target_total": max(0.0, 100.0 - allocated_total),
            "cash_equivalent_positions": cash_equivalent_positions,
            "bucket_summary": bucket_summary,
            "linear_summary": linear_payload["summary"],
            "pending_rating_calibration_symbols": pending_rating_symbols,  # compatibility alias
            "pending_allocation_calibration_symbols": pending_rating_symbols,
            "decision_basis": "latest_legacy_analysis_until_allocation_calibration",
        },
    }
    if include_manual_execution:
        manual = linear_payload["manual_execution"]
        payload["manual_execution"] = {
            "linear_action_plan": manual["rows"],
            "summary": manual["summary"],
            "price_verification": manual["price_verification"],
        }
    return payload

def _action_plan_cash_buffer(conn, account):
    cash_buffer = 100.0
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='paper_control'").fetchone():
        record = conn.execute('SELECT data FROM paper_control WHERE id=1').fetchone()
        if record:
            control = json.loads(record[0])
            if control.get('account') in (None, account):
                cash_buffer = max(cash_buffer, safe_number(control.get('settings', {}).get('cash_buffer_usd')) or 0)
    return cash_buffer


def build_action_plan(conn, account_id=None, include_manual_execution=False,
                      additional_cash_usd=0, manual_trigger_preferences=None,
                      detail_symbol=None):
    payload = _build_equity_action_plan(conn, account_id, include_manual_execution,
        additional_cash_usd, manual_trigger_preferences, detail_symbol)
    settings = payload['settings']
    symbols = cash_management.configured_symbols(settings)
    if not symbols:
        return payload
    account = resolve_portfolio_account(conn, account_id)
    positions = {normalize_symbol(p.get('symbol')): p for p in load_positions_cache(conn, account_id=account)}
    saved = action_plan_prices.load_observations(conn, account) if account else {}
    shared = action_plan_prices.load_cash_market_references(conn)
    selected = action_plan_prices.load_contract_selections(conn, account) if account else {}
    key = (str(DB_PATH), account)
    instruments = {}
    for symbol in symbols:
        position = positions.get(symbol)
        observations = [dict(p, symbol=symbol) for p in (
            *saved.get(symbol, []), _session_manual_verified_quotes.get(key, {}).get(symbol),
            _session_manual_explicit_quotes.get(key, {}).get(symbol), shared.get(symbol)) if p]
        proof = resolve_action_plan_price(position, {'symbol': symbol}, observations, selected.get(symbol))
        instruments[symbol] = dict(proof, symbol=symbol, current_price=proof['price'],
            position_price_status=proof['price_status'],
            owned_share_quantity=(position or {}).get('position', 0))
    variants = [(payload['linear_action_plan'], payload['summary']['linear_summary'])]
    cash_buffer = settings.get('paper_cash_buffer_usd') or _action_plan_cash_buffer(conn, account)
    if include_manual_execution:
        manual = payload['manual_execution']
        variants.append((manual['linear_action_plan'], manual['summary']))
    for rows, summary in variants:
        added, cash = cash_management.overlay(rows, summary, payload['summary'], settings, instruments,
                                              cash_buffer=cash_buffer)
        rows.extend(added)
        summary['cash_management'] = cash
    return payload


def build_simulation_action_plan(conn, account_id, simulation_id, detail_symbol=None):
    simulation = get_action_plan_simulation(conn, account_id, simulation_id)
    triggers = {item["symbol"]: item for item in list_simulation_triggers(conn, simulation["account_id"], simulation["id"])}
    payload = build_action_plan(conn, account_id=simulation["account_id"], include_manual_execution=True,
                                additional_cash_usd=simulation["additional_cash_usd"], manual_trigger_preferences=triggers,
                                detail_symbol=detail_symbol)
    payload["simulation"] = simulation
    return payload


def _get_allocation_analysis_detail(conn, payload, symbol):
    row = next((item for item in payload.get('linear_action_plan', [])
                if normalize_symbol(item.get('symbol')) == symbol), None)
    version_id = row.get('analysis_version_id') if row else None
    return get_analysis_detail(conn, symbol, version_id=version_id)


def get_simulation_action_plan_details(conn, account_id, simulation_id, symbol):
    normalized = _manual_execution_symbol(symbol)
    payload = build_simulation_action_plan(conn, account_id, simulation_id, detail_symbol=normalized)
    detail = _get_allocation_analysis_detail(conn, payload, normalized)
    variables = detail["version"].get("key_variables") or [] if detail and detail.get("version") else []
    manual_payload = {
        "linear_action_plan": payload["manual_execution"]["linear_action_plan"],
        "summary": {"linear_summary": payload["manual_execution"]["summary"]},
    }
    return {
        "action_detail": build_linear_action_plan_detail(payload, normalized, variables),
        "manual_execution_detail": build_linear_action_plan_detail(manual_payload, normalized, variables),
        "simulation": payload["simulation"],
    }


def build_linear_action_plan_detail(payload, symbol, variables=None):
    normalized = normalize_symbol(symbol)
    row = next(
        (
            item for item in payload.get("linear_action_plan", [])
            if normalize_symbol(item.get("symbol")) == normalized
        ),
        None,
    )
    if not row:
        return None
    row = dict(row)
    for obsolete_key in (
        "trigger_price",
        "trigger_direction",
        "relevant_trigger_price",
        "relevant_trigger_type",
        "distance_to_trigger_percent",
        "distance_to_relevant_trigger_percent",
        "distance_to_relevant_trigger_label",
        "trigger_breakdown",
    ):
        row.pop(obsolete_key, None)
    row["detail_source"] = "linear_action_plan"
    if normalized in payload.get("summary", {}).get("pending_rating_calibration_symbols", []):
        row["rating_calibration_note"] = (
            "This allocation view uses the last legacy analysis and its legacy rating. "
            "The calibrated v2 analysis rating is shown in Analysis; allocation migration is deferred."
        )
    row["action_relevant_key_variables"] = sorted(
        variables or [],
        key=lambda item: (safe_number(item.get("importance")) or 0.0, safe_number(item.get("confidence")) or 0.0),
        reverse=True,
    )[:10]
    row["summary"] = payload.get("summary", {}).get("linear_summary", {})
    return row


def get_action_plan_detail(conn, symbol, account_id=None):
    normalized = normalize_symbol(symbol)
    payload = build_action_plan(conn, account_id=account_id, detail_symbol=normalized)
    detail = _get_allocation_analysis_detail(conn, payload, normalized)
    variables = []
    if detail and detail.get("version"):
        variables = detail["version"].get("key_variables") or []
    return build_linear_action_plan_detail(payload, normalized, variables)


def get_manual_action_plan_details(conn, symbol, account_id=None):
    normalized = normalize_symbol(symbol)
    payload = build_action_plan(conn, account_id=account_id, include_manual_execution=True,
                                detail_symbol=normalized)
    detail = _get_allocation_analysis_detail(conn, payload, normalized)
    variables = detail["version"].get("key_variables") or [] if detail and detail.get("version") else []
    manual_payload = {
        "linear_action_plan": payload["manual_execution"]["linear_action_plan"],
        "summary": {"linear_summary": payload["manual_execution"]["summary"]},
    }
    return {
        "action_detail": build_linear_action_plan_detail(payload, normalized, variables),
        "manual_execution_detail": build_linear_action_plan_detail(manual_payload, normalized, variables),
    }


def overlay_cached_market_fields(live_rows, cached_rows):
    cached_by_symbol = {
        normalize_symbol(item.get("symbol")): item
        for item in (cached_rows or [])
        if normalize_symbol(item.get("symbol"))
    }
    merged = []
    for row in live_rows or []:
        combined = dict(row)
        symbol = normalize_symbol(combined.get("symbol"))
        cached = cached_by_symbol.get(symbol)
        live_key = combined.get("contract_key")
        cached_key = cached.get("contract_key") if cached else None
        cache_matches_contract = cached and live_key and cached_key and live_key == cached_key
        if is_valid_market_price(combined.get("price")):
            combined["price_status"] = "tws_received"
        elif cache_matches_contract and is_valid_market_price(cached.get("price")):
            price = safe_number(cached.get("price"))
            qty = safe_number(combined.get("position"))
            avg_cost = safe_number(combined.get("avgCost"))
            unrealized_pnl = (price - avg_cost) * qty if qty is not None and avg_cost is not None else None
            combined.update({
                "price": price,
                "marketValue": qty * price if qty is not None else None,
                "unrealizedPnL": unrealized_pnl,
                "unrealizedPnLPercent": (
                    (unrealized_pnl / abs(avg_cost * qty)) * 100
                    if unrealized_pnl is not None and avg_cost is not None and qty not in (None, 0) and avg_cost * qty != 0
                    else None
                ),
                "dailyPnL": None,
                "changePercent": None,
                "currency": combined.get("currency") or cached.get("currency"),
                "price_status": "cached_stale",
                "price_source": "cached",
                "market_data_source": cached.get("market_data_source") or cached.get("price_source"),
                "price_last_successful_at": cached.get("price_last_successful_at"),
                "market_observed_at": cached.get("market_observed_at"),
                "retrieved_at": cached.get("retrieved_at") or (
                    cached.get("price_last_successful_at") if not cached.get("market_observed_at") else None
                ),
                "persisted_at": cached.get("persisted_at"),
                "acquisition_kind": cached.get("acquisition_kind"),
                "price_warning": "Current TWS refresh did not supply a usable price; retained local cached price.",
            })
        else:
            combined.update({
                "price_status": "unavailable",
                "price_source": None,
                "dailyPnL": None,
                "changePercent": None,
            })
        merged.append(combined)
    return merged


def _empty_portfolio_summary_with_warning(warning):
    return {
        "total_portfolio_value": 0.0,
        "portfolio_value_used": 0.0,
        "portfolio_value_source": "multi_account_unscoped",
        "portfolio_value_warning": warning,
        "actual_cash": 0.0,
        "actual_cash_source": "multi_account_unscoped",
        "cash_equivalent_symbols": [],
        "cash_equivalent_value": 0.0,
        "cash_like_available": 0.0,
        "cash_like_available_percent": None,
        "cash_equivalent_positions": [],
    }


def _portfolio_account_error_payload(exc):
    return {
        "error": str(exc),
        "code": getattr(exc, "code", "portfolio_account_error"),
    }


def _portfolio_data_unavailable_payload():
    return {
        "error": PORTFOLIO_DATA_UNAVAILABLE_ERROR,
        "code": PortfolioDataUnavailableError.code,
    }


def _build_live_position_rows(positions, tickers_by_contract_key, quote_success_at=None,
                              diagnostics=None, quote_observations=None):
    data = []
    for p in positions or []:
        contract = p.contract
        contract_key = market_data_contract_key(contract)
        ticker = tickers_by_contract_key.get(contract_key)

        qty = safe_number(p.position)
        avg_cost = safe_number(p.avgCost)
        price = extract_price(ticker)
        close = extract_close(ticker)
        price_source = _ticker_price_source(ticker, price) if price is not None else None
        price_warning = None
        if price is not None:
            data_type = getattr(ticker, "marketDataType", None)
            diagnostic = (diagnostics or {}).get(contract_key) or (diagnostics or {}).get(normalize_symbol(contract.symbol)) or {}
            if data_type == 4:
                price_source = "delayed_frozen_" + (price_source or "marketPrice")
                price_warning = "Delayed-frozen market data."
            elif data_type == 3 or diagnostic.get("delayed"):
                price_source = "delayed_" + (price_source or "marketPrice")
                price_warning = "Delayed market data."
            elif data_type == 2:
                price_source = "frozen_" + (price_source or "marketPrice")
                price_warning = "Frozen market data."
        acquisition_kind = (
            quote_observations.acquisition_kind(
                ticker, contract_key, price_source, diagnostic, selected_price=price,
            )
            if price is not None and quote_observations is not None else None
        )

        market_value = qty * price if qty is not None and price is not None else None
        unrealized_pnl = (
            (price - avg_cost) * qty
            if qty is not None and price is not None and avg_cost is not None
            else None
        )
        daily_pnl = (
            (price - close) * qty
            if qty is not None and price is not None and close is not None
            else None
        )
        change_percent = (
            ((price - close) / close) * 100
            if price is not None and close not in (None, 0)
            else None
        )

        data.append(
            {
                "symbol": normalize_symbol(contract.symbol),
                "position": qty,
                "price": price,
                "avgCost": avg_cost,
                "changePercent": change_percent,
                "marketValue": market_value,
                "unrealizedPnL": unrealized_pnl,
                "unrealizedPnLPercent": (
                    (unrealized_pnl / abs(avg_cost * qty)) * 100
                    if unrealized_pnl is not None and avg_cost is not None and qty not in (None, 0) and (avg_cost * qty) != 0
                    else None
                ),
                "dailyPnL": daily_pnl,
                "currency": getattr(contract, "currency", None),
                "security_type": getattr(contract, "secType", None),
                "contract_key": contract_key,
                "price_status": "tws_received" if price is not None else "unavailable",
                "price_source": price_source,
                "price_last_successful_at": quote_success_at if price is not None else None,
                # reqMktData completion is retrieval metadata. A reliable market
                # time is carried separately when the provider supplies one.
                "market_observed_at": None,
                "retrieved_at": quote_success_at if price is not None else None,
                "price_timestamp_kind": "retrieval" if price is not None and quote_success_at else "unknown",
                "acquisition_kind": acquisition_kind,
                "price_warning": price_warning if price is not None else "Current TWS refresh did not supply a usable price.",
            }
        )
    return data


def build_positions_payload(conn, positions, data_source, warning=None, account_id=None):
    started_at = time.perf_counter() if PERF_LOG_ENABLED else None
    normalized_positions = []
    for row in positions or []:
        normalized_row = dict(row)
        if abs(safe_number(normalized_row.get("position")) or 0.0) <= 0:
            continue
        normalized_row["unrealizedPnLPercent"] = compute_unrealized_pnl_percent(normalized_row)
        normalized_row["costBasis"] = compute_cost_basis(normalized_row)
        normalized_positions.append(normalized_row)

    analysis_items = list_analysis_symbols(conn)
    payload = {
        "positions": merge_positions_with_latest_analysis(normalized_positions, analysis_items),
        "data_source": data_source,
        "portfolio_summary": build_portfolio_cash_summary(conn, normalized_positions, account_id=account_id),
    }
    if warning:
        payload["warning"] = warning
    if started_at is not None:
        log_performance("build_positions_payload", started_at, positions=len(payload["positions"]))
    return payload


def get_latest_analysis_context(conn, symbol):
    row = conn.execute(
        """
        SELECT r.id AS analysis_root_id,
               v.id AS analysis_version_id,
               v.score_methodology,
               v.symbol,
               v.company_name,
               v.current_price,
               v.business_model_text,
               v.business_summary_text
        FROM analysis_roots r
        JOIN analysis_versions v ON v.analysis_root_id = r.id
        WHERE r.symbol = ?
        ORDER BY v.version_number DESC
        LIMIT 1
        """,
        (symbol,),
    ).fetchone()
    if not row:
        raise ValueError(f"Analysis for symbol {symbol} not found")

    key_variables = conn.execute(
        """
        SELECT variable_text, variable_type, COALESCE(driver_category, 'Core Driver') AS driver_category, confidence, importance
        FROM analysis_version_key_variables
        WHERE analysis_version_id = ?
        ORDER BY id ASC
        """,
        (row["analysis_version_id"],),
    ).fetchall()
    return {
        "symbol": row["symbol"],
        "company_name": row["company_name"] or row["symbol"],
        "current_price": row["current_price"],
        "business_model": row["business_model_text"] or "",
        "business_summary": row["business_summary_text"] or "",
        "score_methodology": _score_methodology(row),
        "key_variables": [
            {
                "variable": item["variable_text"],
                "type": item["variable_type"],
                "driver_category": normalized_driver_category(item["driver_category"]),
                "confidence": item["confidence"],
                "importance": item["importance"],
                "score_methodology": _score_methodology(row),
            }
            for item in key_variables
        ],
    }


def _normalize_watchpoint_text(value):
    text = str(value or "").strip()
    return text if text else None


def _normalize_earnings_watchpoint_item(raw_item):
    if not isinstance(raw_item, dict):
        return None
    key_variable = _normalize_watchpoint_text(raw_item.get("key_variable"))
    if not key_variable:
        return None
    raw_watchpoints = raw_item.get("watchpoints")
    if not isinstance(raw_watchpoints, list):
        return None
    cleaned = []
    seen = set()
    for raw_watchpoint in raw_watchpoints:
        normalized = _normalize_watchpoint_text(raw_watchpoint)
        if not normalized:
            continue
        dedupe_key = normalized.lower()
        if dedupe_key in seen:
            continue
        seen.add(dedupe_key)
        cleaned.append(normalized)
    if not cleaned:
        return None
    return {
        "key_variable": key_variable,
        "type": str(raw_item.get("type") or "").strip(),
        "watchpoints": cleaned,
    }


def _build_earnings_watchpoints_schema():
    return {
        "name": "earnings_watchpoints",
        "schema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "watchpoints_by_variable": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "properties": {
                            "key_variable": {"type": "string"},
                            "type": {"type": "string"},
                            "watchpoints": {"type": "array", "items": {"type": "string"}},
                        },
                        "required": ["key_variable", "type", "watchpoints"],
                    },
                }
            },
            "required": ["watchpoints_by_variable"],
        },
    }


def _build_earnings_watchpoint_analysis_schema():
    return {
        "name": "earnings_watchpoint_analysis",
        "schema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "watchpoint_results": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "properties": {
                            "watchpoint_id": {"type": "string"},
                            "key_variable": {"type": "string"},
                            "watchpoint": {"type": "string"},
                            "status": {"type": "string"},
                            "result_text": {"type": "string"},
                        },
                        "required": ["watchpoint_id", "key_variable", "watchpoint", "status", "result_text"],
                    },
                }
            },
            "required": ["watchpoint_results"],
        },
    }


def _read_earnings_document_text(storage_path):
    file_path = Path(storage_path)
    if not file_path.is_absolute():
        file_path = BASE_DIR / file_path
    if not file_path.exists():
        return ""
    suffix = file_path.suffix.lower()
    try:
        if suffix in {".txt", ".csv", ".html"}:
            return file_path.read_text(encoding="utf-8", errors="replace")
        if suffix == ".docx":
            with zipfile.ZipFile(file_path) as archive:
                xml_text = archive.read("word/document.xml").decode("utf-8", errors="replace")
            text = re.sub(r"<[^>]+>", " ", xml_text)
            return unescape(re.sub(r"\s+", " ", text)).strip()
        if suffix == ".xlsx":
            with zipfile.ZipFile(file_path) as archive:
                parts = []
                for name in archive.namelist():
                    if name.startswith("xl/worksheets/") and name.endswith(".xml"):
                        parts.append(archive.read(name).decode("utf-8", errors="replace"))
                    if name == "xl/sharedStrings.xml":
                        parts.append(archive.read(name).decode("utf-8", errors="replace"))
            text = " ".join(parts)
            text = re.sub(r"<[^>]+>", " ", text)
            return unescape(re.sub(r"\s+", " ", text)).strip()
        if suffix == ".pdf":
            try:
                from pypdf import PdfReader  # type: ignore

                reader = PdfReader(str(file_path))
                texts = [(page.extract_text() or "") for page in reader.pages]
                return "\n".join(texts).strip()
            except Exception:
                raw = file_path.read_bytes()
                fragments = re.findall(rb"\(([^()]*)\)", raw)
                decoded = []
                for fragment in fragments:
                    text = fragment.decode("latin-1", errors="ignore")
                    text = re.sub(r"\\[nrt]", " ", text)
                    text = text.replace("\\(", "(").replace("\\)", ")").replace("\\\\", "\\")
                    decoded.append(text)
                return re.sub(r"\s+", " ", " ".join(decoded)).strip()
    except Exception:
        return ""
    return ""


def _is_meaningful_extracted_text(text):
    normalized = re.sub(r"\s+", " ", str(text or "")).strip()
    if len(normalized) < 40:
        return False
    letters = re.sub(r"[^A-Za-z0-9]", "", normalized)
    return len(letters) >= 30


def _format_earnings_watchpoints_for_prompt(watchpoints_by_variable):
    lines = []
    for group in watchpoints_by_variable or []:
        key_variable = str(group.get("key_variable") or "").strip() or "Unknown variable"
        group_type = str(group.get("type") or "").strip()
        lines.append(f"Key Variable: {key_variable}{f' ({group_type})' if group_type else ''}")
        for watchpoint in group.get("watchpoints") or []:
            lines.append(f"- {watchpoint}")
    return "\n".join(lines)


def chunk_watchpoints(items, batch_size):
    effective_size = max(1, int(batch_size or 1))
    return [items[idx: idx + effective_size] for idx in range(0, len(items), effective_size)]


def _format_earnings_watchpoint_batch_for_prompt(batch_items):
    lines = []
    grouped = {}
    for item in batch_items:
        key = item["key_variable"]
        grouped.setdefault(key, {"type": item.get("type") or "", "items": []})
        grouped[key]["items"].append(item)
    for key_variable, payload in grouped.items():
        group_type = payload.get("type") or ""
        lines.append(f"Key Variable: {key_variable}{f' ({group_type})' if group_type else ''}")
        for item in payload["items"]:
            lines.append(f"- watchpoint_id={item['watchpoint_id']} | watchpoint={item['watchpoint']}")
    return "\n".join(lines)


def _format_earnings_documents_for_prompt(document_rows):
    blocks = []
    readable_count = 0
    diagnostics = []
    for row in document_rows or []:
        text = _read_earnings_document_text(row["storage_path"])
        meaningful = _is_meaningful_extracted_text(text)
        diagnostics.append(
            {
                "file_name": row.get("original_file_name"),
                "document_type": row.get("document_type"),
                "extracted_chars": len(text or ""),
                "readable": meaningful,
            }
        )
        if not meaningful:
            continue
        readable_count += 1
        text = re.sub(r"\s+", " ", text).strip()[:12000]
        blocks.append(
            "\n".join(
                [
                    f"Document: {row['original_file_name']}",
                    f"Type: {row.get('document_type') or 'Other'}",
                    f"Content:\n{text}",
                ]
            )
        )
    return "\n\n---\n\n".join(blocks), readable_count, diagnostics

def _parse_release_date(value):
    text = str(value or "").strip()
    if not text:
        return None
    try:
        parsed = datetime.strptime(text, "%Y-%m-%d")
        return parsed.strftime("%Y-%m-%d")
    except ValueError as exc:
        raise ValueError("release_date must be in YYYY-MM-DD format") from exc


def _validate_fiscal_quarter(value):
    quarter = str(value or "").strip().upper()
    if quarter not in {"Q1", "Q2", "Q3", "Q4"}:
        raise ValueError("fiscal_quarter must be one of: Q1, Q2, Q3, Q4")
    return quarter


def _build_earnings_review_thesis_snapshot(conn, symbol):
    detail = get_analysis_detail(conn, symbol)
    if not detail:
        raise ValueError(f"Analysis for symbol {symbol} not found")
    version = detail.get("version") or {}
    raw_key_variables = version.get("key_variables") or []
    normalized_key_variables = []
    for item in raw_key_variables:
        if not isinstance(item, dict):
            continue
        variable_text = (
            item.get("variable")
            or item.get("variable_text")
            or item.get("key_variable")
            or item.get("text")
            or ""
        )
        variable_type = (
            item.get("type")
            or item.get("variable_type")
            or item.get("polarity")
            or ""
        )
        normalized_key_variables.append(
            {
                "variable": str(variable_text).strip(),
                "type": str(variable_type).strip(),
                "driver_category": safe_driver_category(item.get("driver_category")),
                "confidence": safe_number(item.get("confidence")),
                "importance": safe_number(item.get("importance")),
            }
        )
    return {
        "symbol": symbol,
        "company_name": version.get("company_name") or symbol,
        "rating": version.get("rating"),
        "current_price": version.get("current_price"),
        "expected_price": version.get("expected_price"),
        "expected_cagr": version.get("expected_cagr"),
        "upside": version.get("upside"),
        "business_model": version.get("business_model") or "",
        "business_summary": version.get("business_summary") or "",
        "key_variables": normalized_key_variables,
        "scenarios": version.get("scenarios") or [],
        "analysis_version_id": version.get("id"),
        "analysis_version_created_at": version.get("created_at"),
    }


def get_earnings_review_watchpoints(conn, earnings_review_id):
    rows = conn.execute(
        """
        SELECT id, key_variable_text, key_variable_type, watchpoints_json, generated_at, display_order
        FROM earnings_review_watchpoints
        WHERE earnings_review_id = ?
        ORDER BY display_order ASC, id ASC
        """,
        (earnings_review_id,),
    ).fetchall()
    items = []
    for row in rows:
        try:
            parsed = json.loads(row["watchpoints_json"] or "[]")
            watchpoints = [str(item).strip() for item in parsed if str(item).strip()]
        except Exception:
            watchpoints = []
        items.append(
            {
                "id": row["id"],
                "key_variable": row["key_variable_text"],
                "type": row["key_variable_type"] or "",
                "watchpoints": watchpoints,
                "watchpoint_ids": [f"{row['id']}:{idx}" for idx, _ in enumerate(watchpoints)],
                "generated_at": row["generated_at"],
            }
        )
    return items


def _replace_earnings_review_watchpoints(conn, earnings_review_id, watchpoints_by_variable):
    now = utc_now_iso()
    conn.execute("DELETE FROM earnings_review_watchpoints WHERE earnings_review_id = ?", (earnings_review_id,))
    for idx, item in enumerate(watchpoints_by_variable):
        conn.execute(
            """
            INSERT INTO earnings_review_watchpoints (
              earnings_review_id, key_variable_text, key_variable_type, watchpoints_json,
              display_order, generated_at, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                earnings_review_id,
                item["key_variable"],
                item.get("type") or "",
                json.dumps(item.get("watchpoints") or [], ensure_ascii=False),
                idx,
                now,
                now,
                now,
            ),
        )


def _safe_upload_filename(filename):
    candidate = Path(filename or "").name.strip()
    if not candidate:
        candidate = "document"
    return "".join(ch if (ch.isalnum() or ch in {"-", "_", "."}) else "_" for ch in candidate)


def _ensure_earnings_review_record(conn, symbol, review_id):
    row = conn.execute(
        "SELECT id, symbol FROM earnings_reviews WHERE id = ? AND symbol = ?",
        (review_id, symbol),
    ).fetchone()
    if not row:
        raise ValueError(f"Earnings review record {review_id} not found for symbol {symbol}")
    return row


def list_earnings_review_documents(conn, symbol, review_id):
    _ensure_earnings_review_record(conn, symbol, review_id)
    rows = conn.execute(
        """
        SELECT id, original_file_name, document_type, mime_type, file_size, uploaded_at, created_at, updated_at
        FROM earnings_review_documents
        WHERE earnings_review_id = ?
        ORDER BY uploaded_at DESC, id DESC
        """,
        (review_id,),
    ).fetchall()
    return [dict(row) for row in rows]


def _list_earnings_review_documents_with_storage(conn, review_id):
    rows = conn.execute(
        """
        SELECT id, original_file_name, storage_path, document_type, mime_type, file_size, uploaded_at
        FROM earnings_review_documents
        WHERE earnings_review_id = ?
        ORDER BY uploaded_at DESC, id DESC
        """,
        (review_id,),
    ).fetchall()
    return [dict(row) for row in rows]


def list_earnings_review_watchpoint_results(conn, review_id):
    rows = conn.execute(
        """
        SELECT key_variable_text, watchpoint_text, status, result_text, analysed_at, updated_at
        FROM earnings_review_watchpoint_results
        WHERE earnings_review_id = ?
        ORDER BY id ASC
        """,
        (review_id,),
    ).fetchall()
    return [dict(row) for row in rows]


def clear_earnings_review_watchpoint_results(conn, review_id):
    conn.execute("DELETE FROM earnings_review_watchpoint_results WHERE earnings_review_id = ?", (review_id,))
    conn.commit()


def recalculate_earnings_review_status(conn, review_id):
    documents_count = conn.execute(
        "SELECT COUNT(*) AS c FROM earnings_review_documents WHERE earnings_review_id = ?",
        (review_id,),
    ).fetchone()["c"]
    if int(documents_count or 0) > 0:
        new_status = EARNINGS_REVIEW_STATUS_DOCUMENTS_UPLOADED
    else:
        watchpoints_count = conn.execute(
            "SELECT COUNT(*) AS c FROM earnings_review_watchpoints WHERE earnings_review_id = ?",
            (review_id,),
        ).fetchone()["c"]
        new_status = (
            EARNINGS_REVIEW_STATUS_WATCHPOINTS_GENERATED
            if int(watchpoints_count or 0) > 0
            else EARNINGS_REVIEW_STATUS_DRAFT
        )
    conn.execute(
        "UPDATE earnings_reviews SET status = ?, updated_at = ? WHERE id = ?",
        (new_status, utc_now_iso(), review_id),
    )
    conn.commit()
    return new_status


def save_earnings_review_document(
    conn,
    symbol,
    review_id,
    document_type,
    original_file_name,
    payload,
    mime_type=None,
):
    _ensure_earnings_review_record(conn, symbol, review_id)
    if document_type not in EARNINGS_REVIEW_ALLOWED_DOCUMENT_TYPES:
        raise ValueError("Invalid document type.")
    safe_original_name = _safe_upload_filename(original_file_name)
    extension = Path(safe_original_name).suffix.lower()
    if extension not in EARNINGS_REVIEW_ALLOWED_FILE_EXTENSIONS:
        raise ValueError("Unsupported file type. Allowed: pdf, txt, docx, csv, xlsx, html.")
    if payload is None or len(payload) <= 0:
        raise ValueError("A file is required.")
    if len(payload) > EARNINGS_REVIEW_MAX_DOCUMENT_BYTES:
        raise ValueError("File is too large. Maximum size is 15 MB.")

    review_dir = UPLOADS_DIR / "earnings_reviews" / str(review_id)
    review_dir.mkdir(parents=True, exist_ok=True)
    stored_name = f"{uuid.uuid4().hex}{extension}"
    storage_path = review_dir / stored_name
    storage_path.write_bytes(payload)
    now = utc_now_iso()
    cursor = conn.execute(
        """
        INSERT INTO earnings_review_documents (
          earnings_review_id, original_file_name, storage_path, document_type,
          mime_type, file_size, uploaded_at, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            review_id,
            safe_original_name,
            str(storage_path),
            document_type,
            (mime_type or "").strip() or None,
            len(payload),
            now,
            now,
            now,
        ),
    )
    conn.commit()
    recalculate_earnings_review_status(conn, review_id)
    row = conn.execute(
        """
        SELECT id, original_file_name, document_type, mime_type, file_size, uploaded_at, created_at, updated_at
        FROM earnings_review_documents
        WHERE id = ?
        """,
        (cursor.lastrowid,),
    ).fetchone()
    return dict(row)


def delete_earnings_review_document(conn, symbol, review_id, document_id):
    _ensure_earnings_review_record(conn, symbol, review_id)
    row = conn.execute(
        """
        SELECT id, storage_path
        FROM earnings_review_documents
        WHERE id = ? AND earnings_review_id = ?
        """,
        (document_id, review_id),
    ).fetchone()
    if not row:
        raise ValueError("Document not found.")
    storage_path = Path(row["storage_path"])
    if not storage_path.is_absolute():
        storage_path = BASE_DIR / storage_path
    conn.execute("DELETE FROM earnings_review_documents WHERE id = ? AND earnings_review_id = ?", (document_id, review_id))
    conn.commit()
    try:
        if storage_path.exists():
            storage_path.unlink()
    except OSError:
        logger.warning("Unable to remove earnings review document file %s", storage_path)
    recalculate_earnings_review_status(conn, review_id)


def get_earnings_review_document_download(conn, symbol, review_id, document_id):
    _ensure_earnings_review_record(conn, symbol, review_id)
    row = conn.execute(
        """
        SELECT id, original_file_name, storage_path, mime_type
        FROM earnings_review_documents
        WHERE id = ? AND earnings_review_id = ?
        """,
        (document_id, review_id),
    ).fetchone()
    if not row:
        raise ValueError("Document not found.")
    file_path = Path(row["storage_path"])
    if not file_path.is_absolute():
        file_path = BASE_DIR / file_path
    if not file_path.exists():
        raise ValueError("Document file is missing.")
    return dict(row), file_path


def build_earnings_review_symbols_payload(conn):
    rows = conn.execute(
        """
        SELECT symbol
        FROM earnings_review_symbols
        ORDER BY symbol ASC
        """
    ).fetchall()
    analysis_by_symbol = {row["symbol"]: row for row in list_analysis_symbols(conn)}
    items = []
    for row in rows:
        symbol = row["symbol"]
        analysis = analysis_by_symbol.get(symbol) or {}
        latest_status_row = conn.execute(
            """
            SELECT fiscal_year, fiscal_quarter, status
            FROM earnings_reviews
            WHERE symbol = ?
            ORDER BY fiscal_year DESC,
                     CASE fiscal_quarter WHEN 'Q4' THEN 4 WHEN 'Q3' THEN 3 WHEN 'Q2' THEN 2 ELSE 1 END DESC,
                     id DESC
            LIMIT 1
            """,
            (symbol,),
        ).fetchone()
        latest_quarter = None
        if latest_status_row:
            latest_quarter = f"FY{latest_status_row['fiscal_year']} {latest_status_row['fiscal_quarter']}"
        items.append(
            {
                "symbol": symbol,
                "rating": analysis.get("rating"),
                "latest_quarter": latest_quarter,
                "latest_review_status": latest_status_row["status"] if latest_status_row else None,
            }
        )
    return {"items": items}


def list_earnings_review_symbols(conn):
    return build_earnings_review_symbols_payload(conn)["items"]


def add_earnings_review_symbol(conn, symbol):
    normalized = normalize_symbol(symbol)
    if not normalized:
        raise ValueError("Symbol is required.")
    exists = conn.execute("SELECT 1 FROM analysis_roots WHERE symbol = ?", (normalized,)).fetchone()
    if not exists:
        raise ValueError("Symbol not found in Analysis.")
    duplicate = conn.execute("SELECT 1 FROM earnings_review_symbols WHERE symbol = ?", (normalized,)).fetchone()
    if duplicate:
        raise ValueError("Symbol already exists in Earnings Review.")
    now = utc_now_iso()
    conn.execute(
        "INSERT INTO earnings_review_symbols (symbol, created_at, updated_at) VALUES (?, ?, ?)",
        (normalized, now, now),
    )
    conn.commit()
    return normalized


def get_earnings_review_symbol_history(conn, symbol):
    analysis_context = get_latest_analysis_context(conn, symbol)
    reviews = conn.execute(
        """
        SELECT id, fiscal_year, fiscal_quarter, release_date, status, watchpoints_generated_at, created_at, updated_at
        FROM earnings_reviews
        WHERE symbol = ?
        ORDER BY fiscal_year DESC, fiscal_quarter DESC, id DESC
        """,
        (symbol,),
    ).fetchall()
    records = []
    for row in reviews:
        count_row = conn.execute(
            "SELECT COUNT(*) AS count FROM earnings_review_watchpoints WHERE earnings_review_id = ?",
            (row["id"],),
        ).fetchone()
        records.append(
            {
                "id": row["id"],
                "fiscal_year": row["fiscal_year"],
                "fiscal_quarter": row["fiscal_quarter"],
                "release_date": row["release_date"],
                "status": row["status"],
                "watchpoints_generated_at": row["watchpoints_generated_at"],
                "watchpoints_count": int(count_row["count"] or 0),
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
            }
        )

    return {
        "symbol": symbol,
        "company_name": analysis_context.get("company_name") or symbol,
        "records": records,
    }


def create_earnings_review_record(conn, symbol, fiscal_year, fiscal_quarter, release_date=None):
    now = utc_now_iso()
    normalized_quarter = _validate_fiscal_quarter(fiscal_quarter)
    try:
        year = int(fiscal_year)
    except (TypeError, ValueError) as exc:
        raise ValueError("fiscal_year must be a valid integer") from exc
    if year < 1900 or year > 2200:
        raise ValueError("fiscal_year must be between 1900 and 2200")
    normalized_release_date = _parse_release_date(release_date)
    snapshot = _build_earnings_review_thesis_snapshot(conn, symbol)

    try:
        conn.execute(
            """
            INSERT INTO earnings_reviews (
              symbol, company_name_snapshot, fiscal_year, fiscal_quarter, release_date,
              status, thesis_snapshot_json, watchpoints_generated_at, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, NULL, ?, ?)
            """,
            (
                symbol,
                snapshot.get("company_name") or symbol,
                year,
                normalized_quarter,
                normalized_release_date,
                EARNINGS_REVIEW_STATUS_DRAFT,
                json.dumps(snapshot, ensure_ascii=False),
                now,
                now,
            ),
        )
    except sqlite3.IntegrityError as exc:
        raise ValueError(f"Earnings review already exists for {symbol} {year} {normalized_quarter}") from exc

    review_id = conn.execute("SELECT last_insert_rowid() AS id").fetchone()["id"]
    conn.commit()
    return get_earnings_review_record_detail(conn, symbol, review_id)


def get_earnings_review_record_detail(conn, symbol, review_id):
    row = conn.execute(
        """
        SELECT id, symbol, company_name_snapshot, fiscal_year, fiscal_quarter, release_date,
               status, thesis_snapshot_json, watchpoints_generated_at, created_at, updated_at
        FROM earnings_reviews
        WHERE id = ? AND symbol = ?
        """,
        (review_id, symbol),
    ).fetchone()
    if not row:
        raise ValueError(f"Earnings review record not found for symbol={symbol} id={review_id}")
    try:
        snapshot = json.loads(row["thesis_snapshot_json"] or "{}")
        if not isinstance(snapshot, dict):
            snapshot = {}
    except Exception:
        snapshot = {}
    watchpoints = get_earnings_review_watchpoints(conn, row["id"])
    documents = list_earnings_review_documents(conn, symbol, row["id"])
    watchpoint_results = list_earnings_review_watchpoint_results(conn, row["id"])
    normalized_snapshot_key_variables = []
    for item in snapshot.get("key_variables") or []:
        if not isinstance(item, dict):
            continue
        normalized_snapshot_key_variables.append(
            {
                "variable": str(
                    item.get("variable")
                    or item.get("variable_text")
                    or item.get("key_variable")
                    or item.get("text")
                    or ""
                ).strip(),
                "type": str(
                    item.get("type")
                    or item.get("variable_type")
                    or item.get("polarity")
                    or ""
                ).strip(),
                "driver_category": safe_driver_category(item.get("driver_category")),
                "confidence": safe_number(item.get("confidence")),
                "importance": safe_number(item.get("importance")),
            }
        )
    return {
        "id": row["id"],
        "symbol": row["symbol"],
        "company_name_snapshot": row["company_name_snapshot"] or snapshot.get("company_name") or row["symbol"],
        "fiscal_year": row["fiscal_year"],
        "fiscal_quarter": row["fiscal_quarter"],
        "release_date": row["release_date"],
        "status": row["status"],
        "watchpoints_generated_at": row["watchpoints_generated_at"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "thesis_snapshot": snapshot,
        "key_variables_snapshot": normalized_snapshot_key_variables,
        "watchpoints_by_variable": watchpoints,
        "watchpoint_results": watchpoint_results,
        "documents": documents,
    }


def generate_earnings_watchpoints_for_review(conn, symbol, review_id):
    if not OPENAI_API_KEY:
        raise RuntimeError("OPENAI_API_KEY is required for earnings watchpoint generation")

    detail = get_earnings_review_record_detail(conn, symbol, review_id)
    snapshot = detail.get("thesis_snapshot") or {}
    templates, sources = get_prompt_templates_for_keys(
        conn,
        EARNINGS_REVIEW_WORKFLOW_PROMPT_KEYS,
        purpose="earnings_watchpoints",
    )
    template = templates[ANALYSIS_PROMPT_SETTING_KEY_EARNINGS_WATCHPOINTS]
    template_source = sources[ANALYSIS_PROMPT_SETTING_KEY_EARNINGS_WATCHPOINTS]
    prompt_context = build_prompt_context(
        symbol=snapshot.get("symbol") or symbol,
        price=snapshot.get("current_price"),
        company_name=snapshot.get("company_name") or detail.get("company_name_snapshot") or symbol,
        business_model=snapshot.get("business_model") or "",
        business_summary=snapshot.get("business_summary") or "",
        key_variables=snapshot.get("key_variables") or [],
    )
    prompt_text = render_prompt_template(template, prompt_context)
    response = request_ai_step("earnings_watchpoints", prompt_text, _build_earnings_watchpoints_schema())
    raw_items = response.get("watchpoints_by_variable") if isinstance(response, dict) else None
    if not isinstance(raw_items, list):
        raise AnalysisValidationError("earnings_watchpoints.watchpoints_by_variable must be an array")
    normalized_items = [item for item in (_normalize_earnings_watchpoint_item(raw) for raw in raw_items) if item]
    if not normalized_items:
        raise AnalysisValidationError("No valid watchpoints_by_variable entries were returned by AI")
    _replace_earnings_review_watchpoints(conn=conn, earnings_review_id=review_id, watchpoints_by_variable=normalized_items)
    clear_earnings_review_watchpoint_results(conn, review_id)
    now = utc_now_iso()
    conn.execute(
        """
        UPDATE earnings_reviews
        SET watchpoints_generated_at = ?, updated_at = ?
        WHERE id = ? AND symbol = ?
        """,
        (
            now,
            now,
            review_id,
            symbol,
        ),
    )
    logger.info(
        "Generated earnings watchpoints review_id=%s symbol=%s prompt_source=%s groups=%s",
        review_id,
        symbol,
        template_source,
        len(normalized_items),
    )
    conn.commit()
    recalculate_earnings_review_status(conn, review_id)
    return get_earnings_review_record_detail(conn, symbol, review_id)


def analyze_earnings_watchpoints_for_review(conn, symbol, review_id):
    if not OPENAI_API_KEY:
        raise RuntimeError("OPENAI_API_KEY is required for earnings watchpoint analysis")
    detail = get_earnings_review_record_detail(conn, symbol, review_id)
    watchpoints_by_variable = detail.get("watchpoints_by_variable") or []
    if not watchpoints_by_variable:
        raise ValueError("Generate earnings watchpoints before analysing them.")
    documents = _list_earnings_review_documents_with_storage(conn, review_id)
    if not documents:
        raise ValueError("Upload at least one earnings document before analysing watchpoints.")

    watchpoint_items = []
    for group in watchpoints_by_variable:
        key_variable = str(group.get("key_variable") or "").strip()
        group_type = str(group.get("type") or "").strip()
        group_id = str(group.get("id") or "").strip()
        group_watchpoint_ids = group.get("watchpoint_ids") or []
        if not key_variable:
            continue
        for idx, watchpoint in enumerate(group.get("watchpoints") or []):
            normalized_watchpoint = str(watchpoint).strip()
            if not normalized_watchpoint:
                continue
            watchpoint_id = str(group_watchpoint_ids[idx] if idx < len(group_watchpoint_ids) else "").strip()
            if not watchpoint_id:
                watchpoint_id = f"{group_id or key_variable}:{idx}"
            watchpoint_items.append(
                {
                    "watchpoint_id": watchpoint_id,
                    "key_variable": key_variable,
                    "type": group_type,
                    "watchpoint": normalized_watchpoint,
                }
            )
    if not watchpoint_items:
        raise ValueError("Generate earnings watchpoints before analysing them.")

    snapshot = detail.get("thesis_snapshot") or {}
    templates, sources = get_prompt_templates_for_keys(
        conn,
        EARNINGS_REVIEW_WORKFLOW_PROMPT_KEYS,
        purpose="earnings_watchpoint_analysis",
    )
    template = templates[ANALYSIS_PROMPT_SETTING_KEY_EARNINGS_WATCHPOINT_ANALYSIS]
    template_source = sources[ANALYSIS_PROMPT_SETTING_KEY_EARNINGS_WATCHPOINT_ANALYSIS]
    documents_text, readable_count, diagnostics = _format_earnings_documents_for_prompt(documents)
    logger.info(
        "Earnings document extraction summary review_id=%s symbol=%s total=%s readable=%s diagnostics=%s",
        review_id,
        symbol,
        len(documents),
        readable_count,
        diagnostics,
    )
    if readable_count <= 0 or not documents_text.strip():
        raise ValueError("Analysis could not run because no readable text could be extracted from the uploaded documents.")

    all_results_by_id = {}
    batches = chunk_watchpoints(watchpoint_items, batch_size=4)
    for batch_index, batch in enumerate(batches, start=1):
        batch_by_id = {item["watchpoint_id"]: item for item in batch}
        expected_ids = set(batch_by_id.keys())
        prompt_context = build_prompt_context(
            symbol=snapshot.get("symbol") or symbol,
            company_name=snapshot.get("company_name") or detail.get("company_name_snapshot") or symbol,
            business_model=snapshot.get("business_model") or "",
            business_summary=snapshot.get("business_summary") or "",
            key_variables=snapshot.get("key_variables") or [],
            earnings_watchpoints=_format_earnings_watchpoint_batch_for_prompt(batch),
            earnings_documents=documents_text,
        )
        prompt_text = render_prompt_template(template, prompt_context)
        def _run_batch_request(batch_prompt_text):
            attempts = (1, 2)
            response_payload = None
            last_timeout_exc = None
            for attempt in attempts:
                timeout_seconds = get_ai_step_timeout("earnings_watchpoint_analysis", attempt=attempt)
                logger.info(
                    "Earnings watchpoint analysis attempt symbol=%s review_id=%s batch=%s/%s attempt=%s watchpoints=%s documents=%s extracted_chars=%s prompt_chars=%s timeout=%.1f",
                    symbol,
                    review_id,
                    batch_index,
                    len(batches),
                    attempt,
                    len(batch),
                    len(documents),
                    len(documents_text),
                    len(batch_prompt_text),
                    timeout_seconds,
                )
                try:
                    response_payload = request_ai_step(
                        "earnings_watchpoint_analysis",
                        batch_prompt_text,
                        _build_earnings_watchpoint_analysis_schema(),
                        attempt=attempt,
                    )
                    break
                except RuntimeError as exc:
                    is_timeout = "timed out on step earnings_watchpoint_analysis" in str(exc).lower()
                    if is_timeout and attempt == 1:
                        last_timeout_exc = exc
                        logger.warning(
                            "Earnings watchpoint analysis timeout on batch %s/%s. Retrying once with longer timeout.",
                            batch_index,
                            len(batches),
                        )
                        continue
                    if is_timeout:
                        last_timeout_exc = exc
                    logger.exception(
                        "Earnings watchpoint analysis failed on batch %s/%s attempt %s",
                        batch_index,
                        len(batches),
                        attempt,
                    )
                    raise ValueError(
                        f"Earnings watchpoint analysis failed on batch {batch_index}/{len(batches)}."
                    ) from exc
            if response_payload is None and last_timeout_exc is not None:
                raise RuntimeError(
                    f"Earnings watchpoint analysis timed out on batch {batch_index}/{len(batches)} after retry."
                ) from last_timeout_exc
            return response_payload

        def _validate_batch_response(response_payload):
            raw_items = response_payload.get("watchpoint_results") if isinstance(response_payload, dict) else None
            if not isinstance(raw_items, list):
                raise AnalysisValidationError(
                    f"earnings_watchpoint_analysis.watchpoint_results must be an array for batch {batch_index}/{len(batches)}"
                )
            returned_ids = []
            duplicates = set()
            batch_results = {}
            for raw in raw_items:
                if not isinstance(raw, dict):
                    continue
                watchpoint_id = str(raw.get("watchpoint_id") or "").strip()
                key_variable = str(raw.get("key_variable") or "").strip()
                watchpoint = str(raw.get("watchpoint") or "").strip()
                status = str(raw.get("status") or "").strip()
                result_text = str(raw.get("result_text") or "").strip()
                if not watchpoint_id:
                    continue
                if watchpoint_id in returned_ids:
                    duplicates.add(watchpoint_id)
                returned_ids.append(watchpoint_id)
                if watchpoint_id not in expected_ids:
                    continue
                if status not in EARNINGS_WATCHPOINT_ANALYSIS_ALLOWED_STATUSES or not result_text:
                    continue
                batch_results[watchpoint_id] = (key_variable, watchpoint, status, result_text)

            returned_ids_set = set(returned_ids)
            missing_ids = sorted(expected_ids - returned_ids_set)
            extra_ids = sorted(returned_ids_set - expected_ids)
            duplicate_ids = sorted(duplicates)
            logger.info(
                "Earnings watchpoint batch validation review_id=%s symbol=%s batch=%s/%s expected_ids=%s returned_ids=%s missing_ids=%s duplicate_ids=%s extra_ids=%s",
                review_id,
                symbol,
                batch_index,
                len(batches),
                sorted(expected_ids),
                sorted(returned_ids_set),
                missing_ids,
                duplicate_ids,
                extra_ids,
            )
            is_valid = not missing_ids and not duplicate_ids and not extra_ids and len(batch_results) == len(expected_ids)
            return is_valid, batch_results, missing_ids, duplicate_ids, extra_ids

        response = _run_batch_request(prompt_text)
        is_valid, batch_results, missing_ids, duplicate_ids, extra_ids = _validate_batch_response(response)
        if not is_valid:
            repair_prompt = (
                f"{prompt_text}\n\nSTRICT RETRY INSTRUCTIONS:\n"
                "- Return exactly one item for every watchpoint_id in this batch.\n"
                "- Preserve each watchpoint_id exactly.\n"
                "- Do not add any extra watchpoint_id.\n"
                "- If evidence is insufficient, still return that watchpoint_id with status Unclear.\n"
                "- Output must be valid JSON matching schema."
            )
            logger.warning(
                "Retrying batch %s/%s due to incomplete/invalid ID mapping. missing=%s duplicate=%s extra=%s",
                batch_index,
                len(batches),
                missing_ids,
                duplicate_ids,
                extra_ids,
            )
            response = _run_batch_request(repair_prompt)
            is_valid, batch_results, missing_ids, duplicate_ids, extra_ids = _validate_batch_response(response)
            if not is_valid:
                raise AnalysisValidationError(
                    f"AI output did not return valid analysis for every watchpoint_id in batch {batch_index}/{len(batches)}."
                )

        all_results_by_id.update(batch_results)

    normalized_results = [
        (
            item["key_variable"],
            item["watchpoint"],
            all_results_by_id[item["watchpoint_id"]][2],
            all_results_by_id[item["watchpoint_id"]][3],
        )
        for item in watchpoint_items
        if item["watchpoint_id"] in all_results_by_id
    ]
    if len(normalized_results) != len(watchpoint_items):
        raise AnalysisValidationError("AI output did not return valid analysis for every watchpoint.")

    now = utc_now_iso()
    conn.execute("DELETE FROM earnings_review_watchpoint_results WHERE earnings_review_id = ?", (review_id,))
    for key_variable, watchpoint, status, result_text in normalized_results:
        conn.execute(
            """
            INSERT INTO earnings_review_watchpoint_results (
              earnings_review_id, key_variable_text, watchpoint_text, status, result_text,
              analysed_at, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (review_id, key_variable, watchpoint, status, result_text, now, now, now),
        )
    conn.execute(
        "UPDATE earnings_reviews SET status = ?, updated_at = ? WHERE id = ? AND symbol = ?",
        (EARNINGS_REVIEW_STATUS_WATCHPOINTS_ANALYSED, now, review_id, symbol),
    )
    logger.info(
        "Analysed earnings watchpoints review_id=%s symbol=%s prompt_source=%s results=%s",
        review_id,
        symbol,
        template_source,
        len(normalized_results),
    )
    conn.commit()
    return get_earnings_review_record_detail(conn, symbol, review_id)


def generate_earnings_watchpoints(conn, symbol):
    """Backward-compatible helper: generate for the latest review record of a symbol."""
    latest = conn.execute(
        """
        SELECT id
        FROM earnings_reviews
        WHERE symbol = ?
        ORDER BY fiscal_year DESC, fiscal_quarter DESC, id DESC
        LIMIT 1
        """,
        (symbol,),
    ).fetchone()
    if not latest:
        raise ValueError(f"No earnings review record exists for symbol {symbol}")
    return generate_earnings_watchpoints_for_review(conn, symbol, int(latest["id"]))


def _parse_iso_datetime(value):
    text = str(value or "").strip()
    if not text:
        return None
    normalized = text.replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(normalized)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed
    except Exception:
        return None


def _normalize_event_sources(value):
    if not isinstance(value, list):
        return []
    dedupe = set()
    normalized = []
    for raw in value:
        if not isinstance(raw, dict):
            continue
        title = str(raw.get("title", "")).strip()
        url = str(raw.get("url", "")).strip()
        source_name = str(raw.get("source_name", "")).strip()
        published_at = str(raw.get("published_at", "")).strip()
        if not (title or url or source_name):
            continue
        key = (title.lower(), url.lower(), source_name.lower(), published_at)
        if key in dedupe:
            continue
        dedupe.add(key)
        normalized.append(
            {
                "title": title,
                "url": url,
                "source_name": source_name,
                "published_at": published_at,
            }
        )
    return normalized


def _choose_alert_event_date(raw_event_date, event_sources):
    dated_sources = [src for src in event_sources if _parse_iso_datetime(src.get("published_at"))]
    if dated_sources:
        # Deterministic rule: use earliest reliable source date to anchor first known event publication.
        dated_sources.sort(key=lambda src: _parse_iso_datetime(src.get("published_at")))
        return dated_sources[0].get("published_at")
    return str(raw_event_date or "").strip() or None


def _normalize_recent_event_alert(item):
    if not isinstance(item, dict):
        return None
    alert_type = str(item.get("alert_type", "")).strip()
    event_summary = str(item.get("event_summary", "")).strip()
    impact_summary = str(item.get("impact_summary", "")).strip()
    if alert_type not in ALLOWED_ALERT_TYPES or not event_summary or not impact_summary:
        return None
    affected_variables = item.get("affected_variables")
    if isinstance(affected_variables, list):
        affected_variables = [str(value).strip() for value in affected_variables if str(value).strip()]
    else:
        affected_variables = []
    event_sources = _normalize_event_sources(item.get("event_sources"))
    event_date = _choose_alert_event_date(item.get("event_date"), event_sources)
    return {
        "alert_type": alert_type,
        "event_date": event_date,
        "event_summary": event_summary,
        "impact_summary": impact_summary,
        "affected_variables": affected_variables,
        "event_sources": event_sources,
        "suggested_action": str(item.get("suggested_action", "")).strip(),
    }


def get_latest_scenario_build_timestamp(conn, symbol):
    row = conn.execute(
        """
        SELECT MAX(v.created_at) AS latest_created_at
        FROM analysis_roots r
        JOIN analysis_versions v ON v.analysis_root_id = r.id
        WHERE r.symbol = ?
        """,
        (symbol,),
    ).fetchone()
    return row["latest_created_at"] if row else None


def get_last_recent_event_check_timestamp(conn, symbol):
    row = conn.execute(
        "SELECT MAX(checked_at) AS last_checked_at FROM recent_event_checks WHERE symbol = ?",
        (symbol,),
    ).fetchone()
    return row["last_checked_at"] if row else None


def get_recent_event_search_cutoff(conn, symbol):
    last_check = _parse_iso_datetime(get_last_recent_event_check_timestamp(conn, symbol))
    latest_scenario = _parse_iso_datetime(get_latest_scenario_build_timestamp(conn, symbol))
    candidates = [dt for dt in (last_check, latest_scenario) if dt]
    if not candidates:
        return None
    return max(candidates).isoformat()


def _is_alert_after_cutoff(alert, cutoff_iso):
    if not cutoff_iso:
        return True
    cutoff_dt = _parse_iso_datetime(cutoff_iso)
    event_dt = _parse_iso_datetime(alert.get("event_date"))
    if not cutoff_dt or not event_dt:
        return False
    return event_dt > cutoff_dt


def record_recent_event_check(conn, symbol, cutoff_used, alerts_created_count, events_found_count):
    conn.execute(
        """
        INSERT INTO recent_event_checks (symbol, checked_at, cutoff_used, alerts_created_count, events_found_count)
        VALUES (?, ?, ?, ?, ?)
        """,
        (symbol, utc_now_iso(), cutoff_used, int(alerts_created_count), int(events_found_count)),
    )


def insert_recent_event_alert(conn, context, alert, prompt_used, raw_response, search_cutoff_used=None):
    now = utc_now_iso()
    # Deterministic dedupe: keep exactly one alert per
    # (symbol, alert_type, event_summary, impact_summary) regardless of status.
    try:
        conn.execute(
            """
            INSERT INTO thesis_review_alerts (
              symbol, company_name, alert_type, status, event_date, event_summary,
              impact_summary, affected_variables_json, event_sources_json, search_cutoff_used,
              suggested_action, prompt_used, raw_response_json, created_at, updated_at
            ) VALUES (?, ?, ?, 'New', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                context["symbol"],
                context["company_name"],
                alert["alert_type"],
                alert.get("event_date"),
                alert["event_summary"],
                alert["impact_summary"],
                json.dumps(alert["affected_variables"], ensure_ascii=False),
                json.dumps(alert.get("event_sources", []), ensure_ascii=False),
                search_cutoff_used,
                alert["suggested_action"],
                prompt_used,
                json.dumps(raw_response, ensure_ascii=False),
                now,
                now,
            ),
        )
        return True
    except sqlite3.IntegrityError:
        return False


def _merge_alert_items_by_event(items):
    merged = {}
    for alert in items:
        key = (alert["alert_type"], alert["event_summary"], alert["impact_summary"])
        if key not in merged:
            merged[key] = dict(alert)
            continue
        existing = merged[key]
        existing_sources = _normalize_event_sources((existing.get("event_sources") or []) + (alert.get("event_sources") or []))
        existing["event_sources"] = existing_sources
        existing_date = _parse_iso_datetime(existing.get("event_date"))
        incoming_date = _parse_iso_datetime(alert.get("event_date"))
        if incoming_date and (not existing_date or incoming_date < existing_date):
            existing["event_date"] = alert.get("event_date")
    return list(merged.values())


def _normalize_recent_event_candidate(item):
    if not isinstance(item, dict):
        return None
    event_title = str(item.get("event_title", "")).strip()
    event_summary = str(item.get("event_summary", "")).strip()
    event_sources = _normalize_event_sources(item.get("event_sources"))
    event_date = _choose_alert_event_date(item.get("event_date"), event_sources)
    if not event_title and not event_summary:
        return None
    if not event_summary:
        event_summary = event_title
    if not event_title:
        event_title = event_summary
    return {
        "event_title": event_title,
        "event_summary": event_summary,
        "event_date": event_date,
        "event_sources": event_sources,
    }


def _is_candidate_after_cutoff(candidate, cutoff_iso):
    if not cutoff_iso:
        return True
    cutoff_dt = _parse_iso_datetime(cutoff_iso)
    event_dt = _parse_iso_datetime(candidate.get("event_date"))
    if not cutoff_dt or not event_dt:
        return False
    return event_dt > cutoff_dt


def _merge_candidate_events(items):
    merged = {}
    for candidate in items:
        key = ((candidate.get("event_title") or "").lower(), (candidate.get("event_summary") or "").lower())
        if key not in merged:
            merged[key] = dict(candidate)
            continue
        existing = merged[key]
        existing["event_sources"] = _normalize_event_sources((existing.get("event_sources") or []) + (candidate.get("event_sources") or []))
        existing_date = _parse_iso_datetime(existing.get("event_date"))
        incoming_date = _parse_iso_datetime(candidate.get("event_date"))
        if incoming_date and (not existing_date or incoming_date < existing_date):
            existing["event_date"] = candidate.get("event_date")
    return list(merged.values())


def _build_recent_event_candidate_schema():
    return {
        "name": "analysis_recent_event_candidates",
        "schema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "symbol": {"type": "string"},
                "event_candidates": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "properties": {
                            "event_title": {"type": "string"},
                            "event_summary": {"type": "string"},
                            "event_date": {"type": "string"},
                            "event_sources": {
                                "type": "array",
                                "items": {
                                    "type": "object",
                                    "additionalProperties": False,
                                    "properties": {
                                        "title": {"type": "string"},
                                        "url": {"type": "string"},
                                        "source_name": {"type": "string"},
                                        "published_at": {"type": "string"},
                                    },
                                    "required": ["title", "url", "source_name", "published_at"],
                                },
                            },
                        },
                        "required": ["event_title", "event_summary", "event_date", "event_sources"],
                    },
                },
            },
            "required": ["symbol", "event_candidates"],
        },
    }


def _build_recent_event_check_schema():
    return {
        "name": "analysis_recent_events",
        "schema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "symbol": {"type": "string"},
                "alerts": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "properties": {
                            "alert_type": {"type": "string"},
                            "event_date": {"type": "string"},
                            "event_summary": {"type": "string"},
                            "impact_summary": {"type": "string"},
                            "affected_variables": {"type": "array", "items": {"type": "string"}},
                            "suggested_action": {"type": "string"},
                            "event_sources": {
                                "type": "array",
                                "items": {
                                    "type": "object",
                                    "additionalProperties": False,
                                    "properties": {
                                        "title": {"type": "string"},
                                        "url": {"type": "string"},
                                        "source_name": {"type": "string"},
                                        "published_at": {"type": "string"},
                                    },
                                    "required": ["title", "url", "source_name", "published_at"],
                                },
                            },
                        },
                        "required": [
                            "alert_type",
                            "event_date",
                            "event_summary",
                            "impact_summary",
                            "affected_variables",
                            "suggested_action",
                            "event_sources",
                        ],
                    },
                },
            },
            "required": ["symbol", "alerts"],
        },
    }


def run_recent_event_check(conn, symbols):
    templates, _sources = get_prompt_templates_for_keys(
        conn,
        RECENT_EVENT_WORKFLOW_PROMPT_KEYS,
        purpose="recent_event_check",
    )
    candidate_template = templates[ANALYSIS_PROMPT_SETTING_KEY_RECENT_EVENT_CANDIDATE]
    check_template = templates[ANALYSIS_PROMPT_SETTING_KEY_RECENT_EVENT_CHECK]

    summary = {
        "symbols_checked": 0,
        "alerts_created": 0,
        "no_material_impact_count": 0,
        "errors_count": 0,
        "errors": [],
    }

    for symbol in symbols:
        summary["symbols_checked"] += 1
        cutoff_used = get_recent_event_search_cutoff(conn, symbol)
        try:
            context = get_latest_analysis_context(conn, symbol)

            # Step 2: discover post-cutoff candidate events.
            candidate_prompt = render_recent_event_prompt(
                candidate_template,
                build_prompt_context(
                    symbol=context["symbol"],
                    price=context["current_price"],
                    company_name=context["company_name"],
                    business_model=context["business_model"],
                    business_summary=context["business_summary"],
                    key_variables=context["key_variables"],
                    event_search_cutoff=cutoff_used or "none",
                ),
            )
            candidate_response = request_ai_step("recent_event_candidates", candidate_prompt, _build_recent_event_candidate_schema())
            raw_candidates = candidate_response.get("event_candidates") if isinstance(candidate_response, dict) else None
            raw_candidates = raw_candidates if isinstance(raw_candidates, list) else []
            normalized_candidates = [item for item in (_normalize_recent_event_candidate(raw) for raw in raw_candidates) if item]
            normalized_candidates = _merge_candidate_events(normalized_candidates)
            post_cutoff_candidates = [item for item in normalized_candidates if _is_candidate_after_cutoff(item, cutoff_used)]

            logger.info(
                "Recent-event candidates symbol=%s cutoff=%s raw=%d normalized=%d post_cutoff=%d",
                symbol,
                cutoff_used,
                len(raw_candidates),
                len(normalized_candidates),
                len(post_cutoff_candidates),
            )

            if not post_cutoff_candidates:
                summary["no_material_impact_count"] += 1
                record_recent_event_check(conn, symbol, cutoff_used, alerts_created_count=0, events_found_count=0)
                continue

            event_candidates_text = json.dumps(post_cutoff_candidates, separators=(",", ":"), ensure_ascii=False)

            # Step 4/5: evaluate candidate events for material thesis impact.
            check_prompt = render_recent_event_prompt(
                check_template,
                build_prompt_context(
                    symbol=context["symbol"],
                    price=context["current_price"],
                    company_name=context["company_name"],
                    business_model=context["business_model"],
                    business_summary=context["business_summary"],
                    key_variables=context["key_variables"],
                    event_candidates=event_candidates_text,
                ),
            )
            check_response = request_ai_step("recent_event_check", check_prompt, _build_recent_event_check_schema())
            alerts = check_response.get("alerts") if isinstance(check_response, dict) else None
            if not isinstance(alerts, list) or not alerts:
                summary["no_material_impact_count"] += 1
                record_recent_event_check(conn, symbol, cutoff_used, alerts_created_count=0, events_found_count=len(post_cutoff_candidates))
                continue

            normalized_alerts = [item for item in (_normalize_recent_event_alert(raw_alert) for raw_alert in alerts) if item]
            normalized_alerts = _merge_alert_items_by_event(normalized_alerts)
            # Defensive filter: ensure only post-cutoff alerts persist even if model returns stale candidates.
            filtered_alerts = [item for item in normalized_alerts if _is_alert_after_cutoff(item, cutoff_used)]

            created_for_symbol = 0
            raw_response = {
                "candidate_prompt": candidate_prompt,
                "candidate_response": candidate_response,
                "candidate_events_used": post_cutoff_candidates,
                "evaluation_prompt": check_prompt,
                "evaluation_response": check_response,
            }
            for normalized in filtered_alerts:
                created = insert_recent_event_alert(conn, context, normalized, check_prompt, raw_response, cutoff_used)
                if created:
                    summary["alerts_created"] += 1
                    created_for_symbol += 1

            if not filtered_alerts:
                summary["no_material_impact_count"] += 1

            record_recent_event_check(
                conn,
                symbol,
                cutoff_used,
                alerts_created_count=created_for_symbol,
                events_found_count=len(post_cutoff_candidates),
            )
        except Exception as exc:
            summary["errors_count"] += 1
            summary["errors"].append({"symbol": symbol, "error": str(exc)})
            logger.exception("Recent-event check failed for %s", symbol)
            record_recent_event_check(conn, symbol, cutoff_used, alerts_created_count=0, events_found_count=0)
        finally:
            # Release SQLite's writer before the next company's model calls.
            conn.commit()
    conn.commit()
    return summary


def _deserialize_json_list(value):
    try:
        parsed = json.loads(value or "[]")
        return parsed if isinstance(parsed, list) else []
    except Exception:
        return []


def _serialize_alert_row(row):
    return {
        "id": row["id"],
        "symbol": row["symbol"],
        "company_name": row["company_name"],
        "alert_type": row["alert_type"],
        "status": row["status"],
        "event_date": row["event_date"],
        "event_summary": row["event_summary"],
        "impact_summary": row["impact_summary"],
        "affected_variables": _deserialize_json_list(row["affected_variables_json"]),
        "event_sources": _deserialize_json_list(row["event_sources_json"]),
        "search_cutoff_used": row["search_cutoff_used"],
        "suggested_action": row["suggested_action"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def get_alerts(conn):
    rows = conn.execute(
        """
        SELECT id, symbol, company_name, alert_type, status, event_date, event_summary,
               impact_summary, affected_variables_json, event_sources_json, search_cutoff_used,
               suggested_action, created_at, updated_at
        FROM thesis_review_alerts
        ORDER BY COALESCE(event_date, created_at) DESC, id DESC
        """
    ).fetchall()
    return [_serialize_alert_row(row) for row in rows]


def get_alert_by_id(conn, alert_id):
    row = conn.execute(
        """
        SELECT id, symbol, company_name, alert_type, status, event_date, event_summary,
               impact_summary, affected_variables_json, event_sources_json, search_cutoff_used,
               suggested_action, created_at, updated_at
        FROM thesis_review_alerts
        WHERE id = ?
        """,
        (alert_id,),
    ).fetchone()
    return _serialize_alert_row(row) if row else None



def _json_response_value(value):
    """Copy public response data into standard JSON without changing its source.

    Invalid persisted numbers remain available to rating/input validation, but
    must become null at the wire boundary so browsers can read Pending data.
    This does not normalize or relax any incoming write validation.
    """
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, dict):
        return {key: _json_response_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_response_value(item) for item in value]
    return value


class BakingMoneyHandler(SimpleHTTPRequestHandler):
    def send_response(self, code, message=None):
        self._monitor_status = code
        return super().send_response(code, message)

    @concurrent_request
    def do_HEAD(self):
        return super().do_HEAD()

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(BASE_DIR), **kwargs)

    def _send_json(self, payload, status=200):
        serialization_started = time.perf_counter() if PERF_LOG_ENABLED else None
        with sm.span('response.prepare'):
            body = json.dumps(_json_response_value(payload), allow_nan=False).encode("utf-8")
        if serialization_started is not None:
            log_performance("json_serialization", serialization_started, bytes=len(body))
        self.send_response(status)
        if sm.current_id(): self.send_header('X-Request-ID', sm.current_id())
        self.send_header("Content-Type", "application/json; charset=utf-8")
        if db_monitoring.READ_ONLY_REQUEST.get():
            self.send_header('X-BakingMoney-Mobile-Read', 'enforced-v1')
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
        endpoint_started = getattr(self, "_perf_endpoint_started", None)
        if endpoint_started is not None:
            log_performance("endpoint", endpoint_started, path=getattr(self, "_perf_endpoint_path", ""), status=status)
            self._perf_endpoint_started = None

    def _read_json_body(self):
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            return None
        if length <= 0:
            return None
        body = self.rfile.read(length)
        try:
            return json.loads(body.decode("utf-8"))
        except Exception:
            return None

    def _read_multipart_form(self):
        content_type = self.headers.get("Content-Type", "")
        if "multipart/form-data" not in content_type.lower():
            return None
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            return None
        if length <= 0:
            return None
        body = self.rfile.read(length)
        from email.parser import BytesParser
        from email.policy import default

        message = BytesParser(policy=default).parsebytes(
            f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode("utf-8") + body
        )
        if not message.is_multipart():
            return None
        fields = {}
        files = {}
        for part in message.iter_parts():
            disposition = part.get("Content-Disposition", "")
            if "form-data" not in disposition:
                continue
            name = part.get_param("name", header="content-disposition")
            if not name:
                continue
            filename = part.get_filename()
            payload = part.get_payload(decode=True) or b""
            if filename is None:
                charset = part.get_content_charset() or "utf-8"
                fields[name] = payload.decode(charset, errors="replace")
                continue
            files.setdefault(name, []).append(
                {
                    "filename": filename,
                    "content": payload,
                    "content_type": part.get_content_type(),
                }
            )
        return {"fields": fields, "files": files}

    def _send_file(self, file_path, download_name):
        with open(file_path, "rb") as handle:
            payload = handle.read()
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Disposition", f'attachment; filename="{download_name}"')
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    @concurrent_request
    def do_GET(self):
        parsed_url = urlparse(self.path)
        path = parsed_url.path
        query = parse_qs(parsed_url.query or "")
        if path == '/api/work-review/capabilities':
            try:
                return self._send_json(work_review_capabilities())
            except ValueError as exc:
                return self._send_json({'error': str(exc)}, status=503)
        if paper_trading_api.dispatch(sys.modules[__name__], self, 'GET'):
            return
        if company_news.dispatch(self, 'GET', path, query,
                                 operational_db_path, validate_news_lineage, news_followed_companies):
            return
        if path in ('/api/admin/database-health', '/api/admin/system-monitor'):
            try:
                hours = int((query.get('hours') or ['24'])[0])
                if hours not in (1, 24, 168):
                    raise ValueError()
            except ValueError:
                return self._send_json({'error': 'hours must be 1, 24 or 168'}, 400)
            data = db_monitoring.monitor.snapshot(hours)
            data['databases'] = {'main': db_monitoring.database_status(DB_PATH),
                                 'operations': db_monitoring.database_status(operational_db_path())}
            manager = _job_managers.get(str(DB_PATH))
            data['workers'] = {'ai': {'running': bool(manager and manager.worker.is_alive()),
                                      'pending': len(manager.pending_resources) if manager else 0},
                               'tws': {'running': bool(_tws_worker and _tws_worker.thread.is_alive()),
                                       'queued': _tws_worker.queue.qsize() if _tws_worker else 0,
                                       'capacity': 16}}
            data['system'] = sm.recorder.snapshot(hours)
            data['tws_connections'] = []
            for name, worker in [('live', _tws_worker), ('paper', _paper_tws_worker)]:
                if name not in get_ib_profiles(): continue
                if worker:
                    with worker.lock:
                        current = dict(worker.current) if worker.current else None
                else:
                    current = None
                data['tws_connections'].append(dict(profile=name,
                    worker_state=('busy' if current else 'idle') if worker and worker.thread.is_alive() else
                                 ('stopped' if worker else 'not started'),
                    queued=worker.queue.qsize() if worker else 0, current=current))
            service = _paper_services.get(str(DB_PATH))
            data['tws_connections'].append(dict(profile='paper-execution',
                worker_state='available' if service and service.thread and service.thread.is_alive() and service.owns_process else 'not started / stopped',
                queued=None, current=None))
            data['maintenance'] = _activity_gate.exclusive
            data['restore_recovery_pending'] = (BACKUP_DIR / 'restore-pending.json').exists()
            data['notes'] = ['Percentiles are histogram estimates; database call time includes execution and any lock wait.',
                             'Transaction time covers BEGIN/first write through commit or rollback; it is not exact write-lock occupancy.',
                             'History is local diagnostics and is excluded from portfolio backups. No data exists before monitoring was installed.']
            return self._send_json(sm.bound_response(data))
        if dispatch_operational_request(self, 'GET', path, query,
                review_store_for_work, get_job_manager, validate_review_base, validate_review_readback, validate_archived_artifacts, validate_review_unsaved):
            return
        if dispatch_evaluation_request(self, 'GET', path, query, evaluation_archive(),
                validate_review_base, verify_archive_version, evaluation_version_context,
                lambda m, v, h: verify_archive_version(m, v, h, require_latest=False), record_archive_acceptance):
            return
        account_id = _normalize_ib_account_id((query.get("account_id") or [None])[0])

        if path == "/api/health":
            return self._send_json({"schema_version": 1, "app": "BakingMoney", "status": "ok"})

        if path == "/api/action-plan-simulations" or path.startswith("/api/action-plan-simulations/"):
            return self.handle_simulation_request("GET", path, query, account_id)

        if path == "/api/positions":
            self._perf_endpoint_started = time.perf_counter() if PERF_LOG_ENABLED else None
            self._perf_endpoint_path = path
            refresh = str(query.get("refresh", ["0"])[0]).strip().lower() in {"1", "true", "yes", "on"}
            ownership_only = not refresh and str(query.get("ownership", ["0"])[0]).strip().lower() in {"1", "true"}
            return self.handle_positions_api(refresh=refresh, account_id=account_id, ownership_only=ownership_only)
        if path == "/api/ib-accounts":
            return self.handle_ib_accounts_get()
        if path == '/api/ib-connections':
            return self._send_json({'connections': ib_connection_statuses()})
        if path == "/api/analysis":
            self._perf_endpoint_started = time.perf_counter() if PERF_LOG_ENABLED else None
            self._perf_endpoint_path = path
            return self.handle_analysis_get()
        draft_match = re.fullmatch(r"/api/analysis/([A-Za-z0-9._-]+)/key-variables/review-drafts(?:/([0-9]+))?", path)
        if draft_match:
            symbol = normalize_symbol(draft_match.group(1))
            if not symbol:
                return self._send_json({"error": "Invalid symbol"}, status=400)
            return self.handle_key_variable_review_drafts_get(
                symbol, int(draft_match.group(2)) if draft_match.group(2) else None
            )
        if path == "/api/earnings-review":
            return self.handle_earnings_review_get()
        if path == "/api/earnings-review/calendar":
            return self.handle_earnings_review_calendar_get()
        if path.startswith("/api/earnings-review/"):
            suffix = path[len("/api/earnings-review/") :]
            parts = [item for item in suffix.split("/") if item]
            if len(parts) == 1:
                symbol = normalize_symbol(parts[0])
                if not symbol:
                    return self._send_json({"error": "Invalid symbol"}, status=400)
                return self.handle_earnings_review_symbol_get(symbol)
            if len(parts) == 2:
                symbol = normalize_symbol(parts[0])
                if not symbol or not parts[1].isdigit():
                    return self._send_json({"error": "Invalid earnings review path"}, status=400)
                return self.handle_earnings_review_record_get(symbol, int(parts[1]))
            if len(parts) == 3 and parts[2] == "documents":
                symbol = normalize_symbol(parts[0])
                if not symbol or not parts[1].isdigit():
                    return self._send_json({"error": "Invalid earnings review documents path"}, status=400)
                return self.handle_earnings_review_documents_get(symbol, int(parts[1]))
            if len(parts) == 5 and parts[2] == "documents" and parts[4] == "download":
                symbol = normalize_symbol(parts[0])
                if not symbol or not parts[1].isdigit() or not parts[3].isdigit():
                    return self._send_json({"error": "Invalid earnings review document download path"}, status=400)
                return self.handle_earnings_review_document_download(symbol, int(parts[1]), int(parts[3]))
        if path.startswith("/api/analysis/versions/"):
            parts = [item for item in path[len("/api/analysis/versions/") :].split("/") if item]
            if len(parts) == 2 and parts[0].isdigit() and parts[1] == "external-scenarios":
                return self.handle_external_scenarios_get(int(parts[0]))
            return self._send_json({"error": "Invalid analysis version external scenario path"}, status=400)
        if path.startswith("/api/action-plan/"):
            symbol = normalize_symbol(path[len("/api/action-plan/") :])
            if not symbol:
                return self._send_json({"error": "Invalid action plan symbol"}, status=400)
            execution_modes = (query.get("execution_modes") or [None])[0]
            return self.handle_action_plan_detail_get(symbol, account_id=account_id, execution_modes=execution_modes)
        if path == "/api/action-plan":
            execution_modes = (query.get("execution_modes") or [None])[0]
            return self.handle_action_plan_get(account_id=account_id, execution_modes=execution_modes)
        if path == "/api/manual-execution-triggers":
            return self.handle_manual_execution_triggers_get(account_id=account_id)
        if path.startswith("/api/manual-execution-triggers/"):
            symbol = path[len("/api/manual-execution-triggers/"):]
            return self.handle_manual_execution_trigger_get(symbol, account_id=account_id)
        if path.startswith("/api/analysis/"):
            symbol = normalize_symbol(path[len("/api/analysis/") :])
            if not symbol:
                return self._send_json({"error": "Invalid symbol"}, status=400)
            version_id = None
            if parsed_url.query:
                params = dict(item.split("=", 1) for item in parsed_url.query.split("&") if "=" in item)
                version_id = params.get("version_id")
            return self.handle_analysis_detail_get(symbol, version_id=version_id)
        if path == "/api/configuration/prompts":
            return self.handle_configuration_prompts_get()
        if path == "/api/configuration/general":
            return self.handle_configuration_general_get()
        if path == "/api/alerts":
            return self.handle_alerts_get()
        if path == "/api/backup/export":
            query = parse_qs(parsed_url.query or "")
            include_env = str(query.get("include_env", ["1"])[0]).strip().lower() in {"1", "true", "yes", "on"}
            return self.handle_backup_export(include_env=include_env)
        if path.startswith("/api/alerts/"):
            alert_id = path[len("/api/alerts/"):]
            if alert_id.isdigit():
                return self.handle_alert_detail_get(alert_id)

        if path == "/":
            self.path = "/static/index.html"
        elif path.startswith("/static/"):
            pass
        else:
            self.send_error(404, "Not Found")
            return

        return super().do_GET()

    @concurrent_request
    def do_POST(self):
        path = urlparse(self.path).path
        candidate_match = re.fullmatch(r'/api/analysis/([A-Za-z0-9._-]+)/core-evidence/candidate-preflight', path)
        if candidate_match:
            return self.handle_evidence_candidate_preflight(normalize_symbol(candidate_match.group(1)))
        if paper_trading_api.dispatch(sys.modules[__name__], self, 'POST'):
            return
        if company_news.dispatch(self, 'POST', path, parse_qs(urlparse(self.path).query),
                                 operational_db_path, validate_news_lineage, news_followed_companies):
            return
        if path == '/api/ib-connections/refresh':
            return self.handle_ib_connections_refresh()
        if dispatch_operational_request(self, 'POST', path, parse_qs(urlparse(self.path).query),
                review_store_for_work, get_job_manager, validate_review_base, validate_review_readback, validate_archived_artifacts, validate_review_unsaved):
            return
        if dispatch_evaluation_request(self, 'POST', path, parse_qs(urlparse(self.path).query),
                evaluation_archive(), validate_review_base, verify_archive_version, evaluation_version_context,
                lambda m, v, h: verify_archive_version(m, v, h, require_latest=False), record_archive_acceptance,
                validate_upload=validate_review_output_upload):
            return
        if path == "/api/action-plan-simulations" or path.startswith("/api/action-plan-simulations/"):
            query = parse_qs(urlparse(self.path).query)
            return self.handle_simulation_request("POST", path, query, (query.get("account_id") or [None])[0])
        if path == "/api/manual-execution-quotes/refresh":
            account_id = parse_qs(urlparse(self.path).query).get("account_id", [None])[0]
            return self.handle_manual_execution_quotes_refresh(account_id=account_id)
        if path == "/api/analysis":
            return self.handle_analysis_post()
        if path == "/api/analysis/rerun-scenarios":
            return self.handle_analysis_rerun_scenarios_batch()
        if path == "/api/analysis/refresh-prices":
            return self.handle_analysis_refresh_prices()
        if path == "/api/analysis/momentum/update":
            return self.handle_analysis_momentum_update()
        draft_match = re.fullmatch(r"/api/analysis/([A-Za-z0-9._-]+)/key-variables/review-drafts", path)
        if draft_match:
            symbol = normalize_symbol(draft_match.group(1))
            if not symbol:
                return self._send_json({"error": "Invalid symbol"}, status=400)
            return self.handle_key_variable_review_draft_write(symbol)
        economic_match = re.fullmatch(r"/api/analysis/([A-Za-z0-9._-]+)/economic-review/context", path)
        if economic_match:
            return self.handle_economic_review_context(normalize_symbol(economic_match.group(1)))
        if path.startswith("/api/analysis/") and path.endswith("/core-evidence/preflight"):
            symbol = normalize_symbol(path[len("/api/analysis/") : -len("/core-evidence/preflight")])
            if not symbol:
                return self._send_json({"error": "Invalid symbol"}, status=400)
            return self.handle_core_evidence_preflight(symbol)
        if path.startswith("/api/analysis/") and path.endswith("/key-variables/preflight"):
            symbol = normalize_symbol(path[len("/api/analysis/") : -len("/key-variables/preflight")])
            if not symbol:
                return self._send_json({"error": "Invalid symbol"}, status=400)
            return self.handle_key_variable_review_preflight(symbol)
        if path.startswith("/api/analysis/") and path.endswith("/agent-scenarios"):
            symbol = normalize_symbol(path[len("/api/analysis/") : -len("/agent-scenarios")])
            if not symbol:
                return self._send_json({"error": "Invalid symbol"}, status=400)
            return self.handle_agent_scenario_submission(symbol)
        if path.startswith("/api/analysis/") and path.endswith("/price"):
            symbol = normalize_symbol(path[len("/api/analysis/") : -len("/price")])
            if not symbol:
                return self._send_json({"error": "Invalid symbol"}, status=400)
            return self.handle_analysis_price_post(symbol)
        if path.startswith("/api/analysis/versions/"):
            parts = [item for item in path[len("/api/analysis/versions/") :].split("/") if item]
            if len(parts) == 2 and parts[0].isdigit() and parts[1] == "external-scenarios":
                return self.handle_external_scenario_create(int(parts[0]))
            if len(parts) == 3 and parts[0].isdigit() and parts[1] == "final-scenario" and parts[2] == "recalculate":
                return self.handle_final_scenario_recalculate(int(parts[0]))
            return self._send_json({"error": "Invalid analysis version external scenario path"}, status=400)
        if path.startswith("/api/analysis/") and path.endswith("/key-variables/import"):
            symbol = normalize_symbol(path[len("/api/analysis/") : -len("/key-variables/import")])
            if not symbol:
                return self._send_json({"error": "Invalid symbol"}, status=400)
            return self.handle_analysis_key_variables_import(symbol)
        if path.startswith("/api/analysis/") and path.endswith("/key-variables"):
            symbol = normalize_symbol(path[len("/api/analysis/") : -len("/key-variables")])
            if not symbol:
                return self._send_json({"error": "Invalid symbol"}, status=400)
            return self.handle_analysis_key_variables_save(symbol)
        if path.startswith("/api/analysis/") and path.endswith("/business-model"):
            symbol = normalize_symbol(path[len("/api/analysis/") : -len("/business-model")])
            if not symbol:
                return self._send_json({"error": "Invalid symbol"}, status=400)
            return self.handle_analysis_business_model_save(symbol)
        if path.startswith("/api/analysis/") and path.endswith("/business-summary"):
            symbol = normalize_symbol(path[len("/api/analysis/") : -len("/business-summary")])
            if not symbol:
                return self._send_json({"error": "Invalid symbol"}, status=400)
            return self.handle_analysis_business_summary_save(symbol)
        if path.startswith("/api/analysis/") and path.endswith("/frontier-optionality"):
            symbol = normalize_symbol(path[len("/api/analysis/") : -len("/frontier-optionality")])
            if not symbol:
                return self._send_json({"error": "Invalid symbol"}, status=400)
            return self.handle_analysis_frontier_optionality_save(symbol)
        if path.startswith("/api/analysis/") and path.endswith("/rerun-scenarios"):
            symbol = normalize_symbol(path[len("/api/analysis/") : -len("/rerun-scenarios")])
            if not symbol:
                return self._send_json({"error": "Invalid symbol"}, status=400)
            return self.handle_analysis_rerun_scenarios(symbol)
        if path == "/api/analysis/import-from-positions":
            return self.handle_analysis_import_positions()
        if path == "/api/earnings-review/symbols":
            return self.handle_earnings_review_symbol_add()
        if path == "/api/earnings-review/calendar":
            return self.handle_earnings_review_calendar_create()
        if path.startswith("/api/earnings-review/calendar/"):
            entry_id = path[len("/api/earnings-review/calendar/"):].strip()
            if not entry_id.isdigit():
                return self._send_json({"error": "Invalid earnings calendar entry id"}, status=400)
            return self.handle_earnings_review_calendar_save(int(entry_id))
        if path.startswith("/api/earnings-review/"):
            suffix = path[len("/api/earnings-review/") :]
            parts = [item for item in suffix.split("/") if item]
            if len(parts) == 1:
                symbol = normalize_symbol(parts[0])
                if not symbol:
                    return self._send_json({"error": "Invalid symbol"}, status=400)
                return self.handle_earnings_review_create(symbol)
            if len(parts) == 3 and parts[2] == "generate-watchpoints":
                symbol = normalize_symbol(parts[0])
                if not symbol or not parts[1].isdigit():
                    return self._send_json({"error": "Invalid earnings review generate path"}, status=400)
                return self.handle_earnings_review_generate_watchpoints(symbol, int(parts[1]))
            if len(parts) == 3 and parts[2] == "analyse-watchpoints":
                symbol = normalize_symbol(parts[0])
                if not symbol or not parts[1].isdigit():
                    return self._send_json({"error": "Invalid earnings review analyse path"}, status=400)
                return self.handle_earnings_review_analyse_watchpoints(symbol, int(parts[1]))
            if len(parts) == 3 and parts[2] == "documents":
                symbol = normalize_symbol(parts[0])
                if not symbol or not parts[1].isdigit():
                    return self._send_json({"error": "Invalid earnings review documents upload path"}, status=400)
                return self.handle_earnings_review_document_upload(symbol, int(parts[1]))
        if path == "/api/configuration/prompts/preview":
            return self.handle_configuration_prompts_preview()
        if path == "/api/configuration/prompts/reset":
            return self.handle_configuration_prompts_reset()
        if path == "/api/alerts/check-recent-events":
            return self.handle_alerts_check_recent_events()
        if path == "/api/backup/import":
            return self.handle_backup_import()

        self.send_error(404, "Not Found")

    @concurrent_request
    def do_PUT(self):
        parsed_url = urlparse(self.path)
        path = parsed_url.path
        draft_match = re.fullmatch(r"/api/analysis/([A-Za-z0-9._-]+)/key-variables/review-drafts/([0-9]+)", path)
        if draft_match:
            symbol = normalize_symbol(draft_match.group(1))
            if not symbol or int(draft_match.group(2)) < 1:
                return self._send_json({"error": "Invalid review draft path"}, status=400)
            return self.handle_key_variable_review_draft_write(symbol, int(draft_match.group(2)))
        if path == "/api/action-plan-simulations" or path.startswith("/api/action-plan-simulations/"):
            query = parse_qs(parsed_url.query)
            return self.handle_simulation_request("PUT", path, query, (query.get("account_id") or [None])[0])
        if path.startswith("/api/manual-execution-triggers/"):
            account_id = _normalize_ib_account_id((parse_qs(parsed_url.query).get("account_id") or [None])[0])
            symbol = path[len("/api/manual-execution-triggers/"):]
            return self.handle_manual_execution_trigger_put(symbol, account_id=account_id)
        if path == "/api/configuration/prompts":
            return self.handle_configuration_prompts_put()
        if path == "/api/configuration/general":
            return self.handle_configuration_general_put()
        if path.startswith("/api/analysis/versions/"):
            parts = [item for item in path[len("/api/analysis/versions/") :].split("/") if item]
            if len(parts) == 3 and parts[0].isdigit() and parts[1] == "external-scenarios" and parts[2].isdigit():
                return self.handle_external_scenario_update(int(parts[0]), int(parts[2]))
            return self._send_json({"error": "Invalid analysis version external scenario path"}, status=400)
        if path.startswith("/api/alerts/") and path.endswith("/status"):
            alert_id = path[len("/api/alerts/") : -len("/status")]
            return self.handle_alerts_status_put(alert_id)
        if path.startswith("/api/earnings-review/calendar/"):
            entry_id = path[len("/api/earnings-review/calendar/"):].strip()
            if not entry_id.isdigit():
                return self._send_json({"error": "Invalid earnings calendar entry id"}, status=400)
            return self.handle_earnings_review_calendar_save(int(entry_id))

        self.send_error(404, "Not Found")

    @concurrent_request
    def do_DELETE(self):
        parsed_url = urlparse(self.path)
        path = parsed_url.path
        if path == "/api/action-plan-simulations" or path.startswith("/api/action-plan-simulations/"):
            query = parse_qs(parsed_url.query)
            return self.handle_simulation_request("DELETE", path, query, (query.get("account_id") or [None])[0])
        if path.startswith("/api/manual-execution-triggers/"):
            account_id = _normalize_ib_account_id((parse_qs(parsed_url.query).get("account_id") or [None])[0])
            symbol = path[len("/api/manual-execution-triggers/"):]
            return self.handle_manual_execution_trigger_delete(symbol, account_id=account_id)
        if path.startswith("/api/analysis/versions/"):
            parts = [item for item in path[len("/api/analysis/versions/") :].split("/") if item]
            if len(parts) == 3 and parts[0].isdigit() and parts[1] == "external-scenarios" and parts[2].isdigit():
                return self.handle_external_scenario_delete(int(parts[0]), int(parts[2]))
            return self._send_json({"error": "Invalid analysis version external scenario path"}, status=400)
        if path.startswith("/api/earnings-review/calendar/"):
            entry_id = path[len("/api/earnings-review/calendar/"):].strip()
            if not entry_id.isdigit():
                return self._send_json({"error": "Invalid earnings calendar entry id"}, status=400)
            return self.handle_earnings_review_calendar_remove(int(entry_id))
        if path.startswith("/api/earnings-review/"):
            suffix = path[len("/api/earnings-review/") :]
            parts = [item for item in suffix.split("/") if item]
            if len(parts) == 2:
                symbol = normalize_symbol(parts[0])
                if not symbol or not parts[1].isdigit():
                    return self._send_json({"error": "Invalid earnings review delete path"}, status=400)
                return self.handle_earnings_review_delete(symbol, int(parts[1]))
            if len(parts) == 4 and parts[2] == "documents":
                symbol = normalize_symbol(parts[0])
                if not symbol or not parts[1].isdigit() or not parts[3].isdigit():
                    return self._send_json({"error": "Invalid earnings review document delete path"}, status=400)
                return self.handle_earnings_review_document_delete(symbol, int(parts[1]), int(parts[3]))
            return self._send_json({"error": "Invalid earnings review delete path"}, status=400)

        analysis_prefix = "/api/analysis/"
        if path.startswith(analysis_prefix):
            parts = [part for part in path[len(analysis_prefix):].split("/") if part]
            if len(parts) == 3 and parts[1] == "versions" and parts[2].isdigit():
                symbol = normalize_symbol(parts[0])
                if not symbol:
                    return self._send_json({"error": "Invalid symbol"}, status=400)
                return self.handle_analysis_version_delete(symbol, int(parts[2]))
            if len(parts) != 1:
                return self._send_json({"error": "Invalid analysis delete path"}, status=400)
            symbol = normalize_symbol(path[len(analysis_prefix) :])
            if not symbol:
                return self._send_json({"error": "Invalid symbol"}, status=400)
            return self.handle_analysis_delete(symbol)

        self.send_error(404, "Not Found")

    def handle_earnings_review_delete(self, symbol, review_id):
        conn = get_db_connection()
        try:
            row = conn.execute(
                "SELECT id FROM earnings_reviews WHERE id = ? AND symbol = ?",
                (review_id, symbol),
            ).fetchone()
            if not row:
                return self._send_json({"error": "Earnings review record not found"}, status=404)
            conn.execute("DELETE FROM earnings_reviews WHERE id = ? AND symbol = ?", (review_id, symbol))
            conn.commit()
            review_dir = UPLOADS_DIR / "earnings_reviews" / str(review_id)
            if review_dir.exists():
                shutil.rmtree(review_dir, ignore_errors=True)
            self._send_json({"ok": True, "deleted_review_id": review_id, "symbol": symbol})
        except Exception as exc:
            self._send_json(
                {"error": "Unable to delete earnings review record.", "details": str(exc)},
                status=500,
            )
        finally:
            conn.close()

    def handle_earnings_review_documents_get(self, symbol, review_id):
        conn = get_db_connection()
        try:
            self._send_json({"items": list_earnings_review_documents(conn, symbol, review_id)})
        except ValueError as exc:
            self._send_json({"error": str(exc)}, status=404)
        except Exception as exc:
            self._send_json(
                {"error": "Unable to load earnings review documents.", "details": str(exc)},
                status=500,
            )
        finally:
            conn.close()

    def handle_earnings_review_document_upload(self, symbol, review_id):
        conn = get_db_connection()
        try:
            form = self._read_multipart_form()
            if form is None:
                raise ValueError("Expected multipart/form-data.")
            document_type = (form.get("fields", {}).get("document_type") or "").strip()
            file_item = (form.get("files", {}).get("file") or [None])[0]
            if file_item is None:
                raise ValueError("A file is required.")
            item = save_earnings_review_document(
                conn=conn,
                symbol=symbol,
                review_id=review_id,
                document_type=document_type,
                original_file_name=file_item.get("filename") or "document",
                payload=file_item.get("content"),
                mime_type=file_item.get("content_type"),
            )
            self._send_json({"item": item}, status=201)
        except ValueError as exc:
            self._send_json({"error": str(exc)}, status=400)
        except Exception as exc:
            logger.exception("Unable to upload earnings review document")
            self._send_json(
                {"error": "Unable to upload earnings document.", "details": str(exc)},
                status=500,
            )
        finally:
            conn.close()

    def handle_earnings_review_document_download(self, symbol, review_id, document_id):
        conn = get_db_connection()
        try:
            item, file_path = get_earnings_review_document_download(conn, symbol, review_id, document_id)
            self.send_response(200)
            self.send_header("Content-Type", item.get("mime_type") or "application/octet-stream")
            self.send_header("Content-Disposition", f'attachment; filename="{item["original_file_name"]}"')
            self.send_header("Content-Length", str(file_path.stat().st_size))
            self.end_headers()
            with open(file_path, "rb") as handle:
                self.wfile.write(handle.read())
        except ValueError as exc:
            self._send_json({"error": str(exc)}, status=404)
        except Exception as exc:
            self._send_json(
                {"error": "Unable to download earnings document.", "details": str(exc)},
                status=500,
            )
        finally:
            conn.close()

    def handle_earnings_review_document_delete(self, symbol, review_id, document_id):
        conn = get_db_connection()
        try:
            delete_earnings_review_document(conn, symbol, review_id, document_id)
            self._send_json({"ok": True})
        except ValueError as exc:
            self._send_json({"error": str(exc)}, status=404)
        except Exception as exc:
            self._send_json(
                {"error": "Unable to delete earnings document.", "details": str(exc)},
                status=500,
            )
        finally:
            conn.close()

    def handle_positions_api(self, refresh=False, account_id=None, ownership_only=False, _profile_refresh=False):
        if refresh and account_profile_disabled(account_id):
            return self._send_json({'error': 'Account connection profile is disabled; saved data was preserved.',
                                    'code': 'ib_profile_unavailable'}, status=409)
        if refresh and 'paper' in get_ib_profiles() and not _profile_refresh:
            if not account_id:
                return BakingMoneyHandler.handle_ib_connections_refresh(self)
            try:
                profile_id = ib_profile_for_account(account_id)
            except ProfileError as exc:
                return self._send_json({'error': str(exc), 'code': 'ib_profile_unavailable'}, status=409)
            return run_ib_profile(profile_id, lambda: BakingMoneyHandler.handle_positions_api(
                self, refresh=True, account_id=account_id, ownership_only=ownership_only, _profile_refresh=True))
        if refresh and not get_tws_worker().is_owner():
            return get_tws_worker().call(lambda: BakingMoneyHandler.handle_positions_api(self,
                refresh=refresh, account_id=account_id, ownership_only=ownership_only, _profile_refresh=_profile_refresh))
        if not refresh:
            conn = get_db_connection()
            try:
                try:
                    resolved_account_id = resolve_portfolio_account(conn, account_id)
                    cached_positions = load_positions_cache(conn, account_id=resolved_account_id)
                except PortfolioAccountResolutionError as exc:
                    logger.info(
                        "Positions API cannot resolve portfolio account code=%s status=%s",
                        exc.code,
                        exc.status,
                    )
                    return self._send_json(
                        _portfolio_account_error_payload(exc),
                        status=exc.status,
                    )
                if resolved_account_id and not is_portfolio_data_available(conn, resolved_account_id):
                    warning = PORTFOLIO_DATA_UNAVAILABLE_ERROR
                    payload = {
                        "positions": [],
                        "data_source": "empty",
                        "portfolio_summary": _empty_portfolio_summary_with_warning(warning),
                        "portfolio_data_available": False,
                        "warning": warning,
                    }
                    return self._send_json(payload)
                if ownership_only:
                    return self._send_json({
                        "positions": [
                            {"symbol": row["symbol"], "position": row["position"]}
                            for row in cached_positions
                            if abs(safe_number(row.get("position")) or 0.0) > 0
                        ],
                        "portfolio_data_available": bool(resolved_account_id and is_portfolio_data_available(conn, resolved_account_id)),
                    })
                payload = build_positions_payload(
                    conn,
                    cached_positions,
                    data_source="cached" if cached_positions else "empty",
                    warning=None if cached_positions else "No saved positions available. Click Refresh to load positions from TWS.",
                    account_id=resolved_account_id,
                )
                payload["portfolio_data_available"] = bool(
                    resolved_account_id and is_portfolio_data_available(conn, resolved_account_id)
                )
                logger.info(
                    "Positions API returning stored rows=%s account=%s sample_symbols=%s",
                    len(payload["positions"]),
                    mask_ib_account_id(resolved_account_id),
                    [item.get("symbol") for item in payload["positions"][:5]],
                )
                self._send_json(payload)
            finally:
                conn.close()
            return

        account_ids_to_refresh = []
        try:
            requested_account_id = _normalize_ib_account_id(account_id)
            if requested_account_id:
                conn = get_db_connection()
                try:
                    resolve_portfolio_account(conn, requested_account_id)
                except PortfolioAccountResolutionError as exc:
                    return self._send_json(_portfolio_account_error_payload(exc), status=exc.status)
                finally:
                    conn.close()
            ensure_event_loop()
            ib = get_ib_connection()
            managed_account_ids = get_managed_ib_account_ids(ib)
            profile = get_ib_profiles()[active_profile.get()]
            if 'paper' in get_ib_profiles():
                identity_conn = get_db_connection()
                try:
                    validate_accounts(identity_conn, profile, managed_account_ids)
                finally:
                    identity_conn.close()
                if requested_account_id and requested_account_id not in managed_account_ids:
                    raise ProfileError('Selected account is unavailable in its assigned TWS session; saved data was preserved.')
            refresh_started_at = utc_now_iso()
            positions = portfolio_refresh.fresh_positions(ib)
            position_account_ids = _ib_account_ids_from_positions(positions)
            account_summaries_by_account = {}
            account_summary_warning = None
            selected_account_id = None
            summary_items = None
            account_ids_skipped = []

            if managed_account_ids:
                discovered_account_ids = managed_account_ids
                selected_account_id = managed_account_ids[0] if len(managed_account_ids) == 1 else None
                positions_by_account = _group_ib_positions_by_account(
                    positions,
                    managed_account_ids=managed_account_ids,
                )
                if len(managed_account_ids) > 1:
                    summary_items = portfolio_refresh.fresh_summary(ib)
                    for refresh_account_id in managed_account_ids:
                        try:
                            account_summaries_by_account[refresh_account_id] = _build_ib_portfolio_summary_from_items(
                                summary_items,
                                account_id=refresh_account_id,
                                require_account_match=True,
                            )
                        except MultipleIBAccountsDetectedError:
                            account_ids_skipped.append(refresh_account_id)
                else:
                    try:
                        account_summary = fetch_ib_portfolio_summary(
                            ib,
                            account_id=selected_account_id,
                            position_account_ids=position_account_ids,
                            fresh=True,
                        )
                        if active_profile.get() == 'paper' and (
                                safe_number(account_summary.get('net_liquidation')) is None
                                or safe_number(account_summary.get('actual_cash')) is None):
                            raise ValueError('Fresh paper portfolio value and cash are required.')
                        account_summary_account_id = _normalize_ib_account_id((account_summary or {}).get("account_id"))
                        selected_account_id = account_summary_account_id or selected_account_id
                        discovered_account_ids = [selected_account_id]
                        account_summaries_by_account[selected_account_id] = account_summary
                    except MultipleIBAccountsDetectedError:
                        raise
                    except Exception as exc:
                        logger.warning("Unable to fetch IBKR account summary during positions refresh: %s", exc)
                        account_summary_warning = "IBKR account summary/cash could not be updated."
                        if selected_account_id:
                            account_ids_skipped.append(selected_account_id)
            else:
                summary_items = portfolio_refresh.fresh_summary(ib)
                summary_account_ids = _ib_account_ids_from_items(summary_items)
                selected_account_id = _select_live_ib_account_id(
                    [],
                    position_account_ids=position_account_ids,
                    summary_account_ids=summary_account_ids,
                )
                positions_by_account = _group_ib_positions_by_account(
                    positions,
                    fallback_account_id=selected_account_id,
                )
                discovered_account_ids = [selected_account_id] if selected_account_id else []
                if selected_account_id:
                    account_summaries_by_account[selected_account_id] = _build_ib_portfolio_summary_from_items(
                        summary_items,
                        account_id=selected_account_id,
                        position_account_ids=position_account_ids,
                    )
            account_ids_to_refresh = [
                account_id_to_refresh
                for account_id_to_refresh in discovered_account_ids
                if account_id_to_refresh in account_summaries_by_account
            ]
            account_ids_skipped = sorted({
                account_id_to_skip
                for account_id_to_skip in list(account_ids_skipped) + [
                    account_id_to_check
                    for account_id_to_check in discovered_account_ids
                    if account_id_to_check not in account_summaries_by_account
                ]
                if account_id_to_skip
            })
            logger.info(
                "Positions API using live IBKR path positions_count=%s managed_account_count=%s selected_account=%s account_refresh_count=%s account_skip_count=%s position_account_count=%s",
                len(positions),
                len(managed_account_ids),
                mask_ib_account_id(selected_account_id),
                len(account_ids_to_refresh),
                len(account_ids_skipped),
                len(position_account_ids),
            )
            contracts = unique_market_data_contracts([p.contract for p in positions if p.contract])
            tickers_by_contract_key = {}
            market_data_refresh = {
                "unique_contracts_requested": len(contracts),
                "initial_quotes_received": 0,
                "retry_contracts": 0,
                "retry_quotes_recovered": 0,
                "cached_prices_used": 0,
                "unavailable_prices": 0,
                "incomplete": False,
                "affected_symbols": [],
            }
            _diagnostics = {}
            required_quote_keys = _manual_quote_required_contract_keys(
                account_ids_to_refresh, positions_by_account,
            )
            quote_observations = _ManualQuoteObservations(required_contract_keys=required_quote_keys)
            if contracts:
                qualified = unique_market_data_contracts(ib.qualifyContracts(*contracts))
                if qualified:
                    tickers_by_contract_key, _diagnostics, market_data_refresh = request_ib_tickers_with_retry(
                        ib,
                        qualified,
                        purpose="positions_api",
                        quote_observations=quote_observations,
                    )
                else:
                    market_data_refresh["incomplete"] = bool(contracts)

            data_by_account = {
                refresh_account_id: _build_live_position_rows(
                    positions_by_account.get(refresh_account_id, []),
                    tickers_by_contract_key,
                    quote_success_at=utc_now_iso(),
                    diagnostics=_diagnostics,
                    quote_observations=quote_observations,
                )
                for refresh_account_id in account_ids_to_refresh
            }

            conn = get_db_connection()
            try:
                if len(account_ids_to_refresh) == 1 and active_profile.get() == 'live':
                    reconcile_legacy_account_to_real_account(conn, account_ids_to_refresh[0])
                conn.execute("BEGIN IMMEDIATE")
                superseded_accounts = [a for a in account_ids_to_refresh if portfolio_refresh.cache_is_newer(
                    load_portfolio_summary_cache(conn, a), refresh_started_at)]
                for superseded_account in superseded_accounts:
                    data_by_account.pop(superseded_account, None)
                    account_ids_to_refresh.remove(superseded_account)
                if superseded_accounts:
                    account_ids_skipped = sorted(set(account_ids_skipped) | set(superseded_accounts))
                    account_summary_warning = 'The portfolio changed during this refresh. The newer saved holdings and balances were retained.'
                for discovered_account_id in discovered_account_ids:
                    upsert_ib_account(conn, discovered_account_id, last_seen_at=utc_now_iso())
                if discovered_account_ids:
                    bind_accounts(conn, profile, discovered_account_ids)
                for refresh_account_id in account_ids_to_refresh:
                    account_summary = account_summaries_by_account.get(refresh_account_id)
                    account_data = data_by_account.get(refresh_account_id, [])
                    cached_rows = load_positions_cache(conn, account_id=refresh_account_id)
                    account_data = overlay_cached_market_fields(account_data, cached_rows)
                    data_by_account[refresh_account_id] = account_data
                    if account_summary:
                        save_portfolio_summary_cache(
                            conn,
                            account_summary,
                            account_id=refresh_account_id,
                            commit=False,
                            reconcile_legacy=False,
                        )
                    save_positions_cache(
                        conn,
                        account_data,
                        account_id=refresh_account_id,
                        commit=False,
                        reconcile_legacy=False,
                    )
                    for row in account_data:
                        if row.get("price_status") != "tws_received" or not is_valid_market_price(row.get("price")):
                            continue
                        contract_key = row.get("contract_key")
                        diagnostic = _diagnostics.get(contract_key) or _diagnostics.get(row.get("symbol")) or {}
                        proof = _manual_quote_proof_from_ticker(
                            tickers_by_contract_key.get(contract_key), contract_key,
                            row.get("price_last_successful_at"), diagnostic, observations=quote_observations,
                        )
                        observation = dict(row)
                        if proof:
                            observation.update({key: proof.get(key) for key in ("bid", "ask", "bid_tick_at", "ask_tick_at")})
                        action_plan_prices.persist_observation(conn, refresh_account_id, row["symbol"], observation)
                conn.commit()
                set_ib_profile_status(active_profile.get(), ('partial' if account_ids_skipped else 'connected') if account_ids_to_refresh else 'connected' if superseded_accounts else 'unavailable',
                                      account_summary_warning, successful=bool(account_ids_to_refresh))
                for refresh_account_id in account_ids_to_refresh:
                    _session_received_quotes[(str(DB_PATH), refresh_account_id)] = {
                        row["symbol"]: (row.get("contract_key"), row.get("price_last_successful_at"))
                        for row in data_by_account.get(refresh_account_id, [])
                        if row.get("price_status") == "tws_received" and is_valid_market_price(row.get("price"))
                    }
                    _session_manual_verified_quotes[(str(DB_PATH), refresh_account_id)] = {}
                    for row in data_by_account.get(refresh_account_id, []):
                        if row.get("price_status") != "tws_received" or not is_valid_market_price(row.get("price")):
                            continue
                        contract_key = row.get("contract_key")
                        diagnostic = _diagnostics.get(contract_key) or _diagnostics.get(row.get("symbol")) or {}
                        proof = _manual_quote_proof_from_ticker(
                            tickers_by_contract_key.get(contract_key), contract_key,
                            row.get("price_last_successful_at"), diagnostic,
                            observations=quote_observations,
                        )
                        if proof:
                            _session_manual_verified_quotes[(str(DB_PATH), refresh_account_id)][row["symbol"]] = proof

                warning_message = None
                selected_rows = data_by_account.get(_normalize_ib_account_id(account_id) or selected_account_id, [])
                cached_symbols = sorted({row.get("symbol") for row in selected_rows if row.get("price_status") == "cached_stale" and row.get("symbol")})
                unavailable_symbols = sorted({row.get("symbol") for row in selected_rows if row.get("price_status") == "unavailable" and row.get("symbol")})
                market_data_refresh.update({
                    "cached_prices_used": len(cached_symbols),
                    "unavailable_prices": len(unavailable_symbols),
                    "incomplete": bool(cached_symbols or unavailable_symbols),
                    "affected_symbols": [
                        {"symbol": symbol, "price_status": "cached_stale"} for symbol in cached_symbols
                    ] + [
                        {"symbol": symbol, "price_status": "unavailable"} for symbol in unavailable_symbols
                    ],
                })
                if market_data_refresh["incomplete"]:
                    warning_message = (
                        "Refresh completed. Positions updated, but current quotes were unavailable for "
                        f"{len(cached_symbols) + len(unavailable_symbols)} securities. Cached prices were used where available."
                    )
                if account_summary_warning:
                    warning_message = " ".join([part for part in [warning_message, account_summary_warning] if part])
                try:
                    response_account_id = resolve_portfolio_account(conn, account_id)
                except PortfolioAccountResolutionError as exc:
                    payload = _portfolio_account_error_payload(exc)
                    payload["multi_account_refresh"] = {
                        "account_count": len(discovered_account_ids),
                        "accounts_refreshed": [mask_ib_account_id(refresh_account_id) for refresh_account_id in account_ids_to_refresh],
                        "accounts_skipped": [mask_ib_account_id(skipped_account_id) for skipped_account_id in account_ids_skipped],
                    }
                    return self._send_json(payload, status=exc.status)
                if response_account_id:
                    portfolio_data_available = is_portfolio_data_available(conn, response_account_id)
                    if not portfolio_data_available:
                        warning = PORTFOLIO_DATA_UNAVAILABLE_ERROR
                        payload = {
                            "positions": [],
                            "data_source": "empty",
                            "portfolio_summary": _empty_portfolio_summary_with_warning(warning),
                            "portfolio_data_available": False,
                            "warning": warning,
                        }
                        if len(discovered_account_ids) > 1:
                            payload["multi_account_refresh"] = {
                                "account_count": len(discovered_account_ids),
                                "accounts_refreshed": [mask_ib_account_id(refresh_account_id) for refresh_account_id in account_ids_to_refresh],
                                "accounts_skipped": [mask_ib_account_id(skipped_account_id) for skipped_account_id in account_ids_skipped],
                            }
                        return self._send_json(payload)
                    effective_data = data_by_account.get(response_account_id)
                    response_data_source = "live"
                    if effective_data is None:
                        effective_data = load_positions_cache(conn, account_id=response_account_id)
                        response_data_source = "cached"
                    payload = build_positions_payload(
                        conn,
                        effective_data,
                        data_source=response_data_source,
                        warning=warning_message,
                        account_id=response_account_id,
                    )
                    payload["portfolio_data_available"] = True
                    payload["market_data_refresh"] = market_data_refresh
                    if len(discovered_account_ids) > 1:
                        payload["multi_account_refresh"] = {
                            "account_count": len(discovered_account_ids),
                            "accounts_refreshed": [mask_ib_account_id(refresh_account_id) for refresh_account_id in account_ids_to_refresh],
                            "accounts_skipped": [mask_ib_account_id(skipped_account_id) for skipped_account_id in account_ids_skipped],
                        }
                else:
                    payload = {
                        "positions": [],
                        "data_source": "live",
                        "portfolio_summary": _empty_portfolio_summary_with_warning("No saved positions available. Click Refresh to load positions from TWS."),
                        "warning": "No saved positions available. Click Refresh to load positions from TWS.",
                    }
                logger.info(
                    "Positions API returning live rows=%s account=%s sample_symbols=%s account_refresh_count=%s",
                    len(payload["positions"]),
                    mask_ib_account_id(response_account_id),
                    [item.get("symbol") for item in payload["positions"][:5]],
                    len(account_ids_to_refresh),
                )
                self._send_json(payload)
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()
        except ProfileError as exc:
            set_ib_profile_status(active_profile.get(), 'account_mismatch', str(exc))
            return self._send_json({'error': str(exc), 'code': 'ib_account_mismatch'}, status=409)
        except MultipleIBAccountsDetectedError as exc:
            set_ib_profile_status(active_profile.get(), 'account_mismatch', str(exc))
            logger.warning("Positions API rejected unsafe multi-account live refresh: %s", exc)
            self._send_json(
                {
                    "error": MULTIPLE_IB_ACCOUNTS_REFRESH_ERROR,
                    "details": str(exc),
                },
                status=409,
            )
        except Exception as exc:
            set_ib_profile_status(active_profile.get(), 'offline', 'TWS connection unavailable; saved data retained.')
            logger.warning("Positions API live path unavailable; client may use cached fallback (%s)", exc)
            conn = get_db_connection()
            try:
                try:
                    resolved_account_id = resolve_portfolio_account(conn, account_id)
                except PortfolioAccountResolutionError as account_exc:
                    return self._send_json(_portfolio_account_error_payload(account_exc), status=account_exc.status)
                for failed_account_id in account_ids_to_refresh or [resolved_account_id]:
                    if failed_account_id:
                        _session_received_quotes.pop((str(DB_PATH), failed_account_id), None)
                        _session_manual_verified_quotes.pop((str(DB_PATH), failed_account_id), None)
                if resolved_account_id and not is_portfolio_data_available(conn, resolved_account_id):
                    warning = PORTFOLIO_DATA_UNAVAILABLE_ERROR
                    return self._send_json(
                        {
                            "positions": [],
                            "data_source": "empty",
                            "portfolio_summary": _empty_portfolio_summary_with_warning(warning),
                            "portfolio_data_available": False,
                            "warning": warning,
                        }
                    )
                cached_positions = load_positions_cache(conn, account_id=resolved_account_id)
                if cached_positions:
                    payload = build_positions_payload(
                        conn,
                        cached_positions,
                        data_source="cached",
                        account_id=resolved_account_id,
                        warning="TWS offline - showing saved positions.",
                    )
                    payload["portfolio_data_available"] = True
                    logger.info(
                        "Positions API returning cached rows=%s account=%s sample_symbols=%s",
                        len(payload["positions"]),
                        mask_ib_account_id(resolved_account_id),
                        [item.get("symbol") for item in payload["positions"][:5]],
                    )
                    self._send_json(payload)
                else:
                    self._send_json(
                        {
                            "positions": [],
                            "data_source": "empty",
                            "warning": "TWS offline and no saved positions available.",
                            "details": str(exc),
                        }
                    )
            finally:
                conn.close()

    def handle_backup_export(self, include_env=True):
        response_started = False
        try:
            with tempfile.TemporaryFile(mode='w+b') as package:
                include_env = bool(include_env and ENV_PATH.exists())
                evaluation_backup.build_package(package, DB_PATH, operational_db_path(), evaluation_archive().root,
                    _build_backup_manifest(include_env), ENV_PATH if include_env else None,
                    _backup_tunnel_identity() if include_env else None)
                length = evaluation_backup.check_package_size(package)
                package.seek(0)
                with evaluation_backup.transfer_timeout(self.connection):
                    response_started = True
                    self.send_response(200)
                    self.send_header('Content-Type', 'application/zip')
                    self.send_header('Cache-Control', 'no-store')
                    self.send_header('Content-Disposition', f'attachment; filename="bakingmoney-backup-{datetime.now():%Y-%m-%d-%H%M}.zip"')
                    self.send_header('Content-Length', str(length))
                    self.end_headers()
                    evaluation_backup.copy_exact(package, self.wfile, length)
        except evaluation_backup.BackupLimitError as exc:
            self._send_json({'error': str(exc)}, 413)
        except Exception as exc:
            logger.exception('Backup export failed')
            if response_started:
                # Never append JSON/a second HTTP response to a partial ZIP.
                self.close_connection = True
            else:
                self._send_json({'error': f'Unable to export backup: {exc}'}, 500)

    def handle_backup_import(self):
        # Rejections may leave an unread body; it must not become another request.
        self.close_connection = True
        try:
            if paper_restore_blocked():
                return self._send_json({'error': 'Pause paper execution and reconcile/cancel all owned orders before restoring.'}, 409)
            length = int(self.headers.get('Content-Length', '0'))
            if self.headers.get('Transfer-Encoding'):
                return self._send_json({'error': 'Backup upload requires Content-Length without Transfer-Encoding'}, 400)
            if length <= 0 or length > evaluation_backup.MAX_PACKAGE_BYTES:
                return self._send_json({'error': f'Backup must be between 1 byte and {evaluation_backup.size_label(evaluation_backup.MAX_PACKAGE_BYTES)}'}, 413)
            if self.headers.get('Content-Type', '').split(';')[0].lower() not in ('application/zip', 'application/octet-stream'):
                return self._send_json({'error': 'Backup upload must be a .zip package'}, 400)
            # The normal POST dispatcher also guards restore. Keep this handler safe when called directly.
            if get_job_manager().has_pending():
                return self._send_json({'error': 'Wait for active AI jobs before restoring'}, 409)
            restore_env = parse_qs(urlparse(self.path).query).get('restore_env', ['0'])[0].lower() in {'1', 'true', 'yes', 'on'}
            with tempfile.TemporaryFile(mode='w+b') as package:
                try:
                    with evaluation_backup.transfer_timeout(self.connection):
                        evaluation_backup.copy_exact(self.rfile, package, length)
                except TimeoutError:
                    return self._send_json({'error': 'Backup upload timed out waiting for data; no restore was started'}, 408)
                package.seek(0)
                # Shut down the idle manager before replacing its durable store; rebuild lazily afterwards.
                with _job_manager_lock:
                    manager = _job_managers.pop(str(DB_PATH), None)
                    if manager:
                        manager.close()
                result = evaluation_backup.restore_package(package, DB_PATH, operational_db_path(),
                    evaluation_archive().root, BACKUP_DIR, ENV_PATH, MCP_TUNNEL_METADATA_PATH,
                    restore_env, _validate_backup_db_file, init_db, _validated_tunnel_identity)
            PaperStore(DB_PATH).pause('Backup restored; broker reconciliation and explicit enabling required.')
            PaperStore(DB_PATH).change(lambda v: v.update(busy=False, command=None))
            self._send_json(result)
        except evaluation_backup.BackupLimitError as exc:
            self._send_json({'error': str(exc)}, 413)
        except (ValueError, KeyError, zipfile.BadZipFile) as exc:
            self._send_json({'error': str(exc)}, 400)
        except Exception as exc:
            logger.exception('Backup restore failed')
            self._send_json({'error': f'Unable to restore backup: {exc}'}, 500)

    def handle_analysis_get(self):
        conn = get_db_connection()
        try:
            self._send_json({"analysis": list_analysis_symbols(conn)})
        except Exception as exc:
            self._send_json(
                {"error": "Unable to fetch analysis list.", "details": str(exc)},
                status=500,
            )
        finally:
            conn.close()

    def handle_earnings_review_get(self):
        conn = get_db_connection()
        try:
            payload = build_earnings_review_symbols_payload(conn)
            self._send_json(payload)
        except Exception as exc:
            self._send_json(
                {"error": "Unable to load earnings review symbols.", "details": str(exc)},
                status=500,
            )
        finally:
            conn.close()

    def handle_earnings_review_calendar_get(self):
        conn = get_db_connection()
        try:
            payload = build_earnings_release_calendar_payload(conn)
            self._send_json(payload)
        except Exception as exc:
            self._send_json(
                {"error": "Unable to load earnings calendar.", "details": str(exc)},
                status=500,
            )
        finally:
            conn.close()

    def handle_earnings_review_calendar_create(self):
        payload = self._read_json_body() or {}
        conn = get_db_connection()
        try:
            item = create_earnings_calendar_entry(
                conn=conn,
                symbol=payload.get("symbol"),
                fiscal_year=payload.get("fiscal_year"),
                fiscal_quarter=payload.get("fiscal_quarter"),
                release_date=payload.get("release_date"),
                release_timing=payload.get("release_timing"),
            )
            self._send_json({"ok": True, "item": item}, status=201)
        except ValueError as exc:
            status = 409 if "already exists" in str(exc).lower() else 400
            self._send_json({"error": str(exc)}, status=status)
        except Exception as exc:
            logger.exception("Unable to create earnings calendar row")
            self._send_json(
                {"error": "Unable to create earnings calendar row.", "details": str(exc)},
                status=500,
            )
        finally:
            conn.close()

    def handle_earnings_review_calendar_save(self, entry_id):
        payload = self._read_json_body() or {}
        conn = get_db_connection()
        try:
            item = update_earnings_calendar_entry(
                conn=conn,
                entry_id=entry_id,
                fiscal_year=payload.get("fiscal_year"),
                fiscal_quarter=payload.get("fiscal_quarter"),
                release_date=payload.get("release_date"),
                release_timing=payload.get("release_timing"),
            )
            self._send_json({"ok": True, "item": item})
        except ValueError as exc:
            status = 409 if "already exists" in str(exc).lower() else 400
            self._send_json({"error": str(exc)}, status=status)
        except Exception as exc:
            logger.exception("Unable to save earnings calendar row %s", entry_id)
            self._send_json(
                {"error": "Unable to save earnings calendar row.", "details": str(exc)},
                status=500,
            )
        finally:
            conn.close()

    def handle_earnings_review_calendar_remove(self, entry_id):
        conn = get_db_connection()
        try:
            result = delete_earnings_calendar_entry(conn, entry_id)
            self._send_json({"ok": True, "item": result})
        except ValueError as exc:
            self._send_json({"error": str(exc)}, status=400)
        except Exception as exc:
            logger.exception("Unable to remove earnings calendar row %s", entry_id)
            self._send_json(
                {"error": "Unable to remove earnings calendar row.", "details": str(exc)},
                status=500,
            )
        finally:
            conn.close()

    def handle_earnings_review_symbol_add(self):
        payload = self._read_json_body() or {}
        conn = get_db_connection()
        try:
            symbol = add_earnings_review_symbol(conn, payload.get("symbol"))
            self._send_json({"symbol": symbol}, status=201)
        except ValueError as exc:
            status = 409 if "already exists" in str(exc).lower() else 400
            self._send_json({"error": str(exc)}, status=status)
        except Exception as exc:
            logger.exception("Unable to add earnings review symbol")
            self._send_json(
                {"error": "Unable to add earnings review symbol.", "details": str(exc)},
                status=500,
            )
        finally:
            conn.close()

    def handle_earnings_review_symbol_get(self, symbol):
        conn = get_db_connection()
        try:
            self._send_json({"item": get_earnings_review_symbol_history(conn, symbol)})
        except ValueError as exc:
            self._send_json({"error": str(exc)}, status=404)
        except Exception as exc:
            self._send_json(
                {"error": "Unable to load earnings review symbol history.", "details": str(exc)},
                status=500,
            )
        finally:
            conn.close()

    def handle_earnings_review_create(self, symbol):
        payload = self._read_json_body() or {}
        conn = get_db_connection()
        try:
            detail = create_earnings_review_record(
                conn=conn,
                symbol=symbol,
                fiscal_year=payload.get("fiscal_year"),
                fiscal_quarter=payload.get("fiscal_quarter"),
                release_date=payload.get("release_date"),
            )
            self._send_json({"ok": True, "item": detail}, status=201)
        except ValueError as exc:
            self._send_json({"error": str(exc)}, status=400)
        except Exception as exc:
            logger.exception("Unable to create earnings review for symbol %s", symbol)
            self._send_json(
                {"error": "Unable to create earnings review.", "details": str(exc)},
                status=500,
            )
        finally:
            conn.close()

    def handle_earnings_review_record_get(self, symbol, review_id):
        conn = get_db_connection()
        try:
            self._send_json({"item": get_earnings_review_record_detail(conn, symbol, review_id)})
        except ValueError as exc:
            self._send_json({"error": str(exc)}, status=404)
        except Exception as exc:
            self._send_json(
                {"error": "Unable to load earnings review record detail.", "details": str(exc)},
                status=500,
            )
        finally:
            conn.close()

    def handle_earnings_review_generate_watchpoints(self, symbol, review_id):
        conn = get_db_connection()
        try:
            detail = generate_earnings_watchpoints_for_review(conn, symbol, review_id)
            self._send_json({"ok": True, "item": detail}, status=201)
        except AnalysisValidationError as exc:
            self._send_json({"error": "AI response validation failed.", "details": str(exc)}, status=422)
        except ValueError as exc:
            self._send_json({"error": str(exc)}, status=404)
        except Exception as exc:
            logger.exception("Unable to generate earnings watchpoints for symbol %s", symbol)
            self._send_json(
                {"error": "Unable to generate earnings watchpoints.", "details": str(exc)},
                status=500,
            )
        finally:
            conn.close()

    def handle_earnings_review_analyse_watchpoints(self, symbol, review_id):
        conn = get_db_connection()
        try:
            detail = analyze_earnings_watchpoints_for_review(conn, symbol, review_id)
            self._send_json({"ok": True, "item": detail}, status=201)
        except AnalysisValidationError as exc:
            self._send_json({"error": "AI response validation failed.", "details": str(exc)}, status=422)
        except ValueError as exc:
            self._send_json({"error": str(exc)}, status=400)
        except RuntimeError as exc:
            self._send_json(
                {"error": "Earnings watchpoint analysis timed out. Please try again.", "details": str(exc)},
                status=503,
            )
        except Exception as exc:
            logger.exception("Unable to analyse earnings watchpoints for symbol %s", symbol)
            self._send_json(
                {"error": "Unable to analyse earnings watchpoints.", "details": str(exc)},
                status=500,
            )
        finally:
            conn.close()

    def handle_analysis_refresh_prices(self):
        conn = get_db_connection()
        try:
            result = refresh_latest_analysis_market_prices(conn)
            self._send_json({"ok": True, **result, "analysis": list_analysis_symbols(conn)})
        except Exception as exc:
            self._send_json(
                {"error": "Unable to refresh analysis prices.", "details": str(exc)},
                status=500,
            )
        finally:
            conn.close()


    def handle_analysis_momentum_update(self):
        payload = self._read_json_body() or {}
        requested_symbols = payload.get("symbols")
        benchmark = normalize_symbol(payload.get("benchmark") or MOMENTUM_DEFAULT_BENCHMARK) or MOMENTUM_DEFAULT_BENCHMARK
        duration = str(payload.get("duration") or MOMENTUM_DEFAULT_DURATION).strip() or MOMENTUM_DEFAULT_DURATION
        conn = get_db_connection()
        try:
            if isinstance(requested_symbols, list) and requested_symbols:
                symbols = []
                seen = set()
                for item in requested_symbols:
                    symbol = normalize_symbol(item)
                    if symbol and symbol not in seen:
                        seen.add(symbol)
                        symbols.append(symbol)
            else:
                symbols = [normalize_symbol(row["symbol"]) for row in conn.execute("SELECT symbol FROM analysis_roots ORDER BY symbol ASC").fetchall()]
            if not symbols:
                self._send_json({"benchmark": benchmark, "duration": duration, "updated": [], "errors": []})
                return

            updated = []
            errors = []
            try:
                benchmark_rows = fetch_historical_daily_bars(benchmark, duration=duration)
            except Exception as exc:
                logger.exception("Unable to fetch momentum benchmark bars for %s", benchmark)
                self._send_json({"error": f"Unable to fetch benchmark {benchmark} historical bars.", "details": str(exc)}, status=502)
                return

            for symbol in symbols:
                try:
                    symbol_rows = fetch_historical_daily_bars(symbol, duration=duration)
                    snapshot = calculate_momentum_snapshot(symbol_rows, benchmark_rows)
                    updated_at = save_momentum_snapshot(conn, symbol, benchmark, duration, snapshot)
                    conn.commit()
                    updated.append(summarize_momentum_snapshot(symbol, snapshot, updated_at))
                except Exception as exc:
                    logger.exception("Unable to update momentum for %s", symbol)
                    errors.append({"symbol": symbol, "error": str(exc)})
            status = 207 if errors else 200
            self._send_json({"benchmark": benchmark, "duration": duration, "updated": updated, "errors": errors}, status=status)
        finally:
            conn.close()

    def handle_external_scenarios_get(self, version_id):
        conn = get_db_connection()
        try:
            self._send_json(_external_overlay_summary(conn, version_id))
        except ValueError as exc:
            self._send_json({"error": str(exc)}, status=404)
        except Exception as exc:
            logger.exception("Unable to load external scenarios for version %s", version_id)
            self._send_json({"error": "Unable to load external scenarios.", "details": str(exc)}, status=500)
        finally:
            conn.close()

    def handle_external_scenario_create(self, version_id):
        payload = self._read_json_body() or {}
        conn = get_db_connection()
        try:
            item = create_external_scenario(conn, version_id, payload)
            self._send_json({"ok": True, "item": item, **_external_overlay_summary(conn, version_id)}, status=201)
        except ValueError as exc:
            self._send_json({"error": str(exc)}, status=400)
        except Exception as exc:
            logger.exception("Unable to create external scenario for version %s", version_id)
            self._send_json({"error": "Unable to create external scenario.", "details": str(exc)}, status=500)
        finally:
            conn.close()

    def handle_external_scenario_update(self, version_id, external_id):
        payload = self._read_json_body() or {}
        conn = get_db_connection()
        try:
            item = update_external_scenario(conn, version_id, external_id, payload)
            self._send_json({"ok": True, "item": item, **_external_overlay_summary(conn, version_id)})
        except ValueError as exc:
            self._send_json({"error": str(exc)}, status=400)
        except Exception as exc:
            logger.exception("Unable to update external scenario %s for version %s", external_id, version_id)
            self._send_json({"error": "Unable to update external scenario.", "details": str(exc)}, status=500)
        finally:
            conn.close()

    def handle_external_scenario_delete(self, version_id, external_id):
        conn = get_db_connection()
        try:
            item = delete_external_scenario(conn, version_id, external_id)
            self._send_json({"ok": True, "item": item, **_external_overlay_summary(conn, version_id)})
        except ValueError as exc:
            self._send_json({"error": str(exc)}, status=400)
        except Exception as exc:
            logger.exception("Unable to delete external scenario %s for version %s", external_id, version_id)
            self._send_json({"error": "Unable to delete external scenario.", "details": str(exc)}, status=500)
        finally:
            conn.close()

    def handle_final_scenario_recalculate(self, version_id):
        conn = get_db_connection()
        try:
            overlay = recalculate_final_scenario_overlay(conn, version_id)
            self._send_json({"ok": True, "final_scenario_overlay": overlay, **_external_overlay_summary(conn, version_id)})
        except ValueError as exc:
            self._send_json({"error": str(exc)}, status=400)
        except Exception as exc:
            logger.exception("Unable to recalculate final scenario for version %s", version_id)
            self._send_json({"error": "Unable to recalculate final scenario.", "details": str(exc)}, status=500)
        finally:
            conn.close()

    def handle_analysis_detail_get(self, symbol, version_id=None):
        conn = get_db_connection()
        try:
            detail = get_analysis_detail(conn, symbol, version_id=version_id)
            if not detail:
                return self._send_json({"error": "Analysis symbol not found"}, status=404)
            self._send_json({"analysis": detail})
        except Exception as exc:
            self._send_json(
                {"error": "Unable to fetch analysis details.", "details": str(exc)},
                status=500,
            )
        finally:
            conn.close()

    def handle_analysis_post(self):
        payload = self._read_json_body() or {}
        symbol = normalize_symbol(payload.get("symbol"))
        if not symbol:
            return self._send_json({"error": "Symbol is required."}, status=400)

        has_manual_price = "currentPrice" in payload
        current_price = payload.get("currentPrice") if has_manual_price else None
        if has_manual_price and (isinstance(current_price, bool) or not is_valid_market_price(current_price)):
            return self._send_json({"error": "Price must be a positive finite number."}, status=400)

        conn = get_db_connection()
        try:
            detail = upsert_analysis(conn, symbol, current_price=current_price)
            if has_manual_price:
                now = utc_now_iso()
                conn.execute(
                    "UPDATE analysis_roots SET manual_price = ?, manual_price_updated_at = ?, updated_at = ? WHERE symbol = ?",
                    (float(current_price), now, now, symbol),
                )
                conn.commit()
                detail = get_analysis_detail(conn, symbol)
            self._send_json({"ok": True, "analysis": detail}, status=201)
        except AnalysisValidationError as exc:
            logger.warning("Analysis validation failed for symbol %s: %s", symbol, exc)
            self._send_json(
                {"error": "AI response validation failed.", "details": str(exc)},
                status=422,
            )
        except Exception as exc:
            logger.exception("Unable to create analysis for symbol %s", symbol)
            self._send_json(
                {
                    "error": "Unable to create analysis.",
                    "details": str(exc),
                    "debugHint": "Check server logs for traceback details.",
                },
                status=500,
            )
        finally:
            conn.close()

    def handle_analysis_price_post(self, symbol):
        payload = self._read_json_body() or {}
        clear = payload.get("clear") is True
        if not clear and "price" not in payload:
            return self._send_json({"error": "Price is required."}, status=400)
        if clear and "price" in payload:
            return self._send_json({"error": "Specify either a price or clear, not both."}, status=400)
        conn = get_db_connection()
        try:
            detail = update_manual_analysis_price(
                conn, symbol, price=payload.get("price"),
                clear=clear, version_id=payload.get("version_id"),
            )
            self._send_json({"ok": True, "analysis": detail})
        except LookupError as exc:
            self._send_json({"error": str(exc)}, status=404)
        except (ValueError, TypeError) as exc:
            self._send_json({"error": str(exc)}, status=400)
        except Exception as exc:
            logger.exception("Unable to update manual analysis price for %s", symbol)
            self._send_json({"error": "Unable to update analysis price.", "details": str(exc)}, status=500)
        finally:
            conn.close()

    def handle_analysis_import_positions(self):
        conn = get_db_connection()
        try:
            symbols, prices = get_positions_with_prices()
            imported = []
            skipped = []
            failures = []

            existing_symbols = {
                row["symbol"]
                for row in conn.execute("SELECT symbol FROM analysis_roots").fetchall()
            }
            # Legacy fallback (if any rows still only exist in the old table).
            existing_symbols.update(
                row["symbol"]
                for row in conn.execute("SELECT symbol FROM analysis_symbols").fetchall()
            )

            for symbol in symbols:
                if symbol in existing_symbols:
                    skipped.append(symbol)
                    continue
                try:
                    upsert_analysis(conn, symbol, current_price=prices.get(symbol))
                    imported.append(symbol)
                except Exception as exc:
                    logger.exception("Failed analysis import for symbol %s", symbol)
                    failures.append({"symbol": symbol, "error": str(exc)})

            self._send_json(
                {
                    "ok": len(failures) == 0,
                    "importedSymbols": imported,
                    "skippedSymbols": skipped,
                    "failures": failures,
                },
                status=207 if failures else 200,
            )
        except Exception as exc:
            logger.exception("Unable to import analysis from positions")
            self._send_json(
                {"error": "Unable to import analysis from positions.", "details": str(exc)},
                status=500,
            )
        finally:
            conn.close()

    def handle_analysis_key_variables_import(self, symbol):
        payload = self._read_json_body() or {}
        version_id = payload.get("version_id")
        if version_id is None:
            return self._send_json({"error": "version_id is required"}, status=400)

        conn = get_db_connection()
        try:
            detail = import_key_variable_edits(conn, symbol, int(version_id), payload)
            self._send_json({"ok": True, "analysis": detail})
        except AnalysisValidationError as exc:
            self._send_json({"error": str(exc)}, status=400)
        except ValueError as exc:
            self._send_json({"error": str(exc)}, status=404)
        except Exception as exc:
            logger.exception("Unable to import key variable edits for symbol %s", symbol)
            self._send_json({"error": "Unable to import key variables.", "details": str(exc)}, status=500)
        finally:
            conn.close()

    def handle_analysis_key_variables_save(self, symbol):
        payload = self._read_json_body() or {}
        version_id = payload.get("version_id")
        if version_id is None:
            return self._send_json({"error": "version_id is required"}, status=400)

        conn = get_db_connection()
        try:
            detail = save_key_variable_edits(conn, symbol, int(version_id), payload.get("key_variables"), payload.get("removed_variables"))
            self._send_json({"ok": True, "analysis": detail})
        except AnalysisValidationError as exc:
            self._send_json({"error": str(exc)}, status=400)
        except ValueError as exc:
            self._send_json({"error": str(exc)}, status=404)
        except Exception as exc:
            logger.exception("Unable to save key variable edits for symbol %s", symbol)
            self._send_json({"error": "Unable to save key variables.", "details": str(exc)}, status=500)
        finally:
            conn.close()

    def handle_analysis_business_model_save(self, symbol):
        payload = self._read_json_body() or {}
        version_id = payload.get("version_id")
        if version_id is None:
            return self._send_json({"error": "version_id is required"}, status=400)

        conn = get_db_connection()
        try:
            detail = save_business_model_edit(conn, symbol, int(version_id), payload.get("business_model"))
            self._send_json({"ok": True, "analysis": detail})
        except AnalysisValidationError as exc:
            self._send_json({"error": str(exc)}, status=400)
        except ValueError as exc:
            self._send_json({"error": str(exc)}, status=404)
        except Exception as exc:
            logger.exception("Unable to save business model edit for symbol %s", symbol)
            self._send_json({"error": "Unable to save business model.", "details": str(exc)}, status=500)
        finally:
            conn.close()

    def handle_analysis_business_summary_save(self, symbol):
        payload = self._read_json_body() or {}
        version_id = payload.get("version_id")
        if version_id is None:
            return self._send_json({"error": "version_id is required"}, status=400)

        conn = get_db_connection()
        try:
            detail = save_business_summary_edit(conn, symbol, int(version_id), payload.get("business_summary"))
            self._send_json({"ok": True, "analysis": detail})
        except AnalysisValidationError as exc:
            self._send_json({"error": str(exc)}, status=400)
        except ValueError as exc:
            self._send_json({"error": str(exc)}, status=404)
        except Exception as exc:
            logger.exception("Unable to save business summary edit for symbol %s", symbol)
            self._send_json({"error": "Unable to save business summary.", "details": str(exc)}, status=500)
        finally:
            conn.close()

    def handle_analysis_frontier_optionality_save(self, symbol):
        payload = self._read_json_body() or {}
        conn = get_db_connection()
        try:
            detail = save_frontier_optionality(
                conn,
                symbol,
                payload.get("frontier_optionality_score"),
                payload.get("frontier_optionality_notes") if "frontier_optionality_notes" in payload else None,
            )
            self._send_json({"ok": True, "analysis": detail})
        except ValueError as exc:
            message = str(exc)
            status = 404 if "not found" in message.lower() else 400
            self._send_json({"error": message}, status=status)
        except Exception as exc:
            logger.exception("Unable to save Frontier Optionality for symbol %s", symbol)
            self._send_json({"error": "Unable to save Frontier Optionality.", "details": str(exc)}, status=500)
        finally:
            conn.close()

    def handle_economic_review_context(self, symbol):
        payload = self._read_json_body()
        conn = get_db_connection()
        try:
            result = submit_agent_scenarios(conn, symbol, payload, economic_context_only=True)
            self._send_json({"ok": True, **result})
        except AnalysisConflictError as exc:
            self._send_json({"error": str(exc)}, status=409)
        except (AnalysisValidationError, ValueError) as exc:
            self._send_json({"error": str(exc)}, status=400)
        finally:
            conn.close()

    def handle_agent_scenario_submission(self, symbol):
        payload = self._read_json_body()
        conn = get_db_connection()
        try:
            result = submit_agent_scenarios(conn, symbol, payload)
            if parse_qs(urlparse(getattr(self, 'path', '')).query).get('compact_receipt') == ['1']:
                result = {key: value for key, value in result.items() if key != 'analysis'}
            self._send_json({"ok": True, **result}, status=200 if result["dry_run"] or result.get("already_saved") else 201)
        except AnalysisConflictError as exc:
            self._send_json({"error": str(exc)}, status=409)
        except (AnalysisValidationError, ValueError) as exc:
            self._send_json({"error": str(exc)}, status=400)
        except Exception as exc:
            logger.exception("Unable to import Work-agent scenarios for %s", symbol)
            self._send_json({"error": "Unable to import agent scenarios.", "details": str(exc)}, status=500)
        finally:
            conn.close()

    def handle_evidence_candidate_preflight(self, symbol):
        """Check readiness before independent verification, without touching databases."""
        payload = self._read_json_body()
        if not isinstance(payload, dict):
            return self._send_json({'error': 'Payload must be an object.'}, status=400)
        try:
            _reject_corrupted_analysis_text(payload)
            pack = validate_core_evidence_pack(payload.get('core_evidence_pack'), symbol)
            if pack != payload['core_evidence_pack']:
                raise ValueError('Normalize the candidate pack explicitly before binding verifier inputs')
            receipt = validate_evidence_candidate(payload)
        except ValueError as exc:
            return self._send_json({'error': str(exc)}, status=400)
        return self._send_json({'ok': True, 'symbol': symbol, 'candidate_receipt': receipt})

    def handle_core_evidence_preflight(self, symbol):
        """Validate the final evidence trail without writing an analysis."""
        payload = self._read_json_body()
        if not isinstance(payload, dict):
            return self._send_json({"error": "Payload must be an object."}, status=400)
        try:
            _reject_corrupted_analysis_text(payload)
            pack = validate_core_evidence_pack(payload.get("core_evidence_pack"), symbol)
            receipt = validate_evidence_provenance(pack, payload.get("evidence_provenance"))
        except ValueError as exc:
            return self._send_json({"error": str(exc)}, status=400)
        return self._send_json({"ok": True, "symbol": symbol, "core_evidence_pack": pack,
                                "evidence_provenance_receipt": receipt})

    def handle_key_variable_review_preflight(self, symbol):
        """Check a proposed new-rubric score packet without changing live analysis."""
        payload = self._read_json_body()
        if not isinstance(payload, dict) or payload.get("symbol") != symbol:
            return self._send_json({"error": "Payload symbol must match the route."}, status=400)
        conn = get_db_connection()
        try:
            row = conn.execute(
                """SELECT v.id FROM analysis_versions v
                   JOIN analysis_roots r ON r.id = v.analysis_root_id
                   WHERE r.symbol = ? ORDER BY v.version_number DESC LIMIT 1""",
                (symbol,),
            ).fetchone()
            latest_id = row["id"] if row else None
            if payload.get("base_version_id") != latest_id:
                return self._send_json({
                    "error": "Base version is no longer the latest saved analysis.",
                    "latest_version_id": latest_id,
                }, status=409)
            saved_ids = [
                entry["id"] for entry in conn.execute(
                    "SELECT id FROM analysis_version_key_variables WHERE analysis_version_id = ?",
                    (latest_id,),
                )
            ] if latest_id is not None else []
            if 'fresh_review' in payload:
                from fresh_inputs import preflight
                from fresh_review import current, hold, require
                store = review_store_for_work()
                try:
                    run = store.get(payload.get('work_review_run_id'))
                except KeyError as exc:
                    raise ValueError('Require the matching fresh review journal') from exc
                require(run.get('fresh') and run['symbol'] == symbol and not hold(run)
                        and run['status'] not in ('completed', 'cancelled'), 'Open matching fresh journal required')
                result = preflight(run, store.archive, payload, snapshot=current(store, run))
            else:
                result = review_key_variable_packet(payload, saved_variable_ids=saved_ids)
            return self._send_json({"ok": True, "symbol": symbol,
                                    "base_version_id": latest_id, **result})
        except ValueError as exc:
            return self._send_json({"error": str(exc)}, status=400)
        finally:
            conn.close()

    def handle_key_variable_review_drafts_get(self, symbol, draft_id=None):
        conn = get_db_connection()
        try:
            if draft_id is None:
                return self._send_json({"symbol": symbol, "drafts": list_review_drafts(conn, symbol)})
            result = get_review_draft(conn, symbol, draft_id)
            return self._send_json({"draft": result} if result else {"error": "Review draft not found"},
                                   status=200 if result else 404)
        finally:
            conn.close()

    def handle_key_variable_review_draft_write(self, symbol, draft_id=None):
        payload = self._read_json_body()
        if not isinstance(payload, dict):
            return self._send_json({"error": "Review packet must be an object."}, status=400)
        expected_revision = payload.get("expected_revision")
        packet = {key: value for key, value in payload.items() if key != "expected_revision"}
        if draft_id is None and expected_revision is not None:
            return self._send_json({"error": "expected_revision belongs to a draft update."}, status=400)
        conn = get_db_connection()
        try:
            if draft_id is None:
                result = create_review_draft(conn, symbol, packet, utc_now_iso())
            else:
                result = revise_review_draft(
                    conn, symbol, draft_id, packet, expected_revision, utc_now_iso()
                )
            return self._send_json({"draft": result}, status=201)
        except ReviewDraftConflict as exc:
            return self._send_json({"error": str(exc)}, status=409)
        except ValueError as exc:
            return self._send_json({"error": str(exc)}, status=400)
        finally:
            conn.close()

    def handle_analysis_rerun_scenarios(self, symbol):
        payload = self._read_json_body() or {}
        version_id = payload.get("version_id")
        if version_id is None:
            return self._send_json({"error": "version_id is required"}, status=400)
        destination = payload.get("destination", "new_version")
        if destination not in ("new_version", "add_to_existing"):
            return self._send_json({"error": "Invalid rerun destination"}, status=400)

        conn = get_db_connection()
        try:
            root = conn.execute("SELECT id FROM analysis_roots WHERE symbol = ?", (symbol,)).fetchone()
            draft = None
            if root:
                draft = conn.execute(
                    "SELECT based_on_version_id FROM analysis_key_variable_edits WHERE analysis_root_id = ?",
                    (root["id"],),
                ).fetchone()

            if draft and int(draft["based_on_version_id"]) == int(version_id):
                if destination == "add_to_existing":
                    raise ValueError("Saved key-variable edits require a new scenario version")
                detail = rerun_scenarios_from_saved_edits(conn, symbol, int(version_id))
                result = {"analysis": detail}
            else:
                detail = rerun_scenarios_from_existing_version(
                    conn, symbol, int(version_id), destination=destination,
                    external_weight=payload.get("external_weight"),
                    external_title=payload.get("external_title"),
                )
                result = detail if destination == "add_to_existing" else {"analysis": detail}
            self._send_json({"ok": True, **result}, status=201)
        except AnalysisValidationError as exc:
            self._send_json({"error": str(exc)}, status=400)
        except ValueError as exc:
            self._send_json({"error": str(exc)}, status=400)
        except Exception as exc:
            logger.exception("Unable to rerun scenarios for symbol %s", symbol)
            self._send_json({"error": "Unable to re-run scenarios.", "details": str(exc)}, status=500)
        finally:
            conn.close()

    def handle_analysis_rerun_scenarios_batch(self):
        payload = self._read_json_body() or {}
        symbols = payload.get("symbols")
        if not isinstance(symbols, list) or not symbols:
            return self._send_json({"error": "symbols array is required"}, status=400)

        normalized_symbols = []
        for item in symbols:
            symbol = normalize_symbol(item)
            if symbol:
                normalized_symbols.append(symbol)
        if not normalized_symbols:
            return self._send_json({"error": "No valid symbols provided"}, status=400)

        conn = get_db_connection()
        try:
            rerun = []
            failures = []
            for symbol in normalized_symbols:
                try:
                    latest = conn.execute(
                        """
                        SELECT v.id
                        FROM analysis_roots r
                        JOIN analysis_versions v ON v.analysis_root_id = r.id
                        WHERE r.symbol = ?
                        ORDER BY v.version_number DESC
                        LIMIT 1
                        """,
                        (symbol,),
                    ).fetchone()
                    if not latest:
                        raise ValueError("Analysis symbol not found")
                    rerun_scenarios_from_existing_version(conn, symbol, latest["id"])
                    rerun.append(symbol)
                except Exception as exc:
                    logger.exception("Unable to rerun scenarios from list for symbol %s", symbol)
                    failures.append({"symbol": symbol, "error": str(exc)})

            self._send_json(
                {
                    "ok": len(failures) == 0,
                    "rerunSymbols": rerun,
                    "failures": failures,
                },
                status=207 if failures else 200,
            )
        finally:
            conn.close()

    def handle_analysis_version_delete(self, symbol, version_id):
        conn = get_db_connection()
        try:
            self._send_json({"ok": True, **delete_analysis_version(conn, symbol, version_id)})
        except AnalysisConflictError as exc:
            self._send_json({"error": str(exc)}, status=409)
        except ValueError as exc:
            self._send_json({"error": str(exc)}, status=404)
        except Exception as exc:
            logger.exception("Unable to delete version %s of %s", version_id, symbol)
            self._send_json({"error": "Unable to delete analysis version.", "details": str(exc)}, status=500)
        finally:
            conn.close()

    def handle_analysis_delete(self, symbol):
        conn = get_db_connection()
        try:
            conn.execute("DELETE FROM analysis_roots WHERE symbol = ?", (symbol,))
            conn.execute("DELETE FROM analysis_symbols WHERE symbol = ?", (symbol,))
            conn.commit()
            self._send_json({"ok": True, "symbol": symbol})
        except Exception as exc:
            self._send_json(
                {"error": "Unable to remove analysis symbol.", "details": str(exc)},
                status=500,
            )
        finally:
            conn.close()

    def handle_configuration_prompts_get(self):
        conn = get_db_connection()
        try:
            templates, sources = get_all_prompt_templates(conn, purpose="prompt_configuration_ui")
            self._send_json(
                {
                    "templates": templates,
                    "sources": sources,
                }
            )
        except Exception as exc:
            self._send_json(
                {"error": "Unable to load prompt configuration.", "details": str(exc)},
                status=500,
            )
        finally:
            conn.close()

    def handle_configuration_prompts_put(self):
        payload = self._read_json_body() or {}
        templates = payload.get("templates", {})
        if not isinstance(templates, dict):
            return self._send_json({"error": "templates must be an object"}, status=400)

        conn = get_db_connection()
        try:
            for key, value in templates.items():
                save_prompt_template(conn, key, value)
            self._send_json({"ok": True})
        except ValueError as exc:
            self._send_json({"error": str(exc)}, status=400)
        except Exception as exc:
            self._send_json(
                {"error": "Unable to save prompt configuration.", "details": str(exc)},
                status=500,
            )
        finally:
            conn.close()

    def handle_configuration_prompts_reset(self):
        conn = get_db_connection()
        try:
            for key in PROMPT_TEMPLATE_CONFIG.keys():
                reset_prompt_template(conn, key)
            templates, sources = get_all_prompt_templates(conn, purpose="prompt_configuration_ui_reset")
            self._send_json(
                {
                    "ok": True,
                    "templates": templates,
                    "sources": sources,
                }
            )
        except Exception as exc:
            self._send_json(
                {"error": "Unable to reset prompt configuration.", "details": str(exc)},
                status=500,
            )
        finally:
            conn.close()

    def handle_ib_accounts_get(self):
        conn = get_db_connection()
        try:
            self._send_json({"accounts": serialize_ib_accounts_for_api(conn), 'connections': ib_connection_statuses()})
        finally:
            conn.close()

    def handle_ib_connections_refresh(self):
        # This handler runs on HTTP threads. Each task enters its own profile worker;
        # an offline live socket never serializes a paper request behind its timeout.
        class Capture:
            response = None

            def _send_json(self, payload, status=200):
                self.response = (status, payload)

        def refresh_profile(profile_id):
            profile = get_ib_profiles()[profile_id]
            if profile.error:
                set_ib_profile_status(profile_id, 'configuration_error', profile.error)
                return
            captured = Capture()
            try:
                run_ib_profile(profile_id, lambda: BakingMoneyHandler.handle_positions_api(
                    captured, refresh=True, _profile_refresh=True))
            except Exception:
                logger.exception('Unable to refresh IB connection profile=%s', profile_id)
                set_ib_profile_status(profile_id, 'offline', 'TWS connection unavailable; saved data retained.')

        profile_ids = list(get_ib_profiles())
        with ThreadPoolExecutor(max_workers=len(profile_ids)) as pool:
            list(pool.map(refresh_profile, profile_ids))
        conn = get_db_connection()
        try:
            return self._send_json({'connections': ib_connection_statuses(),
                                    'accounts': serialize_ib_accounts_for_api(conn)})
        finally:
            conn.close()

    def handle_simulation_request(self, method, path, query, account_id=None):
        conn = None
        try:
            conn = get_db_connection()
            account = _manual_execution_account(conn, account_id)
            suffix = path[len("/api/action-plan-simulations"):].strip("/")
            parts = suffix.split("/") if suffix else []
            if not parts:
                if method == "GET":
                    return self._send_json({"simulations": list_action_plan_simulations(conn, account)})
                if method == "POST":
                    return self._send_json({"simulation": create_action_plan_simulation(conn, account, self._read_json_body())}, status=201)
            if parts:
                sid = _simulation_id(parts[0])
                simulation = get_action_plan_simulation(conn, account, sid)
                if len(parts) == 1:
                    if method == "GET":
                        return self._send_json({"simulation": simulation})
                    if method == "PUT":
                        return self._send_json({"simulation": update_action_plan_simulation(conn, account, sid, self._read_json_body())})
                    if method == "DELETE":
                        return self._send_json({"deleted": delete_action_plan_simulation(conn, account, sid)})
                if len(parts) == 2 and parts[1] == "duplicate" and method == "POST":
                    body = self._read_json_body()
                    return self._send_json({"simulation": duplicate_action_plan_simulation(conn, account, sid, {} if body is None else body)}, status=201)
                if len(parts) in (2, 3) and parts[1] == "action-plan" and method == "GET":
                    if (query.get("execution_modes") or [None])[0] not in (None, "both"):
                        raise ValueError("execution_modes must be both when supplied")
                    if len(parts) == 2:
                        return self._send_json(build_simulation_action_plan(conn, account, sid))
                    details = get_simulation_action_plan_details(conn, account, sid, parts[2])
                    if not details["action_detail"]:
                        return self._send_json({"error": "Action Plan symbol not found"}, status=404)
                    return self._send_json(details)
                if len(parts) == 2 and parts[1] == "triggers" and method == "GET":
                    return self._send_json({"triggers": list_simulation_triggers(conn, account, sid)})
                if len(parts) == 3 and parts[1] == "triggers":
                    symbol = parts[2]
                    if method == "GET":
                        trigger = get_simulation_trigger(conn, account, sid, symbol)
                        return self._send_json({"trigger": trigger}) if trigger else self._send_json({"error": "Simulation trigger not found"}, status=404)
                    if method == "PUT":
                        return self._send_json({"trigger": save_simulation_trigger(conn, account, sid, symbol, self._read_json_body())})
                    if method == "DELETE":
                        deleted = delete_simulation_trigger(conn, account, sid, symbol)
                        return self._send_json({"deleted": True}) if deleted else self._send_json({"error": "Simulation trigger not found"}, status=404)
            return self._send_json({"error": "Unknown simulation endpoint or method"}, status=404)
        except PortfolioAccountResolutionError as exc:
            return self._send_json(_portfolio_account_error_payload(exc), status=exc.status)
        except PortfolioDataUnavailableError:
            return self._send_json(_portfolio_data_unavailable_payload(), status=PortfolioDataUnavailableError.status)
        except ValueError as exc:
            return self._send_json({"error": str(exc)}, status=400)
        except Exception:
            logger.exception("Unable to handle simulation request")
            return self._send_json({"error": "Unable to handle simulation request"}, status=500)
        finally:
            if conn is not None:
                conn.close()

    def _handle_manual_execution_request(self, operation, symbol=None, account_id=None):
        conn = None
        try:
            conn = get_db_connection()
            resolved = _manual_execution_account(conn, account_id)
            if operation == "list":
                return self._send_json({"triggers": list_manual_execution_triggers(conn, resolved)})
            if operation == "get":
                trigger = get_manual_execution_trigger(conn, resolved, symbol)
                return self._send_json({"trigger": trigger}, status=200) if trigger else self._send_json({"error": "Manual execution trigger not found"}, status=404)
            if operation == "put":
                body = self._read_json_body()
                if not isinstance(body, dict):
                    raise ValueError("A JSON object is required")
                trigger = save_manual_execution_trigger(conn, resolved, symbol, body)
                return self._send_json({"trigger": trigger})
            if operation == "delete":
                deleted = delete_manual_execution_trigger(conn, resolved, symbol)
                return self._send_json({"deleted": True}) if deleted else self._send_json({"error": "Manual execution trigger not found"}, status=404)
        except PortfolioAccountResolutionError as exc:
            return self._send_json(_portfolio_account_error_payload(exc), status=exc.status)
        except ValueError as exc:
            return self._send_json({"error": str(exc)}, status=400)
        except Exception:
            logger.exception("Unable to handle manual execution trigger request")
            return self._send_json({"error": "Unable to handle manual execution trigger request"}, status=500)
        finally:
            if conn is not None:
                conn.close()

    def handle_manual_execution_triggers_get(self, account_id=None):
        return self._handle_manual_execution_request("list", account_id=account_id)

    def handle_manual_execution_trigger_get(self, symbol, account_id=None):
        return self._handle_manual_execution_request("get", symbol, account_id)

    def handle_manual_execution_trigger_put(self, symbol, account_id=None):
        return self._handle_manual_execution_request("put", symbol, account_id)

    def handle_manual_execution_trigger_delete(self, symbol, account_id=None):
        return self._handle_manual_execution_request("delete", symbol, account_id)

    def handle_manual_execution_quotes_refresh(self, account_id=None, _profile_quotes=False):
        if account_profile_disabled(account_id):
            return self._send_json({'error': 'Account connection profile is disabled; saved data was preserved.',
                                    'code': 'ib_profile_unavailable'}, status=409)
        if 'paper' in get_ib_profiles() and not _profile_quotes:
            try:
                conn = get_db_connection()
                try:
                    resolved = resolve_portfolio_account(conn, account_id)
                finally:
                    conn.close()
                profile_id = ib_profile_for_account(resolved)
            except (ProfileError, PortfolioAccountResolutionError) as exc:
                return self._send_json({'error': str(exc)}, status=409)
            return run_ib_profile(profile_id, lambda: BakingMoneyHandler.handle_manual_execution_quotes_refresh(
                self, account_id=resolved, _profile_quotes=True))
        if not get_tws_worker().is_owner():
            return get_tws_worker().call(lambda: BakingMoneyHandler.handle_manual_execution_quotes_refresh(
                self, account_id=account_id, _profile_quotes=_profile_quotes))
        body = self._read_json_body()
        if not isinstance(body, dict) or set(body) != {"symbols"} or not isinstance(body["symbols"], list):
            return self._send_json({"error": "A JSON object with a symbols array is required"}, status=400)
        raw_symbols = body["symbols"]
        if not raw_symbols or len(raw_symbols) > 25:
            return self._send_json({"error": "Provide 1 to 25 symbols"}, status=400)
        try:
            if any(not isinstance(symbol, str) for symbol in raw_symbols):
                raise ValueError("Invalid manual execution trigger symbol")
            symbols = list(dict.fromkeys(_manual_execution_symbol(symbol) for symbol in raw_symbols))
            conn = get_db_connection()
            try:
                resolved = _manual_execution_account(conn, account_id)
                placeholders = ", ".join("?" for _ in symbols)
                analyzed = {normalize_symbol(row["symbol"]) for row in conn.execute(
                    f"SELECT r.symbol FROM analysis_roots r WHERE r.symbol IN ({placeholders}) "
                    "AND EXISTS (SELECT 1 FROM analysis_versions v WHERE v.analysis_root_id = r.id)",
                    tuple(symbols),
                ).fetchall()}
                analyzed.update(cash_management.configured_symbols(get_action_plan_settings(conn)))
            finally:
                conn.close()
        except PortfolioAccountResolutionError as exc:
            return self._send_json(_portfolio_account_error_payload(exc), status=exc.status)
        except ValueError as exc:
            return self._send_json({"error": str(exc)}, status=400)
        except Exception:
            logger.exception("Unable to prepare manual quote refresh")
            return self._send_json({"error": "Unable to prepare manual quote refresh"}, status=500)

        key = (str(DB_PATH), resolved)
        proof_store = _session_manual_explicit_quotes.setdefault(key, {})
        results = {symbol: {"symbol": symbol, "status": "not_analyzed"} for symbol in symbols if symbol not in analyzed}
        requested = [symbol for symbol in symbols if symbol in analyzed]
        if not requested:
            return self._send_json({"results": list(results.values())})
        ib = None
        live_mode_requested = False
        try:
            ensure_event_loop()
            ib = get_ib_connection()
            managed = get_managed_ib_account_ids(ib)
            if 'paper' in get_ib_profiles():
                identity_conn = get_db_connection()
                try:
                    validate_accounts(identity_conn, get_ib_profiles()[active_profile.get()], managed)
                finally:
                    identity_conn.close()
            if resolved not in managed:
                return self._send_json({
                    "error": "Selected portfolio account is unavailable in TWS",
                    "results": [{"symbol": symbol, "status": "tws_unavailable"} for symbol in symbols],
                }, status=503)
            if hasattr(ib, "reqMarketDataType"):
                ib.reqMarketDataType(1)
                live_mode_requested = True
            from ib_insync import Stock
            position_contracts = {}
            if hasattr(ib, "positions"):
                for position in ib.positions() or []:
                    if _normalize_ib_account_id(getattr(position, "account", None)) != resolved:
                        continue
                    position_symbol = normalize_symbol(getattr(getattr(position, "contract", None), "symbol", None))
                    if position_symbol in requested:
                        position_contracts.setdefault(position_symbol, []).append(position.contract)
            requested_contracts = {}
            for symbol in requested:
                owned_contracts = position_contracts.get(symbol, [])
                if len({market_data_contract_key(contract) for contract in owned_contracts}) > 1:
                    results[symbol] = {"symbol": symbol, "status": "contract_unavailable"}
                    continue
                requested_contracts[symbol] = owned_contracts[0] if owned_contracts else Stock(symbol, "SMART", "USD")
            qualified_contracts = []
            if requested_contracts:
                try:
                    qualified_contracts = ib.qualifyContracts(*requested_contracts.values()) or []
                except Exception:
                    logger.warning("Batch TWS contract qualification failed; trying symbols individually", exc_info=True)
                    for symbol, contract in requested_contracts.items():
                        try:
                            qualified_contracts.extend(ib.qualifyContracts(contract) or [])
                        except Exception:
                            logger.warning("TWS contract qualification failed for manual quote symbol=%s", symbol, exc_info=True)
            qualified = {}
            for symbol, requested_contract in requested_contracts.items():
                matching = [contract for contract in qualified_contracts
                            if normalize_symbol(getattr(contract, "symbol", None)) == symbol
                            and getattr(contract, "secType", None) == "STK"
                            and getattr(contract, "currency", None) == getattr(requested_contract, "currency", None)
                            and (safe_number(getattr(contract, "conId", None)) or 0) > 0
                            and (symbol not in position_contracts
                                 or market_data_contract_key(contract) == market_data_contract_key(requested_contract))]
                if len(matching) != 1:
                    results[symbol] = {"symbol": symbol, "status": "contract_unavailable"}
                else:
                    qualified[symbol] = matching[0]
            if qualified:
                selection_conn = get_db_connection()
                qualified_at = utc_now_iso()
                try:
                    with selection_conn:
                        for symbol, contract in qualified.items():
                            action_plan_prices.save_contract_selection(
                                selection_conn, resolved, symbol,
                                market_data_contract_key(contract),
                                getattr(contract, "secType", None),
                                getattr(contract, "currency", None),
                                qualified_at,
                            )
                finally:
                    selection_conn.close()
            observations = _ManualQuoteObservations({market_data_contract_key(contract) for contract in qualified.values()})
            tickers, diagnostics, _refresh = request_ib_tickers_with_retry(
                ib, list(qualified.values()), purpose="manual_execution_quotes",
                quote_observations=observations,
            )
            refresh_at = utc_now_iso()
            for symbol, contract in qualified.items():
                contract_key = market_data_contract_key(contract)
                diagnostic = diagnostics.get(contract_key) or diagnostics.get(symbol) or {}
                proof = _manual_quote_proof_from_ticker(
                    tickers.get(contract_key), contract_key, refresh_at, diagnostic,
                    observations=observations,
                )
                if proof:
                    proof["symbol"] = symbol
                    proof_store[symbol] = proof
                    market_observed_at = min(proof["bid_tick_at"], proof["ask_tick_at"])
                    results[symbol] = {
                        "symbol": symbol, "status": "verified", "bid": proof["bid"],
                        "ask": proof["ask"], "verified_at": market_observed_at,
                        "market_observed_at": market_observed_at,
                        "retrieved_at": proof["refresh_at"], "timestamp_kind": "market_observation",
                    }
                else:
                    ticker = tickers.get(contract_key)
                    price = extract_price(ticker)
                    if is_valid_market_price(price):
                        source = _ticker_price_source(ticker, price) or "marketPrice"
                        data_type = getattr(ticker, "marketDataType", None)
                        delayed = data_type in (3, 4) or bool(diagnostic.get("delayed"))
                        frozen = data_type in (2, 4)
                        # This is a retrieval timestamp, not a fabricated exchange tick timestamp.
                        source_prefix = "delayed_frozen_" if delayed and frozen else "delayed_" if delayed else "frozen_" if frozen else ""
                        proof = {"symbol": symbol, "contract_key": contract_key, "price": price,
                                 "price_source": source_prefix + source,
                                 "refresh_at": refresh_at, "retrieved_at": refresh_at,
                                 "market_observed_at": None, "delayed": delayed, "frozen": frozen,
                                 "security_type": getattr(contract, "secType", None),
                                 "currency": getattr(contract, "currency", None),
                                 "acquisition_kind": observations.acquisition_kind(
                                     ticker, contract_key, source_prefix + source, diagnostic,
                                     selected_price=price,
                                 ),
                                 "price_warning": "Delayed-frozen market data." if delayed and frozen else "Frozen market data." if frozen else None}
                        proof_store[symbol] = proof
                        results[symbol] = {"symbol": symbol, "status": "updated", "price": price,
                                           "source": proof["price_source"], "market_observed_at": None,
                                           "retrieved_at": refresh_at, "timestamp_kind": "retrieval"}
                    else:
                        results[symbol] = {"symbol": symbol, "status": "unavailable",
                                           "reason": diagnostic.get("reason") or "No newer usable market price received; retaining the last usable price."}
                if proof:
                    price_conn = get_db_connection()
                    try:
                        with price_conn:
                            action_plan_prices.persist_observation(price_conn, resolved, symbol, proof)
                    finally:
                        price_conn.close()
            return self._send_json({"results": [results[symbol] for symbol in symbols]})
        except Exception:
            logger.exception("Manual execution quote refresh unavailable")
            return self._send_json({
                "error": "TWS market data unavailable",
                "results": [{"symbol": symbol, "status": "tws_unavailable"} for symbol in symbols],
            }, status=503)
        finally:
            if live_mode_requested:
                try:
                    ib.reqMarketDataType(3)
                except Exception:
                    logger.warning("Unable to restore TWS market data mode after manual quote refresh")

    def handle_action_plan_get(self, account_id=None, execution_modes=None):
        if execution_modes not in (None, "both"):
            return self._send_json({"error": "execution_modes must be both when supplied"}, status=400)
        try:
            conn = get_db_connection()
            try:
                resolved_account_id = resolve_portfolio_account(conn, account_id)
                self._send_json(build_action_plan(
                    conn, account_id=resolved_account_id,
                    include_manual_execution=execution_modes == "both",
                ))
            finally:
                conn.close()
        except PortfolioAccountResolutionError as exc:
            return self._send_json(_portfolio_account_error_payload(exc), status=exc.status)
        except PortfolioDataUnavailableError:
            return self._send_json(_portfolio_data_unavailable_payload(), status=PortfolioDataUnavailableError.status)
        except ValueError as exc:
            if "account_id is required when multiple IB accounts exist" in str(exc):
                return self._send_json(
                    {"error": MULTIPLE_IB_ACCOUNTS_API_LIMITATION, "details": str(exc)},
                    status=409,
                )
            logger.exception("Unable to build Action Plan")
            self._send_json({"error": "Unable to build Action Plan.", "details": str(exc)}, status=500)
        except Exception as exc:
            logger.exception("Unable to build Action Plan")
            self._send_json({"error": "Unable to build Action Plan.", "details": str(exc)}, status=500)

    def handle_action_plan_detail_get(self, symbol, account_id=None, execution_modes=None):
        if execution_modes not in (None, "both"):
            return self._send_json({"error": "execution_modes must be both when supplied"}, status=400)
        try:
            conn = get_db_connection()
            try:
                resolved_account_id = resolve_portfolio_account(conn, account_id)
                if execution_modes == "both":
                    details = get_manual_action_plan_details(conn, symbol, account_id=resolved_account_id)
                    if not details["action_detail"]:
                        return self._send_json({"error": "Action Plan symbol not found"}, status=404)
                    self._send_json(details)
                else:
                    detail = get_action_plan_detail(conn, symbol, account_id=resolved_account_id)
                    if not detail:
                        return self._send_json({"error": "Action Plan symbol not found"}, status=404)
                    self._send_json({"action_detail": detail})
            finally:
                conn.close()
        except PortfolioAccountResolutionError as exc:
            return self._send_json(_portfolio_account_error_payload(exc), status=exc.status)
        except PortfolioDataUnavailableError:
            return self._send_json(_portfolio_data_unavailable_payload(), status=PortfolioDataUnavailableError.status)
        except ValueError as exc:
            if "account_id is required when multiple IB accounts exist" in str(exc):
                return self._send_json(
                    {"error": MULTIPLE_IB_ACCOUNTS_API_LIMITATION, "details": str(exc)},
                    status=409,
                )
            logger.exception("Unable to build Action Plan detail")
            self._send_json({"error": "Unable to build Action Plan detail.", "details": str(exc)}, status=500)
        except Exception as exc:
            logger.exception("Unable to build Action Plan detail")
            self._send_json({"error": "Unable to build Action Plan detail.", "details": str(exc)}, status=500)

    def handle_configuration_general_get(self):
        conn = get_db_connection()
        try:
            self._send_json({"settings": get_general_configuration(conn)})
        except Exception as exc:
            self._send_json(
                {"error": "Unable to load general configuration.", "details": str(exc)},
                status=500,
            )
        finally:
            conn.close()

    def handle_configuration_general_put(self):
        payload = self._read_json_body() or {}
        settings = payload.get("settings", {})
        if not isinstance(settings, dict):
            return self._send_json({"error": "settings must be an object"}, status=400)

        conn = get_db_connection()
        try:
            save_general_configuration(conn, settings)
            self._send_json({"ok": True, "settings": get_general_configuration(conn)})
        except ValueError as exc:
            self._send_json({"error": str(exc)}, status=400)
        except Exception as exc:
            self._send_json(
                {"error": "Unable to save general configuration.", "details": str(exc)},
                status=500,
            )
        finally:
            conn.close()

    def handle_configuration_prompts_preview(self):
        payload = self._read_json_body() or {}
        symbol = normalize_symbol(payload.get("symbol"))
        if not symbol:
            return self._send_json({"error": "Symbol is required."}, status=400)

        price = get_latest_price_for_symbol(symbol)

        conn = get_db_connection()
        try:
            templates, _sources = get_all_prompt_templates(conn, purpose="prompt_configuration_preview")
        finally:
            conn.close()

        profile = resolve_company_profile_from_tws(symbol)
        company_name = profile.get("company_name")
        if not company_name:
            return self._send_json({"error": f"Unable to resolve company name from TWS/IBKR for symbol {symbol}"}, status=400)

        context = build_prompt_context(symbol=symbol, price=price, company_name=company_name)
        preview = {
            key: render_prompt_template(template, context)
            for key, template in templates.items()
        }

        self._send_json(
            {
                "symbol": symbol,
                "price": context["$Price"],
                "rendered_prompts": preview,
            }
        )

    def handle_alerts_get(self):
        conn = get_db_connection()
        try:
            self._send_json({"alerts": get_alerts(conn)})
        except Exception as exc:
            self._send_json({"error": "Unable to load alerts.", "details": str(exc)}, status=500)
        finally:
            conn.close()

    def handle_alert_detail_get(self, raw_alert_id):
        try:
            alert_id = int(raw_alert_id)
        except Exception:
            return self._send_json({"error": "Invalid alert id"}, status=400)

        conn = get_db_connection()
        try:
            alert = get_alert_by_id(conn, alert_id)
            if not alert:
                return self._send_json({"error": "Alert not found"}, status=404)
            self._send_json({"alert": alert})
        except Exception as exc:
            self._send_json({"error": "Unable to load alert detail.", "details": str(exc)}, status=500)
        finally:
            conn.close()

    def handle_alerts_check_recent_events(self):
        payload = self._read_json_body() or {}
        symbols_payload = payload.get("symbols", [])
        if not isinstance(symbols_payload, list):
            return self._send_json({"error": "symbols must be an array"}, status=400)
        symbols = []
        for value in symbols_payload:
            symbol = normalize_symbol(value)
            if symbol:
                symbols.append(symbol)
        if not symbols:
            return self._send_json({"error": "No valid symbols provided"}, status=400)

        conn = get_db_connection()
        try:
            summary = run_recent_event_check(conn, symbols)
            self._send_json(summary, status=207 if summary["errors_count"] else 200)
        finally:
            conn.close()

    def handle_alerts_status_put(self, raw_alert_id):
        try:
            alert_id = int(raw_alert_id)
        except Exception:
            return self._send_json({"error": "Invalid alert id"}, status=400)
        payload = self._read_json_body() or {}
        status_value = str(payload.get("status", "")).strip()
        if status_value not in {"New", "Reviewed", "Dismissed"}:
            return self._send_json({"error": "status must be one of New, Reviewed, Dismissed"}, status=400)

        conn = get_db_connection()
        try:
            cursor = conn.execute(
                "UPDATE thesis_review_alerts SET status = ?, updated_at = ? WHERE id = ?",
                (status_value, utc_now_iso(), alert_id),
            )
            conn.commit()
            if cursor.rowcount == 0:
                return self._send_json({"error": "Alert not found"}, status=404)
            self._send_json({"ok": True, "id": alert_id, "status": status_value})
        except Exception as exc:
            self._send_json({"error": "Unable to update alert status.", "details": str(exc)}, status=500)
        finally:
            conn.close()


class BakingMoneyHTTPServer(ThreadingHTTPServer):
    # MCP envelopes and their inner API requests share this loopback listener.
    request_queue_size = 32


def create_http_server(address=None):
    return BakingMoneyHTTPServer(address or (HOST, PORT), BakingMoneyHandler)


if __name__ == "__main__":
    configure_bakingmoney_logging(force=True)

    if not STATIC_DIR.exists():
        raise FileNotFoundError("Missing static directory. Expected: ./static")

    evaluation_backup.recover_pending(BACKUP_DIR)
    init_db()
    db_monitoring.monitor.start_history(BASE_DIR / 'monitoring' / 'history.json')
    server = create_http_server()
    get_paper_service().start()
    print(f"Server running at http://{HOST}:{PORT}")
    try:
        server.serve_forever()
    finally:
        server.server_close()
        for service in list(_paper_services.values()):
            service.close()
        for manager in list(_job_managers.values()):
            manager.close()
        if _tws_worker is not None:
            _tws_worker.close()
        if _paper_tws_worker is not None:
            _paper_tws_worker.close()
        db_monitoring.monitor.close()

