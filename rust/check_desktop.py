"""Run the installed Windows host in disposable offline libraries only."""
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

ROOT = Path(__file__).resolve().parent.parent
BIN = ROOT / 'rust' / 'bin'


def service_stub():
    from http.server import BaseHTTPRequestHandler, HTTPServer
    resolver = Path(__file__).name == 'play_resolve.py'
    port = int(os.environ['BRIDGE_PORT' if resolver else 'BRIDGE_MANAGER_PORT'])

    class Handler(BaseHTTPRequestHandler):
        server_version = 'BridgePlay/1.0' if resolver else 'BridgeAccounts/1.0'

        def do_GET(self):
            body = json.dumps(dict(home=str(Path.cwd()), ok=True, account='legacy', pid=os.getpid())).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    HTTPServer(('127.0.0.1', port), Handler).serve_forever()


def port():
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


def wait_until(condition, proc=None, timeout=35):
    deadline=time.monotonic()+timeout
    while time.monotonic()<deadline:
        if proc and proc.poll() is not None:
            raise RuntimeError(f'host exited {proc.returncode}')
        try:
            result=condition()
            if result:
                return result
        except (OSError, ValueError):
            pass
        time.sleep(.1)
    raise TimeoutError('isolated desktop condition timed out')


def reachable(p):
    with socket.socket() as s:
        s.settimeout(.2)
        return s.connect_ex(('127.0.0.1',p))==0


def prepare(home):
    (home/'.bridge-isolated-test').touch()
    (home/'desktop').mkdir()
    data=home/'douyin_data'
    data.mkdir()
    rows=[dict(aweme_id=str(i), seq=i, desc=f'演示作品 {i}', author='临时作者', collect_window='2026-10') for i in range(100,120)]
    (data/'favorites.json').write_text(json.dumps(rows),encoding='utf8')
    shutil.copytree(ROOT/'assets'/'frontend',home/'assets'/'frontend')
    shutil.copy2(ROOT/'assets'/'LocalBox.ico',home/'assets')
    shutil.copytree(BIN,home/'rust'/'bin')
    (home/'venv'/'Scripts').mkdir(parents=True)
    for name in ['venv/pyvenv.cfg','venv/Scripts/pythonw.exe','bridge_accounts.py','bridge_paths.py','bridge_private.py',
                 'bridge_frontend.py','douyin_lib.py','bridge_security.py','refresh_bridge_page.py']:
        shutil.copy2(ROOT/name,home/name)
    for name in ['bridge_account_server.py','play_resolve.py']:
        shutil.copy2(__file__,home/name)
    p,m,debug=port(),port(),port()
    assert len({p,m,debug})==3
    env=dict(os.environ,LOCALBOX_ROOT=str(home),BRIDGE_HOME=str(home),BRIDGE_ACCOUNT_ID='legacy',LOCALBOX_ENGINE='rust',
             BRIDGE_PORT=str(p),BRIDGE_MANAGER_PORT=str(m),PYTHONUTF8='1')
    return env,p,m,debug


def check(home):
    from playwright.sync_api import sync_playwright
    import ctypes
    from ctypes import wintypes
    user32=ctypes.WinDLL('user32')
    env,p,m,debug=prepare(home)
    exe=home/'rust/bin/LocalBoxRust.exe'
    proc=subprocess.Popen([exe],cwd=home,env=env)
    try:
        wait_until(lambda:reachable(p) and reachable(m),proc)
        assert (home/'douyin_data/Bridge.html').is_file()
        assert (home/'douyin_data/.bridge-page-cache.json').is_file()
        assert subprocess.run([exe],cwd=home,env=env,timeout=8).returncode==0
        handles=[]
        @ctypes.WINFUNCTYPE(wintypes.BOOL,wintypes.HWND,wintypes.LPARAM)
        def collect(hwnd,_):
            pid=wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd,ctypes.byref(pid))
            if pid.value==proc.pid and user32.IsWindowVisible(hwnd):
                title=ctypes.create_unicode_buffer(128)
                user32.GetWindowTextW(hwnd,title,128)
                if title.value=='Local Box':
                    handles.append(hwnd)
            return True
        def window():
            user32.EnumWindows(collect,0)
            return handles
        wait_until(window,proc)
        assert len(handles)==1
        user32.PostMessageW(handles[0],0x10,0,0)
        assert proc.wait(15)==0
        wait_until(lambda:not reachable(p) and not reachable(m),timeout=8)
        print('Normal startup: Rust builder, real account prepare, two owned service stubs, single instance, close and cleanup OK',flush=True)
    finally:
        if proc.poll() is None:
            proc.kill();proc.wait()
    proc=subprocess.Popen([exe,'--smoke-test',f'--debug-port={debug}'],cwd=home,env=env)
    try:
        origin=f'http://127.0.0.1:{debug}'
        local=urllib.request.build_opener(urllib.request.ProxyHandler({}))
        def ready():
            with local.open(origin+'/json/list',timeout=.6) as f:
                return any('Bridge.html' in x.get('url','') for x in json.load(f))
        wait_until(ready,proc)
        with sync_playwright() as pw:
            browser=pw.chromium.connect_over_cdp(origin,timeout=12000)
            page=next(t for c in browser.contexts for t in c.pages if 'Bridge.html' in t.url)
            assert home.name in urllib.parse.unquote(page.url)
            page.set_default_timeout(7000)
            page.wait_for_selector('html[data-desktop] .card')
            assert page.title()=='Local Box'
            assert page.locator('.card').count()==20
            assert page.locator('#windowClose').is_visible()
            page.fill('#search','作品 111')
            page.wait_for_function("document.querySelectorAll('.card').length===1")
            page.keyboard.press('Escape')
            page.wait_for_function("document.querySelectorAll('.card').length===20")
            page.click('#windowMaximize')
            page.wait_for_function("document.documentElement.hasAttribute('data-maximized')")
            page.click('#windowMaximize')
            page.wait_for_function("!document.documentElement.hasAttribute('data-maximized')")
            page.evaluate('document.documentElement.requestFullscreen()')
            page.wait_for_function('document.fullscreenElement && Math.abs(innerWidth-screen.width)<3 && Math.abs(innerHeight-screen.height)<3')
            page.evaluate('document.exitFullscreen()')
            page.wait_for_function('!document.fullscreenElement && innerHeight<screen.height')
            page.evaluate('bridgeWindow("close")')
            assert proc.wait(12)==0
            print('WebView2: 20 cards, search/clear, maximize/restore, fullscreen/exit and page close OK')
    finally:
        if proc.poll() is None:
            proc.kill();proc.wait()


if __name__=='__main__':
    if Path(__file__).name in ('bridge_account_server.py','play_resolve.py'):
        service_stub()
    else:
        target=ROOT/'rust'/'target'
        target.mkdir(exist_ok=True)
        directory=Path(tempfile.mkdtemp(prefix='桌面验证 ',dir=target))
        try:
            check(directory)
        finally:
            for attempt in range(30):
                try:
                    shutil.rmtree(directory)
                    break
                except PermissionError:
                    if attempt==29:
                        raise
                    time.sleep(.2)
