# -*- coding: utf-8 -*-
"""Real Edge regressions for the assembled frontend; synthetic and offline only.

Run: venv\\Scripts\\python.exe test_frontend_optimizations.py
Or:  venv\\Scripts\\python.exe -m unittest test_frontend_optimizations -v
Evidence: _runs/frontend-optimizations.json (also written after failing tests).
No library/account files are imported. Only this fixture origin is fulfilled;
all other HTTP(S) requests, including the resolver, are aborted. Tests observe
runtime DOM, trusted clicks/keys, Chromium IME events and computed geometry.
"""
import base64
import hashlib
import json
import time
import unittest
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

from bridge_frontend import load_template

ROOT = Path(__file__).resolve().parent
ORIGIN = "http://frontend-optimizations.fixture.test/"
OUTPUT = ROOT / "_runs" / "frontend-optimizations.json"
# One synthetic 1x1 PNG. No images or metadata are read from the library.
COVER = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jN1kAAAAASUVORK5CYII="
)
MISSING_ID = "200000001"
VIEWPORTS = (320, 390, 680, 760, 960, 1536)
COLUMNS = (4, 5, 6, 8)


def fixture_html(size=1250):
    """Fill current load_template().replace('<script src="bridge-auth.js"></script>', '<script>window.BRIDGE_AUTH="synthetic-offline";</script>') with ample publish/hit/digg metadata."""
    def rows(n, prefix, cohort):
        return [dict(
            aweme_id=f"{prefix}{i:08d}",
            desc=f"fixture {cohort} {i} searchable 中文 测试 #合成标签 #键盘操作",
            author=f"合成作者-{i % 50}-LongAuthorName用于验证作者优先显示",
            author_uid=str(10000 + i % 50),
            cover="", url=f"{ORIGIN}synthetic-video/{prefix}{i:08d}",
            dur=75, create_time=1700000000-i, kind="video",
            publish=f"2026-10-{28-i % 28:02d} 12:34:56",
            digg=1234567+i, hit=["fixture", "中文", "合成标签", "很长的标签用于横向滚动"],
            tag="2026Q4", q="2026Q4", win="2026Q4", window="2026Q4 第1批 · 合成来源",
            time_window="2026-10", sources="收藏 / 喜欢",
        ) for i in range(n)]
    data = {"fav": rows(650, "1", "favorite-only"),
            "hot": rows(650, "2", "category-only"),
            "other": rows(180, "5", "other-category-only"),
            "like": rows(size, "3", "liked-only"),
            "bin": rows(60, "4", "recycled-only")}
    batches = {}
    for key, items in data.items():
        batches[key] = [dict(name=f"fixture batch {j // 600 + 1}",
                            q="2026Q4", part=j // 600 + 1,
                            parts=(len(items)+599)//600, count=len(items[j:j+600]),
                            ids=[d["aweme_id"] for d in items[j:j+600]])
                        for j in range(0, len(items), 600)]
    replacements = {"__DATA__": json.dumps(data, ensure_ascii=False),
                    "__BATCHES__": json.dumps(batches),
                    "__CATS__": json.dumps({"hot": {"label": "测试分类", "hint": "synthetic", "terms": []},
                                            "other": {"label": "测试分类乙", "hint": "synthetic", "terms": []}}),
                    "__PROTOCOL__": json.dumps("fixture:no-op"), "__BUILD__": "0",
                    "__SNAPSHOT__": "frontend-optimizations-synthetic", "__FAVICON__": "", "__MARK__": ""}
    html = load_template().replace('<script src="bridge-auth.js"></script>', '<script>window.BRIDGE_AUTH="synthetic-offline";</script>')
    for token, value in replacements.items():
        html = html.replace(token, value)
    return html


class FrontendOptimizationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = fixture_html()
        cls.report = dict(
            synthetic_only=True, fixture_rows={"fav": 650, "hot": 650, "other": 180, "like": 1250, "bin": 60},
            fixture_sha256=hashlib.sha256(cls.html.encode()).hexdigest(),
            network_policy="Only synthetic fixture HTML and PNG covers fulfilled; all other browser requests aborted",
            blocked_request_counts={}, unexpected_write_requests=[], pageerrors=[], cases=[],
        )
        cls.pw = sync_playwright().start()
        try:
            cls.browser = cls.pw.chromium.launch(channel="msedge", headless=True,
                                                 args=["--no-first-run"])
        except Exception:
            cls.pw.stop()
            raise
        cls.report["browser"] = cls.browser.version
        cls.report["channel"] = "msedge"

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.pw.stop()
        cls.report["passed"] = sum(c["passed"] for c in cls.report["cases"])
        cls.report["total"] = len(cls.report["cases"])
        OUTPUT.parent.mkdir(parents=True, exist_ok=True)
        OUTPUT.write_text(json.dumps(cls.report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\nEVIDENCE {OUTPUT.relative_to(ROOT)}: {cls.report['passed']}/{cls.report['total']} cases passed", flush=True)

    def run(self, result=None):
        started = time.perf_counter()
        self.evidence = []
        result = super().run(result)
        failures = [text for test, text in result.failures + result.errors
                    if test.id() == self.id() or test.id().startswith(self.id()+" (")]
        self.report["cases"].append(dict(name=self._testMethodName, passed=not failures,
                                         elapsed_ms=round((time.perf_counter()-started)*1000, 2),
                                         evidence=self.evidence, failures=failures))
        return result

    def setUp(self):
        self.contexts = []
        self.context, self.page = self.new_page()

    def tearDown(self):
        for context in reversed(self.contexts):
            context.close()

    def new_page(self, **options):
        opts = dict(viewport={"width": 1536, "height": 864}, service_workers="block")
        opts.update(options)
        context = self.browser.new_context(**opts)
        self.contexts.append(context)
        def route_request(route):
            request = route.request
            parsed = urlsplit(request.url)
            if request.url == ORIGIN and request.method == "GET":
                route.fulfill(status=200, content_type="text/html; charset=utf-8", body=self.html)
            elif (parsed.netloc == urlsplit(ORIGIN).netloc and parsed.path.startswith("/covers/")
                  and parsed.path.endswith(".jpg") and request.method == "GET"
                  and parsed.path != f"/covers/{MISSING_ID}.jpg"):
                route.fulfill(status=200, content_type="image/png", body=COVER)
            else:
                key = parsed.scheme+":"+request.resource_type
                counts = self.report["blocked_request_counts"]
                counts[key] = counts.get(key, 0)+1
                if request.method not in ("GET", "HEAD", "OPTIONS"):
                    self.report["unexpected_write_requests"].append(dict(
                        case=self._testMethodName, method=request.method, resource_type=request.resource_type))
                route.abort()
        context.route("**/*", route_request)
        page = context.new_page()
        page.set_default_timeout(5000)
        page.on("pageerror", lambda error: self.report["pageerrors"].append(
            dict(case=self._testMethodName, message=str(error))))
        page.goto(ORIGIN, wait_until="load")
        page.wait_for_function("document.querySelectorAll('#grid .card').length > 0")
        self.install_side_effect_mocks(page)
        return context, page

    @staticmethod
    def install_side_effect_mocks(page):
        # These three effects are expressly outside the UI seam being exercised.
        page.evaluate("""() => {
          window.__effects = {play:[],preload:[],exclude:[],clicks:[]};
          playMedia = (id,d) => { __effects.play.push({id,author:d.author_uid}); };
          ensurePreload = id => { __effects.preload.push(id); };
          postExclude = (...args) => { __effects.exclude.push(args); return Promise.resolve({ok:true,n:0,count:0}); };
          document.addEventListener('click', e => {
            const b=e.target.closest('#grid button'); if (b) __effects.clicks.push({trusted:e.isTrusted,
              action:b.dataset.action || 'tag',tagName:b.tagName,id:b.closest('.card')?.dataset.id});
          }, true);
        }""")

    def check(self, name, passed, evidence):
        self.evidence.append(dict(check=name, passed=bool(passed), actual=evidence))
        self.assertTrue(passed, f"{name}: {json.dumps(evidence, ensure_ascii=False)}")

    def select_tab(self, key, page=None):
        page = page or self.page
        if page.locator("#sidebarOpen").is_visible():
            page.locator("#sidebarOpen").click()
        selector = '#sidebarCatsInner [data-cat-key="hot"]' if key == 'hot' else f'#tabs [data-tab="{key}"]'
        page.locator(selector).click()
        page.wait_for_function("key => document.body.dataset.tab === key", arg=key)

    def open_search(self, page=None):
        page = page or self.page
        if not page.locator("#search").is_visible():
            page.locator("#searchBtn").click()
        page.locator("#search").focus()

    def wait_search(self, query, page=None):
        page = page or self.page
        page.wait_for_function("""q => document.getElementById('grid').getAttribute('aria-busy') === 'false'
          && document.getElementById('search').value === q && ST[tab].q === q""", arg=query)

    def test_tab_switch_limits_card_work_and_restores_scrolled_rows(self):
        self.page.evaluate('''() => {
          const original = cardHTML;
          window.cardBuilds = 0;
          cardHTML = (...args) => { cardBuilds++; return original(...args); };
        }''')
        def settle():
            self.page.evaluate('''async () => {
              for (let i=0; i<6; i++) await new Promise(requestAnimationFrame);
            }''')

        def inspect():
            settle()
            return self.page.evaluate('''() => {
              const cards = [...document.querySelectorAll('#grid .card')];
              const visible = cards.filter(c => {
                const r = c.getBoundingClientRect();
                return r.bottom > 0 && r.top < innerHeight;
              });
              return {visible:visible.length, missing:visible.filter(c=>!c.querySelector('.shot-play')).length,
                live:cards.filter(c=>c.firstElementChild).length, builds:cardBuilds, anchor:captureAnchor()};
            }''')

        for key, index in [('like', 470), ('fav', 250)]:
            self.page.evaluate('cardBuilds = 0')
            self.select_tab(key)
            first = inspect()
            self.check('tab entry builds only nearby rows', 0 < first['builds'] < 80 and
                       first['visible'] and not first['missing'], first)
            self.page.evaluate('i => mountedCards()[i].scrollIntoView({block:"center"})', index)
            deep = inspect()
            self.check('fast scroll paints every visible card', deep['visible'] and not deep['missing']
                       and deep['live'] < 80, deep)
            if key == 'like':
                saved = deep['anchor']
        self.select_tab('like')
        back = inspect()
        self.check('return keeps the same row and pixel offset', back['anchor']['id'] == saved['id']
                   and abs(back['anchor']['top'] - saved['top']) <= 1 and not back['missing'], back)
        for cols in [8, 4]:
            self.page.evaluate('n => setCols(n, false)', cols)
            resized = inspect()
            self.check('column changes keep viewport filled', resized['visible'] and not resized['missing'], resized)
        self.page.evaluate('''() => {
          ST.like.focus = mountedCards()[100].dataset.id;
          paintFocus().querySelector('.shot-play').focus({preventScroll:true});
          move(1);
        }''')
        settle()
        self.assertTrue(self.page.evaluate('''() => document.activeElement === mountedCards()[101].querySelector('.shot-play')
          && ST.like.focus === mountedCards()[101].dataset.id'''))

    def test_continuous_input_coalesces_and_preserves_navigation_nodes(self):
        self.select_tab("like")
        self.open_search()
        self.page.evaluate("""() => {
          window.__navRefs=['sYears','sQuarters','strip'].map(id=>({id,
            nodes:[...document.getElementById(id).querySelectorAll('*')]}));
          window.__searchProbe={renders:0,mutations:0,busy:[]};
          const original=render; render=function(...args){__searchProbe.renders++;return original.apply(this,args)};
          new MutationObserver(ms=>{__searchProbe.mutations+=ms.length}).observe(document.getElementById('grid'),{childList:true});
          new MutationObserver(ms=>{for(const m of ms)__searchProbe.busy.push(m.target.getAttribute('aria-busy'))})
            .observe(document.getElementById('grid'),{attributes:true,attributeFilter:['aria-busy']});
        }""")
        self.page.locator("#search").press_sequentially("fixture", delay=0)
        busy = self.page.locator("#grid").get_attribute("aria-busy")
        self.wait_search("fixture")
        result = self.page.evaluate("""() => ({...__searchProbe,
          nodes:__navRefs.map(x=>({id:x.id,count:x.nodes.length,same:x.nodes.every((n,i)=>n===document.getElementById(x.id).querySelectorAll('*')[i])})),
          q:ST.like.q,count:document.querySelectorAll('#grid .card').length,
          status:document.getElementById('searchStatus').textContent,
          live:document.getElementById('searchStatus').getAttribute('aria-live'),
          finalBusy:document.getElementById('grid').getAttribute('aria-busy')})""")
        result["busy_after_typing"] = busy
        self.check("rapid native input schedules busy then one committed render",
                   busy == "true" and result["renders"] == 1 and result["mutations"] > 0
                   and result["finalBusy"] == "false", result)
        self.check("search leaves all year/quarter/batch descendant nodes intact",
                   all(n["count"] > 0 and n["same"] for n in result["nodes"]), result["nodes"])
        self.check("search exposes correct result count and polite status",
                   result["count"] == 300 and "1250" in result["status"] and result["live"] == "polite", result)

    def test_unchanged_render_preserves_cards_images_and_focused_control(self):
        self.page.locator("#grid .card").first.locator("img").wait_for(state="visible")
        self.page.wait_for_function("document.querySelector('#grid img').complete && document.querySelector('#grid img').naturalWidth > 0")
        self.page.locator("#grid .desc").first.focus()
        result = self.page.evaluate("""() => {
          const cards=[...document.querySelectorAll('#grid .card')], imgs=cards.map(c=>c.querySelector('img')),
            focused=document.activeElement;
          render(); render();
          return {count:cards.length,allCardsSame:cards.every((c,i)=>c===document.querySelectorAll('#grid .card')[i]),
            allImagesSame:imgs.every((img,i)=>img===document.querySelectorAll('#grid .card')[i].querySelector('img')),
            decoded:imgs[0].naturalWidth,focusSame:document.activeElement===focused};
        }""")
        self.check("unchanged render retains card and decoded img identities plus focus",
                   result["count"] == 600 and result["allCardsSame"] and result["allImagesSame"]
                   and result["decoded"] > 0 and result["focusSame"], result)

    def test_drop_row_render_removes_only_target_and_retains_other_nodes(self):
        self.select_tab("hot")
        result = self.page.evaluate("""() => {
          const cards=[...document.querySelectorAll('#grid .card')], target=cards[10], id=target.dataset.id;
          const kept=cards.filter(c=>c!==target).map(c=>({c,img:c.querySelector('img'),id:c.dataset.id}));
          const before={hot:DATA.hot.length,fav:DATA.fav.length,like:DATA.like.length};
          dropRow(id); render();
          return {id,before,after:{hot:DATA.hot.length,fav:DATA.fav.length,like:DATA.like.length},
            targetDisconnected:!target.isConnected,count:document.querySelectorAll('#grid .card').length,
            remainingSame:kept.every(x=>x.c===document.querySelector('#grid [data-id="'+x.id+'"]') && (!x.img || x.img===x.c.querySelector('img'))),
            writes:__effects.exclude.length};
        }""")
        self.check("dropRow plus render deletes only target, retaining all sibling cards/images",
                   result["targetDisconnected"] and result["count"] == 599 and result["remainingSame"]
                   and result["after"] == dict(hot=649, fav=650, like=1250) and result["writes"] == 0, result)

    def test_search_pagination_and_fast_tab_switch_keep_queries_separate(self):
        self.select_tab("like")
        self.open_search()
        self.page.locator("#search").fill("liked-only")
        self.wait_search("liked-only")
        first = self.page.locator("#grid .card").evaluate_all("els=>els.map(e=>e.dataset.id)")
        self.page.locator("#snext").click()
        second = self.page.locator("#grid .card").evaluate_all("els=>els.map(e=>e.dataset.id)")
        self.check("search next page shows next 300 hits", len(first) == len(second) == 300
                   and not set(first).intersection(second) and first[0] == "300000000" and second[0] == "300000300",
                   dict(first=first[:2], second=second[:2], status=self.page.locator("#swhere").inner_text()))
        self.page.locator("#sprev").click()
        self.check("search previous page restores first result page",
                   self.page.locator("#grid .card").first.get_attribute("data-id") == first[0],
                   dict(first=self.page.locator("#grid .card").first.get_attribute("data-id")))
        # Type and leave before the 100ms commit; blur/tab must flush only the departing tab.
        self.page.locator("#search").fill("liked-only 1249")
        self.select_tab("fav")
        self.page.locator("#search").fill("favorite-only 649")
        self.select_tab("hot")
        self.page.locator("#search").fill("category-only 648")
        self.select_tab("like")
        self.wait_search("liked-only 1249")
        self.page.wait_for_timeout(180)  # Deliberately outlive every pending debounce.
        states = []
        for key, query, expected in (("like", "liked-only 1249", "300001249"),
                                     ("fav", "favorite-only 649", "100000649"),
                                     ("hot", "category-only 648", "200000648")):
            self.select_tab(key)
            self.wait_search(query)
            actual = self.page.evaluate("""() => ({tab,q:ST[tab].q,value:document.getElementById('search').value,
              page:ST[tab].spage,ids:[...document.querySelectorAll('#grid .card')].map(c=>c.dataset.id),
              busy:document.getElementById('grid').getAttribute('aria-busy')})""")
            states.append(actual)
            with self.subTest(tab=key):
                self.check("late search cannot cross tab state", actual["q"] == query and actual["value"] == query
                           and actual["ids"] == [expected] and actual["page"] == 0 and actual["busy"] == "false", actual)
        self.evidence.append(dict(check="all isolated tab states", actual=states))

    def test_composition_does_not_search_until_native_ime_commit(self):
        self.open_search()
        self.page.evaluate("""() => {
          window.__ime={renders:0,searches:0};
          const r=render,h=hitAll;
          render=function(...args){__ime.renders++;return r.apply(this,args)};
          hitAll=function(...args){__ime.searches++;return h.apply(this,args)};
          window.__imeGrid=[...document.querySelectorAll('#grid .card')];
        }""")
        cdp = self.context.new_cdp_session(self.page)
        cdp.send("Input.imeSetComposition", dict(text="zhong", selectionStart=5, selectionEnd=5))
        self.page.wait_for_timeout(160)
        during = self.page.evaluate("""() => ({...__ime,q:ST[tab].q,value:document.getElementById('search').value,
          same:__imeGrid.every((c,i)=>c===document.querySelectorAll('#grid .card')[i]),
          busy:document.getElementById('grid').getAttribute('aria-busy')})""")
        self.check("provisional IME text never searches or rebuilds", during["q"] == "" and during["value"] == "zhong"
                   and during["renders"] == 0 and during["searches"] == 0 and during["same"], during)
        cdp.send("Input.insertText", {"text": "中文"})
        self.wait_search("中文")
        final = self.page.evaluate("({q:ST[tab].q,renders:__ime.renders,searches:__ime.searches,count:document.querySelectorAll('#grid .card').length})")
        self.check("committed Chinese query searches once and settles", final["q"] == "中文"
                   and final["renders"] == 1 and final["count"] == 300, final)

    def test_pending_search_first_mouse_click_survives_blur_and_long_pointer_hold(self):
        for selector in (".shot-play", ".desc"):
            for hold_ms in (0, 180):
                with self.subTest(control=selector, hold_ms=hold_ms):
                    _, page = self.new_page()
                    self.open_search(page)
                    target = page.locator("#grid .card").first.locator(selector)
                    bounds = target.bounding_box()
                    self.assertIsNotNone(bounds)
                    point = dict(x=bounds["x"]+bounds["width"]/2, y=bounds["y"]+bounds["height"]/2)
                    page.mouse.move(**point)
                    page.evaluate("""() => {
                      window.__pointerProbe={events:[],inputAt:null,downAt:null};
                      window.__pressedCard=document.querySelector('#grid .card');
                      document.getElementById('search').addEventListener('input',()=>{__pointerProbe.inputAt=performance.now()});
                      for(const type of ['pointerdown','pointerup','click']) document.getElementById('grid').addEventListener(type,e=>{
                        if(type==='pointerdown')__pointerProbe.downAt=performance.now();
                        __pointerProbe.events.push({type,trusted:e.isTrusted,id:e.target.closest('.card')?.dataset.id});
                      },true);
                    }""")
                    page.locator("#search").fill("fixture-never-matches-987654321")
                    page.mouse.down()
                    if hold_ms:
                        page.wait_for_timeout(hold_ms)  # Must outlive the pending 100ms timer while pointer remains down.
                    during = page.evaluate("""() => ({busy:document.getElementById('grid').getAttribute('aria-busy'),
                      same:__pressedCard===document.querySelector('#grid .card'),count:document.querySelectorAll('#grid .card').length,
                      plays:__effects.play.length,events:__pointerProbe.events,
                      inputToDownMs:__pointerProbe.downAt-__pointerProbe.inputAt})""")
                    self.check("pending search keeps pressed card alive until mouse release",
                               during["busy"] == "true" and during["same"] and during["count"] == 600
                               and during["plays"] == 0 and 0 <= during["inputToDownMs"] < 100,
                               dict(control=selector,hold_ms=hold_ms,actual=during))
                    page.mouse.up()
                    page.locator("#play.on").wait_for(state="visible")
                    self.wait_search("fixture-never-matches-987654321", page)
                    after = page.evaluate("""() => ({id:playId,plays:__effects.play.map(p=>p.id),events:__pointerProbe.events,
                      count:document.querySelectorAll('#grid .card').length,busy:document.getElementById('grid').getAttribute('aria-busy')})""")
                    self.check("first trusted click plays original visible card exactly once then flushes search",
                               after["id"] == "100000000" and after["plays"] == ["100000000"] and after["count"] == 0
                               and after["busy"] == "false" and [e["type"] for e in after["events"]] == ["pointerdown","pointerup","click"]
                               and all(e["trusted"] for e in after["events"]),
                               dict(control=selector,hold_ms=hold_ms,actual=after))

    def test_composition_same_as_cancelled_pending_query_still_renders_final_results(self):
        self.open_search()
        absent = "fixture-never-matches-987654321"
        self.page.evaluate("""() => {
          window.__sameIme={renders:0,searches:0,events:[],inputAt:null,startAt:null};
          window.__sameImeCards=[...document.querySelectorAll('#grid .card')];
          const r=render,h=hitAll;
          render=function(...args){__sameIme.renders++;return r.apply(this,args)};
          hitAll=function(...args){__sameIme.searches++;return h.apply(this,args)};
          document.getElementById('search').addEventListener('input',()=>{if(__sameIme.inputAt===null)__sameIme.inputAt=performance.now()});
          for(const type of ['compositionstart','compositionend']) document.getElementById('search').addEventListener(type,e=>{
            if(type==='compositionstart')__sameIme.startAt=performance.now();
            __sameIme.events.push({type,trusted:e.isTrusted});
          });
        }""")
        self.page.locator("#search").fill(absent)
        self.page.locator("#search").press("Control+A")
        cdp = self.context.new_cdp_session(self.page)
        cdp.send("Input.imeSetComposition", dict(text="zhong",selectionStart=5,selectionEnd=5))
        self.page.wait_for_timeout(160)
        during = self.page.evaluate("""() => ({q:ST[tab].q,value:document.getElementById('search').value,
          renders:__sameIme.renders,searches:__sameIme.searches,count:document.querySelectorAll('#grid .card').length,
          same:__sameImeCards.every((c,i)=>c===document.querySelectorAll('#grid .card')[i]),
          inputToCompositionMs:__sameIme.startAt-__sameIme.inputAt})""")
        self.check("native composition cancels pending absent search before it can rebuild grid",
                   during["q"] == absent and during["value"] == "zhong" and during["renders"] == 0
                   and during["searches"] == 0 and during["same"] and during["count"] == 600
                   and 0 <= during["inputToCompositionMs"] < 100, during)
        cdp.send("Input.insertText", {"text": absent})
        self.wait_search(absent)
        after = self.page.evaluate("""() => ({q:ST[tab].q,value:document.getElementById('search').value,
          renders:__sameIme.renders,searches:__sameIme.searches,count:document.querySelectorAll('#grid .card').length,
          empty:document.querySelector('#grid .empty')?.textContent,
          clear:!!document.querySelector('#grid .empty #eclr'),events:__sameIme.events,
          busy:document.getElementById('grid').getAttribute('aria-busy')})""")
        self.check("same-value native IME commit rebuilds previously cancelled search and shows final empty results",
                   after["q"] == absent and after["value"] == absent and after["renders"] == 1
                   and after["count"] == 0 and "没有匹配结果" in (after["empty"] or "")
                   and after["clear"] and after["searches"] == 1 and after["busy"] == "false"
                   and [e["type"] for e in after["events"]] == ["compositionstart","compositionend"]
                   and after["events"][0]["trusted"], after)

    def test_author_real_click_opens_read_only_author_mode(self):
        self.select_tab("hot")
        card = self.page.locator("#grid .card").first
        author = card.locator(".au")
        author.click()
        self.page.locator('#libraryAuthor[open]').wait_for(state='visible')
        actual = self.page.evaluate("""() => {
          const rows = [...document.querySelectorAll('#libraryAuthor .la-work')];
          return {count:rows.length, allSameAuthor:rows.every(b=>itemOf(b.dataset.id)?.author_uid==='10000'),
            confirm:document.getElementById('modal3').classList.contains('on'),writes:__effects.exclude.length,
            play:__effects.play,click:__effects.clicks.at(-1),hotCount:DATA.hot.length};
        }""")
        self.check('trusted author click opens the read-only library dialog without playing',
                   actual['count'] > 1 and actual['allSameAuthor'] and not actual['confirm']
                   and not actual['writes'] and not actual['play'] and actual['hotCount'] == 650
                   and actual['click']['trusted'] and actual['click']['action'] == 'author', actual)

    def test_manage_author_is_separate_confirmation_without_preconfirmation_write(self):
        self.select_tab("hot")
        card = self.page.locator("#grid .card").first
        card.locator(".au").focus()
        card.locator(".manage-author").click()
        self.page.locator("#modal3.on").wait_for(state="visible")
        actual = self.page.evaluate("""() => ({title:document.getElementById('m3title').textContent,
          authorMode:!!authorMode,playOpen:document.getElementById('play').classList.contains('on'),
          writes:__effects.exclude.length,hotCount:DATA.hot.length,click:__effects.clicks.at(-1)})""")
        self.check("explicit manage-author click asks confirmation without mutating library",
                   actual["title"] == "移出「合成作者-0-LongAuthorName用于验证作者优先显示」的全部作品？" and not actual["authorMode"] and not actual["playOpen"]
                   and actual["writes"] == 0 and actual["hotCount"] == 650
                   and actual["click"]["trusted"] and actual["click"]["action"] == "exclude-author", actual)

    def test_native_cover_title_enter_space_and_close_restore_original_focus(self):
        self.select_tab("hot")
        for selector in (".shot-play", ".desc"):
            for key in ("Enter", "Space"):
                with self.subTest(control=selector, key=key):
                    control = self.page.locator("#grid .card").first.locator(selector)
                    tag = control.evaluate("e=>({tag:e.tagName,type:e.type})")
                    control.focus()
                    self.page.evaluate("window.__originalControl=document.activeElement; __effects.play=[]")
                    control.press(key)
                    self.page.locator("#play.on").wait_for(state="visible")
                    opened = self.page.evaluate("""() => ({id:playId,count:__effects.play.length,
                      focusedPlayer:document.activeElement===document.querySelector('#play .screen') && playerHud.hidden,click:__effects.clicks.at(-1)})""")
                    self.check("native button key opens requested playback", tag == dict(tag="BUTTON", type="button")
                               and opened["id"] == "200000000" and opened["count"] == 1 and opened["focusedPlayer"]
                               and opened["click"]["trusted"], dict(control=selector,key=key,opened=opened,element=tag))
                    self.page.keyboard.press('m')
                    self.page.locator('#plmore').click()
                    self.page.locator("#plclose").click()
                    self.page.wait_for_function('!document.fullscreenElement')
                    restored = self.page.evaluate("document.activeElement===window.__originalControl && !document.getElementById('play').classList.contains('on')")
                    self.check("closing playback restores exact initiating native control", restored,
                               dict(control=selector,key=key,restored=restored))

    def test_playback_dialog_tab_cycle_and_escape_restore_focus(self):
        initiator = self.page.locator("#grid .desc").first
        initiator.focus()
        self.page.evaluate("window.__dialogInitiator=document.activeElement")
        initiator.press("Enter")
        self.page.locator("#play.on").wait_for(state="visible")
        self.page.keyboard.press('Tab')
        bounds = self.page.evaluate("""() => {
          const dialog=document.getElementById('play');
          window.__dialogControls=[...dialog.querySelectorAll('button:not(:disabled),a[href],input:not(:disabled),select:not(:disabled),textarea:not(:disabled),[tabindex="0"]')]
            .filter(e=>e.tabIndex >= 0 && e.getClientRects().length && getComputedStyle(e).visibility!=='hidden');
          return {count:__dialogControls.length,first:__dialogControls[0].id,last:__dialogControls.at(-1).id};
        }""")
        self.page.evaluate("__dialogControls.at(-1).focus()")
        self.page.keyboard.press("Tab")
        forward = self.page.evaluate("document.activeElement===__dialogControls[0]")
        self.page.evaluate("__dialogControls[0].focus()")
        self.page.keyboard.press("Shift+Tab")
        backward = self.page.evaluate("document.activeElement===__dialogControls.at(-1)")
        sequence = []
        for key in ("Tab", "Tab", "Tab", "Shift+Tab", "Shift+Tab", "Shift+Tab"):
            self.page.keyboard.press(key)
            sequence.append(self.page.evaluate("""() => ({inside:document.getElementById('play').contains(document.activeElement),
              tag:document.activeElement.tagName,id:document.activeElement.id})"""))
        self.check("playback Tab and Shift+Tab wrap at boundaries and retain focus inside dialog",
                   bounds["count"] > 2 and forward and backward and all(s["inside"] for s in sequence),
                   dict(bounds=bounds,forward=forward,backward=backward,sequence=sequence))
        # Escape is a distinct close path from clicking the close control.
        if self.page.evaluate('!!document.fullscreenElement'):
            self.page.keyboard.press('f')
            self.page.wait_for_function('!document.fullscreenElement')
        self.page.keyboard.press("Escape")
        restored = self.page.evaluate("document.activeElement===__dialogInitiator && !document.getElementById('play').classList.contains('on')")
        self.check("Escape restores exact playback initiating control", restored, dict(restored=restored))

    def test_j_k_moves_native_control_focus_then_enter_plays_new_target(self):
        self.select_tab("hot")
        for selector in (".shot-play", ".desc"):
            for key, expected in (("j", "200000003"), ("k", "200000001")):
                with self.subTest(control=selector, key=key):
                    control = self.page.locator('#grid [data-id="200000002"]').locator(selector)
                    control.focus()
                    self.page.evaluate("__effects.play=[]")
                    control.press(key)
                    moved = self.page.evaluate("""() => ({logical:ST[tab].focus,
                      dom:document.activeElement.closest('#grid .card')?.dataset.id,
                      tag:document.activeElement.tagName,action:document.activeElement.dataset.action,
                      classes:document.activeElement.className})""")
                    self.check("J/K moves logical and native DOM focus to the same adjacent card",
                               moved["logical"] == expected and moved["dom"] == expected and moved["tag"] == "BUTTON",
                               dict(control=selector,key=key,expected=expected,actual=moved))
                    self.page.evaluate("window.__movedControl=document.activeElement")
                    self.page.keyboard.press("Enter")
                    self.page.locator("#play.on").wait_for(state="visible")
                    played = self.page.evaluate("({id:playId,plays:__effects.play.map(p=>p.id)})")
                    self.check("Enter after J/K activates the newly focused target",
                               played["id"] == expected and played["plays"] == [expected],
                               dict(control=selector,key=key,expected=expected,actual=played))
                    self.page.keyboard.press('m')
                    self.page.locator('#plmore').click()
                    self.page.locator("#plclose").click()
                    self.page.wait_for_function('!document.fullscreenElement')
                    self.check("closing after J/K returns to newly selected native control",
                               self.page.evaluate("document.activeElement===__movedControl"),
                               dict(control=selector,key=key,expected=expected))

    def test_removing_keyboard_focused_card_restores_focus_to_retained_neighbor(self):
        self.select_tab("hot")
        control = self.page.locator('#grid [data-id="200000002"] .desc')
        control.focus()
        self.page.evaluate("""() => {
          window.__beforeRemove=new Map([...document.querySelectorAll('#grid .card')].map(c=>[c.dataset.id,c]));
        }""")
        control.press("x")
        self.page.wait_for_function("!document.querySelector('#grid [data-id=\"200000002\"]')")
        actual = self.page.evaluate("""() => {
          const active=document.activeElement,card=active.closest('#grid .card');
          return {logical:ST.hot.focus,dom:card?.dataset.id||null,tag:active.tagName,
            native:!!card && active.tagName==='BUTTON',retained:!!card && __beforeRemove.get(card.dataset.id)===card,
            removed:!__beforeRemove.get('200000002').isConnected,
            count:document.querySelectorAll('#grid .card').length,writes:__effects.exclude.length,
            playOpen:document.getElementById('play').classList.contains('on')};
        }""")
        self.check("removing selected card preserves keyboard focus on an adjacent retained card",
                   actual["removed"] and actual["count"] == 599 and actual["native"] and actual["retained"]
                   and actual["logical"] == actual["dom"] and actual["dom"] in ("200000001", "200000003")
                   and actual["writes"] == 1 and not actual["playOpen"], actual)
        self.page.keyboard.press("Enter")
        self.page.locator("#play.on").wait_for(state="visible")
        self.check("Enter remains usable immediately after focused card removal",
                   self.page.evaluate("playId") == actual["dom"],
                   self.page.evaluate("({id:playId,plays:__effects.play.map(p=>p.id)})"))

    def test_native_tag_enter_and_space_apply_search(self):
        self.select_tab("hot")
        for key in ("Enter", "Space"):
            with self.subTest(key=key):
                if self.page.locator("#sclr").is_visible():
                    self.page.locator("#sclr").click()
                tag = self.page.locator('#grid .card button[data-q="中文"]').first
                element = tag.evaluate("e=>({tag:e.tagName,type:e.type})")
                tag.focus()
                tag.press(key)
                self.wait_search("中文")
                actual = self.page.evaluate("""() => ({q:ST.hot.q,count:document.querySelectorAll('#grid .card').length,
                  play:document.getElementById('play').classList.contains('on'),click:__effects.clicks.at(-1)})""")
                self.check("native tag activation searches without playing", element == dict(tag="BUTTON",type="button")
                           and actual["q"] == "中文" and actual["count"] == 300 and not actual["play"]
                           and actual["click"]["trusted"], dict(key=key,element=element,actual=actual))

    def test_missing_cover_fallback_remains_native_keyboard_playable(self):
        self.select_tab("hot")
        card = self.page.locator(f'#grid [data-id="{MISSING_ID}"]')
        card.locator(".thumbfail").wait_for(state="visible")
        button = card.locator(".shot-play")
        button.focus()
        button.press("Enter")
        self.page.locator("#play.on").wait_for(state="visible")
        actual = self.page.evaluate("""id => ({id:playId,plays:__effects.play.map(p=>p.id),
          fallback:document.querySelector('#grid [data-id="'+id+'"] .thumbfail').textContent,
          button:document.querySelector('#grid [data-id="'+id+'"] .shot-play').tagName,
          click:__effects.clicks.at(-1)})""", MISSING_ID)
        self.check("failed synthetic cover retains a keyboard operable play button",
                   actual["id"] == MISSING_ID and actual["plays"] == [MISSING_ID]
                   and actual["fallback"] == "封面缺失" and actual["button"] == "BUTTON"
                   and actual["click"]["trusted"], actual)

    def test_viewports_column_preferences_and_metadata_container_priority(self):
        self.select_tab("hot")
        for width in VIEWPORTS:
            self.page.set_viewport_size(dict(width=width,height=900))
            for columns in COLUMNS:
                with self.subTest(width=width, columns=columns):
                    if self.page.locator('#sidebarOpen').is_visible():
                        self.page.locator('#sidebarOpen').click()
                    self.page.locator("#setopen").click()
                    self.page.locator(f'#colseg [data-cols="{columns}"]').click()
                    self.page.locator("#setclose").click()
                    self.page.evaluate("window.scrollTo(0,0)")
                    self.page.wait_for_timeout(35)
                    actual = self.page.evaluate("""() => {
                      const grid=document.querySelector('#grid .bsec'),card=grid.querySelector('.card'),r=card.getBoundingClientRect(),
                        au=card.querySelector('.au'),pub=card.querySelector('.pub'),likes=card.querySelector('.likes'),win=card.querySelector('.meta.win');
                      const shown=e=>getComputedStyle(e).display!=='none';
                      const overflows=[...document.querySelectorAll('#grid .card')].slice(0,24).flatMap(c=>
                        [...c.querySelectorAll('.body,.desc,.auth,.hitrow')].filter(e=>{
                          const x=e.getBoundingClientRect(),p=c.getBoundingClientRect();
                          return x.right>p.right+1 || x.left<p.left-1;
                        }).map(e=>e.className));
                      return {viewport:innerWidth,columns:getComputedStyle(grid).gridTemplateColumns.split(' ').length,
                        preference:document.body.dataset.cols,saved:localStorage.getItem('bridge.cols'),
                        documentWidth:document.documentElement.scrollWidth,bodyWidth:document.body.scrollWidth,
                        cardWidth:r.width,author:shown(au),authorWidth:au.getBoundingClientRect().width,
                        publish:shown(pub),likes:shown(likes),window:shown(win),overflows,
                        sample:{author:au.textContent,publish:pub.textContent,likes:likes.textContent,window:win.textContent}};
                    }""")
                    self.check("requested columns survive breakpoint and grid stays inside viewport",
                               actual["columns"] == columns and actual["preference"] == str(columns)
                               and actual["saved"] == str(columns)
                               and actual["documentWidth"] <= width+1 and actual["bodyWidth"] <= width+1
                               and not actual["overflows"], actual)
                    cw = actual["cardWidth"]
                    self.check("container prioritizes author then publish then source window then likes",
                               actual["author"] and actual["authorWidth"] > 0
                               and actual["publish"] == (cw > 190)
                               and actual["window"] == (cw > 240)
                               and actual["likes"] == (cw > 300)
                               and actual["sample"]["publish"] == "2026-10-28"
                               and "1234567" in actual["sample"]["likes"], actual)

    def test_touch_controls_and_reduced_motion(self):
        _, page = self.new_page(viewport=dict(width=390,height=844),has_touch=True,is_mobile=True,
                                reduced_motion="reduce",device_scale_factor=1)
        self.select_tab("hot", page)
        actual = page.evaluate("""() => {
          const c=document.querySelector('#grid .card'),img=c.querySelector('img'),hint=c.querySelector('.play-hint'),
            manage=c.querySelector('.manage-author'),exc=c.querySelector('.exc'),tag=c.querySelector('button[data-q]');
          const props=e=>({opacity:getComputedStyle(e).opacity,pointer:getComputedStyle(e).pointerEvents,
            height:e.getBoundingClientRect().height,transition:getComputedStyle(e).transitionDuration,
            animation:getComputedStyle(e).animationDuration});
          return {coarse:matchMedia('(pointer:coarse)').matches,hoverNone:matchMedia('(hover:none)').matches,
            reduced:matchMedia('(prefers-reduced-motion:reduce)').matches,hint:props(hint),manage:props(manage),
            exclude:props(exc),tag:props(tag),image:props(img),viewport:innerWidth,
            overflow:document.documentElement.scrollWidth>innerWidth+1};
        }""")
        self.check("touch exposes controls without hover with usable tap targets", actual["coarse"] and actual["hoverNone"]
                   and actual["hint"]["opacity"] == "1" and all(actual[k]["opacity"] == "1"
                     and actual[k]["pointer"] != "none" and actual[k]["height"] >= 32 for k in ("manage","exclude"))
                   and actual["tag"]["height"] >= 32 and not actual["overflow"], actual)
        def milliseconds(value):
            return max(float(v.strip()[:-2]) if v.strip().endswith("ms") else float(v.strip()[:-1])*1000
                       for v in value.split(","))
        self.check("reduced motion disables visible cover/control transitions",
                   actual["reduced"] and all(milliseconds(actual[k]["transition"]) <= 1
                                             for k in ("hint","manage","exclude","tag","image")), actual)
        page.locator("#grid .card .au").first.tap()
        page.locator('#libraryAuthor[open]').wait_for(state='visible')
        self.check('touch author tap enters read-only mode', page.evaluate("!document.getElementById('modal3').classList.contains('on') && __effects.exclude.length===0"),
                   page.evaluate('({writes:__effects.exclude.length})'))

    def settle_frames(self, count=6):
        self.page.evaluate("""async n => {
          for (let i=0;i<n;i++) await new Promise(requestAnimationFrame);
        }""", count)

    def test_hot_category_windowed_sidebar_scroll_memory_columns_and_search(self):
        self.page.evaluate("""() => {
          window.cardBuilds = 0;
          const original = cardHTML;
          cardHTML = (...args) => { cardBuilds++; return original(...args); };
        }""")
        entries = self.page.evaluate("""() => ({
          hiddenHotTab: document.querySelectorAll('#tabs [data-tab="hot"]').length,
          sidebar: [...document.querySelectorAll('#sidebarCatsInner .cat-nav')].map(b=>b.dataset.catKey),
          tabs: [...document.querySelectorAll('#tabs .tab')].map(b=>b.dataset.tab)
        })""")
        self.check("hot has no top tab entry and keeps sidebar category entries",
                   entries["hiddenHotTab"] == 0 and entries["sidebar"] == ["hot", "other"]
                   and "hot" not in entries["tabs"], entries)

        def inspect():
            self.settle_frames()
            return self.page.evaluate("""() => {
              const cards=[...document.querySelectorAll('#grid .card')];
              const visible=cards.filter(c=>{const r=c.getBoundingClientRect();return r.bottom>0&&r.top<innerHeight;});
              const sec=document.querySelector('#grid .bsec');
              return {tab:tab,catKey:catKey,alias:ST.hot===CAT_ST[catKey],windowed:!!sec&&sec.classList.contains('windowed'),
                slots:cards.length,live:cards.filter(c=>c.firstElementChild).length,
                visible:visible.length,missing:visible.filter(c=>!c.querySelector('.shot-play')).length,
                builds:cardBuilds,anchor:captureAnchor(),sy:scrollY,
                cols:sec?getComputedStyle(sec).gridTemplateColumns.split(' ').length:0};
            }""")

        self.page.locator('#sidebarCatsInner [data-cat-key="hot"]').click()
        self.page.wait_for_function("document.body.dataset.tab === 'hot' && catKey === 'hot'")
        first = inspect()
        self.check("trusted sidebar click enters hot with placeholder slots and nearby live cards",
                   first["windowed"] and first["alias"] and first["slots"] == 600
                   and 0 < first["builds"] < 80 and first["visible"] > 0
                   and first["missing"] == 0 and first["live"] < 80, first)
        placeholder = self.page.evaluate("""() => {
          const cards=[...document.querySelectorAll('#grid .card')];
          const sample=cards[0].getBoundingClientRect(), later=cards[380].getBoundingClientRect();
          return {sampleFilled:!!cards[0].firstElementChild,laterEmpty:!cards[380].firstElementChild,
            sampleHeight:sample.height,laterHeight:later.height,laterTop:later.top};
        }""")
        self.check("large hot category keeps empty offscreen placeholders at equal row height",
                   placeholder["sampleFilled"] and placeholder["laterEmpty"]
                   and placeholder["laterHeight"] > 0
                   and abs(placeholder["laterHeight"] - placeholder["sampleHeight"]) <= 2, placeholder)

        self.page.evaluate('cardBuilds = 0; mountedCards()[380].scrollIntoView({block:"center"})')
        deep = inspect()
        self.check("fast scroll in hot paints visible cards without filling whole batch",
                   deep["visible"] > 0 and deep["missing"] == 0 and 0 < deep["builds"] < 120
                   and deep["live"] < 80, deep)
        saved_hot = deep["anchor"]

        self.page.locator('#sidebarCatsInner [data-cat-key="other"]').click()
        self.page.wait_for_function("tab === 'hot' && catKey === 'other'")
        other_top = inspect()
        self.check("switching category starts from the target category state",
                   other_top["alias"] and other_top["windowed"] and other_top["sy"] == 0
                   and other_top["missing"] == 0 and other_top["anchor"]["id"].startswith("500"), other_top)
        self.page.evaluate('mountedCards()[100].scrollIntoView({block:"center"})')
        other_deep = inspect()
        saved_other = other_deep["anchor"]
        self.check("fast scroll in second category keeps nearby cards live",
                   other_deep["missing"] == 0 and other_deep["live"] < 80, other_deep)

        self.page.locator('#sidebarCatsInner [data-cat-key="hot"]').click()
        self.page.wait_for_function("tab === 'hot' && catKey === 'hot'")
        back_hot = inspect()
        self.check("returning to hot restores its own row and pixel offset",
                   back_hot["anchor"]["id"] == saved_hot["id"]
                   and abs(back_hot["anchor"]["top"] - saved_hot["top"]) <= 1
                   and back_hot["missing"] == 0, dict(saved=saved_hot, actual=back_hot))
        self.page.locator('#sidebarCatsInner [data-cat-key="other"]').click()
        self.page.wait_for_function("tab === 'hot' && catKey === 'other'")
        back_other = inspect()
        self.check("returning to second category restores its own row and pixel offset",
                   back_other["anchor"]["id"] == saved_other["id"]
                   and abs(back_other["anchor"]["top"] - saved_other["top"]) <= 1
                   and back_other["missing"] == 0, dict(saved=saved_other, actual=back_other))

        self.page.locator('#sidebarCatsInner [data-cat-key="hot"]').click()
        self.page.wait_for_function("tab === 'hot' && catKey === 'hot'")
        self.settle_frames()
        self.page.locator('#sidebarCatsInner [data-cat-key="hot"]').click()
        self.settle_frames()
        reclick = self.page.evaluate("""() => ({sy:scrollY, anchor:captureAnchor(),
          stateSy:ST.hot.sy, stateAnchor:ST.hot.feedAnchor})""")
        self.check("clicking the selected category still scrolls back to the top",
                   reclick["sy"] == 0 and reclick["anchor"]["id"] == "200000000"
                   and reclick["stateSy"] == 0 and reclick["stateAnchor"] is None, reclick)

        for columns in (8, 4):
            self.page.evaluate("n => setCols(n, false)", columns)
            resized = inspect()
            self.check("changing columns in hot keeps the viewport filled",
                       resized["cols"] == columns and resized["visible"] > 0
                       and resized["missing"] == 0 and resized["live"] < 80,
                       dict(columns=columns, actual=resized))

        self.page.evaluate("""() => {
          ST.hot.focus = '200000000';
          const el = paintFocus();
          el.querySelector('.shot-play').focus({preventScroll:true});
        }""")
        self.page.keyboard.press('j')
        self.settle_frames()
        moved = self.page.evaluate("""() => ({
          focus:ST.hot.focus, dom:document.activeElement.closest('#grid .card')?.dataset.id,
          action:document.activeElement.dataset.action})""")
        self.check("J moves focus across hot windowed placeholders and loads the target card",
                   moved["focus"] == "200000001" and moved["dom"] == "200000001"
                   and moved["action"] == "play", moved)

        self.open_search()
        self.page.locator("#search").fill("category-only 648")
        self.wait_search("category-only 648")
        searched = self.page.evaluate("""() => ({ids:[...document.querySelectorAll('#grid .card')].map(c=>c.dataset.id),
          q:ST.hot.q, feed:document.getElementById('grid').classList.contains('feed'),
          missing:[...document.querySelectorAll('#grid .card')].filter(c=>!c.querySelector('.shot-play')).length})""")
        self.check("search inside hot uses normal filled result cards",
                   searched["ids"] == ["200000648"] and searched["q"] == "category-only 648"
                   and not searched["feed"] and searched["missing"] == 0, searched)
        self.page.locator("#sclr").click()
        self.settle_frames()
        cleared = inspect()
        self.check("clearing hot search returns to the windowed feed",
                   cleared["windowed"] and cleared["missing"] == 0 and cleared["live"] < 80, cleared)

    def test_hot_category_windowed_hot_reload_preserves_anchor_and_updates_card(self):
        self.select_tab("hot")
        self.page.evaluate('mountedCards()[120].scrollIntoView({block:"center"})')
        self.settle_frames()
        result = self.page.evaluate("""async () => {
          const anchorBefore = captureAnchor();
          const data = {};
          for (const k of Object.keys(DATA)) data[k] = (DATA[k] || []).map(d => ({...d}));
          const visibleRow = data.hot.find(d => d.aweme_id === anchorBefore.id);
          visibleRow.desc = 'hot-reload-visible-marker';
          const inserted = {...data.hot[0], aweme_id:'299999999', desc:'hot reload inserted'};
          data.hot = [inserted, ...data.hot];
          const batches = {};
          for (const k of Object.keys(BATCHES)) batches[k] = BATCHES[k].map(b => ({
            name:b.name, q:b.q, part:b.part, parts:b.parts,
            count:b.count, ids:b.items.map(d=>d.aweme_id)}));
          batches.hot[0].ids.unshift('299999999');
          batches.hot[0].count += 1;
          const cats = JSON.parse(JSON.stringify(CAT_META));
          applyPayload({build:(dataBuild | 0) + 1, shell:SHELL_VER, snapshot:'hot-reload-fixture',
            data, batches, cats});
          for (let i=0;i<3;i++) await new Promise(requestAnimationFrame);
          const cards=[...document.querySelectorAll('#grid .card')];
          const visible=cards.filter(c=>{const r=c.getBoundingClientRect();return r.bottom>0&&r.top<innerHeight;});
          const anchorNode=document.querySelector('#grid .card[data-id="'+anchorBefore.id+'"]');
          return {
            anchorBefore, anchorAfter:anchorNode?{id:anchorNode.dataset.id,top:anchorNode.getBoundingClientRect().top}:null,
            desc:anchorNode?.querySelector('.desc')?.textContent||'',
            hotRows:DATA.hot.length, firstBatch:BATCHES.hot[0].items.length,
            hasInserted:!!document.querySelector('#grid .card[data-id="299999999"]'),
            windowed:document.querySelector('.bsec').classList.contains('windowed'),
            missing:visible.filter(c=>!c.querySelector('.shot-play')).length,
            live:cards.filter(c=>c.firstElementChild).length,
            alias:ST.hot===CAT_ST.hot, tab:ST.hot.batch, builds:dataBuild
          };
        }""")
        self.check("hot reload keeps the visible hot row and updates its card content",
                   result["anchorBefore"]["id"] == result["anchorAfter"]["id"]
                   and abs(result["anchorAfter"]["top"] - result["anchorBefore"]["top"]) <= 1
                   and "hot-reload-visible-marker" in result["desc"]
                   and result["hotRows"] == 651 and result["firstBatch"] == 601
                   and result["hasInserted"] and result["windowed"] and result["missing"] == 0
                   and result["live"] < 80 and result["alias"], result)

    def test_goto_category_while_search_pending_commits_target_once(self):
        self.page.evaluate("""() => {
          window.__gotoRenders = 0;
          const original = render;
          render = function(...args){ __gotoRenders++; return original.apply(this, args); };
        }""")
        self.open_search()
        self.page.locator("#search").fill("favorite-only 649")
        self.page.locator('#sidebarCatsInner [data-cat-key="hot"]').click()
        self.page.wait_for_function("document.body.dataset.tab === 'hot' && catKey === 'hot'")
        self.page.wait_for_timeout(180)
        actual = self.page.evaluate("""() => ({
          renders:__gotoRenders, tab:tab, catKey:catKey, hotQ:ST.hot.q, favQ:ST.fav.q,
          alias:ST.hot===CAT_ST.hot, input:document.getElementById('search').value,
          cards:document.querySelectorAll('#grid .card').length,
          busy:document.getElementById('grid').getAttribute('aria-busy')})""")
        self.check("sidebar category click from a pending search renders only the target once",
                   actual["renders"] == 1 and actual["tab"] == "hot" and actual["catKey"] == "hot"
                   and actual["hotQ"] == "" and actual["favQ"] == "favorite-only 649"
                   and actual["alias"] and actual["input"] == "" and actual["cards"] == 600
                   and actual["busy"] == "false", actual)

    def test_z_no_pageerrors_or_browser_write_requests(self):
        self.check("all executed scenarios remain free of browser runtime errors", not self.report["pageerrors"],
                   self.report["pageerrors"])
        self.check("UI scenarios never send a write request", not self.report["unexpected_write_requests"],
                   self.report["unexpected_write_requests"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
