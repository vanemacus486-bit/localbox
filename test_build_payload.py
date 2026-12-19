# -*- coding: utf-8 -*-
"""构建侧自检：在沙箱 BRIDGE_HOME 里真跑一次 douyin_lib.main()，验 Bridge-data.js。

不动真实 douyin_data：bridge_paths 支持 BRIDGE_HOME，数据目录跟着搬。
"""
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
PY = str(HERE / "venv" / "Scripts" / "python.exe")


def rows(n):
    return [{"aweme_id": str(1000 + i), "seq": i, "desc": "标题%d" % i,
             "author": "作者%d" % i, "author_uid": "uid%d" % i,
             "publish": "2026-11-0%d 10:00" % (1 + i % 9), "digg": i,
             "duration_ms": 15000, "media_kind": "video", "url": "",
             "cover": "", "collect_window": "2026-11-01 ~ 2026-11-09",
             "like_window": "2026-11-01 ~ 2026-11-09"} for i in range(n)]


def env_for(home):
    env = dict(os.environ, BRIDGE_HOME=str(home))
    env.pop("BRIDGE_ACCOUNT_ID", None)
    return env


def main():
    home = Path(tempfile.mkdtemp(prefix="buildcheck-", dir=str(HERE / "_runs")))
    data = home / "douyin_data"
    data.mkdir(parents=True)
    (data / "favorites.json").write_text(json.dumps(rows(12), ensure_ascii=False), encoding="utf-8")
    (data / "likes.json").write_text(json.dumps(rows(7), ensure_ascii=False), encoding="utf-8")

    env = env_for(home)
    p = subprocess.run([PY, "-B", str(HERE / "douyin_lib.py"), "--no-covers"],
                       cwd=str(HERE), env=env, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=600)
    if p.returncode != 0:
        raise SystemExit("douyin_lib.py 失败：\n%s\n%s" % (p.stdout[-2000:], p.stderr[-2000:]))

    data_js = data / "Bridge-data.js"
    html = data / "Bridge.html"
    problems = []
    if not data_js.exists():
        raise SystemExit("!! 没有生成 Bridge-data.js")
    if not html.exists():
        raise SystemExit("!! 没有生成 Bridge.html")

    src = data_js.read_text(encoding="utf-8")
    prefix = "window.__BRIDGE_DATA="
    if not src.startswith(prefix):
        problems.append("Bridge-data.js 不是预期的赋值形式")
    payload = json.loads(src[len(prefix):].strip().rstrip(";"))
    for key in ("build", "shell", "snapshot", "data", "batches", "cats"):
        if key not in payload:
            problems.append("载荷缺字段 %s" % key)
    if len(payload["data"]["fav"]) != 12 or len(payload["data"]["like"]) != 7:
        problems.append("载荷条数不对：%r" % {k: len(v) for k, v in payload["data"].items()})
    if not re.fullmatch(r"[0-9a-f]{12}", payload.get("shell") or ""):
        problems.append("shell 不像 12 位哈希：%r" % payload.get("shell"))
    # 用户自建数据（最近播放 / 收藏夹）只住 localStorage，绝不出现在构建载荷里
    for forbidden in ("recent", "clips"):
        if forbidden in payload["data"] or forbidden in payload["batches"]:
            problems.append("载荷里出现用户自建数据 %s" % forbidden)

    page = html.read_text(encoding="utf-8")
    if payload["shell"] not in page:
        problems.append("页面里没有注入同一个 shell 值")
    if not re.search(r"const BUILD = %d;" % payload["build"], page):
        problems.append("页面的 BUILD 跟载荷的 build 不一致")
    if "<script" in src.lower():
        problems.append("Bridge-data.js 里出现了 <script")

    # 增量跳过：指纹没变 + 载荷在 → maybe_skip 必须为真；删掉载荷就必须重建
    # （--no-covers 本身会绕过跳过逻辑，所以直接调 maybe_skip，不靠再跑一次）
    probe = "\n".join([
        "import json, sys",
        "sys.path.insert(0, %r)" % str(HERE),
        "import douyin_lib as L",
        "print(json.dumps({'skip': L.maybe_skip(), 'has': L.DATA_JS.exists()}))",
    ])

    def ask():
        r = subprocess.run([PY, "-B", "-c", probe], cwd=str(HERE), env=env,
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=300)
        if r.returncode != 0:
            raise SystemExit("maybe_skip 探测失败：%s" % r.stderr[-1500:])
        return json.loads(r.stdout.strip().splitlines()[-1])

    first = ask()
    data_js.unlink()
    second = ask()
    data_js.write_text(src, encoding="utf-8")
    if not first["skip"]:
        problems.append("载荷齐备时没走增量跳过：%r" % first)
    if second["skip"]:
        problems.append("Bridge-data.js 不在还跳过重建：%r" % second)

    print("构建实测：build=%s shell=%s 收藏 %d / 喜欢 %d，增量跳过 %s / 缺载荷不跳过 %s"
          % (payload["build"], payload["shell"], len(payload["data"]["fav"]),
             len(payload["data"]["like"]), first["skip"], not second["skip"]))
    if problems:
        print("!! 失败：" + "；".join(problems))
        return 2
    print("OK 构建：Bridge-data.js 与页面同壳同 build，增量跳过条件正确")
    return 0


if __name__ == "__main__":
    sys.exit(main())
