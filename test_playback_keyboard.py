"""Real Edge/WebView2 keyboard regression, synthetic data and decoded video only.
Run: venv/Scripts/python.exe test_playback_keyboard.py [--repro]
Run --desktop to stage a built host in a self-cleaning synthetic directory.
An already isolated host can also be supplied with --desktop-exe <path>.
No real library, profile, network media, or playback log is used.
"""
import argparse
import base64
import json
from pathlib import Path
import shutil
import socket
import tempfile
import subprocess
import time
from urllib.request import build_opener, ProxyHandler

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError, sync_playwright
from diagnostics_ui_interactions_offline import fixture_html, ORIGIN
from test_player_seek import route_fixture


def check_hud_idle(page, context, check, reset):
    page.evaluate("setTab('like')")
    reset()
    url = ORIGIN + 'hud-seek.webm'
    context.route(url, lambda route: route_fixture(route, ''))
    page.evaluate('''url => {
        window.hudKeyboardMedia=keyboardMedia; keyboardMedia=url;
        openPlay('300000001');
    }''', url)
    page.wait_for_function('curVideo()?.readyState >= 2 && curVideo().duration === 10')
    page.evaluate('curVideo().pause()')
    page.evaluate('curVideo().loop=true; focusPlayer(); setPlayerHud(false)')
    page.mouse.move(12, 12)
    check('clean mode ignores pointer movement', page.locator('#playerHud').is_hidden())
    page.keyboard.down('m')
    page.keyboard.down('m')
    page.keyboard.up('m')
    check('M ignores repeat', page.evaluate('playerOperationMode && playerHudVisible()'))
    for _ in range(4):
        page.keyboard.press('m')
    check('rapid M presses settle in the expected mode', page.evaluate('playerOperationMode && playerHudVisible()'))
    page.wait_for_timeout(3200)
    check('paused player keeps its HUD visible', page.evaluate('playerHudVisible()'))
    page.keyboard.press('Space')
    page.wait_for_timeout(2700)
    check('playing HUD stays visible before three seconds', page.evaluate('playerHudVisible()'))
    page.wait_for_function('!playerHudVisible()', timeout=1800)
    page.keyboard.press('m')
    page.mouse.move(11, 11)
    check('M during fade returns to clean mode immediately', page.evaluate(
        '!playerOperationMode && playerHud.hidden && document.activeElement === playerViewport'))
    page.keyboard.press('m')
    page.wait_for_function('playerOperationMode && playerHud.hidden', timeout=4500)
    page.keyboard.press('m')
    page.mouse.move(12, 12)
    check('M after fade prevents pointer wake', page.evaluate('!playerOperationMode && playerHud.hidden'))
    page.keyboard.press('m')
    page.wait_for_function('playerHud.hidden', timeout=4500)
    page.mouse.move(11, 11)
    check('pointer wakes a faded HUD', page.evaluate('playerOperationMode && playerHudVisible()'))
    page.wait_for_function('playerHud.hidden', timeout=4500)
    page.keyboard.press('Tab')
    focus_state = '''() => ({focus:document.activeElement.id || document.activeElement.className,
        shown:playerHudVisible(), dialogs:['modal3','modal2','modal','catrule','set','play']
            .filter(id=>document.getElementById(id).classList.contains('on'))})'''
    check('Tab wakes a faded HUD and focuses a control', page.evaluate(
        'playerHudVisible() && playerHud.contains(document.activeElement)'), page.evaluate(focus_state))
    page.locator('#plmute').focus()
    check('keyboard volume focus exposes the slider', page.locator('#vtrack').is_visible())
    page.keyboard.press('Tab')
    check('Tab enters the volume slider', page.locator('#vtrack').evaluate('e => document.activeElement === e'),
          page.evaluate(focus_state))
    page.wait_for_timeout(3200)
    check('keyboard focus holds the playing HUD', page.evaluate('playerHudVisible()'))
    page.keyboard.press('m')
    page.keyboard.press('m')
    page.locator('#plmute').hover()
    position = page.locator('#ctrack').bounding_box()
    page.wait_for_timeout(3200)
    check('hover holds the playing HUD', page.evaluate('playerHudVisible()'))
    check('volume popup leaves the progress box fixed', position == page.locator('#ctrack').bounding_box())
    for selector in ('#vtrack', '#ctrack'):
        if selector == '#vtrack':
            page.locator('#plmute').hover()
        slider = page.locator(selector)
        slider.hover(position={'x': 10, 'y': 14})
        box = slider.bounding_box()
        page.mouse.down()
        page.mouse.move(box['x'] + box['width'] * .85, box['y'] - 45, steps=4)
        page.wait_for_timeout(3200)
        check(f'{selector} drag holds HUD outside its bounds', page.evaluate('playerHudVisible() && hudDrag !== null'))
        if selector == '#ctrack':
            page.evaluate('curVideo().pause()')
        page.mouse.up()
        if selector == '#ctrack':
            page.wait_for_function('!curVideo().seeking')
            seek = page.evaluate('''() => ({time:curVideo().currentTime, duration:curVideo().duration,
                fraction:Number(document.getElementById('ctrack').value)/1000})''')
            check('progress drag seeks to the external pointer', seek['time'] / seek['duration'] >= .75, seek)
            page.evaluate('curVideo().play()')
        else:
            check('volume drag adjusts to the external pointer', float(slider.input_value()) >= 65)
    for toggle, panel in (('#plmore', '#playerMore'), ('#commentsToggle', '#plcomments')):
        page.locator(toggle).click()
        page.mouse.move(12, 12)
        page.wait_for_timeout(3200)
        check(f'{panel} holds the HUD after pointer leaves', page.locator(panel).is_visible())
        box = page.locator(panel).bounding_box()
        check(f'{panel} receives pointer input', page.evaluate('''([id, x, y]) =>
            document.elementFromPoint(x, y)?.closest(id) !== null''', (panel, box['x'] + 8, box['y'] + 8)))
        page.locator(toggle).click()
    page.locator('#plnext').click()
    page.wait_for_function("playId==='300000002' && curVideo()?.readyState>=2")
    check('switching items keeps operation mode', page.evaluate('playerOperationMode && playerHudVisible()'))
    page.locator('#plhide').click()
    page.mouse.move(11, 11)
    check('manual collapse focuses the stage and prevents pointer wake', page.evaluate(
        '!playerOperationMode && playerHud.hidden && document.activeElement === playerViewport'))
    page.evaluate("closePlay(); openPlay('300000001')")
    check('reopening starts in clean mode', page.evaluate('!playerOperationMode && playerHud.hidden'))
    page.wait_for_function('curVideo()?.readyState >= 2')
    page.evaluate('''async () => {
        focusPlayer(); window.hudVideo=curVideo(); hudVideo.loop=true; await hudVideo.play(); keyTransitions=[];
    }''')
    for _ in range(10):
        page.keyboard.press('m')
    check('ten HUD toggles keep the same moving media node and emit no pause', page.evaluate('''
        curVideo() === hudVideo && !hudVideo.paused && !keyTransitions.includes('pause') && playerHud.hidden
    '''))
    page.evaluate('closePlay(); keyboardMedia=hudKeyboardMedia')


