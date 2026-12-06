"""抖音收藏页侦察脚本 —— 只读，不改你账号里任何东西。

做法：不解析 DOM，而是钩住页面自己发出的接口请求，把响应原文落盘。
这和当初抓 X 的经验一致：站点自己的请求比 DOM 扫描快一个数量级，字段也齐全。

要回答的三个问题（决定整个整理方案）：
  1. 收藏/喜欢各有多少条（规模）
  2. 每条记录有哪些字段 —— 重点：有没有「收藏时间」
  3. 收藏夹（文件夹）列表长什么样

踩过的两个坑（别退回去）：
  * 抖音网页版的列表在**内部滚动容器**里滚，不是 document.body。只对 body 发 wheel
    时 scrollHeight 恒等于视口高度（900），看着像"页面不再增长"，其实一条都没加载。
    所以滚动必须先找到真正的 overflow 容器。
  * 一个页面会顺带请求一堆无关接口（表情包列表一次就 371 条），按"最大数组"挑目标必错。
    只有含 aweme_id / aweme_info 的数组才是视频条目。

用法：
  venv\\Scripts\\python.exe douyin_recon.py collect        # 收藏，默认滚 25 屏
  venv\\Scripts\\python.exe douyin_recon.py like           # 喜欢
  venv\\Scripts\\python.exe douyin_recon.py collect 80     # 自定义屏数
"""
import json
import re
import sys
import time
from pathlib import Path

from douyin_session import DouyinSession, FAVORITE_URL, LIKE_URL

HERE = Path(__file__).parent
OUT = HERE / "douyin_recon"

KEEP_HINTS = ("/aweme/v1/", "collect", "favorite")
DROP_HINTS = ("/emoji/", "/config", "/settings", "/abtest", "/location", "/webcast", "/im/")

# 找真正的滚动容器并往下推，返回位置/高度，用来判断是不是真在滚
SCROLL_JS = """
() => {
  const ok = /(auto|scroll)/;
  const cands = [];
  for (const e of document.querySelectorAll('div,main,section,ul')) {
    const s = getComputedStyle(e);
    if (!ok.test(s.overflowY)) continue;
    if (e.scrollHeight <= e.clientHeight + 100) continue;
    if (e.clientHeight < 200) continue;
    cands.push(e);
  }
  if (cands.length) {
    cands.sort((a, b) => (b.clientHeight * b.scrollHeight) - (a.clientHeight * a.scrollHeight));
    const el = cands[0];
    const before = el.scrollTop;
    el.scrollTop = before + Math.max(600, el.clientHeight * 1.6);
    return {kind: 'container', n: cands.length, before: before, top: el.scrollTop,
            h: el.scrollHeight, ch: el.clientHeight, cls: String(el.className).slice(0, 40)};
  }
  const before = window.scrollY;
  window.scrollTo(0, before + 2000);
  return {kind: 'window', before: before, top: window.scrollY,
          h: document.documentElement.scrollHeight, ch: window.innerHeight, cls: ''};
}
"""

PAGE_STATE_JS = """
() => {
  const t = document.body ? document.body.innerText : '';
  return {
    url: location.href,
    title: document.title,
    docH: document.documentElement.scrollHeight,
    links: document.querySelectorAll('a[href*="/video/"]').length,
    hasLoginWall: /扫码登录|验证码登录|登录后查看/.test(t),
    tail: t.slice(-160)
  };
}
"""


def _interesting(url):
    if not any(h in url for h in KEEP_HINTS):
        return False
    if any(h in url for h in DROP_HINTS):
        return False
    return "douyin.com" in url


def _slug(url):
    path = re.sub(r"^https?://[^/]+", "", url).split("?")[0]
    return re.sub(r"[^A-Za-z0-9]+", "_", path).strip("_") or "root"


def _aweme_items(obj):
    """只认含 aweme_id / aweme_info 的字典 —— 这才是视频条目。"""
    out = []

    def walk(o):
        if isinstance(o, dict):
            if "aweme_id" in o or isinstance(o.get("aweme_info"), dict):
                out.append(o)
                return
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    walk(obj)
    return out


def _timeish_keys(item):
    """一条记录里所有像时间/日期的字段 —— 整个按年分桶方案的关键。"""
    hits = {}

    def scan(d, prefix=""):
        for k, v in d.items():
            name = prefix + k
            if not isinstance(v, (dict, list)) and re.search(r"(create|collect|favorite|gmt|time|date)", k, re.I):
                hits[name] = v
            if isinstance(v, dict):
                scan(v, name + ".")

    scan(item)
    return hits


def _folders(obj):
    """收藏夹/合集条目：带名字 + 计数的字典。"""
    found = []

    def walk(o):
        if isinstance(o, dict):
            has_name = any(k in o for k in ("collects_name", "collect_name", "mix_name"))
            has_count = any("count" in k.lower() for k in o)
            if has_name and has_count and len(o) <= 12:
                found.append({k: o[k] for k in list(o)[:8]})
                return
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    walk(obj)
    return found


