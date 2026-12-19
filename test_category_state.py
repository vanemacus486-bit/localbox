"""Synthetic current-template category regressions. All network is intercepted.
Run: venv\\Scripts\\python.exe test_category_state.py
No real ledger, resolver, update, rebuild, or generated library is touched.
"""
import sys,json,re
from pathlib import Path
ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT))
from test_navigation_context import navigation_html,ORIGIN
from playwright.sync_api import sync_playwright
html=navigation_html()
m=re.search(r'const BATCH_META = (.*?);[^\n]*\n',html)
b=json.loads(m.group(1));ids=b['other'][0]['ids']
b['other']=[dict(name=f'other {i}',q='2026Q4',part=i+1,parts=3,count=len(ids[i*7:(i+1)*7]),ids=ids[i*7:(i+1)*7]) for i in range(3)]
html=html[:m.start(1)]+json.dumps(b)+html[m.end(1):]
# Instrument reload only in the disposable synthetic page, keeping source untouched.
html=html.replace('location.reload()', '(window.__reloads = (window.__reloads || 0) + 1)')
results=[]
def record(name,passed,evidence):
 results.append(dict(name=name,passed=bool(passed),evidence=evidence))
 print(('PASS ' if passed else 'FAIL ')+name+' '+json.dumps(evidence,ensure_ascii=False),flush=True)
