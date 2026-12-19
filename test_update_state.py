# -*- coding: utf-8 -*-
"""Synthetic UI regressions for update/rebuild status residue.

Uses only temporary pages and intercepted account-manager HTTP responses.
No real library, account service, resolver, or network target is touched.
"""
import json
import tempfile
from pathlib import Path

from bridge_progress import _png
from bridge_frontend import load_template
from bridge_security import html_json, render_page
from test_hot_reload import SHELL, batches, payload, rows
from bridge_test_util import launch
from playwright.sync_api import sync_playwright


def build_page(work):
    p0 = payload(7, rows(60), rows(30, start=100))
    p1 = payload(8, rows(61), rows(30, start=100))
    html = render_page(load_template(), data=p0["data"], batches=p0["batches"],
                       cats=p0["cats"], protocol="tiktokbridge:update",
                       build=p0["build"], snapshot=p0["snapshot"],
                       favicon="", mark="", shell=SHELL)
    page = work / "Bridge.html"
    page.write_text(html, encoding="utf-8")
    (work / "Bridge-data.js").write_text(
        "window.__BRIDGE_DATA=" + html_json(p1) + ";\n", encoding="utf-8")
    (work / "stamp.png").write_bytes(_png(108, 100))  # build 8
    return page


def main():
    target = Path(__file__).parent / '_runs'
    target.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='update-state-', dir=target) as directory:
        run_checks(Path(directory))