def run(tab="collect", scrolls=25):
    OUT.mkdir(exist_ok=True)
    url = FAVORITE_URL if tab == "collect" else LIKE_URL
    run_dir = OUT / f"{tab}_{time.strftime('%Y%m%d-%H%M%S')}"
    run_dir.mkdir(parents=True, exist_ok=True)

    pending = []
    seen_urls = {}

    with DouyinSession(headless=False) as s:
        s.assert_logged_in("开始前检查")

        def on_response(resp):
            try:
                if _interesting(resp.url):
                    pending.append(resp)
            except Exception:
                pass

        s.page.on("response", on_response)
        s.page.goto(url, wait_until="domcontentloaded")
        time.sleep(7)

        def flush(tag):
            saved, here = 0, 0
            while pending:
                resp = pending.pop(0)
                key = _slug(resp.url)
                idx = seen_urls.get(key, 0) + 1
                seen_urls[key] = idx
                try:
                    if "json" not in resp.headers.get("content-type", ""):
                        continue
                    body = resp.text()
                    if len(body) < 60:
                        continue
                    (run_dir / f"{tag}_{key}_{idx:03d}.json").write_text(body, encoding="utf-8")
                    saved += 1
                    here += len(_aweme_items(json.loads(body)))
                except Exception as e:
                    print(f"  [warn] 读不到响应 {resp.url[:70]}: {type(e).__name__}")
            return saved, here

        saved0, items0 = flush("init")
        st = s.page.evaluate(PAGE_STATE_JS)
        print(f">>> 初始: 落盘 {saved0} 个响应, 其中视频条目 {items0}")
        print(f">>> 页面: {st['title'][:36]!r} | /video/ 链接 {st['links']} | docH {st['docH']} | 登录墙 {st['hasLoginWall']}")
        print(f">>> 页面尾部文字: {st['tail']!r}")
        if items0 == 0 and st["links"] == 0:
            print(">>> !! 收藏列表没渲染出来，继续滚几次看能否触发加载")

        total = items0
        stall, last_sig = 0, None
        for i in range(scrolls):
            info = s.page.evaluate(SCROLL_JS)
            time.sleep(1.5)
            saved, here = flush(f"s{i:02d}")
            total += here
            sig = f"{info['top']}/{info['h']}"
            stall = stall + 1 if sig == last_sig else 0
            last_sig = sig
            if i % 3 == 0 or here or stall:
                print(f"  {i+1}/{scrolls} 滚[{info['kind']} {info['top']}/{info['h']}] "
                      f"+{saved}响应 +{here}条 (累计 {total}) 停滞{stall}")
            if stall >= 8 and info["top"] + info["ch"] >= info["h"] - 50:
                print("  >>> 到底了，结束滚动")
                break
        flush("tail")

    # ---- 汇总 ----
    files = sorted(run_dir.glob("*.json"))
    per_file, items = {}, []
    for f in files:
        try:
            obj = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        got = _aweme_items(obj)
        if got:
            per_file[f.name] = len(got)
            items.extend(got)

    print(f"\n=== 原始文件 {len(files)} 个 -> {run_dir} ===")
    if per_file:
        print("含视频条目的接口:")
        for name, n in sorted(per_file.items()):
            print(f"   {name:58} {n:5} 条")
    else:
        print("!! 没有任何响应含视频条目 —— 列表没加载出来")

    if items:
        it = items[0]
        inner = it.get("aweme_info") if isinstance(it.get("aweme_info"), dict) else it
        print(f"\n=== 条目第一层字段（{len(it)} 个键）===")
        for k in list(it)[:36]:
            print(f"   {k:26} {type(it[k]).__name__:6} {str(it[k])[:60]}")
        if inner is not it:
            print(f"\n=== aweme_info 内字段（{len(inner)} 个键）===")
            for k in list(inner)[:36]:
                print(f"   {k:26} {type(inner[k]).__name__:6} {str(inner[k])[:60]}")
        tk = _timeish_keys(it) or _timeish_keys(inner)
        print("\n>>> 时间相关字段:")
        if tk:
            for k, v in tk.items():
                print(f"   {k:34} = {v}")
        else:
            print("   （无）")
        has_collect_time = any(re.search(r"collect.*(time|date)|(time|date).*collect", k, re.I) for k in tk)
        print(f">>> 有没有专门的「收藏时间」字段: {'有' if has_collect_time else '没有'}")

    folders, seen_f = [], set()
    for f in files:
        try:
            folders += _folders(json.loads(f.read_text(encoding="utf-8")))
        except Exception:
            continue
    for c in folders:
        key = json.dumps(c, ensure_ascii=False, sort_keys=True)
        if key in seen_f:
            continue
        seen_f.add(key)
        print("   收藏夹:", key[:140])
    if seen_f:
        print(f"\n=== 收藏夹/合集候选 {len(seen_f)} 个（见上）===")

    ids = {str(x.get("aweme_id") or x.get("awemeId") or "") for x in items}
    ids.discard("")
    print(f"\n>>> 本次抓到去重视频数: {len(ids)}（原始条目 {len(items)}）")


if __name__ == "__main__":
    tab = sys.argv[1] if len(sys.argv) > 1 else "collect"
    scrolls = int(sys.argv[2]) if len(sys.argv) > 2 else 25
    run(tab, scrolls)
