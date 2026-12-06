# -*- coding: utf-8 -*-
"""坏文件跳过 v3：用户**直接点那张坏卡**（预载阶段没先抓到）时的路径。

期望：坏的那条以 hidden 状态报错 → 立刻跳到下一条可播的；坏画面一次都不露。

用法：venv\\Scripts\\python.exe test_bad_skip3.py
"""
import json
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

PAGE = (Path(__file__).resolve().parent / "douyin_data" / "Bridge.html").as_uri()
BAD = "https://v11-weba.douyinvod.com/broken-not-exist/video.mp4"

PATCH = """(target) => {
    if (!window.__realResolve) window.__realResolve = resolveUrl;
    const real = window.__realResolve;
    resolveUrl = (id) => real(id).then(j => (id === target)
        ? Object.assign({}, j, {url: '%s'}) : j);
    return true;
}""" % BAD

SNAP = """() => {
    const v = document.querySelector('#play video');
    return {aid: v ? v.dataset.aid : null, vis: v ? (v.style.visibility || 'visible') : null,
            rs: v ? v.readyState : null, paused: v ? v.paused : null,
            err: (v && v.error) ? v.error.code : null,
            bad: [...badIds], skipRun: skipRun,
            stat: document.getElementById('plstat').textContent};
}"""

with sync_playwright() as pw:
    b = pw.chromium.launch(channel="msedge", headless=False, args=["--no-first-run"])
    p = b.new_context(viewport={"width": 1536, "height": 864}).new_page()
    errs = []
    p.on("pageerror", lambda e: errs.append(str(e)[:200]))
    p.goto(PAGE, timeout=120000)
    p.wait_for_timeout(3500)
    ids = p.evaluate("() => visible().map(d => d.aweme_id)")
    item1, item2 = ids[0], ids[1]
    p.evaluate(PATCH, item1)                    # 第一条就是坏的
    print("把第一条({})弄坏，然后像用户一样点它".format(item1[-6:]))

    xy = p.eval_on_selector(".card .shot img", "el => {const r = el.getBoundingClientRect(); return {x:r.x+r.width/2, y:r.y+r.height/2};}")
    p.mouse.click(xy["x"], xy["y"])

    log, t0 = [], time.time()
    while time.time() - t0 < 25:
        s = p.evaluate(SNAP)
        tag = (s["aid"], s["vis"], s["rs"], s["err"])
        if not log or log[-1][0] != tag:
            log.append((tag, round(time.time() - t0, 1), s["stat"]))
        if s["aid"] and s["aid"] != item1 and s["paused"] is False:
            break
        p.wait_for_timeout(80)

    print("轨迹:")
    for (tag, t, st) in log:
        print("    {:<8} {:<8} rs={:<4} err={:<6} {:>5}s  {}".format(
            (tag[0] or '-')[-6:], str(tag[1]), str(tag[2]), str(tag[3]), t, st[:42]))
    s = p.evaluate(SNAP)
    leaked = [(t, st) for (t, _, st) in [(tag, t, st) for (tag, t, st) in log]
              if t[0] == item1 and t[1] != 'hidden']
    print("最终: aid={} rs={} 在播={} | 坏条目={} | 状态: {}".format(
        (s["aid"] or '-')[-6:], s["rs"], s["paused"] is False, [x[-6:] for x in s["bad"]], s["stat"]))
    print("  跳到下一条可播的:", s["aid"] == item2, "| 坏了的那条被标记:", item1 in s["bad"],
          "| 坏画面可见过:", len(leaked), "次（应为 0）")
    print("页面 JS 异常:", errs)
    b.close()
