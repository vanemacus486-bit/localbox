"""看一眼真实页面里的播放层（C 方向）长什么样。"""
import json, pathlib, sys
from playwright.sync_api import sync_playwright

ROOT = pathlib.Path(__file__).resolve().parents[1]
PAGE = (ROOT / "douyin_data" / "Bridge.html").as_uri()
OUT = ROOT / "proto" / "_shots"
OUT.mkdir(exist_ok=True)

errs = []
with sync_playwright() as pw:
    b = pw.chromium.launch(channel="msedge", headless=True)
    for tag, (w, h) in {"wide": (1536, 864), "narrow": (900, 1000)}.items():
        pg = b.new_context(viewport={"width": w, "height": h}).new_page()
        pg.on("pageerror", lambda e: errs.append(str(e)[:200]))
        pg.on("console", lambda m: errs.append("[console] " + m.text[:160]) if m.type == "error" else None)
        pg.goto(PAGE, timeout=180000)
        pg.wait_for_timeout(3000)
        try:
            pg.click(".card .shot img", timeout=15000)
        except Exception as e:
            print("click fail", e)
        pg.wait_for_timeout(3500)
        info = pg.evaluate("""() => {
            const q = s => document.querySelector(s);
            const screen = q('#play .screen');
            return {
              on: q('#play').classList.contains('on'),
              screenKids: Array.from(screen.children).map(e => e.tagName + '.' + (e.className || '')),
              hasKbd: !!q('#plkbd'),
              tag: (q('#pltag')||{}).textContent,
              title: (q('#ptext')||{}).textContent,
              meta: (q('#plmeta')||{}).textContent,
              win: (q('#plwin')||{}).textContent,
              pub: (q('#plpub')||{}).textContent,
              stat: (q('#plstat')||{}).textContent,
              t: (q('#ctt')||{}).textContent,
              cplay: q('#cplay') ? q('#cplay').dataset.state : null,
              mute: q('#plmute') ? q('#plmute').dataset.state : null,
              sideW: Math.round(q('#play .side').getBoundingClientRect().width),
              scrollH: q('.pbody') ? q('.pbody').scrollHeight : null,
              bodyH: q('.pbody') ? q('.pbody').clientHeight : null,
            };
        }""")
        print(tag, json.dumps(info, ensure_ascii=False))
        pg.screenshot(path=str(OUT / ("real-%s.png" % tag)))
        pg.close()
    b.close()

print("ERR:", errs[:5] if errs else "none")
