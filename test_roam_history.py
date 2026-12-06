# -*- coding: utf-8 -*-
"""Offline regression for roaming history membership and failed entries."""
import json
from playwright.sync_api import sync_playwright
from bridge_test_util import launch
from diagnostics_ui_interactions_offline import fixture_html

ORIGIN = 'http://bridge-history.fixture.test/'

def main():
    failures = []
    errors = []
    html = fixture_html(1200)
    with sync_playwright() as pw:
        browser = launch(pw)
        try:
            page = browser.new_page()
            page.on('pageerror', lambda e: errors.append(str(e)))
            page.route('**/*', lambda r: r.fulfill(status=200, content_type='text/html', body=html)
                       if r.request.url == ORIGIN else r.abort())
            def reset():
                page.goto(ORIGIN, wait_until='load')
                page.evaluate("() => { playMedia = () => {}; setTab('like'); setMode('seq'); setMode('roam'); }")
            cases = [
                ('same pool history returns the immediately previous entry', '''() => {
                    const ids = DATA.like.slice(0, 3).map(d => d.aweme_id);
                    ids.forEach(openPlay);
                    return {ok: prevForPlay(ids[2]).id === ids[1]};
                }'''),
                ('history skips temporarily failed entries', '''() => {
                    const ids = DATA.like.slice(0, 3).map(d => d.aweme_id);
                    ids.forEach(openPlay); markSoftBad(ids[1]);
                    const back = prevForPlay(ids[2]);
                    return {ok: !!back && back.id === ids[0], skippedFailed: !!back && back.id !== ids[1]};
                }'''),
                ('history skips permanently failed entries', '''() => {
                    const ids = DATA.like.slice(0, 3).map(d => d.aweme_id);
                    ids.forEach(openPlay); markBad(ids[1]);
                    const back = prevForPlay(ids[2]);
                    return {ok: !!back && back.id === ids[0], skippedFailed: !!back && back.id !== ids[1]};
                }'''),
                ('query change prevents returning entries outside search results', '''() => {
                    const rows = DATA.like.slice(0, 3); rows.forEach(d => openPlay(d.aweme_id));
                    ST.like.q = rows[2].author; ST.like.spage = 0;
                    const allowed = new Set(roamPool().map(d => d.aweme_id));
                    const back = prevForPlay(rows[2].aweme_id);
                    return {ok: !back || allowed.has(back.id), outOfPool: !!back && !allowed.has(back.id)};
                }'''),
                ('valid earlier match remains reachable after query changes', '''() => {
                    const rows = DATA.like;
                    [rows[0], rows[1], rows[50]].forEach(d => openPlay(d.aweme_id));
                    ST.like.q = rows[0].author; ST.like.spage = 0;
                    const back = prevForPlay(rows[50].aweme_id);
                    return {ok: !!back && back.id === rows[0].aweme_id};
                }'''),
                ('all earlier entries failed returns null', '''() => {
                    const ids = DATA.like.slice(0, 3).map(d => d.aweme_id);
                    ids.forEach(openPlay); ids.slice(0, 2).forEach(markBad);
                    return {ok: prevForPlay(ids[2]) === null};
                }'''),
                ('expired temporary failure becomes reachable again', '''() => {
                    const ids = DATA.like.slice(0, 3).map(d => d.aweme_id);
                    ids.forEach(openPlay); markSoftBad(ids[1]);
                    softBad.set(ids[1], Date.now() - 1);
                    const back = prevForPlay(ids[2]);
                    return {ok: !!back && back.id === ids[1] && !softBad.has(ids[1])};
                }'''),
                ('real backward steps skip failures and preserve earlier path', '''() => {
                    const ids = DATA.like.slice(0, 4).map(d => d.aweme_id);
                    ids.forEach(openPlay); markSoftBad(ids[2]);
                    stepPlay(-1); const firstBack = playId;
                    stepPlay(-1); const secondBack = playId;
                    stepPlay(-1);
                    return {ok: firstBack === ids[1] && secondBack === ids[0] && playId === ids[0]};
                }'''),
                ('search history spans every matching result page', '''() => {
                    ST.like.q = 'fixture'; ST.like.spage = 0;
                    openPlay(DATA.like[0].aweme_id);
                    ST.like.spage = 1;
                    openPlay(DATA.like[300].aweme_id);
                    const back = prevForPlay(playId);
                    return {ok: !!back && back.id === DATA.like[0].aweme_id
                              && playList().length === DATA.like.length};
                }'''),
            ]
            for name, script in cases:
                reset()
                result = page.evaluate(script)
                print(('PASS ' if result['ok'] else 'FAIL ') + name + ' ' + json.dumps(result))
                if not result['ok']: failures.append(name)
            if errors:
                failures.append('browser errors')
            print('Browser errors:', errors)
        finally:
            browser.close()
    return 1 if failures else 0

if __name__ == '__main__':
    raise SystemExit(main())
