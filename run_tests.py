# -*- coding: utf-8 -*-
"""一键跑验收：一条命令给出「哪些绿、哪些红、为什么红」的矩阵（2026-10-31）。

为什么需要：仓库里躺着 20 多个 test_*.py，散着跑要记「哪个要先起解析服务、
哪个要桌面会话、哪个其实早就跑不动了」。之前用 run_suite.ps1，但它对退出码、
超时、日志编码都不可靠（PowerShell 重定向会把 python 的退出码吃掉，实测同一个
全绿的脚本 exit code 读出 1）。这里用 Python 自己做进程管理。

设计要点：
  * 注册表里显式写「要不要解析服务」「超时多少」，不猜。
  * 需要解析服务时先探 /ping，没起就拉起来（pythonw 隐藏窗口），跑完不管它
    —— 服务自己空闲 60 分钟退出，杀掉反而会让用户正在看的视频断掉。
  * 每个测试的输出落到 _runs/<name>.out，报告只摘第一行失败原因。
  * 退出码 = 有红则 1，全绿 0；`--with-legacy` 才跑需要桌面会话的老脚本。

用法：
  venv\\Scripts\\python.exe run_tests.py                # 跑能跑的那批
  venv\\Scripts\\python.exe run_tests.py --with-legacy  # 连 headless=False 的老脚本一起
  venv\\Scripts\\python.exe run_tests.py --only test_ui_polish.py
"""
import argparse
import json
import math
import os
import shlex
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
PY = str(HERE / "venv" / "Scripts" / "python.exe")
PYW = str(HERE / "venv" / "Scripts" / "pythonw.exe")
RUNS = HERE / "_runs"
RESOLVER = "http://127.0.0.1:9021"

# (脚本, 需要解析服务, 超时秒)
TESTS = [
    ("check_bridge_js.py", False, 180),
    ("test_hot_reload.py", False, 300),
    ("test_update_state.py", False, 120),
    ("test_build_payload.py", False, 300),
    ("check_bridge_render.py", True, 240),
    ("test_rot_remember.py", False, 300),
    ("test_settings_panel.py", False, 300),
    ("test_column_layout.py", False, 90),
    ("test_author_mode.py", False, 300),
    ("test_category_state.py", False, 90),
    ("test_category_rules.py", False, 120),
    ("test_exclude_concurrency.py", False, 60),
    ("test_resolver_lifecycle.py", False, 60),
    ("test_security_offline.py", False, 90),
    ("test_cover_optimize.py", False, 120),
    ("test_comments.py", False, 60),
    ("test_comments_backend.py", False, 60),
    ("test_accounts.py", False, 90),
    ("test_startup_cache.py", False, 90),
    ("test_account_review.py", False, 90),
    ("test_account_login.py", False, 90),
    ("test_account_feedback.py", False, 90),
    ("test_incremental_sync.py", False, 90),
    ("test_sync_history.py", False, 120),
    ("test_account_outcomes.py", False, 90),
    ("test_fav_template_grab.py", False, 90),
    ("test_search_playback.py", False, 60),
    ("test_duration_filter.py", False, 120),
    ("test_roam_history.py", False, 60),
    ("test_navigation_context.py", False, 90),
    ("test_preload_lifecycle.py", False, 60),
    ("test_preload_plan.py", False, 60),
    ("test_playback_races.py", False, 90),
    ("test_playback_speed.py", False, 90),
    ("test_media_release.py", False, 60),
    ("test_recovery_races.py", False, 90),
    ("test_search_navigation_work.py", False, 60),
    ("test_frontend_template.py", False, 180),
    ("test_frontend_optimizations.py", False, 180),
    ("test_video_reuse.py", False, 90),
    ("diagnostics_ui_interactions_offline.py", False, 90),
    ("test_ui_polish.py", True, 600),
    ("test_roam.py", True, 600),
    ("test_long_session.py", True, 600),
]

# 早期脚本：headless=False，要真实桌面会话，且多数依赖解析服务。
# 留着是因为它们是当时结论的凭证，不适合当日常闸门。
LEGACY = [
    "test_bad_skip.py", "test_bad_skip2.py", "test_bad_skip3.py",
    "test_close_direct.py", "test_cold_start.py",
    "test_cross_batch.py", "test_cross_batch2.py",
    "test_direct_play.py", "test_full_button.py",
    "test_fullscreen.py", "test_fullscreen_advance.py",
    "test_play_layer4.py", "test_seq_end.py",
    "test_seq_loop.py", "test_seq_loop2.py", "test_seq_loop3.py",
]

