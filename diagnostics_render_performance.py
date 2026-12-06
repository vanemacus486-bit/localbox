# -*- coding: utf-8 -*-
"""Synthetic-only current frontend assets + disposable real Edge render feedback loop.
Run: .\\venv\\Scripts\\python.exe diagnostics_render_performance.py
No production imports, account files, persistent profile, or real network access.
Timing is descriptive: no invented latency budget. Nonzero means a structural
contract failed. --probe-nav-cache only changes this disposable page, never source.
"""
import argparse
import hashlib
import json
import math
import statistics
import time
from pathlib import Path

from playwright.sync_api import sync_playwright
from bridge_frontend import load_template

ROOT = Path(__file__).resolve().parent
ORIGIN = 'http://bridge-render.fixture.test/'
BOOT = "if (!restoreSpot()) { focusFirst(); render(); }"
INSTRUMENT = r"""
window.__rp={calls:{},html:{},samples:[]};
for(const name of ['render','buildNav','buildStrip','paintCatTabs','navIndex']){
 const original=window[name];
 if(typeof original!=='function') throw new Error('Missing current function '+name);
 window[name]=function(...args){
  const t=performance.now();
  try{return original.apply(this,args)}finally{
   const r=__rp.calls[name]||(__rp.calls[name]={count:0,ms:0});r.count++;r.ms+=performance.now()-t;
  }
 };
}
const nativeHTML=Object.getOwnPropertyDescriptor(Element.prototype,'innerHTML');
Object.defineProperty(Element.prototype,'innerHTML',{
 get:nativeHTML.get,set:function(value){
  if(['grid','sYears','sQuarters','strip','catTabsInner'].includes(this.id)){
   const r=__rp.html[this.id]||(__rp.html[this.id]={writes:0});
   r.writes++;
  }
  return nativeHTML.set.call(this,value);
 },configurable:true,enumerable:nativeHTML.enumerable
});
window.__settle=()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(()=>resolve(performance.now()))));
window.__measure=async(action)=>{
 __rp.calls={};__rp.html={};
 const oldCard=document.querySelector('#grid .card');
 const oldNav=document.querySelector('#sYears button');
 const oldCat=document.querySelector('#catTabsInner button');
 const start=performance.now();
 if(action==='same-render') render();
 else setTab(action,false);
 const syncEnd=performance.now();
 const frameEnd=await __settle();
 return {action,sync_js_ms:syncEnd-start,to_two_raf_ms:frameEnd-start,
  post_sync_to_two_raf_ms:frameEnd-syncEnd,calls:JSON.parse(JSON.stringify(__rp.calls)),
  html:JSON.parse(JSON.stringify(__rp.html)),cards:document.querySelectorAll('#grid .card').length,
  focus_count:document.querySelectorAll('#grid .card.focus').length,
  retained_card:oldCard===document.querySelector('#grid .card'),
  retained_year:oldNav===document.querySelector('#sYears button'),
  retained_cat:oldCat===document.querySelector('#catTabsInner button'),tab};
};
"""
# A deliberately local hypothesis probe, not a production recommendation:
# cache only navigation nodes for an exactly equal metadata/state signature.
PROBE = r"""
for(const [name,ids] of [['buildNav',['sYears','sQuarters']]]){
 const real=window[name],cache=new Map();
 window[name]=function(...args){
  const key=JSON.stringify(name==='paintCatTabs'?[catKey,CAT_META]:[viewKey(),ST[tab].batch,BATCH_META[viewKey()]]);
  const boxes=ids.map(id=>document.getElementById(id));
  if(cache.has(key)){
   const saved=cache.get(key);
   boxes.forEach((box,i)=>{box.replaceChildren(...saved[i].nodes);box.style.display=saved[i].display});
   const r=__rp.calls[name]||(__rp.calls[name]={count:0,ms:0});r.cache_hits=(r.cache_hits||0)+1;
   return;
  }
  const result=real.apply(this,args);
  cache.set(key,boxes.map(box=>({nodes:Array.from(box.childNodes),display:box.style.display})));
  return result;
 };
}
"""


