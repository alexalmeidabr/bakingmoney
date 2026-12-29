"""Opt-in LAN HTTPS reader. Never imports/starts the app, MCP, jobs or IB.

Configure locally; serve manually or through opt-in start.py. The only upstream is the
existing loopback web listener. Unknown routes, methods and query keys fail closed.
"""
import argparse
from collections import deque
import ctypes
from ctypes import wintypes
import getpass
import hashlib
import hmac
from http.client import HTTPConnection
from http.cookies import SimpleCookie, CookieError
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import ssl
import subprocess
import tempfile
import threading
import time
from urllib.parse import parse_qs, quote, unquote, urlencode, urlsplit

ROOT = Path(__file__).resolve().parent
COOKIE = '__Host-bakingmoney-mobile'
SESSION_SECONDS = 8 * 60 * 60
PIN_ATTEMPTS = 5
MAX_RESPONSE = 32 * 1024 * 1024
ID = r'[A-Za-z0-9_-]{1,120}'
NEWS_STORY_ID = r'[A-Za-z0-9_][A-Za-z0-9._-]{0,99}'
SYMBOL = r'[A-Za-z0-9._ -]{1,30}'
# This list is deliberately independent of the desktop router. No wildcard API
# prefixes, broker refresh, configuration, downloads, archive, recovery or jobs.
READ_ROUTES = (
    (r'/api/ib-accounts', set()),
    (r'/api/positions', {'account_id', 'ownership'}),
    (r'/api/analysis', set()),
    (r'/api/analysis/' + SYMBOL, {'version_id'}),
    (r'/api/analysis/versions/[0-9]+/external-scenarios', set()),
    (r'/api/company-news', {'symbol', 'status', 'development', 'q', 'offset', 'limit'}),
    (r'/api/company-news/' + SYMBOL, {'status', 'offset', 'limit'}),
    (r'/api/company-news/' + SYMBOL + '/stories/' + NEWS_STORY_ID, {'revision', 'offset'}),
    (r'/api/review-runs', {'symbol', 'version_id', 'status', 'limit', 'include_workflow', 'summary'}),
    (r'/api/review-runs/' + ID, {'summary'}),
)
STATIC = frozenset({
    'styles.css', 'mobile.css', 'mobile_readonly.js', 'app.js', 'ownership_status.js',
    'earnings_calendar_date_filters.js', 'action_plan_sorting.js', 'portfolio_account_selector.js',
    'navigation_history.js', 'work_review_graph.js', 'review_progress.js',
    'company_news.js', 'news_monitor.js', 'rating_v2.js', 'linear_v2.js', 'paper_trading.css',
})


def canonical_read_target(target):
    """Return a reconstructed safe target, never forward raw request targets."""
    if len(target) > 2048 or '\\' in target:
        raise ValueError('Noncanonical path')
    parsed = urlsplit(target)
    if parsed.scheme or parsed.netloc or parsed.fragment or not target.startswith('/') or target.startswith('//'):
        raise ValueError('Origin-form path required')
    path = unquote(parsed.path, errors='strict')
    if quote(path, safe='/._-') != parsed.path:
        raise ValueError('Noncanonical path encoding')
    for pattern, allowed in READ_ROUTES:
        if re.fullmatch(pattern, path):
            query = parse_qs(parsed.query, keep_blank_values=True, strict_parsing=True, max_num_fields=12)
            if not set(query) <= allowed or any(len(v) != 1 for v in query.values()):
                raise ValueError('Query is not read-only')
            if any(len(v[0]) > 200 for v in query.values()):
                raise ValueError('Query is too long')
            if 'ownership' in query and query['ownership'] != ['1']:
                raise ValueError('Only cached ownership reads are supported')
            return parsed.path + ('?' + urlencode({k: v[0] for k, v in query.items()}) if query else '')
    raise ValueError('Route is unavailable in read-only mode')


