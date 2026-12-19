# -*- coding: utf-8 -*-
"""最近播放 tab 行为闸（合成数据 + 无头 Edge，不动账号 / 不碰 douyin_data）。
覆盖：播放→localStorage 记录（倒序 / 当日去重 / 跨日保留）；最近播放 tab 渲染；
失效条目灰卡 + 手删；applyPayload 后按 id 保住（失效 vid 占位）；账号键隔离。
Run: venv/Scripts/python.exe test_recent_played.py
"""
import json
import re
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright
from diagnostics_ui_interactions_offline import fixture_html, ORIGIN

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "_runs" / "recent_played"


def row(pid, q, publish):
    return dict(aweme_id=pid, desc="needle " + pid, author="synthetic",
                author_uid="u" + pid, cover="", url="", dur=15, duration_ms=15000,
                q=q, win=q, publish=publish, create_time=1700000000, window=q, kind="video")


def recent_html():
    html = fixture_html(0)
    data = {
        "fav": ([row("f%d" % i, "2026Q4", "2026-11-0%d" % i) for i in range(1, 5)]
                + [row("f%d" % i, "2026Q3", "2026-08-0%d" % i) for i in range(5, 9)]),
        "like": [row("l%d" % i, "2025Q4", "2025-11-0%d" % i) for i in range(1, 5)],
        "hot": [row("c1", "2026Q4", "2026-11-01"), row("c2", "2026Q4", "2026-11-02")],
        "bin": [row("b1", "2026Q4", "2026-11-01"), row("b2", "2026Q4", "2026-11-02")],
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
        html = recent_html()
        context.route("**/*", lambda r: r.fulfill(status=200, content_type="text/html; charset=utf-8", body=html)
                      if r.request.url == ORIGIN else r.abort())
        page = context.new_page()
        page.on("pageerror", lambda e: errors.append(str(e)))

        def load():
            page.goto(ORIGIN, wait_until="load")
            page.wait_for_selector("#grid .card")
            page.evaluate("playMedia=()=>{};ensurePreload=()=>{};clearPreload=()=>{};_plog=()=>{}")

        load()
        page.evaluate("localStorage.removeItem('bridge.recent')")
        load()
        record("cold start has no recent list", page.evaluate("recent.length === 0"))

        # 播放 → 记录：倒序、去重、重复播放移到最前
        page.evaluate("openPlay('f1')")
        record('opening without playback is not a view', page.evaluate('recent.length === 0'))
        page.evaluate("noteWatch('f1'); closePlay(); openPlay('f2'); noteWatch('f2')")
        page.evaluate("openPlay('f1'); noteWatch('f1')")
        stored = page.evaluate("JSON.parse(localStorage.getItem('bridge.recent'))")
        record("recent list dedupes and replays move to front",
               [e["id"] for e in stored] == ["f1", "f2"], stored)
        record("account key is legacy-unprefixed in fixture",
               page.evaluate("recentKey() === 'bridge.recent'"))

        # 切最近播放 tab（数字键 6）：倒序渲染
        page.evaluate("closePlay()")   # 播放层开着时数字键不切标签，先关掉
        page.keyboard.press("6")
        page.wait_for_timeout(300)
        record("recent tab renders newest first",
               page.evaluate("document.body.dataset.tab") == "recent"
               and page.locator("#viewTitle").inner_text() == "观看历史"
               and page.locator("#grid .card").evaluate_all("els => els.map(e => e.dataset.id)")
               == ["f1", "f2"],
               page.locator("#grid .card").evaluate_all("els => els.map(e => e.dataset.id)"))
        record("recent count shows on sidebar tab",
               page.evaluate("document.getElementById('n-recent').textContent") == "2")

        # 失效条目：灰卡占位 + 单条删除（不静默清理）
        page.evaluate("""() => {
          editHistory(rows => [...rows, {id: 'gone', t: rows[0].t}]);
        }""")
        record("unresolvable id renders grey dead card",
               page.evaluate("document.querySelector('#grid .card.dead').textContent.includes('已失效')")
               and page.locator("#grid .card").count() == 3)
        page.click("#grid .card.dead [data-action='recent-del']")
        record("dead card is removable by hand, list keeps live entries",
               page.evaluate("recent.length === 2 && DATA.recent.length === 2")
               and page.locator("#grid .card.dead").count() == 0)

        # 热换 applyPayload：recent 按 id 重定位；新库没有的 vid 变失效占位
        res = page.evaluate("""() => {
          recordRecent("f5");
          const p = {build: BUILD + 1, shell: SHELL_VER,
            data: {fav: DATA.fav.filter(d => d.aweme_id !== "f5"), like: DATA.like,
                   hot: DATA.hot, bin: DATA.bin},
            batches: {fav: BATCH_META.fav.filter(b => b.q === "2026Q4"),
                      like: BATCH_META.like, hot: BATCH_META.hot, bin: BATCH_META.bin},
            cats: CAT_META};
          applyPayload(p);
          return {
            ids: DATA.recent.map(d => d.aweme_id),
            dead: DATA.recent.filter(d => d.dead).map(d => d.aweme_id),
            stBatch: ST.recent.batch,
            payloadHasRecent: !!(p.data.recent || p.batches.recent || p.data.clips || p.batches.clips)
          };
        }""")
        record("applyPayload keeps recent ids, missing vid becomes dead placeholder",
               res["ids"][0] == "f5" and "gone" not in res["ids"] and res["dead"] == ["f5"]
               and res["stBatch"] == 0, res)
        record("recent/clips never enter the payload", res["payloadHasRecent"] is False, res)

        # 账号键隔离：managed 账号的键挂在 bridge.account.<id>.* 下
        res = page.evaluate("""() => {
          window.BRIDGE_ACCOUNT = {id: "acc1", managed: false};
          recordRecent("z1");
          const scoped = JSON.parse(localStorage.getItem("bridge.account.acc1.bridge.recent") || "null");
          const legacy = JSON.parse(localStorage.getItem("bridge.recent") || "[]");
          delete window.BRIDGE_ACCOUNT;
          return {scoped: !!(scoped && scoped.some(e => e.id === "z1")),
                  legacyHas: legacy.some(e => e.id === "z1")};
        }""")
        record("account-scoped recent key is isolated from legacy key",
               res["scoped"] and not res["legacyHas"], res)

        count = page.evaluate("""() => {
          editHistory(() => Array.from({length:250}, (_, i) => ({id:'z', t:1700000000 + i*86400})));
          return readRecent().length;
        }""")
        record('same work on 250 distinct days remains available', count == 250, count)

        record("no page errors", not errors, errors[:5])
        browser.close()
    (OUT / "results.json").write_text(json.dumps(dict(checks=results, errors=errors),
                                                  ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
