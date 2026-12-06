"""Real Edge/WebView2 keyboard regression, synthetic data and decoded video only.
Run: venv/Scripts/python.exe test_playback_keyboard.py [--repro]
Run --desktop to stage a built host in a self-cleaning synthetic directory.
An already isolated host can also be supplied with --desktop-exe <path>.
No real library, profile, network media, or playback log is used.
"""
import argparse
import json
import os
from pathlib import Path
import shutil
import socket
import tempfile
import subprocess
import time
from urllib.request import build_opener, ProxyHandler

from playwright.sync_api import sync_playwright
from diagnostics_ui_interactions_offline import fixture_html, ORIGIN


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repro', action='store_true')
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
                for folder in ['desktop/runtime', 'venv/Scripts', 'douyin_data', 'assets', 'temp']:
                    (target / folder).mkdir(parents=True)
                built = root / 'Bridge.exe'
                for src, dest in [(built, 'Bridge.exe'), (Path(str(built)+'.config'), 'Bridge.exe.config'),
                                  (root/'bridge_private.py', 'bridge_private.py'),
                                  (root/'bridge_paths.py', 'bridge_paths.py'),
                                  (root/'venv/pyvenv.cfg', 'venv/pyvenv.cfg'),
                                  (root/'venv/Scripts/pythonw.exe', 'venv/Scripts/pythonw.exe'),
                                  (root/'assets/Bridge.ico', 'assets/Bridge.ico')]:
                    shutil.copy2(src, target / dest)
                for dll in (root/'desktop/runtime').glob('*.dll'):
                    shutil.copy2(dll, target/'desktop/runtime'/dll.name)
                (target/'douyin_data/Bridge.html').write_text(fixture_html(4), encoding='utf-8')
                args.desktop_exe = target/'Bridge.exe'
            if args.desktop_exe:
                exe = args.desktop_exe.resolve()
                if exe.parent == Path(__file__).resolve().parent:
                    raise ValueError('Use an isolated host directory, never the live project root')
                with socket.socket() as sock:
                    sock.bind(('127.0.0.1', 0))
                    port = sock.getsockname()[1]
                started_at = time.time_ns()
                env = os.environ.copy()
                if staging:
                    env['TEMP'] = env['TMP'] = str(exe.parent/'temp')
                process = subprocess.Popen([str(exe), '--smoke-test', '--smoke-hold',
                                            '--debug-port=' + str(port)], cwd=exe.parent, env=env)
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
            # Record an actual picture track in memory, with no binary fixture/artifact.
            media = page.evaluate('''async () => {
              const c=document.createElement('canvas'); c.width=160;c.height=90;
              const g=c.getContext('2d'), stream=c.captureStream(10), chunks=[];
              const rec=new MediaRecorder(stream,{mimeType:'video/webm;codecs=vp8'});
              rec.ondataavailable=e=>chunks.push(e.data);
              const done=new Promise(r=>rec.onstop=r);
              const draw=()=>{g.fillStyle='#243648';g.fillRect(0,0,160,90);};
              draw();rec.start();const timer=setInterval(draw,90);
              await new Promise(r=>setTimeout(r,1600));rec.stop();await done;
              clearInterval(timer);stream.getTracks().forEach(t=>t.stop());
              return await new Promise(resolve=>{const f=new FileReader();
                f.onload=()=>resolve(f.result);f.readAsDataURL(new Blob(chunks,{type:'video/webm'}));});
            }''')
            page.evaluate('''media => {
              window.keyboardMedia=media;
              // Keep production openPlay/playMedia/showVideo/onEnded and token gates.
              // Only the resolver transport, prefetch and logging are offline seams.
              ensurePreload=()=>{};clearPreload();_plog=()=>{};
              window.delayedResolves=[];
              pingResolver=()=>Promise.resolve(true);resolverUp=true;
              resolveUrl=(id)=>window.deferKeys ? new Promise(resolve=>delayedResolves.push({id,resolve}))
                : Promise.resolve({ok:true,kind:'video',url:keyboardMedia});
              window.keyTransitions=[];
              for(const type of ['play','pause']) document.addEventListener(type,e=>{
                if(e.target.matches('#play video'))keyTransitions.push(type);
              },true);
              setTab('like');setMode('seq');
            }''', media)

            def check(name, ok, evidence=None):
                results.append(bool(ok))
                print(('PASS ' if ok else 'FAIL ') + name + ' ' + json.dumps(evidence), flush=True)

            def snap():
                return page.evaluate('''({open:playBox.classList.contains('on'),id:playId,
                  active:document.activeElement.id,paused:curVideo() && curVideo().paused,
                  transitions:keyTransitions.slice()})''')

            def ready():
                page.wait_for_function('curVideo() && curVideo().readyState>=2 && curVideo().videoWidth===160')
                page.evaluate('curVideo().pause()')
                page.wait_for_timeout(30)
                page.evaluate('keyTransitions=[]')

            def reset():
                page.evaluate("window.deferKeys=false;closePlay();setMode('seq');openPlay('300000001')")
                ready()

            def space(name, selector=None):
                if selector:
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

                reset()
                page.bring_to_front()
                user32.EnumWindows(callback(activate), 0)
                page.wait_for_timeout(100)
                pid = ctypes.c_ulong()
                user32.GetWindowThreadProcessId(user32.GetForegroundWindow(), ctypes.byref(pid))
                if pid.value == process.pid and page.evaluate('document.hasFocus()'):
                    page.evaluate('osKeys=[]')
                    for paused in [False, True]:
                        user32.keybd_event(0x20, 0, 0, 0)
                        user32.keybd_event(0x20, 0, 2, 0)
                        page.wait_for_timeout(100)
                        s = snap()
                        check('OS Space '+('pauses' if paused else 'resumes')+' in native host',
                              s['open'] and s['paused'] is paused and page.evaluate(
                                  "osKeys.some(e=>e.key===' ' && e.trusted)"), s)
                else:
                    print('SKIP OS Space: isolated host is not foreground; input withheld; '
                          f'foreground_pid={pid.value}, test_pid={process.pid}', flush=True)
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
                  document.querySelector('#play .side').append(e);e.focus();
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
            page.wait_for_function('!!document.fullscreenElement')
            space('Space in screen fullscreen', '#play video')
            page.keyboard.press('Escape')
            page.wait_for_function('!document.fullscreenElement')
            check('Escape exits fullscreen before dialog', snap()['open'], snap())
            reset()
            page.evaluate('curVideo().controls=true')
            page.locator('#play video').click(position={'x':20,'y':20})
            page.locator('#play video').evaluate('v=>v.requestFullscreen()')
            page.wait_for_function("document.fullscreenElement?.tagName==='VIDEO'")
            page.evaluate('curVideo().pause()')
            page.wait_for_timeout(30)
            page.evaluate('keyTransitions=[];curVideo().focus()')
            space('Space in native video fullscreen')
            page.evaluate("stepPlay(1)")
            ready()
            check('native fullscreen video survives next', page.evaluate("document.fullscreenElement===curVideo()"))
            space('Space after native fullscreen next')
            page.evaluate('document.exitFullscreen()')
            page.wait_for_function('!document.fullscreenElement')
            reset()
            page.locator('#plclose').focus()
            page.keyboard.press('Enter')
            check('Enter still activates close', not snap()['open'], snap())
            reset()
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
            card = page.locator('#grid .card .shot-play').first
            card.focus()
            card.press('Enter')
            ready()
            check('initial dialog focus is still close', snap()['active']=='plclose', snap())
            page.keyboard.press('Tab')
            check('Tab remains inside playback dialog', page.evaluate('playBox.contains(document.activeElement)'))
            page.keyboard.press('Escape')
            check('close restores card keyboard focus', card.evaluate('e=>document.activeElement===e'))
            reset()
            page.locator('#vtrack').click(position={'x':10,'y':2})
            before_volume=page.evaluate('volLevel')
            space('volume seek does not steal subsequent Space')
            check('Space preserves volume after seek', page.evaluate('volLevel')==before_volume)
            reset()
            page.evaluate('setPlaybackRate(1)')
            page.locator('#plspeed').focus()
            page.evaluate('setVolume(.5)')
            page.keyboard.press('ArrowUp')
            check('speed selector arrows control volume instead of speed', page.evaluate("document.activeElement.id==='plspeed' && playbackRate===1 && Math.abs(volLevel-.55)<1e-9"))
            for selector in ['#plclose', '#plnext', '#plspeed', '#plcomments']:
                reset()
                page.evaluate('setVolume(.5)')
                page.locator(selector).focus()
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
            reset()
            page.evaluate("const e=document.createElement('textarea');e.id='arrowEdit';e.value='abc';document.querySelector('#play .side').append(e);e.focus();e.setSelectionRange(1,1)")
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
                staging.cleanup()


if __name__ == '__main__':
    raise SystemExit(main())
