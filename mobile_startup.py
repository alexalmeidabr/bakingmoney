"""Bounded, optional mobile startup. Parent-side imports are stdlib only.

The controller and hidden gateway run in separate -E -S Python processes.
No credentials are sent to a listener, printed, or put in process arguments.
No app, MCP, broker, firewall, CA or credential configuration is changed here.
"""
import hmac
from http.client import HTTPConnection, HTTPSConnection, HTTPException
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import socket
import ssl
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parent
# Windows can take about two seconds to surface WSAECONNREFUSED for a closed
# local port. A shorter connect timeout must not be mistaken for a listener.
CONNECT_TIMEOUT = 3.0
PROBE_TIMEOUT = 0.75
READY_TIMEOUT = 5.0
CONTROLLER_TIMEOUT = 12.0
COMMAND = r'.\venv\Scripts\python.exe'
GUIDE = 'docs/mobile-access.md'
MESSAGES = {
    'unconfigured': f'Mobile HTTPS is not configured (optional). Follow {GUIDE} for the local IP, certificate, PIN/password and private firewall rule, then explicitly enable it.',
    'disabled': f'Mobile HTTPS is disabled. To opt in, run {COMMAND} mobile_access.py enable, then rerun start.py.',
    'configuration': f'Mobile HTTPS configuration is invalid or unreadable. Use the same Windows account as setup and follow the local configuration/renewal steps in {GUIDE}.',
    'certificate_missing': f'Mobile HTTPS certificate is missing. Follow the certificate renewal steps in {GUIDE}; install only this PC\'s public CA certificate on the phone.',
    'certificate_expired': f'Mobile HTTPS certificate has expired. Renew it for the current local IP using {GUIDE}; do not bypass phone certificate warnings.',
    'certificate_invalid': f'Mobile HTTPS certificate is unreadable, does not match the local IP or is not currently valid. Check permissions, the PC clock and the certificate/SAN renewal steps in {GUIDE}.',
    'key': f'Mobile HTTPS private key could not be loaded. Run as the Windows user who configured it; if necessary follow this PC\'s protected-key setup in {GUIDE}.',
    'address': f'Mobile HTTPS local IP is not assigned to this PC. Connect to the intended private Wi-Fi and run .\\tools\\mobile_access.ps1 -Action Inspect; follow the address-renewal steps in {GUIDE} if it changed.',
    'listener': f'Mobile HTTPS port is occupied or its gateway identity could not be verified. Leave other services running. Check only the mobile gateway; {COMMAND} mobile_access.py serve provides a foreground diagnostic.',
    'probe_timeout': f'Mobile HTTPS connection or sign-in verification timed out; port ownership is unknown. No extra gateway was launched. Check the configured local IP/private-network firewall and retry start.py, or run {COMMAND} mobile_access.py serve for a foreground diagnostic. Desktop and MCP continue.',
    'pin_record': f'Mobile PIN attempt record is unavailable or invalid. Run {COMMAND} mobile_access.py revoke locally to choose a credential again, then explicitly enable access. Attempts were not reset.',
    'backend': 'Mobile HTTPS data support is unavailable or busy. Wait and rerun start.py. If the desktop lacks the mobile read-only guard, update/restart only when all evaluations are idle; no service was restarted.',
    'changed': 'Mobile configuration changed during startup. No retry or re-enable was performed. Rerun start.py to check its current state.',
    'launch': f'Mobile HTTPS could not start. Check the venv Python, mobile_startup.py and mobile_access.py; run {COMMAND} mobile_access.py serve for a foreground diagnostic. See {GUIDE}.',
    'timeout': 'Mobile HTTPS startup did not complete within its time limit. Its state is unverified; desktop and MCP continue. Rerun start.py later to check it, or use mobile_access.py disable to stop mobile access.',
}
CHILD_CODES = {code: number for number, code in enumerate((
    'disabled', 'configuration', 'certificate_missing', 'certificate_expired',
    'certificate_invalid', 'key', 'address', 'listener', 'pin_record', 'launch'), 20)}


class StartupProblem(Exception):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def child_environment():
    # Do not give the mobile process the tunnel API key, model keys, broker
    # settings, PYTHONPATH, or other application environment credentials.
    allowed = {'SYSTEMROOT', 'WINDIR', 'COMSPEC', 'PATH', 'PATHEXT', 'LOCALAPPDATA',
               'APPDATA', 'USERPROFILE', 'HOMEDRIVE', 'HOMEPATH', 'TEMP', 'TMP',
               'OS', 'PROCESSOR_ARCHITECTURE'}
    return {key: value for key, value in os.environ.items() if key.upper() in allowed}


