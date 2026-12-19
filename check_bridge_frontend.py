# -*- coding: utf-8 -*-
"""assets/frontend 前端脚本的 node --check 语法体检（不跑 douyin_lib.py、不动 douyin_data）。

桥脚本里 __DATA__ 等占位符直接喂给 node 会报错，所以先按 build 同款方式把占位符替换成
合成小数据（load_template + render_page），抽出所有 <script> 块拼一个临时 js 再 --check。
编辑 assets/frontend/bridge.js|html|css 后先跑这个，再跑无头行为闸。
用法: venv/Scripts/python.exe check_bridge_frontend.py
"""
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from bridge_frontend import load_template        # noqa: E402
from bridge_security import render_page          # noqa: E402


def row(i):
    return {"aweme_id": str(i), "desc": "d%d" % i, "author": "a", "author_uid": "u",
            "publish": "2026-12-01 10:00", "digg": 1, "dur": 12, "url": "", "cover": "",
            "window": "2026Q4", "q": "2026Q4"}


def main():
    data = {"fav": [row(1), row(2)], "like": [row(3)], "hot": [row(4)], "bin": [row(5)]}
    batches = {k: [{"name": "b", "q": "2026Q4", "part": 1, "parts": 1,
                    "count": len(v), "ids": [d["aweme_id"] for d in v]}] for k, v in data.items()}
    html = render_page(load_template(), data=data, batches=batches,
                       cats={"hot": {"label": "分类", "hint": "", "count": 1, "builtin": True}},
                       protocol="fixture:no-op", build=1, snapshot="check",
                       favicon="", mark="", shell="check0000000")
    blocks = re.findall(r"<script\b[^>]*>(.*?)</script>", html, re.S | re.I)
    if not blocks:
        print("!! 没找到 <script> 块")
        return 1
    with tempfile.NamedTemporaryFile("w", prefix="bridge-fe-", suffix=".js",
                                     dir=str(HERE / "_runs"), encoding="utf-8", delete=False) as f:
        f.write("\n;\n".join(blocks))
        out = f.name
    p = subprocess.run(["node", "--check", out], capture_output=True,
                       text=True, encoding="utf-8", errors="replace", timeout=60)
    print("script 块 %d 个 / 共 %d 字符 -> %s" % (len(blocks), sum(len(b) for b in blocks), out))
    if p.returncode == 0:
        print("OK 语法通过")
        return 0
    print("!! 语法错误：")
    print((p.stderr or p.stdout).strip()[:3000])
    return 2


if __name__ == "__main__":
    sys.exit(main())
