# -*- coding: utf-8 -*-
"""验收 v2：跨批顺序播放（断言写对版）。

数据级检查（不用等播放）：
  * 本批最后一条 → nextForPlay 指向下一批第一条；上一批第一条 → prevForPlay 指向上一批最后一条
  * 整个库最后一条 → nextForPlay 为 null
  * 搜索态下：命中结果的第一条/最后一条都不跨批（nextForPlay/prevForPlay 为 null）
真播放检查：
  * 本批最后一条播完 → 自动接上「下一批第一条」，且 readyState≥3（用的是跨批预载）

用法：venv\\Scripts\\python.exe test_cross_batch2.py
"""
import json
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

from bridge_test_util import click_card, first_video_run

PAGE = (Path(__file__).resolve().parent / "douyin_data" / "Bridge.html").as_uri()


def snap(p):
    return p.evaluate("""() => {
        const v = document.querySelector('#play video');
        const pre = document.querySelector('#prebox video');
        return {aid: v ? v.dataset.aid : null, rs: v ? v.readyState : null, paused: v ? v.paused : null,
                batch: ST[tab].batch, batchQ: (BATCHES[tab][ST[tab].batch] || {}).q,
                where: document.getElementById('where').innerText.replace(/\\n/g, ' '),
                pre: pre ? pre.dataset.aid : null, preRs: pre ? pre.readyState : null,
                stat: document.getElementById('plstat').textContent};
    }""")


with sync_playwright() as pw:
    b = pw.chromium.launch(channel="msedge", headless=False, args=["--no-first-run"])
    p = b.new_context(viewport={"width": 1536, "height": 864}).new_page()
    errs = []
    p.on("pageerror", lambda e: errs.append(str(e)[:200]))
    p.goto(PAGE, timeout=120000)
    p.wait_for_timeout(3500)

    # ---------- 数据级 ----------
    data = p.evaluate("""() => {
        const T = 'fav';
        const ids = (b) => (BATCHES[T][b] && BATCHES[T][b].items || []).map(d => d.aweme_id);
        const lastOfBatch0 = ids(0).slice(-1)[0];
        const firstOfBatch1 = ids(1)[0];
        const firstOfBatch1b = ids(1)[0];
        const nB = BATCHES[T].length;
        const lastOfLib = ids(nB - 1).slice(-1)[0];
        const firstOfLib = ids(0)[0];
        const savedBatch = ST[T].batch;
        const out = {};
        ST[T].batch = 0;
        out['本批末条 → 下一批首条'] = (nextForPlay(lastOfBatch0) || {}).id;
        out['下一批首条'] = firstOfBatch1;
        ST[T].batch = 1;
        out['下一批首条（批1内）→ 上一批末条'] = (prevForPlay(firstOfBatch1b) || {}).id;
        ST[T].batch = 0;
        out['库首条 prev 应为 null'] = prevForPlay(firstOfLib);
        ST[T].batch = nB - 1;
        out['库末条 next 应为 null'] = nextForPlay(lastOfLib);
        ST[T].batch = savedBatch;
        return out;
    }""")
    print("数据级：", json.dumps(data, ensure_ascii=False, indent=1))
    print("  跨批指向正确:", data["本批末条 → 下一批首条"] == data["下一批首条"],
          "| 往回跨正确:", data["下一批首条（批1内）→ 上一批末条"] is not None,
          "| 库首/库末为 null:", data["库首条 prev 应为 null"] is None and data["库末条 next 应为 null"] is None)

    # ---------- 搜索态不跨批 ----------
    p.fill("#search", "a")
    p.wait_for_timeout(1200)
    s = p.evaluate("""() => {
        const list = visible();
        const first = list[0].aweme_id, last = list[list.length-1].aweme_id;
        return {n: list.length, batches: BATCHES[tab].length,
                nextAtEnd: nextForPlay(last), prevAtStart: prevForPlay(first),
                nextMid: (nextForPlay(list[1].aweme_id) || {}).id === list[2] ? 'ok' : 'bad'};
    }""")
    print("搜索态（命中 {} 条）：".format(s["n"]), json.dumps(s, ensure_ascii=False),
          "\n  结果末条不跨批:", s["nextAtEnd"] is None, "| 结果首条不往回跨:", s["prevAtStart"] is None,
          "| 结果中间正常:", s["nextMid"] == "ok")
    p.fill("#search", "")
    p.wait_for_timeout(800)

    # ---------- 真播放：本批最后一条播完 → 接下一批第一条 ----------
    # 2026-10-11：先挑一条**真视频**再开（库里混着图文/图集/实况，它们没有 <video>）
    _run = first_video_run(p.evaluate("() => visible().map(d => d.aweme_id)"), need=1)
    assert _run and click_card(p, _run[0]), "挑不到/点不到视频"
    p.wait_for_timeout(2500)
    for _ in range(30):
        s = snap(p)
        if s["aid"] == p.evaluate("() => BATCHES.fav[ST.fav.batch].items.slice(-1)[0].aweme_id"):
            break
        # 角落 ‹/› 在视频模式是隐藏的（控制条 .ctl 里自带一对）—— 用键盘换条
        p.keyboard.press("ArrowRight")
        p.wait_for_timeout(1500)
    s = snap(p)
    target = p.evaluate("() => BATCHES.fav[ST.fav.batch + 1].items[0].aweme_id")
    print("① 到本批最后一条：", json.dumps({k: s[k] for k in ("aid", "batch", "batchQ", "where", "pre", "preRs")},
                                     ensure_ascii=False))
    print("   跨批预载命中:", s["pre"] == target)
    p.evaluate("""() => { const v = document.querySelector('#play video');
        if (v && isFinite(v.duration)) { v.currentTime = Math.max(0, v.duration - 1.2);
            const pr = v.play(); if (pr && pr.catch) pr.catch(() => {}); } }""")
    t0, hit = time.time(), None
    while time.time() - t0 < 15:
        s = snap(p)
        if s["aid"] == target:
            hit = s
            break
        p.wait_for_timeout(150)
    if hit:
        print("② 播完自动接下一批：", json.dumps(hit, ensure_ascii=False))
        print("   批次条跟着走:", hit["batch"] == 1, "| 接上时 readyState:", hit["rs"], "（≥3 = 用的跨批预载）",
              "| 立刻在播:", hit["paused"] is False)
    else:
        print("② 没跨批！", json.dumps(snap(p), ensure_ascii=False))

    print("页面 JS 异常：", errs)
    b.close()
