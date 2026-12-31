"""Local-browser controls; intentionally absent from MCP mutation routes."""
import hmac
import os
import re
import secrets
from contextlib import closing, nullcontext
from urllib.parse import urlparse, parse_qs

from paper_execution import PaperStore, TradingBlocked, is_paper_account_id
from portfolio_refresh import paper_cash_summary

CONTROL_TOKEN = secrets.token_urlsafe(32)


def permission(web):
    profile = web.get_ib_profiles().get('paper')
    account = os.environ.get('IB_PAPER_ACCOUNT_ID', '').strip()
    try:
        client = int(os.environ.get('IB_PAPER_EXECUTION_CLIENT_ID', '21'))
        with closing(web.get_db_connection()) as c: saved = web.get_ib_account(c, account)
        configured = bool(profile and not profile.error and is_paper_account_id(account)
                          and saved and saved.get('connection_profile') == 'paper'
                          and client > 0 and client not in {web.IB_CLIENT_ID, profile.client_id})
    except (ValueError, TypeError): client, configured = None, False
    return dict(account=account, client_id=client, configured=configured,
                allowed=configured and os.environ.get('IB_PAPER_TRADING_ALLOWED', '').lower() == 'true')


def local_browser(handler, mutation=False):
    if any(handler.headers.get(k) for k in ('Forwarded', 'X-Forwarded-For', 'X-Forwarded-Host', 'X-Real-IP', 'CF-Connecting-IP')):
        return False
    host = handler.headers.get('Host', '')
    parsed = urlparse('http://' + host)
    expected_port = handler.server.server_address[1]
    try:
        valid = (handler.client_address[0] in {'127.0.0.1', '::1'} and parsed.hostname in {'localhost', '127.0.0.1', '::1'}
                 and parsed.port == expected_port and handler.headers.get('Sec-Fetch-Site') == 'same-origin')
    except ValueError: return False
    if mutation:
        valid = valid and handler.headers.get('Origin') == 'http://' + host
    return valid


