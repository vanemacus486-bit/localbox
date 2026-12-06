"""分块滚动版喜欢列表爬虫：每轮从顶滚一段安全区 + 实时裁 DOM 绕开 358 屏崩溃点 + 存 checkpoint，风控就停、下轮续。

为什么是这套（都是实测结论，见 skill douyin-collection-organizer「挖老数据」两条 + 2026-10-08 两条新探针）：
  * 喜欢接口 a_bogus 覆盖参数，服务端重放改 max_cursor → Sign Invalid；
  * 页面内手动 fetch / XHR 垫层改 cursor → 都返回 830KB HTML 拦截壳（SDK 没钩 fetch/XHR）；
  * deep 注入（带 max_cursor 的 goto）→ 页面 0 请求，列表只能从顶往下自然滚。
所以「跳转到 300 屏」做不到，只能**从头滚 + 每轮实时裁 DOM**（v2 贴底部版，之前没验完，这次一起验），
滚够一段就存 checkpoint（最老一条 max_cursor=毫秒时间戳），被风控就干净停下、下轮从顶再滚、裁到 checkpoint 深度就停。

用法:
  venv\\Scripts\\python.exe douyin_like_chunk.py              # 一轮：默认滚 40 屏，裁 DOM，存 checkpoint
  venv\\Scripts\\python.exe douyin_like_chunk.py --scrolls 50
  venv\\Scripts\\python.exe douyin_like_chunk.py --prune-keep 90
  venv\\Scripts\\python.exe douyin_like_chunk.py --dry       # 只读 checkpoint 报状态，不动浏览器

checkpoint: douyin_data/likes_checkpoint.json
"""
import argparse
import json
import time
from pathlib import Path

from douyin_session import DouyinSession, LIKE_URL
from douyin_recon import SCROLL_JS
from douyin_like import _ms, _fmt, _aweme

HERE = Path(__file__).parent
DATA = HERE / "douyin_data"
CP = DATA / "likes_checkpoint.json"
MARK = "aweme/v1/web/aweme/favorite"

# 裁 DOM v2：贴到「距底部 120px」而不是减被删高度（v1 减高度会被拉回顶、站点到底加载被打乱）。
PRUNE_NEAR_BOTTOM = r"""
(keep) => {
  const ok = /(auto|scroll)/;
  let el = null, best = 0;
  for (const e of document.querySelectorAll('div,main,section,ul')) {
    const s = getComputedStyle(e);
    if (!ok.test(s.overflowY)) continue;
    if (e.scrollHeight <= e.clientHeight + 100) continue;
    if (e.clientHeight < 200) continue;
    const a = e.clientHeight * e.scrollHeight;
    if (a > best) { best = a; el = e; }
  }
  if (!el) return {pruned: 0, why: 'no_scroll', nodes: document.querySelectorAll('*').length};
  let items = null, maxKids = 0;
  for (const e of el.querySelectorAll('div,ul,section')) {
    const n = e.children.length;
    if (n > maxKids) { maxKids = n; items = e; }
  }
  if (!items) return {pruned: 0, why: 'no_items', nodes: document.querySelectorAll('*').length};
  let pruned = 0;
  while (items.children.length > keep) {
    const first = items.firstElementChild;
    if (!first) break;
    items.removeChild(first);
    pruned++;
    if (pruned > 800) break;
  }
  el.scrollTop = Math.max(0, el.scrollHeight - el.clientHeight - 120);
  return {pruned: pruned, kids: items.children.length,
          scrollH: Math.round(el.scrollHeight), top: Math.round(el.scrollTop),
          nodes: document.querySelectorAll('*').length};
}
"""

# 步进：正常向下推进 1.5*视口；已触底时先退 400px 制造一次「进入底部」的交叉，再探回，
# 让站点懒加载哨兵（IntersectionObserver）重新 fire、吐出下一页。
# 这是「裁剪后仍能继续往下推」的关键：只裁不退的话，哨兵一直停在视口里，IO 不会再触发，
# 于是「触底」被误判成到底、卡住（run 2 就是卡在这）。
STEP_JS = """
() => {
  const ok = /(auto|scroll)/;
  let el=null,best=0;
  for (const e of document.querySelectorAll('div,main,section,ul')){
    const s=getComputedStyle(e);
    if(!ok.test(s.overflowY))continue;
    if(e.scrollHeight<=e.clientHeight+100)continue;
    if(e.clientHeight<200)continue;
    const a=e.clientHeight*e.scrollHeight;
    if(a>best){best=a;el=e;}
  }
  const advance = () => {
    if(!el){ window.scrollBy(0, Math.max(600, window.innerHeight*1.5)); return; }
    el.scrollTop = Math.min(el.scrollHeight, el.scrollTop + Math.max(600, el.clientHeight*1.5));
  };
  const atBottom = el ? (el.scrollTop + el.clientHeight >= el.scrollHeight - 50)
                     : (window.scrollY + window.innerHeight >= document.documentElement.scrollHeight - 50);
  if (atBottom) {
    if (el) el.scrollTop = Math.max(0, el.scrollTop - 400);
    else    window.scrollTo(0, Math.max(0, window.scrollY - 400));
    setTimeout(advance, 280);
  } else {
    advance();
  }
  if (el) return {kind:'container', top:Math.round(el.scrollTop), h:Math.round(el.scrollHeight), ch:el.clientHeight};
  return {kind:'window', top:Math.round(window.scrollY), h:document.documentElement.scrollHeight, ch:window.innerHeight};
}
"""