def private_ipv4(value):
    address = ipaddress.IPv4Address(value)
    if not any(address in ipaddress.ip_network(n) for n in ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16')):
        raise ValueError('Choose an RFC1918 private IPv4 address, not a wildcard, public or loopback address')
    return str(address)


def protect_private_directory(path):
    """Only current Windows user and SYSTEM may read inherited secret files."""
    if os.name != 'nt':
        raise ValueError('Mobile credential setup requires Windows')
    path.mkdir(parents=True, exist_ok=True)
    sid = subprocess.check_output(['whoami', '/user', '/fo', 'csv', '/nh'], text=True).strip().split(',')[-1].strip('"')
    if not re.fullmatch(r'S-1-[0-9-]+', sid):
        raise ValueError('Unable to identify current Windows user')
    subprocess.run(['icacls', str(path), '/reset'], check=True, capture_output=True)
    subprocess.run(['icacls', str(path), '/inheritance:r', '/grant:r',
                    '*' + sid + ':(OI)(CI)F', '*S-1-5-18:(OI)(CI)F'], check=True, capture_output=True)


class Blob(ctypes.Structure):
    _fields_ = [('size', wintypes.DWORD), ('data', ctypes.POINTER(ctypes.c_ubyte))]


def dpapi(data, decrypt=False):
    if os.name != 'nt':
        raise ValueError('Private keys require Windows current-user DPAPI')
    raw = ctypes.create_string_buffer(data)
    source = Blob(len(data), ctypes.cast(raw, ctypes.POINTER(ctypes.c_ubyte)))
    result = Blob()
    crypt = ctypes.WinDLL('crypt32', use_last_error=True)
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    function = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    function.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p,
                         ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
    function.restype = wintypes.BOOL
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    if not function(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(result)):
        raise OSError('Windows credential protection failed')
    try:
        return ctypes.string_at(result.data, result.size)
    finally:
        kernel.LocalFree(result.data)


class CredentialError(ValueError):
    """Safe-to-display local credential validation, never containing its value."""


def credential_type(password):
    if isinstance(password, str):
        if re.fullmatch(r'[0-9]{4}', password):
            return 'pin'
        if 16 <= len(password) <= 256:
            return 'password'
    raise CredentialError('Use exactly 4 digits for a PIN, or a password of 16 to 256 characters')


def password_record(password):
    kind = credential_type(password)
    salt = secrets.token_bytes(32)
    digest = hashlib.pbkdf2_hmac('sha256', password.encode(), salt, 600000)
    return {'salt': salt.hex(), 'hash': digest.hex(), 'credential_type': kind}


def check_password(password, state):
    try:
        kind = credential_type(password)
    except CredentialError:
        return False
    # Existing long-password configurations need no migration. A PIN must be
    # explicitly recorded so it cannot bypass the persistent attempt budget.
    if kind != state.get('credential_type', 'password'):
        return False
    digest = hashlib.pbkdf2_hmac('sha256', password.encode(), bytes.fromhex(state['salt']), 600000)
    return hmac.compare_digest(digest.hex(), state['hash'])


class StateStore:
    def __init__(self, path):
        self.path = Path(path)

    def read(self):
        # Re-read per request so disable and rotation revoke existing sessions.
        state = json.loads((self.path / 'mobile.json').read_text(encoding='utf-8'))
        private_ipv4(state['bind'])
        network = ipaddress.IPv4Network(state['subnet'], strict=True)
        if not network.is_private or ipaddress.ip_address(state['bind']) not in network or network.prefixlen < 16:
            raise ValueError('Invalid private subnet')
        if not 1024 <= state['port'] <= 65535 or state['port'] in (8080, 8081):
            raise ValueError('Choose a separate unprivileged mobile port')
        return state

    def write(self, state):
        self._write(self.path / 'mobile.json', state)

    def pin_attempt_file(self, state):
        # Separate, per-credential records cannot overwrite configuration or a
        # concurrently rotated credential. Restart/enable never replenish tries.
        identity = hashlib.sha256(state['salt'].encode('ascii')).hexdigest()
        return self.path / ('pin-attempts-' + identity + '.json')

    def pin_failures(self, state):
        failures = json.loads(self.pin_attempt_file(state).read_text(encoding='utf-8'))['failures']
        if type(failures) is not int or not 0 <= failures <= PIN_ATTEMPTS:
            raise ValueError('Invalid PIN attempt record')
        return failures

    def write_pin_failures(self, state, failures):
        # PIN checks are serialized by the gateway lock. Commit this record
        # in place: a temp-file rename could recover the older counter after
        # an OS crash even if the temporary file's contents were flushed.
        # A partial/corrupt record fails closed; only local rotation resets it.
        with self.pin_attempt_file(state).open('w', encoding='utf-8') as handle:
            json.dump({'failures': failures}, handle)
            handle.flush()
            # On Windows fsync calls the CRT _commit disk-flush operation.
            # Let failures propagate: no verification/session may follow them.
            os.fsync(handle.fileno())

    def _write(self, target, state):
        temporary = self.path / ('state-' + secrets.token_hex(8) + '.tmp')
        try:
            temporary.write_text(json.dumps(state), encoding='utf-8')
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)


