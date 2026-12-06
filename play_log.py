"""播放性能日志（JSONL，供以后优化用）。

为什么单独一个模块：`play_resolve.log` 只记「解析成功/失败」，但优化真正需要知道的是
**视频能不能播、多久才播起来、有没有卡**。这些只能在页面端观测，所以这里定义一个
极简的打点协议，页面 `sendBeacon`/`fetch` 一条 JSON，服务端追加一行 JSONL。

设计取舍：
* **不阻塞播放**：打点走 `keepalive` 的 fire-and-forget，失败一律吞掉（页面不因日志报错）。
* **不写进主日志**：JSONL 一行一个事件，`jq` / pandas 可直接吃，不用正则解析。
* **自动轮转**：超过 MAX_BYTES 就把当前文件改成 `.1`，只留一份历史，不会无限长。
* **字段固定**：新增字段只加不改，旧日志仍可解析。

事件类型（`ev`）：
  open      打开一条（拿到直链那一刻）
  ready     真正出画面（`loadeddata`；判 0 宽高 = 不是视频）
  first_play 首次 `playing`（这是用户感知的「起播时间」）
  stall      `waiting`/`stalled` 卡顿开始
  recover    卡顿后恢复播放（配合 stall 算停顿时长）
  fail       播放失败（`error` 事件 / 直链 4xx）
  mode      走的是直链还是 iframe 兜底（`direct` / `iframe`）
  close      离开这一条（用来算看完多少）

用法（服务端）：
    from play_log import plog
    plog("open", id=aid, gear="normal_1080_0", h=1080, kind="video", resolve_ms=660)

用法（页面）：POST /log  { "ev": "...", ... }
"""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

HERE = Path(__file__).parent
from bridge_paths import DATA
LOG = DATA / "play_log.jsonl"
MAX_BYTES = 8 * 1024 * 1024      # 8 MB 后轮转一份

# 写锁：服务端是 ThreadingHTTPServer，每个请求一个线程。
# 不加锁时两个线程的 write() 会交错，实测出现过半行粘连（"...\": 1.6}"），整行 JSON 就废了。
_LOCK = threading.Lock()

# 允许页面上报的字段白名单。多余字段丢弃 —— 免得把整条 desc 之类塞进来把日志撑爆。
_ALLOWED = {
    "ev", "id", "t", "gear", "h", "kind", "n",
    "resolve_ms", "ready_ms", "play_ms", "stall_ms", "mode", "err", "src",
    "pos", "dur", "buf", "worker", "ver", "h265", "rs", "stuck_ms",
}


def _rotate_if_needed() -> None:
    try:
        if LOG.exists() and LOG.stat().st_size > MAX_BYTES:
            bak = LOG.with_suffix(".jsonl.1")
            try:
                if bak.exists():
                    bak.unlink()
                LOG.rename(bak)
            except Exception:
                # 重命名失败（被占用）就退而求其次：截断
                try:
                    LOG.write_text("", encoding="utf-8")
                except Exception:
                    pass
    except Exception:
        pass


def _clean(fields: dict) -> dict:
    out = {}
    for k, v in fields.items():
        if k not in _ALLOWED:
            continue
        if isinstance(v, str):
            out[k] = v[:120]
        elif isinstance(v, (int, float, bool)) or v is None:
            out[k] = v
    return out


def plog(ev: str, **fields) -> None:
    """追加一行 JSONL。任何异常都吞掉 —— 日志绝不能影响播放。

    整行一次性写入（一次 write 调用 + 立即 flush），并在锁内完成，
    保证并发时不会出现半行粘连。
    """
    try:
        rec = {"ts": round(time.time(), 3), "ev": ev}
        rec.update(_clean(fields))
        line = json.dumps(rec, ensure_ascii=False) + "\n"
        with _LOCK:
            LOG.parent.mkdir(parents=True, exist_ok=True)
            _rotate_if_needed()
            with LOG.open("a", encoding="utf-8") as f:
                f.write(line)
                f.flush()
    except Exception:
        pass


