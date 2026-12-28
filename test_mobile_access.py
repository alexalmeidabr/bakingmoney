"""Synthetic TLS and fake-backend tests; never connect to the running app."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from http.client import HTTPSConnection, HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import StringIO
import json
from pathlib import Path
import ssl
import tempfile
import threading
import time
import unittest
from unittest import mock
from urllib.parse import urlencode

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
import ipaddress
import mobile_access as mobile


def certificates(root):
    # Fresh test-only key and certificate. Neither is deployed or checked in.
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'Synthetic mobile test')])
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(datetime.now(timezone.utc) - timedelta(minutes=1))
            .not_valid_after(datetime.now(timezone.utc) + timedelta(days=1))
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address('127.0.0.1'))]), False)
            .sign(key, hashes.SHA256()))
    (root / 'server.pem').write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    raw = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    (root / 'key.dpapi').write_bytes(mobile.dpapi(raw))
    return raw


class FakeBackend(BaseHTTPRequestHandler):
    calls = []

    def log_message(self, *_):
        pass

    def do_GET(self):
        self.calls.append((self.command, self.path, dict(self.headers)))
        body = json.dumps({'analysis': [], 'positions': [], 'accounts': [], 'connections': [{'host': 'secret-broker-config'}]}).encode()
        self.send_response(200)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('X-BakingMoney-Mobile-Read', 'enforced-v1')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class MobileHTTPTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temp.name)
        cls.key = certificates(cls.root)
        cls.record = mobile.password_record('synthetic-password-never-deployed')

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def setUp(self):
        self.store = mobile.StateStore(self.root)
        # Production rejects loopback mobile configuration. This test-only patch
        # lets the actual TLS listener stay on loopback with isolated data.
        patch = mock.patch.object(mobile, 'private_ipv4', lambda value: value)
        patch.start()
        self.addCleanup(patch.stop)
        self.store.write(dict(enabled=True, bind='127.0.0.1', subnet='127.0.0.0/24', port=8443,
                              generation='test-generation', **self.record))
        FakeBackend.calls = []
        self.backend = ThreadingHTTPServer(('127.0.0.1', 0), FakeBackend)
        self.thread = threading.Thread(target=self.backend.serve_forever, daemon=True)
        self.thread.start()
        self.server = mobile.MobileServer(('127.0.0.1', 0), self.store,
                                          mobile.tls_context(self.store), self.backend.server_port)
        state = self.store.read()
        state['port'] = self.server.server_port
        self.store.write(state)
        self.server.identity = state
        self.thread2 = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread2.start()
        self.context = ssl.create_default_context(cafile=str(self.root / 'server.pem'))
        self.authority = '127.0.0.1:' + str(self.server.server_port)
        self.cookie = None

    def tearDown(self):
        for server, thread in ((self.server, self.thread2), (self.backend, self.thread)):
            server.shutdown()
            server.server_close()
            thread.join()

    def request(self, path, method='GET', body=None, headers=None, authenticated=True):
        supplied = {'Host': self.authority}
        if self.cookie and authenticated:
            supplied['Cookie'] = self.cookie
        supplied.update(headers or {})
        conn = HTTPSConnection('127.0.0.1', self.server.server_port, context=self.context, timeout=5)
        try:
            conn.request(method, path, body=body, headers=supplied)
            response = conn.getresponse()
            return response.status, dict(response.getheaders()), response.read()
        finally:
            conn.close()

    def login(self, password='synthetic-password-never-deployed'):
        result = self.request('/mobile/login', 'POST', urlencode({'password': password}),
                              {'Origin': 'https://' + self.authority, 'Content-Type': 'application/x-www-form-urlencoded'})
        if result[0] == 303:
            self.cookie = result[1]['Set-Cookie'].split(';')[0]
        return result

    def use_pin(self, pin='0427'):
        state = self.store.read()
        state.update(mobile.password_record(pin))
        self.store.write_pin_failures(state, 0)
        self.store.write(state)
        return state

    def restart_gateway(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread2.join()
        self.store = mobile.StateStore(self.root)
        self.server = mobile.MobileServer(('127.0.0.1', 0), self.store,
                                          mobile.tls_context(self.store), self.backend.server_port)
        state = self.store.read()
        state['port'] = self.server.server_port
        self.store.write(state)
        self.server.identity = state
        self.thread2 = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread2.start()
        self.authority = '127.0.0.1:' + str(self.server.server_port)
        self.cookie = None

    def test_pin_login_numeric_form_cookie_and_readonly_enforcement(self):
        state = self.use_pin()
        page = self.request('/')[2]
        self.assertIn(b'4-digit PIN', page)
        self.assertIn(b'inputmode="numeric"', page)
        self.assertIn(b'maxlength="4"', page)
        self.assertEqual(self.login('427')[0], 401)
        self.assertEqual(self.login('0427')[0], 303)
        self.assertEqual(self.store.pin_failures(state), 0)
        self.assertEqual(self.request('/api/analysis')[0], 200)
        for path in ('/mcp', '/api/paper-trading', '/api/configuration/general'):
            self.assertEqual(self.request(path)[0], 403)
        self.assertEqual(self.request('/api/analysis', 'POST', b'{}')[0], 403)
        self.assertEqual(self.request('/mobile/logout', 'POST', headers={'Origin': 'https://' + self.authority})[0], 200)
        self.assertEqual(self.request('/api/analysis')[0], 401)
        self.assertNotIn('"0427"', (self.root / 'mobile.json').read_text())
        self.assertNotIn('"0427"', self.store.pin_attempt_file(state).read_text())

    def test_pin_lock_survives_gateway_restart_and_rate_window_reset(self):
        state = self.use_pin()
        self.assertEqual([self.login('9999')[0] for _ in range(5)], [401] * 4 + [429])
        self.assertEqual(self.store.pin_failures(state), 5)
        self.restart_gateway()
        with mock.patch.object(mobile, 'check_password', wraps=mobile.check_password) as verify:
            result = self.login('0427')
            self.assertEqual(result[0], 429)
            self.assertIn(b'locked', result[2])
            verify.assert_not_called()
        self.assertEqual(FakeBackend.calls, [])

    def test_pin_lock_requires_local_credential_rotation_not_disable_enable(self):
        state = self.use_pin()
        self.assertEqual(self.login('0427')[0], 303)
        for _ in range(5):
            self.login('9999')
        # A failed sign-in locks new logins, without invalidating good sessions.
        self.assertEqual(self.request('/api/analysis')[0], 200)
        with mock.patch.object(mobile, 'default_store', return_value=self.store), redirect_stdout(StringIO()):
            mobile.main(['disable'])
            mobile.main(['enable'])
            self.assertEqual(self.login('0427')[0], 429)
            replacement = mobile.password_record('0853')
            with mock.patch.object(mobile, 'ask_password', return_value=replacement):
                mobile.main(['revoke'])
            self.assertFalse(self.store.read()['enabled'])
            mobile.main(['enable'])
        self.assertEqual(self.request('/api/analysis')[0], 401)
        self.assertEqual(self.login('0427')[0], 401)
        self.assertEqual(self.login('0853')[0], 303)
        self.assertEqual(self.store.pin_failures(state), 5)
        self.assertEqual(self.store.pin_failures(self.store.read()), 0)

    def test_concurrent_pin_attempts_share_the_persisted_budget(self):
        state = self.use_pin()
        with mock.patch.object(mobile, 'check_password', wraps=mobile.check_password) as verify:
            with ThreadPoolExecutor(max_workers=8) as pool:
                statuses = list(pool.map(lambda _: self.login('9999')[0], range(8)))
            self.assertEqual(statuses.count(401), 4)
            self.assertEqual(statuses.count(429), 4)
            self.assertEqual(verify.call_count, 5)
        self.assertEqual(self.store.pin_failures(state), 5)

    def test_pin_attempt_is_reserved_before_verification_and_storage_fails_closed(self):
        state = self.use_pin()
        def interrupted_verification(*_):
            self.assertEqual(self.store.pin_failures(state), 1)
            raise OSError('synthetic interruption')
        with mock.patch.object(mobile, 'check_password', side_effect=interrupted_verification):
            self.assertEqual(self.login('0427')[0], 403)
        self.assertEqual(self.store.pin_failures(state), 1)
        with mock.patch.object(self.store, 'write_pin_failures', side_effect=PermissionError), \
             mock.patch.object(mobile, 'check_password') as verify:
            self.assertEqual(self.login('0427')[0], 403)
            verify.assert_not_called()
        for value in ('missing', '{}', '{"failures": -1}', '{"failures": true}', 'not-json'):
            with self.subTest(value=value):
                path = self.store.pin_attempt_file(state)
                if value == 'missing':
                    path.unlink(missing_ok=True)
                else:
                    path.write_text(value)
                self.assertEqual(self.login('0427')[0], 403)
        self.assertEqual(FakeBackend.calls, [])

    def test_pin_reservation_is_committed_to_disk_before_verification(self):
        state = self.use_pin()
        commit, verify = mobile.os.fsync, mobile.check_password
        events = []
        def committed(fd):
            commit(fd)
            events.append(('commit', self.store.pin_failures(state)))
        def verified(password, record):
            events.append(('verify', self.store.pin_failures(state)))
            return verify(password, record)
        with mock.patch.object(mobile.os, 'fsync', side_effect=committed), \
             mock.patch.object(mobile, 'check_password', side_effect=verified):
            self.assertEqual(self.login('0427')[0], 303)
        # Reading the record at the commit boundary also checks that Python's
        # buffered writer was flushed before the OS commit was attempted.
        self.assertEqual(events, [('commit', 1), ('verify', 1), ('commit', 0)])

    def test_pin_reservation_commit_failure_prevents_verification_and_session(self):
        self.use_pin()
        with mock.patch.object(mobile.os, 'fsync', side_effect=OSError('synthetic commit failure')) as commit, \
             mock.patch.object(mobile, 'check_password') as verify:
            code, headers, _ = self.login('0427')
        self.assertEqual(code, 403)
        commit.assert_called_once()
        verify.assert_not_called()
        self.assertNotIn('Set-Cookie', headers)
        self.assertEqual(self.server.sessions, {})
        self.assertEqual(FakeBackend.calls, [])

    def test_interrupted_counter_write_fails_closed_until_local_reset(self):
        self.use_pin()
        def interrupted_write(value, handle):
            handle.write('{"failures":')
            raise OSError('synthetic interrupted write')
        with mock.patch.object(mobile.json, 'dump', side_effect=interrupted_write), \
             mock.patch.object(mobile, 'check_password') as verify:
            self.assertEqual(self.login('0427')[0], 403)
            verify.assert_not_called()
        self.assertEqual(self.login('0427')[0], 403)
        self.assertEqual(self.server.sessions, {})
        # A partial in-place write is not silently replaced with a fresh budget.
        with mock.patch.object(mobile, 'default_store', return_value=self.store), \
             mock.patch.object(mobile, 'ask_password', return_value=mobile.password_record('0853')), \
             redirect_stdout(StringIO()):
            mobile.main(['revoke'])
            mobile.main(['enable'])
        self.assertEqual(self.login('0853')[0], 303)

    def test_pin_successful_verification_requires_reset_commit_before_session(self):
        self.use_pin()
        original_commit = mobile.os.fsync
        commits = []
        def reset_failure(fd):
            commits.append(fd)
            if len(commits) == 2:
                raise OSError('synthetic reset commit failure')
            original_commit(fd)
        with mock.patch.object(mobile.os, 'fsync', side_effect=reset_failure), \
             mock.patch.object(mobile, 'check_password', wraps=mobile.check_password) as verify:
            code, headers, _ = self.login('0427')
        self.assertEqual(code, 403)
        self.assertEqual(len(commits), 2)
        verify.assert_called_once()
        self.assertNotIn('Set-Cookie', headers)
        self.assertEqual(self.server.sessions, {})

    def test_local_rotation_during_pin_verification_cannot_restore_old_settings(self):
        old = self.use_pin()
        real_verify = mobile.check_password
        def rotate(password, state):
            valid = real_verify(password, state)
            with mock.patch.object(mobile, 'default_store', return_value=self.store), \
                 mock.patch.object(mobile, 'ask_password', return_value=mobile.password_record('0853')), \
                 redirect_stdout(StringIO()):
                mobile.main(['revoke'])
            return valid
        with mock.patch.object(mobile, 'check_password', side_effect=rotate):
            self.assertEqual(self.login('0427')[0], 403)
        current = self.store.read()
        self.assertFalse(current['enabled'])
        self.assertNotEqual(current['salt'], old['salt'])
        self.assertEqual(self.store.pin_failures(current), 0)
        self.assertEqual(self.store.pin_failures(old), 1)
        self.assertEqual(self.server.sessions, {})

    def test_legacy_long_password_configurations_work_without_migration(self):
        state = self.store.read()
        state.pop('credential_type')
        self.store.write(state)
        self.assertEqual(self.login()[0], 303)

    def test_authentication_cookies_logout_and_no_credential_forwarding(self):
        self.assertIn(b'Sign in', self.request('/')[2])
        self.assertEqual(self.request('/api/analysis')[0], 401)
        self.assertEqual(FakeBackend.calls, [])
        self.assertEqual(self.login('incorrect-password-xxxxxxxx')[0], 401)
        status, headers, _ = self.login()
        self.assertEqual(status, 303)
        for attribute in ('Secure', 'HttpOnly', 'SameSite=Strict', 'Path=/', 'Max-Age=28800'):
            self.assertIn(attribute, headers['Set-Cookie'])
        status, headers, body = self.request('/api/analysis', headers={'Authorization': 'secret', 'X-HTTP-Method-Override': 'DELETE'})
        self.assertEqual(status, 200)
        self.assertEqual(headers['Cache-Control'], 'no-store')
        forwarded = FakeBackend.calls[-1][2]
        self.assertNotIn('Cookie', forwarded)
        self.assertNotIn('Authorization', forwarded)
        self.assertNotIn('X-HTTP-Method-Override', forwarded)
        self.assertEqual(forwarded['Host'], '127.0.0.1:' + str(self.backend.server_port))
        self.assertNotIn(b'secret-broker-config', self.request('/api/ib-accounts')[2])
        self.assertEqual(self.request('/mobile/logout', 'POST', headers={'Origin': 'https://' + self.authority})[0], 200)
        self.assertEqual(self.request('/api/analysis')[0], 401)

    def test_server_side_deny_list_cannot_be_bypassed_by_methods_paths_or_queries(self):
        self.login()
        paths = ['/mcp', '/mcp/', '/api/admin/system-monitor', '/api/configuration/general',
                 '/api/paper-trading', '/api/manual-execution-triggers', '/api/ib-connections',
                 '/api/backup/export', '/api/jobs', '/api/evaluations/TEST/run/files/key.pem',
                 '/api/review-runs/run/recovery', '/api/review-runs/run/events',
                 '/api/positions?refresh=1', '/api/positions?refresh=0',
                 '/api/positions?ownership=1&ownership=1', '/api/analysis?anything=1',
                 '/api/analysis/TEST/../../mcp', '/api/analysis/%2e%2e',
                 '/api/positions%3frefresh=1', '//127.0.0.1:8080/api/analysis',
                 'http://127.0.0.1:8080/api/analysis', '/static/../.env', '/.env',
                 '/bakingmoney.db', '/static/%2e%2e/mobile.json', '/static/paper_trading.js']
        for path in paths:
            with self.subTest(path=path):
                self.assertEqual(self.request(path)[0], 403)
        for method in ('POST', 'PUT', 'PATCH', 'DELETE', 'HEAD', 'OPTIONS', 'TRACE', 'CONNECT'):
            self.assertEqual(self.request('/api/analysis', method, b'{}')[0], 403)
        self.assertEqual(FakeBackend.calls, [])

    def test_read_routes_and_mobile_shell(self):
        self.login()
        routes = ['/api/positions?account_id=TEST&ownership=1', '/api/analysis', '/api/analysis/TEST?version_id=1',
                  '/api/analysis/BRK%20B', '/api/analysis/versions/1/external-scenarios',
                  '/api/company-news?q=synthetic&limit=10', '/api/company-news/TEST',
                  '/api/company-news/TEST/stories/test-story?revision=1',
                  '/api/review-runs?symbol=TEST&summary=1&limit=100', '/api/review-runs/test_run']
        for path in routes:
            self.assertEqual(self.request(path)[0], 200, path)
        html = self.request('/')[2]
        self.assertIn(b'class="mobile-readonly"', html)
        self.assertIn(b'mobile_readonly.js', html)
        self.assertNotIn(b'/static/review_replacement.js', html)
        self.assertNotIn(b'/static/paper_trading.js', html)
        self.assertNotIn(b'/static/system_monitor.js', html)
        for name in mobile.STATIC:
            self.assertEqual(self.request('/static/' + name)[0], 200, name)

    def test_host_origin_and_network_checks(self):
        self.login()
        for headers in ({'Host': 'attacker.test'}, {'Origin': 'https://attacker.test'},
                        {'Sec-Fetch-Site': 'cross-site'}, {'Sec-Fetch-Site': 'same-site'}):
            self.assertEqual(self.request('/api/analysis', headers=headers)[0], 403)
        body = urlencode({'password': 'synthetic-password-never-deployed'})
        self.assertEqual(self.request('/mobile/login', 'POST', body, {'Content-Type': 'application/x-www-form-urlencoded'})[0], 403)
        state = self.store.read()
        state['subnet'] = '127.0.1.0/24'
        self.store.write(state)
        self.assertEqual(self.request('/api/analysis')[0], 403)
        self.assertEqual(FakeBackend.calls, [])

    def test_dotted_news_story_requires_authentication_and_cannot_escape_read_policy(self):
        route = '/api/company-news/TEST/stories/synthetic.disclosure.v2'
        self.assertEqual(self.request(route)[0], 401)
        self.assertEqual(FakeBackend.calls, [])
        self.login()
        self.assertEqual(self.request(route + '?revision=1')[0], 200)
        self.assertEqual(FakeBackend.calls[-1][1], route + '?revision=1')
        FakeBackend.calls.clear()
        for target in (route + '/artifacts/author/file.md', route + '?refresh=1',
                       '/api/company-news/TEST/stories/../mcp',
                       '/api/company-news/TEST/stories/%2e%2e',
                       '/api/company-news/TEST/stories/.hidden',
                       '/api/company-news/TEST/stories/' + 'a' * 101):
            self.assertEqual(self.request(target)[0], 403)
        self.assertEqual(self.request(route, 'POST', b'{}')[0], 403)
        self.assertEqual(FakeBackend.calls, [])

    def test_revocation_disablement_expiry_and_restart(self):
        self.login()
        state = self.store.read()
        state['generation'] = 'rotated'
        self.store.write(state)
        self.assertEqual(self.request('/api/analysis')[0], 401)
        self.login()
        with self.server.lock:
            self.server.sessions = {key: (0, value[1]) for key, value in self.server.sessions.items()}
        self.assertEqual(self.request('/api/analysis')[0], 401)
        self.login()
        state['enabled'] = False
        self.store.write(state)
        self.assertEqual(self.request('/api/analysis')[0], 403)

    def test_rate_limit_and_tls_certificate_verification(self):
        for _ in range(10):
            self.assertEqual(self.login('bad')[0], 401)
        self.assertEqual(self.login()[0], 429)
        connection = HTTPSConnection('127.0.0.1', self.server.server_port, timeout=5)
        with self.assertRaises(ssl.SSLCertVerificationError):
            connection.request('GET', '/')
        connection.close()
        plain = HTTPConnection('127.0.0.1', self.server.server_port, timeout=2)
        with self.assertRaises((OSError, TimeoutError)):
            plain.request('GET', '/')
            plain.getresponse()
        plain.close()
        self.assertEqual(self.server.context.minimum_version, ssl.TLSVersion.TLSv1_2)

    def test_secret_storage_cleanup_and_logs(self):
        self.assertNotIn(self.key, (self.root / 'key.dpapi').read_bytes())
        self.assertNotIn('synthetic-password-never-deployed', (self.root / 'mobile.json').read_text())
        self.assertFalse(list(self.root.glob('tls-*')))
        output = StringIO()
        with redirect_stderr(output):
            self.login()
            self.request('/api/analysis?password=do-not-log-this')
        self.assertEqual(output.getvalue(), '')

    def test_gateway_fails_closed_without_backend_readonly_acknowledgement(self):
        self.login()
        with mock.patch.object(FakeBackend, 'send_header', autospec=True) as header:
            original = BaseHTTPRequestHandler.send_header
            header.side_effect = lambda handler, key, value: None if key == 'X-BakingMoney-Mobile-Read' else original(handler, key, value)
            self.assertEqual(self.request('/api/analysis')[0], 503)


class ConfigurationTests(unittest.TestCase):
    def test_pin_password_formats_and_legacy_verifiers(self):
        for secret in ('0000', '0427', 'x' * 16, 'x' * 256):
            with self.subTest(length=len(secret)):
                record = mobile.password_record(secret)
                self.assertTrue(mobile.check_password(secret, record))
                self.assertFalse(mobile.check_password('99999', record))
                self.assertNotIn(secret, record.values())
        for invalid in ('', '123', '12345', 'abcd', '12 3', '\u0661\u0662\u0663\u0664', 'x' * 15, 'x' * 257, None):
            with self.subTest(value=invalid):
                with self.assertRaises(mobile.CredentialError):
                    mobile.password_record(invalid)
        record = mobile.password_record('0427')
        record.pop('credential_type')
        self.assertFalse(mobile.check_password('0427', record))

    def test_setup_errors_do_not_echo_entered_secrets(self):
        for entries in (['four', 'four'], ['synthetic-first-value', 'synthetic-second-value']):
            with mock.patch.object(mobile.getpass, 'getpass', side_effect=entries):
                with self.assertRaises(mobile.CredentialError) as error:
                    mobile.ask_password()
                for entry in entries:
                    self.assertNotIn(entry, str(error.exception))

    def test_pin_configuration_initializes_disabled_state_and_attempt_record(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = mobile.StateStore(root)
            cert, key = root / 'source.pem', root / 'source-key.pem'
            cert.write_bytes(b'synthetic certificate')
            key.write_bytes(b'synthetic key')
            decoded = {'subjectAltName': (('IP Address', '192.168.1.40'),),
                       'notAfter': 'Jan  1 00:00:00 2100 GMT'}
            with mock.patch.object(mobile, 'default_store', return_value=store), \
                 mock.patch.object(mobile, 'protect_private_directory'), \
                 mock.patch.object(mobile.ssl, 'SSLContext'), \
                 mock.patch.object(mobile.ssl._ssl, '_test_decode_cert', return_value=decoded), \
                 mock.patch.object(mobile, 'dpapi', return_value=b'protected-test-key'), \
                 mock.patch.object(mobile.getpass, 'getpass', side_effect=['0427', '0427']), \
                 redirect_stdout(StringIO()):
                mobile.main(['configure', '--bind', '192.168.1.40', '--subnet', '192.168.1.0/24',
                             '--cert', str(cert), '--key', str(key)])
            state = store.read()
            self.assertFalse(state['enabled'])
            self.assertEqual(state['credential_type'], 'pin')
            self.assertEqual(store.pin_failures(state), 0)
            self.assertTrue(mobile.check_password('0427', state))

    def test_private_bind_only_and_default_disabled(self):
        for value in ('0.0.0.0', '127.0.0.1', '8.8.8.8', '::', '169.254.1.1'):
            with self.assertRaises(ValueError):
                mobile.private_ipv4(value)
        self.assertEqual(mobile.private_ipv4('192.168.1.40'), '192.168.1.40')
        # Importing or running the original start.py never imports this module.
        self.assertNotIn('import mobile_access', (mobile.ROOT / 'start.py').read_text(encoding='utf-8'))


if __name__ == '__main__':
    unittest.main()

