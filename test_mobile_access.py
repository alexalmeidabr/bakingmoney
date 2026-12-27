"""Synthetic TLS and fake-backend tests; never connect to the running app."""
from contextlib import contextmanager, redirect_stderr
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
    def test_private_bind_only_and_default_disabled(self):
        for value in ('0.0.0.0', '127.0.0.1', '8.8.8.8', '::', '169.254.1.1'):
            with self.assertRaises(ValueError):
                mobile.private_ipv4(value)
        self.assertEqual(mobile.private_ipv4('192.168.1.40'), '192.168.1.40')
        # Importing or running the original start.py never imports this module.
        self.assertNotIn('import mobile_access', (mobile.ROOT / 'start.py').read_text(encoding='utf-8'))


if __name__ == '__main__':
    unittest.main()