def run_checks(work):
    page_path = build_page(work)
    results = []

    def check(name, ok, evidence=None):
        results.append(bool(ok))
        print(("PASS " if ok else "FAIL ") + name + " " + json.dumps(evidence, ensure_ascii=False), flush=True)
        assert ok, evidence

    with sync_playwright() as pw:
        browser = launch(pw, headless=True)
        try:
            # 1) Structured progress active -> complete must settle the overlay, clear busy state,
            #    apply the newer hot payload and not keep suppressing/reviving the legacy PNG path.
            phase = {"mode": "active"}
            tried = []
            manager = {"url": "http://127.0.0.1:9022"}
            def route_manager(route):
                request = route.request
                headers = {
                    "Access-Control-Allow-Origin": "null",
                    "Access-Control-Allow-Headers": "X-Bridge-Token",
                    "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
                    "Access-Control-Allow-Private-Network": "true",
                }
                if request.method == "OPTIONS":
                    route.fulfill(status=200, headers=headers, body="")
                    return
                tried.append(request.url)
                if "/progress?" in request.url:
                    if phase["mode"] == "active":
                        body = {"ok": True, "account": "legacy",
                                "task": {"id": "t1", "kind": "sync", "account": "legacy", "state": "running"},
                                "progress": {"state": "running", "stage": "likes", "message": "同步喜欢",
                                             "count": 5, "elapsed_seconds": 3}}
                    else:
                        body = {"ok": True, "account": "legacy",
                                "task": {"id": "t1", "kind": "sync", "account": "legacy", "state": "complete"},
                                # The last file update can lag behind the worker exit.
                                "progress": {"state": "running", "stage": "build", "message": "正在重建",
                                             "count": 0, "elapsed_seconds": 5}}
                else:
                    body = {"ok": True, "notifications": []}
                route.fulfill(status=200, headers={**headers, "Content-Type": "application/json"},
                              body=json.dumps(body, ensure_ascii=False))
            context = browser.new_context(viewport={"width": 1280, "height": 800})
            context.add_init_script(
                "window.BRIDGE_ACCOUNT={id:'legacy',port:9021,managerPort:9022,"
                "managerToken:'synthetic',managed:true};")
            context.route(manager["url"] + "/**", route_manager)
            page = context.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(page_path.as_uri())
            page.wait_for_selector("#grid .card")
            page.wait_for_function(
                "document.getElementById('updbox').classList.contains('on') && "
                "document.getElementById('updlbl').textContent.includes('同步喜欢')", timeout=9000)
            active = page.evaluate("""() => ({
                running: updRunning, box: updBox.classList.contains('on'),
                label: updLbl.textContent, updDisabled: updBtn.disabled,
                fullDisabled: updFullBtn.disabled})""")
            check("structured sync progress shows overlay and busy state",
                  active["running"] and active["box"] and active["updDisabled"] and active["fullDisabled"]
                  and "5" in active["label"], active)
            phase["mode"] = "complete"
            page.evaluate("() => { lastAct = 0; }")
            page.wait_for_function("dataBuild === 8 && DATA.fav.length === 61", timeout=15000)
            settled = page.evaluate("""() => ({
                running: updRunning, box: updBox.classList.contains('on'),
                pending: pendingBuild, dataBuild: dataBuild,
                pill: !!document.querySelector('.fresh-pill.on'),
                updDisabled: updBtn.disabled})""")
            check("completion clears busy/pending/overlay and hot-swaps once",
                  not settled["running"] and not settled["box"] and settled["pending"] == 0
                  and settled["dataBuild"] == 8 and not settled["pill"] and not settled["updDisabled"], settled)
            page.wait_for_timeout(7000)
            later = page.evaluate("""() => ({running: updRunning, box: updBox.classList.contains('on'),
                dataBuild: dataBuild})""")
            check("terminal structured status is not re-shown on later polls",
                  not later["running"] and not later["box"] and later["dataBuild"] == 8, later)
            check("no page errors in managed status scenario", errors == [], errors)
            context.close()

            # 2) Manual rebuild also shows progress (task-only, empty structured progress) and settles.
            rebuild = {"mode": "active"}
            def route_rebuild(route):
                request = route.request
                headers = {
                    "Access-Control-Allow-Origin": "null",
                    "Access-Control-Allow-Headers": "X-Bridge-Token",
                    "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
                    "Access-Control-Allow-Private-Network": "true",
                }
                if request.method == "OPTIONS":
                    route.fulfill(status=200, headers=headers, body="")
                    return
                if "/progress?" in request.url:
                    state = "running" if rebuild["mode"] == "active" else "complete"
                    body = {"ok": True, "account": "legacy",
                            "task": {"id": "r1", "kind": "rebuild", "account": "legacy", "state": state},
                            "progress": {}}
                else:
                    body = {"ok": True, "notifications": []}
                route.fulfill(status=200, headers={**headers, "Content-Type": "application/json"},
                              body=json.dumps(body, ensure_ascii=False))
            context = browser.new_context(viewport={"width": 1280, "height": 800})
            context.add_init_script(
                "window.BRIDGE_ACCOUNT={id:'legacy',port:9021,managerPort:9022,"
                "managerToken:'synthetic',managed:true};")
            context.route(manager["url"] + "/**", route_rebuild)
            page = context.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(page_path.as_uri())
            page.wait_for_selector("#grid .card")
            page.wait_for_function(
                "document.getElementById('updbox').classList.contains('on') && "
                "document.getElementById('updlbl').textContent.includes('正在生成本地库')", timeout=9000)
            showing = page.evaluate("() => ({running: updRunning, label: updLbl.textContent})")
            check("manual rebuild running state uses task-only progress", showing["running"] and "正在生成本地库" in showing["label"], showing)
            rebuild["mode"] = "complete"
            page.evaluate("() => { lastAct = 0; }")
            page.wait_for_function("dataBuild === 8 && !updRunning && !updBox.classList.contains('on')", timeout=15000)
            done = page.evaluate("() => ({running: updRunning, box: updBox.classList.contains('on'), dataBuild: dataBuild})")
            check("manual rebuild completion clears overlay and hot-swaps", not done["running"] and not done["box"] and done["dataBuild"] == 8, done)
            check("no page errors in manual rebuild scenario", errors == [], errors)
            context.close()

            # 3) Legacy PNG error stage is terminal: settle once, do not keep updRunning stuck.
            context = browser.new_context(viewport={"width": 1280, "height": 800})
            page = context.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(page_path.as_uri())
            page.wait_for_selector("#grid .card")
            page.wait_for_timeout(150)
            result = page.evaluate("""async () => {
                const NativeImage = Image;
                let width = 100, height = 350, loads = 0; // stage 5 (error)
                window.Image = class {
                    constructor(){ this.naturalWidth = width; this.naturalHeight = height; }
                    set src(v){ loads++; setTimeout(() => this.onload && this.onload(), 0); }
                };
                updRunning = false; updStage = 0; started = 0; updErrorShown = false;
                lookProgress();
                await new Promise(r => setTimeout(r, 30));
                const first = {running: updRunning, shown: updErrorShown,
                    box: updBox.classList.contains('on'), label: updLbl.textContent,
                    bad: updLbl.classList.contains('bad')};
                lookProgress();
                await new Promise(r => setTimeout(r, 30));
                const second = {running: updRunning, shown: updErrorShown,
                    box: updBox.classList.contains('on'), label: updLbl.textContent};
                width = 100; height = 100; // stage 0 clears the terminal marker
                lookProgress();
                await new Promise(r => setTimeout(r, 30));
                const cleared = {shown: updErrorShown, running: updRunning};
                window.Image = NativeImage;
                return {first, second, cleared, loads};
            }""")
            check("legacy error stage settles once without leaving running stuck",
                  (not result["first"]["running"]) and result["first"]["shown"]
                  and result["first"]["box"] and result["first"]["bad"]
                  and "更新出错" in result["first"]["label"]
                  and (not result["second"]["running"]) and result["second"]["label"] == result["first"]["label"]
                  and (not result["cleared"]["shown"]), result)
            check("no page errors in legacy stage scenario", errors == [], errors)
            context.close()
        finally:
            browser.close()
    print("OK update state regressions (%d checks)" % len(results))


if __name__ == "__main__":
    main()
