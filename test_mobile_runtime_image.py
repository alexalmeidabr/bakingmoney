"""Real Windows venv redirector, with firewall commands mocked in PowerShell."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import venv

ROOT = Path(__file__).resolve().parent
PROBE = ROOT / 'tools' / 'mobile_runtime_image.py'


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


if __name__ == '__main__':
    unittest.main()