# Optional concurrent-build registrations: absent scripts are visible skips, not failures.
OPTIONAL_TESTS = [
    ("test_browser_identity.py", False, 90),
    ("test_account_patches.py", False, 90),
    ("test_accounts_ui.py", False, 180),
    ("test_comments_ui.py", False, 90),
    ("test_following.py", False, 90),
    ("test_playback_keyboard.py", False, 90),
    ("test_player_seek.py", False, 120),
    ("test_player_marks.py", False, 120),
    ("test_player_frame.py", False, 120),
    ("test_sidebar.py", False, 90),
    ("test_arrow_nav.py", False, 90),
    ("test_timeline.py", False, 90),
    ("test_recent_played.py", False, 90),
    ("test_clips.py", False, 90),
    ("test_personal.py", False, 120),
    ("test_personal_frontend.py", False, 180),
    ("test_library_reliability.py", False, 60),
    ("test_library_search.py", False, 150),
    ("test_library_author.py", False, 120),
    ("test_library_classify.py", False, 150),
    ("test_library_organize.py", False, 120),
    ("test_install_windows.py", False, 300),
    ("test_library_api.py", False, 120),
    ("test_library_index.py", False, 120),
    ("test_library_ledger.py", False, 120),
    ("test_maintenance.py", False, 120),
    ("test_maintenance_integration.py", False, 120),
    ("test_playback_tools.py", False, 120),
    ("test_project_hygiene.py", False, 60),
    ("test_iteration_integration.py", False, 240),
]
DESKTOP_TESTS = [
    ("desktop/test_desktop.py", False, 150), ("desktop/test_lifecycle.py", False, 120),
    ("desktop/test_caption.py", False, 120), ("desktop/test_startup.py", False, 150),
    ("desktop/test_startup_parallel.py", False, 150),
    ("test_accounts_ui.py --desktop", False, 180),
    ("test_comments_ui.py --desktop", False, 90),
    ("test_iteration_integration.py --native", False, 240),
]
OPTIONAL_DESKTOP_TESTS = {name for name, _, _ in DESKTOP_TESTS[2:]}
# Quick is deliberately explicit: offline alone does not mean short or browser-free.
QUICK_NAMES = {
    "check_bridge_js.py", "test_exclude_concurrency.py", "test_resolver_lifecycle.py",
    "test_accounts.py", "test_account_review.py", "test_account_login.py",
    "test_browser_identity.py", "test_account_feedback.py", "test_incremental_sync.py",
    "test_account_outcomes.py", "test_account_patches.py", "test_fav_template_grab.py",
    "test_library_api.py", "test_library_index.py", "test_library_ledger.py", "test_maintenance.py",
    "test_playback_tools.py", "test_project_hygiene.py", "test_comments.py", "test_comments_backend.py",
}
SUITE_BUDGETS = {"quick": 300, "desktop": 900, "slow": 3600, "all": 5400}


def select_tests(tier=None, desktop=False, with_legacy=False, offline=False, only=None):
    tests = list(TESTS) + list(OPTIONAL_TESTS)
    if tier == "quick":
        tests = [t for t in tests if t[0] in QUICK_NAMES]
    elif tier == "slow":
        tests = [t for t in tests if t[0] not in QUICK_NAMES]
    elif tier == "desktop":
        tests = []
    if desktop or tier in {"desktop", "all"}:
        tests += DESKTOP_TESTS
    if with_legacy:
        tests += [(n, True, 300) for n in LEGACY]
    if offline:
        tests = [t for t in tests if not t[1]]
    if only:
        normalized = only.replace("\\", "/").removeprefix("./")
        tests = [t for t in tests if t[0] == normalized]
        if not tests:
            raise ValueError("没有这个测试（或不在所选档位）：%s" % only)
    return tests


def budget_warnings(rows, baseline, suite_secs, suite_budget):
    warnings = []
    if suite_secs > suite_budget:
        warnings.append("suite %.2fs exceeds budget %.2fs" % (suite_secs, suite_budget))
    old = {r['name']: r for r in baseline.get('rows', []) if r.get('ok')}
    for row in rows:
        previous = old.get(row['name'], {})
        seconds = previous.get('secs')
        if row.get('ok') and isinstance(seconds, (int, float)) and seconds > 0:
            if row['secs'] > max(seconds * 1.5, seconds + 1.0):
                warnings.append('%s %.2fs vs baseline %.2fs' % (row['name'], row['secs'], seconds))
    return warnings


