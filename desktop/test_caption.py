"""Native desktop caption integration checks. Uses an isolated smoke profile."""
import ctypes as C
from ctypes import wintypes as W
import json
from pathlib import Path
import socket
import subprocess
import time
from urllib.request import build_opener, ProxyHandler
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / '_runs' / 'desktop'
OUT.mkdir(parents=True, exist_ok=True)
C.windll.user32.SetProcessDPIAware()
user = C.windll.user32
user.GetForegroundWindow.restype = W.HWND
for name in ['SetForegroundWindow', 'IsZoomed', 'IsIconic', 'IsWindowVisible']:
    getattr(user, name).argtypes = [W.HWND]
user.WindowFromPoint.argtypes = [W.POINT]
user.WindowFromPoint.restype = W.HWND
user.GetWindowRect.argtypes = [W.HWND, C.POINTER(W.RECT)]
user.GetClientRect.argtypes = [W.HWND, C.POINTER(W.RECT)]
user.ClientToScreen.argtypes = [W.HWND, C.POINTER(W.POINT)]
user.SendMessageW.argtypes = [W.HWND, W.UINT, W.WPARAM, W.LPARAM]
user.SendMessageW.restype = W.LPARAM
user.ShowWindow.argtypes = [W.HWND, C.c_int]
user.GetWindowThreadProcessId.argtypes = [W.HWND, C.POINTER(W.DWORD)]
user.GetSystemMetrics.argtypes = [C.c_int]
HTTP = build_opener(ProxyHandler({}))
checks = []

def check(name, passed, evidence=None):
    checks.append(dict(name=name, passed=bool(passed), evidence=evidence))
    print(('PASS ' if passed else 'FAIL ') + name, flush=True)
    assert passed, evidence

def rect(hwnd):
    r = W.RECT()
    user.GetWindowRect(hwnd, C.byref(r))
    return [r.left, r.top, r.right, r.bottom]

def click(x, y, twice=False):
    user.SetCursorPos(int(x), int(y))
    for _ in range(2 if twice else 1):
        user.mouse_event(2, 0, 0, 0, 0)
        time.sleep(.09)
        user.mouse_event(4, 0, 0, 0, 0)
        time.sleep(.09)

with socket.socket() as sock:
    sock.bind(('127.0.0.1', 0))
    port = sock.getsockname()[1]
