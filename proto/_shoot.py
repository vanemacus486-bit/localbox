"""一次性原型截图：4 个方向 x 2 个视口 + 几个交互态。跑完直接看 _shots/ 下的 png。"""
import pathlib
from playwright.sync_api import sync_playwright

ROOT = pathlib.Path(__file__).resolve().parent
OUT = ROOT / "_shots"
OUT.mkdir(exist_ok=True)
URL = (ROOT / "play-overlay.html").as_uri()
VIEWS = {"portrait": (671, 1300), "desktop": (1440, 900)}
STATE = {
    "A": ("document.querySelector('.LA [data-act=\"keys\"]').click()", "keys"),
    "B": ("document.querySelector('.b-drawer').classList.add('open')", "drawer"),
    "C": (None, ""),
    "D": ("document.querySelector('.d-morebtn').click()", "expanded"),
}
SEEK = "S.t = CLIPS[S.i].dur * 0.42; update();"

errs = []
with sync_playwright() as p:
    b = p.chromium.launch(channel="msedge")
    for v in "ABCD":
        for vn, (w, h) in VIEWS.items():
            pg = b.new_page(viewport={"width": w, "height": h}, device_scale_factor=1)
            pg.on("console", lambda m: errs.append(f"[{m.type}] {m.text}") if m.type == "error" else None)
            pg.on("pageerror", lambda e: errs.append(f"[pageerror] {e}"))
            pg.goto(f"{URL}?variant={v}")
            pg.wait_for_timeout(600)
            pg.screenshot(path=str(OUT / f"{v}-{vn}.png"))
            js, tag = STATE[v]
            if js:
                pg.evaluate(SEEK)
                pg.evaluate(js)
                pg.wait_for_timeout(500)
                pg.screenshot(path=str(OUT / f"{v}-{vn}-{tag}.png"))
            pg.close()
    b.close()

print("ERR:" if errs else "no console errors")
for e in errs:
    print(" ", e)
for f in sorted(OUT.glob("*.png")):
    print(" ", f.name, f.stat().st_size)
