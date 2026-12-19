"""Windows installer regression. Everything writable lives in TemporaryDirectory."""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent
SDK = Path(os.environ.get('LOCALBOX_TEST_WEBVIEW2_PACKAGE',
                          ROOT / 'desktop/packages/webview2.1.0.3912.50.zip'))


def snapshot(root):
    return {path.relative_to(root): hashlib.sha256(path.read_bytes()).digest() if path.is_file() else None
            for path in root.rglob('*')}


def protocol():
    import winreg

    values = []
    key_path = r'Software\Classes\tiktokbridge'
    for subkey, value in [('', 'URL Protocol'), (r'\shell\open\command', '')]:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path + subkey) as key:
                values.append(winreg.QueryValueEx(key, value))
        except FileNotFoundError:
            values.append(None)
    return values


@unittest.skipUnless(os.name == 'nt', 'Windows installer')
class InstallTests(unittest.TestCase):
    def setUp(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory(prefix='localbox-install-')))
        self.root = tmp / "迁移 后 [v1] & user's library"
        self.cwd = tmp / 'outside release'
        self.root.mkdir()
        self.cwd.mkdir()
        for name in ('install.ps1', 'install.cmd', 'LocalBox.exe', 'LocalBox.exe.config',
                     'requirements.txt', 'update.ps1', 'update-launcher.vbs'):
            shutil.copy2(ROOT / name, self.root / name)
        for path in ROOT.glob('*.py'):
            if not path.name.startswith('test_'):
                shutil.copy2(path, self.root / path.name)
        for name in ('assets/frontend', 'douyin_signer'):
            shutil.copytree(ROOT / name, self.root / name, ignore=shutil.ignore_patterns('__pycache__'))
        for name in ('douyin_data/favorites.json', '.browser-profile/session', '.bridge-accounts.json',
                     'accounts/fake/douyin_data/Bridge.html', 'desktop/profile/Preferences'):
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b'synthetic sentinel, intentionally not valid JSON')
        self.protocol_before = protocol()
        self.data_before = {name: snapshot(self.root / name) for name in
                            ('douyin_data', '.browser-profile', 'accounts', 'desktop/profile')}
        self.account_before = (self.root / '.bridge-accounts.json').read_bytes()

    def tearDown(self):
        self.assertEqual(protocol(), self.protocol_before)
        for name, before in self.data_before.items():
            self.assertEqual(snapshot(self.root / name), before, name)
        self.assertEqual((self.root / '.bridge-accounts.json').read_bytes(), self.account_before)

    def install(self, *args, code, cmd=False):
        if cmd:
            command = f'cmd.exe /d /s /c ""{self.root / "install.cmd"}" -Check"'
        else:
            command = ['powershell.exe', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File',
                       str(self.root / 'install.ps1'), *map(str, args)]
        result = subprocess.run(command, cwd=self.cwd, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, timeout=180)
        self.assertEqual(result.returncode, code, result.stdout.decode(errors='replace'))
        return result.stdout

    def test_check_reports_missing_setup_without_writing(self):
        before = snapshot(self.root)
        report = self.install(code=1, cmd=True)
        self.assertIn(b'desktop\\runtime', report)
        self.assertIn(b'venv', report)
        self.assertEqual(snapshot(self.root), before)
        self.assertEqual(list(self.cwd.iterdir()), [])

    def test_missing_host_stops_install_before_local_writes(self):
        (self.root / 'LocalBox.exe').rename(self.root / 'Bridge.exe')
        before = snapshot(self.root)
        report = self.install(code=1)
        self.assertIn(b'LocalBox.exe', report)
        self.assertEqual(snapshot(self.root), before)

    def test_rejects_modified_sdk_without_publishing_dlls(self):
        package = self.cwd / 'bad.nupkg'
        package.write_bytes(b'bad SDK')
        before = snapshot(self.root)
        report = self.install('-WebView2Package', package, code=1)
        self.assertIn(b'bad.nupkg', report)
        self.assertEqual(snapshot(self.root), before)

    @unittest.skipUnless(SDK.is_file(), 'provide a cached SDK with LOCALBOX_TEST_WEBVIEW2_PACKAGE')
    def test_sdk_repair_and_invalid_venv_guidance(self):
        runtime = self.root / 'desktop/runtime'
        runtime.mkdir()
        (runtime / 'WebView2Loader.dll').touch()
        (self.root / 'venv').mkdir()
        (self.root / 'venv/keep.txt').write_bytes(b'old venv')
        report = self.install('-WebView2Package', SDK, code=1)
        self.assertIn(b'venv.old', report)
        self.assertEqual(len(list(runtime.glob('*.dll'))), 3)
        self.assertTrue(all(p.stat().st_size > 0 for p in runtime.iterdir()))
        self.assertEqual((self.root / 'venv/keep.txt').read_bytes(), b'old venv')
        before = snapshot(self.root)
        self.install(code=1, cmd=True)
        self.assertEqual(snapshot(self.root), before)

    @unittest.skipUnless(os.environ.get('LOCALBOX_TEST_ONLINE') == '1', 'requires PyPI network')
    def test_clean_install_read_only_check_and_repeat(self):
        package = ('-WebView2Package', SDK) if SDK.is_file() else ()
        self.install(*package, code=0)
        self.assertTrue((self.root / 'venv/Scripts/pythonw.exe').is_file())
        self.assertEqual(len(list((self.root / 'desktop/runtime').glob('*.dll'))), 3)
        before = snapshot(self.root)
        self.install(code=0, cmd=True)
        self.install(code=0)
        self.assertEqual(snapshot(self.root), before)


if __name__ == '__main__':
    unittest.main()
