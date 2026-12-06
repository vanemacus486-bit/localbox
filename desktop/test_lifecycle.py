"""Verify resolver reuse, single instance, and native shutdown without network IO."""
import ctypes
import json
import subprocess
import time
from pathlib import Path
from urllib.request import Request, build_opener, ProxyHandler
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from bridge_private import capability

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / '_runs' / 'desktop'
HTTP = build_opener(ProxyHandler({}))
checks = []
user32 = ctypes.windll.user32
callback = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)


def ping():
    try:
        with HTTP.open('http://127.0.0.1:9021/ping', timeout=1) as response:
            return json.load(response)
    except Exception:
        return None


def wait_until(predicate, timeout=20):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(.1)
    raise TimeoutError('Condition not reached')


def check(name, value, evidence=None):
    checks.append(dict(name=name, passed=bool(value), evidence=evidence))
    print(('PASS ' if value else 'FAIL ') + name, flush=True)
    assert value, evidence


def windows(pid):
    found = []
    def collect(hwnd, extra):
        owner = ctypes.c_ulong()
        user32.GetWindowThreadProcessId(ctypes.c_void_p(hwnd), ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(ctypes.c_void_p(hwnd)):
            found.append(hwnd)
        return True
    user32.EnumWindows(callback(collect), 0)
    return found


def close(process):
    if process and process.poll() is None:
        for hwnd in windows(process.pid):
            user32.PostMessageW(ctypes.c_void_p(hwnd), 0x0010, 0, 0)
        try:
            process.wait(timeout=15)
        except subprocess.TimeoutExpired:
            process.terminate(); process.wait(timeout=5)


server = first = None
existing = ping()
try:
    if not existing:
        server = subprocess.Popen([str(ROOT/'venv'/'Scripts'/'pythonw.exe'), str(ROOT/'play_resolve.py'), '--serve'], cwd=ROOT)
    before = wait_until(ping)
    smoke = subprocess.run([str(ROOT/'Bridge.exe'), '--smoke-test'], cwd=ROOT, timeout=40)
    report = json.loads((ROOT/'desktop'/'smoke-result.json').read_text(encoding='utf-8'))
    check('smoke reuses existing service', smoke.returncode == 0 and report['ok'] and not report['resolverOwned'], report)
    after = ping()
    check('external service survives app shutdown', after and after['pid'] == before['pid'], after)
    (OUT/'reused-service.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    first = subprocess.Popen([str(ROOT/'Bridge.exe')], cwd=ROOT)
    wait_until(lambda: windows(first.pid))
    # Let WebView finish initializing before testing the activation path.
    time.sleep(3)
    second = subprocess.run([str(ROOT/'Bridge.exe')], cwd=ROOT, timeout=10)
    check('second launch exits successfully', second.returncode == 0)
    check('original application stays alive', first.poll() is None and len(windows(first.pid)) == 1)
    close(first)
    check('normal application closes cleanly', first.returncode == 0)
    check('normal app also preserves reused service', ping()['pid'] == before['pid'])
finally:
    close(first)
    if server:
        # Only stop the exact resolver this test created, never a preexisting one.
        current = ping()
        if current and current['pid'] == before['pid']:
            with HTTP.open(Request('http://127.0.0.1:9021/quit', data=b'{}',
                                   headers={'X-Bridge-Token': capability()}), timeout=2) as response:
                response.read()
        server.wait(timeout=10)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT/'lifecycle-report.json').write_text(json.dumps(checks, ensure_ascii=False, indent=2), encoding='utf-8')
print(f'All {len(checks)} lifecycle checks passed.')
