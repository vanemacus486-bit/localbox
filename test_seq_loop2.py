# -*- coding: utf-8 -*-
"""验收（v2）：播完行为（顺序/循环/停）+ 顺序模式预载下一条（换条不卡）。

前提：解析服务在跑。用法：venv\\Scripts\\python.exe test_seq_loop2.py
"""
import json
import os
import time

from playwright.sync_api import sync_playwright

HERE = os.path.dirname(os.path.abspath(__file__))
PAGE = "file:///" + (HERE + "/douyin_data/Bridge.html").replace("\\", "/")
SHOT = os.path.join(HERE, "shots")


def snap(p):
    return p.evaluate("""() => {
        const v = document.querySelector('#play video');
        const pre = document.querySelector('#prebox video');
        const list = visible();
        return {aid: v ? v.dataset.aid : null, rs: v ? v.readyState : null,
                paused: v ? v.paused : null, curt: v ? Math.round(v.currentTime*10)/10 : null,
                dur: v && isFinite(v.duration) ? Math.round(v.duration*10)/10 : null,
                pre: pre ? {aid: pre.dataset.aid, rs: pre.readyState, muted: pre.muted,
                            ranges: pre.buffered.length} : null,
                want: list[1] ? list[1].aweme_id : null,
                stat: document.getElementById('plstat').textContent,
                modeText: document.getElementById('plmode').textContent, mode: playMode};
    }""")


def set_mode(p, want, limit=5):
    for _ in range(limit):
        if snap(p)["mode"] == want:
            return True
        p.keyboard.press("l")
        p.wait_for_timeout(300)
    return snap(p)["mode"] == want


def seek_end(p, back=1.3):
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

    xy = p.eval_on_selector(".card .shot img", "el => {const r = el.getBoundingClientRect(); return {x:r.x+r.width/2, y:r.y+r.height/2};}")
    p.mouse.click(xy["x"], xy["y"])
    p.wait_for_timeout(2500)
    s0 = snap(p)
    first = s0["aid"]
    print("① 点开第一条：", json.dumps({k: s0[k] for k in ("aid", "rs", "dur", "paused", "stat", "mode")},
                                    ensure_ascii=False))

    p.wait_for_timeout(3000)
    s = snap(p)
    print("② 预载：", json.dumps(s["pre"], ensure_ascii=False), "| 期望下一条", s["want"],
          "| 命中:", bool(s["pre"] and s["pre"]["aid"] == s["want"]), "| 状态行:", s["stat"])
    p.screenshot(path=os.path.join(SHOT, "95-preload.png"))

    t0 = time.time()
    hit = None
    while time.time() - t0 < 30:
        s = snap(p)
        if s["aid"] and s["aid"] != first:
            hit = s
            break
        p.wait_for_timeout(150)
    if hit:
        print("③ 自动接下一条：", json.dumps({k: hit[k] for k in ("aid", "rs", "paused", "curt", "dur", "stat")},
                                        ensure_ascii=False))
        print("   接上时 readyState =", hit["rs"], "（>=3 说明用的是预载好的，没有重新缓冲）",
              "| 立刻在播:", hit["paused"] is False, "| 就是预载那条:", hit["aid"] == s["want"])
    else:
        print("③ 没自动接上！", json.dumps(snap(p), ensure_ascii=False))

    print("④ L 切循环:", set_mode(p, "loop"), "| 按钮:", snap(p)["modeText"], "| 预载已清:", snap(p)["pre"] is None)
    print("   切停:", set_mode(p, "off"), "| 按钮:", snap(p)["modeText"])
    print("   切回顺序:", set_mode(p, "seq"), "| 按钮:", snap(p)["modeText"])

    set_mode(p, "loop")
    base = snap(p)["aid"]
    seek_end(p)
    p.wait_for_timeout(3500)
    s = snap(p)
    print("⑤ 循环模式到尾后：", json.dumps({k: s[k] for k in ("aid", "curt", "paused", "stat")}, ensure_ascii=False),
          "| 还是同一条:", s["aid"] == base, "| 又从头:", (s["curt"] or 9) < 4)

    set_mode(p, "off")
    seek_end(p)
    p.wait_for_timeout(3500)
    s = snap(p)
    print("⑥ 停模式到尾后：", json.dumps({k: s[k] for k in ("aid", "curt", "paused", "stat")}, ensure_ascii=False),
          "| 停住:", s["paused"] is True, "| 预载已清:", s["pre"] is None)

    set_mode(p, "seq")
    p.wait_for_timeout(2000)
    s = snap(p)
    print("⑦ 回顺序后预载：", json.dumps(s["pre"], ensure_ascii=False), "| 状态行:", s["stat"])
    base = s["aid"]
    seek_end(p)
    t0 = time.time()
    hit = None
    while time.time() - t0 < 12:
        s = snap(p)
        if s["aid"] and s["aid"] != base:
            hit = s
            break
        p.wait_for_timeout(150)
    print("   到尾后自动接上:", bool(hit),
          json.dumps({k: hit[k] for k in ("aid", "rs", "paused", "stat")}, ensure_ascii=False) if hit else "")

    print("页面 JS 异常：", errs)
    b.close()
