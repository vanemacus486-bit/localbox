# -*- coding: utf-8 -*-
"""抽取 Bridge.html 里所有 <script> 块拼成一个临时 js，供 node --check 做语法体检。

为什么需要：模板里少一个 const 就是整段脚本 ReferenceError，后面的 render() 全不跑，
页面一张卡都没有。本脚本检查生成产物；编辑 assets/frontend 后先重建再检查。
"""
import re
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
HTML = HERE / "douyin_data" / "Bridge.html"
RUNS = HERE / "_runs"


def main():
    src = HTML.read_text(encoding="utf-8", errors="replace")
    blocks = re.findall(r"<script\b[^>]*>(.*?)</script>", src, re.S | re.I)
    if not blocks:
        print("!! 没找到 <script> 块")
        return 1
    code = "\n;\n".join(blocks)
    RUNS.mkdir(parents=True, exist_ok=True)
    # Unique directory per invocation; cleanup touches only this invocation's file.
    with tempfile.TemporaryDirectory(prefix="bridge-js-", dir=RUNS) as work:
        out = Path(work) / "scripts.js"
        out.write_text(code, encoding="utf-8")
        print("script 块 %d 个 / 共 %d 字符 -> %s" % (len(blocks), len(code), out))
        try:
            p = subprocess.run(["node", "--check", str(out)], capture_output=True,
                               text=True, encoding="utf-8", errors="replace", timeout=60)
        except (OSError, subprocess.TimeoutExpired) as exc:
            print("!! node check failed: %s" % exc)
            return 2
    if p.returncode == 0:
        print("OK 语法通过")
        return 0
    print("!! 语法错误：")
    print((p.stderr or p.stdout).strip()[:3000])
    return 2


if __name__ == "__main__":
    sys.exit(main())
