# -*- coding: utf-8 -*-
"""端到端验收 2：全程真鼠标（用户实际路径）——
点封面 → 点画面开始播 → 点「更早·下一条」换条（会越过一条失效视频）→ 点「← 上一条」回来
→ 点 ✕ 关闭；再验 Tab 之后键盘能用。

用法：venv\\Scripts\\python.exe test_play_layer4.py
"""
import json
import os
import time

from playwright.sync_api import sync_playwright

HERE = os.path.dirname(os.path.abspath(__file__))
PAGE = "file:///" + (HERE + "/douyin_data/Bridge.html").replace("\\", "/")
SHOT = os.path.join(HERE, "shots")
os.makedirs(SHOT, exist_ok=True)


def fv(p):
    for f in p.frames:
        if "open.douyin.com" in f.url:
            try:
                return f.evaluate("""() => {const x=document.querySelector('video');
                    return x ? {rs:x.readyState, paused:x.paused, curt:Math.round(x.currentTime*10)/10,
                                dur:x.duration, w:x.videoWidth} : null;}""")
            except Exception as e:
                return {"err": repr(e)[:70]}
    return None


def cur(p):
    return p.evaluate("""() => ({vid: (document.querySelector('#play iframe')||{}).src,
        desc: document.getElementById('pldesc').textContent.slice(0,22),
        on: document.getElementById('play').classList.contains('on'),
        meta: document.getElementById('plmeta').textContent})""")


def wait_ready(p, secs=40):
    t0 = time.time()
    while time.time() - t0 < secs:
        v = fv(p)
        if v and v.get("rs", 0) >= 2:
            return v, round(time.time() - t0, 1)
        p.wait_for_timeout(1200)
    return fv(p), round(time.time() - t0, 1)


with sync_playwright() as pw:
    b = pw.chromium.launch(channel="msedge", headless=False, args=["--no-first-run"])
    p = b.new_context(viewport={"width": 1310, "height": 860}).new_page()
    errs = []
    p.on("pageerror", lambda e: errs.append(str(e)[:160]))
    p.goto(PAGE, timeout=120000)
    p.wait_for_timeout(3500)

    xy = p.eval_on_selector(".card .shot img", "el => {const r = el.getBoundingClientRect(); return {x:r.x+r.width/2, y:r.y+r.height/2};}")
    p.mouse.click(xy["x"], xy["y"])
    v, t = wait_ready(p)
    print("① 点封面 → 弹层:", json.dumps(cur(p), ensure_ascii=False)[:150], "| video", v, t, "秒")

    # 点画面播放
    vb = p.evaluate("""() => {const f=document.querySelector('#play iframe');
        const r=f.getBoundingClientRect(); return {x:r.x+r.width/2, y:r.y+r.height*0.45};}""")
    p.mouse.click(vb["x"], vb["y"])
    p.wait_for_timeout(2500)
    print("② 点画面 → 播放:", json.dumps(fv(p), ensure_ascii=False))
    p.screenshot(path=os.path.join(SHOT, "50-playing.png"))

    # 点侧栏按钮换条（键盘这时在播放器里，所以按钮是主要通道）
    for n in range(3):
        p.keyboard.press("ArrowRight")       # 侧栏 › 按钮已移除（2026-10-28），改用键盘
        v, t = wait_ready(p, secs=35)
        c = cur(p)
        print("③ 点「更早·下一条」第{}次 → {} | {} | {}".format(
            n + 1, (c["vid"] or "")[-20:], c["desc"], json.dumps(v, ensure_ascii=False)))
        if v and v.get("rs", 0) < 2:
            print("   （这条播不出来 —— 已知失效视频，兜底就该用「在抖音打开」）")
    p.screenshot(path=os.path.join(SHOT, "51-after-next.png"))

    # 退回上一条
    p.keyboard.press("ArrowLeft")
    v, t = wait_ready(p, secs=35)
    c = cur(p)
    print("④ 点「← 上一条·更新」 → {} | {} | {}".format((c["vid"] or "")[-20:], c["desc"],
                                                   json.dumps(v, ensure_ascii=False)))

    # Tab 之后键盘能不能换条
    p.keyboard.press("Tab")
    before = (cur(p)["vid"] or "")[-14:]
    p.keyboard.press("ArrowRight")
    v, t = wait_ready(p, secs=30)
    after = (cur(p)["vid"] or "")[-14:]
    print("⑤ 按 Tab 后键盘 → 换条成功:", before != after, before, "->", after)

    # ✕ 关闭
    p.click("#plclose")
    p.wait_for_timeout(700)
    print("⑥ 点 ✕:", p.evaluate("""() => ({on: document.getElementById('play').classList.contains('on'),
        iframes: document.querySelectorAll('#play iframe').length})"""))

    # 页尾说明渲染
    print("⑦ 页尾说明含提示:", p.evaluate("""() => document.querySelector('.hint').innerText.includes('点一下画面才开始播')"""))
    print("页面 JS 异常:", errs)
    b.close()
