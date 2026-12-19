"""Exercise the assembled extensions in an isolated native Windows host.

All account and media API traffic is blocked or fulfilled with synthetic data.
No production profile, ledger or real account is used.
"""
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import time
import unittest
from urllib.request import urlopen
import sys

if '--native' in sys.argv:
    sys.argv.remove('--native')
    os.environ['BRIDGE_ITERATION_NATIVE'] = '1'

ROOT = Path(__file__).resolve().parent
OUT = ROOT / '_runs' / 'iteration-20261123'


class IterationAssemblyTests(unittest.TestCase):
    def test_asset_loader_contains_installed_modules_in_order(self):
        from bridge_frontend import load_assets, load_template
        assets = load_assets()
        self.assertIn('bridgeOperations', assets['JS'])
        self.assertIn('#grid', assets['CSS'])
        self.assertNotIn('library-tools', assets['CSS'])
        self.assertNotIn('library-tools', assets['JS'])
        self.assertIn('bridgeOperations', load_template())
        self.assertLess(assets['JS'].index('const DATA ='), assets['JS'].index('bridgeOperations'))

    def test_structured_progress_preserves_png_and_full_count(self):
        from unittest.mock import patch
        import bridge_progress
        with tempfile.TemporaryDirectory(dir=OUT if OUT.exists() else ROOT) as temporary:
            data = Path(temporary)
            with patch.object(bridge_progress, 'DATA', data), patch.object(bridge_progress, 'PROGRESS', data / 'progress.png'):
                bridge_progress.set_stage(3, 54000)
                value = json.loads((data / 'progress.json').read_text('utf-8'))
                self.assertEqual(value['stage'], 3)
                self.assertEqual(value['count'], 54000)
                self.assertEqual(value['state'], 'running')
                self.assertTrue((data / 'progress.png').read_bytes().startswith(b'\x89PNG'))
                self.assertFalse(list(data.glob('.progress-*.tmp')))
                bridge_progress.clear()
                self.assertEqual(json.loads((data / 'progress.json').read_text('utf-8'))['state'], 'complete')

    def test_progress_restarts_elapsed_after_failed_round_and_is_account_scoped(self):
        from unittest.mock import patch
        import time
        import bridge_progress
        with tempfile.TemporaryDirectory(dir=OUT if OUT.exists() else ROOT) as temporary:
            data = Path(temporary)
            with patch.object(bridge_progress, 'DATA', data), patch.object(bridge_progress, 'PROGRESS', data / 'progress.png'):
                old = time.time() - 1200
                (data / 'progress.json').write_text(json.dumps({
                    'stage': 5, 'state': 'failed', 'started_at': old,
                    'updated_at': old + 1000}), encoding='utf-8')
                bridge_progress.set_stage(1, 0, data=data, account='account-a')
                value = json.loads((data / 'progress.json').read_text('utf-8'))
                self.assertEqual(value['account'], 'account-a')
                self.assertEqual(value['state'], 'running')
                self.assertLess(value['updated_at'] - value['started_at'], 2)
                bridge_progress.set_stage(5, 0, data=data, account='account-a')
                before = json.loads((data / 'progress.json').read_text('utf-8'))['started_at']
                bridge_progress.set_stage(1, 0, data=data, account='account-b')
                after = json.loads((data / 'progress.json').read_text('utf-8'))
                self.assertEqual(after['account'], 'account-b')
                self.assertGreater(after['started_at'], before)

    @unittest.skipUnless(os.environ.get('BRIDGE_ITERATION_NATIVE') == '1', 'explicit native tier')
    def test_native_host_extensions_interact_without_production_data(self):
        from playwright.sync_api import sync_playwright, expect
        from test_accounts_ui import stage_host
        from test_frontend_optimizations import fixture_html
        OUT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='native-', dir=OUT) as temporary:
            home = Path(temporary)
            stage_host(home)
            candidate = ROOT / 'Bridge.iteration.exe'
            if candidate.exists():
                shutil.copy2(candidate, home / 'Bridge.exe')
                shutil.copy2(str(candidate) + '.config', home / 'Bridge.exe.config')
            data = home / 'douyin_data'
            data.mkdir(exist_ok=True)
            html = fixture_html()
            extensions = '\n'.join((ROOT / 'assets' / 'frontend' / name).read_text('utf-8')
                                   for name in ('playback-tools.js', 'operations-tools.js')
                                   if (ROOT / 'assets' / 'frontend' / name).exists())
            html = html.replace('</body>', '<script>' + extensions + '</script></body>')
            (data / 'Bridge.html').write_text(html, 'utf-8')
            with socket.socket() as sock:
                sock.bind(('127.0.0.1', 0))
                port = sock.getsockname()[1]
            env = dict(os.environ, TEMP=str(home / 'temp'), TMP=str(home / 'temp'))
            process = subprocess.Popen([str(home / 'Bridge.exe'), '--smoke-test', '--smoke-hold',
                                        '--debug-port=' + str(port)], cwd=home, env=env)
            errors, writes, checks = [], [], []
            native_result = {}
            def record(name, condition):
                checks.append({'name': name, 'passed': bool(condition)})
                self.assertTrue(condition, name)
            try:
                deadline = time.monotonic() + 45
                while True:
                    try:
                        with urlopen('http://127.0.0.1:%d/json/version' % port, timeout=1):
                            break
                    except Exception:
                        self.assertIsNone(process.poll(), 'native host exited')
                        self.assertLess(time.monotonic(), deadline)
                        time.sleep(.2)
                with sync_playwright() as pw:
                    browser = pw.chromium.connect_over_cdp('http://127.0.0.1:%d' % port)
                    context = browser.contexts[0]
                    while not context.pages:
                        self.assertLess(time.monotonic(), deadline)
                        time.sleep(.1)
                    page = context.pages[0]
                    page.on('pageerror', lambda error: errors.append(str(error)))
                    def route(request):
                        url = request.request.url
                        if url.startswith('file:'):
                            request.continue_()
                        elif url.startswith('http://127.0.0.1:') and url.split('?')[0].endswith('/ping'):
                            request.continue_()
                        elif '/library/' in url or '/maintenance/' in url or '/playback/' in url:
                            if request.request.method == 'POST':
                                writes.append(url.split('?')[0])
                            request.abort()
                        else:
                            request.abort()
                    context.route('**/*', route)
                    page.wait_for_url('**/Bridge.html', timeout=30000)
                    page.wait_for_selector('#grid')
                    page.wait_for_function('window.__bridgeSmokeResult != null', timeout=30000)
                    native_result = page.evaluate('window.__bridgeSmokeResult')
                    record('native startup smoke reports no page errors', not native_result.get('errors'))
                    if not page.locator('#search').is_visible():
                        page.locator('#searchBtn').click()
                    page.locator('#search').fill('中文')
                    expect(page.locator('#grid .card').first).to_be_visible()
                    record('native search renders cards', page.locator('#grid .card').count() > 0)
                    record('search leaves playback closed', not page.locator('#play').evaluate("e => e.classList.contains('on')"))
                    page.locator('#search').fill('')
                    page.screenshot(path=str(OUT / 'native-frontend.png'), full_page=False)
                    for width, height in [(1000, 760), (1280, 900)]:
                        page.set_viewport_size({'width': width, 'height': height})
                        record('no horizontal overflow %d' % width, page.evaluate('document.documentElement.scrollWidth <= innerWidth + 2'))
                    record('no page errors after interactions', errors == [])
                    record('no account mutation during smoke', writes == [])
                    page.evaluate('window.chrome.webview.postMessage({bridgeWindow:"close"})')
                    process.wait(timeout=20)
                    browser.close()
            finally:
                if process.poll() is None:
                    try:
                        page.evaluate('window.chrome.webview.postMessage({bridgeWindow:"close"})')
                        process.wait(timeout=15)
                    except Exception:
                        subprocess.run(['taskkill.exe', '/PID', str(process.pid), '/T', '/F'], capture_output=True)
                        process.wait(timeout=15)
                if 'browser' in locals():
                    try:
                        browser.close()
                    except Exception:
                        pass
                (OUT / 'native-integration.json').write_text(json.dumps({
                    'synthetic_only': True, 'checks': checks, 'errors': errors,
                    'native_smoke': native_result,
                    'extension_write_requests': writes, 'exit_code': process.returncode
                }, ensure_ascii=False, indent=2), 'utf-8')


if __name__ == '__main__':
    unittest.main()
