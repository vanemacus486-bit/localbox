"""Normal (non-smoke) cold startup regression; all account/profile files are temporary.
No account controller is prestarted. The compiled C# host must create it itself.
"""
import ctypes as C
from ctypes import wintypes as W
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
from urllib.request import build_opener, ProxyHandler

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from test_accounts_ui import stage_host

OUT = ROOT / '_runs' / 'desktop'
USER = C.windll.user32
USER.SetProcessDPIAware()
USER.GetWindowThreadProcessId.argtypes = [W.HWND, C.POINTER(W.DWORD)]
USER.GetClassNameW.argtypes = [W.HWND, W.LPWSTR, C.c_int]
USER.GetWindowTextW.argtypes = [W.HWND, W.LPWSTR, C.c_int]
USER.IsWindowVisible.argtypes = [W.HWND]
USER.PostMessageW.argtypes = [W.HWND, W.UINT, W.WPARAM, W.LPARAM]
CALLBACK = C.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
HTTP = build_opener(ProxyHandler({}))
checks = []


def check(name, passed, evidence=None):
    checks.append({'name': name, 'passed': bool(passed), 'evidence': evidence})
    print(('PASS ' if passed else 'FAIL ') + name, flush=True)
    assert passed, evidence


def windows(pid):
    found = []
    def visit(hwnd, _):
        owner = W.DWORD()
        USER.GetWindowThreadProcessId(hwnd, C.byref(owner))
        if owner.value == pid and USER.IsWindowVisible(hwnd):
            found.append(int(hwnd))
        return True
    USER.EnumWindows(CALLBACK(visit), 0)
    return found


def children(hwnd):
    found = []
    def visit(child, _):
        cl = C.create_unicode_buffer(200)
        txt = C.create_unicode_buffer(300)
        USER.GetClassNameW(child, cl, 200)
        USER.GetWindowTextW(child, txt, 300)
        found.append({'class': cl.value, 'text': txt.value,
                      'visible': bool(USER.IsWindowVisible(child))})
        return True
    USER.EnumChildWindows(W.HWND(hwnd), CALLBACK(visit), 0)
    return found


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    for cancel_early in (False, True):
        process = None
        with tempfile.TemporaryDirectory(prefix='Bridge-normal-start-') as tmp:
            home = Path(tmp)
            stage_host(home)
            with socket.socket() as sock:
                sock.bind(('127.0.0.1', 0))
                port = sock.getsockname()[1]
            env = dict(os.environ, BRIDGE_MANAGER_PORT=str(port), TEMP=str(home/'temp'), TMP=str(home/'temp'), PYTHONUTF8='1')
            try:
                # No --smoke-test: takes the actual production initialization branch.
                process = subprocess.Popen([str(home/'Bridge.exe')], cwd=home, env=env)
                deadline = time.monotonic() + 50
                hwnd = None
                loading_seen = False
                while time.monotonic() < deadline:
                    assert process.poll() is None, 'normal host exited before loading'
                    owned = windows(process.pid)
                    if owned:
                        hwnd = owned[0]
                        elements = children(hwnd)
                        loading_seen = loading_seen or any('STATIC' in el['class'] and el['visible'] and el['text'] for el in elements)
                        if cancel_early and loading_seen:
                            break
                        rendered = any('Chrome_RenderWidgetHostHWND' in el['class'] and el['visible'] for el in elements)
                        loading_hidden = any('STATIC' in el['class'] and not el['visible'] for el in elements)
                        if rendered and loading_hidden:
                            break
                    time.sleep(.1)
                else:
                    raise AssertionError('normal startup did not render within 50 seconds')
                check('normal startup shows visible loading text' + (' before cancel' if cancel_early else ''), loading_seen)
                if not cancel_early:
                    check('normal non-smoke host creates visible WebView and hides loading', rendered and loading_hidden)
                    with HTTP.open(f'http://127.0.0.1:{port}/ping', timeout=4) as response:
                        ping = json.load(response)
                    check('C# starts its own account controller in the isolated home', Path(ping['home']) == home and ping.get('ok') is True)
                    check('no account registry or remote login was created', not (home/'.bridge-accounts.json').exists())
                USER.PostMessageW(W.HWND(hwnd), 0x0010, 0, 0)
                code = process.wait(timeout=20)
                check('close during startup cancels cleanly' if cancel_early else 'normal startup closes cleanly', code == 0, code)
                time.sleep(.3)
                with socket.socket() as sock:
                    sock.settimeout(.3)
                    try:
                        sock.connect(('127.0.0.1', port))
                        released = False
                    except OSError:
                        released = True
                check('own account controller releases port' + (' after cancel' if cancel_early else ''), released)
            finally:
                if process and process.poll() is None:
                    subprocess.run(['taskkill', '/PID', str(process.pid), '/T', '/F'], capture_output=True)
                    process.wait(timeout=10)
    return 0


if __name__ == '__main__':
    try:
        result = main()
    finally:
        OUT.mkdir(parents=True, exist_ok=True)
        (OUT/'startup-report.json').write_text(json.dumps(checks, ensure_ascii=False, indent=2), encoding='utf-8')
    raise SystemExit(result)
