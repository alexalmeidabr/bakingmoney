"""Optional startup with isolated state, fake processes and loopback-only TLS."""
from contextlib import ExitStack, redirect_stdout
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import StringIO
import json
import os
from pathlib import Path
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

import mobile_access as mobile
import mobile_startup as startup
from test_mobile_access import certificates, FakeBackend
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
import ipaddress


class AdapterTests(unittest.TestCase):
    def run_adapter(self, report=None, error=None, returncode=0):
        output = StringIO()
        result = subprocess.CompletedProcess([], returncode, json.dumps({'code': 'disabled'} if report is None else report), 'PRIVATE-STDERR')
        with mock.patch.object(startup.subprocess, 'run', side_effect=error, return_value=result) as process, \
                mock.patch.dict(os.environ, {'CONTROL_PLANE_API_KEY': 'PRIVATE-TUNNEL-KEY',
                    'OPENAI_API_KEY': 'PRIVATE-MODEL-KEY', 'PYTHONPATH': 'PRIVATE-PYTHONPATH'}), redirect_stdout(output):
            startup.launch_optional(Path('C:/Synthetic App/venv/Scripts/python.exe'), Path('C:/Synthetic App'))
        self.assertNotIn('PRIVATE-', output.getvalue())
        return output.getvalue(), process

    def test_controller_is_hidden_bounded_and_gets_no_application_credentials(self):
        text, process = self.run_adapter()
        args, kwargs = process.call_args
        self.assertEqual(args[0][1:3], ['-E', '-S'])
        self.assertEqual(kwargs['timeout'], startup.CONTROLLER_TIMEOUT)
        self.assertEqual(kwargs['stdin'], subprocess.DEVNULL)
        self.assertEqual(kwargs['creationflags'], getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        self.assertNotIn('CONTROL_PLANE_API_KEY', kwargs['env'])
        self.assertNotIn('OPENAI_API_KEY', kwargs['env'])
        self.assertNotIn('PYTHONPATH', kwargs['env'])
        self.assertNotIn('shell', kwargs)
        self.assertIn('disabled', text)

    def test_each_known_failure_has_actionable_local_instructions(self):
        for code in startup.MESSAGES:
            with self.subTest(code=code):
                text, _ = self.run_adapter({'code': code})
                self.assertEqual(text.strip(), startup.MESSAGES[code])

    def test_corrupt_untrusted_controller_output_is_never_printed(self):
        invalid = [[], {'code': 'PRIVATE-OUTPUT'}, {'code': ['PRIVATE-OUTPUT']},
            {'code': 'ready', 'bind': 'https://PRIVATE-OUTPUT', 'port': 8443},
            {'code': 'ready', 'bind': '8.8.8.8', 'port': 8443, 'reused': False, 'pin_locked': False},
            {'code': 'ready', 'bind': '192.168.1.40', 'port': True, 'reused': False, 'pin_locked': False},
            {'code': 'ready', 'bind': '192.168.1.40', 'port': 8080, 'reused': False, 'pin_locked': False}]
        for value in invalid:
            with self.subTest(value=value):
                text, _ = self.run_adapter(value)
                self.assertIn('could not start', text)

    def test_timeout_and_process_failure_are_nonfatal_and_do_not_echo_exceptions(self):
        for error in (subprocess.TimeoutExpired(['PRIVATE-COMMAND'], 12, output='PRIVATE-OUTPUT'),
                      OSError('PRIVATE-EXCEPTION'), RuntimeError('PRIVATE-EXCEPTION')):
            with self.subTest(kind=type(error).__name__):
                text, _ = self.run_adapter(error=error)
                self.assertTrue('time limit' in text or 'could not start' in text)
        text, _ = self.run_adapter(returncode=1)
        self.assertIn('could not start', text)

    def test_ready_message_contains_only_validated_url_and_pin_lock_guidance(self):
        text, _ = self.run_adapter({'code': 'ready', 'bind': '192.168.10.40', 'port': 8443,
                                   'reused': True, 'pin_locked': True})
        self.assertIn('reused: https://192.168.10.40:8443/', text)
        self.assertIn('mobile_access.py revoke', text)
        self.assertIn('connectivity is not verified', text)


class ControllerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = mobile.StateStore(Path(self.temp.name))
        self.state = dict(enabled=True, bind='192.168.10.40', subnet='192.168.10.0/24', port=8443,
                          generation='a'*64, salt='b'*64, hash='c'*64, credential_type='password')
        self.store.write(self.state)
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(mock.patch.object(mobile, 'default_store', return_value=self.store))
        self.address = self.stack.enter_context(mock.patch.object(startup, 'local_address'))
        self.cert = self.stack.enter_context(mock.patch.object(startup, 'certificate', return_value=(object(), b'leaf')))
        self.probe = self.stack.enter_context(mock.patch.object(startup, 'probe', side_effect=['absent', 'ready']))
        self.backend = self.stack.enter_context(mock.patch.object(startup, 'backend_ready', return_value=True))
        self.process = mock.Mock()
        self.process.poll.return_value = None
        self.spawn = self.stack.enter_context(mock.patch.object(startup.subprocess, 'Popen', return_value=self.process))

    def failure(self, code, function=startup.controller):
        with self.assertRaises(startup.StartupProblem) as error:
            function()
        self.assertEqual(error.exception.code, code)

    def test_unconfigured_and_disabled_never_read_certificates_probe_or_spawn(self):
        for configured in (False, True):
            if configured:
                self.store.write(dict(self.state, enabled=False))
                self.failure('disabled')
            else:
                (self.store.path / 'mobile.json').unlink()
                self.assertEqual(startup.controller(), {'code': 'unconfigured'})
            self.cert.assert_not_called()
            self.probe.assert_not_called()
            self.spawn.assert_not_called()

    def test_malformed_state_cannot_turn_into_implicit_opt_in(self):
        for change in ({'enabled': 'true'}, {'enabled': 1}, {'port': 8443.0}, {'hash': 'PRIVATE'},
                       {'generation': None}, {'credential_type': 'unknown'}):
            with self.subTest(change=change):
                self.store.write(dict(self.state, **change))
                self.failure('configuration')
        self.spawn.assert_not_called()

    def test_existing_gateway_is_reused_without_starting_or_terminating_any_process(self):
        self.probe.side_effect = ['ready']
        before = (self.store.path / 'mobile.json').read_bytes()
        self.assertTrue(startup.controller()['reused'])
        self.spawn.assert_not_called()
        self.assertEqual(before, (self.store.path / 'mobile.json').read_bytes())

    def test_missing_gateway_is_started_hidden_with_same_security_entry_point(self):
        with mock.patch.dict(os.environ, {'CONTROL_PLANE_API_KEY': 'PRIVATE-TUNNEL-KEY'}):
            result = startup.controller()
        self.assertFalse(result['reused'])
        args, kwargs = self.spawn.call_args
        self.assertEqual(args[0], [sys.executable, '-E', '-S', str(startup.ROOT / 'mobile_startup.py'), '--serve'])
        for stream in ('stdin', 'stdout', 'stderr'):
            self.assertEqual(kwargs[stream], subprocess.DEVNULL)
        self.assertTrue(kwargs['close_fds'])
        self.assertEqual(kwargs['creationflags'], getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        self.assertNotIn('CONTROL_PLANE_API_KEY', kwargs['env'])

    def test_unrelated_or_unverified_https_listener_is_never_replaced(self):
        self.probe.side_effect = ['occupied']
        self.failure('listener')
        self.spawn.assert_not_called()

    def test_connection_timeout_is_unknown_not_proof_of_an_occupied_or_free_port(self):
        self.probe.side_effect = ['probe_timeout']
        self.failure('probe_timeout')
        self.spawn.assert_not_called()

    def test_backend_guard_unavailable_does_not_start_or_restart_a_gateway(self):
        self.backend.return_value = False
        self.failure('backend')
        self.spawn.assert_not_called()

    def test_changed_configuration_during_checks_or_spawn_is_never_reenabled(self):
        def changed(*args):
            self.store.write(dict(self.state, enabled=False))
            return 'absent'
        self.probe.side_effect = changed
        self.failure('changed')
        self.spawn.assert_not_called()
        self.assertFalse(self.store.read()['enabled'])

    def test_disable_during_reuse_check_cannot_report_gateway_as_ready(self):
        self.probe.side_effect = ['ready']
        def disable():
            self.store.write(dict(self.state, enabled=False))
            return True
        self.backend.side_effect = disable
        self.failure('changed')
        self.spawn.assert_not_called()

    def test_child_startup_error_is_classified_without_termination_or_retry(self):
        self.probe.side_effect = ['absent', 'absent']
        self.process.poll.return_value = startup.CHILD_CODES['key']
        self.failure('key')
        self.spawn.assert_called_once()
        self.process.terminate.assert_not_called()
        self.process.kill.assert_not_called()

    def test_startup_timeout_is_bounded_and_does_not_kill_an_uncertain_process(self):
        self.probe.side_effect = ['absent', 'absent']
        with mock.patch.object(startup.time, 'monotonic', side_effect=[0, startup.READY_TIMEOUT + 1]):
            self.failure('timeout')
        self.process.terminate.assert_not_called()
        self.process.kill.assert_not_called()

    def test_competing_launcher_can_reuse_the_winner_after_its_own_child_loses_bind(self):
        self.process.poll.return_value = startup.CHILD_CODES['listener']
        self.assertTrue(startup.controller()['reused'])
        self.spawn.assert_called_once()

    def test_competing_launcher_waits_for_winner_readiness_without_respawning(self):
        self.probe.side_effect = ['absent', 'absent', 'ready']
        self.process.poll.return_value = startup.CHILD_CODES['listener']
        with mock.patch.object(startup.time, 'sleep'):
            self.assertTrue(startup.controller()['reused'])
        self.spawn.assert_called_once()

    def test_locked_pin_budget_and_configuration_survive_reuse_unchanged(self):
        state = dict(self.state, credential_type='pin')
        self.store.write(state)
        self.store.write_pin_failures(state, mobile.PIN_ATTEMPTS)
        self.probe.side_effect = ['ready']
        before = {path.name: path.read_bytes() for path in self.store.path.iterdir()}
        self.assertTrue(startup.controller()['pin_locked'])
        self.assertEqual(before, {path.name: path.read_bytes() for path in self.store.path.iterdir()})
        self.spawn.assert_not_called()

    def test_missing_or_corrupt_pin_budget_fails_closed(self):
        state = dict(self.state, credential_type='pin')
        self.store.write(state)
        self.failure('pin_record')
        self.store.pin_attempt_file(state).write_text('{"failures": "zero"}')
        self.failure('pin_record')
        self.spawn.assert_not_called()

    def test_hidden_child_rechecks_disabled_state_and_key_errors_before_listening(self):
        self.store.write(dict(self.state, enabled=False))
        self.assertEqual(startup.serve_child(), startup.CHILD_CODES['disabled'])
        self.store.write(self.state)
        with mock.patch.object(mobile, 'tls_context', side_effect=OSError('PRIVATE-KEY')), \
                mock.patch.object(mobile, 'serve') as serve:
            self.assertEqual(startup.serve_child(), startup.CHILD_CODES['key'])
            serve.assert_not_called()

    def test_hidden_child_passes_through_original_serve_loop_without_new_privileges(self):
        context = object()
        with mock.patch.object(mobile, 'tls_context', return_value=context), mock.patch.object(mobile, 'serve') as serve:
            self.assertEqual(startup.serve_child(), 0)
            serve.assert_called_once_with(self.store, context=context, announce=False)


class RefusalClassificationTests(unittest.TestCase):
    def test_delayed_windows_refusal_is_detected_before_connect_timeout(self):
        # Observed Windows 10061 receipt takes about two seconds. Simulate
        # that boundary without sleeping; the old .75s budget times out first.
        class DelayedRefusal:
            def __init__(self, host, port, *, context, timeout):
                self.timeout = timeout
            def connect(self):
                if self.timeout < 2:
                    raise TimeoutError('Still awaiting Windows refusal')
                raise ConnectionRefusedError(10061, 'Synthetic Windows refusal')
            def close(self):
                pass
        with mock.patch.object(startup, 'HTTPSConnection', DelayedRefusal):
            self.assertEqual(startup.probe(mobile, {'bind': '127.0.0.1', 'port': 8443}, None, b'pin'), 'absent')

    def test_genuine_timeout_stays_fail_closed_without_claiming_port_ownership(self):
        connection = mock.Mock()
        connection.connect.side_effect = TimeoutError('Synthetic timeout')
        with mock.patch.object(startup, 'HTTPSConnection', return_value=connection):
            self.assertEqual(startup.probe(mobile, {'bind': '127.0.0.1', 'port': 8443}, None, b'pin'), 'probe_timeout')
        connection.request.assert_not_called()
        connection.close.assert_called_once()

    def test_http_reads_keep_the_short_budget_and_require_the_same_leaf_pin(self):
        connection = mock.Mock()
        connection.sock.getpeercert.return_value = b'wrong-pin'
        with mock.patch.object(startup, 'HTTPSConnection', return_value=connection):
            self.assertEqual(startup.probe(mobile, {'bind': '127.0.0.1', 'port': 8443}, None, b'pin'), 'occupied')
        connection.sock.settimeout.assert_called_once_with(startup.PROBE_TIMEOUT)
        connection.request.assert_not_called()

    @unittest.skipUnless(os.name == 'nt', 'Real Windows closed-port behavior')
    def test_unused_loopback_port_is_absent_with_production_timeouts(self):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as reservation:
            reservation.bind(('127.0.0.1', 0))
            port = reservation.getsockname()[1]
        # This port has no listener. No app, LAN interface or live state is used.
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        self.assertEqual(startup.probe(mobile, {'bind': '127.0.0.1', 'port': port}, context, b'pin'), 'absent')


class LocalTLSReadinessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temp.name)
        raw_key = certificates(cls.root)
        # A mkcert-like CA-issued leaf, not a self-signed leaf: startup must
        # trust this exact leaf without needing/installing the CA on Windows.
        key = serialization.load_pem_private_key(raw_key, password=None)
        ca_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        issuer = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'Synthetic local CA')])
        now = datetime.now(timezone.utc)
        leaf = (x509.CertificateBuilder().subject_name(x509.Name([
                    x509.NameAttribute(NameOID.COMMON_NAME, 'Synthetic gateway')]))
                .issuer_name(issuer).public_key(key.public_key()).serial_number(x509.random_serial_number())
                .not_valid_before(now - timedelta(minutes=1)).not_valid_after(now + timedelta(days=1))
                .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address('127.0.0.1'))]), False)
                .add_extension(x509.BasicConstraints(ca=False, path_length=None), True)
                .sign(ca_key, hashes.SHA256()))
        (cls.root / 'server.pem').write_bytes(leaf.public_bytes(serialization.Encoding.PEM))
        cls.state = dict(enabled=True, bind='127.0.0.1', subnet='127.0.0.0/24', port=8443,
                         generation='a'*64, salt='b'*64, hash='c'*64, credential_type='pin')

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def setUp(self):
        self.store = mobile.StateStore(self.root)
        self.store.write(self.state)
        self.store.write_pin_failures(self.state, 3)
        patch = mock.patch.object(mobile, 'private_ipv4', lambda value: value)
        patch.start()
        self.addCleanup(patch.stop)
        self.server = mobile.MobileServer(('127.0.0.1', 0), self.store, mobile.tls_context(self.store))
        state = self.store.read()
        state['port'] = self.server.server_port
        self.store.write(state)
        self.server.identity = state
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.close_server)

    def close_server(self):
        self.server.shutdown()
        self.thread.join(2)
        self.server.server_close()

    def test_probe_verifies_tls_and_signin_without_pin_attempts_cookies_or_backend(self):
        state = self.store.read()
        context, der = startup.certificate(self.store, state)
        before = self.store.pin_attempt_file(state).read_bytes()
        with mock.patch.object(mobile, 'HTTPConnection', side_effect=AssertionError('No backend calls allowed')):
            self.assertEqual(startup.probe(mobile, state, context, der), 'ready')
        self.assertEqual(before, self.store.pin_attempt_file(state).read_bytes())
        self.assertEqual(self.server.sessions, {})
        self.assertEqual(len(self.server.attempts), 0)
        self.assertTrue(context.check_hostname)
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)

    def test_different_leaf_pin_and_unrelated_https_response_are_not_readiness(self):
        state = self.store.read()
        context, der = startup.certificate(self.store, state)
        self.assertEqual(startup.probe(mobile, state, context, b'not-the-pinned-leaf'), 'occupied')
        with mock.patch.object(mobile.MobileHandler, 'do_GET', lambda handler: handler.reply(200, b'<html>other service</html>', 'text/html')):
            self.assertEqual(startup.probe(mobile, state, context, der), 'occupied')

    def test_disable_and_wrong_host_cannot_be_mistaken_for_a_ready_gateway(self):
        state = self.store.read()
        context, der = startup.certificate(self.store, state)
        self.store.write(dict(state, enabled=False))
        self.assertEqual(startup.probe(mobile, state, context, der), 'occupied')

    def test_certificate_missing_expired_and_ip_mismatch_are_distinguished(self):
        state = self.store.read()
        with mock.patch.object(startup.Path, 'is_file', return_value=False):
            with self.assertRaises(startup.StartupProblem) as error:
                startup.certificate(self.store, state)
            self.assertEqual(error.exception.code, 'certificate_missing')
        with mock.patch.object(startup.time, 'time', return_value=time.time() + 3*86400):
            with self.assertRaises(startup.StartupProblem) as error:
                startup.certificate(self.store, state)
            self.assertEqual(error.exception.code, 'certificate_expired')
        with self.assertRaises(startup.StartupProblem) as error:
            startup.certificate(self.store, dict(state, bind='192.168.1.40'))
        self.assertEqual(error.exception.code, 'certificate_invalid')

    def test_original_listener_prevents_a_second_gateway_on_the_same_address(self):
        with self.assertRaises(OSError):
            mobile.MobileServer(self.server.server_address, self.store, mobile.tls_context(self.store))

    @unittest.skipUnless(os.name == 'nt', 'Windows app Python compatibility')
    def test_leaf_pinning_works_with_python312_without_external_runtime_packages(self):
        python = Path(sys.executable).parents[1] / 'pythoncore-3.12-64' / 'python.exe'
        if not python.is_file():
            self.skipTest('Python 3.12 is not installed alongside the test interpreter')
        code = "import json,sys; from pathlib import Path; import mobile_startup as s, mobile_access as m; state=json.loads(sys.stdin.read()); ctx,der=s.certificate(m.StateStore(Path(sys.argv[1])),state); print(s.probe(m,state,ctx,der))"
        result = subprocess.run([str(python), '-E', '-S', '-c', code, str(self.root)],
            cwd=startup.ROOT, input=json.dumps(self.store.read()), text=True, capture_output=True,
            timeout=5, creationflags=subprocess.CREATE_NO_WINDOW)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), 'ready')