PRUNE_EVERY = 6      # 滚 N 屏裁一次 DOM（保 ~90 节点，让 41 万像素高不堆上去）


def load_checkpoint():
    """返回最深（最老）的 max_cursor（毫秒）。没有就 None。"""
    if not CP.exists():
        return None
    try:
        return _ms(json.loads(CP.read_text(encoding="utf-8")).get("cursor_ms"))
    except Exception:
        return None


def save_checkpoint(cursor_ms, pages, stop_reason):
    DATA.mkdir(exist_ok=True)
    CP.write_text(json.dumps({
        "cursor_ms": cursor_ms,
        "ts": _fmt(cursor_ms),
        "pages": pages,
        "stop_reason": stop_reason,
        "saved_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }, ensure_ascii=False, indent=1), encoding="utf-8")


def crawl(new_pages=40, prune_keep=90, quiet=False):
    """开一次浏览器，从头滚、持续裁 DOM，把前沿（checkpoint）往前推 new_pages 页。

    风控/卡死就停（checkpoint 已存好，下轮续）。返回 (run_dir, 本轮新推页数, 停止原因)。
    """
    run_dir = HERE / "douyin_recon" / ("like_chunk_" + time.strftime("%Y%m%d-%H%M%S"))
    run_dir.mkdir(parents=True, exist_ok=True)
    cp_ms = load_checkpoint()
    print(">>> 当前 checkpoint（最深）:", _fmt(cp_ms) if cp_ms else "(无，从 0 开始推)")

    pending, idx, deepest, new_beyond = [], 0, None, 0
    stall, last_sig, dead = 0, None, 0
    end_hit = False            # 某页响应 has_more=0 → 列表真到底（比「DOM 触底」可靠）

    def log(*a):
        if not quiet:
            print(*a, flush=True)

    def on_response(resp):
        if MARK in resp.url:
            pending.append(resp)

    def flush():
        """把 pending 的 favorite 响应落盘，更新最老游标 + 超 checkpoint 的新页数。"""
        nonlocal idx, deepest, new_beyond, end_hit
        seen_cursors = set()
        while pending:
            resp = pending.pop(0)
            try:
                if "json" not in resp.headers.get("content-type", ""):
                    continue
                body = resp.text()
                if len(body) < 60:
                    continue
                obj = json.loads(body)
            except Exception:
                continue
            lst = obj.get("aweme_list") or []
            cur = _ms(obj.get("max_cursor"))
            if cur is None or (cur, len(lst)) in seen_cursors:
                continue
            seen_cursors.add((cur, len(lst)))
            idx += 1
            (run_dir / ("s{:04d}_aweme_v1_web_aweme_favorite_{:04d}.json".format(idx, idx))).write_text(
                body, encoding="utf-8")
            if deepest is None or cur < deepest:
                deepest = cur
            if not obj.get("has_more"):
                end_hit = True
            # 「超 checkpoint 的新页」= 比已知前沿还老（或没有 checkpoint）
            if cp_ms is None or cur < cp_ms:
                new_beyond += 1
                log("     新推 页 {:3}: {:2} 条 喜欢时间 {:16} has_more={}".format(
                    idx, len(lst), _fmt(cur), obj.get("has_more")))

    with DouyinSession(headless=False) as s:
        s.assert_logged_in("开始前检查")
        s.page.on("response", on_response)
        log(">>> 打开喜欢页（Edge 窗口弹出，别关；每轮要从顶重滚到 checkpoint 再往前推）…")
        s.page.goto(LIKE_URL, wait_until="domcontentloaded")
        time.sleep(7)
        flush()
        s.page.set_default_timeout(45000)

        scrolls_done = 0
        stop_reason = ""
        risk_holding = False   # 风控守候中（浏览器保持开着，等验证被解决）
        while new_beyond < new_pages:
            try:
                info = s.page.evaluate(STEP_JS)
            except Exception as e:
                dead += 1
                log("  !! 滚屏求值失败（{}）：{}".format(type(e).__name__, str(e)[:60]))
                if dead >= 3:
                    stop_reason = "页面不再响应（evaluate 连续失败）"
                    break
                time.sleep(2)
                continue
            dead = 0
            scrolls_done += 1
            time.sleep(1.2)
            before_pages = idx
            flush()
            got_new_page = idx > before_pages

            if scrolls_done % PRUNE_EVERY == 0:
                try:
                    pr = s.page.evaluate(PRUNE_NEAR_BOTTOM, prune_keep)
                except Exception:
                    pr = {}
                if pr.get("pruned"):
                    log("  滚 {:4} 累计新推 {:3} · 裁 {} 节点 剩 {} · 节点总数 {:5} · 高 {:5}".format(
                        scrolls_done, new_beyond, pr.get("pruned"), pr.get("kids"),
                        pr.get("nodes", 0), pr.get("scrollH", 0)))

            sig = "{}/{}".format(info.get("top", 0), info.get("h", 0))
            stall = stall + 1 if sig == last_sig else 0
            last_sig = sig
            if got_new_page:
                risk_holding = False   # 有新页 = 风控过了，恢复正常节奏

            if not got_new_page and stall >= 12:
                # 连续 12 屏无新页：大概率风控（滑块/扫码）。**不关浏览器**，原地守候：
                # 验证被解决（人手动过 / 我过）后站点会自己吐出下一页，检测到即自动恢复。
                if not risk_holding:
                    log("\n!! 连续 {} 屏无新页，疑似风控 —— 浏览器窗口保持打开，进入守候".format(stall))
                    log("   · 滑块/拼图：谁拖过去都行（我可以用电脑操控直接拖）")
                    log("   · 需要扫 App：请拿手机扫，脚本会一直等并自动恢复")
                    risk_holding = True
                    stall = 0
                wait_round = 0
                while risk_holding and wait_round < 80:      # 最长等 ~20 分钟
                    time.sleep(15)
                    wait_round += 1
                    before_pages = idx
                    flush()
                    if idx > before_pages:
                        risk_holding = False
                        log(">>> 风控解除（等 {} 秒），恢复滚动".format(wait_round * 15))
                        # 刚过风控，节奏放慢一点，降低被二次拦截的概率
                        time.sleep(10)
                        break
                if risk_holding:
                    stop_reason = "风控守候 20 分钟未解除 —— 先存 checkpoint，稍后重跑续"
                    break

            if end_hit:
                # has_more=0 是站点亲口说的「没有更早的了」—— 真到底（DOM 触底不算数）
                stop_reason = "列表到底（某页 has_more=0）"
                break

    flush()
    # checkpoint 只进不退：越往老推 cursor 越小，绝不能拿更浅的前沿覆盖更深的旧值
    # （run 2 的 bug：假触底停在 465 页，把 516 页的 2025-09-15 覆盖回了 2025-10-16）
    if deepest is not None:
        prev = load_checkpoint()
        if prev is None or deepest < prev:
            save_checkpoint(deepest, idx, stop_reason)
        else:
            log("!! 本轮最深 {} 比 checkpoint {} 还浅 —— 拒绝回退，checkpoint 不动".format(
                _fmt(deepest), _fmt(prev)))
            stop_reason = (stop_reason + "（未推进，checkpoint 保持 {}）").format(_fmt(prev))
    log(">>> 本轮滚 {} 屏 · 抓到 {} 页 · 新推 {} 页 · 最老喜欢时间 {} · 停止: {}".format(
        scrolls_done, idx, new_beyond, _fmt(deepest) if deepest else "?", stop_reason or "正常"))
    log(">>> checkpoint -> {}  原始分页 -> {}".format(CP, run_dir))
    return run_dir, new_beyond, stop_reason


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--new", type=int, default=40,
                   help="本轮把前沿往前推多少页（默认 40 ≈ 720 条）")
    ap.add_argument("--prune-keep", type=int, default=90,
                   help="裁 DOM 后保留的条目节点数（默认 90，越小越省渲染）")
    ap.add_argument("--dry", action="store_true", help="只读 checkpoint 报状态，不动浏览器")
    args = ap.parse_args()

    cp = load_checkpoint()
    lib = DATA / "likes.json"
    lib_n = 0
    if lib.exists():
        try:
            lib_n = len(json.loads(lib.read_text(encoding="utf-8")))
        except Exception:
            pass
    print("=== 喜欢全量状态 ===")
    print("  本地库 likes.json:", lib_n, "条")
    print("  checkpoint 最深:", _fmt(cp) if cp else "(无)", "({} 页已推过)".format(
        json.loads(CP.read_text(encoding='utf-8')).get("pages", 0) if CP.exists() else 0))
    if args.dry:
        return 0
    print("  本轮目标：把前沿往前推 {} 页".format(args.new))
    run_dir, pushed, reason = crawl(new_pages=args.new, prune_keep=args.prune_keep)
    print(">>> 完成。风控了就把这条停下的时间点记着，过会儿再跑一次即可续。")
    return 0


if __name__ == "__main__":
    import sys
    sys.exit(main())
