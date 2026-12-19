# -*- coding: utf-8 -*-
"""右侧季度时间轴行为闸（合成数据 + 无头 Edge）。
覆盖：渲染（年→季两级、当前年/季高亮）；点季横线跳该季第一批；
tab 切换后高亮跟随；scroll-spy（滚段 → 高亮换季，只经 paintWhere 汇聚点）；
窄窗（≤960）整列隐藏且不挤布局。
Run: venv/Scripts/python.exe test_timeline.py
"""
import json
import re
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright
from diagnostics_ui_interactions_offline import fixture_html, ORIGIN

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "_runs" / "timeline"


def row(pid, q, publish):
    return dict(aweme_id=pid, desc="needle " + pid, author="synthetic",
                author_uid="u" + pid, cover="", url="", dur=15, duration_ms=15000,
                q=q, win=q, publish=publish, create_time=1700000000, window=q, kind="video")


def timeline_html():
    html = fixture_html(0)
    data = {
        # 每批给足卡片，页面才真的有滚动空间（scroll-spy 用例需要滚动）
        "fav": ([row("f%d" % i, "2026Q4", "2026-11-%02d" % (i % 28 + 1)) for i in range(1, 25)]
                + [row("f%d" % i, "2026Q3", "2026-08-%02d" % (i % 28 + 1)) for i in range(25, 49)]),
        "like": [row("l%d" % i, "2025Q4", "2025-11-%02d" % (i % 28 + 1)) for i in range(1, 25)],
        "hot": [row("c1", "2026Q4", "2026-11-01")],
        "bin": [row("b1", "2026Q4", "2026-11-01")],
    }

    def bts(items):
        groups = {}
        for d in items:
            groups.setdefault(d["q"], []).append(d)
        qs = sorted(groups, reverse=True)
        return [dict(name=q, q=q, part=i + 1, parts=len(qs),
                     count=len(groups[q]), ids=[d["aweme_id"] for d in groups[q]])
                for i, q in enumerate(qs)]

    batches = {k: bts(v) for k, v in data.items()}
    cats = {"hot": dict(label="分类甲", hint="synthetic", terms=[])}
    for name, value in [("DATA", data), ("BATCH_META", batches), ("CAT_META", cats)]:
        html, n = re.subn(r"(const " + name + r" = ).*?(;[^\n]*\n)",
                           lambda m: m[1] + json.dumps(value, ensure_ascii=False) + m[2],
                           html, count=1)
        assert n == 1, name
    return html


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    results, errors = [], []

    def record(name, ok, evidence=None):
        results.append(dict(name=name, passed=bool(ok), evidence=evidence))
        print(("PASS " if ok else "FAIL ") + name, flush=True)
        assert ok, name

    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="msedge", headless=True, args=["--no-first-run"])
        context = browser.new_context(viewport={"width": 1536, "height": 864}, service_workers="block")
        html = timeline_html()
        context.route("**/*", lambda r: r.fulfill(status=200, content_type="text/html; charset=utf-8", body=html)
                      if r.request.url == ORIGIN else r.abort())
        page = context.new_page()
        page.on("pageerror", lambda e: errors.append(str(e)))

        def load():
            page.goto(ORIGIN, wait_until="load")
            page.wait_for_selector("#grid .card")
            page.evaluate("playMedia=()=>{};ensurePreload=()=>{};clearPreload=()=>{};_plog=()=>{}")

        load()

        def tl_year():
            return page.evaluate("document.querySelector('#tlAxis .tl-year.on')?.dataset.year || null")

        def tl_quarter():
            return page.evaluate("document.querySelector('#tlAxis .tl-q.on')?.dataset.qq || null")

        # 渲染：当前批（2026Q4）所在年高亮；季度默认收起（悬停/点年展开）
        record("timeline renders years, current year highlighted",
               page.evaluate("document.querySelectorAll('#tlAxis .tl-year').length") == 1
               and tl_year() == "2026")
        record("quarter rows are closed by default",
               page.evaluate("getComputedStyle(document.querySelector('#tlAxis .tl-qs')).display") == "none")

        # 点年展开；点季横线跳该季第一批
        page.click("#tlAxis .tl-year")
        record("clicking a year expands its quarter rows",
               page.evaluate("document.querySelector('#tlAxis .tl-y').classList.contains('open')")
               and page.evaluate("document.querySelectorAll('#tlAxis .tl-q').length") == 2)
        page.click("#tlAxis .tl-q[data-qq='Q3']")
        record("clicking a quarter line jumps to its first batch",
               page.evaluate("ST.fav.batch") == 1
               and tl_quarter() == "Q3",
               dict(batch=page.evaluate("ST.fav.batch"), q=tl_quarter()))

        # scroll-spy：滚到下一段（Q3）→ 当前批跟着走、高亮换季（只经 paintWhere 汇聚点）
        page.evaluate("setBatch(0)")
        page.wait_for_timeout(250)
        page.evaluate("window.scrollTo(0, document.documentElement.scrollHeight)")
        page.wait_for_timeout(700)
        record("scroll-spy moves quarter highlight with the visible batch",
               page.evaluate("ST.fav.batch") == 1 and tl_quarter() == "Q3",
               dict(batch=page.evaluate("ST.fav.batch"), q=tl_quarter()))

        # 与键盘 / 顶部胶囊共用同一状态源：换 tab 高亮跟随
        page.evaluate("setBatch(0)")
        page.wait_for_timeout(200)
        page.keyboard.press("3")   # 喜欢 tab（2025Q4）
        record("tab switch re-highlights the new tab's year/quarter",
               tl_year() == "2025" and tl_quarter() == "Q4")
        page.keyboard.press("1")
        record("switching back restores previous tab's highlight",
               tl_year() == "2026" and tl_quarter() == "Q4")
        page.evaluate("setBatch(1)")
        record("programmatic setBatch updates the timeline highlight", tl_quarter() == "Q3")

        # 热换后不重复建轴 / 不重复绑：节点数稳定、功能仍可用
        res = page.evaluate("""() => {
          const before = document.getElementById("tlAxis").childElementCount;
          // 仿真 douyin_lib 真实载荷：只含 fav/like/hot/bin，绝不带 recent/clips
          const p = {build: BUILD + 1, shell: SHELL_VER,
            data: {fav: DATA.fav, like: DATA.like, hot: DATA.hot, bin: DATA.bin},
            batches: {fav: BATCH_META.fav, like: BATCH_META.like, hot: BATCH_META.hot, bin: BATCH_META.bin},
            cats: CAT_META};
          applyPayload(p);
          return {before, after: document.getElementById("tlAxis").childElementCount,
                  recentKept: DATA.recent === undefined || DATA.recent.length >= 0,
                  clipsKept: !!(CLIP_FOLDERS !== undefined)};
        }""")
        record("hot swap rebuilds timeline without stacking nodes",
               res["after"] == res["before"] and res["before"] > 0, res)
        page.evaluate("setBatch(0)")

        # 窄窗（≤960）：整列隐藏，不挤坏布局
        page.set_viewport_size({"width": 960, "height": 700})
        page.wait_for_timeout(100)
        record("timeline hidden at 960px",
               page.evaluate("getComputedStyle(document.getElementById('tlAxis')).display") == "none"
               and page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"))
        page.set_viewport_size({"width": 1200, "height": 700})
        page.wait_for_timeout(100)
        record("timeline visible again at 1200px",
               page.evaluate("getComputedStyle(document.getElementById('tlAxis')).display") == "flex")

        record("no page errors", not errors, errors[:5])
        browser.close()
    (OUT / "results.json").write_text(json.dumps(dict(checks=results, errors=errors),
                                                  ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
