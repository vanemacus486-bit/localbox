# -*- coding: utf-8 -*-
"""Offline current-template preload plan and media-kind transitions."""
import json
from playwright.sync_api import sync_playwright
from bridge_test_util import launch
from diagnostics_ui_interactions_offline import fixture_html
ORIGIN='http://bridge-plan.fixture.test/'
PIXEL='data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7'

def main():
    results=[];errors=[]
    with sync_playwright() as pw:
        browser=launch(pw)
        try:
            context=browser.new_context(service_workers='block');html=fixture_html(3)
            context.route('**/*',lambda r:r.fulfill(status=200,content_type='text/html',body=html) if r.request.url==ORIGIN else r.abort())
            page=context.new_page();page.on('pageerror',lambda e:errors.append(str(e)))
            cases=[
                ('first entry drops obsolete backward slot', '''async () => {
                    openPlay(DATA.like[1].aweme_id); setMode('loop');
                    __pending.splice(0).forEach(r=>r.resolve(__album));
                    await new Promise(r=>setTimeout(r,0));
                    openPlay(DATA.like[0].aweme_id); ensurePreload(playId);
                    return {ok:!preBwd,backward:preBwd&&preBwd.id};
                }'''),
                ('last entry drops obsolete forward slot', '''async () => {
                    openPlay(DATA.like[1].aweme_id); setMode('loop');
                    __pending.splice(0).forEach(r=>r.resolve(__album));
                    await new Promise(r=>setTimeout(r,0));
                    openPlay(DATA.like[2].aweme_id); ensurePreload(playId);
                    return {ok:!preFwd,forward:preFwd&&preFwd.id};
                }'''),
                ('video transition releases previous album self resources', '''() => {
                    const a=DATA.like[0].aweme_id,b=DATA.like[1].aweme_id;
                    openPlay(a);showImages(__album,a);
                    const old=preSelf,els=old.els.slice();
                    openPlay(b);showVideo({kind:'video',url:'/pending.mp4'},b);
                    return {ok:!preSelf&&els.every(e=>!e.isConnected&&!e.hasAttribute('src')),
                        self:preSelf&&preSelf.id,retained:els.filter(e=>e.isConnected).length};
                }'''),
                ('last album preserves own preload without neighbors', '''() => {
                    const id=DATA.like[2].aweme_id;setMode('seq');openPlay(id);showImages(__album,id);
                    return {ok:preSelf?.id===id,self:preSelf&&preSelf.id};
                }'''),
                ('mode switch preserves current album own preload', '''() => {
                    const id=DATA.like[1].aweme_id;openPlay(id);showImages(__album,id);
                    const old=preSelf;setMode('loop');
                    return {ok:!!old&&preSelf===old,self:preSelf&&preSelf.id};
                }'''),
                ('changing mode discards old in-flight plan', '''async () => {
                    openPlay(DATA.like[1].aweme_id);ensurePreload(playId);
                    const stale=__pending.splice(0);setMode('loop');
                    stale.forEach(r=>r.resolve(__album));await new Promise(r=>setTimeout(r,0));
                    return {ok:!preFwd&&!preBwd,stale:stale.length};
                }'''),
                ('new plan can populate both directions', '''async () => {
                    openPlay(DATA.like[1].aweme_id);setMode('loop');
                    __pending.forEach(r=>r.resolve(__album));await new Promise(r=>setTimeout(r,0));
                    return {ok:preFwd?.id===DATA.like[2].aweme_id&&preBwd?.id===DATA.like[0].aweme_id};
                }'''),
                ('closing still releases current album own preload', '''() => {
                    const id=DATA.like[1].aweme_id;openPlay(id);showImages(__album,id);
                    const els=preSelf.els.slice();setMode('loop');closePlay();
                    return {ok:!preSelf&&!preFwd&&!preBwd&&els.every(e=>!e.isConnected&&!e.hasAttribute('src'))};
                }'''),
                ('next album replaces previous own preload', '''() => {
                    const a=DATA.like[0].aweme_id,b=DATA.like[1].aweme_id;
                    openPlay(a);showImages(__album,a);const old=preSelf.els.slice();
                    openPlay(b);showImages(__album,b);
                    return {ok:preSelf?.id===b&&old.every(e=>!e.isConnected&&!e.hasAttribute('src'))};
                }'''),
            ]
            for name,script in cases:
                page.goto(ORIGIN,wait_until='load')
                page.evaluate('''(pixel)=>{
                    setTab('like');playMedia=()=>{};window.__pending=[];
                    resolveUrl=id=>new Promise(resolve=>__pending.push({id,resolve}));
                    window.__album={ok:true,kind:'image',url:pixel,n:1,images:[{url:pixel}]};
                }''',PIXEL)
                value=page.evaluate(script);results.append(value['ok'])
                print(('PASS ' if value['ok'] else 'FAIL ')+name+' '+json.dumps(value),flush=True)
            print('Browser errors:',errors)
        finally:browser.close()
    return 0 if all(results) and not errors else 1
if __name__=='__main__':raise SystemExit(main())
