"""Offline following regression using synthetic data; optionally real WebView2 host.
Run: venv/Scripts/python.exe test_following.py [--desktop]
Never changes account ledgers, real browser profile, or play history.
"""
import argparse
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import time
from urllib.request import build_opener, ProxyHandler

from playwright.sync_api import sync_playwright
from diagnostics_ui_interactions_offline import fixture_html, ORIGIN

ROOT = Path(__file__).resolve().parent
OUT = ROOT / '_runs' / 'following'


def following_html():
    html = fixture_html(1)
    def row(i, uid='fixture-a', quarter='2026Q4'):
        return dict(aweme_id=str(900000000 + i), desc='needle fixture ' + str(i),
                    author='synthetic same name', author_uid=uid, cover='', url='',
                    dur=15, duration_ms=15000, q=quarter, publish='2026-11-01',
                    create_time=1700000000-i, window=quarter, kind='video')
    a = [row(i) for i in range(605)]
    data = dict(fav=a + [row(700, 'fixture-b'), row(701, '')],
                like=[a[0], row(606, quarter='2025Q3')],
                hot=[row(800, 'fixture-category')], bin=[row(801, 'fixture-bin')])
    batches = {k: [dict(name='fixture', q='2026Q4', part=1, parts=1,
                        count=len(v), ids=[d['aweme_id'] for d in v])] for k, v in data.items()}
    for name, value in [('DATA', data), ('BATCH_META', batches)]:
        html, count = re.subn(r'(const '+name+r' = ).*?(;[^\n]*\n)',
                             lambda m: m[1]+json.dumps(value)+m[2], html, count=1)
        assert count == 1
    return html


