"""Real Windows venv redirector, with firewall commands mocked in PowerShell."""
import json
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import venv

ROOT = Path(__file__).resolve().parent
PROBE = ROOT / 'tools' / 'mobile_runtime_image.py'


@unittest.skipUnless(os.name == 'nt', 'Windows package identity API')
class PackageIdentityTests(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location('mobile_runtime_probe_test', PROBE)
        self.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.module)

    def identity(self, status, length=0):
        def result(pointer, buffer):
            self.assertIsNone(buffer)
            self.module.ctypes.cast(pointer, self.module.ctypes.POINTER(
                self.module.wintypes.UINT)).contents.value = length
            return status
        with mock.patch.object(self.module.ctypes, 'WinDLL') as dll:
            dll.return_value.GetCurrentPackageFamilyName.side_effect = result
            return self.module.runtime_is_packaged()

    def test_explicit_no_package_is_the_only_unpacked_success(self):
        self.assertIs(self.identity(15700), False)

    def test_package_identity_is_reported_without_reading_package_data(self):
        self.assertIs(self.identity(122, 64), True)

    def test_api_errors_do_not_become_unpackaged(self):
        for status, length in ((5, 0), (122, 0), (0, 0)):
            with self.subTest(status=status, length=length), self.assertRaises(OSError):
                self.identity(status, length)

    def appcontainer(self, flag=0, size=4, open_ok=True, query_ok=True):
        kernel, advapi = mock.Mock(), mock.Mock()
        kernel.GetCurrentProcess.return_value = -1
        kernel.CloseHandle.return_value = True
        def opened(process, access, pointer):
            self.assertEqual(access, 8)  # TOKEN_QUERY only
            if open_ok:
                self.module.ctypes.cast(pointer, self.module.ctypes.POINTER(
                    self.module.wintypes.HANDLE)).contents.value = 1234
            return open_ok
        def queried(token, kind, output, capacity, required):
            self.assertEqual(token.value, 1234)
            self.assertEqual(kind, 29)  # TokenIsAppContainer
            self.assertEqual(capacity, self.module.ctypes.sizeof(self.module.wintypes.DWORD))
            self.module.ctypes.cast(output, self.module.ctypes.POINTER(
                self.module.wintypes.DWORD)).contents.value = flag
            self.module.ctypes.cast(required, self.module.ctypes.POINTER(
                self.module.wintypes.DWORD)).contents.value = size
            return query_ok
        advapi.OpenProcessToken.side_effect = opened
        advapi.GetTokenInformation.side_effect = queried
        with mock.patch.object(self.module.ctypes, 'WinDLL', side_effect=lambda name, **_: kernel if name == 'kernel32' else advapi):
            try:
                return self.module.runtime_is_appcontainer()
            finally:
                if open_ok:
                    kernel.CloseHandle.assert_called_once()
                else:
                    advapi.GetTokenInformation.assert_not_called()
                    kernel.CloseHandle.assert_not_called()

    def test_no_package_identity_can_still_have_appcontainer_token(self):
        self.assertIs(self.identity(15700), False)
        self.assertIs(self.appcontainer(flag=1), True)

    def test_plain_primary_token_is_explicitly_non_appcontainer(self):
        self.assertIs(self.appcontainer(flag=0), False)

    def test_appcontainer_query_errors_and_malformed_results_fail_closed(self):
        for values in ({'query_ok': False}, {'size': 0}, {'size': 8}, {'flag': 2}):
            with self.subTest(values=values), self.assertRaises(OSError):
                self.appcontainer(**values)

    def test_token_open_failure_does_not_report_non_appcontainer(self):
        with self.assertRaises(OSError):
            self.appcontainer(open_ok=False)


@unittest.skipUnless(os.name == 'nt', 'Windows process image and firewall setup')
class WindowsRuntimeImageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.environment = Path(cls.temp.name) / 'isolated-venv'
        venv.EnvBuilder(with_pip=False).create(cls.environment)
        cls.launcher = cls.environment / 'Scripts' / 'python.exe'

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def probe(self, executable):
        result = subprocess.run([str(executable), '-I', '-S', str(PROBE)], capture_output=True,
                                text=True, timeout=20, creationflags=subprocess.CREATE_NO_WINDOW)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_venv_probe_reports_real_image_instead_of_sys_executable(self):
        regular = self.probe(sys.executable)
        redirected = self.probe(self.launcher)
        self.assertEqual(os.path.normcase(redirected['launcher']), os.path.normcase(str(self.launcher)))
        self.assertEqual(os.path.normcase(redirected['image']), os.path.normcase(regular['image']))
        self.assertNotEqual(os.path.normcase(redirected['image']), os.path.normcase(str(self.launcher)))
        self.assertIsInstance(redirected['packaged'], bool)
        self.assertEqual(redirected['packaged'], regular['packaged'])
        self.assertIsInstance(redirected['appcontainer'], bool)
        self.assertEqual(redirected['appcontainer'], regular['appcontainer'])

    def test_firewall_filters_and_conflict_audit_use_actual_venv_process_image(self):
        # All NetSecurity and network-profile cmdlets are mocked by this script.
        shell = shutil.which('pwsh') or shutil.which('powershell.exe')
        self.assertIsNotNone(shell, 'PowerShell is required for the Windows setup test')
        result = subprocess.run([shell, '-NoProfile', '-NonInteractive', '-File',
                                 str(ROOT / 'tools' / 'test_mobile_firewall.ps1'),
                                 '-PythonPath', str(self.launcher)], capture_output=True,
                                text=True, timeout=30, creationflags=subprocess.CREATE_NO_WINDOW)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('PASS: actual runtime image, interpreter rule conflict rejection', result.stdout)
        self.assertIn('PASS: package-scoped false positives', result.stdout)
        self.assertIn('PASS: unpackaged AppContainer', result.stdout)
        self.assertIn('PASS: Windows 11 empty-Package/PFN fixture', result.stdout)

    def test_windows_powershell_51_package_rule_regressions(self):
        shell = shutil.which('powershell.exe')
        self.assertIsNotNone(shell, 'Windows PowerShell 5.1 is required')
        # RemoteSigned affects only this disposable test process, and cannot
        # override Group Policy. NetSecurity operations remain mocked.
        result = subprocess.run([shell, '-NoProfile', '-NonInteractive',
                                 '-ExecutionPolicy', 'RemoteSigned', '-File',
                                 str(ROOT / 'tools' / 'test_mobile_firewall.ps1'),
                                 '-PythonPath', str(self.launcher)], capture_output=True,
                                text=True, timeout=30, creationflags=subprocess.CREATE_NO_WINDOW)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('PASS: package-scoped false positives', result.stdout)
        self.assertIn('PASS: unpackaged AppContainer', result.stdout)
        self.assertIn('PASS: Windows 11 empty-Package/PFN fixture', result.stdout)


if __name__ == '__main__':
    unittest.main()
