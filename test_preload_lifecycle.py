# -*- coding: utf-8 -*-
"""Controlled async preload lifecycle; no external requests or account data."""
import json
from playwright.sync_api import sync_playwright
from bridge_test_util import launch
from diagnostics_ui_interactions_offline import fixture_html

ORIGIN = 'http://bridge-preload.fixture.test/'

def main():
    failures = []
    errors = []
    html = fixture_html(600)
    with sync_playwright() as pw:
        browser = launch(pw)
        try:
            page = browser.new_page()
            page.on('pageerror', lambda e: errors.append(str(e)))
            page.route('**/*', lambda r: r.fulfill(status=200,content_type='text/html',body=html)
                       if r.request.url == ORIGIN else r.abort())
            def reset():
                page.goto(ORIGIN, wait_until='load')
                page.evaluate('''() => {
                    playMedia = () => {};
                    setMode('seq'); openPlay(DATA.fav[0].aweme_id);
                    window.__requests = [];
                    resolveUrl = id => new Promise(resolve => __requests.push({id,resolve}));
                    window.__complete = () => {
                        for (const r of __requests) r.resolve({ok:true,kind:'image',n:1,
                            images:[{url:'data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7'}]});
                        __requests = [];
                    };
                }''')
            cases = [
                ('pending preload does not repopulate after close', '''async () => {
                    ensurePreload(playId); const pending = __requests.length;
                    closePlay(); __complete();
                    await new Promise(r => setTimeout(r,0));
                    return {ok: pending > 0 && !preFwd && !preBwd && !preSelf &&
                        !document.querySelector('#prebox img,#prebox video,#prebox audio'),
                        pending, slots:!!(preFwd || preBwd || preSelf),
                        hiddenMedia:document.querySelectorAll('#prebox img,#prebox video,#prebox audio').length};
                }'''),
                ('clearPreload invalidates outstanding requests', '''async () => {
                    ensurePreload(playId); clearPreload(); __complete();
                    await new Promise(r => setTimeout(r,0));
                    return {ok: !preFwd && !preBwd, hasSlot:!!(preFwd||preBwd)};
                }'''),
                ('same entry reopened rejects old session preload', '''async () => {
                    const id = playId; ensurePreload(id); closePlay(); openPlay(id);
                    __complete(); await new Promise(r => setTimeout(r,0));
                    return {ok: !preFwd && !preBwd, hasSlot:!!(preFwd||preBwd)};
                }'''),
                ('live preload still populates before close', '''async () => {
                    ensurePreload(playId); __complete(); await new Promise(r => setTimeout(r,0));
                    const populated = !!preFwd; closePlay();
                    return {ok: populated && !preFwd && !preBwd &&
                        !document.querySelector('#prebox img,#prebox video,#prebox audio'),populated};
                }'''),
                ('older batch cannot overwrite newest preload', '''async () => {
                    ensurePreload(playId);
                    const old = __requests.shift();
                    ensurePreload(playId); __complete();
                    await new Promise(r => setTimeout(r,0));
                    const current = preFwd;
                    old.resolve({ok:true,kind:'image',images:[]});
                    await new Promise(r => setTimeout(r,0));
                    return {ok: !!current && preFwd === current, preservedNewest:preFwd===current};
                }'''),
                ('twenty close cycles leave no hidden media', '''async () => {
                    const id = playId;
                    for (let i=0;i<20;i++) {
                        openPlay(id); ensurePreload(id); closePlay(); __complete();
                        await new Promise(r => setTimeout(r,0));
                    }
                    const n=document.querySelectorAll('#prebox img,#prebox video,#prebox audio').length;
                    return {ok:n===0 && !preFwd && !preBwd && !preSelf, hiddenMedia:n};
                }'''),
            ]
            for name, script in cases:
                reset()
                result = page.evaluate(script)
                print(('PASS ' if result['ok'] else 'FAIL ')+name+' '+json.dumps(result))
                if not result['ok']: failures.append(name)
            print('Browser errors:',errors)
            if errors: failures.append('browser errors')
        finally:
            browser.close()
    return 1 if failures else 0

if __name__ == '__main__':
    raise SystemExit(main())