def tls_context(store):
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    # OpenSSL requires a file. It exists only during load, under the user/SYSTEM
    # ACL, never in the repo, backups or general temp directory.
    fd, filename = tempfile.mkstemp(prefix='tls-', dir=store.path)
    try:
        with os.fdopen(fd, 'wb') as handle:
            handle.write(dpapi((store.path / 'key.dpapi').read_bytes(), decrypt=True))
        context.load_cert_chain(store.path / 'server.pem', filename)
    finally:
        Path(filename).unlink(missing_ok=True)
    return context


LOGIN = b'''<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>BakingMoney sign in</title>
<link rel="stylesheet" href="/mobile-login.css"><main><h1>BakingMoney</h1>
<p>Private network access &middot; Read only</p><form method="post" action="/mobile/login">
<label>Password <input type="password" name="password" required minlength="16" maxlength="256"
autocomplete="current-password"></label><button>Sign in</button></form></main></html>'''
LOGIN_CSS = b'body{font:18px system-ui;background:#f5f7fb;color:#101828}main{max-width:28rem;margin:10vh auto;padding:24px}input,button{display:block;box-sizing:border-box;width:100%;padding:14px;margin:12px 0;font:inherit}'


def login_page(state):
    page = LOGIN
    if state.get('credential_type') == 'pin':
        page = page.replace(b'<label>Password', b'<label>4-digit PIN').replace(
            b'minlength="16" maxlength="256"',
            b'minlength="4" maxlength="4" inputmode="numeric" pattern="[0-9]{4}"')
    return page


class MobileServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False
    request_queue_size = 16

    def __init__(self, address, store, context, backend_port=8080):
        self.store, self.context, self.backend_port = store, context, backend_port
        self.identity = store.read()
        self.sessions, self.attempts = {}, deque()
        self.lock, self.slots = threading.Lock(), threading.BoundedSemaphore(16)
        super().__init__(address, MobileHandler)

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            request.close()
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            request.settimeout(10)
            request = self.context.wrap_socket(request, server_side=True)
            super().process_request_thread(request, client_address)
        except (OSError, ssl.SSLError):
            request.close()
        finally:
            self.slots.release()

    def handle_error(self, request, client_address):
        # Never log headers, bodies, query strings, cookies or backend data.
        pass