def fixture_html(size, batch_size, probe, visible_limit=0):
    source = load_template().replace('<script src="bridge-auth.js"></script>', '<script>window.BRIDGE_AUTH="synthetic-offline";</script>')
    template = source
    def rows(n, prefix):
        return [dict(aweme_id=f'{prefix}{i:08d}', desc=f'fixture 中文 标题 {i}',
                     author=f'fixture-author-{i % 50}', author_uid=str(10000 + i % 50),
                     cover='', url='', dur=15, create_time=1700000000-i,
                     publish='2026-11-01', window='2026Q4', kind='video', digg=i,
                     hit=['fixture', '中文']) for i in range(n)]
    data = {k:rows(size if k=='like' else batch_size,str(i+1))
            for i,k in enumerate(['fav','hot','like','bin','cat_fixture'])}
    batches = {k:[dict(name=f'fixture batch {j//batch_size+1}',q='2026Q4',
                       part=j//batch_size+1,parts=math.ceil(len(items)/batch_size),
                       count=len(items[j:j+batch_size]),ids=[d['aweme_id'] for d in items[j:j+batch_size]])
                    for j in range(0,len(items),batch_size)] for k,items in data.items()}
    replacements = {'__DATA__':json.dumps(data,ensure_ascii=False), '__BATCHES__':json.dumps(batches),
                    '__CATS__':json.dumps({k:dict(label=k,hint='synthetic',terms=[],count=batch_size)
                                           for k in ['hot','cat_fixture']}),
                    '__PROTOCOL__':json.dumps('fixture:no-op'),'__BUILD__':'0',
                    '__SNAPSHOT__':'synthetic-render','__FAVICON__':'','__MARK__':''}
    for key,value in replacements.items(): template=template.replace(key,value)
    if template.count(BOOT)!=1: raise RuntimeError('Current HTML boot anchor changed')
    # Start first-screen measurement on the large library, without changing source.
    limit_probe=(f'const realVisible=visible; visible=function(...args){{return realVisible.apply(this,args).slice(0,{visible_limit});}};' if visible_limit else '')
    template=template.replace(BOOT,INSTRUMENT+(PROBE if probe else '')+limit_probe+"\ntab='like';\n"+BOOT)
    render_slice=source[source.index('function paintCatTabs(){'):source.index("document.addEventListener('keydown', e => {",source.index('function render(){'))]
    return template,hashlib.sha256(source.encode()).hexdigest(),hashlib.sha256(render_slice.encode()).hexdigest()


def metrics(cdp):
    return {r['name']:r['value'] for r in cdp.send('Performance.getMetrics')['metrics']}


def delta(before,after):
    names=['LayoutDuration','RecalcStyleDuration','ScriptDuration','TaskDuration','LayoutCount','RecalcStyleCount']
    return {k:round((after.get(k,0)-before.get(k,0))*(1000 if k.endswith('Duration') else 1),3) for k in names}


