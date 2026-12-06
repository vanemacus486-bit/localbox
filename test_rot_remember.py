# -*- coding: utf-8 -*-
"""验收：旋转「记住」只对单个视频生效（2026-10-31 用户要求）。

用户原话：记忆只针对单个视频，不要影响其他视频。
所以上一轮的「全局默认角度」作废，改成**按 aweme_id 记**：

**测的 seam（公开边界，不是内部实现）**
  S1  DOM：#plrotkeep 存在，初始未记住
  S2  行为：A 转到 90° 点 ⇲ → localStorage['bridge.rot.per'] 里有 A:90
  S3  行为：换到 B（openPlay）→ 角度是 0，**不受 A 影响**  ← 本轮核心
  S4  行为：回到 A → 角度又是 90
  S5  行为：重新加载页面 → A 还是 90、B 还是 0（持久化且互不干扰）
  S6  行为：在 A 上再点一次 ⇲ → A 的记录删掉，角度归 0

**不测什么**：transform 的具体像素 / rotate 字符串 —— 那是实现细节。
**不依赖**：解析服务（9021）。playMedia 被 stub 成空函数，只验状态。

用法：venv\\Scripts\\python.exe test_rot_remember.py
"""
import json
import os
import sys

from playwright.sync_api import sync_playwright

HERE = os.path.dirname(os.path.abspath(__file__))
PAGE = "file:///" + (HERE + "/douyin_data/Bridge.html").replace("\\", "/")
KEY = "bridge.rot.per"

FAILS = []


def check(name, ok, detail=""):
    print(("  ok   " if ok else "  FAIL ") + name + (("  " + detail) if detail else ""))
    if not ok:
        FAILS.append(name)


def prepare(p):
    """stub 掉解析与绘制：只留纯状态机，离线可跑。"""
    p.evaluate("""() => {
        window.rotTarget = () => ({style: {}, videoWidth: 1080, videoHeight: 1920});
        window.playMedia = () => {};      // 不发请求、不建 <video>
        window.ensurePreload = () => {};
        window.paintFocus = () => {};
    }""")


def store(p):
    raw = p.evaluate("() => { try { return localStorage.getItem('%s'); } catch (e) { return 'ERR'; } }" % KEY)
    if raw in (None, "ERR"):
        return raw
    try:
        return json.loads(raw)
    except Exception:
        return raw


def state(p):
    return p.evaluate("""() => {
        const b = document.getElementById('plrotkeep');
        let play = null, pid = null;
        try { play = playRot; } catch (e) { play = 'absent'; }
        try { pid = playId; } catch (e) { pid = 'absent'; }
        return {
            has: !!b,
            pressed: b ? b.getAttribute('aria-pressed') : null,
            title: b ? b.title : '',
            play: play, pid: pid,
            toast: (document.getElementById('toast') || {}).textContent || ''
        };
    }""")


def ids(p):
    """从页面数据里拿两条真实 aweme_id，保证 openPlay 能找到条目。"""
    return p.evaluate("""() => {
        const out = [];
        for (const t of ['fav', 'like', 'hot']) {
            for (const r of (DATA[t] || [])) {
                if (r && r.aweme_id) { out.push(r.aweme_id); if (out.length >= 2) return out; }
            }
        }
        return out;
    }""")


with sync_playwright() as pw:
    b = pw.chromium.launch(channel="msedge", headless=True, args=["--no-first-run"])
    ctx = b.new_context(viewport={"width": 1536, "height": 864})
    p = ctx.new_page()
    errs = []
    p.on("pageerror", lambda e: errs.append(str(e)[:200]))
    p.goto(PAGE, timeout=120000)
    p.wait_for_timeout(2500)
    prepare(p)

    print("S1 按钮存在 + 初始态")
    s = state(p)
    check("#plrotkeep 存在", s["has"])
    check("初始 aria-pressed 为 false", s["pressed"] == "false", repr(s["pressed"]))
    check("初始没有记录", store(p) in (None, {}), repr(store(p)))

    two = ids(p)
    if len(two) < 2:
        print("  !! 页面数据里拿不到两条 id，测试没法继续")
        b.close()
        sys.exit(1)
    A, B = two[0], two[1]
    print("  A=%s  B=%s" % (A, B))

    if FAILS:
        print("\n红：S1 不通过，后面的切片先不跑。")
        print("页面 JS 异常：", errs)
        b.close()
        sys.exit(1)

    print("S2 在 A 上转到 90° 并点「记住」")
    p.evaluate("(id) => openPlay(id)", A)
    p.wait_for_timeout(200)
    prepare(p)                                  # openPlay 可能重建了元素，重新 stub 一次
    p.evaluate("() => cycleRot()")              # 0 -> 90
    p.wait_for_timeout(100)
    check("A 转到 90°", state(p)["play"] == 90, repr(state(p)["play"]))
    check("记住前 pressed=false", state(p)["pressed"] == "false")
    p.evaluate("() => document.getElementById('plrotkeep').click()")
    p.wait_for_timeout(200)
    st = store(p)
    check("记录里有 A=90", isinstance(st, dict) and st.get(A) == 90, repr(st))
    check("按钮变成已记住", state(p)["pressed"] == "true", repr(state(p)["pressed"]))
    check("给了 toast 反馈", "记住" in state(p)["toast"], repr(state(p)["toast"][:60]))

    print("S3 换到 B —— 不该被 A 的角度污染")
    p.evaluate("(id) => openPlay(id)", B)
    p.wait_for_timeout(200)
    check("B 的角度是 0", state(p)["play"] == 0, repr(state(p)["play"]))
    check("B 上 pressed=false", state(p)["pressed"] == "false", repr(state(p)["pressed"]))
    st = store(p)
    check("记录里没有 B", isinstance(st, dict) and B not in st, repr(st))

    print("S4 回到 A —— 还是 90")
    p.evaluate("(id) => openPlay(id)", A)
    p.wait_for_timeout(200)
    check("A 的角度是 90", state(p)["play"] == 90, repr(state(p)["play"]))
    check("A 上 pressed=true", state(p)["pressed"] == "true", repr(state(p)["pressed"]))

    print("S5 重新加载页面 —— 两条各自记住")
    p.reload(timeout=120000)
    p.wait_for_timeout(2500)
    prepare(p)
    p.evaluate("(id) => openPlay(id)", A)          # 开播才谈得上「用记住的角度」
    p.wait_for_timeout(200)
    check("加载后开播 A 仍是 90", state(p)["play"] == 90, repr(state(p)["play"]))
    p.evaluate("(id) => openPlay(id)", B)
    p.wait_for_timeout(200)
    check("加载后 B 仍是 0", state(p)["play"] == 0, repr(state(p)["play"]))

    print("S6 在 A 上再点一次取消")
    p.evaluate("(id) => openPlay(id)", A)
    p.wait_for_timeout(200)
    prepare(p)
    p.evaluate("() => document.getElementById('plrotkeep').click()")
    p.wait_for_timeout(200)
    st = store(p)
    check("A 的记录被删", st is None or (isinstance(st, dict) and A not in st), repr(st))
    check("A 的角度回到 0", state(p)["play"] == 0, repr(state(p)["play"]))
    check("A 上 pressed=false", state(p)["pressed"] == "false", repr(state(p)["pressed"]))

    print("页面 JS 异常：", errs)
    b.close()

if FAILS:
    print("\n红：%d 项不通过 -> %s" % (len(FAILS), ", ".join(FAILS)))
    sys.exit(1)
print("\n绿：全部通过。")
