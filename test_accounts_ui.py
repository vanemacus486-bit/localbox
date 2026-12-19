"""Real Edge or native WebView2 + real local HTTP; only Douyin worker is synthetic.
No current profile, registry, library or account service is modified.
"""
import argparse
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from unittest.mock import patch
from urllib.request import Request, urlopen

from playwright.sync_api import sync_playwright
from bridge_accounts import Registry, Manager, atomic_json, prepare_page, read_json
from bridge_account_server import Handler
from bridge_local_http import BoundedHTTPServer
from bridge_private import prepare_local

ROOT = Path(__file__).resolve().parent
OUT = ROOT / '_runs' / 'accounts'
# Retain only synthetic reports and screenshots; account/profile state is temporary.

# The sole fake boundary is the remote login/sync process. Registry, HTTP auth,
# task locking, cancellation, worker isolation, page generation and navigation are real.
WORKER = '''import os, sys, time, json, subprocess
from pathlib import Path
sys.path.insert(0, ROOT_VALUE)
from bridge_accounts import atomic_json
from bridge_paths import HOME, DATA, PROFILE, ROOT, ACCOUNT
DATA.mkdir(parents=True, exist_ok=True)
scenario=json.loads((HOME/'scenario.json').read_text())
if sys.argv[1]=='login':
    atomic_json(DATA/'login-progress.json',{'phase':'opening','message':'正在准备合成登录窗口'})
    time.sleep(.25)
    if scenario.get('expired'):
        atomic_json(DATA/'login-error.json',{'error':'session_expired','message':'模拟：会话失效，请重新扫码'})
        sys.exit(1)
    if scenario.get('slow'):
        time.sleep(120)
    stage=DATA.parent/'.login-profile'
    stage.mkdir(parents=True,exist_ok=True)
    (stage/'synthetic-profile').write_text(scenario['uid'])
    atomic_json(Path(sys.argv[sys.argv.index('--result')+1]),{'uid':scenario['uid'],'sec_uid':'sec_'+scenario['uid'],'nickname':'测试账号 '+scenario['uid'],'staged_profile':True})
elif sys.argv[1]=='check':
    from bridge_accounts import Registry
    account=Registry(HOME).account(ACCOUNT)
    atomic_json(DATA/'account-session.json',{'account':ACCOUNT,'registered_identity':account['identity'],'state':'expired','checked_at':time.time(),'message':'模拟：登录已失效，请重新扫码'})
elif sys.argv[1]=='rebuild':
    subprocess.run([sys.executable,str(ROOT/'douyin_lib.py'),'--no-covers'],check=True,stdout=subprocess.DEVNULL)
else:
    state={'state':'running','kind':'favorites','pages':1,'received':2,'counts':{}}
    atomic_json(DATA/'account-sync.json',state)
    time.sleep(.3)
    if scenario.get('expired_sync'):
        from bridge_accounts import Registry
        account=Registry(HOME).account(ACCOUNT)
        atomic_json(DATA/'account-session.json',{'account':ACCOUNT,'registered_identity':account['identity'],'state':'expired','checked_at':time.time(),'message':'模拟：登录已失效，请重新扫码'})
        state.update(state='failed',message='模拟：登录已失效',error='session_expired')
        atomic_json(DATA/'account-sync.json',state)
        sys.exit(1)
    if scenario.get('fail_sync'):
        state.update(state='failed',message='模拟：网络中断，已保留进度',error='incomplete')
        atomic_json(DATA/'account-sync.json',state)
        sys.exit(1)
    if scenario.get('slow_sync'):
        time.sleep(120)
    rows=[{'aweme_id':('1000000' if scenario['uid']=='A' else '2000000')+str(i),'desc':'隔离合成作品 '+scenario['uid'],'author':'合成作者','author_uid':'100','cover':'','duration_ms':15000,'collect_window':'2026-01-01 ~ 2026-01-02','like_window':'2026-01-01 ~ 2026-01-02'} for i in range(1,3)]
    for kind in ['favorites','likes']:atomic_json(DATA/(kind+'.json'),rows)
    subprocess.run([sys.executable,str(ROOT/'douyin_lib.py'),'--no-covers'],check=True,stdout=subprocess.DEVNULL)
    state.update(state='complete',counts={'favorites':2,'likes':2})
    atomic_json(DATA/'account-sync.json',state)
'''