def dispatch(web, handler, method):
    path = urlparse(handler.path).path
    if path != '/api/paper-trading' and not path.startswith('/api/paper-trading/'): return False
    try:
        store = PaperStore(web.DB_PATH)
        if method == 'GET' and re.fullmatch(r'/api/paper-trading/cycles/[a-f0-9]{32}', path):
            cycle = store.cycle(path.rsplit('/', 1)[-1])
            handler._send_json({'cycle': cycle} if cycle else {'error': 'Paper cycle not found.'}, 200 if cycle else 404)
            return True
        if method == 'GET' and path == '/api/paper-trading':
            query = parse_qs(urlparse(handler.path).query)
            offset, limit = int(query.get('offset', ['0'])[0]), int(query.get('limit', ['50'])[0])
            if not 0 <= offset <= 1000000 or not 1 <= limit <= 100: raise ValueError('Invalid order history page.')
            data = store.status(offset, limit); data['permission'] = permission(web)
            if data['control'].get('account') is None: data['control']['account'] = data['permission']['account']
            data['portfolio_summary'] = paper_cash_summary(web, data['control']['account'])
            service = web.get_paper_service()
            data['monitor_running'] = bool(service.thread and service.thread.is_alive() and service.owns_process)
            data['broker_connection'] = service.connection_status()
            if local_browser(handler): data['csrf_token'] = CONTROL_TOKEN
            handler._send_json(data); return True
        if method != 'POST':
            handler._send_json({'error': 'Unknown paper monitor operation.'}, 404); return True
        token = handler.headers.get('X-Paper-Token', '')
        if not local_browser(handler, True) or not hmac.compare_digest(token, CONTROL_TOKEN):
            handler._send_json({'error': 'Use the local same-origin paper monitor to change execution controls.'}, 403); return True
        if int(handler.headers.get('Content-Length', '0')) > 16384: raise ValueError('Paper control request is too large.')
        body = handler._read_json_body()
        if not isinstance(body, dict): raise ValueError('A JSON object is required.')
        command = path.rsplit('/', 1)[-1]
        permitted = permission(web)
        service = web.get_paper_service()
        if command == 'settings':
            if set(body) != {'settings'}: raise ValueError('Expected settings patch.')
            with service.actions if hasattr(service, 'actions') else nullcontext():
                store.configure(body['settings'])
            handler._send_json({'control': store.control()}); return True
        if command in {'review-order','resolve-order'}:
            from paper_order_recovery import receipt
            from paper_execution import digest
            required = {'account','expected_revision','order_ref'}
            if command == 'resolve-order': required |= {'review_id','confirm_not_executed','acknowledge_no_broker_receipt','reason'}
            if set(body) != required: raise ValueError('Unexpected order-review arguments.')
            if (isinstance(body['expected_revision'],bool) or not isinstance(body['expected_revision'],int)
                    or body['expected_revision'] < 0 or not re.fullmatch(r'bm-paper-[A-Za-z0-9_-]+',str(body['order_ref']))):
                raise ValueError('A current order reference and revision are required.')
            if not permitted['configured'] or body['account'] != permitted['account']:
                handler._send_json({'error':'Exact configured paper account confirmation is required.'},403); return True
            if command == 'resolve-order':
                if not permitted['allowed']:
                    handler._send_json({'error':'Explicit paper permission is required for manual resolution.'},403); return True
                if (not re.fullmatch(r'[a-f0-9]{32}',str(body['review_id']))
                        or body['confirm_not_executed'] is not True or body['acknowledge_no_broker_receipt'] is not True
                        or not isinstance(body['reason'],str) or not 10 <= len(body['reason'].strip()) <= 1000):
                    raise ValueError('Confirm both review acknowledgements and provide a 10–1000 character explanation.')
                existing = receipt(store,body['review_id'])
                if existing:
                    if existing[0] != digest(body): raise TradingBlocked('This review has a different recorded confirmation.')
                    handler._send_json({'resolution':existing[1],'control':store.control()}); return True
                service.request(command,account=body['account'],expected_revision=body['expected_revision'],confirmation=body)
            else:
                service.request(command,account=body['account'],expected_revision=body['expected_revision'],order_ref=body['order_ref'])
            handler._send_json({'control':store.control()},202); return True
        if command not in {'preview', 'arm', 'run', 'reconcile', 'recover', 'pause', 'stop'}:
            handler._send_json({'error': 'Unknown paper execution command.'}, 404); return True
        arguments = {'account', 'expected_revision', 'recovery_id'} if command == 'recover' else {'account', 'expected_revision'} if command in {'arm', 'run'} else set()
        if command == 'run': arguments.add('preview_id')
        if set(body) != arguments: raise ValueError('Unexpected paper control arguments.')
        if command == 'run' and not re.fullmatch(r'[a-f0-9]{32}', str(body['preview_id'])):
            raise ValueError('The exact validated preview identifier is required.')
        if command == 'recover' and not re.fullmatch(r'[a-f0-9]{32}', str(body['recovery_id'])):
            raise ValueError('A current baseline review identifier is required.')
        if command in {'arm', 'run', 'recover'} and (isinstance(body['expected_revision'], bool)
                or not isinstance(body['expected_revision'], int) or body['expected_revision'] < 0):
            raise ValueError('A current confirmation revision is required.')
        if command not in {'pause', 'stop'} and not permitted['configured']:
            handler._send_json({'error': 'Configure and verify the exact DU paper account first.'}, 403); return True
        if command in {'arm', 'run'} and (not permitted['allowed'] or body.get('account') != permitted['account']):
            handler._send_json({'error': 'Paper permission and exact account confirmation are required.'}, 403); return True
        if command == 'recover':
            if body['account'] != permitted['account']:
                handler._send_json({'error': 'Exact paper account confirmation is required.'}, 403); return True
            service.request(command, account=body['account'], expected_revision=body['expected_revision'], recovery_id=body['recovery_id'])
        elif command in {'arm', 'run'}:
            service.request(command, account=body['account'], expected_revision=body['expected_revision'],
                            **({'preview_id':body['preview_id']} if command == 'run' else {}))
        else: service.request(command, account=body.get('account'))
        handler._send_json({'control': store.control(), 'message': 'Paper command queued; inspect monitor results.'}, 200 if command == 'pause' else 202)
        return True
    except TradingBlocked as exc: handler._send_json({'error': str(exc)}, 409); return True
    except (ValueError, TypeError) as exc: handler._send_json({'error': str(exc)}, 400); return True


