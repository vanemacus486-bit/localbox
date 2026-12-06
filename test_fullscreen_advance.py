# -*- coding: utf-8 -*-
"""复现：换条时全屏会不会掉？
  A) 我们自己的 ⛶/F 全屏（全屏元素 = #play .screen）
  B) 视频原生控件全屏（全屏元素 = <video>）

用法：venv\\Scripts\\python.exe test_fullscreen_advance.py
"""
import json
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

from bridge_test_util import click_card, first_video_run

PAGE = (Path(__file__).resolve().parent / "douyin_data" / "Bridge.html").as_uri()


def fs(p):
    return p.evaluate("""() => ({
        fe: document.fullscreenElement ? (document.fullscreenElement.className || document.fullscreenElement.tagName) : null,
        tag: document.fullscreenElement ? document.fullscreenElement.tagName : null,
        aid: (document.querySelector('#play video') || {}).dataset ? document.querySelector('#play video').dataset.aid : null,
        vis: (document.querySelector('#play video') || {}).style ? document.querySelector('#play video').style.visibility : null,
        stat: document.getElementById('plstat').textContent})""")


with sync_playwright() as pw:
    b = pw.chromium.launch(channel="msedge", headless=False, args=["--no-first-run"])
    p = b.new_context(viewport={"width": 1536, "height": 864}).new_page()
    errs = []
    p.on("pageerror", lambda e: errs.append(str(e)[:160]))
    p.goto(PAGE, timeout=120000)
    p.wait_for_timeout(3500)
    # 2026-10-11：先挑一条**真视频**（图文/图集/实况不是视频，全屏那套语义对它们无意义）
    _run = first_video_run(p.evaluate("() => visible().map(d => d.aweme_id)"), need=1)
    assert _run and click_card(p, _run[0]), "挑不到/点不到视频"
    p.wait_for_timeout(3000)

    # ---- A) 我们的 ⛶ ----
    p.click("#plbig")
    p.wait_for_timeout(1500)
    print("A 进全屏:", json.dumps(fs(p), ensure_ascii=False))
    # 角落 ‹/› 在视频模式是隐藏的（控制条 .ctl 里自带一对）—— 用键盘换条
    p.keyboard.press("ArrowRight")
    p.wait_for_timeout(3000)
    print("A 点下一条后:", json.dumps(fs(p), ensure_ascii=False))
    p.keyboard.press("Escape")
    p.wait_for_timeout(1200)

    # ---- B) 视频原生全屏（在真实按键处理里调 requestFullscreen，保证有用户手势）----
    p.evaluate("""() => {
        document.addEventListener('keydown', e => {
          if (e.key === 'z') { const v = document.querySelector('#play video'); if (v) v.requestFullscreen(); }
        });
    }""")
    p.keyboard.press("z")
    p.wait_for_timeout(1500)
    print("B 进原生全屏:", json.dumps(fs(p), ensure_ascii=False))
    p.keyboard.press("ArrowRight")          # 换条（键盘这时在 video 上，可能被播放器吃掉；下面再用按钮）
    p.wait_for_timeout(2500)
    print("B 换条后:", json.dumps(fs(p), ensure_ascii=False))

    # 自动接续也试一次
    p.evaluate("""() => { const v=document.querySelector('#play video');
        if (v && isFinite(v.duration)) { v.currentTime = Math.max(0, v.duration-1.2);
            const pr=v.play(); if (pr&&pr.catch) pr.catch(()=>{}); } }""")
    p.wait_for_timeout(4000)
    print("B 自动接续后:", json.dumps(fs(p), ensure_ascii=False))
    print("页面 JS 异常:", errs)
    b.close()