def free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


def stage_host(home):
    for directory in ['desktop/runtime', 'venv/Scripts', 'assets/frontend', 'temp']:
        (home / directory).mkdir(parents=True, exist_ok=True)
    built = ROOT / 'Bridge.exe'
    for source, dest in [(built, 'Bridge.exe'), (Path(str(built)+'.config'), 'Bridge.exe.config'),
                         (ROOT/'venv/pyvenv.cfg','venv/pyvenv.cfg'),
                         (ROOT/'venv/Scripts/pythonw.exe','venv/Scripts/pythonw.exe'),
                         (ROOT/'venv/Scripts/python.exe','venv/Scripts/python.exe'),
                         (ROOT/'assets/Bridge.ico','assets/Bridge.ico')]:
        shutil.copy2(source, home/dest)
    for source in (ROOT/'desktop/runtime').glob('*.dll'):
        shutil.copy2(source,home/'desktop/runtime'/source.name)
    for source in ROOT.glob('*.py'):
        shutil.copy2(source,home/source.name)
    for source in (ROOT/'assets/frontend').glob('*'):
        if source.is_file():shutil.copy2(source,home/'assets/frontend'/source.name)
    (home/'.bridge-isolated-test').write_text('synthetic account UI regression')


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--desktop',action='store_true');args=parser.parse_args()
    records=[];errors=[];process=None;browser=None
    with tempfile.TemporaryDirectory(prefix='Bridge-account-ui-') as tmp:
        home=Path(tmp);registry=Registry(home)
        out=OUT;out.mkdir(parents=True,exist_ok=True)
        worker=home/'fixture_worker.py';worker.write_text(WORKER.replace('ROOT_VALUE',repr(str(ROOT))),'utf-8')
        manager=Manager(registry,worker_script=worker)
        token=prepare_local(home)
        server=BoundedHTTPServer(('127.0.0.1',0),Handler,token=token);server.manager=manager
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        port=server.server_port
        scenario_path=home/'scenario.json'
        def scenario(**values):atomic_json(scenario_path,{'uid':'A',**values})
        scenario()
        # Every generated page uses this isolated controller, including after switching.
        with patch.dict(os.environ,{'BRIDGE_MANAGER_PORT':str(port)}):
            page_path=prepare_page(registry)
            try:
                with sync_playwright() as pw:
                    if args.desktop:
                        stage_host(home)
                        debug=free_port()
                        env=dict(os.environ,BRIDGE_MANAGER_PORT=str(port),TEMP=str(home/'temp'),TMP=str(home/'temp'))
                        process=subprocess.Popen([str(home/'Bridge.exe'),'--smoke-test','--smoke-hold','--account-test','--debug-port='+str(debug)],cwd=home,env=env)
                        deadline=time.monotonic()+45
                        while True:
                            try:
                                with urlopen(f'http://127.0.0.1:{debug}/json/version',timeout=1):break
                            except Exception:
                                assert process.poll() is None and time.monotonic()<deadline,'native host failed to start'
                                time.sleep(.2)
                        browser=pw.chromium.connect_over_cdp(f'http://127.0.0.1:{debug}')
                        context=browser.contexts[0]
                        deadline=time.monotonic()+20
                        while not context.pages:
                            assert time.monotonic()<deadline;time.sleep(.1)
                        page=context.pages[0]
                        page.wait_for_url('**/Bridge.html')
                        page.wait_for_function('window.__bridgeSmokeResult != null')
                        report=home/'desktop/smoke-result.json'
                        while not report.exists():page.wait_for_timeout(100)
                        assert read_json(report)['ok'],read_json(report)
                    else:
                        browser=pw.chromium.launch(channel='msedge',headless=True)
                        context=browser.new_context(viewport={'width':1280,'height':800})
                        page=context.new_page();page.goto(page_path.as_uri())
                    page.on('pageerror',lambda e:errors.append(str(e)))
                    commands=[]
                    page.on('request',lambda request:commands.append((request.url.rsplit('/',1)[-1],request.post_data_json)) if request.method=='POST' and '/accounts/' in request.url else None)
                    # Browser file mode simulates only the native reload message; native mode uses C#.
                    if not args.desktop:
                        def reload_binding(source):
                            selected=prepare_page(registry)
                            return selected.as_uri()
                        page.expose_binding('selectedPage',reload_binding)
                        context.add_init_script("window.chrome={webview:{postMessage:()=>window.selectedPage().then(url=>location.href=url)}}")
                        page.reload()
                    def check(name,ok,evidence=None):
                        records.append({'name':name,'passed':bool(ok),'evidence':evidence})
                        print(('PASS ' if ok else 'FAIL ')+name,flush=True)
                        assert ok,evidence
                    def state_is(value):
                        try:
                            page.wait_for_function("v=>document.getElementById('account-status').textContent.includes(v)",arg=value,timeout=20000)
                        except Exception:
                            task=manager.status()['task']
                            print('Status wait evidence: '+json.dumps({'expected':value,'visible':page.locator('#account-status').text_content(),
                                  'task':{key:task.get(key) for key in ['kind','state','code','message']}},ensure_ascii=False),flush=True)
                            raise
                    consumed_terminal=set()
                    def wait_task(state,kind=None):
                        deadline=time.monotonic()+20
                        while True:
                            task=manager.status()['task']
                            signature=(task.get('id'),task.get('kind'),task['state'])
                            terminal=state in ('complete','failed','cancelled','duplicate')
                            if task['state']==state and (not kind or task.get('kind')==kind) and (not terminal or signature not in consumed_terminal):
                                if terminal:consumed_terminal.add(signature)
                                return task
                            assert time.monotonic()<deadline,task
                            page.wait_for_timeout(100)
                    def settings():
                        page.locator('#account-guide-later').click() if page.locator('#account-guide').is_visible() else None
                        page.click('#setopen');page.click('[data-pane="accounts"].snavitem')
                    state_is('请选择账号')
                    check('cold install opens the local library without a modal or account command',page.locator('#account-guide').is_hidden() and not commands)
                    page.evaluate('updBtn.click()')
                    check('an explicit update can open the guide on cold install',page.locator('#account-guide-title').inner_text()=='欢迎使用 Local Box' and page.locator('#account-guide').is_visible())
                    check('guide distinguishes hidden/private from network failure','网络或登录失败' in page.locator('#account-guide-notice').inner_text())
                    check('new account CTA uses visible token styling',page.locator('#account-guide-login').evaluate("el=>{const s=getComputedStyle(el);return parseFloat(s.paddingLeft)>=12&&s.backgroundColor!=='rgba(0, 0, 0, 0)'&&s.borderTopStyle==='solid'}"))
                    check('unverified account uses yellow sync status',page.get_attribute('#syncStatus','data-state')=='warning')
                    scenario(slow=True)
                    page.click('#account-guide-login');wait_task('running','login')
                    page.wait_for_function("!document.getElementById('account-guide-status').textContent.includes('等待抖音官方扫码确认')")
                    check('opening login never claims QR is ready','二维码已就绪' not in page.locator('#account-guide-status').inner_text())
                    page.wait_for_function("document.getElementById('account-guide-cancel').disabled===false")
                    page.click('#account-guide-cancel');wait_task('cancelled')
                    check('QR cancellation releases task and permits retry',manager.process is None)
                    scenario(expired=True)
                    page.wait_for_function("document.getElementById('account-guide-login').disabled===false")
                    page.click('#account-guide-login');wait_task('failed')
                    state_is('会话失效')
                    check('failed task uses red sync status',page.get_attribute('#syncStatus','data-state')=='error')
                    check('expired login is recoverable and creates no account',registry.load()['accounts']==[])
                    scenario(fail_sync=True)
                    page.click('#account-guide-login');wait_task('failed','sync');state_is('网络中断')
                    # The worker can publish the network error one poll before the manager exits.
                    page.wait_for_selector('#account-guide-status[data-state="failed"]')
                    aid=registry.load()['active']
                    check('successful synthetic QR automatically starts full sync',bool(aid) and (registry.base(aid)/'.browser-profile/synthetic-profile').read_text()=='A')
                    check('login success remains visible independently after sync failure',
                          page.locator('#account-guide-login-result').is_visible() and
                          '登录成功' in page.locator('#account-guide-login-result').inner_text() and
                          '同步失败' in page.locator('#account-guide-status').inner_text(),
                          page.evaluate("({hidden:document.getElementById('account-guide').hidden,resultHidden:document.getElementById('account-guide-login-result').hidden,result:document.getElementById('account-guide-login-result').textContent,status:document.getElementById('account-guide-status').textContent})"))
                    page.reload()
                    page.wait_for_function("document.getElementById('account-status').textContent.includes('同步失败')")
                    check('login success and sync failure survive page reload',
                          '登录成功' in page.locator('#account-login-result').inner_text() and
                          manager.status()['task']['login_result']['state']=='success')
                    # Reload may select the newly registered account and leave the
                    # welcome dialog hidden; reopen only this synthetic guide.
                    page.evaluate("document.getElementById('account-guide').hidden=false")
                    scenario()
                    page.click('#account-guide-retry');wait_task('complete','sync');state_is('同步完成')
                    check('completed verified sync uses green status',page.get_attribute('#syncStatus','data-state')=='ready')
                    check('result shows actual received count and caveat','收藏 2 条' in page.locator('#account-guide-status').inner_text())
                    check('completed guide highlights only enter library',page.locator('#account-guide-login').is_hidden() and page.locator('#account-guide-retry').is_hidden() and page.locator('#account-guide-cancel').is_disabled() and page.locator('#account-guide-enter').is_visible())
                    page.screenshot(path=str(out/('native-result.png' if args.desktop else 'browser-result.png')))
                    page.click('#account-guide-enter')
                    page.wait_for_function('window.BRIDGE_ACCOUNT && window.BRIDGE_ACCOUNT.id!=="legacy"')
                    page.wait_for_selector('#grid .card')
                    check('enter library navigates actual selected account',aid in page.url)
                    command_count=len(commands)
                    state_is('同步完成')
                    page.wait_for_timeout(1600)
                    check('selected account opens with cards, no welcome, no startup sync/check',page.locator('#account-guide').is_hidden() and len(commands)==command_count)
                    manager.start('rebuild',aid);wait_task('complete','rebuild')
                    evidence_path=registry.base(aid)/'douyin_data'/'account-session.json'
                    evidence=read_json(evidence_path)
                    atomic_json(evidence_path,{**evidence,'checked_at':0})
                    page.reload();state_is('本页账号的本地库已重建')
                    page.wait_for_selector('#grid .card')
                    check('persisted rebuild with stale login evidence does not reopen welcome',page.locator('#account-guide').is_hidden() and len(commands)==command_count)
                    atomic_json(evidence_path,{**evidence,'checked_at':time.time()})
                    page.evaluate("localStorage.setItem('bridge.following.v1','[\"A_ONLY\"]')")
                    settings()
                    check('settings navigation contains only display maintenance and account',
                          page.locator('#setnav .snavitem').all_text_contents()==['显示','维护','账号'])
                    check('account heading is renamed', page.locator('#account-panel h3').inner_text()=='账号')
                    check('removed settings and empty groups do not remain',
                          page.locator('#set .pane[data-pane="browse"], #set .pane[data-pane="play"], #set .pane[data-pane="lib"], #setnav .sgroup, #account-update-help').count()==0)
                    page.click('#setnav [data-pane="display"]')
                    page.click('#themeseg [data-theme="light"]');page.click('#colseg [data-cols="6"]')
                    check('display theme and column controls still apply',
                          page.get_attribute('html','data-theme')=='light' and page.get_attribute('body','data-cols')=='6')
                    page.wait_for_timeout(300)
                    page.screenshot(path=str(out/('native-settings-display.png' if args.desktop else 'browser-settings-display.png')))
                    page.click('#themeseg [data-theme="auto"]');page.click('#colseg [data-cols=""]')
                    for removed in ['浏览','播放','分类与库']:
                        page.fill('#setsearch',removed)
                        check('removed settings search has no result: '+removed,
                              page.locator('#setnav .snavitem:visible').count()==0 and page.locator('#setnone').is_visible())
                    page.fill('#setsearch','账号')
                    check('account search selects renamed account pane',page.locator('#set .pane.on h3').all_text_contents()==['账号'])
                    page.fill('#setsearch','');page.click('#setnav [data-pane="misc"]')
                    check('maintenance includes personal data and the original ledger controls',
                          page.locator('#set .pane.on h3').all_text_contents()==['已移出（分类）', '个人数据'] and
                          page.locator('#excsum').is_visible() and page.locator('#exclist').count()==1)
                    page.wait_for_timeout(300)
                    page.screenshot(path=str(out/('native-settings-maintenance.png' if args.desktop else 'browser-settings-maintenance.png')))
                    page.click('#setnav [data-pane="accounts"]')
                    page.click('#account-add');wait_task('duplicate');state_is('账号已存在')
                    check('duplicate synthetic login never creates another account',len(registry.load()['accounts'])==1)
                    check('duplicate login offers existing library action',page.locator('#account-guide-enter').is_visible() and page.locator('#account-guide-enter').inner_text()=='进入已存在账号')
                    page.click('#account-guide-later')
                    scenario(uid='B',fail_sync=True)
                    page.click('#account-add');wait_task('failed','sync');state_is('网络中断')
                    state_is('任务账号：测试账号 B')
                    page.wait_for_function("!document.getElementById('account-guide-retry').hidden && !document.getElementById('account-guide-retry').disabled")
                    bid=registry.load()['active']
                    # Change registry selection independently: guide retry must follow its task B.
                    registry.select(aid)
                    scenario(uid='B')
                    page.click('#account-guide-retry');wait_task('complete','sync');state_is('同步完成')
                    check('guide retry binds task B even when active selection is A',commands[-1]==('sync',{'id':bid,'mode':'resume'}) and manager.status()['task']['account']==bid)
                    check('second account has independent durable profile',bid!=aid and (registry.base(bid)/'.browser-profile/synthetic-profile').read_text()=='B')
                    page.click('#account-guide-later')
                    check('later keeps A page and labels it A',page.evaluate('window.BRIDGE_ACCOUNT.id')==aid and '测试账号 A' in page.locator('#account-current').inner_text() and page.locator('#account-list').get_by_text('测试账号 A · 本页 · 当前登录已验证',exact=True).count()==1)
                    scenario(uid='A')
                    page.evaluate('updBtn.click()');wait_task('complete','sync');state_is('同步完成')
                    check('A top bar update posts A after B login',commands[-1]==('sync',{'id':aid,'mode':'incremental'}) and manager.status()['task']['account']==aid)
                    check('successful update does not cover the library',page.locator('#account-guide').is_hidden())
                    # Reverify B through its real row while A is still displayed.
                    scenario(uid='B')
                    page.locator('#account-list .account-row').filter(has_text='测试账号 B').get_by_role('button',name='重新扫码验证').click()
                    wait_task('complete','sync');state_is('任务账号：测试账号 B')
                    registry.select(aid)
                    page.wait_for_function("!document.getElementById('account-current').textContent.includes('待进入账号')")
                    page.click('#account-guide-enter')
                    page.wait_for_function('id=>window.BRIDGE_ACCOUNT.id===id',arg=bid)
                    check('account B does not inherit account A local following',page.evaluate("localStorage.getItem('bridge.following.v1')") is None)
                    page.evaluate("localStorage.setItem('bridge.following.v1','[\"B_ONLY\"]')")
                    settings()
                    scenario(uid='B',slow_sync=True)
                    page.click('#account-sync');wait_task('running','sync')
                    page.click('#account-guide-later')
                    check('switch controls disabled during sync',page.get_by_role('button',name='切换',exact=True).is_disabled())
                    page.click('#account-cancel');wait_task('cancelled')
                    page.wait_for_function("!document.querySelector('#account-list button:last-child').disabled")
                    page.get_by_role('button',name='切换',exact=True).click()
                    page.wait_for_function('id=>window.BRIDGE_ACCOUNT.id===id',arg=aid)
                    check('switch restores account A scoped following',page.evaluate("localStorage.getItem('bridge.following.v1')")=='["A_ONLY"]')
                    check('choice survives registry restart',Registry(home).account()['id']==aid)
                    a_rows=read_json(registry.base(aid)/'douyin_data/likes.json')
                    b_rows=read_json(registry.base(bid)/'douyin_data/likes.json')
                    check('cancelled B sync cannot write into A library',all(r['desc'].endswith('A') for r in a_rows) and all(r['desc'].endswith('B') for r in b_rows))
                    settings()
                    page.locator('#account-list .account-row').filter(has_text='测试账号 A').get_by_role('button',name='检查登录状态').click()
                    wait_task('complete','check');state_is('登录已失效')
                    check('expired session uses yellow sync status',page.get_attribute('#syncStatus','data-state')=='warning')
                    check('session expiry is visible in account row', '登录已失效' in page.locator('#account-list .account-row').filter(has_text='测试账号 A').inner_text())
                    check('session check posts explicit displayed account', commands[-1]==('check',{'id':aid}))
                    command_count=len(commands)
                    page.reload();state_is('登录已失效')
                    check('cached expiry does not interrupt launch or trigger a remote check',page.locator('#account-guide').is_hidden() and len(commands)==command_count)
                    scenario(fail_sync=True)
                    page.evaluate('updBtn.click()');wait_task('failed','sync');state_is('网络中断')
                    check('a new network failure with cached expiry does not prompt for login',page.locator('#account-guide').is_hidden())
                    scenario(expired_sync=True)
                    page.evaluate('updBtn.click()');wait_task('failed','sync')
                    page.wait_for_selector('#account-guide:not([hidden])')
                    check('confirmed expiry during a requested sync prompts to re-login',page.locator('#account-guide-title').inner_text()=='抖音登录已失效' and page.locator('#account-guide-login').is_visible())
                    page.click('#account-guide-later');page.reload();state_is('重新扫码登录后再更新')
                    check('a historical expired sync never reopens the login prompt',page.locator('#account-guide').is_hidden())
                    settings()
                    page.screenshot(path=str(out/('native-accounts.png' if args.desktop else 'browser-accounts.png')))
                    check('no real rendering JavaScript errors',errors==[],errors)
                    if process:
                        page.evaluate("window.bridgeWindow('close')")
                        code=process.wait(timeout=20)
                        check('native host closes cleanly',code==0,code)
                    else:browser.close();browser=None
            finally:
                if process and process.poll() is None:
                    subprocess.run(['taskkill','/PID',str(process.pid),'/T','/F'],capture_output=True)
                manager.close();server.shutdown();server.server_close()
                result={'mode':'native WebView2' if args.desktop else 'real Edge','remote':'synthetic worker; NO PHONE QR AUTHORIZATION','results':records,'errors':errors}
                atomic_json(out/('native-results.json' if args.desktop else 'browser-results.json'),result)
                print(json.dumps(result,ensure_ascii=False,indent=2),flush=True)
    return 0


if __name__=='__main__':raise SystemExit(main())
