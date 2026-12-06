"""把 preview.html 在浅色/深色下各截一张，作为重构对照图。"""

import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
OUT = HERE / "shots"
OUT.mkdir(exist_ok=True)
URL = (HERE / "preview.html").as_uri()


def main() -> int:
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", args=["--force-color-profile=srgb"])
        page = browser.new_page(viewport={"width": 1600, "height": 1000}, device_scale_factor=1)
        errors = []
        page.on("console", lambda msg: errors.append(f"{msg.type}: {msg.text}") if msg.type == "error" else None)
        page.on("pageerror", lambda err: errors.append(f"pageerror: {err}"))

        for theme in ("light", "dark"):
            page.goto(f"{URL}?theme={theme}")
            page.wait_for_timeout(400)
            target = OUT / f"settings-{theme}.png"
            page.screenshot(path=str(target))
            print("saved", target, target.stat().st_size)

        # 展开态 + 搜索过滤
        page.goto(f"{URL}?theme=light")
        page.wait_for_timeout(300)
        page.click(".dsp-expand")
        page.wait_for_timeout(400)
        page.screenshot(path=str(OUT / "settings-wide.png"))
        page.click(".dsp-expand")
        page.wait_for_timeout(300)
        page.fill(".dsp-search input", "模型")
        page.wait_for_timeout(250)
        page.screenshot(path=str(OUT / "settings-search.png"))

        if errors:
            print("CONSOLE ERRORS:")
            for line in errors:
                print(" ", line)
        else:
            print("no console errors")
        browser.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
