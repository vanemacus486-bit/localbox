"""Synthetic Edge and isolated production Bridge.exe/WebView2 comment interaction tests.

Run: venv/Scripts/python.exe test_comments_ui.py [--desktop]
Never starts/stops the live resolver, edits real profiles, or requests real media.
"""
import argparse
import ctypes
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import time
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.request import ProxyHandler, build_opener

from playwright.sync_api import sync_playwright
from test_frontend_optimizations import fixture_html, ORIGIN

ROOT = Path(__file__).resolve().parent
OUTPUT = ROOT/'_runs/comments'


def exercise(page):
    checks = []
    def check(name, condition):
        assert condition, name
        checks.append(name)
    page.evaluate("""() => {
      ensurePreload=()=>{};clearPreload();_plog=()=>{};
      // Keep production openPlay/closePlay and events; media is an offline seam.
      playMedia=()=>{};
      window.commentRequests=[];window.commentQueue=[];
      const original=bridgeFetch;window.originalCommentBridgeFetch=original;
      bridgeFetch=(url, options)=> {
        if (!String(url).includes('/comments')) return original(url, options);
        const parsed=new URL(url);
        const record={path:parsed.pathname, id:parsed.searchParams.get('aweme_id'),
          cursor:parsed.searchParams.get('cursor'), parent:parsed.searchParams.get('comment_id'), signal:options.signal};
        commentRequests.push(record);
        // Intentionally ignore AbortSignal: late-response gates must work independently.
        return new Promise((resolve,reject)=>commentQueue.push({resolve,reject,record}));
      };
      window.answerComments=(data,status=200)=>commentQueue.shift().resolve({ok:status===200,json:async()=>data});
      window.sampleComment=(id,text='测试评论',replies=0)=>({id,text,author:'合成作者',likes:3,created_at:1700000000,location:'测试',reply_count:replies});
      window.commentPage=(rows,cursor='20',has_more=false)=>({ok:true,comments:rows,cursor,has_more});
      openPlay('100000000');
    }""")
    check('opening_player_does_not_fetch_comments', page.evaluate('commentRequests.length===0'))
    page.keyboard.press('m')
    page.locator('#commentsToggle').click()
    check('loading_and_single_request', page.evaluate("commentRequests.length===1 && document.querySelector('#commentsPanel [aria-busy]').getAttribute('aria-busy')==='true'"))
    page.evaluate("answerComments(commentPage([sampleComment('11','<img src=x onerror=alert(1)>\\n正文 & 安全',2)],'20',true))")
    page.wait_for_selector('[data-comment-id="11"]')
    check('safe_text_no_html_elements', page.locator('#commentsPanel .comment-text').first.inner_text().startswith('<img src=x'))
    check('no_injected_image_or_script', page.locator('#commentsPanel img,#commentsPanel script').count()==0)
    page.get_by_role('button', name='加载更多评论', exact=True).click()
    page.evaluate("answerComments(commentPage([sampleComment('11','重复'),sampleComment('12','第二页')],'40',true))")
    page.wait_for_selector('[data-comment-id="12"]')
    check('pagination_and_deduplication', page.locator('.comments-list > .comment').count()==2 and page.evaluate("commentRequests[1].cursor==='20'"))
    page.locator('.comment-reply-toggle').first.click()
    check('reply_request_is_bound_to_parent', page.evaluate("commentRequests.at(-1).parent==='11' && commentRequests.at(-1).path==='/comments/replies'"))
    page.evaluate("answerComments(commentPage([sampleComment('21','回复一')],'3',true))")
    page.wait_for_selector('[data-comment-id="21"]')
    page.get_by_role('button',name='更多回复',exact=True).click()
    page.evaluate("answerComments({ok:false,err:'net',msg:'private-response-must-not-render'})")
    page.get_by_role('button',name='重试回复',exact=True).wait_for()
    check('reply_error_retains_previous_rows', page.locator('[data-comment-id="21"]').count()==1 and 'private-response' not in page.locator('#commentsPanel').inner_text())
    page.get_by_role('button',name='重试回复',exact=True).click()
    check('reply_retry_preserves_cursor', page.evaluate("commentRequests.at(-1).cursor==='3'"))
    page.evaluate("answerComments(commentPage([sampleComment('22','回复二')],'4',false))")
    page.wait_for_selector('[data-comment-id="22"]')
    page.locator('.comment-reply-toggle').first.click()
    check('collapse_replies', page.locator('.comment-replies').first.is_hidden())
    page.locator('.comment-reply-toggle').first.click()
    check('reopen_replies_uses_loaded_page', page.evaluate('commentQueue.length===0'))
    page.get_by_role('button',name='加载更多评论',exact=True).click()
    page.evaluate("answerComments({ok:false,err:'cookie',msg:'private'})")
    page.get_by_role('button',name='重试评论',exact=True).wait_for()
    check('auth_failure_visible_without_upstream_body', '登录失效' in page.locator('#commentsPanel').inner_text() and page.locator('[data-comment-id="12"]').count()==1)
    page.get_by_role('button',name='重试评论',exact=True).click()
    check('retry_preserves_root_cursor', page.evaluate("commentRequests.at(-1).cursor==='40'"))
    page.evaluate("answerComments(commentPage([sampleComment('13','第三页')],'60',false))")
    page.wait_for_selector('[data-comment-id="13"]')
    check('terminal_page_hides_more', page.get_by_role('button',name='加载更多评论',exact=True).count()==0)
    # Comment controls retain native Space, letter keys, and scrolling.
    page.locator('#commentsToggle').focus(); page.keyboard.press('Space')
    check('space_collapses_comments_without_closing_player', page.locator('#commentsPanel').is_hidden() and page.locator('#play').evaluate("el=>el.classList.contains('on')"))
    page.keyboard.press('Enter')
    page.evaluate("answerComments(commentPage([sampleComment('14','键盘打开')],'0',false))")
    page.wait_for_selector('[data-comment-id="14"]')
    check('enter_opens_and_loads_comments', page.locator('#commentsPanel').is_visible())
    page.locator('#commentsPanel').focus()
    before=page.evaluate('[playId,volLevel,playMode]')
    for key in ('j','l'):
        page.keyboard.press(key)
    check('comment_letters_do_not_change_video_volume_or_mode',page.evaluate('[playId,volLevel,playMode]')==before)
    page.keyboard.press('ArrowDown')
    check('comment_arrow_down_preserves_volume', page.evaluate('volLevel')==before[1])
    # Switch with pending root and reply requests, including returning to the same ID.
    page.evaluate("openPlay('100000001')")
    check('switch_clears_old_rows', page.locator('.comments-list > .comment').count()==0)
    page.evaluate("openPlay('100000002');openPlay('100000001')")
    check('switch_aborts_requests', page.evaluate('commentRequests.at(-3).signal.aborted && commentRequests.at(-2).signal.aborted'))
    page.evaluate("answerComments(commentPage([sampleComment('90','过期A')],'0',false));answerComments(commentPage([sampleComment('91','过期B')],'0',false));answerComments(commentPage([sampleComment('31','当前作品',1)],'20',true))")
    page.wait_for_selector('[data-comment-id="31"]')
    check('late_response_same_id_generation_guard', page.locator('[data-comment-id="90"],[data-comment-id="91"]').count()==0)
    page.locator('.comment-reply-toggle').click()
    page.evaluate("openPlay('100000003');answerComments(commentPage([sampleComment('92','旧回复')],'0',false));answerComments(commentPage([],'20',true))")
    page.get_by_role('button',name='加载更多评论',exact=True).wait_for()
    check('late_reply_ignored_and_empty_intermediate_allowed', page.locator('[data-comment-id="92"]').count()==0)
    page.get_by_role('button',name='加载更多评论',exact=True).click()
    page.evaluate("answerComments(commentPage([],'20',true))")
    page.get_by_role('button',name='重试评论',exact=True).wait_for()
    check('stalled_cursor_is_retryable_error', '加载失败' in page.locator('#commentsPanel').inner_text())
    page.get_by_role('button',name='重试评论',exact=True).click()
    page.evaluate("closePlay();answerComments(commentPage([sampleComment('93','关闭后晚到')],'0',false))")
    page.wait_for_timeout(50)
    check('close_aborts_and_ignores_response', page.evaluate("commentRequests.at(-1).signal.aborted && !document.querySelector('[data-comment-id=\"93\"]')"))
    page.evaluate("openPlay('100000000')")
    page.keyboard.press('m')
    page.locator('#commentsToggle').click()
    page.evaluate("answerComments(commentPage([],'0',false))")
    page.wait_for_function("document.querySelector('#commentsPanel').textContent.includes('暂无评论')")
    check('empty_terminal_page', '暂无评论' in page.locator('#commentsPanel').inner_text())
    page.locator('#commentsToggle').click(); page.locator('#commentsToggle').click()
    page.evaluate("commentQueue.shift().reject(new Error('synthetic network failure'))")
    page.get_by_role('button',name='重试评论',exact=True).wait_for()
    check('transport_rejection_is_retryable', page.get_by_role('button',name='重试评论',exact=True).is_enabled())
    # Trigger the production timeout callback directly; no 45-second sleep.
    page.evaluate("""() => {
      window.commentOriginalTimer=window.setTimeout;window.commentTimeout=null;
      window.setTimeout=(fn,ms,...args)=>ms===45000?(window.commentTimeout=fn,-1):commentOriginalTimer(fn,ms,...args);
    }""")
    page.get_by_role('button',name='重试评论',exact=True).click()
    page.evaluate("""() => {
      commentTimeout();window.setTimeout=commentOriginalTimer;
      commentQueue.shift().reject(new DOMException('synthetic timeout','AbortError'));
    }""")
    page.wait_for_function("document.querySelector('#commentsPanel').textContent.includes('超时')")
    check('timeout_aborts_and_offers_retry', page.evaluate("commentRequests.at(-1).signal.aborted") and page.get_by_role('button',name='重试评论',exact=True).is_enabled())
    page.get_by_role('button',name='重试评论',exact=True).click()
    page.evaluate("answerComments(commentPage([sampleComment('41','合成评论用于原生展示',1)],'20',false))")
    page.wait_for_selector('[data-comment-id="41"]')
    if not page.evaluate('!!window.chrome?.webview'):
        page.set_viewport_size({'width':390,'height':844})
        page.locator('#plcomments').scroll_into_view_if_needed()
        check('narrow_panel_has_no_horizontal_overflow', page.evaluate("document.querySelector('#plcomments').scrollWidth<=document.querySelector('#plcomments').clientWidth+1"))
        page.set_viewport_size({'width':1440,'height':900})
    page.locator('#plcomments').scroll_into_view_if_needed()
    # Rebuilding focused rows restores a surviving comment control.
    page.locator('.comment-reply-toggle').focus()
    page.evaluate("openPlay('100000001')")
    check('switch_restores_focus_from_removed_comment',page.evaluate("document.activeElement.id==='commentsToggle'"))
    page.evaluate("answerComments(commentPage([sampleComment('61','焦点检查')],'0',false))")
    page.wait_for_selector('[data-comment-id="61"]')
    # Changing the page account invalidates rows and in-flight responses.
    page.evaluate("window.commentSavedAccount=window.BRIDGE_ACCOUNT;window.BRIDGE_ACCOUNT={managed:true,id:'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa',port:9021};openPlay('100000002');BRIDGE_ACCOUNT.id='bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb';answerComments(commentPage([sampleComment('62','旧账号评论')],'0',false))")
    page.wait_for_function("document.querySelector('#commentsPanel').textContent.includes('账号已变化')")
    check('account_change_discards_response_and_clears_rows',page.locator('.comments-list > .comment').count()==0)
    count=page.evaluate('commentRequests.length')
    page.locator('#commentsToggle').click();page.locator('#commentsToggle').click()
    check('account_change_blocks_requests_until_reopen',page.evaluate('commentRequests.length')==count)
    page.evaluate("window.BRIDGE_ACCOUNT=commentSavedAccount;openPlay('100000003');answerComments(commentPage([sampleComment('63','重新打开')],'0',false))")
    page.wait_for_selector('[data-comment-id="63"]')
    check('reopen_after_account_change_restores_loading',True)
    # Exercise the actual capability wrapper and CORS transport, without replacing
    # bridgeFetch. All nonfixture traffic remains blocked by the context route.
    requests=[]
    def transport(route):
        cors={'Access-Control-Allow-Origin':'*','Access-Control-Allow-Headers':'X-Bridge-Token','Access-Control-Allow-Methods':'GET, OPTIONS'}
        if route.request.method=='OPTIONS':
            return route.fulfill(status=204,headers=cors,body='')
        requests.append({'url':route.request.url,'token':route.request.headers.get('x-bridge-token')})
        return route.fulfill(status=200,headers=cors,content_type='application/json',body=json.dumps({
            'ok':True,'comments':[{'id':'51','author':'合成接口作者','text':'合成评论用于原生展示',
                                  'likes':2,'reply_count':0,'created_at':0,'location':''}],
            'cursor':'0','has_more':False}))
    page.route('**/comments?*',transport)
    page.evaluate("bridgeFetch=originalCommentBridgeFetch;openPlay('100000002')")
    page.wait_for_selector('[data-comment-id="51"]')
    check('production_fetch_sends_capability_and_current_id', len(requests)==1 and requests[0]['token']=='synthetic-offline' and 'aweme_id=100000002' in requests[0]['url'])
    page.locator('#plcomments').scroll_into_view_if_needed()
    page.locator('#commentsToggle').focus()
    arrow_before=page.evaluate('[playId,volLevel]')
    page.keyboard.press('ArrowRight')
    check('comment_arrow_right_retains_video',page.evaluate('playId')==arrow_before[0])
    page.keyboard.press('ArrowLeft')
    check('comment_arrow_left_retains_video',page.evaluate('playId')==arrow_before[0])
    page.locator('#plspeed').focus()
    page.evaluate('setVolume(.5);setPlaybackRate(1)')
    page.keyboard.press('ArrowUp')
    check('speed_focus_arrow_up_changes_only_speed',page.evaluate('volLevel===.5 && playbackRate===.75'))
    return checks


