# -*- coding: utf-8 -*-
"""边界验收：顺序模式播到**当前批次最后一条**时应该停住并说明，不绕圈；箭头到边界置灰。

用法：venv\\Scripts\\python.exe test_seq_end.py
"""
import json
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

HERE = str(Path(__file__).resolve().parent)
PAGE = "file:///" + (HERE + "/douyin_data/Bridge.html").replace("\\", "/")


def snap(p):
    return p.evaluate("""() => {
        const v = document.querySelector('#play video');
        const pre = document.querySelector('#prebox video');
        const list = visible();
        return {aid: v ? v.dataset.aid : null, idx: list.findIndex(d => v && d.aweme_id === v.dataset.aid),
                n: list.length, last: list.length ? list[list.length-1].aweme_id : null,
                paused: v ? v.paused : null, stat: document.getElementById('plstat').textContent,
                pre: pre ? pre.dataset.aid : null,
                // 侧栏换条按钮 2026-10-28 已移除（改用 ←/→ 键），取不到就不报错
                nextDisabled: (document.getElementById('plnext') || {}).disabled,
                prevDisabled: (document.getElementById('plprev') || {}).disabled};
    }""")


with sync_playwright() as pw:
    b = pw.chromium.launch(channel="msedge", headless=False, args=["--no-first-run"])
    p = b.new_context(viewport={"width": 1536, "height": 864}).new_page()
    errs = []
    p.on("pageerror", lambda e: errs.append(str(e)[:200]))
    p.goto(PAGE, timeout=120000)
    p.wait_for_timeout(3500)
    xy = p.eval_on_selector(".card .shot img", "el => {const r = el.getBoundingClientRect(); return {x:r.x+r.width/2, y:r.y+r.height/2};}")
    p.mouse.click(xy["x"], xy["y"])
    p.wait_for_timeout(2500)
    print("起点:", json.dumps({k: snap(p)[k] for k in ("aid", "idx", "n")}, ensure_ascii=False),
          "| 上一条按钮置灰:", snap(p)["prevDisabled"])

    # 一路点到最后一条
    for i in range(12):
        s = snap(p)
        if s["nextDisabled"]:
            break
        # 角落 ‹/› 在视频模式是隐藏的（控制条 .ctl 里自带一对）—— 用键盘换条
        p.keyboard.press("ArrowRight")
        p.wait_for_timeout(1800)
    s = snap(p)
    print("到最后一条:", json.dumps(s, ensure_ascii=False), "| 下一条按钮置灰:", s["nextDisabled"])
    print("   是不是列表末尾:", s["aid"] == s["last"], "| 预载应为空:", s["pre"] is None)

    # 让它播到尾
    p.evaluate("""() => { const v = document.querySelector('#play video');
        if (v && isFinite(v.duration)) { v.currentTime = Math.max(0, v.duration - 1.2);
            const pr = v.play(); if (pr && pr.catch) pr.catch(() => {}); } }""")
    t0 = time.time()
    while time.time() - t0 < 8:
        p.wait_for_timeout(300)
        s = snap(p)
        if s["paused"]:
            break
    print("末尾播完:", json.dumps({k: s[k] for k in ("aid", "paused", "stat", "pre")}, ensure_ascii=False))
    print("   停住了、没绕回第一条:", s["paused"] is True and s["aid"] == s["last"])
    print("页面 JS 异常：", errs)
    b.close()