class MobileHandler(BaseHTTPRequestHandler):
    server_version = 'BakingMoneyMobile'
    sys_version = ''

    def log_message(self, *_):
        pass

    def send_error(self, code, message=None, explain=None):
        self.deny(code)

    def reply(self, status, body=b'', content_type='application/json', cookie=None):
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Pragma', 'no-cache')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('X-Frame-Options', 'DENY')
        # Form POST Origin becomes "null" under no-referrer in Chromium.
        # same-origin preserves our CSRF check without sending external referrers.
        self.send_header('Referrer-Policy', 'same-origin')
        self.send_header('Content-Security-Policy', "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; form-action 'self'; base-uri 'none'; object-src 'none'")
        if cookie:
            self.send_header('Set-Cookie', cookie)
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(body)

    def deny(self, status=403):
        self.reply(status, b'{"error":"Unavailable in mobile read-only mode"}')

    def state(self):
        try:
            state = self.server.store.read()
            authority = state['bind'] + ':' + str(state['port'])
            if (not state['enabled'] or state['bind'] != self.server.identity['bind'] or
                state['port'] != self.server.identity['port'] or
                ipaddress.ip_address(self.client_address[0]) not in ipaddress.ip_network(state['subnet']) or
                self.headers.get_all('Host') != [authority] or
                self.headers.get('Sec-Fetch-Site') in ('cross-site', 'same-site') or
                self.headers.get('Origin', 'https://' + authority) != 'https://' + authority):
                return None
            return state
        except (ValueError, KeyError, OSError):
            return None

    def authenticated(self, state):
        try:
            cookies = SimpleCookie(self.headers.get('Cookie', ''))
            token = cookies[COOKIE].value
        except (KeyError, CookieError):
            return False
        with self.server.lock:
            now = time.monotonic()
            self.server.sessions = {k: v for k, v in self.server.sessions.items() if v[0] > now}
            session = self.server.sessions.get(hashlib.sha256(token.encode()).hexdigest())
            return bool(session and session[1] == state['generation'])

    def do_GET(self):
        state = self.state()
        if state is None:
            return self.deny()
        if self.path == '/mobile-login.css':
            return self.reply(200, LOGIN_CSS, 'text/css')
        if not self.authenticated(state):
            if self.path in ('/', '/mobile/login'):
                return self.reply(200, login_page(state), 'text/html; charset=utf-8')
            return self.deny(401)
        if self.path in ('/', '/static/index.html'):
            html = (ROOT / 'static/index.html').read_text(encoding='utf-8')
            html = html.replace('<body>', '<body class="mobile-readonly">')
            # Load mode before any dashboard code. Privileged modules are absent.
            html = html.replace('</head>', '<link rel="stylesheet" href="/static/mobile.css"><script src="/static/mobile_readonly.js"></script></head>')
            html = re.sub(r'<script src="/static/(?:paper_trading|system_monitor|system_monitor_report|review_replacement|evaluation_archive)\.js[^\"]*"></script>', '', html)
            return self.reply(200, html.encode(), 'text/html; charset=utf-8')
        path = urlsplit(self.path).path
        if path.startswith('/static/') and path.removeprefix('/static/') in STATIC:
            name = path.removeprefix('/static/')
            return self.reply(200, (ROOT / 'static' / name).read_bytes(),
                              'text/css' if name.endswith('.css') else 'text/javascript')
        try:
            target = canonical_read_target(self.path)
        except ValueError:
            return self.deny()
        # Construct a new request: no forwarded auth, Host, override, cookies,
        # proxy env, body, redirects or user-selected upstream host/port.
        connection = HTTPConnection('127.0.0.1', self.server.backend_port, timeout=12)
        try:
            connection.request('GET', target, headers={'Accept': 'application/json', 'X-BakingMoney-Mobile-Read': '1'})
            response = connection.getresponse()
            if (response.status != 200 or response.getheader('Content-Type', '').split(';')[0] != 'application/json' or
                response.getheader('X-BakingMoney-Mobile-Read') != 'enforced-v1'):
                return self.reply(503, b'{"error":"Desktop data unavailable; no action was started"}')
            raw = response.read(MAX_RESPONSE + 1)
            if len(raw) > MAX_RESPONSE:
                return self.deny(502)
            data = json.loads(raw)
            if path == '/api/ib-accounts':
                data = {'accounts': data.get('accounts', []), 'connections': []}
            return self.reply(200, json.dumps(data, allow_nan=False).encode())
        except (OSError, ValueError):
            return self.reply(503, b'{"error":"Desktop data unavailable; no action was started"}')
        finally:
            connection.close()

    def do_POST(self):
        state = self.state()
        # The ONLY POSTs are local gateway authentication, never proxied.
        if state is None or self.path not in ('/mobile/login', '/mobile/logout'):
            return self.deny()
        authority = 'https://' + state['bind'] + ':' + str(state['port'])
        if self.headers.get_all('Origin') != [authority] or self.headers.get('Transfer-Encoding'):
            return self.deny()
        if self.path == '/mobile/logout':
            if not self.authenticated(state):
                return self.deny(401)
            cookies = SimpleCookie(self.headers.get('Cookie', ''))
            with self.server.lock:
                self.server.sessions.pop(hashlib.sha256(cookies[COOKIE].value.encode()).hexdigest(), None)
            return self.reply(200, b'{"ok":true}', cookie=COOKIE + '=; Path=/; Secure; HttpOnly; SameSite=Strict; Max-Age=0')
        if self.headers.get('Content-Type', '').split(';')[0] != 'application/x-www-form-urlencoded':
            return self.deny()
        try:
            lengths = self.headers.get_all('Content-Length') or []
            if len(lengths) != 1 or not 0 < int(lengths[0]) <= 2048:
                return self.deny(413)
            with self.server.lock:
                now = time.monotonic()
                while self.server.attempts and self.server.attempts[0] < now - 60:
                    self.server.attempts.popleft()
                if len(self.server.attempts) >= 10:
                    return self.deny(429)
                self.server.attempts.append(now)
            form = parse_qs(self.rfile.read(int(lengths[0])).decode('utf-8'), max_num_fields=2)
            if set(form) != {'password'} or len(form['password']) != 1:
                return self.deny(401)
            if state.get('credential_type') == 'pin':
                with self.server.lock:
                    failures = self.server.store.pin_failures(state)
                    if failures >= PIN_ATTEMPTS:
                        return self.pin_locked()
                    # Reserve durably BEFORE verification. A process crash
                    # cannot refund a guess; persistence failure denies access.
                    self.server.store.write_pin_failures(state, failures + 1)
                    if not check_password(form['password'][0], state):
                        return self.pin_locked() if failures + 1 >= PIN_ATTEMPTS else self.deny(401)
                    if self.server.store.read() != state:
                        return self.deny()
                    self.server.store.write_pin_failures(state, 0)
            elif not check_password(form['password'][0], state):
                return self.deny(401)
            # Disable/rotation during password hashing also fails closed.
            if self.server.store.read() != state:
                return self.deny()
            token = secrets.token_urlsafe(32)
            with self.server.lock:
                now = time.monotonic()
                self.server.sessions = {k: v for k, v in self.server.sessions.items() if v[0] > now and v[1] == state['generation']}
                if len(self.server.sessions) >= 32:
                    return self.deny(429)
                self.server.sessions[hashlib.sha256(token.encode()).hexdigest()] = (now + SESSION_SECONDS, state['generation'])
            self.send_response(303)
            self.send_header('Location', '/')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Content-Length', '0')
            self.send_header('Set-Cookie', COOKIE + '=' + token + '; Path=/; Secure; HttpOnly; SameSite=Strict; Max-Age=' + str(SESSION_SECONDS))
            self.end_headers()
        except (ValueError, KeyError, OSError):
            return self.deny()

    def pin_locked(self):
        return self.reply(429, b'{"error":"Mobile PIN sign-in is locked. Reset mobile access on the Windows PC."}')

    do_HEAD = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = do_TRACE = do_CONNECT = lambda self: self.deny()