def rebuild_regressions(page, context, origin, check):
    # Use a second same-origin window: the browser must deliver a real storage event.
    peer = context.new_page()
    peer.goto(origin, wait_until='load')
    peer.wait_for_selector('#tabs [data-tab=follow]')

    def reset(mode='seq', author=False, background=False):
        peer.evaluate("localStorage.setItem(FOLLOW_KEY, JSON.stringify(['A','B','D']))")
        page.evaluate("""() => {
          closePlay();
          const row = (id, uid, q, publish) => ({aweme_id:id, author_uid:uid,
            author:uid, desc:'rebuild '+id, q, publish, dur:15, kind:'video'});
          DATA.fav = [row('a','A','2026Q4','2026-11-01'),
            row('b','B','2026Q3','2026-08-02'), row('c','B','2026Q3','2026-08-01'),
            row('d','D','2026Q2','2026-05-01')];
          DATA.like = [];
          for (const uid of ['A','B','D']) delete AUTH_CACHE[uid];
          following = readFollowing(); updateFollowing(); setTab('follow');
          ST.follow.q=''; ST.follow.duration='all'; setBatch(1); openPlay('b');
          roamIndex();
        }""")
        page.evaluate('(mode) => setMode(mode)', mode)
        if author:
            page.evaluate('openAuthorMode()')
        if background:
            page.evaluate("closePlay();ST.follow.focus='c';setTab('fav')")

    def unfollow(uid):
        peer.evaluate("uid => {const next=readFollowing();next.delete(uid);localStorage.setItem(FOLLOW_KEY,JSON.stringify([...next]));}", uid)
        page.wait_for_function('uid => !following.has(uid)', arg=uid)

    try:
        reset()
        unfollow('A')
        check('storage rebuild invalidates cached roam batch numbers', page.evaluate(
            "roamIndex().b===0 && roamIndex().c===0 && roamIndex().d===1 && !('a' in roamIndex())"))
        check('storage rebuild anchors sequential playback in shifted batch', page.evaluate(
            "playId==='b' && ST.follow.batch===0 && ST.follow.focus==='b' && nextForPlay('b').id==='c' && nextForPlay('b').batch===0"))
        check('sequence crosses to older quarter after retained sibling', page.evaluate(
            "nextForPlay('c').id==='d' && nextForPlay('c').batch===1"))
        reset(mode='roam')
        unfollow('A')
        check('roam picks and navigation use rebuilt batch positions', page.evaluate("""() => {
          roamSeen=new Set(['b','d']);roamHist=['b'];roamNext=null;
          const next=nextForPlay('b'); if (!next || next.id!=='c' || next.batch!==0) return false;
          gotoPlay(next);return playId==='c' && ST.follow.batch===0 && pool().some(d=>d.aweme_id==='c');
        }"""))
        reset(background=True)
        unfollow('A')
        check('inactive following tab retains its own focus anchor', page.evaluate(
            "tab==='fav' && ST.follow.batch===0 && ST.follow.focus==='c'"))
        page.evaluate("setTab('follow')")
        check('returning to following preserves shifted focus', page.evaluate(
            "ST.follow.batch===0 && ST.follow.focus==='c'"))
        reset(author=True)
        unfollow('A')
        check('author snapshot batch follows underlying playback anchor', page.evaluate(
            "authorMode.snap.batch===0 && authorMode.snap.focus==='b' && ST.follow.batch===0"))
        page.evaluate("exitAuthorMode();setMode('seq')")
        check('author exit continues at next retained sibling', page.evaluate(
            "playId==='b' && ST.follow.batch===0 && nextForPlay('b').id==='c'"))
        reset()
        unfollow('B')
        check('removed current author finishes playing and falls forward in old order', page.evaluate(
            "playId==='b' && ST.follow.focus==='d' && ST.follow.batch===1 && nextForPlay(playId).id==='d'"))
        page.evaluate('updateFollowing()')
        check('repeated rebuild preserves fallback while removed item keeps playing', page.evaluate(
            "playId==='b' && ST.follow.focus==='d' && ST.follow.batch===1"))
        reset(author=True)
        unfollow('B')
        check('removed author snapshot falls forward without changing author pool', page.evaluate(
            "authorMode.list.length===2 && authorMode.snap.focus==='d' && authorMode.snap.batch===1"))
        page.evaluate("exitAuthorMode();setMode('seq')")
        check('removed author exit resumes updated followed pool', page.evaluate(
            "playId==='b' && ST.follow.focus==='d' && nextForPlay(playId).id==='d'"))
        reset()
        unfollow('B')
        unfollow('D')
        check('removed final anchor falls backward to surviving predecessor', page.evaluate(
            "ST.follow.focus==='a' && ST.follow.batch===0 && nextForPlay(playId).id==='a'"))
        unfollow('A')
        check('removing every author clears focus and next target', page.evaluate(
            "ST.follow.focus===null && ST.follow.batch===0 && nextForPlay(playId)===null"))
    finally:
        page.evaluate('closePlay()')
        peer.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--desktop', action='store_true')
    args = parser.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    results, errors = [], []
    process = None
    def check(name, ok):
        results.append(dict(name=name, passed=bool(ok)))
        print(('PASS ' if ok else 'FAIL ') + name, flush=True)
        assert ok, name
    try:
        with sync_playwright() as pw:
            if args.desktop:
                with socket.socket() as sock:
                    sock.bind(('127.0.0.1', 0))
                    port = sock.getsockname()[1]
                env = os.environ.copy()
                env['TEMP'] = env['TMP'] = str(OUT)
                process = subprocess.Popen([str(ROOT/'Bridge.exe'), '--smoke-test', '--smoke-hold',
                                            '--debug-port='+str(port)], cwd=ROOT, env=env)
                http = build_opener(ProxyHandler({}))
                deadline = time.monotonic()+50
                while True:
                    try:
                        with http.open(f'http://127.0.0.1:{port}/json/version', timeout=1):
                            break
                    except Exception:
                        assert process.poll() is None and time.monotonic() < deadline
                        time.sleep(.25)
                browser = pw.chromium.connect_over_cdp(f'http://127.0.0.1:{port}')
                context = browser.contexts[0]
                page = context.pages[0]
                page.wait_for_selector('#grid .card')
                page.wait_for_function('window.__bridgeSmokeResult && window.__bridgeSmokeResult.ready === "complete"')
                origin = page.url
            else:
                browser = pw.chromium.launch(channel='msedge', headless=True, args=['--no-first-run'])
                context = browser.new_context(viewport={'width':1536, 'height':864}, service_workers='block')
                page = context.new_page()
                origin = ORIGIN
            html = following_html()
            context.route('**/*', lambda r: r.fulfill(status=200, content_type='text/html; charset=utf-8', body=html)
                          if r.request.url == origin else r.abort())
            page.on('pageerror', lambda e: errors.append(str(e)))
            def load():
                page.goto(origin, wait_until='load')
                page.wait_for_selector('#tabs [data-tab=follow]')
                page.evaluate("playMedia=()=>{};ensurePreload=()=>{};clearPreload=()=>{};_plog=()=>{}")
            load()
            page.evaluate('localStorage.removeItem(FOLLOW_KEY)')
            load()
            page.click('#tabs [data-tab=follow]')
            check('clear local-only empty state', '还没有关注作者' in page.locator('#grid').inner_text()
                  and '不同步抖音' in page.locator('#grid').inner_text()
                  and '在播放侧栏' in page.locator('#grid').inner_text())
            page.click('#tabs [data-tab=fav]')
            check('all main grids omit follow controls', page.evaluate("""() => {
              for (const name of TABS) {
                setTab(name);
                if (document.querySelector('#grid [data-action="follow"]')) return false;
              }
              setTab('fav');
              return document.querySelectorAll('#grid .card').length > 0;
            }"""))
            check('following navigation remains available', page.locator('#tabs [data-tab=follow]').is_visible())
            page.evaluate("openPlay('900000701')")
            check('missing UID cannot be followed', page.locator('#plfollow button').is_disabled())
            page.evaluate("closePlay();openPlay('900000000')")
            page.keyboard.press('m')
            page.click('#plmore')
            page.click('#plfollow button')
            check('player follows stable UID', page.evaluate("following.has('fixture-a') && playId==='900000000'"))
            page.evaluate("closePlay();openPlay('900000700')")
            check('same-name different UID stays separate', page.locator('#plfollow button').get_attribute('aria-pressed') == 'false')
            page.evaluate('closePlay()')
            check('main cards remain free of follow controls after following', page.locator('#grid [data-action=follow]').count() == 0)
            page.click('#tabs [data-tab=follow]')
            check('union deduplicates and excludes category/recycle-only works', page.evaluate("DATA.follow.length===606 && DATA.follow.every(d=>authKey(d)==='fixture-a')"))
            check('batch metadata preserves quarter and 600 cap', page.evaluate("BATCHES.follow.length===3 && BATCHES.follow[0].items.length===600 && BATCH_META.follow[2].q==='2025Q3'"))
            check('sequential playback advances to next batch', page.evaluate("(()=>{const x=nextForPlay(BATCHES.follow[0].items.at(-1).aweme_id);return x && x.batch===1})()"))
            page.click('#searchBtn')
            page.locator('#search').fill('needle fixture 606')
            page.wait_for_timeout(250)
            check('search spans every following batch', page.locator('#grid .card').count() == 1)
            page.evaluate("setMode('roam')")
            check('roam respects followed search pool', page.evaluate("roamPool().length===1 && roamPool()[0].aweme_id==='900000606'"))
            page.evaluate("clearSearch();render();setMode('seq');openPlay('900000000')")
            page.keyboard.press('m')
            page.click('#plmore')
            check('player exposes persistent follow control', page.locator('#plfollow button').get_attribute('aria-pressed') == 'true')
            page.click('#plmeta')
            check('author mode retains local union', page.evaluate('authorMode.list.length===606'))
            page.click('#plfollow button')
            check('unfollow rebuilds underlying feed during author mode', page.evaluate('DATA.follow.length===0 && authorMode.list.length===606'))
            page.click('#plmeta')
            check('author exit restores empty followed playback pool', page.evaluate('!authorMode && playList().length===0 && nextForPlay(playId)===null'))
            page.click('#plfollow button')
            page.evaluate("setMode('loop')")
            check('loop mode remains usable in following view', page.evaluate("playMode==='loop' && DATA.follow.length===606"))
            page.evaluate('closePlay()')
            page.reload(wait_until='load')
            page.wait_for_selector('#tabs [data-tab=follow]')
            check('UID survives page restart', page.evaluate("following.has('fixture-a') && DATA.follow.length===606"))
            # Rebuild removes stale items, including in a later empty library snapshot.
            page.evaluate("DATA.fav=[];DATA.like=[];updateFollowing();setTab('follow')")
            check('followed author with no remaining library works has clear state', '暂时没有本地作品' in page.locator('#grid').inner_text())
            page.evaluate("localStorage.setItem(FOLLOW_KEY, '{broken')")
            load()
            check('malformed saved value is safe', page.evaluate('following.size===0'))
            page.evaluate("localStorage.setItem(FOLLOW_KEY, JSON.stringify(['fixture-a']));window.dispatchEvent(new StorageEvent('storage',{key:FOLLOW_KEY}));setTab('follow')")
            check('storage updates refresh open feed', page.evaluate('DATA.follow.length===606'))
            page.evaluate("localStorage.setItem=()=>{throw Error('fixture quota')};toggleFollowing('fixture-b')")
            check('failed persistence does not falsely follow', page.evaluate("!following.has('fixture-b') && document.getElementById('tmsg').textContent.includes('未保存')"))
            # Reload restores Storage methods before opening the peer window.
            load()
            rebuild_regressions(page, context, origin, check)
            load()
            check('no JavaScript runtime errors', not errors)
            page.evaluate("localStorage.removeItem(FOLLOW_KEY);following=new Set();updateFollowing();setTab('follow')")
            screenshot = OUT / ('native-following-empty.png' if args.desktop else 'following-empty.png')
            page.screenshot(path=str(screenshot))
            page.evaluate("following=new Set(['fixture-a']);updateFollowing()")
            page.screenshot(path=str(OUT / ('native-following.png' if args.desktop else 'following.png')))
            if args.desktop:
                page.click('#windowClose')
            else:
                browser.close()
    finally:
        if process:
            try:
                process.wait(timeout=20)
            except subprocess.TimeoutExpired:
                process.terminate()
                process.wait(timeout=10)
        (OUT / ('native-results.json' if args.desktop else 'results.json')).write_text(
            json.dumps(dict(checks=results, errors=errors), ensure_ascii=False, indent=2), encoding='utf-8')


if __name__ == '__main__':
    main()
