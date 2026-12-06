"""Real WebView2 startup with gated services and early close. Synthetic homes only.
Runs the production initialization path via account-smoke (CDP is smoke-only).
Remote sync boundary is a local synthetic worker; never scans or logs in online.
"""
import ctypes as C
from ctypes import wintypes as W
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from test_accounts_ui import stage_host, free_port
from test_startup import windows, children, USER
from benchmark_startup import ping
from bridge_accounts import Registry, prepare_page, atomic_json
from diagnostics_ui_interactions_offline import fixture_html
from playwright.sync_api import sync_playwright

OUT = ROOT/'_runs'/'startup'
checks = []


def check(name, value, evidence=None):
    checks.append({'name': name, 'passed': bool(value), 'evidence': evidence})
    print(('PASS ' if value else 'FAIL ')+name, flush=True)
    assert value, evidence


def wait(test, timeout=25):
    end = time.monotonic()+timeout
    while time.monotonic() < end:
        result = test()
        if result: return result
        time.sleep(.05)
    raise TimeoutError('isolated startup condition not reached')


def close(process):
    for hwnd in windows(process.pid): USER.PostMessageW(W.HWND(hwnd), 0x0010, 0, 0)
    return process.wait(timeout=15)


def alive(pid):
    kernel = C.windll.kernel32
    kernel.OpenProcess.argtypes = [W.DWORD, W.BOOL, W.DWORD]
    kernel.OpenProcess.restype = W.HANDLE
    kernel.GetExitCodeProcess.argtypes = [W.HANDLE, C.POINTER(W.DWORD)]
    kernel.CloseHandle.argtypes = [W.HANDLE]
    handle = kernel.OpenProcess(0x1000, False, pid)
    if not handle: return False
    try:
        code = W.DWORD()
        return bool(kernel.GetExitCodeProcess(handle, C.byref(code))) and code.value == 259
    finally:
        kernel.CloseHandle(handle)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    for mode in ('slow-services', 'close-services', 'close-prepare'):
        process = None
        with tempfile.TemporaryDirectory(prefix='Bridge-parallel-start-') as tmp:
            home = Path(tmp)
            stage_host(home)
            registry = Registry(home)
            (home/'.browser-profile').mkdir()
            registry.register('legacy', {'uid': 'synthetic', 'sec_uid': 'sec_synthetic', 'legacy_profile_verified': True})
            port, debug = free_port(), free_port()
            with patch.dict(os.environ, {'BRIDGE_MANAGER_PORT': str(port)}):
                page_path = prepare_page(registry)
            page_path.write_text(fixture_html(10).replace(
                '<script>window.BRIDGE_AUTH="synthetic-offline";</script>',
                '<script src="bridge-auth.js"></script>').replace('offline-fixture','2026-01-01 00:00'), 'utf-8')
            # Child service waits on an explicit gate; test timing does not rely on sleep races.
            server = home/'bridge_account_server.py'
            original = server.read_text('utf-8')
            server.write_text("from pathlib import Path\nimport time, os\n"
                "Path(__file__).with_name('service-started').write_text(str(os.getpid()))\n"
                "while not Path(__file__).with_name('service-release').exists(): time.sleep(.05)\n"+original, 'utf-8')
            # No online update: real manager launches this worker with the selected scope.
            (home/'bridge_account_worker.py').write_text(
                "import os,json\nfrom pathlib import Path\n"
                "Path(os.environ['BRIDGE_HOME'],'sync-observed.json').write_text(json.dumps({'account':os.environ['BRIDGE_ACCOUNT_ID']}))\n", 'utf-8')
            if mode == 'close-prepare':
                script = home/'bridge_accounts.py'
                text = script.read_text('utf-8')
                guard = "if __name__ == '__main__':"
                assert text.count(guard) == 1
                # Prove setup's descendants are terminated too, not only its launcher.
                text = text.replace(guard, guard+"\n    import subprocess\n    child=subprocess.Popen([sys.executable,'-c','import time;time.sleep(120)'])\n    (ROOT/'prepare-started.json').write_text(json.dumps([os.getpid(),child.pid]))\n    time.sleep(120)")
                script.write_text(text, 'utf-8')
            env = dict(os.environ, BRIDGE_MANAGER_PORT=str(port), TEMP=str(home/'temp'), TMP=str(home/'temp'), PYTHONUTF8='1')
            try:
                with sync_playwright() as pw:
                    process = subprocess.Popen([str(home/'Bridge.exe'), '--smoke-test','--smoke-hold','--account-test','--debug-port='+str(debug)], cwd=home, env=env)
                    if mode == 'close-prepare':
                        marker = home/'prepare-started.json'
                        wait(marker.exists)
                        pids = json.loads(marker.read_text())
                        start = time.monotonic()
                        close(process)
                        check('close during mandatory preparation is bounded',time.monotonic()-start < 8)
                        check('preparation process and descendant are both gone',not any(alive(pid) for pid in pids))
                        check('preparation cancellation never launched account service',not (home/'service-started').exists())
                        continue
                    wait((home/'service-started').exists)
                    service_pid = int((home/'service-started').read_text())
                    wait(lambda: any(any('Chrome_RenderWidgetHostHWND' in c['class'] and c['visible'] for c in children(hwnd)) and any('STATIC' in c['class'] and not c['visible'] for c in children(hwnd)) for hwnd in windows(process.pid)))
                    check('real WebView visible while services gated: '+mode, not ping(port))
                    if mode == 'close-services':
                        start = time.monotonic()
                        close(process)
                        check('early close cancels background service initialization',time.monotonic()-start < 8)
                        check('early close removes owned account service',not alive(service_pid) and not ping(port))
                        continue
                    browser = pw.chromium.connect_over_cdp(f'http://127.0.0.1:{debug}')
                    page = browser.contexts[0].pages[0]
                    errors = []
                    page.on('pageerror', lambda e: errors.append(str(e)))
                    # Block all remote playback: this test verifies readiness and routing only.
                    remote = []
                    def route(request):
                        if request.request.url.startswith(('http://127.0.0.1:', 'file:')):
                            request.continue_()
                        else:
                            remote.append(True)
                            request.abort()
                    page.route('**/*', route)
                    page.wait_for_selector('#grid .card')
                    page.locator('#searchBtn').click()
                    page.locator('#search').fill('fixture')
                    check('search accepts input before services are ready',page.locator('#search').input_value()=='fixture' and not ping(port))
                    page.locator('#search').fill('')
                    page.evaluate("openPlay(DATA.fav[0].aweme_id)")
                    page.wait_for_function("document.querySelector('#play').textContent.includes('后台准备')")
                    check('early playback waits rather than falling back to remote iframe',page.locator('#play iframe').count()==0)
                    page.evaluate('closePlay()')
                    page.locator('#setopen').click()
                    page.locator('[data-pane="accounts"].snavitem').click()
                    check('account panel usable before controller is listening',page.locator('#account-panel').is_visible())
                    page.evaluate('updBtn.click()')
                    page.wait_for_function("!document.getElementById('account-guide').hidden")
                    check('early update queued without starting worker',not (home/'sync-observed.json').exists() and not ping(port))
                    (home/'service-release').write_text('release')
                    page.wait_for_function("document.getElementById('account-status').textContent.includes('同步完成')",timeout=25000)
                    observed = json.loads((home/'sync-observed.json').read_text())
                    check('queued update executes for the displayed account after ready',observed == {'account':'legacy'})
                    page.wait_for_timeout(500)
                    check('cancelled early playback never resumes after services ready',page.evaluate('playId') is None and page.locator('#play iframe').count()==0)
                    page.evaluate("window.__readyAgain=false;bridgeServicesReady().then(()=>window.__readyAgain=true)")
                    page.wait_for_function('window.__readyAgain')
                    check('readiness promise settles and no unhandled page errors',not errors, errors)
                    page.screenshot(path=str(OUT/'slow-services-native.png'))
                    wait((home/'desktop/smoke-result.json').exists)
                    close(process)
                    check('normal close cleans owned manager after parallel startup',not alive(service_pid) and not ping(port))
            finally:
                if process and process.poll() is None:
                    subprocess.run(['taskkill','/PID',str(process.pid),'/T','/F'],capture_output=True)
                    process.wait(timeout=10)
    return 0


if __name__ == '__main__':
    try:
        result = main()
    finally:
        OUT.mkdir(parents=True,exist_ok=True)
        (OUT/'parallel-report.json').write_text(json.dumps(checks,ensure_ascii=False,indent=2),'utf-8')
    raise SystemExit(result)