def default_store():
    if os.name != 'nt' or not os.environ.get('LOCALAPPDATA'):
        raise ValueError('Mobile mode is configured on the Windows host')
    return StateStore(Path(os.environ['LOCALAPPDATA']) / 'BakingMoney' / 'MobileAccess')


def ask_password():
    password = getpass.getpass('New mobile PIN (4 digits) or password (16+ characters): ')
    if password != getpass.getpass('Repeat mobile PIN or password: '):
        raise CredentialError('PINs/passwords differ; enter the same value twice')
    return password_record(password)


def serve(store, *, context=None, announce=True):
    state = store.read()
    if not state['enabled']:
        raise ValueError('Mobile access is disabled')
    server = MobileServer((state['bind'], state['port']), store, context or tls_context(store))
    server.timeout = 1
    if announce:
        print('Read-only mobile HTTPS gateway running. Desktop, MCP and broker services are unchanged.')
    try:
        while store.read()['enabled']:
            server.handle_request()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    setup = sub.add_parser('configure')
    setup.add_argument('--bind', required=True)
    setup.add_argument('--subnet', required=True)
    setup.add_argument('--port', type=int, default=8443)
    setup.add_argument('--cert', type=Path, required=True)
    setup.add_argument('--key', type=Path, required=True)
    for command in ('enable', 'disable', 'revoke', 'serve'):
        sub.add_parser(command)
    args = parser.parse_args(argv)
    store = default_store()
    if args.command == 'configure':
        if (store.path / 'mobile.json').exists():
            raise ValueError('Already configured. Disable and follow the address/certificate renewal procedure')
        bind = private_ipv4(args.bind)
        network = ipaddress.IPv4Network(args.subnet, strict=True)
        if not network.is_private or ipaddress.ip_address(bind) not in network or network.prefixlen < 16:
            raise ValueError('Choose the exact private interface subnet, /16 or smaller')
        if not 1024 <= args.port <= 65535 or args.port in (8080, 8081):
            raise ValueError('Use a separate mobile port (default 8443)')
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(args.cert, args.key)
        # Match the selected IP before persisting anything. mkcert creates SANs.
        certificate = ssl._ssl._test_decode_cert(str(args.cert))
        if ('IP Address', bind) not in certificate.get('subjectAltName', ()):
            raise ValueError('Server certificate must contain the selected IP SAN')
        if ssl.cert_time_to_seconds(certificate['notAfter']) <= time.time():
            raise ValueError('Server certificate has expired')
        record = ask_password()
        protect_private_directory(store.path)
        (store.path / 'server.pem').write_bytes(args.cert.read_bytes())
        (store.path / 'key.dpapi').write_bytes(dpapi(args.key.read_bytes()))
        if record['credential_type'] == 'pin':
            store.write_pin_failures(record, 0)
        store.write(dict(enabled=False, bind=bind, subnet=str(network), port=args.port,
                         generation=secrets.token_hex(32), **record))
        print('Configured, disabled. Remove the staging private key. See docs/mobile-access.md for firewall and enable steps.')
        return
    state = store.read()
    if args.command in ('enable', 'disable', 'revoke'):
        if args.command == 'revoke':
            state.update(ask_password())
            if state['credential_type'] == 'pin':
                store.write_pin_failures(state, 0)
        state['generation'] = secrets.token_hex(32)
        state['enabled'] = args.command == 'enable'
        store.write(state)
        print('Mobile access ' + ('enabled; run start.py, or run mobile_access.py serve manually.' if state['enabled'] else 'disabled; all mobile sessions revoked.'))
        return
    serve(store)


if __name__ == '__main__':
    try:
        main()
    except CredentialError as error:
        raise SystemExit('Mobile setup/start failed: ' + str(error))
    except (ValueError, OSError, ssl.SSLError, subprocess.CalledProcessError):
        raise SystemExit('Mobile setup/start failed. Check local configuration, certificate, permissions and port; no desktop service was restarted.')