def capture_hud_evidence(page, context, output, check):
    output.mkdir(parents=True, exist_ok=True)
    report = {'pairs': {}, 'narrow': {}}
    measure = '''() => {
        const rect = el => {const {x,y,width,height}=el.getBoundingClientRect(); return [x,y,width,height]};
        return ['.player-media','.player-media .vp','.player-modes','#plctl'].map(sel => rect(document.querySelector(sel)));
    }'''
    capture_frames = '''async () => {
        const sample = () => [screenBox(),screenBox().querySelector('.vp')].map(el => {
            const {x,y,width,height}=el.getBoundingClientRect(); return [x,y,width,height];
        }).flat();
        const base = sample();
        let max = 0;
        for (let i=0;i<13;i++) {
            await new Promise(requestAnimationFrame);
            max = Math.max(max, ...sample().map((value,index) => Math.abs(value-base[index])));
        }
        return max;
    }'''
    recorder = '''async ([width, height]) => {
        const canvas=document.createElement('canvas'); canvas.width=width; canvas.height=height;
        const ctx=canvas.getContext('2d'), stream=canvas.captureStream(24);
        const recorder=new MediaRecorder(stream,{mimeType:'video/webm;codecs=vp8'});
        const recorded=new Promise(resolve=>recorder.ondataavailable=e=>resolve(e.data));
        const draw=()=>{
            ctx.fillStyle='#f7e8be'; ctx.fillRect(0,0,width,height);
            ctx.fillStyle='#406484'; ctx.fillRect(width*.12,height*.14,width*.76,height*.72);
            ctx.fillStyle='#e89959'; ctx.fillRect(width*.24,height*.28,width*.52,height*.44);
        };
        recorder.start();
        for(let i=0;i<12;i++){ draw(); await new Promise(resolve=>setTimeout(resolve,45)); }
        recorder.stop(); stream.getTracks().forEach(track=>track.stop());
        const blob=await recorded;
        return await new Promise(resolve=>{
            const reader=new FileReader(); reader.onload=()=>resolve(reader.result.split(',')[1]); reader.readAsDataURL(blob);
        });
    }'''
    pixels = '''async ({png, width}) => {
        const img=new Image(); img.src='data:image/png;base64,'+png; await img.decode();
        const canvas=document.createElement('canvas'); canvas.width=img.width; canvas.height=img.height;
        const ctx=canvas.getContext('2d'); ctx.drawImage(img,0,0);
        const row=ctx.getImageData(0,2,img.width,1).data;
        const bright=x=>row[x*4]>150 && row[x*4+1]>140 && row[x*4+2]>100;
        const first=Array.from({length:img.width},(_,x)=>x).filter(bright);
        return {size:[img.width,img.height], boundary:first.length?[first[0],first.at(-1)]:[],
          sample:[...ctx.getImageData(width/2,12,1,1).data]};
    }'''
    page.evaluate('closePlay(); window.evidenceResolver = resolveUrl')
    for name, size, source, expected in (
            ('portrait', (1024, 640), (360, 640), [332, 691]),
            ('landscape', (1920, 1080), (1920, 1080), [0, 1919])):
        width, height = size
        page.set_viewport_size({'width': width, 'height': height})
        video = base64.b64decode(page.evaluate(recorder, source))
        url = 'https://hud-fixture.test/' + name + '.webm'
        context.route(url, lambda route, *, data=video: route.fulfill(
            content_type='video/webm', headers={'Access-Control-Allow-Origin': '*'}, body=data))
        page.evaluate('''url => {
            closePlay(); resolveUrl=()=>Promise.resolve({ok:true,kind:'video',url});
            openPlay('300000001'); document.getElementById('playerTitle').textContent='Synthetic long title '.repeat(20);
        }''', url)
        page.wait_for_function('''size => curVideo()?.readyState >= 2 &&
            curVideo().videoWidth === size[0] && curVideo().videoHeight === size[1]''', arg=source)
        page.evaluate('curVideo().pause(); focusPlayer()')
        clean_bounds = page.evaluate(measure)
        screenshots = {}
        for state in ('clean', 'hud'):
            if state == 'hud':
                page.keyboard.press('m')
            page.wait_for_function("playerHud.hidden || Number(getComputedStyle(playerHud).opacity) === 1")
            path = output / f'{name}-{state}.png'
            png = base64.b64encode(page.screenshot(path=path, scale='css')).decode('ascii')
            screenshots[state] = page.evaluate(pixels, {'png': png, 'width': width})
        visible_bounds = page.evaluate(measure)
        # Sample through the opening animation, then through the automatic fade.
        page.keyboard.press('m')
        max_open = page.evaluate(f'''async () => {{ setPlayerHud(true); return ({capture_frames})(); }}''')
        max_fade = page.evaluate(f'''async () => {{
            const frames=({capture_frames})(); hidePlayerHud(true); return frames;
        }}''')
        delta = max(max_open, max_fade, *(abs(a-b) for old, new in zip(clean_bounds[:2], visible_bounds[:2])
                                         for a, b in zip(old, new)))
        report['pairs'][name] = {'delta': delta, 'boxes': visible_bounds, 'pixels': screenshots}
        check(f'{name} HUD preserves media box and visible pixels', delta <= .5 and
              all(record['size'] == list(size) and record['boundary'] == expected
                  for record in screenshots.values()) and screenshots['clean']['sample'] == screenshots['hud']['sample'],
              report['pairs'][name])
        mode, controls = visible_bounds[2:]
        dock_x = (width - 880) / 2
        check(f'{name} dock matches specified geometry', mode == [dock_x, height - 64, 164, 44] and
              controls == [dock_x + 174, height - 64, 706, 44], [mode, controls])
    page.keyboard.press('r')
    rotation_delta = page.evaluate(f'''async () => {{ setPlayerHud(true); return ({capture_frames})(); }}''')
    check('rotation preserves the fitted frame during a HUD toggle', rotation_delta <= .5, rotation_delta)
    report['rotation_delta'] = rotation_delta
    page.keyboard.press('r')
    page.keyboard.press('r')
    page.keyboard.press('r')
    page.evaluate('setPlayerHud(true)')
    for width in (640, 480):
        page.set_viewport_size({'width': width, 'height': 640})
        fragment = page.evaluate('''() => {
            const box = el => { const r = el.getBoundingClientRect(); return [r.left,r.top,r.right,r.bottom]; };
            const controls = [...document.querySelectorAll('#plctl :is(button,input,select)')]
                .filter(el=>getComputedStyle(el).visibility==='visible' && el.getClientRects().length);
            return {mode:box(document.querySelector('.player-modes')), bar:box(document.querySelector('#plctl')),
                scroll:document.querySelector('.screen').scrollWidth, controls:controls.map(box),
                overlap:controls.some((a,i)=>controls.slice(i+1).some(b=>{
                    const [x,y,r,d]=box(a), [u,v,s,t]=box(b); return Math.max(x,u)<Math.min(r,s) && Math.max(y,v)<Math.min(d,t);
                }))};
        }''')
        report['narrow'][str(width)] = fragment
        check(f'{width}px narrow HUD fits without overlapping controls', fragment['mode'] == [16, 500, 180, 544] and
              fragment['bar'] == [16, 552, width-16, 628] and fragment['scroll'] == width and
              not fragment['overlap'] and all(16 <= x < r <= width-16 and 552 <= y < d <= 628
                                              for x,y,r,d in fragment['controls']), fragment)
        page.screenshot(path=output / f'narrow-{width}.png', scale='css')
    # Trusted cross-frame input should use the host viewport, not screenshot emulation.
    cdp = context.new_cdp_session(page)
    cdp.send('Emulation.clearDeviceMetricsOverride')
    cdp.detach()
    page.evaluate('''() => {
        resolveUrl=evidenceResolver;
        window.fixtureFrameURL=playerURL(playId);
    }''')
    frame_url = page.evaluate('fixtureFrameURL')
    context.route(frame_url, lambda route: route.fulfill(content_type='text/html',
        body='<body style="background:#f8e8bf"><button>Synthetic iframe</button>'))
    page.evaluate('showFrame(playId)')
    frame_button = page.frame_locator('iframe.vp').locator('button')
    frame_button.wait_for()
    frame_button.evaluate("e => e.addEventListener('click', event => e.dataset.clicked = String(event.isTrusted))")
    before = page.evaluate(measure)[1]
    page.evaluate('setPlayerHud(false); setPlayerHud(true)')
    frame_box = frame_button.bounding_box()
    point = [frame_box['x'] + frame_box['width']/2, frame_box['y'] + frame_box['height']/2]
    hits_frame = page.evaluate('([x,y]) => document.elementFromPoint(x,y)?.matches("iframe.vp")', point)
    frame_button.click(timeout=5000)
    try:
        page.frame_locator('iframe.vp').locator('button[data-clicked]').wait_for(timeout=1200)
    except PlaywrightTimeoutError:
        pass
    report['iframe_delta'] = max(abs(a-b) for a,b in zip(page.evaluate(measure)[1], before))
    report['iframe_click'] = frame_button.get_attribute('data-clicked')
    check('iframe geometry and pointer hit target survive HUD toggles',
          report['iframe_delta'] <= .5 and hits_frame,
          {'delta': report['iframe_delta'], 'trustedClick': report['iframe_click'], 'hit': hits_frame})
    page.screenshot(path=output / 'iframe.png', scale='css')
    (output / 'geometry.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    page.evaluate('closePlay()')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repro', action='store_true')
    parser.add_argument('--built-host', type=Path, help='Source executable to copy for --desktop')
    parser.add_argument('--hud-evidence', type=Path, help='Capture isolated player HUD screenshots and measurements')
    hosts = parser.add_mutually_exclusive_group()
    hosts.add_argument('--desktop-exe', type=Path)
    hosts.add_argument('--desktop', action='store_true')
    args = parser.parse_args()
    results, errors = [], []
    process = None
    staging = None
    with sync_playwright() as pw:
        try:
            if args.desktop:
                root = Path(__file__).resolve().parent
                staging = tempfile.TemporaryDirectory(prefix='Bridge-keyboard-')
                target = Path(staging.name)
                for folder in ['desktop/runtime', 'venv/Scripts', 'douyin_data', 'assets']:
                    (target / folder).mkdir(parents=True)
                built = (args.built_host or root / 'LocalBox.exe').resolve()
                for src, dest in [(built, 'LocalBox.exe'), (Path(str(built)+'.config'), 'LocalBox.exe.config'),
                                  (root/'bridge_private.py', 'bridge_private.py'),
                                  (root/'bridge_paths.py', 'bridge_paths.py'),
                                  (root/'play_resolve.py', 'play_resolve.py'),
                                  (root/'bridge_local_http.py', 'bridge_local_http.py'),
                                  (root/'bridge_ledger.py', 'bridge_ledger.py'),
                                  (root/'venv/pyvenv.cfg', 'venv/pyvenv.cfg'),
                                  (root/'venv/Scripts/pythonw.exe', 'venv/Scripts/pythonw.exe'),
                                  (root/'assets/LocalBox.ico', 'assets/LocalBox.ico')]:
                    shutil.copy2(src, target / dest)
                for dll in (root/'desktop/runtime').glob('*.dll'):
                    shutil.copy2(dll, target/'desktop/runtime'/dll.name)
                (target/'douyin_data/Bridge.html').write_text(fixture_html(4), encoding='utf-8')
                args.desktop_exe = target/'LocalBox.exe'
            if args.desktop_exe:
                exe = args.desktop_exe.resolve()
                if exe.parent == Path(__file__).resolve().parent:
                    raise ValueError('Use an isolated host directory, never the live project root')
                with socket.socket() as sock:
                    sock.bind(('127.0.0.1', 0))
                    port = sock.getsockname()[1]
                started_at = time.time_ns()
                process = subprocess.Popen([str(exe), '--smoke-test', '--smoke-hold',
                                            '--debug-port=' + str(port)], cwd=exe.parent)
                http = build_opener(ProxyHandler({}))
                deadline = time.monotonic() + 45
                while True:
                    try:
                        with http.open(f'http://127.0.0.1:{port}/json/version', timeout=1):
                            break
                    except Exception:
                        assert process.poll() is None and time.monotonic() < deadline
                        time.sleep(.2)
                browser = pw.chromium.connect_over_cdp(f'http://127.0.0.1:{port}')
                context = browser.contexts[0]
                page = context.pages[0]
                page.wait_for_function('window.__bridgeSmokeResult != null')
                # The host still verifies ping/captures preview after publishing
                # the JS result. Finish that startup before routing fixture traffic.
                smoke = exe.parent / 'desktop' / 'smoke-result.json'
                deadline = time.monotonic() + 15
                while not smoke.exists() or smoke.stat().st_mtime_ns < started_at:
                    assert process.poll() is None and time.monotonic() < deadline
                    page.wait_for_timeout(100)
                assert json.loads(smoke.read_text(encoding='utf-8-sig'))['ok']
                origin = page.url
            else:
                browser = pw.chromium.launch(channel='msedge', headless=True,
                                             args=['--no-first-run'])
                context = browser.new_context(viewport={'width':1536, 'height':864})
                page = context.new_page()
                origin = ORIGIN
            context.add_init_script("window.osKeys=[];window.addEventListener('keydown',e=>osKeys.push({key:e.key,trusted:e.isTrusted}),true)")
            html = fixture_html(4)
            context.route('**/*', lambda r: r.fulfill(status=200,
                          content_type='text/html; charset=utf-8', body=html)
                          if r.request.url == origin else r.abort())
            page.on('pageerror', lambda e: errors.append(str(e)))
            page.goto(origin, wait_until='load')
            page.wait_for_selector('#grid .card')
            # The generated VP8 clip avoids headless canvas capture dropping frames.
            media_url = origin.rstrip('/') + '/keyboard-fixture.webm'
            fixture = Path(__file__).resolve().parent / 'test_fixtures' / 'playback_keyboard.webm'
            media_bytes = fixture.read_bytes()
            def serve_keyboard_media(route):
                headers = {'Accept-Ranges': 'bytes'}
                requested = route.request.headers.get('range')
                if requested and requested.startswith('bytes='):
                    first, last = requested.removeprefix('bytes=').split('-', 1)
                    start = int(first)
                    end = min(int(last) if last else len(media_bytes) - 1, len(media_bytes) - 1)
                    headers['Content-Range'] = f'bytes {start}-{end}/{len(media_bytes)}'
                    route.fulfill(status=206, content_type='video/webm', headers=headers,
                                  body=media_bytes[start:end + 1])
                else:
                    route.fulfill(content_type='video/webm', headers=headers, body=media_bytes)

            context.route(media_url, serve_keyboard_media)
            page.evaluate('''media => {
              window.keyboardMedia=media;
              // Keep production openPlay/playMedia/showVideo/onEnded and token gates.
              // Only the resolver transport, prefetch and logging are offline seams.
              ensurePreload=()=>{};clearPreload();_plog=()=>{};
              window.mediaEvents=[];
              for (const type of ['error','loadedmetadata','loadeddata']) document.addEventListener(type,e=>{
                const v=e.target; if(v.tagName==='VIDEO') mediaEvents.push([type,v.readyState,v.videoWidth,v.error?.message]);
              },true);
              window.delayedResolves=[];
              pingResolver=()=>Promise.resolve(true);resolverUp=true;
              resolveUrl=(id)=>window.deferKeys ? new Promise(resolve=>delayedResolves.push({id,resolve}))
                : Promise.resolve({ok:true,kind:'video',url:keyboardMedia});
              window.keyTransitions=[];
              for(const type of ['play','pause']) document.addEventListener(type,e=>{
                if(e.target.matches('#play video'))keyTransitions.push(type);
              },true);
              setTab('like');setMode('seq');
            }''', media_url)

            def check(name, ok, evidence=None):
                results.append(bool(ok))
                print(('PASS ' if ok else 'FAIL ') + name + ' ' + json.dumps(evidence), flush=True)

            def snap():
                return page.evaluate('''({open:playBox.classList.contains('on'),id:playId,
                  active:document.activeElement.id,paused:curVideo() && curVideo().paused,
                  transitions:keyTransitions.slice()})''')

            def ready():
                try:
                    page.wait_for_function('curVideo() && curVideo().readyState>=2 && curVideo().videoWidth===160', timeout=7000)
                except Exception:
                    print(page.evaluate('mediaEvents'), flush=True)
                    print('Media ready failed', snap(), page.locator('#plstat').text_content(), errors, flush=True)
                    raise
                page.evaluate('curVideo().pause()')
                page.wait_for_timeout(30)
                page.evaluate('keyTransitions=[]')

            def reset():
                page.evaluate("window.deferKeys=false;closePlay();setMode('seq');openPlay('300000001');setPlayerHud(true)")
                ready()

            def space(name, selector=None):
                if selector:
                    if selector in ('#plclose', '#plrot', '#pllink'):
                        page.evaluate('setPlayerMore(true)')
                    page.locator(selector).focus()
                page.wait_for_timeout(30)
                page.evaluate('keyTransitions=[]')
                before = snap()
                page.keyboard.press('Space')
                page.wait_for_timeout(50)
                after = snap()
                check(name, after['open'] and after['id'] == before['id'] and
                      after['paused'] is False and after['transitions'] == ['play'], after)
                if after['open']:
                    page.evaluate('curVideo().pause()')

            if process:
                import ctypes
                user32 = ctypes.windll.user32
                user32.GetForegroundWindow.restype = ctypes.c_void_p
                user32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
                callback = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

                def activate(hwnd, _):
                    pid = ctypes.c_ulong()
                    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                    if pid.value == process.pid and user32.IsWindowVisible(ctypes.c_void_p(hwnd)):
                        user32.SetForegroundWindow(ctypes.c_void_p(hwnd))
                    return True

                def focus_native_webview():
                    from ctypes import wintypes
                    user32.WindowFromPoint.argtypes = [wintypes.POINT]
                    user32.WindowFromPoint.restype = ctypes.c_void_p
                    user32.GetAncestor.argtypes = [ctypes.c_void_p, ctypes.c_uint]
                    user32.GetAncestor.restype = ctypes.c_void_p
                    user32.SetWindowPos.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int,
                                                  ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint]
                    handles = []

                    def collect(hwnd, _):
                        owner = ctypes.c_ulong()
                        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
                        if owner.value == process.pid and user32.IsWindowVisible(ctypes.c_void_p(hwnd)):
                            handles.append(hwnd)
                        return True

                    page.bring_to_front()
                    user32.EnumWindows(callback(activate), 0)
                    user32.EnumWindows(callback(collect), 0)
                    if not handles:
                        raise RuntimeError('No visible isolated Local Box window for the keyboard probe')
                    hwnd = ctypes.c_void_p(handles[0])
                    rect, cursor = wintypes.RECT(), wintypes.POINT()
                    user32.GetWindowRect(hwnd, ctypes.byref(rect))
                    user32.GetCursorPos(ctypes.byref(cursor))
                    point = wintypes.POINT((rect.left + rect.right) // 2, (rect.top + rect.bottom) // 2)
                    flags = 0x0013  # Keep position and size, and leave activation to the click.
                    user32.SetWindowPos(hwnd, ctypes.c_void_p(-1), 0, 0, 0, 0, flags)
                    try:
                        hit = user32.WindowFromPoint(point)
                        owner = ctypes.c_ulong()
                        user32.GetWindowThreadProcessId(user32.GetAncestor(hit, 2), ctypes.byref(owner))
                        if owner.value != process.pid:
                            raise RuntimeError('Isolated Local Box is not at the keyboard probe position')
                        user32.SetCursorPos(point.x, point.y)
                        user32.mouse_event(0x0002, 0, 0, 0, 0)
                        user32.mouse_event(0x0004, 0, 0, 0, 0)
                        page.wait_for_function('document.hasFocus()', timeout=2500)
                    finally:
                        user32.SetCursorPos(cursor.x, cursor.y)
                        user32.SetWindowPos(hwnd, ctypes.c_void_p(-2), 0, 0, 0, 0, flags)

                def press_native_key(vk):
                    owner = ctypes.c_ulong()
                    user32.GetWindowThreadProcessId(user32.GetForegroundWindow(), ctypes.byref(owner))
                    if owner.value != process.pid:
                        raise RuntimeError('Cannot deliver OS input safely: isolated Local Box is not foreground')
                    scan_code = user32.MapVirtualKeyW(vk, 0)
                    user32.keybd_event(vk, scan_code, 0, 0)
                    try:
                        page.wait_for_timeout(40)
                    finally:
                        user32.keybd_event(vk, scan_code, 2, 0)

                reset()
                focus_native_webview()
                ready()
                page.evaluate('setPlayerHud(false); focusPlayer()')
                for paused in [False, True]:
                    page.evaluate('osKeys=[]')
                    press_native_key(0x20)
                    try:
                        page.wait_for_function('expected => curVideo()?.paused === expected && '
                                               'osKeys.some(e=>e.key===\' \' && e.trusted)', arg=paused, timeout=2500)
                    except PlaywrightTimeoutError:
                        pass
                    state = snap()
                    keys = page.evaluate('osKeys')
                    check('OS Space '+('pauses' if paused else 'resumes')+' in native host',
                          state['open'] and state['paused'] is paused and
                          any(e['key'] == ' ' and e['trusted'] for e in keys), {'player':state, 'keys':keys})
            reset()
            page.click('#plnext')
            ready()
            check('next follows production path to third video', snap()['id'] == '300000002', snap())
            space('Space after next keeps dialog open and resumes exactly once')
            reset()
            space('Space on next toolbar button toggles media without navigation', '#plnext')
            if args.repro:
                print(f'RESULT {sum(results)}/{len(results)} passed', flush=True)
                return int(not all(results))

            for selector in ['#plprev', '#plclose', '#cplay', '#plmute', '#plrot', '#pllink', '#plbig']:
                reset()
                space('toolbar Space ' + selector, selector)
            reset()
            page.click('#plprev')
            ready()
            space('Space after previous')
            reset()
            page.evaluate('curVideo().currentTime=curVideo().duration-.15;curVideo().play()')
            page.wait_for_function("playId==='300000002'")
            ready()
            space('Space after real ended auto advance')
            reset()
            page.evaluate("curVideo().tabIndex=0;curVideo().focus()")
            space('Space with video focused')
            reset()
            page.evaluate("curVideo().controls=true;curVideo().focus()")
            space('Space with native controls enabled and video focused')
            # Tab reaches the UA shadow play button; trusted keyboard events are
            # retargeted to video, so cancellation must precede the UA default.
            page.evaluate('setPlayerMore(true)')
            page.locator('#plclose').focus()
            page.locator('#play video').focus()
            page.keyboard.press('Tab')
            space('Space inside native video control tab sequence')
            reset()
            page.keyboard.down('Space')
            for _ in range(6):
                page.keyboard.down('Space')
            page.keyboard.up('Space')
            page.wait_for_timeout(50)
            s = snap()
            check('held Space performs one transition', s['open'] and s['paused'] is False and s['transitions'] == ['play'], s)
            page.keyboard.press('Space')
            check('release rearms the next press', snap()['paused'] is True, snap())
            reset()
            page.evaluate('setPlayerMore(true)')
            page.locator('#plclose').focus()
            page.evaluate("window.releaseReached=false;document.getElementById('plclose').addEventListener('keyup',()=>releaseReached=true,{once:true})")
            page.keyboard.up('Space')
            check('standalone keyup neither clicks close nor toggles', snap()['open'] and snap()['paused'] is True and
                  page.evaluate('!releaseReached'), snap())
            page.keyboard.down('Space')
            page.locator('#plnext').focus()
            page.keyboard.up('Space')
            check('keyup after focus transfer cannot click next', snap()['id'] == '300000001' and snap()['open'], snap())
            reset()
            page.evaluate("window.deferKeys=true;stepPlay(1)")
            page.keyboard.press('Space')
            check('Space during pending next cannot close player', snap()['open'] and snap()['id']=='300000002', snap())
            page.evaluate('''() => {deferKeys=false;for(const p of delayedResolves.splice(0))
              p.resolve({ok:true,kind:'video',url:keyboardMedia});}''')
            ready()
            space('Space works after asynchronous next completes')
            for tag in ['input', 'textarea', 'div', 'select', 'range', 'checkbox']:
                reset()
                page.evaluate('''tag => {
                  document.getElementById('keyboardEdit')?.remove();
                  const e=document.createElement(tag==='range'||tag==='checkbox'?'input':tag);
                  e.id='keyboardEdit';
                  if(tag==='div')e.contentEditable='true';
                  if(tag==='select')e.innerHTML='<option>one</option><option>two</option>';
                  if(tag==='range'||tag==='checkbox')e.type=tag;
                  document.querySelector('#playerHud').append(e);e.focus();
                  window.keyDefault=null;e.addEventListener('keydown',ev=>keyDefault=ev.defaultPrevented);
                }''', tag)
                page.keyboard.press('Space')
                s = snap()
                check('preserve editing/control Space '+tag, s['open'] and s['paused'] is True and
                      page.evaluate('keyDefault===false'), s)
                page.locator('#keyboardEdit').evaluate('e=>e.remove()')
            reset()
            for combo in ['Control+Space', 'Alt+Space', 'Meta+Space', 'Shift+Space']:
                reset()
                page.evaluate('''() => {window.modifiedDefault=[];
                  window.observeModified=e=>{if(e.code==='Space')modifiedDefault.push(e.defaultPrevented);};
                  document.addEventListener('keydown',observeModified);
                  document.addEventListener('keyup',observeModified);}''')
                page.keyboard.press(combo)
                check('preserve browser defaults for '+combo, page.evaluate(
                    'modifiedDefault.length===2 && modifiedDefault.every(v=>!v)'), snap())
                page.evaluate("document.removeEventListener('keydown',observeModified);document.removeEventListener('keyup',observeModified)")
            reset()
            page.evaluate('''() => {window.imeDefault=[];for(const type of ['keydown','keyup']){
              const e=new KeyboardEvent(type,{key:' ',code:'Space',bubbles:true,cancelable:true,isComposing:true});
              document.getElementById('plclose').dispatchEvent(e);imeDefault.push(e.defaultPrevented);}}''')
            check('composition Space left to IME', page.evaluate('imeDefault.every(v=>!v)') and snap()['paused'] is True, snap())
            reset()
            page.bring_to_front()
            page.click('#plbig')
            page.wait_for_function('document.fullscreenElement===playBox')
            space('Space in player fullscreen', '#play video')
            page.keyboard.press('Escape')
            page.wait_for_function('!document.fullscreenElement && fullscreenPlayerElement === null')
            check('Escape exits fullscreen and closes playback', not snap()['open'] and page.evaluate('!curVideo()'), snap())
            reset()
            page.keyboard.press('f')
            page.wait_for_function('document.fullscreenElement===playBox')
            if process:
                focus_native_webview()
                page.evaluate('osKeys=[]')
                press_native_key(0x1B)
                try:
                    page.wait_for_function('!document.fullscreenElement && !fullscreenPlayerElement && !curVideo()', timeout=2500)
                except PlaywrightTimeoutError:
                    pass
                check('one physical Escape leaves fullscreen and closes playback',
                      not snap()['open'] and page.evaluate('!document.fullscreenElement && !fullscreenPlayerElement && !curVideo()'),
                      {'player':snap(), 'keys':page.evaluate('osKeys'), 'pageFocused':page.evaluate('document.hasFocus()')})
                if not page.evaluate('document.fullscreenElement'):
                    reset()
                    page.keyboard.press('f')
                    page.wait_for_function('document.fullscreenElement===playBox')
            page.evaluate('document.exitFullscreen()')
            page.wait_for_function('!document.fullscreenElement && !fullscreenPlayerElement && !curVideo()')
            check('native fullscreen exit closes playback even without a page key event', not snap()['open'], snap())
            reset()
            page.evaluate('curVideo().controls=true')
            # Native video fullscreen needs a real user gesture; drive it from a probe button.
            page.evaluate('''() => {const b=document.createElement('button');b.id='fsProbe';
              b.style.cssText='position:fixed;left:0;top:0;width:40px;height:40px;z-index:2147483000';
              b.onclick=()=>curVideo().requestFullscreen();document.body.append(b);}''')
            page.mouse.click(20, 20)   # raw click: actionability retries stall on the playing video
            page.evaluate("document.getElementById('fsProbe').remove()")
            page.wait_for_function("document.fullscreenElement?.tagName==='VIDEO'")
            page.evaluate('curVideo().pause()')
            page.wait_for_timeout(30)
            page.evaluate('keyTransitions=[];curVideo().focus()')
            space('Space in native video fullscreen')
            page.evaluate("stepPlay(1)")
            ready()
            check('native fullscreen video survives next', page.evaluate("document.fullscreenElement===curVideo()"))
            space('Space after native fullscreen next')
            page.keyboard.press('Escape')
            page.wait_for_function('!document.fullscreenElement')
            check('Escape closes native fullscreen playback', not snap()['open'] and page.evaluate('!curVideo()'), snap())
            reset()
            page.click('#plmore')
            page.locator('#plclose').focus()
            page.keyboard.press('Enter')
            check('Enter still activates close', not snap()['open'], snap())
            reset()
            page.click('#plmore')
            page.click('#plclose')
            check('mouse still closes', not snap()['open'])
            reset()
            page.keyboard.press('Escape')
            check('Escape still closes', not snap()['open'])
            page.evaluate('''() => {const b=document.createElement('button');b.id='outsideKeys';
              b.textContent='outside';window.outsideClicks=0;b.onclick=()=>outsideClicks++;
              document.body.append(b);b.focus();}''')
            page.keyboard.press('Space')
            check('closed player leaves normal button Space intact', page.evaluate('outsideClicks===1'))
            reset()
            space('close/reopen resets Space state')
            reset()
            page.keyboard.down('Space')
            page.evaluate('closePlay()')
            page.locator('#outsideKeys').focus()
            page.keyboard.up('Space')
            page.locator('#outsideKeys').focus()
            page.keyboard.press('Space')
            check('closing mid-key leaves no global interception', page.evaluate('outsideClicks>=2'))
            reset()
            space('reopen after interrupted key')
            page.evaluate('closePlay()')
            page.wait_for_function('!document.fullscreenElement && !fullscreenPlayerElement && !curVideo()')
            card = page.locator('#grid .card .shot-play').first
            card.focus()
            page.evaluate('window.deferKeys=true')
            card.press('Enter')
            page.wait_for_function('document.fullscreenElement===playBox && delayedResolves.length===1')
            check('library Enter requests player fullscreen before resolve', page.evaluate(
                'playerHud.hidden && document.activeElement===playerViewport && !curVideo()'))
            page.evaluate('''() => {deferKeys=false;for(const request of delayedResolves.splice(0))
              request.resolve({ok:true,kind:'video',url:keyboardMedia});}''')
            ready()
            check('initial controls and secondary panels are hidden', page.locator('#playerHud').is_hidden() and
                  page.locator('#playerMore').is_hidden() and page.locator('#commentsPanel').is_hidden())
            page.evaluate('setVolume(.6)')
            page.keyboard.press('m')
            check('M reveals the full HUD without muting', page.locator('#plctl').is_visible() and
                  page.locator('#playerTitle').is_visible() and page.locator('#plmore').is_visible() and
                  page.evaluate('!volMuted'))
            page.locator('#plmore').click()
            check('More shows panel within fullscreen root', page.locator('#playerMore').is_visible() and
                  page.evaluate('document.fullscreenElement.contains(playerMore)'))
            page.keyboard.press('Shift+M')
            check('Shift+M mutes without hiding controls', page.evaluate('volMuted && curVideo().muted && !playerHud.hidden && !playerMore.hidden'))
            page.keyboard.press('Shift+M')
            page.keyboard.press('m')
            check('M hides the whole HUD and returns focus to the stage', page.evaluate(
                'playerHud.hidden && !volMuted && document.activeElement===playerViewport'))
            page.keyboard.press('ArrowRight')
            ready()
            check('arrow switch keeps fullscreen and hidden HUD', page.evaluate(
                'document.fullscreenElement===playBox && playerHud.hidden') and
                page.evaluate('curVideo().dataset.aid===playId'))
            page.evaluate('showPill(123456)')
            check('library refresh notice stays hidden in clean fullscreen', page.locator('#play .fresh-pill.on').is_hidden())
            page.keyboard.press('m')
            check('revealed controls show the pending update', page.locator('#play .fresh-pill.on').is_visible())
            page.locator('#plfavorite').click()
            # 2026-12-13：收藏夹只剩一个「一条收藏夹」，按钮直接收入/移出，不再弹选择器
            check('favorite toggles the single collection without a picker',
                  page.evaluate("inOneClip(playId)") and page.locator('#play .clip-pick').count() == 0 and
                  page.locator('#plfavorite').get_attribute('aria-pressed') == 'true')
            check('favorite on shows filled icon and pop animation', page.evaluate('''() => {
              const b=document.getElementById('plfavorite'), on=b.querySelector('.fav-on'), off=b.querySelector('.fav-off');
              const s=getComputedStyle(b), br=b.getBoundingClientRect(), ir=on.querySelector('path').getBoundingClientRect();
              const cx=Math.abs((ir.left+ir.width/2)-(br.left+br.width/2));
              const cy=Math.abs((ir.top+ir.height/2)-(br.top+br.height/2));
              return b.classList.contains('fav-pop') && getComputedStyle(on).display!=='none' && getComputedStyle(off).display==='none' &&
                s.animationName==='favPop' && (on.querySelector('path')!==null) && cx<1 && cy<1;
            }'''))
            page.locator('#plfavorite').click()
            check('favorite toggles back out and keeps focus',
                  page.evaluate("!inOneClip(playId)") and snap()['active']=='plfavorite')
            check('favorite off restores outline icon', page.evaluate('''() => {
              const b=document.getElementById('plfavorite'), on=b.querySelector('.fav-on'), off=b.querySelector('.fav-off');
              return getComputedStyle(on).display==='none' && getComputedStyle(off).display!=='none';
            }'''))
            page.evaluate('hidePill()')
            page.keyboard.press('m')
            page.keyboard.press('f')
            page.wait_for_function('!document.fullscreenElement')
            check('F exits without closing or showing the HUD', snap()['open'] and page.locator('#playerHud').is_hidden())
            page.keyboard.press('f')
            page.wait_for_function('document.fullscreenElement===playBox')
            page.keyboard.press('Shift+Tab')
            check('Tab from clean view reveals and stays inside controls', page.evaluate(
                '!playerHud.hidden && playerHud.contains(document.activeElement)'),
                page.evaluate("({hud:playerHud.hidden, act:document.activeElement&&(document.activeElement.id||document.activeElement.className||document.activeElement.tagName)})"))
            page.keyboard.press('Escape')
            page.wait_for_function('!document.fullscreenElement && !curVideo()')
            page.wait_for_function('card => document.activeElement === card', arg=card.element_handle(), timeout=3000)
            check('one Escape returns to the library and restores card focus',
                  not snap()['open'] and card.evaluate('e=>document.activeElement===e'))
            page.evaluate('window.deferKeys=true')
            card.click()
            page.wait_for_function('document.fullscreenElement===playBox && playerHud.hidden && delayedResolves.length===1')
            page.keyboard.press('Escape')
            page.wait_for_function('!document.fullscreenElement')
            page.evaluate('''() => {deferKeys=false;for(const request of delayedResolves.splice(0))
              request.resolve({ok:true,kind:'video',url:keyboardMedia});}''')
            page.wait_for_function('card => document.activeElement === card', arg=card.element_handle(), timeout=3000)
            check('one Escape also returns immediately while media is resolving', not snap()['open'] and
                  page.evaluate('!curVideo()') and card.evaluate('e=>document.activeElement===e'))

            page.evaluate('''() => {
                setTab('fav');
                const row = document.querySelector('#grid .card[data-id="100000080"]');
                row.scrollIntoView({block:'center'});
                feedSync();
            }''')
            origin_card = page.locator('#grid .card[data-id="100000080"]')
            origin_play = origin_card.locator('.shot-play')
            origin_y = origin_card.evaluate('e => e.getBoundingClientRect().top')
            origin_view = page.evaluate('({y:scrollY,w:innerWidth,h:innerHeight})')
            origin_play.click()
            page.wait_for_function('document.fullscreenElement===playBox')
            ready()
            page.keyboard.press('ArrowRight')
            ready()
            during_view = page.evaluate("scrollBy({top:500,behavior:'instant'}); ({saved:playReturnView,y:scrollY,w:innerWidth,h:innerHeight})")
            page.keyboard.press('Escape')
            page.wait_for_function('!document.fullscreenElement && !curVideo()')
            origin_card.evaluate('e => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(() => requestAnimationFrame(resolve))))')
            returned_y = origin_card.evaluate('e => e.getBoundingClientRect().top')
            check('Escape restores the originating card row and highlight after advancing playback',
                  abs(returned_y - origin_y) <= 1 and origin_play.evaluate('e => document.activeElement === e') and
                  origin_card.evaluate("e => e.classList.contains('focus')"),
                  {'before': origin_y, 'after': returned_y, 'origin': origin_view, 'during': during_view,
                   'restored': page.evaluate('({y:scrollY,w:innerWidth,h:innerHeight,focus:ST[tab].focus,active:document.activeElement.outerHTML.slice(0,80)})')})
            page.evaluate("setTab('like')")
            reset()
            page.locator('#plmute').hover()
            page.locator('#vtrack').hover()
            page.locator('#vtrack').click(position={'x':10,'y':2})
            before_volume=page.evaluate('volLevel')
            page.keyboard.press('Space')
            check('focused volume slider Space still toggles playback without changing volume',
                  not snap()['paused'] and page.evaluate('volLevel')==before_volume)
            page.keyboard.press('ArrowRight')
            check('volume slider arrow adjusts volume without navigating', page.evaluate('volLevel')>before_volume and
                  snap()['id']=='300000001')
            page.evaluate('curVideo().pause()')
            page.wait_for_timeout(30)
            space('Space resumes playback after leaving volume slider', '#play .screen')
            page.locator('#ctrack').focus()
            page.keyboard.press('ArrowRight')
            check('progress slider arrow seeks without switching items',
                  page.evaluate("playId==='300000001' && Number(document.getElementById('ctrack').value)>0"))
            reset()
            page.evaluate('setPlaybackRate(1)')
            page.locator('#plspeed').focus()
            page.evaluate('setVolume(.5)')
            page.keyboard.press('ArrowUp')
            check('speed selector arrows adjust speed without changing volume', page.evaluate(
                "document.activeElement.id==='plspeed' && playbackRate===.75 && volLevel===.5"))
            for selector in ['.screen', '#plnext']:
                reset()
                page.evaluate('setVolume(.5)')
                page.locator('#play ' + selector).focus()
                page.keyboard.press('ArrowDown')
                check('down controls volume '+selector, page.evaluate('Math.abs(volLevel-.45)<1e-9') and snap()['id']=='300000001')
                page.keyboard.press('ArrowRight')
                ready()
                check('right switches video '+selector, snap()['id']=='300000002', snap())
                page.keyboard.press('ArrowLeft')
                ready()
                check('left switches video '+selector, snap()['id']=='300000001', snap())
            reset()
            page.evaluate("() => {window.imgArrowCalled=false;imgState={n:3,i:0};window.savedImgStep=imgStep;imgStep=()=>{imgArrowCalled=true;return true;};}")
            page.keyboard.press('ArrowRight')
            ready()
            check('gallery arrows switch items instead of images', snap()['id']=='300000002' and page.evaluate('!imgArrowCalled'), snap())
            page.evaluate('() => {imgStep=savedImgStep;}')
            page.evaluate('''() => {
                closePlay();
                window.savedGalleryResolver = resolveUrl;
                const colors = ['red', 'green', 'blue'];
                const urls = colors.map(color => 'data:image/svg+xml,' + encodeURIComponent(
                    `<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16"><rect width="16" height="16" fill="${color}"/></svg>`));
                window.galleryUrls = urls;
                resolveUrl = () => Promise.resolve({ok:true, kind:'album', url:urls[0], images:urls.map(url => ({url}))});
                openPlay('300000001');
                setPlayerHud(false);
            }''')
            page.wait_for_function("imgState?.i === 0 && screenBox().querySelector('img.vp')?.naturalWidth === 16", timeout=7000)
            page.evaluate('resolveUrl=savedGalleryResolver')

            def gallery_at(index):
                return page.evaluate('''index => playId === '300000001' && imgState?.i === index &&
                    screenBox().querySelector('img.vp')?.src === galleryUrls[index]''', index)

            check('gallery preloads only nearby photos in its current window',
                  page.evaluate('JSON.stringify(preSelf.els.map(img=>Number(img.dataset.index))) === "[1,2]"'))
            page.keyboard.press('a')
            check('gallery A stays on the first photo at the boundary', gallery_at(0))
            page.keyboard.press('d')
            check('gallery D shows the next photo with the HUD hidden', gallery_at(1) and page.evaluate('playerHud.hidden'))
            check('gallery replaces stale preload elements while turning', page.evaluate('''
                preSelf.els.length === 2 && preSelf.els.every(img => img.dataset.index !== '1') &&
                document.querySelectorAll('#prebox img').length === 2'''))
            page.keyboard.press('d')
            check('gallery D shows the last photo', gallery_at(2))
            page.keyboard.press('d')
            check('gallery D stays on the last photo at the boundary', gallery_at(2))
            page.keyboard.press('a')
            check('gallery A shows the previous photo', gallery_at(1))
            page.evaluate("const edit=document.createElement('textarea');edit.id='galleryEdit';screenBox().append(edit);edit.focus()")
            page.keyboard.type('ad')
            check('gallery shortcuts respect text editing', gallery_at(1) and page.locator('#galleryEdit').input_value() == 'ad')
            page.locator('#galleryEdit').evaluate('e => e.remove()')
            reset()
            page.evaluate("const e=document.createElement('textarea');e.id='arrowEdit';e.value='abc';document.querySelector('#playerHud').append(e);e.focus();e.setSelectionRange(1,1)")
            page.keyboard.press('ArrowLeft')
            check('text editing retains arrow cursor', page.evaluate("document.getElementById('arrowEdit').selectionStart===0") and snap()['id']=='300000001')
            page.locator('#arrowEdit').evaluate('e=>e.remove()')
            page.evaluate('closePlay()')
            before_grid=page.evaluate('JSON.stringify({focus:ST[tab].focus,batch:ST[tab].batch})')
            for key in ['ArrowLeft','ArrowRight','ArrowUp','ArrowDown']:
                page.keyboard.press(key)
            check('closed player arrows do not navigate features', before_grid==page.evaluate('JSON.stringify({focus:ST[tab].focus,batch:ST[tab].batch})'))
            page.keyboard.press('Escape')
            reset()
            page.keyboard.down('Space')
            page.evaluate("window.dispatchEvent(new Event('blur'));curVideo().pause()")
            page.wait_for_timeout(30)
            page.keyboard.up('Space')
            page.evaluate('keyTransitions=[]')
            space('window blur clears held key without stale activation')
            reset()
            page.evaluate('setPlayerHud(false)')
            check('retains preceding selector rate across switches', page.evaluate('curVideo().playbackRate === 0.75'))
            page.keyboard.press('x')
            check('step from 0.75 to normal speed', page.evaluate('curVideo().playbackRate === 1 && playerHud.hidden'))
            page.keyboard.press('x')
            check('clean playback speed shortcut', page.evaluate('curVideo().playbackRate === 1.25 && playerHud.hidden'))
            page.keyboard.press('a')
            page.keyboard.press('d')
            page.evaluate('setPlayerHud(true); setPlayerMore(true)')
            check('bookmark and loop controls', page.locator('#playerMarks .mark-jump').count() == 1 and page.locator('#playerMarks [data-mark=b]').is_enabled())
            check('frame controls and seek preview loaded once', all(page.locator(selector).count() == 1 for selector in ('#plpip', '#plsnapshot', '#player-seek-preview', '#playerKeys')))
            page.keyboard.press('c')
            check('clear loop shortcut', page.locator('#playerMarks [data-mark=b]').is_disabled())
            page.evaluate("closePlay();setTab('fav');clearSearch();render()")
            page.locator('#durationMenu summary').click(timeout=5000)
            check('advanced search panel', page.locator('#librarySearchPanel [data-field=year]').is_visible())
            page.locator('#durationMenu summary').click(timeout=5000)
            page.locator('#libraryOrganize').click(timeout=5000)
            page.select_option('#orgScope', 'like', timeout=5000)
            check('organizer selects one source', page.locator('.org-row').count() == 4)
            page.locator('#orgClose').click(timeout=5000)
            page.locator('#grid .au').first.click(timeout=5000)
            check('author page shows local works', page.locator('#libraryAuthor .la-work').count() > 0)
            page.keyboard.press('Escape')
            page.locator('#sidebarCatsAdd').click(timeout=5000)
            check('category suggestions and preview available', all(page.locator('#library-classify [data-lc='+key+']').is_visible() for key in ['suggest','preview']))
            page.keyboard.press('Escape')
            check_hud_idle(page, context, check, reset)
            if args.hud_evidence:
                capture_hud_evidence(page, context, args.hud_evidence, check)
            check('no runtime errors', not errors, errors)
            print(f'RESULT {sum(results)}/{len(results)} passed; host=' + ('WebView2' if args.desktop_exe else 'Edge'), flush=True)
            return int(not all(results))
        finally:
            if process:
                # Only close our isolated smoke process, never a user's instance.
                if process.poll() is None:
                    try:
                        page.evaluate("bridgeWindow('close')")
                        process.wait(timeout=12)
                    except Exception:
                        process.terminate()
                        process.wait(timeout=5)
            else:
                if 'browser' in locals():
                    browser.close()
            if staging:
                # WebView2 can briefly hold cache files after the host exits.
                for attempt in range(20):
                    try:
                        staging.cleanup()
                        break
                    except PermissionError:
                        if attempt == 19:
                            raise
                        time.sleep(.15)


if __name__ == '__main__':
    raise SystemExit(main())
