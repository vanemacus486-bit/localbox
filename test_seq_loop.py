# -*- coding: utf-8 -*-
"""验收：播完行为（顺序/循环/停）+ 顺序模式预载下一条（换条不卡）。

前提：解析服务在跑。用法：venv\\Scripts\\python.exe test_seq_loop.py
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
                dur: v ? Math.round(v.duration*10)/10 : null,
                pre: pre ? {aid: pre.dataset.aid, rs: pre.readyState, muted: pre.muted,
                            buffered: pre.buffered.length} : null,
                want: list[1] ? list[1].aweme_id : null,
                stat: document.getElementById('plstat').textContent,
                mode: (document.querySelector('#iMode button[aria-pressed="true"]')||{}).textContent,
                modeVar: playMode};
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
    p.wait_for_timeout(3000)
    s = snap(p)
    print("① 开播：", json.dumps(s, ensure_ascii=False))
    first = s["aid"]

    # 预载检查（点开几秒后应该已经有下一条在 #prebox 里缓冲）
    p.wait_for_timeout(4000)
    s = snap(p)
    print("② 预载：", json.dumps(s, ensure_ascii=False))
    print("   预载的是下一条：", s["pre"] and s["pre"]["aid"] == s["want"],
          "| 预载已缓冲段数:", s["pre"] and s["pre"]["buffered"],
          "| 预载元素静音:", s["pre"] and s["pre"]["muted"])
    p.screenshot(path=os.path.join(SHOT, "95-preload.png"))

    # 顺序播下一条：等它自己播完（第一条 8.8 秒）
    t0 = time.time()
    switched = None
    while time.time() - t0 < 30:
        s = snap(p)
        if s["aid"] and s["aid"] != first:
            switched = (round(time.time() - t0, 1), s)
            break
        p.wait_for_timeout(200)
    print("③ 播完自动接上：", json.dumps(switched[1], ensure_ascii=False) if switched else "没切！",
          "| 从开播算起", switched[0] if switched else "-", "秒")
    if switched:
        print("   切过去时 readyState:", switched[1]["rs"], "（>=3 说明是缓冲好的，没重新卡）",
              "| 立刻在播:", switched[1]["paused"] is False)

    # 模式循环：顺序 → 循环 → 停 → 顺序
    labels = [snap(p)["modeVar"]]
    for _ in range(3):
        p.keyboard.press("l")
        p.wait_for_timeout(400)
        labels.append(snap(p)["modeVar"])
    print("④ L 键循环模式：", labels, "| 按钮文案:", [snap(p)["mode"] for _ in range(1)])

    # 循环模式：跳到结尾，应重播同一条
    p.keyboard.press("l")               # 停 → 顺序
    p.wait_for_timeout(300)
    if snap(p)["modeVar"] != "seq":
        print("   (模式没回到 seq:", snap(p)["modeVar"], ")")
    p.evaluate("() => { const v=document.querySelector('#play video'); v.currentTime = Math.max(0, v.duration-1.3); }")
    p.wait_for_timeout(3000)
    s = snap(p)
    print("⑤ 顺序模式到尾前 1.3 秒后：", json.dumps(s, ensure_ascii=False))

    # 切到循环，再跳结尾
    while snap(p)["modeVar"] != "loop":
        p.keyboard.press("l")
        p.wait_for_timeout(250)
    base_aid = snap(p)["aid"]
    p.evaluate("() => { const v=document.querySelector('#play video'); v.currentTime = Math.max(0, v.duration-1.3); }")
    p.wait_for_timeout(3200)
    s = snap(p)
    print("⑥ 循环模式到尾后：", json.dumps(s, ensure_ascii=False), "| 还是同一条:", s["aid"] == base_aid)

    # 切到「停」，再跳结尾
    while snap(p)["modeVar"] != "off":
        p.keyboard.press("l")
        p.wait_for_timeout(250)
    p.evaluate("() => { const v=document.querySelector('#play video'); v.currentTime = Math.max(0, v.duration-1.3); }")
    p.wait_for_timeout(3200)
    s = snap(p)
    print("⑦ 停模式到尾后：", json.dumps(s, ensure_ascii=False), "| 停住了:", s["paused"] is True,
          "| 预载已清:", s["pre"] is None)

    print("页面 JS 异常：", errs)
    b.close()