process = subprocess.Popen([str(ROOT / 'Bridge.exe'), '--smoke-test', '--smoke-hold', '--debug-port='+str(port)], cwd=ROOT)
try:
    with sync_playwright() as pw:
        deadline = time.monotonic() + 50
        while True:
            try:
                with HTTP.open(f'http://127.0.0.1:{port}/json/version', timeout=1):
                    break
            except Exception:
                assert process.poll() is None and time.monotonic() < deadline, 'Desktop did not start'
                time.sleep(.25)
        browser = pw.chromium.connect_over_cdp(f'http://127.0.0.1:{port}')
        page = browser.contexts[0].pages[0]
        page.wait_for_selector('#grid .card')
        page.wait_for_function('window.__bridgeSmokeResult && window.__bridgeSmokeResult.ready === "complete"')
        found = []
        callback = C.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
        def enum(hwnd, extra):
            pid = W.DWORD()
            user.GetWindowThreadProcessId(hwnd, C.byref(pid))
            if pid.value == process.pid and user.IsWindowVisible(hwnd):
                found.append(hwnd)
            return True
        user.EnumWindows(callback(enum), 0)
        hwnd = found[0]
        user.SetForegroundWindow(hwnd)
        page.wait_for_timeout(400)
        origin = W.POINT(0, 0)
        user.ClientToScreen(hwnd, C.byref(origin))
        bounds = rect(hwnd)
        check('no separate native title strip', 0 <= origin.y-bounds[1] <= 2, dict(window=bounds, clientTop=origin.y))
        check('exactly one header with three window controls', page.locator('header').count() == 1 and page.locator('#windowControls button:visible').count() == 3)
        css = page.locator('#bar').evaluate('e=>({height:e.offsetHeight,drag:getComputedStyle(e).webkitAppRegion})')
        check('toolbar is the caption region', css['height'] == 54, css)
        page.click('#searchBtn')
        page.locator('#search').fill('caption smoke')
        check('search remains interactive', page.locator('#search').input_value() == 'caption smoke')
        page.keyboard.press('Escape')
        page.click('#setopen')
        check('settings remains interactive', page.locator('#set').evaluate('e=>e.classList.contains("on")'))
        page.keyboard.press('Escape')
        page.click('#durationMenu summary')
        check('duration filter remains interactive', page.locator('#durationMenu').evaluate('e=>e.open'))
        page.click('#durationMenu summary')
        original = rect(hwnd)
        page.click('#windowMaximize')
        page.wait_for_timeout(400)
        check('maximize button changes native state', user.IsZoomed(hwnd) and page.locator('html').get_attribute('data-maximized') is not None, rect(hwnd))
        page.click('#windowMaximize')
        page.wait_for_timeout(400)
        check('restore returns original bounds', not user.IsZoomed(hwnd) and rect(hwnd) == original, rect(hwnd))
        page.click('#windowMinimize')
        page.wait_for_timeout(300)
        check('minimize button changes native state', user.IsIconic(hwnd))
        user.ShowWindow(hwnd, 9)
        user.SetForegroundWindow(hwnd)
        page.wait_for_timeout(800)
        scale = page.evaluate('devicePixelRatio')
        origin = W.POINT(0, 0)
        user.ClientToScreen(hwnd, C.byref(origin))
        x, y = origin.x+int(260*scale), origin.y+int(24*scale)
        time.sleep(.5)
        user.SendMessageW(hwnd, 0x00A3, 2, ((y & 65535)<<16)|(x & 65535))
        page.wait_for_timeout(400)
        check('native caption double-click message maximizes', user.IsZoomed(hwnd), rect(hwnd))
        user.SendMessageW(hwnd, 0x112, 0xF120, 0)
        page.wait_for_timeout(350)
        # Window drag must use OS mouse input, not CDP synthetic pointer events.
        before = rect(hwnd)
        origin = W.POINT(0, 0)
        user.ClientToScreen(hwnd, C.byref(origin))
        x, y = origin.x+int(260*scale), origin.y+int(24*scale)
        user.SetCursorPos(x, y)
        user.mouse_event(2, 0, 0, 0, 0)
        time.sleep(.1)
        for i in range(1, 11):
            user.SetCursorPos(x+4*i, y+2*i)
            time.sleep(.02)
        user.mouse_event(4, 0, 0, 0, 0)
        page.wait_for_timeout(250)
        after = rect(hwnd)
        check('native drag moves window', abs(after[0]-before[0]) >= 20 and abs(after[1]-before[1]) >= 10, dict(before=before, after=after))
        # Exercise OS edge resizing as well as caption movement.
        before_resize = rect(hwnd)
        x, y = before_resize[2]-3, (before_resize[1]+before_resize[3])//2
        user.SetCursorPos(x, y)
        user.mouse_event(2, 0, 0, 0, 0)
        time.sleep(.1)
        for i in range(1, 11):
            user.SetCursorPos(x+4*i, y)
            time.sleep(.02)
        user.mouse_event(4, 0, 0, 0, 0)
        page.wait_for_timeout(250)
        after_resize = rect(hwnd)
        check('right edge resizes window', after_resize[2]-before_resize[2] >= 20, dict(before=before_resize,after=after_resize,foreground=int(user.GetForegroundWindow())))
        after = after_resize
        capture = OUT / 'unified-caption-native.png'
        left, top, right, bottom = after
        script = "Add-Type -AssemblyName System.Drawing; $b=New-Object System.Drawing.Bitmap(%d,%d); $g=[System.Drawing.Graphics]::FromImage($b); $g.CopyFromScreen(%d,%d,0,0,$b.Size); $b.Save('%s',[System.Drawing.Imaging.ImageFormat]::Png); $g.Dispose(); $b.Dispose()" % (right-left, bottom-top, left, top, str(capture).replace("'", "''"))
        subprocess.run(['powershell.exe', '-NoProfile', '-Command', script], check=True)
        page.screenshot(path=str(OUT / 'unified-caption-page.png'))
        check('no page errors', page.evaluate('window.__bridgeErrors') == [], page.evaluate('window.__bridgeErrors'))
        page.click('#windowClose')
        process.wait(timeout=20)
        check('close button cleanly exits desktop', process.returncode == 0, process.returncode)
finally:
    if process.poll() is None:
        process.terminate()
        process.wait(timeout=15)
    (OUT / 'caption-report.json').write_text(json.dumps(checks, ensure_ascii=False, indent=2), encoding='utf-8')
