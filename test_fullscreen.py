# -*- coding: utf-8 -*-
"""验收：⛶ / F 全屏（只放画面那格），Esc 先退全屏不关弹层，再 Esc 才关。

用法：venv\\Scripts\\python.exe test_fullscreen.py
"""
import json
import os

from playwright.sync_api import sync_playwright

HERE = os.path.dirname(os.path.abspath(__file__))
PAGE = "file:///" + (HERE + "/douyin_data/Bridge.html").replace("\\", "/")
SHOT = os.path.join(HERE, "shots")


def fs(p):
    return p.evaluate("""() => ({fs: document.fullscreenElement ? (document.fullscreenElement.className || document.fullscreenElement.tagName) : null,
        on: document.getElementById('play').classList.contains('on'),
        btn: document.getElementById('plbig').textContent,
        screen: (() => {const r = document.querySelector('#play .screen').getBoundingClientRect();
                        return Math.round(r.width) + 'x' + Math.round(r.height);})()})""")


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
    print("① 弹层（窗口模式）:", json.dumps(fs(p), ensure_ascii=False))

    p.click("#plbig")
    p.wait_for_timeout(2500)
    print("② 点 ⛶ 之后:", json.dumps(fs(p), ensure_ascii=False))
    p.screenshot(path=os.path.join(SHOT, "80-fullscreen.png"))

    p.keyboard.press("Escape")
    p.wait_for_timeout(1500)
    print("③ Esc（应只退全屏、弹层还在）:", json.dumps(fs(p), ensure_ascii=False))

    p.keyboard.press("f")            # 键盘再进全屏
    p.wait_for_timeout(2000)
    print("④ 按 F 再进全屏:", json.dumps(fs(p), ensure_ascii=False))
    p.keyboard.press("f")
    p.wait_for_timeout(1500)
    print("⑤ 再按 F 退出:", json.dumps(fs(p), ensure_ascii=False))

    p.keyboard.press("Escape")
    p.wait_for_timeout(800)
    print("⑥ Esc（这次该关弹层）:", json.dumps(fs(p), ensure_ascii=False))
    print("页面 JS 异常:", errs)
    b.close()