class BackendAndProcessTests(unittest.TestCase):
    @unittest.skipUnless(os.name == 'nt', 'Windows per-user optional setup')
    def test_real_controller_handles_unconfigured_and_disabled_without_site_packages(self):
        with tempfile.TemporaryDirectory() as directory:
            env = dict(startup.child_environment(), LOCALAPPDATA=directory)
            command = [sys.executable, '-E', '-S', str(startup.ROOT / 'mobile_startup.py')]
            def execute():
                result = subprocess.run(command, cwd=startup.ROOT, env=env, capture_output=True,
                    text=True, timeout=5, creationflags=subprocess.CREATE_NO_WINDOW)
                self.assertEqual(result.returncode, 0, result.stderr)
                return json.loads(result.stdout)
            self.assertEqual(execute(), {'code': 'unconfigured'})
            root = Path(directory) / 'BakingMoney' / 'MobileAccess'
            root.mkdir(parents=True)
            store = mobile.StateStore(root)
            store.write(dict(enabled=False, bind='192.168.10.40', subnet='192.168.10.0/24', port=8443))
            before = (root / 'mobile.json').read_bytes()
            self.assertEqual(execute(), {'code': 'disabled'})
            self.assertEqual(before, (root / 'mobile.json').read_bytes())
            self.assertEqual([path.name for path in root.iterdir()], ['mobile.json'])

    def test_backend_probe_is_readonly_nondisclosing_and_does_not_follow_redirects(self):
        FakeBackend.calls = []
        server = ThreadingHTTPServer(('127.0.0.1', 0), FakeBackend)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            self.assertTrue(startup.backend_ready(server.server_port))
            method, path, headers = FakeBackend.calls[-1]
            self.assertEqual(method, 'GET')
            self.assertRegex(path, r'^/api/review-runs/mobile-startup-[0-9a-f]{32}\?summary=1$')
            self.assertEqual(headers['X-BakingMoney-Mobile-Read'], '1')
            self.assertNotIn('Cookie', headers)
            self.assertNotIn('Authorization', headers)
            with mock.patch.object(FakeBackend, 'send_header', autospec=True) as header:
                original = BaseHTTPRequestHandler.send_header
                header.side_effect = lambda handler, key, value: None if key == 'X-BakingMoney-Mobile-Read' else original(handler, key, value)
                self.assertFalse(startup.backend_ready(server.server_port))
        finally:
            server.shutdown(); thread.join(2); server.server_close()

    def test_importing_parent_adapter_does_not_import_app_gateway_or_broker(self):
        code = "import sys,json; import mobile_startup; print(json.dumps([n for n in ('web_server','mobile_access','ib_insync','paper_execution') if n in sys.modules]))"
        result = subprocess.run([sys.executable, '-E', '-S', '-c', code], cwd=startup.ROOT,
            capture_output=True, text=True, timeout=5, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), [])

    @unittest.skipUnless(os.name == 'nt', 'Windows hidden child lifetime')
    def test_hidden_worker_outlives_its_controller_without_an_extra_console(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            marker = root / 'finished.txt'
            # A bounded, harmless worker tests process lifetime; no app/gateway
            # is started and no LAN interface is opened by this process test.
            code = "import sys,time; from pathlib import Path; time.sleep(.5); Path(sys.argv[1]).write_text('done')"
            controller = "import subprocess,sys; subprocess.Popen([sys.executable,'-E','-S','-c',sys.argv[1],sys.argv[2]],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,close_fds=True,creationflags=subprocess.CREATE_NO_WINDOW)"
            result = subprocess.run([sys.executable, '-E', '-S', '-c', controller, code, str(marker)],
                capture_output=True, text=True, timeout=3, creationflags=subprocess.CREATE_NO_WINDOW)
            self.assertEqual(result.returncode, 0, result.stderr)
            deadline = time.monotonic() + 3
            while not marker.exists() and time.monotonic() < deadline:
                time.sleep(.05)
            self.assertEqual(marker.read_text(), 'done')


if __name__ == '__main__':
    unittest.main()