def run(desktop=False):
    OUTPUT.mkdir(parents=True, exist_ok=True)
    report={'mode':'native-webview2' if desktop else 'edge', 'synthetic_only':True, 'checks':[], 'pageerrors':[]}
    process=None; smoke_server=None; smoke_thread=None
    with tempfile.TemporaryDirectory(prefix='Bridge-comments-', dir=ROOT/'_runs') as directory, sync_playwright() as pw:
        home=Path(directory)
        try:
            html=fixture_html(4)
            if desktop:
                # The release smoke host hardcodes 9021. Reuse a valid listener
                # read-only, otherwise bind an in-process ping-only fixture. Never
                # terminate, replace or start a production resolver for this test.
                http=build_opener(ProxyHandler({}))
                try:
                    with http.open('http://127.0.0.1:9021/ping',timeout=1) as response:
                        ping=json.load(response)
                    assert ping.get('ok') and ping.get('pid')
                    report['smoke_ping']='existing-read-only'
                except OSError:
                    class SmokePing(BaseHTTPRequestHandler):
                        server_version='BridgePlay/1.0'
                        def log_message(self,*args): pass
                        def do_GET(self):
                            payload=json.dumps({'ok':True,'pid':os.getpid()}).encode()
                            self.send_response(200 if self.path.split('?')[0]=='/ping' else 404)
                            self.send_header('Access-Control-Allow-Origin','*')
                            self.send_header('Content-Type','application/json')
                            self.send_header('Content-Length',str(len(payload)))
                            self.end_headers();self.wfile.write(payload)
                    class ExclusiveSmokeServer(ThreadingHTTPServer):
                        allow_reuse_address=False
                        def server_bind(self):
                            if hasattr(socket,'SO_EXCLUSIVEADDRUSE'):
                                self.socket.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
                            super().server_bind()
                    smoke_server=ExclusiveSmokeServer(('127.0.0.1',9021),SmokePing)
                    smoke_thread=threading.Thread(target=smoke_server.serve_forever,daemon=True);smoke_thread.start()
                    report['smoke_ping']='temporary-ping-only'
                for folder in ['desktop/runtime','venv/Scripts','douyin_data','assets','temp']:
                    (home/folder).mkdir(parents=True)
                # Use the actual release executable, with external synthetic resources.
                for src,dest in [(ROOT/'Bridge.exe','Bridge.exe'), (ROOT/'Bridge.exe.config','Bridge.exe.config'),
                                 (ROOT/'bridge_private.py','bridge_private.py'), (ROOT/'bridge_paths.py','bridge_paths.py'),
                                 (ROOT/'venv/pyvenv.cfg','venv/pyvenv.cfg'),
                                 (ROOT/'venv/Scripts/pythonw.exe','venv/Scripts/pythonw.exe'), (ROOT/'assets/Bridge.ico','assets/Bridge.ico')]:
                    shutil.copy2(src, home/dest)
                for dll in (ROOT/'desktop/runtime').glob('*.dll'): shutil.copy2(dll,home/'desktop/runtime'/dll.name)
                (home/'douyin_data/Bridge.html').write_text(html,encoding='utf-8')
                with socket.socket() as sock: sock.bind(('127.0.0.1',0)); port=sock.getsockname()[1]
                env=os.environ.copy(); env['TEMP']=env['TMP']=str(home/'temp')
                process=subprocess.Popen([str(home/'Bridge.exe'),'--smoke-test','--smoke-hold','--debug-port='+str(port)],cwd=home,env=env)
                http=build_opener(ProxyHandler({})); deadline=time.monotonic()+45
                while True:
                    try:
                        with http.open(f'http://127.0.0.1:{port}/json/version', timeout=1): break
                    except Exception:
                        if process.poll() is not None or time.monotonic()>deadline:
                            startup_report=home/'desktop/smoke-result.json'
                            detail=startup_report.read_text(encoding='utf-8-sig') if startup_report.exists() else 'no smoke report'
                            raise RuntimeError('isolated WebView2 did not start: '+str(process.poll())+' '+detail)
                        time.sleep(.2)
                browser=pw.chromium.connect_over_cdp(f'http://127.0.0.1:{port}')
                context=browser.contexts[0]; page=context.pages[0]
                smoke=home/'desktop/smoke-result.json'; deadline=time.monotonic()+30
                while not smoke.exists():
                    if time.monotonic()>deadline: raise RuntimeError('isolated smoke result missing')
                    page.wait_for_timeout(100)
                result=json.loads(smoke.read_text(encoding='utf-8-sig'))
                assert result['ok'], 'isolated host startup failed'
                report['isolated_host_startup_ok']=True
                origin=page.url
            else:
                browser=pw.chromium.launch(channel='msedge',headless=True)
                context=browser.new_context(viewport={'width':1440,'height':900}); page=context.new_page(); origin=ORIGIN
            context.route('**/*',lambda route: route.fulfill(status=200,content_type='text/html; charset=utf-8',body=html) if route.request.url==origin else route.abort())
            page.on('pageerror',lambda error: report['pageerrors'].append(str(error)))
            page.goto(origin,wait_until='load'); page.wait_for_selector('#grid .card')
            report['checks']=exercise(page)
            assert not report['pageerrors'], report['pageerrors']
            page.screenshot(path=str(OUTPUT/('native.png' if desktop else 'edge.png')))
            report['ok']=True
        except Exception as error:
            report['ok']=False; report['error']=str(error)
            raise
        finally:
            if process:
                # Send WM_CLOSE only to windows belonging to this isolated process.
                callback=ctypes.WINFUNCTYPE(ctypes.c_bool,ctypes.c_void_p,ctypes.c_void_p)
                def close(hwnd, extra):
                    pid=ctypes.c_ulong(); ctypes.windll.user32.GetWindowThreadProcessId(ctypes.c_void_p(hwnd),ctypes.byref(pid))
                    if pid.value==process.pid: ctypes.windll.user32.PostMessageW(ctypes.c_void_p(hwnd),0x0010,0,0)
                    return True
                ctypes.windll.user32.EnumWindows(callback(close),0)
                try: process.wait(timeout=15)
                except subprocess.TimeoutExpired: process.terminate(); process.wait(timeout=10)
            else:
                try: browser.close()
                except UnboundLocalError: pass
            if smoke_server:
                smoke_server.shutdown();smoke_server.server_close();smoke_thread.join(5)
            startup=home/'desktop/smoke-result.json'
            if startup.exists():
                report['host_smoke']=json.loads(startup.read_text(encoding='utf-8-sig'))
            (OUTPUT/('native.json' if desktop else 'edge.json')).write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({'ok':report['ok'],'mode':report['mode'],'checks':len(report['checks']),'pageerrors':report['pageerrors']},ensure_ascii=False))


if __name__=='__main__':
    parser=argparse.ArgumentParser(); parser.add_argument('--desktop',action='store_true')
    run(parser.parse_args().desktop)
