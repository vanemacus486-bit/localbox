# -*- coding: utf-8 -*-
"""端到端验收：直链优先模式（点一下就播）+ 解析服务不可用时的退回。

前提：解析服务在跑（wscript update-launcher.vbs "tiktokbridge:play"，或用 --serve 直接起）。
用法：vensv\\Scripts\\python.exe test_direct_play.py
"""
import json
import os
import time

from playwright.sync_api import sync_playwright

HERE = os.path.dirname(os.path.abspath(__file__))
PAGE = "file:///" + (HERE + "/douyin_data/Bridge.html").replace("\\", "/")
SHOT = os.path.join(HERE, "shots")


def media(p):
    return p.evaluate("""() => {
        const v = document.querySelector('#play video'), f = document.querySelector('#play iframe');
        return {video: v ? {rs: v.readyState, paused: v.paused, curt: Math.round(v.currentTime*10)/10,
                            w: v.videoWidth, dur: Math.round(v.duration*10)/10,
                            src: (v.currentSrc||'').slice(0,58), err: v.error?v.error.code:null} : null,
                iframe: f ? f.src.slice(-30) : null,
                stat: document.getElementById('plstat').textContent,
                on: document.getElementById('play').classList.contains('on')};
    }""")


def wait_video(p, secs=25):
    t0 = time.time()
    while time.time() - t0 < secs:
        m = media(p)
        if m["video"] and m["video"]["rs"] >= 2:
            return m, round(time.time() - t0, 1)
        p.wait_for_timeout(700)
    return media(p), round(time.time() - t0, 1)


with sync_playwright() as pw:
    b = pw.chromium.launch(channel="msedge", headless=False, args=["--no-first-run"])
    p = b.new_context(viewport={"width": 1536, "height": 864}).new_page()
    errs = []
    p.on("pageerror", lambda e: errs.append(str(e)[:200]))
    p.goto(PAGE, timeout=120000)
    p.wait_for_timeout(3500)

    # ① 点封面 → 直链 + 自动播
    xy = p.eval_on_selector(".card .shot img", "el => {const r = el.getBoundingClientRect(); return {x:r.x+r.width/2, y:r.y+r.height/2};}")
    p.mouse.click(xy["x"], xy["y"])
    m, t = wait_video(p)
    print("① 点封面：", json.dumps(m, ensure_ascii=False), "| 等", t, "秒")
    p.wait_for_timeout(2500)
    print("   2.5 秒后仍在放：", json.dumps(media(p)["video"], ensure_ascii=False))
    p.screenshot(path=os.path.join(SHOT, "90-direct.png"))
    src1 = (media(p)["video"] or {}).get("src", "")

    # ② → 换下一条（仍应是直链、自动播）
    # 角落 ‹/› 在视频模式是隐藏的（控制条 .ctl 里自带一对）—— 用键盘换条
    p.keyboard.press("ArrowRight")
    m, t = wait_video(p)
    print("② 下一条：", json.dumps(m, ensure_ascii=False), "| 等", t, "秒",
          "| 换了源:", (m["video"] or {}).get("src", "") != src1)

    # ③ 空格暂停/继续
    p.keyboard.press(" ")
    p.wait_for_timeout(600)
    paused = (media(p)["video"] or {}).get("paused")
    p.keyboard.press(" ")
    p.wait_for_timeout(900)
    playing = not (media(p)["video"] or {}).get("paused")
    print("③ 空格：暂停=", paused, " 再按一次恢复播放=", playing)

    # ④ F 全屏（直链模式下全屏的是同一格）
    p.keyboard.press("f")
    p.wait_for_timeout(1500)
    print("④ F 全屏：", p.evaluate("() => document.fullscreenElement ? document.fullscreenElement.className : null"))
    p.keyboard.press("Escape")
    p.wait_for_timeout(1000)
    print("   Esc 退全屏后弹层还在：", media(p)["on"])

    # ⑤ 解析服务不可用 → 退回官方 iframe（用路由掐掉 127.0.0.1:9021，保证可重复）
    p.route("**://127.0.0.1:9021/**", lambda route: route.abort())
    # 角落 ‹/› 在视频模式是隐藏的（控制条 .ctl 里自带一对）—— 用键盘换条
    p.keyboard.press("ArrowRight")
    t0 = time.time()
    while time.time() - t0 < 30:
        m = media(p)
        if m["iframe"]:
            break
        p.wait_for_timeout(700)
    print("⑤ 掐掉服务后：", json.dumps(m, ensure_ascii=False), "| 等", round(time.time() - t0, 1), "秒")
    p.screenshot(path=os.path.join(SHOT, "91-fallback.png"))

    # ⑥ 恢复服务后（新开一个页面）应该又能直链
    p.unroute("**://127.0.0.1:9021/**")
    p.keyboard.press("Escape")
    p.reload(timeout=120000)
    p.wait_for_timeout(4000)
    xy = p.eval_on_selector(".card .shot img", "el => {const r = el.getBoundingClientRect(); return {x:r.x+r.width/2, y:r.y+r.height/2};}")
    p.mouse.click(xy["x"], xy["y"])
    m, t = wait_video(p)
    print("⑥ 刷新后再点：", json.dumps(m, ensure_ascii=False), "| 等", t, "秒")
    print("页面 JS 异常：", errs)
    b.close()