def resolver_up(timeout=2.0):
    try:
        with urllib.request.urlopen(RESOLVER + "/ping", timeout=timeout) as r:
            return json.load(r).get("ok") is True
    except Exception:
        return False


def ensure_resolver(max_wait=25):
    """服务没起就拉起来；返回 (是否可用, 是否由本次启动)。跑完不杀。"""
    deadline = time.monotonic() + max_wait
    if resolver_up(min(2.0, max_wait)):
        return True, False
    if not Path(PYW).exists():
        return False, False
    if time.monotonic() >= deadline:
        return False, False
    try:
        subprocess.Popen([PYW, '-B', str(HERE / "play_resolve.py")], cwd=str(HERE),
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except OSError:
        return False, False
    while time.monotonic() < deadline:
        if resolver_up(max(0.001, min(1.0, deadline - time.monotonic()))):
            return True, True
        time.sleep(max(0, min(0.6, deadline - time.monotonic())))
    return False, True


def first_reason(text):
    """从输出里摘第一行能说明问题的东西。"""
    marks = ("  FAIL ", "FAIL ", "Traceback (most recent call last)",
             "Error:", "TimeoutError", "AssertionError")
    for line in text.splitlines():
        s = line.strip()
        if not s:
            continue
        if s.startswith(marks):
            return s[:220]
    for line in reversed(text.splitlines()):
        if line.strip():
            return line.strip()[:220]
    return "(无输出)"


def run_one(name, timeout):
    arguments = shlex.split(name)
    script = HERE / arguments[0]
    if not script.exists():
        return {"name": name, "ok": False, "code": None, "secs": 0.0,
                "reason": "脚本不存在"}
    RUNS.mkdir(exist_ok=True)
    out = RUNS / (name + ".out")
    out.parent.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
    t0 = time.time()
    try:
        p = subprocess.run([PY, '-B', str(script), *arguments[1:]], cwd=str(HERE), env=env,
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=timeout)
        code, body = p.returncode, (p.stdout or "") + (p.stderr or "")
    except subprocess.TimeoutExpired as e:
        code = "timeout"
        body = ((e.stdout or b"").decode("utf-8", "replace") if isinstance(e.stdout, bytes)
                else (e.stdout or "")) + "\n[TIMEOUT] %.3gs" % timeout
    except OSError as exc:
        code, body = 'launch-error', str(exc)
    secs = round(time.time() - t0, 3)
    out.write_text(body, encoding="utf-8")
    return {"name": name, "ok": code == 0, "code": code, "secs": secs,
            "reason": "" if code == 0 else first_reason(body)}


def main(argv=None):
    ap = argparse.ArgumentParser(description="Tiered acceptance runner; list is read-only.")
    ap.add_argument("--tier", choices=tuple(SUITE_BUDGETS), default=None)
    ap.add_argument("--list", action="store_true", help="list selection without launching or writing")
    ap.add_argument("--only", default=None, help="exact registered command; retain tier/filter intersection")
    ap.add_argument("--with-legacy", action="store_true")
    ap.add_argument("--no-resolver", action="store_true")
    ap.add_argument("--offline", action="store_true")
    ap.add_argument("--desktop", action="store_true", help="append native desktop checks")
    ap.add_argument("--suite-budget", type=float, help="overall wall-clock cap in seconds")
    ap.add_argument("--baseline", type=Path, help="saved report used only for timing warnings")
    ap.add_argument("--save-baseline", type=Path, help="explicitly save this complete successful run")
    ap.add_argument("--report", type=Path, default=HERE / "test_report.json")
    a = ap.parse_args(argv)
    if a.suite_budget is not None and (not math.isfinite(a.suite_budget) or a.suite_budget <= 0):
        ap.error("--suite-budget must be finite and positive")
    try:
        tests = select_tests(a.tier, a.desktop, a.with_legacy, a.offline, a.only)
    except ValueError as exc:
        print(exc)
        return 2
    budget = a.suite_budget if a.suite_budget is not None else SUITE_BUDGETS[a.tier or 'all']
    optional = {t[0] for t in OPTIONAL_TESTS} | OPTIONAL_DESKTOP_TESTS
    if a.list:
        for name, needs, timeout in tests:
            missing = name in optional and not (HERE / shlex.split(name)[0]).is_file()
            print('%s | resolver=%s | timeout=%ss%s' % (
                name, needs, timeout, ' | SKIP missing optional' if missing else ''))
        print('Selected %d; suite budget %.1fs' % (len(tests), budget))
        return 0
    for baseline_path in (a.baseline, a.save_baseline):
        if baseline_path and baseline_path.resolve() == a.report.resolve():
            ap.error('baseline and report paths must differ')
    baseline = {}
    if a.baseline:
        try:
            baseline = json.loads(a.baseline.read_text(encoding='utf-8'))
            if not isinstance(baseline, dict) or not isinstance(baseline.get('rows', []), list):
                raise ValueError('expected a runner report with rows')
            for row in baseline.get('rows', []):
                if not isinstance(row, dict) or not isinstance(row.get('name'), str):
                    raise ValueError('invalid baseline row name')
                seconds = row.get('secs', 0)
                if not isinstance(seconds, (int, float)) or not math.isfinite(seconds) or seconds < 0:
                    raise ValueError('invalid baseline row time')
        except (OSError, ValueError) as exc:
            ap.error('cannot read baseline: %s' % exc)
    suite_start = time.monotonic()
    need = any(t[1] for t in tests)
    up, started = (False, False)
    if need:
        if a.no_resolver:
            up = resolver_up(min(2.0, budget))
        else:
            up, started = ensure_resolver(min(25.0, budget))
        print("解析服务：%s%s" % ("在" if up else "不可用",
                                 "（本次拉起）" if started and up else ""))
        if not up:
            print("  依赖它的测试会红 —— 先手动跑：venv\\Scripts\\pythonw.exe play_resolve.py --serve")

    print("\n%-26s %-6s %7s  %s" % ("脚本", "结果", "耗时", "失败原因"))
    print("-" * 96)
    rows = []
    for name, needs, timeout in tests:
        if name in optional and not (HERE / shlex.split(name)[0]).is_file():
            rows.append({"name": name, "ok": True, "code": "missing-optional", "secs": 0.0,
                         "skipped": True, "reason": "SKIP missing concurrent-build optional script"})
            print(name + " SKIP missing optional")
            continue
        remaining = budget - (time.monotonic() - suite_start)
        if remaining <= 0:
            rows.append({"name": name, "ok": False, "code": "suite-budget", "secs": 0.0,
                         "reason": "suite time budget exhausted"})
            continue
        if needs and not up:
            rows.append({"name": name, "ok": False, "code": "skip", "secs": 0.0,
                         "reason": "跳过：解析服务不可用"})
            print("%-26s %-6s %7s  %s" % (name, "SKIP", "-", "解析服务不可用"))
            continue
        r = run_one(name, min(timeout, remaining))
        r["timeout_budget"] = timeout
        rows.append(r)
        print("%-26s %-6s %6.1fs  %s" % (name, "绿" if r["ok"] else "红", r["secs"], r["reason"]))

    suite_secs = round(time.monotonic() - suite_start, 3)
    warnings = budget_warnings(rows, baseline, suite_secs, budget)
    bad = [r for r in rows if not r["ok"]]
    report = {"tier": a.tier or "default", "suite_secs": suite_secs,
              "suite_budget": budget, "warnings": warnings,
              "optional_skipped": [r['name'] for r in rows if r.get('skipped')],
              "resolver_up": up, "resolver_started": started,
              "when": time.strftime("%Y-%m-%d %H:%M:%S"),
              "rows": rows, "failed": [r["name"] for r in bad],
              "legacy_skipped": [] if a.with_legacy else LEGACY}
    a.report.parent.mkdir(parents=True, exist_ok=True)
    a.report.write_text(
        json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")

    print("-" * 96)
    print("报告 -> %s；逐份输出 -> _runs/" % a.report)
    for warning in warnings:
        print('WARN ' + warning)
    if a.save_baseline:
        if bad or any(r.get('skipped') for r in rows) or suite_secs > budget:
            print('WARN baseline not saved: run failed, incomplete, or over budget')
        else:
            a.save_baseline.parent.mkdir(parents=True, exist_ok=True)
            a.save_baseline.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding='utf-8')
    if bad:
        print("红：%d 个 -> %s" % (len(bad), ", ".join(r["name"] for r in bad)))
        return 1
    print("通过：%d 个脚本；可选缺失跳过：%d" % (sum(not r.get("skipped") for r in rows), sum(bool(r.get("skipped")) for r in rows)))
    return 0


if __name__ == "__main__":
    sys.exit(main())