with sync_playwright() as pw:
 br=pw.chromium.launch(channel='msedge',headless=True,args=['--no-first-run'])
 c=br.new_context(service_workers='block')
 c.route('**/*',lambda r:r.fulfill(status=200,content_type='text/html',body=html) if r.request.url==ORIGIN else r.abort())
 p=c.new_page()
 def reset():
  p.goto(ORIGIN);p.wait_for_selector('.card')
 reset()
 r=p.evaluate('''()=>{sessionStorage.setItem(SPOT,JSON.stringify({tab:'hot',catKey:'other',batch:2,sy:0}));const ok=restoreSpot();return {ok,catKey,batch:ST.hot.batch,focus:ST.hot.focus,first:visible()[0].aweme_id};}''')
 record('restore subcategory batch and valid focus',r['ok'] and r['batch']==2 and r['focus']==r['first'],r)
 reset()
 r=p.evaluate('''async()=>{window.__writes=[];window.fetch=(u,o)=>{__writes.push({url:u,body:o&&JSON.parse(o.body)});return Promise.resolve({json:()=>Promise.resolve({ok:false})})};setTab('hot');switchCatKey('other');const id=DATA.other[0].aweme_id;toast('removed',{id,undo:true});switchCatKey('hot');undoExclude();await Promise.resolve();return __writes;}''')
 record('undo uses originating subcategory after tab switch',r[0]['body']['tab']=='other',r)
 reset()
 r=p.evaluate('''()=>{playMedia=()=>{};ensurePreload=()=>{};window.__writes=[];window.fetch=(u,o)=>{__writes.push({url:u,body:o&&o.body});return Promise.resolve({json:()=>Promise.resolve({ok:false})})};setTab('hot');let id=DATA.hot[0].aweme_id;DATA.fav.push(DATA.hot[0]);openPlay(id);openAuthorMode();const mode={hidden:document.getElementById('plexc').hidden,authorMode:!!authorMode};document.getElementById('plexc').click();mode.writes=__writes;mode.remainsInCategory=!!IDX.hot[id];return mode}''')
 record('author mode hides exclusion and blocks programmatic click',r['hidden'] and r['authorMode'] and not r['writes'] and r['remainsInCategory'],r)
 reset()
 r=p.evaluate('''async()=>{window.__writes=[];let release;window.fetch=(u,o)=>{__writes.push({url:u,body:o&&JSON.parse(o.body)});return Promise.resolve({json:()=>new Promise(res=>{release=res;})})};setTab('hot');switchCatKey('other');const id=DATA.other[0].aweme_id;excCard(id);await Promise.resolve();switchCatKey('hot');release({ok:true,n:1});await new Promise(res=>setTimeout(res,0));return {origin:document.getElementById('toast').dataset.catKey,body:__writes[0].body}}''')
 record('late exclusion response keeps originating subcategory',r.get('origin')=='other' and r['body']['tab']=='other',r)
 reset()
 r=p.evaluate('''()=>{playMedia=()=>{};ensurePreload=()=>{};setTab('hot');DATA.fav.push(DATA.hot[0]);openPlay(DATA.hot[0].aweme_id);openAuthorMode();exitAuthorMode();return {mode:!!authorMode,hidden:document.getElementById('plexc').hidden}}''')
 record('leaving author mode restores exclusion affordance',not r['mode'] and not r['hidden'],r)
 reset()
 r=p.evaluate('''()=>{window.__reloads=0;playMedia=()=>{};ensurePreload=()=>{};setTab('hot');openPlay(DATA.hot[0].aweme_id);const NativeImage=Image;window.Image=class{constructor(){this.naturalWidth=101;this.naturalHeight=100;}set src(v){if(this.onload)this.onload();}};finishUpdate();window.Image=NativeImage;return {reloads:window.__reloads,playing:playBox.classList.contains('on')}}''')
 record('update completion defers reload while player is open',r['playing'] and r['reloads']==0,r)
 reset()
 r=p.evaluate('''async()=>{window.__reloads=0;setTab('hot');switchCatKey('other');setBatch(2);const NativeImage=Image;window.Image=class{constructor(){this.naturalWidth=101;this.naturalHeight=100;}set src(v){if(this.onload)this.onload();}};lastAct=0;finishUpdate();window.Image=NativeImage;await new Promise(r=>setTimeout(r,300));return {reloads:window.__reloads,spot:JSON.parse(sessionStorage.getItem(SPOT)||'null')}}''')
 record('update completion saves subcategory position before reload',r['reloads']==1 and r.get('spot') and r['spot']['catKey']=='other' and r['spot']['batch']==2,r)
 for uid,expected,label in [('uid-A',['a','c'],'UID merges renamed author without same-name collision'),('', ['d','e'],'missing UID matches only missing UID and same name')]:
  reset()
  r=p.evaluate('''async(uid)=>{setTab('hot');switchCatKey('hot');const row=(id,name,u)=>({aweme_id:id,author:name,author_uid:u,desc:'synthetic',cover:''});DATA.hot=[row('a','same','uid-A'),row('b','same','uid-B'),row('c','renamed','uid-A'),row('d','same',''),row('e',' same ',null),row('f','different','')];window.__writes=[];window.fetch=(u,o)=>{if(o&&o.body)__writes.push(JSON.parse(o.body));return Promise.resolve({json:()=>Promise.resolve({ok:false})})};askExcludeAuthor('same',uid);document.getElementById('m3go').click();await Promise.resolve();return {writes:__writes,remaining:DATA.hot.map(d=>d.aweme_id)}}''',uid)
  record(label,len(r['writes'])==1 and r['writes'][0]['ids']==expected and all(i not in r['remaining'] for i in expected) and len(r['remaining'])==6-len(expected),r)
 reset()
 r=p.evaluate('''()=>{setTab('hot');const id=DATA.hot[0].aweme_id;DATA.hot[0].author_uid='stable-uid';render();window.__authorArgs=null;askExcludeAuthor=(...args)=>{window.__authorArgs=args};document.querySelector('.card .manage-author').click();return {args:window.__authorArgs,uid:document.querySelector('.meta.auth .au').dataset.authorUid}}''')
 record('explicit author management passes stable UID',r.get('uid')=='stable-uid' and r.get('args') and r['args'][1]=='stable-uid',r)
 br.close()
out=ROOT / '_runs' / 'category_state_result.json'
out.parent.mkdir(exist_ok=True)
out.write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding='utf-8')
sys.exit(0 if all(r['passed'] for r in results) else 1)
