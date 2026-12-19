# -*- coding: utf-8 -*-
"""一条收藏夹 行为闸（合成数据 + 无头 Edge，不动账号 / 不碰 douyin_data）。
2026-12-13 用户拍板：收藏夹只剩一个「一条收藏夹」，不再分格子。
覆盖：侧栏 tab 直接进网格；右键一键收入 / 再点移出；播放器收藏按钮状态跟随；
失效条目留灰卡；老的多夹子数据合并成一份；重载保留；收藏数据不受影响。
Run: venv/Scripts/python.exe test_clips.py
"""
import json
import re
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright
from diagnostics_ui_interactions_offline import fixture_html, ORIGIN

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "_runs" / "clips"


def row(pid, q, publish):
    return dict(aweme_id=pid, desc="needle " + pid, author="synthetic",
                author_uid="u" + pid, cover="", url="", dur=15, duration_ms=15000,
                q=q, win=q, publish=publish, create_time=1700000000, window=q, kind="video")


def clips_html():
    html = fixture_html(0)
    data = {
        "fav": [row("f%d" % i, "2026Q4", "2026-11-0%d" % i) for i in range(1, 7)],
        "like": [row("l%d" % i, "2025Q4", "2025-11-0%d" % i) for i in range(1, 3)],
        "hot": [row("c1", "2026Q4", "2026-11-01")],
        "bin": [row("b1", "2026Q4", "2026-11-01")],
    }

    def bts(items):
        groups = {}
        for d in items:
            groups.setdefault(d["q"], []).append(d)
        qs = sorted(groups, reverse=True)
        return [dict(name=q, q=q, part=1, parts=len(qs),
                     count=len(groups[q]), ids=[d["aweme_id"] for d in groups[q]])
                for q in qs]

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
        html = clips_html()
        context.route("**/*", lambda r: r.fulfill(status=200, content_type="text/html; charset=utf-8", body=html)
                      if r.request.url == ORIGIN else r.abort())
        page = context.new_page()

        def load():
            page.goto(ORIGIN, wait_until="load")
            page.wait_for_selector("#grid .card")
            page.evaluate("playMedia=()=>{};ensurePreload=()=>{};clearPreload=()=>{};_plog=()=>{}")

        page.on("pageerror", lambda e: errors.append(str(e)))

        load()
        page.evaluate("localStorage.removeItem('bridge.clips')")
        load()

        # 侧栏只有一个入口，点进去就是网格（没有总览/新建夹子这一步）
        page.keyboard.press("7")
        page.wait_for_timeout(200)
        record("sidebar tab opens the single collection grid",
               page.evaluate("document.body.dataset.tab") == "clips"
               and page.locator("#grid .clip-rows").count() == 0
               and page.locator("#grid .clip-new").count() == 0
               and "一条收藏夹还是空的" in page.locator("#grid").inner_text(),
               page.locator("#grid").inner_text()[:60])
        record("sidebar label is 一条收藏夹",
               page.evaluate("""() => {
                 const t = [...document.querySelectorAll('#librarySidebar .tab')]
                   .find(b => b.dataset.tab === 'clips');
                 return !!t && t.textContent.includes('一条收藏夹');
               }"""))

        # 卡片右键：一下收入，再一下移出
        page.keyboard.press("1")
        page.locator("#grid .card[data-id=f1]").dispatch_event("contextmenu")
        record("context menu toggles in without any picker",
               page.locator(".clip-pick").count() == 0
               and page.evaluate("inOneClip('f1')") is True)
        page.locator("#grid .card[data-id=f2]").dispatch_event("contextmenu")
        page.locator("#grid .card[data-id=f1]").dispatch_event("contextmenu")
        record("second toggle takes it back out",
               page.evaluate("""() => inOneClip('f1') === false && inOneClip('f2') === true
                 && clips.items.length === 1""")) 

        page.keyboard.press("7")
        page.wait_for_timeout(200)
        record("collection grid shows what was collected",
               page.locator("#grid .card").evaluate_all("els => els.map(e => e.dataset.id)") == ["f2"],
               page.locator("#grid .card").evaluate_all("els => els.map(e => e.dataset.id)"))
        record("head shows name and count",
               "一条收藏夹" in page.locator("#clipHead").inner_text()
               and "1 条" in page.locator("#clipHead .clip-meta").inner_text())

        # 播放器里的收藏按钮跟着当前这条走
        page.evaluate("openPlay('f3')")
        record("player favorite reflects and toggles the same collection",
               page.evaluate("document.getElementById('plfavorite').getAttribute('aria-pressed')") == "false"
               and page.evaluate("""() => {document.getElementById('plfavorite').click();
                 return inOneClip('f3') && document.getElementById('plfavorite').getAttribute('aria-pressed') === 'true';}"""))

        # 失效条目：库里没有的 vid 留灰卡
        page.evaluate("""() => {clips.items.unshift({vid:'gone', folderId:CLIP_ID, addedAt:1});
          saveClips(); rebuildClips(); render();}""")
        page.keyboard.press("7")
        page.wait_for_timeout(200)
        record("dead item keeps a grey placeholder and head counter",
               page.locator("#grid .card.dead").count() == 1
               and "1 条失效" in page.locator("#clipHead .clip-meta").inner_text(),
               page.locator("#clipHead .clip-meta").inner_text())

        # 老数据（多夹子 v1）读进来必须合并成一份
        page.evaluate("""() => localStorage.setItem(clipsKey(), JSON.stringify({version:1,
          folders:[{id:'f_a',name:'甲'},{id:'f_b',name:'乙'}],
          items:[{vid:'f4',folderId:'f_a',addedAt:1},{vid:'f4',folderId:'f_b',addedAt:2},
                 {vid:'f5',folderId:'f_b',addedAt:3}]}))""")
        load()
        record("legacy multi-folder data merges into one collection",
               page.evaluate("""() => clips.version === 2 && clips.folders.length === 1
                 && clips.folders[0].name === '一条收藏夹'
                 && clips.items.length === 2
                 && clips.items.every(it => it.folderId === 'one')"""),
               page.evaluate("({v:clips.version,n:clips.items.length})"))

        record("clip actions never touch favourites",
               page.evaluate("DATA['fav'].length") == 6)
        record("no page errors", not errors, errors[:5])

        browser.close()
    (OUT / "results.json").write_text(json.dumps(dict(checks=results, errors=errors),
                                                  ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
