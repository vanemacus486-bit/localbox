# -*- coding: utf-8 -*-
"""Offline real-Edge UI feedback loop, synthetic data only; no account/profile access.
Run: venv\\Scripts\\python.exe diagnostics_ui_interactions_offline.py
Assembles the current frontend assets without importing douyin_lib or reading its data.
All browser requests are locally fulfilled or aborted. Nonzero exit means a symptom failed.
"""
import argparse
import json
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright
from bridge_frontend import load_template

ROOT = Path(__file__).resolve().parent
ORIGIN = 'http://bridge-ui.fixture.test/'


def fixture_html(size):
    template = load_template().replace('<script src="bridge-auth.js"></script>', '<script>window.BRIDGE_AUTH="synthetic-offline";</script>')
    def rows(n, prefix):
        return [dict(aweme_id=f'{prefix}{i:08d}', desc=f'fixture searchable 中文 测试 {i}',
                     author=f'fixture-author-{i % 50}', author_uid=f'{10000 + i % 50}',
                     cover='', url='', dur=15, create_time=1700000000 - i,
                     win='2026Q4', kind='video') for i in range(n)]
    data = {'fav': rows(600, '1'), 'hot': rows(600, '2'),
            'like': rows(size, '3'), 'bin': rows(600, '4')}
    batches = {key: [dict(name=f'fixture batch {j // 600 + 1}', q='2026Q4', part=j // 600 + 1,
                         parts=(len(items) + 599) // 600, count=len(items[j:j + 600]),
                         ids=[d['aweme_id'] for d in items[j:j + 600]])
                     for j in range(0, len(items), 600)] for key, items in data.items()}
    replacements = {'__DATA__': json.dumps(data, ensure_ascii=False),
                    '__BATCHES__': json.dumps(batches),
                    '__CATS__': json.dumps({'hot': {'label': '测试分类', 'hint': 'synthetic', 'terms': []}}),
                    '__PROTOCOL__': json.dumps('fixture:no-op'), '__BUILD__': '0',
                    '__SNAPSHOT__': 'offline-fixture', '__FAVICON__': '', '__MARK__': ''}
    for old, new in replacements.items():
        template = template.replace(old, new)
    return template


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--size', type=int, default=27000)
    parser.add_argument('--output', default='_runs/ui_interactions_offline.json')
    args = parser.parse_args()
    html = fixture_html(args.size)
    results, blocked, errors = [], {}, []
    def record(name, ok, evidence):
        results.append(dict(name=name, passed=bool(ok), evidence=evidence))
        print(('PASS ' if ok else 'FAIL ') + name + ' ' + json.dumps(evidence, ensure_ascii=False), flush=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel='msedge', headless=True, args=['--no-first-run'])
        context = browser.new_context(viewport={'width': 1536, 'height': 864}, service_workers='block')
        def route_request(route):
            if route.request.url == ORIGIN:
                route.fulfill(status=200, content_type='text/html; charset=utf-8', body=html)
            else:
                # Store only scheme/resource type; never log URL, headers, or tokens.
                key = route.request.url.split(':', 1)[0] + ':' + route.request.resource_type
                blocked[key] = blocked.get(key, 0) + 1
                route.abort()
        context.route('**/*', route_request)
        page = context.new_page()
        page.on('pageerror', lambda e: errors.append(str(e)))
        def reset():
            page.goto(ORIGIN, wait_until='load')
            page.wait_for_function("typeof ST !== 'undefined' && document.querySelectorAll('#grid .card').length > 0")
            page.evaluate("""() => {
              window.__uiProbe = {renders:0, inputs:[], hitCalls:0, hitRows:0, filterCalls:0, filterRows:0, inputFilters:[]};
              for (const data of new Set(Object.values(DATA))) {
                const nativeFilter = data.filter;
                data.filter = function(callback, thisArg) {
                  __uiProbe.filterCalls++; __uiProbe.filterRows += this.length;
                  return nativeFilter.call(this,callback,thisArg);
                };
              }
              const original = render;
              render = function(...args) { __uiProbe.renders++; return original.apply(this,args); };
              const originalHit = hitAll;
              hitAll = function(q) { __uiProbe.hitCalls++; if ((q||'').trim()) __uiProbe.hitRows += (DATA[viewKey()]||[]).length;
                return originalHit(q); };
              const box=document.getElementById('search');
              const input=box.oninput;
              box.oninput=function(e) { const t=performance.now(), filters=__uiProbe.filterCalls;
                try { return input.call(this,e); }
                finally { __uiProbe.inputs.push(performance.now()-t); __uiProbe.inputFilters.push(__uiProbe.filterCalls-filters); } };
            }""")
        reset()
        # Chromium CDP sends the engine's composition input events, not fake DOM InputEvents.
        page.click('#searchBtn')
        cdp = context.new_cdp_session(page)
        before = page.evaluate('({q:ST[tab].q,renders:__uiProbe.renders})')
        cdp.send('Input.imeSetComposition', {'text':'zhong', 'selectionStart':5, 'selectionEnd':5})
        intermediate = page.evaluate("({q:ST[tab].q,value:document.getElementById('search').value,renders:__uiProbe.renders})")
        record('IME provisional text must not commit search or rebuild grid',
               intermediate['q'] == before['q'] and intermediate['renders'] == before['renders'],
               dict(before=before, during=intermediate))
        cdp.send('Input.insertText', {'text':'中文'})
        final = page.evaluate("({q:ST[tab].q,value:document.getElementById('search').value})")
        record('IME commit updates final Chinese search', final['q'] == '中文' and final['value'] == '中文', final)

        reset()
        page.click('#searchBtn')
        cdp.send('Input.imeSetComposition', {'text':'zhong', 'selectionStart':5, 'selectionEnd':5})
        # isComposing=true/229 is the browser event contract during candidate dismissal.
        escape = page.evaluate("""() => {
          const b=document.getElementById('search');
          const before={q:ST[tab].q,value:b.value};
          b.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',code:'Escape',keyCode:229,isComposing:true,bubbles:true,cancelable:true}));
          return {before,after:{q:ST[tab].q,value:b.value,focused:document.activeElement===b}};
        }""")
        record('IME Escape leaves query and input focus intact',
               escape['before'] == {k:escape['after'][k] for k in ('q','value')} and escape['after']['focused'], escape)

        reset()
        page.click('#searchBtn')
        page.locator('#search').fill('中文测试')
        page.locator('#search').press('ArrowLeft')
        caret = page.evaluate("({q:ST[tab].q,value:search.value,position:search.selectionStart,focused:document.activeElement===search})")
        record('Input ArrowLeft moves caret without discarding search', caret['q'] == '中文测试' and caret['value'] == '中文测试' and caret['position'] == 3 and caret['focused'], caret)
        page.locator('#search').press('Escape')
        escaped = page.evaluate("({q:ST[tab].q,value:search.value,focused:document.activeElement===search})")
        record('Normal Escape still clears search and blurs input', escaped == dict(q='',value='',focused=False), escaped)
        # 2026-11-14：Esc 现在会「清词 + 收起搜索行」（用户报的「搜完按 Esc 关不掉」），
        # 所以下一步要重新打开搜索行（以前 Esc 只 blur，输入框还显示着）。
        page.click('#searchBtn')
        page.locator('#search').fill('中文')
        page.locator('#search').press('Tab')
        page.locator('body').click(position={'x':5,'y':5})
        nav_before = page.evaluate('({q:ST[tab].q,batch:ST[tab].batch})')
        page.keyboard.press('ArrowLeft')
        nav_after = page.evaluate('({q:ST[tab].q,batch:ST[tab].batch})')
        record('Search disables arrow batch navigation without discarding query', nav_after == nav_before,
               dict(before=nav_before,after=nav_after))

        reset()
        page.keyboard.press('3')
        page.keyboard.press('j')
        page.keyboard.press('j')
        wanted = page.evaluate('ST.like.focus')
        page.keyboard.press('1')
        page.keyboard.press('3')
        restored = page.evaluate('ST.like.focus')
        record('Tab round trip restores keyboard focused card', wanted == restored,
               dict(before=wanted,after=restored))

        reset()
        page.keyboard.press('3')
        page.click('#searchBtn')
        page.evaluate('Object.assign(__uiProbe,{renders:0,inputs:[],hitCalls:0,hitRows:0,filterCalls:0,filterRows:0,inputFilters:[]})')
        start = time.perf_counter()
        page.locator('#search').press_sequentially('fixture', delay=0)
        elapsed = (time.perf_counter()-start)*1000
        page.wait_for_function("document.getElementById('grid').getAttribute('aria-busy') === 'false' && document.querySelectorAll('#grid .card').length === 300")
        perf = page.evaluate("({samples:__uiProbe.inputs,renders:__uiProbe.renders,hit_calls:__uiProbe.hitCalls,hit_rows:__uiProbe.hitRows,filter_calls:__uiProbe.filterCalls,filter_rows:__uiProbe.filterRows,filters_per_input:__uiProbe.inputFilters,q:ST.like.q,cards:document.querySelectorAll('#grid .card').length})")
        samples = sorted(perf.pop('samples'))
        perf.update(input_ms=[round(t,2) for t in samples], p95_ms=round(samples[min(len(samples)-1,int(len(samples)*.95))],2),
                    total_typing_ms=round(elapsed,2),size=args.size)
        record('Rapid typing main-thread input p95 below 50ms', perf['p95_ms'] < 50, perf)
        record('At most one full-library filter per committed search input', len(perf['filters_per_input']) == len('fixture') and all(n <= 1 for n in perf['filters_per_input']),
               dict(committed_inputs=len('fixture'),filter_calls=perf['filter_calls'],filter_rows=perf['filter_rows'],filters_per_input=perf['filters_per_input']))
        record('Rapid input settles to final results with one coalesced render', perf['q'] == 'fixture' and perf['cards'] == 300 and perf['renders'] == 1 and perf['filter_calls'] == 1, dict(query=perf['q'], cards=perf['cards'], renders=perf['renders'], filter_calls=perf['filter_calls']))
        record('No browser runtime errors', not errors, errors)
        browser_version = browser.version
        browser.close()
    report = dict(browser=browser_version,synthetic_rows=args.size,results=results,
                  network_policy='Only fixture HTML fulfilled; all other browser requests aborted',blocked_request_counts=blocked)
    output = ROOT / args.output
    output.parent.mkdir(parents=True,exist_ok=True)
    output.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(f'RESULT {sum(r["passed"] for r in results)}/{len(results)} passed; evidence={args.output}',flush=True)
    return 1 if any(not r['passed'] for r in results) else 0


if __name__ == '__main__':
    sys.exit(main())
