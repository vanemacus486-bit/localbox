"""Offline duration boundaries and real Edge UI/playback regressions.

Only synthetic rows are used. Every browser request is fulfilled locally or
aborted; no account, resolver, synchronization or exclusion operations run.
Run: venv/Scripts/python.exe -m unittest test_duration_filter -v
"""
import ast
import base64
import json
import math
import tempfile
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import sync_playwright
from bridge_frontend import load_template

ROOT = Path(__file__).resolve().parent
ORIGIN = "http://duration.fixture.test/"


def fixture_html():
    data = {}
    for prefix, key in enumerate(("fav", "hot", "other", "like", "bin"), 1):
        data[key] = [dict(aweme_id=f"{prefix}{i:08d}",
                          desc=f"{'needle' if i % 2 == 0 else 'other'} fixture {i}",
                          author="synthetic author", author_uid=str(prefix),
                          cover="", url="", duration_ms=60000 if i < 650 else 300000,
                          dur=60 if i < 650 else 300, media_kind="video", window="2026Q4")
                     for i in range(950)]
    batches = {key: [dict(name=f"batch {start // 250 + 1}", q="2026Q4",
                         part=start // 250 + 1, parts=4, count=len(items[start:start+250]),
                         ids=[d["aweme_id"] for d in items[start:start+250]])
                     for start in range(0, len(items), 250)]
               for key, items in data.items()}
    cats = {key: dict(label=key, hint="synthetic", builtin=key == "hot") for key in ("hot", "other")}
    replacements = {"__DATA__": json.dumps(data), "__BATCHES__": json.dumps(batches),
                    "__CATS__": json.dumps(cats), "__PROTOCOL__": json.dumps("fixture:no-op"),
                    "__BUILD__": "0", "__SNAPSHOT__": "synthetic", "__FAVICON__": "", "__MARK__": ""}
    html = load_template().replace('<script src="bridge-auth.js"></script>', '<script>window.BRIDGE_AUTH="synthetic-offline";</script>')
    for token, value in replacements.items():
        html = html.replace(token, value)
    return html


class DurationDataTests(unittest.TestCase):
    def test_actual_loader_preserves_milliseconds_and_normalizes_invalid_values(self):
        # Execute the actual pure loader functions without importing the account builder.
        source = ast.parse((ROOT / "douyin_lib.py").read_text(encoding="utf-8"))
        functions = [node for node in source.body if isinstance(node, ast.FunctionDef)
                     and node.name in ("media_fields", "load_rows")]
        self.assertEqual(len(functions), 2)
        namespace = {"json": json, "math": math, "quarter_of": lambda _: None}
        exec(compile(ast.Module(body=functions, type_ignores=[]), "douyin_lib.py", "exec"), namespace)
        values = [0.5, 59999, 60000, 299999, 300000, 899999, 900000,
                  None, 0, -1, float("nan"), float("inf"), -float("inf"), "60000", True]
        rows = [dict(aweme_id=str(i+1), duration_ms=ms) for i, ms in enumerate(values)]
        rows += [dict(aweme_id="100", duration_ms=59999, kind="live"),
                 dict(aweme_id="101", duration_ms=60000, aweme_type=68),
                 dict(aweme_id="102", duration_ms=60000, images=[{}])]
        with tempfile.TemporaryDirectory(prefix="bridge-duration-") as directory:
            path = Path(directory) / "rows.json"
            path.write_text(json.dumps(rows), encoding="utf-8")
            loaded = namespace["load_rows"](path, "fav")
        self.assertEqual([d["duration_ms"] for d in loaded[:7]], values[:7])
        self.assertTrue(all(d["duration_ms"] is None for d in loaded[7:15]))
        self.assertTrue(all(d["dur"] == 0 for d in loaded[15:]))
        self.assertEqual(loaded[0]["dur"], 0)
        self.assertEqual(loaded[1]["dur"], 59)
        json.dumps(loaded, allow_nan=False)


class DurationUITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pw = sync_playwright().start()
        cls.browser = cls.pw.chromium.launch(channel="msedge", headless=True,
                                             args=["--no-first-run"])
        cls.html = fixture_html()

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.pw.stop()

    def setUp(self):
        self.context = self.browser.new_context(viewport={"width": 1536, "height": 864},
                                                service_workers="block")
        self.errors = []
        self.writes = []
        def route(request):
            if request.request.method not in ("GET", "HEAD", "OPTIONS"):
                self.writes.append(request.request.method)
            if request.request.url == ORIGIN:
                request.fulfill(status=200, content_type="text/html; charset=utf-8", body=self.html)
            else:
                request.abort()
        self.context.route("**/*", route)
        self.page = self.context.new_page()
        self.page.on("pageerror", lambda error: self.errors.append(str(error)))
        self.page.goto(ORIGIN, wait_until="load")
        self.page.evaluate("""() => {
          window.__plays=0;
          window.__realPlayMedia=playMedia; window.__realEnsurePreload=ensurePreload;
          playMedia=()=>{__plays++};
          ensurePreload=()=>{};
        }""")
        self.page.click('#tabs [data-tab="like"]')

    def tearDown(self):
        self.context.close()
        self.assertEqual(self.errors, [])
        self.assertEqual(self.writes, [])

    def choose(self, value):
        if not self.page.locator("#durationMenu").evaluate("e=>e.open"):
            self.page.click("#durationMenu summary")
        self.page.click(f'#durationFilter [data-duration="{value}"]')

    def test_exact_boundaries_unknown_and_explicit_non_video(self):
        result = self.page.evaluate("""() => {
          const rows=[0.5,59999,60000,299999,300000,899999,900000,
            undefined,null,0,-1,NaN,Infinity,-Infinity,'60000',true].map(duration_ms=>({duration_ms}));
          const groups=rows.map(d=>Object.keys(DURATION_RANGES).filter(k=>k!=='all'&&durationMatches(d,k)));
          const nonVideo=[{kind:'live'},{kind:'album'},{kind:'image'},{media_kind:'live'},
            {media_type:'image'},{aweme_type:68},{images:[{}]},{image_post_info:{images:[{}]}},
            {is_live:true},{is_live_photo:true},{is_image:true},{kind:'live',media_kind:'video'}];
          return {groups, excluded:nonVideo.every(meta=>{
            const d={duration_ms:59999,...meta};
            return durationMatches(d,'unknown') && !durationMatches(d,'short');
          }), legacyUnknown:durationMatches({dur:59},'unknown')};
        }""")
        self.assertEqual(result["groups"], [[k] for k in
                         ["short", "short", "medium", "medium", "long", "long", "longest"]]
                         + [["unknown"]] * 9)
        self.assertTrue(result["excluded"])
        self.assertTrue(result["legacyUnknown"])

    def test_ui_intersection_pagination_navigation_and_restore_batch(self):
        self.page.evaluate("setBatch(2)")
        self.choose("medium")
        self.assertEqual(self.page.locator('#grid .card').count(), 300)
        self.assertEqual(self.page.locator('#durationFilter [aria-pressed="true"]').count(), 1)
        self.assertTrue(self.page.locator('#spager').is_visible())
        for control in ("#newer", "#older", "#posBtn"):
            self.assertTrue(self.page.locator(control).is_disabled())
        self.assertTrue(self.page.evaluate("[...document.querySelectorAll('#posPop button')].every(b=>b.disabled)"))
        self.page.evaluate("jump(1); jumpQuarter(-1); openPos()")
        self.assertEqual(self.page.evaluate("ST.like.batch"), 2)
        self.page.keyboard.press("]")
        self.assertEqual(self.page.evaluate("ST.like.batch"), 2)
        self.page.keyboard.press("PageDown")
        self.assertEqual(self.page.evaluate("ST.like.spage"), 1)
        self.page.click("#snext")
        self.assertEqual(self.page.locator('#grid .card').count(), 50)
        self.assertTrue(self.page.locator('#snext').is_disabled())
        self.page.click("#searchBtn")
        self.page.locator("#search").fill("needle")
        self.page.locator("#search").press("Enter")
        self.assertEqual(self.page.evaluate("hitAll(ST.like.q).length"), 325)
        self.assertEqual(self.page.evaluate("ST.like.spage"), 0)
        self.page.click("#snext")
        self.assertEqual(self.page.locator('#grid .card').count(), 25)
        self.page.click("#sclr")
        self.assertEqual(self.page.evaluate("hitAll('').length"), 650)
        self.assertEqual(self.page.evaluate("ST.like.duration"), "medium")
        self.choose("all")
        # 贯通视图：清掉筛选后回到离开前那一批（批头贴顶栏下沿）。
        # 上下文段（前一批 / 后两批）也会挂上，所以已挂卡片数 >= 当前批条数。
        self.assertEqual(self.page.evaluate("ST.like.batch"), 2)
        self.assertGreaterEqual(self.page.locator('#grid .card').count(), 250)
        self.assertFalse(self.page.locator('#spager').is_visible())
        self.assertFalse(self.page.locator('#newer').is_disabled())

    def test_full_playback_pool_sequence_roam_and_page_independence(self):
        # 筛选态：播放池 = 命中结果（跨批、不分页），和原来一致
        self.choose("medium")
        filtered = self.page.evaluate("""() => {
          const list=playList(), first=list[0].aweme_id;
          const nx=nextForPlay(list[299].aweme_id);
          const back=prevForPlay(list[300].aweme_id);
          const terminal=nextForPlay(list[list.length-1].aweme_id);
          const original=Math.random; let chosen, same, fullRandom;
          try {
            Math.random=()=>0.999999;
            setMode('roam'); chosen=nextForPlay(first);
            ST.like.spage=1; same=nextForPlay(first);
            fullRandom=chosen.id===list[list.length-1].aweme_id;
          } finally { Math.random=original; }
          return {size:list.length,visible:visible().length,cross:nx.id===list[300].aweme_id,
            back:back.id===list[299].aweme_id,terminal:terminal===null,
            fullRandom,same:chosen.id===same.id,batch:ST.like.batch};
        }""")
        self.assertEqual(filtered, dict(size=650, visible=300, cross=True, back=True,
                                        terminal=True, fullRandom=True, same=True, batch=0))
        # 清筛选回到贯通视图：播放池 = 当前视图全部批次（页面就是这一条长河），可跨批续播
        self.choose("all")
        feed = self.page.evaluate("""() => {
          setMode('seq');   // 上一步切过漫游；跨批续播要在顺序模式下看
          const bs = BATCHES[viewKey()], a = bs[0].items;
          const nx = nextForPlay(a[a.length-1].aweme_id);
          return {pool: playList().length, batches: bs.length,
            all: bs.reduce((n,b)=>n+b.items.length,0),
            crossId: nx && nx.id, crossBatch: nx && nx.batch,
            firstOfSecond: bs[1].items[0].aweme_id,
            terminal: nextForPlay(bs[bs.length-1].items.slice(-1)[0].aweme_id) === null};
        }""")
        self.assertEqual(feed["pool"], feed["all"])
        self.assertEqual(feed["crossId"], feed["firstOfSecond"])
        self.assertEqual(feed["crossBatch"], 1)
        self.assertTrue(feed["terminal"])

    def test_condition_change_keeps_current_playback_and_replaces_next_pool(self):
        result = self.page.evaluate("""() => {
          openPlay(DATA.like[0].aweme_id);
          const current=playId, token=playToken, plays=__plays;
          const video=document.createElement('video'); video.id='fixture-current-video';
          video.dataset.aid=current; document.querySelector('#play .screen').appendChild(video);
          const resources={id:current,els:[]}; preSelf=resources;
          setDuration('long');
          const nx=nextForPlay(playId);
          const kept=playId===current && playToken===token && __plays===plays
            && document.getElementById('fixture-current-video')===video && preSelf===resources;
          setMode('roam'); const chosen=nextForPlay(playId);
          setDuration('medium'); const changed=nextForPlay(playId);
          setDuration('unknown'); const empty=nextForPlay(playId);
          return {kept,nextLong:nx && durationMatches(itemOf(nx.id),'long'),
            changed:chosen.id!==changed.id && durationMatches(itemOf(changed.id),'medium'),
            empty:empty===null && playList().length===0,stillPlaying:playId===current};
        }""")
        self.assertEqual(result, dict(kept=True, nextLong=True, changed=True, empty=True, stillPlaying=True))

    def test_real_decoded_video_continues_then_advances_into_new_results(self):
        encoded = self.page.evaluate("""async () => {
          const canvas=document.createElement('canvas'); canvas.width=160; canvas.height=90;
          const g=canvas.getContext('2d'), stream=canvas.captureStream(15), chunks=[];
          const recorder=new MediaRecorder(stream,{mimeType:'video/webm;codecs=vp8'});
          recorder.ondataavailable=e=>chunks.push(e.data);
          const stopped=new Promise(resolve=>recorder.onstop=resolve);
          recorder.start();
          const timer=setInterval(()=>{g.fillStyle='#bba782';g.fillRect(0,0,160,90);
            g.fillStyle='#202020';g.fillText(String(Date.now()),5,45)},60);
          await new Promise(resolve=>setTimeout(resolve,2000));recorder.stop();await stopped;
          clearInterval(timer);stream.getTracks().forEach(t=>t.stop());
          return await new Promise(resolve=>{const r=new FileReader();r.onload=()=>resolve(r.result.split(',')[1]);
            r.readAsDataURL(new Blob(chunks,{type:'video/webm'}))});
        }""")
        media = base64.b64decode(encoded)
        def local_media(route):
            parsed = urlsplit(route.request.url)
            headers = {"Access-Control-Allow-Origin": "*"}
            if parsed.path == "/resolve":
                aid = parse_qs(parsed.query)["aweme_id"][0]
                route.fulfill(status=200, content_type="application/json", headers=headers,
                              body=json.dumps(dict(ok=True, kind="video", url=ORIGIN+"media/"+aid+".webm")))
            elif parsed.path.endswith(".webm"):
                route.fulfill(status=200, content_type="video/webm", headers=headers, body=media)
            elif parsed.path in ("/ping", "/log"):
                route.fulfill(status=200, content_type="application/json", headers=headers, body='{"ok":true}')
            else:
                route.fallback()
        self.context.route("**/*", local_media)
        self.page.evaluate("playMedia=__realPlayMedia; ensurePreload=__realEnsurePreload")
        self.page.click('#grid .card >> nth=0 >> .desc')
        self.page.wait_for_function("curVideo() && curVideo().readyState>=2 && !curVideo().paused && curVideo().currentTime>0.1")
        self.page.evaluate("""() => {
          window.__current=curVideo(); __current.loop=true;
          window.__before={id:playId,token:playToken,src:__current.currentSrc,time:__current.currentTime};
          setDuration('long');
        }""")
        self.page.wait_for_timeout(250)
        kept = self.page.evaluate("""() => ({same:curVideo()===__current,
          session:playToken===__before.token && playId===__before.id,
          source:curVideo().currentSrc===__before.src,playing:!curVideo().paused,
          clock:curVideo().currentTime>__before.time,width:curVideo().videoWidth})""")
        self.assertTrue(all(kept.values()), kept)
        self.page.evaluate("curVideo().loop=false; curVideo().pause(); onEnded()")
        self.page.wait_for_function("curVideo() && durationMatches(itemOf(playId),'long') && curVideo().readyState>=2")
        self.assertEqual(self.page.evaluate("ST.like.batch"), 0)
        self.assertEqual(self.page.evaluate("playList().length"), 300)
        self.page.evaluate("closePlay()")

    def test_independent_tabs_categories_and_memory_only(self):
        self.choose("medium")
        self.page.click('#sidebarCatsInner .cat-nav[data-cat-key="hot"]')
        self.choose("long")
        self.page.click('#catTabs [data-key="other"]')
        self.assertEqual(self.page.evaluate("ST.hot.duration"), "all")
        self.choose("medium")
        self.assertTrue(self.page.evaluate("""() => {
          const list=playList();
          return list.length===650 && list.every(d=>itemOf(d.aweme_id)===d)
            && nextForPlay(list[299].aweme_id).id===list[300].aweme_id;
        }"""))
        self.choose("unknown")
        self.page.click('#catTabs [data-key="hot"]')
        self.assertEqual(self.page.evaluate("ST.hot.duration"), "long")
        self.page.click('#tabs [data-tab="fav"]')
        self.assertEqual(self.page.evaluate("ST.fav.duration"), "all")
        self.page.click('#tabs [data-tab="like"]')
        self.assertEqual(self.page.evaluate("ST.like.duration"), "medium")
        self.page.evaluate("saveSpot()")
        stored = self.page.evaluate("sessionStorage.getItem(SPOT)")
        self.assertNotIn("duration", stored)
        self.page.reload(wait_until="load")
        self.assertTrue(self.page.evaluate("Object.values(ST).every(s=>s.duration==='all') && Object.values(CAT_ST).every(s=>s.duration==='all')"))

    def test_cache_empty_results_data_removal_and_small_windows(self):
        self.choose("medium")
        result = self.page.evaluate("""() => {
          const a=hitAll('needle'), b=hitAll('  NEEDLE  ');
          const old=DATA.like;
          DATA.like=old.slice(1); const removed=hitAll('needle'); DATA.like=old;
          setDuration('long'); const changed=hitAll('needle');
          setDuration('unknown');
          return {cached:a===b,removed:removed.length===a.length-1,
            changed:changed!==a && changed.length===150,empty:visible().length===0 && playList().length===0};
        }""")
        self.assertTrue(all(result.values()), result)
        self.assertTrue(self.page.locator('#sprev').is_disabled())
        self.assertTrue(self.page.locator('#snext').is_disabled())
        for width in (320, 390, 760, 1536):
            self.page.set_viewport_size({"width": width, "height": 864})
            self.choose("medium")
            self.assertTrue(self.page.locator('#snext').is_visible())
            self.assertTrue(self.page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"))
            self.page.click("#durationMenu summary")
            for button in self.page.locator('#durationFilter button').all():
                self.assertTrue(button.is_visible())
                box = button.bounding_box()
                self.assertLessEqual(box["x"] + box["width"], width + 1)
            self.choose("all")


if __name__ == "__main__":
    unittest.main()
