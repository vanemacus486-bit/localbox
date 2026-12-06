"""Exercise the built Windows host through its smoke-only CDP interface.

Runs against the real generated library; replaces only media resolution in the
isolated smoke browser. Never starts a real update, rebuild, or account request.
"""
import json
import socket
import subprocess
import time
from pathlib import Path
from urllib.request import Request, build_opener, ProxyHandler
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from bridge_private import capability
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / '_runs' / 'desktop'
OUT.mkdir(parents=True, exist_ok=True)
HTTP = build_opener(ProxyHandler({}))


def get(url):
    request = Request(url, data=b"{}", headers={"X-Bridge-Token": capability()}) if url.endswith("/quit") else url
    with HTTP.open(request, timeout=1) as response:
        return json.load(response)


def check(name, ok, evidence=None):
    results.append(dict(name=name, passed=bool(ok), evidence=evidence))
    print(('PASS ' if ok else 'FAIL ') + name, flush=True)
    assert ok, evidence


results = []
with socket.socket() as sock:
    sock.bind(('127.0.0.1', 0))
    port = sock.getsockname()[1]
try:
    existing_resolver = get('http://127.0.0.1:9021/ping')['pid']
except Exception:
    existing_resolver = None
process = subprocess.Popen([str(ROOT / 'Bridge.exe'), '--smoke-test', '--smoke-hold', '--debug-port='+str(port)], cwd=ROOT)
try:
    with sync_playwright() as pw:
        deadline = time.monotonic() + 45
        while True:
            try:
                get(f'http://127.0.0.1:{port}/json/version')
                break
            except Exception:
                if process.poll() is not None or time.monotonic() > deadline:
                    raise RuntimeError('Desktop debugging endpoint did not start')
                time.sleep(.25)
        browser = pw.chromium.connect_over_cdp(f'http://127.0.0.1:{port}')
        context = browser.contexts[0]
        deadline = time.monotonic() + 30
        while not context.pages:
            assert time.monotonic() < deadline
            time.sleep(.1)
        page = context.pages[0]
        page.wait_for_url('**/Bridge.html', timeout=30000)
        page.wait_for_selector('#grid .card')
        page.wait_for_function('window.__bridgeSmokeResult !== undefined && window.__bridgeSmokeResult !== null')
        page.wait_for_timeout(500)
        check('real library loads in native host', page.title() == 'Bridge', page.url)
        check('all five tabs present', page.locator('#tabs .tab').count() == 5)
        viewport = page.evaluate('({width:innerWidth,height:innerHeight,scale:devicePixelRatio})')
        check('desktop keeps logical size at high DPI', viewport['width'] >= 900 and viewport['height'] >= 600, viewport)
        # Send actual OS keyboard input before any WebView mouse click; CDP key
        # injection alone can mask missing WinForms focus.
        import ctypes
        user32 = ctypes.windll.user32
        callback = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
        def activate(hwnd, extra):
            pid = ctypes.c_ulong()
            user32.GetWindowThreadProcessId(ctypes.c_void_p(hwnd), ctypes.byref(pid))
            if pid.value == process.pid and user32.IsWindowVisible(ctypes.c_void_p(hwnd)):
                user32.SetForegroundWindow(ctypes.c_void_p(hwnd))
            return True
        page.evaluate("window.__nativeKeyEvents=[];document.addEventListener('keydown',e=>__nativeKeyEvents.push({key:e.key,code:e.code,trusted:e.isTrusted}))")
        user32.EnumWindows(callback(activate), 0)
        page.wait_for_function('document.hasFocus()', timeout=5000)
        user32.keybd_event(0xBF, 0, 0, 0)
        user32.keybd_event(0xBF, 0, 2, 0)
        page.wait_for_timeout(250)
        focus = page.evaluate("({active:document.activeElement.id,focused:document.hasFocus(),keys:window.__nativeKeyEvents})")
        user32.GetForegroundWindow.restype = ctypes.c_void_p
        foreground_pid = ctypes.c_ulong()
        user32.GetWindowThreadProcessId(user32.GetForegroundWindow(), ctypes.byref(foreground_pid))
        focus.update(foreground_pid=foreground_pid.value, expected_pid=process.pid)
        if foreground_pid.value == process.pid:
            check('keyboard works before first mouse click', focus['active'] == 'search', focus)
        else:
            # Never credit an OS-key test whose input went to another window.
            print('SKIP keyboard before first mouse click: external foreground process', focus, flush=True)
        page.keyboard.press('Escape')
        for tab in ['hot', 'like', 'bin', 'fav']:
            page.locator(f'#tabs .tab[data-tab="{tab}"]').click()
            check('switch tab '+tab, page.evaluate('document.body.dataset.tab') == tab)
        page.click('#setopen')
        check('settings open', page.locator('#set').evaluate("e=>e.classList.contains('on')"))
        page.locator('#colseg button[data-cols="6"]').click()
        state = page.evaluate("({selected:document.body.dataset.cols,stored:localStorage.getItem('bridge.cols'),columns:getComputedStyle(document.getElementById('grid')).gridTemplateColumns.split(/\\s+/).length})")
        check('six-column setting changes actual desktop grid', state == {'selected':'6','stored':'6','columns':6}, state)
        page.keyboard.press('Escape')
        check('settings close', not page.locator('#set').evaluate("e=>e.classList.contains('on')"))
        page.keyboard.press('/')
        page.locator('#search').fill('__bridge_no_results_93827__')
        page.wait_for_timeout(500)
        check('search filters library', page.locator('#grid .card').count() == 0)
        page.keyboard.press('Escape')
        page.wait_for_selector('#grid .card')
        check('clear search restores cards', page.locator('#grid .card').count() > 0)
        # Native navigation handlers consume custom schemes. In smoke mode actions
        # are audited rather than executed, so the real library stays untouched.
        actions_file = ROOT / 'desktop' / 'smoke-actions.jsonl'
        before = len(actions_file.read_text(encoding='utf-8').splitlines()) if actions_file.exists() else 0
        for action in ['play', 'update', 'full', 'rebuild']:
            page.evaluate('(action)=>{launchBridge("tiktokbridge:"+action)}', action)
            page.wait_for_timeout(350)
        lines = actions_file.read_text(encoding='utf-8').splitlines()[before:]
        actions = [json.loads(line)['action'] for line in lines]
        check('native update/full/rebuild dispatch', actions == ['update', 'full', 'rebuild'], actions)
        current = page.evaluate('({url:location.href,title:document.title,cards:document.querySelectorAll(".card").length})')
        check('protocol leaves page loaded', current['url'].endswith('/Bridge.html') and current['title'] == 'Bridge' and current['cards'] > 0, current)
        check('play resolver reachable from WebView', page.evaluate("async()=> (await (await fetch('http://127.0.0.1:9021/ping')).json()).ok"))
        # Decode an actual video track. Audio-only WAV accepted by <video> has
        # zero dimensions and can be marked bad by the production player's guard.
        generator = context.new_page()
        media = generator.evaluate('''async()=>{
          const c=document.createElement('canvas');c.width=320;c.height=180;
          const g=c.getContext('2d'),stream=c.captureStream(10),chunks=[];
          const r=new MediaRecorder(stream,{mimeType:'video/webm;codecs=vp8'});
          r.ondataavailable=e=>chunks.push(e.data);
          const done=new Promise(resolve=>r.onstop=resolve);
          g.fillStyle='#bba782';g.fillRect(0,0,320,180);r.start();
          const timer=setInterval(()=>{g.fillStyle='#bba782';g.fillRect(0,0,320,180);g.fillStyle='#202020';g.fillText(String(Date.now()),10,90);},100);
          await new Promise(resolve=>setTimeout(resolve,3000));r.stop();await done;
          clearInterval(timer);stream.getTracks().forEach(t=>t.stop());
          return await new Promise(resolve=>{const f=new FileReader();f.onload=()=>resolve(f.result);f.readAsDataURL(new Blob(chunks,{type:'video/webm'}));});
        }''')
        generator.close()
        page.bring_to_front()
        def resolve(route):
            route.fulfill(status=200, content_type='application/json', headers={'Access-Control-Allow-Origin':'*'}, body=json.dumps({'ok': True, 'kind': 'video', 'url': media}))
        page.route('**/resolve?**', resolve)
        # Do not write playback metrics while testing the application's isolated UI.
        page.route('**/log?**', lambda r: r.fulfill(status=200, body='{}', headers={'Access-Control-Allow-Origin':'*'}))
        page.route('**/log', lambda r: r.fulfill(status=200, body='{}', headers={'Access-Control-Allow-Origin':'*'}))
        page.locator('#grid .card .desc').first.click()
        page.wait_for_function('curVideo() && curVideo().readyState>=2 && curVideo().videoWidth>0', timeout=15000)
        playing = page.evaluate('playId')
        dimensions = page.evaluate('({w:curVideo().videoWidth,h:curVideo().videoHeight})')
        check('video has real decoded picture', dimensions == {'w':320,'h':180}, dimensions)
        page.evaluate('curVideo().pause()')
        page.wait_for_timeout(700)
        check('decoded video is not skipped as bad', page.evaluate('playId') == playing)
        page.select_option('#plspeed', '1.5')
        check('native player decodes media and applies speed', page.evaluate('curVideo().playbackRate') == 1.5)
        original_viewport = page.evaluate('({w:innerWidth,h:innerHeight})')
        page.bring_to_front()
        page.click('#plbig')
        try:
            page.wait_for_function('!!document.fullscreenElement', timeout=5000)
        except Exception:
            print('Fullscreen diagnostics:', page.evaluate('({focus:document.hasFocus(),enabled:document.fullscreenEnabled,errors:window.__bridgeErrors,active:document.activeElement.id})'), flush=True)
            raise
        page.wait_for_timeout(250)
        check('player enters native full screen', page.evaluate('innerHeight') > original_viewport['h'])
        page.keyboard.press('j')
        page.wait_for_function('(id)=>playId!==id && curVideo() && curVideo().readyState>=2 && curVideo().videoWidth>0',arg=playing)
        page.evaluate('curVideo().pause()')
        check('next video keeps full screen', page.evaluate('!!document.fullscreenElement'))
        page.evaluate('document.exitFullscreen()')
        page.wait_for_function('!document.fullscreenElement')
        page.wait_for_timeout(250)
        check('full screen restores window size', page.evaluate('({w:innerWidth,h:innerHeight})') == original_viewport)
        page.click('#plclose')
        check('player closes', not page.locator('#play').evaluate("e=>e.classList.contains('on')"))
        page.screenshot(path=str(OUT / 'desktop-ui.png'))
        errors = page.evaluate('window.__bridgeErrors || []')
        check('no page script errors', not errors, errors)
        if existing_resolver is None:
            before_restart = get('http://127.0.0.1:9021/ping')['pid']
            get('http://127.0.0.1:9021/quit')
            deadline = time.monotonic() + 8
            while time.monotonic() < deadline:
                try:
                    get('http://127.0.0.1:9021/ping')
                except Exception:
                    break
                time.sleep(.1)
            page.evaluate("launchBridge('tiktokbridge:play')")
            restarted = None
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                try:
                    value = get('http://127.0.0.1:9021/ping')
                    if value['pid'] != before_restart:
                        restarted = value
                        break
                except Exception:
                    pass
                time.sleep(.15)
            check('resolver recovers after service exit', restarted is not None, restarted)
        # Avoid close via CDP Browser.close(), which terminates the embedded runtime.
        page.evaluate('window.close()')
        if process.poll() is None:
            # Native WM_CLOSE lets the host finish ownership-aware cleanup.
            import ctypes
            user32 = ctypes.windll.user32
            callback = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
            def close_window(hwnd, extra):
                pid = ctypes.c_ulong()
                user32.GetWindowThreadProcessId(ctypes.c_void_p(hwnd), ctypes.byref(pid))
                if pid.value == process.pid:
                    user32.PostMessageW(ctypes.c_void_p(hwnd), 0x0010, 0, 0)
                return True
            user32.EnumWindows(callback(close_window), 0)
        code = process.wait(timeout=20)
        report = json.loads((ROOT/'desktop'/'smoke-result.json').read_text(encoding='utf-8'))
        check('desktop exits cleanly', code == 0 and report.get('ok'), report)
        if existing_resolver is None:
            check('new resolver is owned by app', report['resolverOwned'], report)
            check('owned resolver stops on close', report['resolverStopped'], report)
            try:
                leaked = get('http://127.0.0.1:9021/ping')
            except Exception:
                leaked = None
            check('no resolver remains after close', leaked is None, leaked)
        else:
            check('preexisting resolver is preserved', not report['resolverOwned'] and get('http://127.0.0.1:9021/ping')['pid'] == existing_resolver, report)
finally:
    if process.poll() is None:
        process.terminate()
        process.wait(timeout=10)
    (OUT / 'report.json').write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding='utf-8')
print(f'All {len(results)} desktop checks passed.')