def _private_address(value):
    address = ipaddress.IPv4Address(value)
    if str(address) != value or not any(address in ipaddress.ip_network(network)
            for network in ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16')):
        raise ValueError('Not a canonical private IPv4 address')


def launch_optional(python, app_dir):
    """Parent adapter: no local secrets read, no exception can stop the app."""
    try:
        result = subprocess.run([str(python), '-E', '-S', str(Path(app_dir) / 'mobile_startup.py')],
            cwd=app_dir, env=child_environment(), stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            timeout=CONTROLLER_TIMEOUT, check=False,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        if result.returncode or len(result.stdout) > 4096:
            raise ValueError('Invalid controller response')
        report = json.loads(result.stdout)
        if not isinstance(report, dict):
            raise ValueError('Invalid controller response')
        code = report.get('code')
        if code == 'ready':
            _private_address(report['bind'])
            port = report['port']
            if (type(port) is not int or not 1024 <= port <= 65535 or port in (8080, 8081)
                    or type(report['reused']) is not bool or type(report['pin_locked']) is not bool):
                raise ValueError('Invalid controller response')
            action = 'reused' if report['reused'] else 'started in the background'
            print(f"Mobile HTTPS {action}: https://{report['bind']}:{port}/ (read only).")
            if report['pin_locked']:
                print(f'Mobile PIN sign-in is locked. Existing sessions retain their expiry. Run {COMMAND} mobile_access.py revoke locally to choose a credential again, then enable it.')
            print(f'Phone connectivity is not verified: use the same private Wi-Fi, trust this PC\'s public CA, and check its restricted firewall rule using {GUIDE}.')
        elif isinstance(code, str) and code in MESSAGES:
            print(MESSAGES[code])
        else:
            raise ValueError('Invalid controller response')
    except subprocess.TimeoutExpired:
        print(MESSAGES['timeout'])
    except Exception:
        # Never echo controller stdout/stderr, exception values or secrets.
        print(MESSAGES['launch'])


def enabled_state(store):
    try:
        state = store.read()
        if type(state['enabled']) is not bool:
            raise ValueError('Invalid opt-in flag')
        if not state['enabled']:
            raise StartupProblem('disabled')
        _private_address(state['bind'])
        if type(state['port']) is not int:
            raise ValueError('Invalid port type')
        for field in ('generation', 'salt', 'hash'):
            if not isinstance(state[field], str) or not re.fullmatch('[0-9a-f]{64}', state[field]):
                raise ValueError('Invalid credential metadata')
        if state.get('credential_type', 'password') not in ('pin', 'password'):
            raise ValueError('Invalid credential metadata')
    except StartupProblem:
        raise
    except Exception:
        raise StartupProblem('configuration') from None
    if state.get('credential_type') == 'pin':
        try:
            store.pin_failures(state)
        except Exception:
            raise StartupProblem('pin_record') from None
    return state


def certificate(store, state):
    path = store.path / 'server.pem'
    if not path.is_file():
        raise StartupProblem('certificate_missing')
    try:
        decoded = ssl._ssl._test_decode_cert(str(path))
        if ssl.cert_time_to_seconds(decoded['notAfter']) <= time.time():
            raise StartupProblem('certificate_expired')
        if (ssl.cert_time_to_seconds(decoded['notBefore']) > time.time() or
                ('IP Address', state['bind']) not in decoded.get('subjectAltName', ())):
            raise ValueError('Invalid certificate binding')
        pem = path.read_text(encoding='ascii')
        if len(pem) > 128 * 1024:
            raise ValueError('Certificate too large')
        # Trust exactly the configured leaf, not system CAs or any appended CA.
        match = re.search(r'-----BEGIN CERTIFICATE-----.*?-----END CERTIFICATE-----', pem, re.S)
        leaf = match.group(0)
        der = ssl.PEM_cert_to_DER_cert(leaf)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN
        context.load_verify_locations(cadata=leaf)
        return context, der
    except StartupProblem:
        raise
    except Exception:
        raise StartupProblem('certificate_invalid') from None


def local_address(state):
    try:
        # Bind a non-listening ephemeral socket: never probe an old IP now
        # assigned to a different computer on the network.
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as check:
            check.bind((state['bind'], 0))
    except OSError:
        raise StartupProblem('address') from None


def probe(mobile, state, context, der):
    connection = HTTPSConnection(state['bind'], state['port'], context=context, timeout=CONNECT_TIMEOUT)
    try:
        connection.connect()
        # Connection establishment includes TLS. Keep the existing shorter
        # budget for the sign-in request/body, and never skip certificate pins.
        connection.sock.settimeout(PROBE_TIMEOUT)
        if not hmac.compare_digest(connection.sock.getpeercert(binary_form=True), der):
            return 'occupied'
        connection.request('GET', '/mobile/login', headers={
            'Host': state['bind'] + ':' + str(state['port']), 'Connection': 'close'})
        response = connection.getresponse()
        expected = mobile.login_page(state)
        if (response.status == 200 and response.getheader('Content-Type', '').split(';')[0] == 'text/html'
                and response.read(len(expected) + 1) == expected):
            return 'ready'
        return 'occupied'
    except ConnectionRefusedError:
        return 'absent'
    except TimeoutError:
        return 'probe_timeout'
    except (OSError, ValueError, HTTPException):
        return 'occupied'
    finally:
        connection.close()


def backend_ready(port=8080):
    connection = HTTPConnection('127.0.0.1', port, timeout=PROBE_TIMEOUT)
    try:
        # A fresh nonexistent run ID exercises the existing read-only guard
        # without requesting company, portfolio, broker or live review data.
        connection.request('GET', '/api/review-runs/mobile-startup-' + secrets.token_hex(16) + '?summary=1',
            headers={'Accept': 'application/json', 'X-BakingMoney-Mobile-Read': '1', 'Connection': 'close'})
        response = connection.getresponse()
        return (response.status in (200, 404) and response.getheader('X-BakingMoney-Mobile-Read') == 'enforced-v1'
                and response.getheader('Content-Type', '').split(';')[0] == 'application/json'
                and len(response.read(4097)) <= 4096)
    except (OSError, ValueError, HTTPException):
        return False
    finally:
        connection.close()


def controller():
    import mobile_access as mobile
    store = mobile.default_store()
    if not (store.path / 'mobile.json').exists():
        return {'code': 'unconfigured'}
    state = enabled_state(store)
    local_address(state)
    context, der = certificate(store, state)
    status = probe(mobile, state, context, der)
    if store.read() != state:
        raise StartupProblem('changed')
    if status == 'occupied':
        raise StartupProblem('listener')
    if status == 'probe_timeout':
        raise StartupProblem('probe_timeout')
    if not backend_ready():
        raise StartupProblem('backend')
    reused = status == 'ready'
    if not reused:
        if store.read() != state:
            raise StartupProblem('changed')
        process = subprocess.Popen([sys.executable, '-E', '-S', str(ROOT / 'mobile_startup.py'), '--serve'],
            cwd=ROOT, env=child_environment(), stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        deadline = time.monotonic() + READY_TIMEOUT
        while True:
            if store.read() != state:
                raise StartupProblem('changed')
            if probe(mobile, state, context, der) == 'ready':
                reused = process.poll() is not None  # Another launcher won the listener bind.
                break
            code = process.poll()
            if code is not None and code != CHILD_CODES['listener']:
                raise StartupProblem(next((key for key, value in CHILD_CODES.items() if value == code), 'launch'))
            if time.monotonic() >= deadline:
                raise StartupProblem('listener' if code == CHILD_CODES['listener'] else 'timeout')
            time.sleep(0.1)
    if store.read() != state:
        raise StartupProblem('changed')
    return {'code': 'ready', 'bind': state['bind'], 'port': state['port'], 'reused': reused,
            'pin_locked': state.get('credential_type') == 'pin' and store.pin_failures(state) >= mobile.PIN_ATTEMPTS}


def serve_child():
    import mobile_access as mobile
    try:
        store = mobile.default_store()
        state = enabled_state(store)
        local_address(state)
        certificate(store, state)
        try:
            context = mobile.tls_context(store)
        except Exception:
            raise StartupProblem('key') from None
        # Check opt-in again after loading the protected key; never enable it.
        if store.read() != state:
            raise StartupProblem('disabled')
        try:
            mobile.serve(store, context=context, announce=False)
        except OSError:
            raise StartupProblem('listener') from None
        return 0
    except StartupProblem as error:
        return CHILD_CODES.get(error.code, CHILD_CODES['launch'])
    except Exception:
        return CHILD_CODES['launch']


if __name__ == '__main__':
    if sys.argv[1:] == ['--serve']:
        raise SystemExit(serve_child())
    try:
        result = controller()
    except StartupProblem as error:
        result = {'code': error.code}
    except Exception:
        result = {'code': 'launch'}
    print(json.dumps(result), flush=True)
