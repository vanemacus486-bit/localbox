"""Isolated native-host startup measurements; never opens the user's library.
Before changing startup: python desktop/benchmark_startup.py --label before --runs 3
After rebuilding: same command with --label after and --exe Bridge.next.exe if needed.
Process launch -> visible native WebView with hidden startup label is first_visible_ms.
Interactive includes real DOM search input; services are reported independently.
"""
import argparse
import ctypes as C
from ctypes import wintypes as W
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from urllib.request import build_opener, ProxyHandler

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from test_accounts_ui import stage_host, free_port
from diagnostics_ui_interactions_offline import fixture_html
from bridge_accounts import Registry, prepare_page
from unittest.mock import patch
from playwright.sync_api import sync_playwright
from test_startup import windows, children, USER

HTTP = build_opener(ProxyHandler({}))


def ping(port):
    try:
        with HTTP.open(f'http://127.0.0.1:{port}/ping', timeout=.15) as response:
            return json.load(response).get('ok') is True
    except OSError:
        return False


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--label', required=True)
    parser.add_argument('--runs', type=int, default=3)
    parser.add_argument('--exe', default='Bridge.exe')
    parser.add_argument('--rows', type=int, default=54000)
    parser.add_argument('--uncached-prepare', action='store_true', help='Reproduce original unconditional refresh in staged backend')
    args = parser.parse_args()
    results = []
    out = ROOT/'_runs'/'startup'
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='Bridge-startup-benchmark-') as tmp:
        home = Path(tmp)
        stage_host(home)
        if args.uncached_prepare:
            backend = home/'bridge_accounts.py'
            text = backend.read_text('utf-8')
            old = '    _refresh_prepared_page(page, registry, aid, account)'
            assert text.count(old) == 1
            backend.write_text(text.replace(old, '    from refresh_bridge_page import refresh\n    refresh(page, write=True)'), 'utf-8')
        shutil.copy2(ROOT/args.exe, home/'Bridge.exe')
        shutil.copy2(ROOT/(args.exe+'.config'), home/'Bridge.exe.config')
        manager_port = free_port()
        with patch.dict(os.environ, {'BRIDGE_MANAGER_PORT': str(manager_port)}):
            page_path = prepare_page(Registry(home))
        # Same deterministic sample for both binaries; credential reference stays native.
        sample = fixture_html(args.rows).replace('<script>window.BRIDGE_AUTH="synthetic-offline";</script>',
                '<script src="bridge-auth.js"></script>').replace('offline-fixture', '2026-01-01 00:00')
        page_path.write_text(sample, encoding='utf-8')
        # Prime only disk preparation, not WebView profile or services. Both sides use this.
        with patch.dict(os.environ, {'BRIDGE_MANAGER_PORT': str(manager_port)}):
            prepare_page(Registry(home))
        for run in range(args.runs):
            (home/'desktop/smoke-result.json').unlink(missing_ok=True)
            debug = free_port()
            env = dict(os.environ, BRIDGE_MANAGER_PORT=str(manager_port), TEMP=str(home/'temp'), TMP=str(home/'temp'), PYTHONUTF8='1')
            process = None
            browser = None
            record = {'run': run+1, 'page_bytes': page_path.stat().st_size, 'synthetic_like_rows': args.rows}
            try:
                with sync_playwright() as pw:
                    start = time.monotonic()
                    process = subprocess.Popen([str(home/'Bridge.exe'), '--smoke-test', '--smoke-hold', '--account-test', '--debug-port='+str(debug)], cwd=home, env=env)
                    visible = services = None
                    deadline = start+70
                    while visible is None or services is None:
                        assert process.poll() is None, 'native host exited during measurement'
                        assert time.monotonic() < deadline, 'native startup exceeded 70 seconds'
                        now = time.monotonic()
                        owned = windows(process.pid)
                        if visible is None and owned:
                            elements = children(owned[0])
                            if any('Chrome_RenderWidgetHostHWND' in x['class'] and x['visible'] for x in elements) and any('STATIC' in x['class'] and not x['visible'] for x in elements):
                                visible = now
                                record['first_visible_ms'] = round((now-start)*1000, 1)
                                # Connect only after visibility to avoid CDP affecting the first screen.
                                browser = pw.chromium.connect_over_cdp(f'http://127.0.0.1:{debug}')
                                page = browser.contexts[0].pages[0]
                                page.wait_for_selector('#grid .card')
                                if page.locator('#account-guide').is_visible():
                                    page.locator('#account-guide-later').click()
                                page.locator('#searchBtn').click()
                                field = page.locator('#search')
                                field.fill('fixture searchable')
                                assert field.input_value() == 'fixture searchable'
                                record['interactive_ms'] = round((time.monotonic()-start)*1000, 1)
                                page.screenshot(path=str(out/(args.label+'-native.png')))
                        if services is None and ping(manager_port) and ping(9021):
                            services = now
                            record['services_ready_ms'] = round((now-start)*1000, 1)
                        time.sleep(.025)
                    # Account smoke records asynchronously after navigation. Do not
                    # interrupt its sample and misclassify a clean native close.
                    report = home/'desktop/smoke-result.json'
                    while not report.exists():
                        assert process.poll() is None and time.monotonic() < deadline
                        time.sleep(.05)
                    assert json.loads(report.read_text('utf-8'))['ok'], 'native smoke failed'
                    # Exact test host only; no user window receives this message.
                    for hwnd in windows(process.pid):
                        USER.PostMessageW(W.HWND(hwnd), 0x0010, 0, 0)
                    assert process.wait(timeout=20) == 0
                    record['closed_cleanly'] = True
                    record['manager_released'] = not ping(manager_port)
                    assert record['manager_released']
            finally:
                report = home/'desktop/smoke-result.json'
                if report.exists():
                    native = json.loads(report.read_text('utf-8'))
                    record['native_ok'] = native.get('ok')
                    record['native_errors'] = native.get('errors')
                if process and process.poll() is None:
                    subprocess.run(['taskkill', '/PID', str(process.pid), '/T', '/F'], capture_output=True)
                    process.wait(timeout=10)
                results.append(record)
                (out/(args.label+'.json')).write_text(json.dumps({'definition': __doc__, 'exe': args.exe, 'runs': results}, ensure_ascii=False, indent=2), encoding='utf-8')
            print(json.dumps(record), flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
