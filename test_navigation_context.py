# -*- coding: utf-8 -*-
r"""Offline current-template navigation regression; synthetic data, fresh Edge context.
Run: .\venv\Scripts\python.exe test_navigation_context.py
No account/profile reads; every browser request is intercepted.
"""
import json
import re
import sys
from playwright.sync_api import sync_playwright
from diagnostics_ui_interactions_offline import fixture_html, ORIGIN


def navigation_html():
    html = fixture_html(605)
    def row(prefix, i):
        return dict(aweme_id=f'{prefix}{i:08d}', desc=f'needle synthetic {i}',
                    author='synthetic author', author_uid='90001', cover='', url='',
                    dur=15, create_time=1700000000-i, win='2026Q4', kind='video')
    data = {key: [row(prefix, i) for i in range(count)]
            for key, prefix, count in [('fav','1',20),('hot','2',20),
                                      ('other','5',20),('like','3',605),('bin','4',0)]}
    batches = {key: [dict(name='synthetic batch',q='2026Q4',part=1,parts=1,
                          count=len(items),ids=[d['aweme_id'] for d in items])] if items else []
               for key,items in data.items()}
    cats = {'hot':dict(label='分类甲',hint='synthetic',terms=[]),
            'other':dict(label='分类乙',hint='synthetic',terms=[])}
    for name, value in [('DATA',data),('BATCH_META',batches),('CAT_META',cats)]:
        html, count = re.subn(r'(const '+name+r' = ).*?(;[^\n]*\n)',
                             lambda m: m[1]+json.dumps(value,ensure_ascii=False)+m[2], html, count=1)
        assert count == 1, name
    return html


def main():
    results=[]
    with sync_playwright() as pw:
        browser=pw.chromium.launch(channel='msedge',headless=True,args=['--no-first-run'])
        context=browser.new_context(viewport={'width':1536,'height':864},service_workers='block')
        html=navigation_html()
        context.route('**/*',lambda r: r.fulfill(status=200,content_type='text/html; charset=utf-8',body=html)
                      if r.request.url==ORIGIN else r.abort())
        page=context.new_page()
        def reset():
            page.goto(ORIGIN,wait_until='load')
            page.wait_for_selector('#grid .card')
        def focused():
            return page.locator('#grid .card.focus').get_attribute('data-id') if page.locator('#grid .card.focus').count() else None
        def record(name,ok,evidence):
            results.append(bool(ok))
            print(('PASS ' if ok else 'FAIL ')+name+' '+json.dumps(evidence,ensure_ascii=False),flush=True)
        reset()
        page.click('.cat-nav[data-cat-key=hot]')
        page.keyboard.press('j')
        page.keyboard.press('j')
        wanted=focused()
        page.click('.cat-tab[data-key=other]')
        page.click('.cat-tab[data-key=hot]')
        actual=focused()
        record('subcategory round trip preserves keyboard focused card',actual==wanted,dict(wanted=wanted,actual=actual))
        # Same category is a no-op and independent categories retain their own query.
        page.keyboard.press('j')
        same=focused()
        page.click('.cat-tab[data-key=hot]')
        record('same subcategory preserves focus',focused()==same,dict(wanted=same,actual=focused()))
        page.click('#searchBtn')
        page.locator('#search').fill('needle synthetic 1')
        page.click('.cat-tab[data-key=other]')
        record('new subcategory has independent empty query',page.locator('#search').input_value()=='',{})
        page.click('.cat-tab[data-key=hot]')
        record('subcategory restores query and visible focus',page.locator('#search').input_value()=='needle synthetic 1' and focused() in page.locator('#grid .card').evaluate_all('(els)=>els.map(e=>e.dataset.id)'),dict(query=page.locator('#search').input_value(),focus=focused()))

        def search(query):
            if not page.locator('#search').is_visible():
                page.click('#searchBtn')
            page.locator('#search').fill(query)
            page.locator('#search').press('Tab')
            page.locator('body').click(position={'x':3,'y':3})
        def cards():
            return page.locator('#grid .card').evaluate_all('(els)=>els.map(e=>e.dataset.id)')
        for control in ('button','keyboard'):
            reset()
            page.click('.tab[data-tab=like]')
            search('needle')
            if control=='button': page.click('#snext')
            else: page.keyboard.press('PageDown')
            ids=cards()
            record('search next page focuses first visible card via '+control,focused()==ids[0],dict(expected=ids[0],actual=focused(),cards=len(ids),page=page.locator('#swhere').inner_text()))
            page.keyboard.press('j')
            record('J advances from first search-page card via '+control,focused()==ids[1],dict(expected=ids[1],actual=focused()))
            if control=='button': page.click('#sprev')
            else: page.keyboard.press('PageUp')
            record('search previous page focuses first visible card via '+control,focused()==cards()[0],dict(expected=cards()[0],actual=focused()))
        reset()
        page.click('.tab[data-tab=like]')
        search('needle')
        page.keyboard.press('PageUp')
        record('search first page upper boundary',page.locator('#swhere').inner_text()=='第 1 / 3 页' and page.locator('#sprev').is_disabled(),dict(page=page.locator('#swhere').inner_text()))
        page.keyboard.press('PageDown')
        page.keyboard.press('PageDown')
        page.keyboard.press('PageDown')
        record('search final partial page lower boundary',page.locator('#swhere').inner_text()=='第 3 / 3 页' and len(cards())==5 and page.locator('#snext').is_disabled(),dict(page=page.locator('#swhere').inner_text(),cards=len(cards())))
        search('needle synthetic 604')
        page.keyboard.press('j')
        record('single search hit keyboard focus',cards()==['300000604'] and focused()=='300000604' and page.locator('#snext').is_disabled(),dict(cards=cards(),focus=focused()))
        search('absent-fixture-term')
        page.keyboard.press('j')
        record('zero search hits leave no visible focus',not cards() and focused() is None and page.locator('#sprev').is_disabled() and page.locator('#snext').is_disabled(),dict(cards=cards(),focus=focused()))

        # Trusted browser keyboard events; capture after the production handler.
        for modifier in ('Control','Meta'):
            reset()
            page.evaluate("window.__keys=[]; document.addEventListener('keydown',e=>__keys.push({key:e.key,ctrl:e.ctrlKey,meta:e.metaKey,prevented:e.defaultPrevented,trusted:e.isTrusted}))")
            before=focused()
            page.keyboard.press(modifier+'+j')
            evidence=page.evaluate('__keys')
            record(modifier+'+J preserves grid focus and browser default',focused()==before and not any(e['prevented'] for e in evidence),dict(before=before,after=focused(),events=evidence))
        reset()
        page.click('#searchBtn')
        page.locator('#search').fill('needle')
        page.locator('#search').press('Control+a')
        selection=page.locator('#search').evaluate('(e)=>[e.selectionStart,e.selectionEnd]')
        record('Ctrl+A retains native input selection',selection==[0,6],dict(selection=selection))
        browser.close()
    print(f'RESULT {sum(results)}/{len(results)} passed')
    return 0 if all(results) else 1

if __name__=='__main__':
    sys.exit(main())
