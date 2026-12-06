# -*- coding: utf-8 -*-
r"""Offline recovery races against current HTML; no production-function patching.
Run: .\venv\Scripts\python.exe test_recovery_races.py
Only resolver/timer/fixtures are controlled. No decoding/resource-release claims.
"""
import json
import sys
from playwright.sync_api import sync_playwright
from diagnostics_ui_interactions_offline import fixture_html, ORIGIN

HOOKS = r"""() => {
  window.__recovery = {pending: [], timers: new Map(), seq: 900000};
  const nativeFetch = window.fetch.bind(window);
  window.fetch = (input, options) => {
    const url = new URL(typeof input === 'string' ? input : input.url, location.href);
    if (url.pathname !== '/resolve') return nativeFetch(input, options);
    return new Promise((resolve, reject) => {
      __recovery.pending.push({id:url.searchParams.get('aweme_id'), fresh:url.searchParams.get('fresh') === '1',
        resolve: payload => resolve(new Response(JSON.stringify(payload), {status:200,headers:{'Content-Type':'application/json'}})), reject});
    });
  };
  const nativeSet = window.setTimeout.bind(window), nativeClear = window.clearTimeout.bind(window);
  window.setTimeout = (fn, ms, ...args) => {
    if (ms !== 15000) return nativeSet(fn, ms, ...args);
    const key = ++__recovery.seq;
    __recovery.timers.set(key, () => fn(...args)); return key;
  };
  window.clearTimeout = key => {
    if (__recovery.timers.has(key)) __recovery.timers.delete(key); else nativeClear(key);
  };
  window.__fireRecoveryTimer = () => {
    const pair = [...__recovery.timers.entries()].at(-1);
    if (!pair) throw Error('watchdog timer missing');
    __recovery.timers.delete(pair[0]); pair[1]();
  };
}"""


