"""抖音收藏夹批量执行器：按年份把收藏移进对应夹子 + 生成待删清单。

用户规矩（别改）：
  * 建夹必须私密（抖音默认「设置为公开」是开着的，必须关掉）
  * 写操作严格限速、可中断、可续跑
  * **取消收藏（取消点赞）一律不做** —— 只生成清单给用户手动点

实测接口（参数全在 query，无 body；a_bogus 由页面生成但经实测读接口不强制校验）：
  列夹  GET  /aweme/v1/web/collects/list/          -> collects_list[{collects_id, collects_name, total_number}]
  建夹  POST /aweme/v1/web/collects/maintain/?action=1&collects_name=<名>&secret=1
  移入  POST /aweme/v1/web/collects/video/move/?to_collects_id=<id>&item_ids=<aid[,aid]>&collects_name=<名>

踩过的坑：
  * 夹子的条数字段叫 **total_number**（不是 aweme_count），验证移入要用它
  * 打开夹子页面读 collects/video/list 经常读不到（响应会被丢弃/时序错开），
    所以"移入是否成功"以 collects/list 的 total_number 为准 + move 响应的 status_code
  * UI 多选弹窗里的复选框是 React 受控组件：evaluate 里 el.click() 不生效，
    必须用 Playwright 真实鼠标点击

用法:
  douyin_apply.py read                          # 只读：现有夹子 + 各自条数
  douyin_apply.py ensure 2023 2024 2025 2026    # 建缺失的年份夹（私密）
  douyin_apply.py move <夹名> <aid> [aid...]     # 单批移入（探针/手工补）
  douyin_apply.py apply [--limit N] [--delay 6] [--batch 10] [--dry]   # 批量执行
  douyin_apply.py apply decisions.json          # 只移「留」的（读 review 网页导出的 decisions.json）
  douyin_apply.py cutlist [decisions.json]      # 生成待删清单（你手动去抖音取消收藏）
"""
import json
import sys
import time
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit

HERE = Path(__file__).parent
DATA = HERE / "douyin_data"
STATE = DATA / "moved.json"
LOGF = DATA / "apply.log"
MOVE_PATH = "/aweme/v1/web/collects/video/move/"
HTTP = None          # HttpBase 实例，命令入口里创建（读接口走它，写接口走 UI）


# ---------- 基础 ----------

def log(msg):
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(line)
    DATA.mkdir(exist_ok=True)
    with LOGF.open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")