def summarize(samples):
    result={}
    for key in ['sync_js_ms','to_two_raf_ms','post_sync_to_two_raf_ms','python_total_ms']:
        values=sorted(s[key] for s in samples)
        if values: result[key]={'median':round(statistics.median(values),3),'p95':round(values[math.ceil(.95*len(values))-1],3),'min':round(values[0],3),'max':round(values[-1],3)}
    result['n']=len(samples)
    for name in ['render','buildNav','buildStrip','paintCatTabs','navIndex']:
        result[name]={'calls':sum(s['calls'].get(name,{}).get('count',0) for s in samples),
                      'total_ms':round(sum(s['calls'].get(name,{}).get('ms',0) for s in samples),3),
                      'cache_hits':sum(s['calls'].get(name,{}).get('cache_hits',0) for s in samples)}
    for key in ['LayoutDuration','RecalcStyleDuration','ScriptDuration','TaskDuration','LayoutCount','RecalcStyleCount']:
        values=[s['cdp'][key] for s in samples]
        result['cdp_'+key+'_median']=round(statistics.median(values),3) if values else None
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--size',type=int,default=27000)
    parser.add_argument('--batch-size',type=int,default=600)
    parser.add_argument('--cold-runs',type=int,default=3)
    parser.add_argument('--cycles',type=int,default=5)
    parser.add_argument('--probe-nav-cache',action='store_true')
    parser.add_argument('--visible-limit',type=int,default=0,help='Disposable-page probe: limit visible cards without changing batch metadata')
    parser.add_argument('--report',help='Append compact raw evidence to a round-specific Markdown report')
    args=parser.parse_args()
    if min(args.size,args.batch_size,args.cold_runs,args.cycles)<1: parser.error('counts must be positive')
    if args.visible_limit<0: parser.error('--visible-limit must be nonnegative')
    html,sha,render_sha=fixture_html(args.size,args.batch_size,args.probe_nav_cache,args.visible_limit)
    expected_cards=min(args.size,args.batch_size,args.visible_limit or args.batch_size)
    blocked,errors,cold,samples={ },[],[],[]
    checks=[]
    with sync_playwright() as pw:
        launch=time.perf_counter()
        browser=pw.chromium.launch(channel='msedge',headless=True,args=['--no-first-run','--disable-background-networking'])
        launch_ms=(time.perf_counter()-launch)*1000
        context=browser.new_context(viewport={'width':1536,'height':864},service_workers='block')
        def route_request(route):
            if route.request.url==ORIGIN:
                route.fulfill(status=200,content_type='text/html; charset=utf-8',body=html)
            elif route.request.resource_type=='image' and route.request.url.startswith(ORIGIN+'covers/'):
                # Synthetic local SVG avoids asynchronous broken-cover replacement noise.
                route.fulfill(status=200,content_type='image/svg+xml',body='<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16"><rect width="16" height="16" fill="#555"/></svg>')
            else:
                key=route.request.url.split(':',1)[0]+':'+route.request.resource_type
                blocked[key]=blocked.get(key,0)+1
                route.abort()
        context.route('**/*',route_request)
        for _ in range(args.cold_runs):
            page=context.new_page()
            page.on('pageerror',lambda e: errors.append(str(e)))
            cdp=context.new_cdp_session(page)
            cdp.send('Performance.enable')
            before=metrics(cdp)
            started=time.perf_counter()
            page.goto(ORIGIN,wait_until='load')
            page.evaluate('() => __settle()')
            wall=(time.perf_counter()-started)*1000
            after=metrics(cdp)
            entry=page.evaluate("""() => ({calls:__rp.calls,html:__rp.html,cards:document.querySelectorAll('#grid .card').length,
             tab,focus_count:document.querySelectorAll('#grid .card.focus').length,
             navigation:performance.getEntriesByType('navigation')[0].toJSON(),
             paints:performance.getEntriesByType('paint').map(x=>({name:x.name,startTime:x.startTime}))})""")
            entry.update(python_navigation_to_two_raf_ms=round(wall,3),cdp=delta(before,after))
            cold.append(entry)
            if len(cold)<args.cold_runs: page.close()
        def measure(action,group):
            before=metrics(cdp)
            started=time.perf_counter()
            row=page.evaluate('(action)=>__measure(action)',action)
            row['python_total_ms']=(time.perf_counter()-started)*1000
            after=metrics(cdp)
            row.update(cdp=delta(before,after),group=group)
            samples.append(row)
            return row
        for _ in range(args.cycles):
            for action in ['fav','like','hot','like']: measure(action,'roundtrip')
        for _ in range(args.cycles): measure('like','same-tab')
        for _ in range(args.cycles): measure('same-render','unchanged-render')
        # Smallest exact reproduction of redundant DOM work: unchanged state + one render.
        measure('hot','setup')
        for _ in range(args.cycles): measure('same-render','unchanged-hot-render')
        checks.append(dict(name='large-library boot has one render and one visible batch',passed=all(r['tab']=='like' and r['cards']==expected_cards and r['calls']['render']['count']==1 for r in cold)))
        checks.append(dict(name='switch retains single focus and correct card count',passed=all(r['cards']==expected_cards and r['focus_count']==1 for r in samples)))
        checks.append(dict(name='same-tab selection performs no render or grid replacement',passed=all(not r['calls'] and not r['html'] and r['retained_card'] for r in samples if r['group']=='same-tab')))
        checks.append(dict(name='browser runtime errors absent',passed=not errors))
        report={'browser':browser.version,'source_sha256':sha,'render_source_sha256':render_sha,'synthetic_like_rows':args.size,'visible_batch_rows':args.batch_size,
                'visible_limit':args.visible_limit,'like_batch_count':math.ceil(args.size/args.batch_size),
                'mode':'navigation-node-cache-hypothesis-probe' if args.probe_nav_cache else ('visible-card-limit-hypothesis-probe' if args.visible_limit else 'baseline'),
                'isolation':'AST literal only; disposable nonpersistent Edge context; route intercept before navigation; all nonfixture requests aborted',
                'browser_launch_ms':round(launch_ms,3),'cold':cold,'groups':{g:summarize([s for s in samples if s['group']==g]) for g in ['roundtrip','same-tab','unchanged-render','unchanged-hot-render']},
                'samples':samples,'checks':checks,'blocked_request_counts':blocked,'errors':errors,
                'units':'All Duration deltas and *_ms in milliseconds. CDP durations overlap JS and must not be added. Two rAF is a frame boundary proxy, not proof of compositor presentation. Python total includes protocol scheduling; launch is separate. Cold runs are new documents, not cold OS caches.',
                'budgets':'No arbitrary latency thresholds; structural assertions only. Compare distributions on same machine.'}
        browser.close()
    if args.report:
        destination=(ROOT / args.report).resolve()
        if destination.parent!=ROOT / 'docs' or 'round-6-render' not in destination.name or destination.suffix!='.md':
            parser.error('--report must target docs/*round-6-render*.md')
        compact={k:v for k,v in report.items() if k!='samples'}
        compact['representative_samples']={g:next(s for s in samples if s['group']==g) for g in report['groups']}
        with destination.open('a',encoding='utf-8') as handle:
            handle.write('\n\n## Raw evidence: '+report['mode']+' / batch '+str(args.batch_size)+'\n\n```json\n'+json.dumps(compact,ensure_ascii=False,indent=2)+'\n```\n')
    print(json.dumps(report,ensure_ascii=False,indent=2),flush=True)
    passed=sum(c['passed'] for c in checks)
    print(f'RESULT {passed}/{len(checks)} structural checks passed; mode={report["mode"]}',flush=True)
    return 0 if passed==len(checks) else 1


if __name__=='__main__':
    raise SystemExit(main())