def main():
    results = []
    errors = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel='msedge', headless=True, args=['--no-first-run'])
        context = browser.new_context(viewport={'width': 1536, 'height': 864}, service_workers='block')
        html = fixture_html(2)
        held = []
        def route_request(route):
            if route.request.url == ORIGIN:
                route.fulfill(status=200, content_type='text/html; charset=utf-8', body=html)
            elif route.request.resource_type == 'media':
                held.append(route)
            elif '/ping' in route.request.url:
                route.fulfill(status=200, content_type='application/json', body='{}', headers={'Access-Control-Allow-Origin': '*'})
            else:
                route.abort()
        context.route('**/*', route_request)
        page = context.new_page()
        page.on('pageerror', lambda err: errors.append(str(err)))
        a = '300000000'
        def settle():
            page.evaluate('() => new Promise(r => setTimeout(r, 0))')
        def deliver(aid, fresh=False, outcome='success', label='initial'):
            page.wait_for_function("({aid,fresh}) => __recovery.pending.some(p => p.id === aid && p.fresh === fresh)", arg=dict(aid=aid,fresh=fresh))
            page.evaluate(r"""({aid,fresh,outcome,label}) => {
              // A preload and foreground resolve can coexist for B; foreground is newest.
              const k = __recovery.pending.findLastIndex(p => p.id === aid && p.fresh === fresh);
              if (k < 0) throw Error('missing resolve '+aid+' fresh='+fresh);
              const p = __recovery.pending.splice(k,1)[0];
              if (outcome === 'rejected') p.reject(Error('fixture rejection'));
              else p.resolve(outcome === 'unavailable' ? {ok:false,err:'cookie'} :
                {ok:true,kind:'video',url:'http://bridge-ui.fixture.test/media/'+label+'.mp4'});
            }""", dict(aid=aid, fresh=fresh, outcome=outcome, label=label))
            settle()
        def snapshot():
            return page.evaluate(r"""() => ({open:document.querySelector('#play').classList.contains('on'),
              playId, token:playToken, softA:softBad.has('300000000'),
              videos:[...document.querySelectorAll('#play .screen video')].map(v=>({id:v.dataset.aid,src:v.getAttribute('src'),session:v.dataset.fixtureSession||''})),
              pending:__recovery.pending.map(p=>({id:p.id,fresh:p.fresh}))})""")
        def reset():
            page.goto('about:blank')
            for route in held:
                route.abort()
            held.clear()
            page.goto(ORIGIN, wait_until='load')
            page.wait_for_selector('#grid .card')
            page.click('.tab[data-tab=like]')
            page.evaluate(HOOKS)
            page.locator('#grid .card[data-id="'+a+'"] .desc').click()
            deliver(a)
            page.evaluate("window.__oldRecoveryNode = document.querySelector('#play .screen video')")
        def trigger(kind):
            if kind == 'watchdog':
                page.evaluate('__fireRecoveryTimer()')
            else:
                # The fixture supplies a media network-error event. Production handler,
                # mirror exhaustion, fresh resolution and catch remain untouched.
                page.evaluate("""() => {
                  const v = document.querySelector('#play .screen video');
                  Object.defineProperty(v, 'error', {configurable:true,value:{code:2}});
                  v.dispatchEvent(new Event('error'));
                }""")
        def record(name, ok, before, after):
            results.append(bool(ok))
            print(('PASS ' if ok else 'FAIL ')+name+' '+json.dumps(dict(before=before,after=after), ensure_ascii=False), flush=True)
        for kind in ('watchdog', 'media'):
            for outcome in ('success', 'unavailable', 'rejected'):
                reset()
                trigger(kind)
                page.click('#plclose')
                before = snapshot()
                deliver(a, fresh=True, outcome=outcome, label='late')
                after = snapshot()
                record(kind+' '+outcome+' after close stays closed/unmarked',
                       after == {**before, 'pending':[p for p in before['pending'] if not p['fresh']]}, before, after)
            for outcome in ('success', 'unavailable', 'rejected'):
                reset()
                trigger(kind)
                page.click('#plclose')
                page.locator('#grid .card[data-id="'+a+'"] .desc').click()
                deliver(a, label='new-session')
                page.locator('#play .screen video').evaluate("v => v.dataset.fixtureSession = 'new'")
                before = snapshot()
                deliver(a, fresh=True, outcome=outcome, label='late')
                after = snapshot()
                old_src = page.evaluate('__oldRecoveryNode.getAttribute("src")')
                after['oldSrc'] = old_src
                record(kind+' stale '+outcome+' preserves same-id reopened session',
                       {k:v for k,v in after.items() if k != 'oldSrc'} == {**before, 'pending':[p for p in before['pending'] if not p['fresh']]}
                       and not (old_src and '/late.mp4' in old_src), before, after)
            reset()
            trigger(kind)
            page.click('#plnext')
            deliver('300000001', label='other-session')
            page.locator('#play .screen video').evaluate("v => v.dataset.fixtureSession = 'other'")
            before = snapshot()
            deliver(a, fresh=True, outcome='success', label='late')
            after = snapshot()
            record(kind+' stale success after different-id switch is ignored',
                   after == {**before,'pending':[p for p in before['pending'] if not p['fresh']]}, before, after)
            reset()
            trigger(kind)
            before = snapshot()
            deliver(a, fresh=True, label='active-recovery')
            if kind == 'watchdog':
                # Current watchdog intentionally reopens through the ordinary resolver.
                deliver(a, label='active-reopened')
            after = snapshot()
            record(kind+' active recovery normal control still works',
                   after['open'] and after['playId'] == a and not after['softA']
                   and len(after['videos']) == 1 and '/active-' in after['videos'][0]['src'], before, after)
        page.goto('about:blank')
        for route in held:
            route.abort()
        browser.close()
    print(f'RESULT {sum(results)}/{len(results)} passed; errors={json.dumps(errors)}')
    return 0 if all(results) and not errors else 1


if __name__ == '__main__':
    sys.exit(main())
