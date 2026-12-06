# -*- coding: utf-8 -*-
"""Offline 27k-row search navigation work budget against actual template."""
import json
from playwright.sync_api import sync_playwright
from bridge_test_util import launch
from diagnostics_ui_interactions_offline import fixture_html
ORIGIN='http://bridge-search-work.fixture.test/'

def main():
    results=[]
    errors=[]
    with sync_playwright() as pw:
        browser=launch(pw)
        try:
            context=browser.new_context(service_workers='block')
            html=fixture_html(27000)
            context.route('**/*',lambda r:r.fulfill(status=200,content_type='text/html',body=html) if r.request.url==ORIGIN else r.abort())
            page=context.new_page()
            page.on('pageerror',lambda e:errors.append(str(e)))
            page.goto(ORIGIN,wait_until='load')
            page.evaluate('''() => {
                setTab('like'); window.__scans=0;
                for(const base of new Set(Object.values(DATA))) {
                    const native=base.filter;
                    base.filter=function(...args){__scans++;return native.apply(this,args);};
                }
            }''')
            page.click('#searchBtn')
            page.locator('#search').fill('fixture')
            page.wait_for_function("document.getElementById('grid').getAttribute('aria-busy') === 'false' && document.querySelectorAll('#grid .card').length === 300")
            before=page.evaluate('__scans')
            timing=[]
            for i in range(20):
                timing.append(page.evaluate('''() => {
                    const t=performance.now(); move(1); return performance.now()-t;
                }'''))
            result=page.evaluate('({scans:__scans,cards:document.querySelectorAll("#grid .card").length,focus:ST.like.focus})')
            result.update(before=before,nav_scans=result['scans']-before,p95_ms=sorted(timing)[18])
            ok=result['nav_scans']==0 and result['cards']==300 and result['focus']=='300000019'
            results.append(ok)
            print(('PASS ' if ok else 'FAIL ')+'twenty focus moves reuse identical search results '+json.dumps(result),flush=True)
            before=page.evaluate('__scans')
            page.locator('#snext').click()
            after=page.evaluate('({scans:__scans,focus:ST.like.focus,page:ST.like.spage})')
            ok=after['scans']==before and after['page']==1 and after['focus']=='300000300'
            results.append(ok)
            print(('PASS ' if ok else 'FAIL ')+'search pagination reuses query results '+json.dumps(after),flush=True)
            page.locator('#search').fill('no-fixture-match')
            page.wait_for_function("document.getElementById('grid').getAttribute('aria-busy') === 'false' && document.querySelectorAll('#grid .card').length === 0")
            value=page.evaluate('({cards:document.querySelectorAll("#grid .card").length,q:ST.like.q})')
            ok=value['cards']==0
            results.append(ok)
            print(('PASS ' if ok else 'FAIL ')+'query change invalidates results '+json.dumps(value),flush=True)
            checks=page.evaluate('''() => {
                setTab('hot');
                const a=hitAll('fixture'), same=hitAll('  FIXTURE  ');
                const removed=a[0].aweme_id;
                dropRow(removed);
                const after=hitAll('fixture');
                setTab('fav'); const other=hitAll('fixture');
                const pass={normalized:a===same, removal:after.length===a.length-1 && !after.some(d=>d.aweme_id===removed),
                    view:other.length===DATA.fav.length && other!==after};
                const original=DATA.fav;
                DATA.fav=original.slice(0,2);
                pass.source=hitAll('fixture').length===2;
                DATA.fav=original;
                pass.restore=hitAll('fixture').length===original.length;
                return pass;
            }''')
            for name,ok in checks.items():
                results.append(ok)
                print(('PASS ' if ok else 'FAIL ')+'cache invalidation '+name,flush=True)
            if errors: results.append(False)
            print('Browser errors:',errors)
        finally:
            browser.close()
    return 0 if all(results) else 1
if __name__=='__main__':raise SystemExit(main())
