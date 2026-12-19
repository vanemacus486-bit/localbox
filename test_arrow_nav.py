# -*- coding: utf-8 -*-
"""方向键导航行为闸（合成数据 + 无头 Edge）。
浏览态 ↑/↓ 换批、←/→ 换季（只到季度）；到端不循环；长按 ≥120ms 节流；
守卫：搜索态 / 输入焦点 / 设置 / posPop 不拦截；播放层方向键保持原样（←→ 换条、↑↓ 音量）。
Run: venv/Scripts/python.exe test_arrow_nav.py
"""
import json
import re
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright
from diagnostics_ui_interactions_offline import fixture_html, ORIGIN

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "_runs" / "arrow_nav"


def row(pid, q, publish):
    return dict(aweme_id=pid, desc="needle " + pid, author="synthetic",
                author_uid="u" + pid, cover="", url="", dur=15, duration_ms=15000,
                q=q, win=q, publish=publish, create_time=1700000000, window=q, kind="video")


def arrow_html():
    html = fixture_html(0)
    data = {
        "fav": ([row("f%d" % i, "2026Q4", "2026-11-0%d" % i) for i in range(1, 5)]
                + [row("f%d" % i, "2026Q3", "2026-08-0%d" % i) for i in range(5, 9)]),
        "like": [row("l%d" % i, "2025Q4", "2025-11-0%d" % i) for i in range(1, 5)],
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
        html = arrow_html()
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
        page.keyboard.press("1")   # 收藏 tab，批 0 = 2026Q4
        # 节流 ≥120ms：每次「必须移动」的按键前等 150ms，免得被自己的节流闸拦下
        page.wait_for_timeout(150)

        # 浏览态 ↑/↓ 换批（批 0 最新 → 1 更老）
        page.keyboard.press("ArrowDown")
        record("browse ArrowDown steps to older batch", page.evaluate("ST.fav.batch") == 1,
               page.evaluate("ST.fav.batch"))
        page.wait_for_timeout(150)
        page.keyboard.press("ArrowUp")
        record("browse ArrowUp steps to newer batch", page.evaluate("ST.fav.batch") == 0)
        page.keyboard.press("ArrowUp")
        record("top end does not loop (ArrowUp stays)", page.evaluate("ST.fav.batch") == 0)
        page.wait_for_timeout(150)
        page.keyboard.press("ArrowDown")
        page.keyboard.press("ArrowDown")
        record("bottom end does not loop (ArrowDown stays)", page.evaluate("ST.fav.batch") == 1)

        # ←/→ 换季（季度粒度，不做月）
        page.wait_for_timeout(150)
        page.keyboard.press("ArrowLeft")
        record("ArrowLeft jumps to newer quarter's first batch", page.evaluate("ST.fav.batch") == 0)
        page.wait_for_timeout(150)
        page.keyboard.press("ArrowRight")
        record("ArrowRight jumps to older quarter's first batch", page.evaluate("ST.fav.batch") == 1)

        # 长按节流：同帧连发 5 次 ArrowDown 只前进 1 批
        page.wait_for_timeout(150)
        page.keyboard.press("ArrowLeft")
        page.wait_for_timeout(150)
        throttled = page.evaluate("""() => {
          for (let i = 0; i < 5; i++)
            window.dispatchEvent(new KeyboardEvent("keydown", {key: "ArrowDown", bubbles: true, cancelable: true}));
          return ST.fav.batch;
        }""")
        record("long-press is throttled (5 fast presses = one batch)", throttled == 1, throttled)

        # 守卫：搜索态
        page.evaluate("() => { ST.fav.q = 'needle'; }")
        page.keyboard.press("ArrowDown")
        record("search state ignores arrow batch navigation", page.evaluate("ST.fav.batch") == 1)
        page.evaluate("() => { ST.fav.q = ''; }")

        # 守卫：posPop 开
        page.evaluate("openPos()")
        page.keyboard.press("ArrowDown")
        record("posPop open ignores arrow navigation", page.evaluate("ST.fav.batch") == 1)
        page.evaluate("closePos()")

        # 守卫：设置开
        page.evaluate("openSet()")
        page.keyboard.press("ArrowDown")
        record("settings open ignores arrow navigation", page.evaluate("ST.fav.batch") == 1)
        page.evaluate("closeSet()")

        # 守卫：输入焦点不抢原生光标
        page.click("#searchBtn")
        page.keyboard.press("ArrowLeft")
        record("input focus keeps native arrow behavior (batch untouched)",
               page.evaluate("ST.fav.batch") == 1)
        page.keyboard.press("Escape")

        # 播放层优先：←→ 换条、↑↓ 音量（不碰批次）；播放分支不走浏览节流
        page.evaluate("openPlay('f5')")   # 2026Q3 第一条
        batch_before = page.evaluate("ST.fav.batch")
        page.wait_for_timeout(150)
        page.keyboard.press("ArrowRight")
        record("play layer ArrowRight steps item, not batch",
               page.evaluate("playId") == "f6" and page.evaluate("ST.fav.batch") == batch_before)
        page.keyboard.press("ArrowLeft")
        record("play layer ArrowLeft steps back", page.evaluate("playId") == "f5")
        # 默认音量可能已在 100%，先降一档再升，才能看出 ↑ 真的在动
        vol0 = page.evaluate("volLevel")
        page.keyboard.press("ArrowDown")
        vol_down = page.evaluate("volLevel")
        page.keyboard.press("ArrowUp")
        vol1 = page.evaluate("volLevel")
        record("play layer ArrowUp raises volume", vol_down < vol0 and vol1 > vol_down,
               (vol0, vol_down, vol1))
        page.evaluate("closePlay()")

        record("no page errors", not errors, errors[:5])
        browser.close()
    (OUT / "results.json").write_text(json.dumps(dict(checks=results, errors=errors),
                                                  ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