def load_favorites():
    return [json.loads(l) for l in (DATA / "favorites.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]


def load_state():
    if STATE.exists():
        return json.loads(STATE.read_text(encoding="utf-8"))
    return {}


def save_state(st):
    STATE.write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8")


def read_folders():
    """一个浏览器会话，读回 {夹名: {id, total}}。"""
    from douyin_session import DouyinSession, FAVORITE_URL
    from douyin_write import Watch, open_folder_tab
    with DouyinSession(headless=False) as s:
        s.assert_logged_in("读收藏夹")
        w = Watch(s.page)
        s.page.goto(FAVORITE_URL, wait_until="domcontentloaded")
        time.sleep(8)
        open_folder_tab(s, w)
        _, obj = w.read("/collects/list", timeout=40)
        out = {}
        for c in (obj or {}).get("collects_list") or []:
            out[c.get("collects_name")] = {"id": c.get("collects_id"), "total": c.get("total_number")}
        return out


def ensure_folders(names):
    """建缺失的夹子（走 UI，强制私密）。"""
    from douyin_session import DouyinSession, FAVORITE_URL
    from douyin_write import Watch, open_folder_tab, make_folder
    have = read_folders()
    missing = [n for n in names if n not in have]
    if not missing:
        log(f"夹子齐了: {list(have)}")
        return have
    log(f"缺 {missing}，开始建（私密）")
    with DouyinSession(headless=False) as s:
        s.assert_logged_in("建夹")
        w = Watch(s.page)
        s.page.goto(FAVORITE_URL, wait_until="domcontentloaded")
        time.sleep(8)
        open_folder_tab(s, w)
        for n in missing:
            make_folder(s, w, n)
            time.sleep(2)
    return read_folders()


# ---------- 移入 ----------

class HttpBase:
    """从真浏览器取一条带签名的请求当底座，之后纯 HTTP 调用。"""

    def __init__(self):
        from douyin_scrapling_test import capture
        cap = capture()
        parts = urlsplit(cap["url"])
        self.params = dict(parse_qsl(parts.query, keep_blank_values=True))
        self.params.pop("cursor", None)
        h = dict(cap["headers"])
        h["cookie"] = cap["cookie"]
        for k in ("content-length", "host"):
            h.pop(k, None)
        self.headers = h
        self.origin = parts.scheme + "://" + parts.netloc

    def folders(self, timeout=30):
        """HTTP 读收藏夹列表（读接口不校验 a_bogus，实测可用）-> {名: {id,total}}。"""
        from curl_cffi import requests as creq
        q = dict(self.params)
        q.update({"cursor": "0", "count": "20"})
        url = self.origin + "/aweme/v1/web/collects/list/?" + urlencode(q)
        r = creq.get(url, headers=self.headers, impersonate="chrome", timeout=timeout)
        try:
            obj = json.loads(r.text)
        except Exception:
            return {}
        return {c.get("collects_name"): {"id": c.get("collects_id"), "total": c.get("total_number")}
                for c in (obj.get("collects_list") or [])}

    def folder_items(self, folder_id, page=50, limit=2000):
        """HTTP 翻页读某夹内的视频 id（读接口，实测可用）。"""
        from curl_cffi import requests as creq
        out, cursor, seen = [], "0", set()
        while len(out) < limit:
            q = dict(self.params)
            q.update({"collects_id": str(folder_id), "cursor": str(cursor), "count": str(page)})
            url = self.origin + "/aweme/v1/web/collects/video/list/?" + urlencode(q)
            try:
                r = creq.get(url, headers=self.headers, impersonate="chrome", timeout=40)
                obj = json.loads(r.text)
            except Exception:
                break
            lst = obj.get("aweme_list") or []
            for it in lst:
                inner = it.get("aweme_info") if isinstance(it.get("aweme_info"), dict) else it
                aid = str(inner.get("aweme_id") or "")
                if aid:
                    out.append(aid)
            if not obj.get("has_more") or not lst:
                break
            nxt = str(obj.get("cursor") or "")
            if not nxt or nxt in seen or nxt == str(cursor):
                break
            seen.add(nxt)
            cursor = nxt
        return out

    def move(self, folder_id, folder_name, aids):
        from curl_cffi import requests as creq
        q = dict(self.params)
        q.update({"to_collects_id": str(folder_id),
                  "item_ids": ",".join(str(a) for a in aids),
                  "collects_name": folder_name})
        url = self.origin + MOVE_PATH + "?" + urlencode(q)
        r = creq.post(url, headers=self.headers, impersonate="chrome", timeout=40)
        try:
            return r.status_code, json.loads(r.text)
        except Exception:
            return r.status_code, {"raw": r.text[:300]}


def cmd_move(folder, aids):
    folders = read_folders()
    if folder not in folders:
        log(f"!! 没有夹 {folder}；现有 {list(folders)}")
        return 1
    fid = folders[folder]["id"]
    before = folders[folder]["total"]
    log(f"夹 {folder}(id={fid}) 现有 {before} 条；准备移入 {len(aids)} 条")
    base = HttpBase()
    log("HTTP 底座就绪（浏览器抓的签名请求 + cookie）")
    code, resp = base.move(fid, folder, aids)
    log(f"move -> HTTP {code} | {json.dumps(resp, ensure_ascii=False)[:200]}")
    after = read_folders().get(folder, {}).get("total")
    log(f"核对：{folder} 条数 {before} -> {after}（{'成功' if after and after > before else '没变，需排查'}）")
    return 0 if (after and after > before) else 2


def cmd_apply(args):
    dry = "--dry" in args
    limit = int(args[args.index("--limit") + 1]) if "--limit" in args else None
    delay = float(args[args.index("--delay") + 1]) if "--delay" in args else 6.0
    batch = int(args[args.index("--batch") + 1]) if "--batch" in args else 10

    rows = load_favorites()
    decisions = None
    for a in args:
        if a.endswith(".json") and Path(a).exists():
            decisions = json.loads(Path(a).read_text(encoding="utf-8")).get("decisions", {})
            log(f"读入 decisions: 留={sum(1 for v in decisions.values() if v=='keep')} "
                f"删={sum(1 for v in decisions.values() if v=='cut')}")
    st = load_state()
    folders = read_folders()
    log(f"现有夹: {json.dumps({k: v['total'] for k, v in folders.items()}, ensure_ascii=False)}")

    plan = {}
    for r in rows:
        if decisions is not None and decisions.get(r["aweme_id"]) != "keep":
            continue
        if st.get(r["aweme_id"]) == str(r["collect_year"]):
            continue                      # 已经移过了（续跑）
        plan.setdefault(str(r["collect_year"]), []).append(r["aweme_id"])

    total = sum(len(v) for v in plan.values())
    log(f"待移入 {total} 条：" + ", ".join(f"{y}年 {len(v)}条" for y, v in sorted(plan.items())))
    missing = [y for y in plan if y not in folders]
    if missing:
        if dry:
            log(f"[dry] 缺夹 {missing}，实际执行时会先建（私密）")
        else:
            ensure_folders(sorted(plan))
            folders = read_folders()

    if dry:
        log("[dry-run] 不写任何东西。上面就是计划。")
        return 0

    base = HttpBase()
    log(f"HTTP 底座就绪；batch={batch} delay={delay}s")
    done = 0
    for year in sorted(plan):
        aids = plan[year]
        fid = folders.get(year, {}).get("id")
        if not fid:
            log(f"!! {year} 没夹，跳过")
            continue
        for i in range(0, len(aids), batch):
            chunk = aids[i:i + batch]
            try:
                code, resp = base.move(fid, year, chunk)
            except KeyboardInterrupt:
                save_state(st)
                log(f"用户中断，已保存进度（已移 {done} 条）")
                return 130
            ok = isinstance(resp, dict) and resp.get("status_code") == 0
            log(f"{year} 第 {i // batch + 1} 批 {len(chunk)} 条 -> HTTP {code} status_code="
                f"{resp.get('status_code') if isinstance(resp, dict) else '?'} "
                f"{'' if ok else json.dumps(resp, ensure_ascii=False)[:160]}")
            if ok:
                for a in chunk:
                    st[a] = year
                done += len(chunk)
                save_state(st)
            else:
                log("   !! 这批没成功，继续下一批（失败的会在下次续跑时重试）")
            time.sleep(delay)
    log(f"完成：本次移入 {done} 条；累计已移 {len(st)} 条")
    after = read_folders()
    log("夹子条数核对: " + json.dumps({k: v["total"] for k, v in after.items()}, ensure_ascii=False))
    return 0


def ui_scroll_picker(s):
    """用真实滚轮事件滚弹窗列表。

    踩过的坑：用 JS 改 scrollTop 不触发抖音的懒加载 —— 列表停在首批 70 张就"到底"了，
    深层的（比如 2023 年那批 seq 575+）永远加载不出来。必须发真实 wheel 事件。
    """
    box = s.page.evaluate("""() => {
      const vis = e => !!(e.offsetParent || e.getClientRects().length);
      const a = [...document.querySelectorAll('a[href*="/video/"]')].filter(vis)[0];
      if (!a) return null;
      let el = a;
      while (el && el !== document.body) {
        const st = getComputedStyle(el);
        if (/(auto|scroll)/.test(st.overflowY) && el.scrollHeight > el.clientHeight + 40) {
          const r = el.getBoundingClientRect();
          return {x: r.x + r.width / 2, y: r.y + r.height / 2, w: Math.round(r.width), h: Math.round(r.height),
                  top: el.scrollTop, h_all: el.scrollHeight};
        }
        el = el.parentElement;
      }
      return null;
    }""")
    if not box:
        return None
    s.page.mouse.move(box["x"], box["y"])
    for _ in range(3):
        s.page.mouse.wheel(0, 900)
        time.sleep(0.5)
    return box


def ui_visible_ids(s):
    return s.page.evaluate("""() => {
      const vis = e => !!(e.offsetParent || e.getClientRects().length);
      return [...document.querySelectorAll('a[href*="/video/"]')].filter(vis)
        .map(a => ((a.getAttribute('href') || '').match(/video\\/(\\d+)/) || [])[1])
        .filter(Boolean);
    }""")


def ui_counter(s):
    return s.page.evaluate("""() => {
      const vis = e => !!(e.offsetParent || e.getClientRects().length);
      const el = [...document.querySelectorAll('div,span')].filter(vis)
        .find(e => /添加视频[（(]\\d+[)）]/.test((e.innerText || '').trim()));
      if (!el) return null;
      const m = (el.innerText || '').match(/[（(](\\d+)[)）]/);
      return m ? parseInt(m[1], 10) : null;
    }""")


def ui_click_checkbox(s, aid):
    """真实鼠标点击某张卡片的复选框（React 受控组件，evaluate 里的 .click() 无效）。"""
    h = s.page.evaluate_handle("""(aid) => {
      const vis = e => !!(e.offsetParent || e.getClientRects().length);
      const a = [...document.querySelectorAll(`a[href*="${aid}"]`)].filter(vis)[0];
      if (!a) return null;
      let el = a;
      for (let i = 0; i < 8 && el.parentElement; i++) {
        el = el.parentElement;
        const cbs = el.querySelectorAll('input[type="checkbox"]');
        if (cbs.length === 1) return cbs[0];
        if (cbs.length > 1) return null;
      }
      return null;
    }""", str(aid))
    el = h.as_element()
    if el is None:
        return False
    try:
        box = el.bounding_box()
        if box and box["width"] > 2 and box["height"] > 2:
            s.page.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
            return True
        el.click(force=True, timeout=3000)
        return True
    except Exception:
        return False


def ui_move(s, w, folder, targets, chunk=40, delay=6.0, scroll_limit=400):
    """走界面把 targets 一批批勾选并移入。返回已移条数。

    为什么不用 HTTP：写接口会校验 a_bogus（实测 status_code=5 参数不合法），
    而 a_bogus 是页面 JS 运行时算的 —— 所以只能让页面自己发。
    """
    from douyin_write import open_folder_tab, open_folder, CLICK_BY_TEXT, ADD_VIDEO_BTN
    remaining = [str(a) for a in targets]
    moved = 0
    last_total = 0
    if HTTP:
        try:
            last_total = HTTP.folders().get(folder, {}).get("total") or 0
        except Exception:
            last_total = 0
    log(f"   {folder} 起始条数 {last_total}")
    while remaining:
        take = set(remaining[:chunk])
        open_folder_tab(s, w)
        open_folder(s, w, folder)
        s.page.evaluate(CLICK_BY_TEXT, ADD_VIDEO_BTN)
        time.sleep(5)
        if ui_counter(s) is None:
            log("!! 没打开「添加视频」弹窗，退出")
            return moved

        picked, seen_ids, scrolled, stall = set(), set(), 0, 0
        while len(picked) < len(take) and scrolled < scroll_limit:
            visible = ui_visible_ids(s)
            seen_ids.update(visible)
            todo = [i for i in visible if i in take and i not in picked]
            for aid in todo:
                before = ui_counter(s)
                if not ui_click_checkbox(s, aid):
                    continue
                time.sleep(0.6)
                after = ui_counter(s)
                if after is not None and before is not None and after > before:
                    picked.add(aid)
                else:
                    log(f"   勾选 {aid} 没生效（计数 {before}->{after}）")
            if len(picked) >= len(take):
                break
            if not ui_scroll_picker(s):
                log("   找不到弹窗滚动容器，停止滚动")
                break
            scrolled += 1
            time.sleep(1.0)
            fresh = set(ui_visible_ids(s)) - seen_ids
            if fresh:
                stall = 0
                seen_ids.update(fresh)
            else:
                stall += 1                       # 滚了但没加载出新卡片
                if stall >= 4:
                    log(f"   滚 {scrolled} 次后不再有新卡片（已见 {len(seen_ids)} 张），停止")
                    break
        log(f"   本轮勾到 {len(picked)}/{len(take)}（弹窗累计见过 {len(seen_ids)} 张卡）")

        if not picked:
            log(f"!! {folder}: 这一轮一条都没勾上，停止")
            return moved
        # 提交。注意 w.read 的 since 是**响应**下标，不是请求下标（之前用错导致永远读不到）
        resps_before = len(w.resps)
        s.page.evaluate(CLICK_BY_TEXT, "确定")
        time.sleep(6)
        _, resp = w.read("/collects/video/move", timeout=20, since=resps_before)
        ok = isinstance(resp, dict) and resp.get("status_code") == 0
        if not ok and resp is None and HTTP:
            log("   没读到移入响应，改用夹子条数核对")
            try:
                now_total = HTTP.folders().get(folder, {}).get("total")
                ok = bool(now_total is not None and now_total >= last_total + len(picked))
            except Exception as e:
                log(f"   条数核对失败: {type(e).__name__}")
        log(f"   {folder}: 勾选 {len(picked)} 条 -> "
            f"{'成功' if ok else '失败 ' + json.dumps(resp, ensure_ascii=False)[:150]}")
        if not ok:
            return moved
        moved += len(picked)
        st = load_state()
        for a in picked:
            st[a] = folder
        save_state(st)
        try:
            last_total = HTTP.folders().get(folder, {}).get("total") or last_total
        except Exception:
            pass
        remaining = [a for a in remaining if a not in picked]
        time.sleep(delay)
    return moved


def cmd_ui(args):
    folder = args[0]
    limit = int(args[args.index("--limit") + 1]) if "--limit" in args else 30
    chunk = int(args[args.index("--chunk") + 1]) if "--chunk" in args else 40
    delay = float(args[args.index("--delay") + 1]) if "--delay" in args else 6.0

    allf = load_favorites()
    st = load_state()
    targets = [r["aweme_id"] for r in allf
               if str(r["collect_year"]) == folder and st.get(r["aweme_id"]) != folder]
    log(f"{folder} 年待移入 {len(targets)} 条，本次限制 {limit} 条")
    targets = targets[:limit]
    if not targets:
        log("没有待移入的了")
        return 0

    from douyin_session import DouyinSession, FAVORITE_URL
    from douyin_write import Watch
    global HTTP
    if HTTP is None:
        HTTP = HttpBase()
        log("HTTP 底座就绪（读走 HTTP，写走 UI）")
    before = (HTTP.folders().get(folder, {}) or {}).get("total")
    with DouyinSession(headless=False) as s:
        s.assert_logged_in("UI 批量移入")
        w = Watch(s.page)
        s.page.goto(FAVORITE_URL, wait_until="domcontentloaded")
        time.sleep(8)
        moved = ui_move(s, w, folder, targets, chunk=chunk, delay=delay)
    after = (HTTP.folders().get(folder, {}) or {}).get("total")
    log(f"完成：本批移入 {moved} 条；{folder} 条数 {before} -> {after}")
    return 0


def cmd_sync(args):
    """以服务端为准重建 moved.json（挪过的状态别靠猜）。"""
    base = HttpBase()
    folders = base.folders()
    st = {}
    for name, info in folders.items():
        ids = base.folder_items(info["id"])
        log(f"夹 {name}(id={info['id']}) 服务端条数 {info['total']}，读到 {len(ids)} 条")
        for a in ids:
            st[a] = name
    save_state(st)
    log(f"moved.json 已按服务端重建：{len(st)} 条")
    return 0


def cmd_movetest(args):
    """在页面内自己签名 + 发写请求，测能不能绕开 UI 做批量移入。

    签名入口：window.byted_acrawler.frontierSign（实测存在）。
    如果这条路能通，批量移入就不再受"弹窗只能选有限视频"的限制。
    """
    folder, *aids = args
    from douyin_session import DouyinSession, FAVORITE_URL
    from douyin_scrapling_test import capture  # noqa
    from douyin_write import Watch
    from urllib.parse import urlsplit, parse_qsl

    # 先在浏览器里抓一条带签名的真实请求当底座 + 拿 cookie
    cap = capture()
    parts = urlsplit(cap["url"])
    base = dict(parse_qsl(parts.query, keep_blank_values=True))
    base.pop("cursor", None)
    print(f">>> 底座参数 {len(base)} 个（来自真浏览器）")

    with DouyinSession(headless=False) as s:
        s.assert_logged_in("页面内签名测试")
        w = Watch(s.page)
        s.page.goto(FAVORITE_URL, wait_until="domcontentloaded")
        time.sleep(8)

        folders = {}
        try:
            from douyin_write import open_folder_tab
            open_folder_tab(s, w)
            _, obj = w.read("/collects/list", timeout=40)
            folders = {c.get("collects_name"): c.get("collects_id")
                       for c in (obj or {}).get("collects_list") or []}
        except Exception as e:
            log(f"读夹子失败: {type(e).__name__}: {e}")
        print(f">>> 夹子: {folders}")
        fid = folders.get(folder)
        if not fid:
            log(f"!! 没有夹 {folder}")
            return 1

        q = dict(base)
        q.update({"to_collects_id": str(fid), "item_ids": ",".join(aids),
                  "collects_name": folder})
        pathq = MOVE_PATH + "?" + urlencode(q)

        res = s.page.evaluate("""async (cfg) => {
          const out = {};
          // 1) 试试各种签名调用约定
          const f = window.byted_acrawler && window.byted_acrawler.frontierSign;
          if (f) {
            for (const [name, arg] of [['obj-url', {url: cfg.pathq}],
                                       ['obj-full', cfg.url],
                                       ['str', cfg.pathq]]) {
              try { out['sig_' + name] = JSON.stringify(f(arg)).slice(0, 220); }
              catch (e) { out['sig_' + name] = 'ERR ' + String(e).slice(0, 60); }
            }
          } else { out.sig = 'no frontierSign'; }
          // 2) 直接把请求发出去（带上可能的签名头）
          const headers = {'content-type': 'application/x-www-form-urlencoded'};
          let sig = null;
          if (out.sig_obj_url) { try { const o = JSON.parse(out.sig_obj_url); sig = o['X-Bogus'] || o['x-bogus'] || null; } catch (e) {} }
          if (sig) { headers['X-Bogus'] = sig; out.used_x_bogus = sig.slice(0, 40); }
          try {
            const r = await fetch(cfg.url, {method: 'POST', headers: headers, credentials: 'include'});
            const t = await r.text();
            out.http = r.status;
            out.body = t.slice(0, 300);
          } catch (e) { out.fetch_err = String(e).slice(0, 120); }
          return out;
        }""", {"pathq": pathq, "url": "https://www.douyin.com" + pathq})

        print("\n--- 页面内签名 + 写请求结果 ---")
        for k, v in (res or {}).items():
            print(f"   {k}: {v}")

        try:
            after = HttpBase().folders().get(folder, {}).get("total")
            print(f"\n>>> 核对：夹 {folder} 条数 = {after}")
        except Exception as e:
            print("   核对失败:", type(e).__name__, e)
    return 0


SIGN_AND_FETCH = """
async (cfg) => {
  const out = {};
  try {
    const sig = window.byted_acrawler.frontierSign({url: cfg.pathq});
    out.x_bogus = sig['X-Bogus'] || sig['x-bogus'] || null;
  } catch (e) { out.sig_err = String(e).slice(0, 90); }
  const headers = {'content-type': 'application/x-www-form-urlencoded'};
  if (out.x_bogus) headers['X-Bogus'] = out.x_bogus;
  try {
    const r = await fetch(cfg.url, {method: cfg.method || 'POST', headers: headers, credentials: 'include'});
    const t = await r.text();
    out.http = r.status;
    try {
      const j = JSON.parse(t);
      out.status_code = j.status_code;
      out.status_msg = j.status_msg;
      out.existed = j.existed_item_ids;
      if (j.collects_list) out.n_folders = j.collects_list.length;
      if (j.total_number !== undefined) out.total_number = j.total_number;
    } catch (e) { out.body = t.slice(0, 200); }
  } catch (e) { out.fetch_err = String(e).slice(0, 140); }
  return out;
}
"""


def cmd_signed(args):
    """用「页面内签名 + fetch」批量移入 —— 最终方案。

    为什么这条路对：
      * 写接口校验 a_bogus/X-Bogus（curl 直连返回 status_code=5 参数不合法）
      * 但页面里的 window.byted_acrawler.frontierSign 能按我们给的 URL 现场签出 X-Bogus
      * 于是在页面上下文里 fetch（同源、cookie 自动带、TLS 指纹就是真浏览器）就能过
      * 不受「添加视频」弹窗只能选一小批视频的限制，也不用手动点复选框
    """
    dry = "--dry" in args
    limit = int(args[args.index("--limit") + 1]) if "--limit" in args else 10 ** 9
    delay = float(args[args.index("--delay") + 1]) if "--delay" in args else 5.0
    batch = int(args[args.index("--batch") + 1]) if "--batch" in args else 25

    from douyin_session import DouyinSession, FAVORITE_URL
    from urllib.parse import urlsplit, parse_qsl

    rows = load_favorites()
    st = load_state()
    plan = {}
    for r in rows:
        y = str(r["collect_year"])
        if st.get(r["aweme_id"]) == y:
            continue
        plan.setdefault(y, []).append(r["aweme_id"])
    total = sum(len(v) for v in plan.values())
    log(f"待移入 {total} 条：" + ", ".join(f"{y}年{len(v)}条" for y, v in sorted(plan.items())))
    if dry:
        log("[dry] 不写。")
        return 0
    if not total:
        log("没有要移的了")
        return 0

    cap = {}
    seen_urls = []

    def on_req(r):
        try:
            if "douyin.com" in r.url and "/aweme/v1/web/" in r.url:
                seen_urls.append(r.url)
                if "a_bogus" in r.url and "url" not in cap:
                    cap["url"] = r.url
        except Exception:
            pass

    with DouyinSession(headless=False) as s:
        s.assert_logged_in("批量移入")
        s.page.on("request", on_req)
        s.page.goto(FAVORITE_URL, wait_until="domcontentloaded")
        # 必须用 Playwright 自己的等待：time.sleep 期间事件不派发，监听器一个都收不到
        for i in range(30):
            if cap.get("url"):
                break
            s.page.wait_for_timeout(500)
            if i == 10:
                s.page.mouse.wheel(0, 800)      # 逼一下列表加载
        if not cap.get("url"):
            log(f"!! 没抓到带签名的底座请求；共见到 {len(seen_urls)} 个 /aweme/ 请求，改用历史日志兜底")
            logdir = DATA / "write_log"
            for f in sorted(logdir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
                try:
                    recs = json.loads(f.read_text(encoding="utf-8"))
                except Exception:
                    continue
                for r in recs:
                    if "a_bogus" in (r.get("u") or ""):
                        cap["url"] = r["u"]
                        log(f"   用 {f.name} 里的请求当底座")
                        break
                if cap.get("url"):
                    break
        if not cap.get("url"):
            log("!! 仍然没有底座参数，中止")
            return 1
        base = dict(parse_qsl(urlsplit(cap["url"]).query, keep_blank_values=True))
        base.pop("cursor", None)
        log(f"底座参数 {len(base)} 个")

        # 读夹子 id（同样走页面内签名 fetch）
        fq = dict(base); fq.update({"cursor": "0", "count": "20"})
        r0 = s.page.evaluate(SIGN_AND_FETCH, {
            "pathq": "/aweme/v1/web/collects/list/?" + urlencode(fq),
            "url": "https://www.douyin.com/aweme/v1/web/collects/list/?" + urlencode(fq),
            "method": "GET"})
        folders = {}
        try:
            fq2 = s.page.evaluate("""async (cfg) => {
              const sig = window.byted_acrawler.frontierSign({url: cfg.pathq});
              const r = await fetch(cfg.url, {method:'GET', headers:{'X-Bogus': sig['X-Bogus']}, credentials:'include'});
              return await r.text();
            }""", {"pathq": "/aweme/v1/web/collects/list/?" + urlencode(fq),
                   "url": "https://www.douyin.com/aweme/v1/web/collects/list/?" + urlencode(fq)})
            obj = json.loads(fq2)
            folders = {c.get("collects_name"): {"id": c.get("collects_id"), "total": c.get("total_number")}
                       for c in (obj.get("collects_list") or [])}
        except Exception as e:
            log(f"读夹子失败: {type(e).__name__}: {str(e)[:120]}")
        log("夹子: " + json.dumps({k: v["total"] for k, v in folders.items()}, ensure_ascii=False))
        if not folders:
            return 1

        done = 0
        for year in sorted(plan):
            aids = plan[year][:max(0, limit - done)]
            fid = (folders.get(year) or {}).get("id")
            if not fid:
                log(f"!! {year} 没夹，跳过")
                continue
            for i in range(0, len(aids), batch):
                chunk = aids[i:i + batch]
                # 注意：多条必须序列化成重复 key（item_ids=A&item_ids=B）。
                # bundle 里的 paramsSerializer 是 arrayFormat:"none"，逗号拼接会被判"参数不合法"。
                pairs = list(base.items()) + [("to_collects_id", str(fid)), ("collects_name", year)]
                pairs += [("item_ids", a) for a in chunk]
                pathq = MOVE_PATH + "?" + urlencode(pairs)
                try:
                    res = s.page.evaluate(SIGN_AND_FETCH, {
                        "pathq": pathq, "url": "https://www.douyin.com" + pathq, "method": "POST"})
                except KeyboardInterrupt:
                    save_state(st)
                    log(f"中断，已保存进度（{done} 条）")
                    return 130
                ok = isinstance(res, dict) and res.get("status_code") == 0
                log(f"{year} 第 {i // batch + 1} 批 {len(chunk)} 条 -> "
                    f"{'OK' if ok else json.dumps(res, ensure_ascii=False)[:170]}")
                if ok:
                    for a in chunk:
                        st[a] = year
                    done += len(chunk)
                    save_state(st)
                else:
                    log("   !! 这批失败，继续下一批（下次续跑会重试）")
                time.sleep(delay)
        log(f"本次移入 {done} 条；累计 {len(st)} 条")

    try:
        after = HttpBase().folders()
        log("夹子条数核对: " + json.dumps({k: v["total"] for k, v in after.items()}, ensure_ascii=False))
    except Exception as e:
        log(f"核对失败（不影响结果）: {type(e).__name__}")
    return 0


def cmd_report(args):
    """生成按年份分组的 Markdown 清单（本地索引的文本版，纯只读）。"""
    rows = load_favorites()
    years = {}
    for r in rows:
        years.setdefault(r["collect_year"], []).append(r)
    out = [f"# 抖音收藏清单（{len(rows)} 条）", "",
           "来源：`favorites.jsonl`（收藏年份由分页 cursor 反推，标 ? 的是跨年边界上的）", ""]
    for y in sorted(years):
        out += [f"## {y} 年（{len(years[y])} 条）", "",
                "| # | 收藏窗口 | 发布 | 作者 | 标题 | 链接 |", "|---|---|---|---|---|---|"]
        for r in sorted(years[y], key=lambda x: x["seq"]):
            d = (r["desc"] or "").replace("|", "｜")[:44]
            mark = "" if r["collect_confident"] else " ?"
            out.append(f"| {r['seq']} | {r['collect_window']}{mark} | {r['publish'][:10]} | "
                       f"{r['author'][:12]} | {d} | {r['url']} |")
        out.append("")
    p = DATA / "收藏清单.md"
    p.write_text("\n".join(out), encoding="utf-8")
    log(f"已生成 {p}（{len(rows)} 条，按年份分组）")
    return 0


def cmd_cutlist(args):
    rows = {r["aweme_id"]: r for r in load_favorites()}
    decisions = None
    for a in args:
        if a.endswith(".json") and Path(a).exists():
            decisions = json.loads(Path(a).read_text(encoding="utf-8")).get("decisions", {})
    out = ["# 待取消收藏清单（脚本不会替你取消，去抖音手动点）", ""]
    n = 0
    if decisions:
        cuts = [rows[i] for i, v in decisions.items() if v == "cut" and i in rows]
        cuts.sort(key=lambda r: r["seq"])
        out.append(f"## 你标了「删」的 {len(cuts)} 条")
        for r in cuts:
            n += 1
            out.append(f"- [ ] {r['desc'][:46] or '（无标题）'} — @{r['author']}  \n      {r['url']}")
    else:
        out.append("（还没有 decisions.json，下面是全部条目按年份分组，供你手动挑）")
        for y in sorted({r["collect_year"] for r in rows.values()}):
            out.append(f"\n## {y} 年（{sum(1 for r in rows.values() if r['collect_year']==y)} 条）")
            for r in sorted([r for r in rows.values() if r["collect_year"] == y], key=lambda x: x["seq"]):
                n += 1
                out.append(f"- [ ] {r['desc'][:46] or '（无标题）'} — @{r['author']}  \n      {r['url']}")
    p = DATA / "待删清单.md"
    p.write_text("\n".join(out), encoding="utf-8")
    log(f"已生成 {p}（{n} 条）")
    return 0


def main():
    DATA.mkdir(exist_ok=True)
    args = [a for a in sys.argv[1:]]
    cmd = args[0] if args else "read"
    if cmd == "read":
        f = read_folders()
        print(json.dumps(f, ensure_ascii=False, indent=1))
    elif cmd == "ensure":
        print(json.dumps(ensure_folders(args[1:]), ensure_ascii=False, indent=1))
    elif cmd == "move":
        return cmd_move(args[1], args[2:])
    elif cmd == "apply":
        return cmd_apply(args[1:])
    elif cmd == "ui":
        if not args[1:]:
            print("用法: douyin_apply.py ui <夹名> [--limit N] [--chunk N] [--delay S]")
            return 1
        return cmd_ui(args[1:])
    elif cmd == "cutlist":
        return cmd_cutlist(args[1:])
    elif cmd == "movetest":
        return cmd_movetest(args[1:])
    elif cmd == "signed":
        return cmd_signed(args[1:])
    elif cmd == "report":
        return cmd_report(args[1:])
    elif cmd == "sync":
        return cmd_sync(args[1:])
    else:
        print(__doc__)
    return 0


if __name__ == "__main__":
    sys.exit(main() or 0)
