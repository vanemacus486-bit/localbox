# -*- coding: utf-8 -*-
"""Offline Edge; current template, original showVideo through openPlay."""
import argparse
import json
from playwright.sync_api import sync_playwright
from bridge_test_util import launch
from bridge_frontend import load_template
ORIGIN='http://127.0.0.1:19876/'

def fixture_html():
    html=load_template().replace('<script src="bridge-auth.js"></script>', '<script>window.BRIDGE_AUTH="synthetic-offline";</script>')
    rows=[dict(aweme_id=k,desc='fixture '+k,author='synthetic',author_uid='10000',cover='',url='',dur=2,create_time=1700000000,win='2026Q4',kind='video') for k in ('A','B')]
    data=dict(fav=rows,like=[],hot=[],bin=[])
    batches={k:[dict(name='fixture',q='2026Q4',part=1,parts=1,count=len(v),ids=[d['aweme_id'] for d in v])] if v else [] for k,v in data.items()}
    replacements={'__DATA__':json.dumps(data),'__BATCHES__':json.dumps(batches),'__CATS__':json.dumps({'hot':{'label':'fixture','hint':'synthetic','terms':[]}}),'__PROTOCOL__':json.dumps('fixture:no-op'),'__BUILD__':'0','__SNAPSHOT__':'fixture','__FAVICON__':'','__MARK__':''}
    for old,new in replacements.items():html=html.replace(old,new)
    return html

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--minimal',action='store_true',help='one A-to-B transition')
    parser.add_argument('--no-preload',action='store_true',help='isolate preload scheduler at its boundary')
    options=parser.parse_args()
    results=[];errors=[]
    def record(name,ok,evidence):
        results.append(bool(ok));print(('PASS ' if ok else 'FAIL ')+name+' '+json.dumps(evidence,ensure_ascii=False),flush=True)
    with sync_playwright() as pw:
        browser=launch(pw,args=['--no-first-run','--autoplay-policy=no-user-gesture-required'])
        try:
            context=browser.new_context(service_workers='block');html=fixture_html()
            def route(r):
                if r.request.url==ORIGIN:r.fulfill(status=200,content_type='text/html; charset=utf-8',body=html)
                else:r.abort()
            context.route('**/*',route)
            page=context.new_page();page.on('pageerror',lambda e:errors.append(str(e)));page.goto(ORIGIN)
            page.evaluate('''async () => {
                const canvas=document.createElement('canvas');canvas.width=64;canvas.height=64;
                const g=canvas.getContext('2d'),stream=canvas.captureStream(10);
                const rec=new MediaRecorder(stream,{mimeType:'video/webm;codecs=vp8'}),chunks=[];
                rec.ondataavailable=e=>chunks.push(e.data);const done=new Promise(r=>rec.onstop=r);rec.start();
                for(let i=0;i<12;i++){g.fillStyle=i%2?'#f00':'#00f';g.fillRect(0,0,64,64);await new Promise(r=>setTimeout(r,100));}
                rec.stop();await done;stream.getTracks().forEach(t=>t.stop());
                window.__url=URL.createObjectURL(new Blob(chunks,{type:'video/webm'}));
                const fetch0=window.fetch;window.fetch=(url,opt)=>{
                  if(String(url).includes('/ping'))return Promise.resolve(new Response('{}'));
                  if(String(url).includes('/resolve?'))return Promise.resolve(new Response(JSON.stringify({ok:true,kind:'video',url:__url,h:64})));
                  return fetch0(url,opt);};
                window.__logs=[];const plog=_plog;_plog=function(ev,data){__logs.push({ev,...data});return plog(ev,data);};
                document.addEventListener('keydown',e=>{if(e.key==='z')window.__fsPromise=__video.requestFullscreen().then(()=>true,e=>String(e));});
                playMode='loop';volMuted=true;
            }''')
            if options.no_preload:page.evaluate('ensurePreload=()=>{}')
            page.evaluate("openPlay('A')")
            page.wait_for_function('document.querySelector("#play video")?.videoWidth===64')
            page.evaluate('window.__video=document.querySelector("#play video");__video.pause()')
            cdp=context.new_cdp_session(page)
            def listeners():
                return cdp.send('Runtime.evaluate',{'expression':'getEventListeners(__video).playing.length','includeCommandLineAPI':True,'returnByValue':True})['result']['value']
            initial=listeners();page.keyboard.press('z')
            fullscreen_result=page.evaluate('async()=>window.__fsPromise?await __fsPromise:null')
            native=page.evaluate('document.fullscreenElement===__video')
            if not native:
                record('native fullscreen required',False,dict(result=fullscreen_result))
                print('RESULT 0/1 passed; native fullscreen failed; no simulated fallback',flush=True)
                return 1
            print('FULLSCREEN native requestFullscreen',flush=True)
            def state():
                return page.evaluate('''() => ({id:playId,aid:__video.dataset.aid,same:screenBox().querySelector('video')===__video,fullscreen:document.fullscreenElement===__video,width:__video.videoWidth,ready:__video.readyState,paused:__video.paused,status:document.querySelector('#plstat').textContent})''')
            record('initial decoded video',page.evaluate('__video.videoWidth===64 && __video.readyState>=2'),state())
            for target in (('B',) if options.minimal else ('B','A')):
                page.evaluate('(id)=>openPlay(id)',target)
                page.wait_for_function('(id)=>__video.dataset.aid===id && !__video.paused && __video.readyState>=2',arg=target)
                page.evaluate('__video.pause()')
                record('same video reused '+target,page.evaluate('screenBox().querySelector("video")===__video && document.fullscreenElement===__video'),state())
                count=listeners();record('playing listeners bounded '+target,count==initial,dict(initial=initial,current=count))
                page.evaluate('''() => {
                    __logs.length=0;window.__statCalls=0;const stat=setStat;
                    setStat=function(...args){__statCalls++;return stat(...args);};
                    try {__video.dataset.stallAt=String(Date.now()-1000);__video.dispatchEvent(new Event('playing'));}
                    finally {setStat=stat;}
                }''')
                record('normal playing runs once '+target,page.evaluate('__statCalls===1'),dict(calls=page.evaluate('__statCalls')))
                recover=page.evaluate('__logs.filter(x=>x.ev==="recover")')
                record('recovery current '+target,len(recover)==1 and recover[0]['id']==target,recover)
                record('normal playing status '+target,page.evaluate('document.querySelector("#plstat").textContent.includes("64p") && __video.style.visibility!=="hidden"'),state())
                page.evaluate('''() => {
                    __logs.length=0;window.__trustedPlaying=null;
                    __video.addEventListener('playing',e=>{__trustedPlaying=e.isTrusted},{once:true});
                    __video.dataset.stallAt=String(Date.now()-1000);__video.click();
                }''')
                page.wait_for_function('__trustedPlaying!==null && !__video.paused')
                native_recover=page.evaluate('({trusted:__trustedPlaying,logs:__logs.filter(x=>x.ev==="recover")})')
                record('native playing recovery '+target,native_recover['trusted'] and len(native_recover['logs'])==1 and native_recover['logs'][0]['id']==target,native_recover)
                page.evaluate('__video.pause()')
            page.evaluate('__video.click()');page.wait_for_function('!__video.paused')
            record('click resumes',not page.evaluate('__video.paused'),state())
            page.evaluate('__video.click()');record('click pauses',page.evaluate('__video.paused'),state())
            print('ERRORS '+json.dumps(errors),flush=True)
            print('RESULT '+str(sum(results))+'/'+str(len(results))+' passed',flush=True)
        finally:browser.close()
    return 0 if all(results) and not errors else 1

if __name__=='__main__':raise SystemExit(main())