def summarize(path: Path | None = None) -> str:
    """把 JSONL 汇总成人看的报告。`python play_log.py` 可直接跑。"""
    p = Path(path or LOG)
    if not p.exists():
        return "还没有播放日志（%s）" % p
    rows = []
    for line in p.read_text("utf-8", "replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except Exception:
            continue
    if not rows:
        return "日志为空"

    by_ev: dict[str, list] = {}
    for r in rows:
        by_ev.setdefault(r.get("ev") or "?", []).append(r)

    def stat(key, arr):
        vals = sorted(r[key] for r in arr if isinstance(r.get(key), (int, float)))
        if not vals:
            return "n/a"
        med = vals[len(vals) // 2]
        return "n=%d  min=%.0f  median=%.0f  p90=%.0f  max=%.0f" % (
            len(vals), vals[0], med, vals[int(len(vals) * 0.9) - 1] if len(vals) > 1 else vals[0], vals[-1])

    out = ["播放日志汇总：%s" % p, "  总事件 %d 条" % len(rows), ""]
    out.append("  事件分布：" + "  ".join("%s=%d" % (k, len(v)) for k, v in sorted(by_ev.items(), key=lambda kv: -len(kv[1]))))
    out.append("")
    out.append("  解析耗时 resolve_ms : " + stat("resolve_ms", by_ev.get("open", [])))
    out.append("  出画面 ready_ms     : " + stat("ready_ms", by_ev.get("ready", [])))
    out.append("  起播   play_ms      : " + stat("play_ms", by_ev.get("first_play", [])))
    if by_ev.get("recover"):
        out.append("  卡顿   stall_ms     : " + stat("stall_ms", by_ev["recover"]))
    if by_ev.get("mode"):
        modes: dict[str, int] = {}
        for r in by_ev["mode"]:
            m = str(r.get("mode") or "?")
            modes[m] = modes.get(m, 0) + 1
        total = sum(modes.values())
        out.append("")
        out.append("  播放方式：" + "  ".join("%s=%d(%.0f%%)" % (k, v, 100 * v / total) for k, v in modes.items()))
    if by_ev.get("fail"):
        out.append("")
        out.append("  失败 %d 条，最近 5 条：" % len(by_ev["fail"]))
        for r in by_ev["fail"][-5:]:
            out.append("    %s  id=%s  err=%s" % (
                time.strftime("%m-%d %H:%M", time.localtime(r.get("ts") or 0)),
                r.get("id", "?"), str(r.get("err"))[:60]))
    gears: dict[str, int] = {}
    for r in by_ev.get("open", []):
        g = str(r.get("gear") or "?")
        gears[g] = gears.get(g, 0) + 1
    if gears:
        out.append("")
        out.append("  档位分布：" + "  ".join("%s=%d" % (k, v) for k, v in sorted(gears.items(), key=lambda kv: -kv[1])[:8]))

    # ---- 漏斗：这是最能一眼看出问题的一组数 ----
    # open 拿到直链 → ready 真出画面 → first_play 用户看到在动。
    # 三者差距大，就说明有东西在中间被静默丢掉了（H.265 就是这样漏的）。
    n_open = len(by_ev.get("open", []))
    n_ready = len(by_ev.get("ready", []))
    n_play = len(by_ev.get("first_play", []))
    if n_open:
        out.append("")
        out.append("  == 播放漏斗 ==")
        out.append("    open 拿到直链 : %-5d 100%%" % n_open)
        out.append("    ready 出画面  : %-5d %.0f%%   ← 低于 90%% 就要查（编码/解码问题）"
                   % (n_ready, 100.0 * n_ready / n_open))
        out.append("    first_play 起播: %-5d %.0f%%" % (n_play, 100.0 * n_play / n_open))

        # 拿到了直链却没出画面的，把它们的档位列出来 —— H.265 一眼可见
        ready_ids = {r.get("id") for r in by_ev.get("ready", [])}
        play_ids = {r.get("id") for r in by_ev.get("first_play", [])}
        missing = [r for r in by_ev["open"]
                   if r.get("id") not in ready_ids and r.get("id") not in play_ids]
        if missing:
            per_gear: dict[str, int] = {}
            h265_n = 0
            for r in missing:
                per_gear[str(r.get("gear") or "?")] = per_gear.get(str(r.get("gear") or "?"), 0) + 1
                if r.get("h265"):
                    h265_n += 1
            out.append("")
            out.append("    拿到直链但没出画面 %d 条：" % len(missing))
            if h265_n:
                out.append("      其中 **H.265** %d 条 <-- 编码问题，Zen/Firefox 解不了" % h265_n)
            out.append("      档位：" + "  ".join("%s=%d" % (k, v)
                       for k, v in sorted(per_gear.items(), key=lambda kv: -kv[1])[:6]))

    # 编码占比（新日志才有 h265 字段）
    opens_known = [r for r in by_ev.get("open", []) if "h265" in r]
    if opens_known:
        n265 = sum(1 for r in opens_known if r.get("h265"))
        out.append("")
        out.append("  编码：H.264=%d  H.265=%d（%.0f%% 是 H.265）"
                   % (len(opens_known) - n265, n265, 100.0 * n265 / len(opens_known)))
        if n265:
            out.append("         H.265 在 Firefox 系（含 Zen）里大概率黑屏 —— 解析端应优先 H.264")

    return "\n".join(out)


if __name__ == "__main__":
    print(summarize())
