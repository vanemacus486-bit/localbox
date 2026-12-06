# -*- coding: utf-8 -*-
"""验收：两态播完行为（顺序 ↔ 单条循环）+ 预载 + 末尾边界。

前提：解析服务在跑。用法：venv\\Scripts\\python.exe test_seq_loop3.py
"""
import json
import os
import time

from playwright.sync_api import sync_playwright

from bridge_test_util import click_card, first_video_run

HERE = os.path.dirname(os.path.abspath(__file__))
PAGE = "file:///" + (HERE + "/douyin_data/Bridge.html").replace("\\", "/")


def snap(p):
    return p.evaluate("""() => {
        const v = document.querySelector('#play video');
        const pre = document.querySelector('#prebox video');
        const list = visible();
        return {aid: v ? v.dataset.aid : null, idx: list.findIndex(d => v && d.aweme_id === v.dataset.aid),
                n: list.length, rs: v ? v.readyState : null, paused: v ? v.paused : null,
                curt: v ? Math.round(v.currentTime*10)/10 : null,
                pre: pre ? {aid: pre.dataset.aid, rs: pre.readyState} : null,
                want: list[1] ? list[1].aweme_id : null,
                stat: document.getElementById('plstat').textContent,
                modeText: (document.querySelector('#iMode button[aria-pressed="true"]')||{}).textContent, mode: playMode,
                nextDisabled: document.getElementById('plnext').disabled};
    }""")


def seek_end(p, back=1.2):
    p.evaluate("""(back) => { const v = document.querySelector('#play video');
        if (v && isFinite(v.duration)) { v.currentTime = Math.max(0, v.duration - back);
            const pr = v.play(); if (pr && pr.catch) pr.catch(() => {}); } }""", back)


with sync_playwright() as pw:
    b = pw.chromium.launch(channel="msedge", headless=False, args=["--no-first-run"])
    p = b.new_context(viewport={"width": 1536, "height": 864}).new_page()
    errs = []
    p.on("pageerror", lambda e: errs.append(str(e)[:200]))
    p.goto(PAGE, timeout=120000)
    p.wait_for_timeout(3500)

    ids = p.evaluate("() => visible().map(d => d.aweme_id)")
    # 2026-10-11：库里混着图文/图集/实况（不是视频、没有 <video>）—— 本测试只对真视频有意义
    run = first_video_run(ids, need=1)
    if not run:
        raise SystemExit("当前批次前 14 条里挑不到视频，换个批次再跑")
    first = run[0]
    print("用这条视频测:", first[-6:])
    assert click_card(p, first), "点不到那条卡片"
    p.wait_for_timeout(3000)
    s = snap(p)
    print("① 开播:", json.dumps({k: s[k] for k in ("aid", "rs", "paused", "stat", "mode", "modeText")}, ensure_ascii=False))
    print("   提示行:", s["hint"])
    print("   按钮 title:", s["modeTitle"])

    p.wait_for_timeout(3500)
    s = snap(p)
    print("② 预载:", json.dumps(s["pre"], ensure_ascii=False), "| 命中下一条:", bool(s["pre"] and s["pre"]["aid"] == s["want"]))

    # L 只在两态之间来回
    labels = [snap(p)["mode"]]
    for _ in range(4):
        p.keyboard.press("l")
        p.wait_for_timeout(300)
        labels.append(snap(p)["mode"])
    print("③ L 循环（应只有 seq/loop 交替）:", labels, "| 无 off:", "off" not in labels)

    # 顺序：自然播完自动接上（第一条 8.8 秒）
    while snap(p)["mode"] != "seq":
        p.keyboard.press("l")
        p.wait_for_timeout(250)
    first = snap(p)["aid"]
    want = snap(p)["want"]
    t0 = time.time()
    hit = None
    while time.time() - t0 < 25:
        s = snap(p)
        if s["aid"] and s["aid"] != first:
            hit = s
            break
        p.wait_for_timeout(150)
    print("④ 顺序自动接下一条:", bool(hit),
          json.dumps({k: hit[k] for k in ("aid", "rs", "paused", "stat")}, ensure_ascii=False) if hit else "",
          "| 是预载那条:", bool(hit and hit["aid"] == want))

    # 循环：跳结尾应重播同一条
    while snap(p)["mode"] != "loop":
        p.keyboard.press("l")
        p.wait_for_timeout(250)
    base = snap(p)["aid"]
    seek_end(p)
    p.wait_for_timeout(3500)
    s = snap(p)
    print("⑤ 循环到尾后:", json.dumps({k: s[k] for k in ("aid", "curt", "paused", "stat")}, ensure_ascii=False),
          "| 还是同一条:", s["aid"] == base, "| 又从头:", (s["curt"] or 9) < 4,
          "| 预载应为空:", s["pre"] is None)

    # 末尾边界：顺序模式走到最后一条播完 → 停住 + 提示（不是"播完停"这个模式，是列表到头）
    while snap(p)["mode"] != "seq":
        p.keyboard.press("l")
        p.wait_for_timeout(250)
    for _ in range(12):
        if snap(p)["nextDisabled"]:
            break
        # 角落 ‹/› 在视频模式是隐藏的（控制条 .ctl 里自带一对）—— 用键盘换条
        p.keyboard.press("ArrowRight")
        p.wait_for_timeout(1500)
    seek_end(p)
    t0 = time.time()
    while time.time() - t0 < 8:
        p.wait_for_timeout(300)
        s = snap(p)
        if s["paused"]:
            break
    # 注意：跨批接续上线后，"本批末尾"不是终点 —— 会接下一批（整个库末尾才停）。
    # 库末尾的判定在 test_cross_batch2.py 的数据级检查里（库末条 next 必须为 null）。
    print("⑥ 到本批末尾后:", json.dumps({k: s[k] for k in ("aid", "idx", "n", "paused", "stat")}, ensure_ascii=False),
          "| 还在播（接下去了，不是停住）:", s["paused"] is False)

    print("页面 JS 异常：", errs)
    b.close()
