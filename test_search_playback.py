# -*- coding: utf-8 -*-
"""离线浏览器回归：搜索范围与漫游预选条目的有效性。"""
import json

from playwright.sync_api import sync_playwright
from bridge_test_util import launch
from test_navigation_context import navigation_html, ORIGIN

def main():
    failures = []
    with sync_playwright() as pw:
        browser = launch(pw, headless=True)
        try:
            page = browser.new_page()
            html = navigation_html()
            page.route('**/*', lambda route: route.fulfill(status=200, content_type='text/html', body=html)
                       if route.request.url == ORIGIN else route.abort())
            page.goto(ORIGIN, wait_until='load')
            page.evaluate("() => { playMedia = () => {}; }")
            cases = [
                ('空搜索结果不退回全库播放', """() => {
                    ST[tab].q = 'bridge-no-match-729145';
                    ST[tab].spage = 0;
                    setMode('roam');
                    const hits = visible().length;
                    const poolSize = playList().length;
                    const next = nextForPlay(DATA[tab][0].aweme_id);
                    return {ok: hits === 0 && poolSize === 0 && next === null,
                            hits, poolSize, hasNext: !!next};
                }"""),
                ('预选条目临时失败后不再返回它', """() => {
                    ST[tab].q = ''; ST[tab].spage = 0;
                    badIds.clear(); softBad.clear();
                    setMode('seq'); setMode('roam');
                    const current = DATA[tab][0].aweme_id;
                    const chosen = nextForPlay(current);
                    markSoftBad(chosen.id);
                    const next = nextForPlay(current);
                    return {ok: !next || next.id !== chosen.id,
                            repeatedSoftBad: !!next && next.id === chosen.id};
                }"""),
                ('预选条目永久失败后不再返回它', """() => {
                    badIds.clear(); softBad.clear();
                    setMode('seq'); setMode('roam');
                    const current = DATA[tab][0].aweme_id;
                    const chosen = nextForPlay(current);
                    markBad(chosen.id);
                    const next = nextForPlay(current);
                    return {ok: !next || next.id !== chosen.id,
                            repeatedBad: !!next && next.id === chosen.id};
                }"""),
                ('搜索翻页保留完整命中池和预选条目', """() => {
                    setTab('like');
                    ST.like.q = 'needle'; ST.like.spage = 0;
                    badIds.clear(); softBad.clear();
                    setMode('seq'); setMode('roam');
                    const first = visible()[0].aweme_id;
                    const chosen = nextForPlay(first);
                    ST.like.spage = 1;
                    const ids = new Set(hitAll(ST.like.q).map(d => d.aweme_id));
                    const next = nextForPlay(first);
                    return {ok: !!next && next.id === chosen.id && ids.has(next.id)
                              && playList().length === 605 && visible().length === 300,
                            page: ST.like.spage, poolSize: playList().length};
                }"""),
                ('切换子分类后不复用其他分类的预选条目', """() => {
                    setTab('hot');
                    ST.hot.q = ''; ST.hot.spage = 0;
                    setMode('seq'); setMode('roam');
                    const oldKey = catKey;
                    const other = CAT_KEYS.find(k => k !== oldKey);
                    if (!other) return {ok: false, reason: '需要至少两个子分类'};
                    const ids = new Set(DATA[other].map(d => d.aweme_id));
                    const candidate = DATA[oldKey].find(d => !ids.has(d.aweme_id));
                    if (!candidate) return {ok: false, reason: '需要子分类间不重合的条目'};
                    // 固定随机索引，确保真实 roamPick 抽到旧分类独有的条目。
                    const originalRandom = Math.random;
                    roamSeen = new Set();
                    const index = DATA[oldKey].indexOf(candidate);
                    let chosen;
                    try {
                        Math.random = () => (index + 0.5) / DATA[oldKey].length;
                        chosen = roamNextFor(null);
                    } finally { Math.random = originalRandom; }
                    switchCatKey(other);
                    const next = roamNextFor(null);
                    return {ok: chosen.id === candidate.aweme_id && !!next && ids.has(next.id),
                            nextInCategory: !!next && ids.has(next.id)};
                }"""),
            ]
            for name, script in cases:
                result = page.evaluate(script)
                print(('PASS ' if result['ok'] else 'FAIL ') + name + ' ' +
                      json.dumps(result, ensure_ascii=False))
                if not result['ok']:
                    failures.append(name)
        finally:
            browser.close()
    return 1 if failures else 0


if __name__ == '__main__':
    raise SystemExit(main())
