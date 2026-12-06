"""抖音收藏夹写操作 + 批量执行。

用户定的规矩（别改）：
  * 读全自动；写严格限速、可中断、可续跑
  * **取消收藏（取消点赞）一律不做**，生成清单给用户手动点
  * 建出来的收藏夹必须私密：抖音「新建收藏夹」弹窗里「设置为公开」**默认是开的**，
    不关掉就会把夹子推到个人主页上，所以每次建夹都要强制 secret=1

已实测的接口（a_bogus 由页面 JS 生成，写操作只能靠点击页面元素完成）：
  建夹  POST /aweme/v1/web/collects/maintain/?action=1&collects_name=<名>&secret=1
  列夹  GET  /aweme/v1/web/collects/list/     -> collects_list[{collects_name,collects_id,...}]
  夹内条 GET /aweme/v1/web/collects/video/list/

DOM 锚点（业务类名是随机哈希，只能靠这些）：
  收藏夹标签  [class*="semi-tabs-tab"] 且 innerText == '收藏夹'
  新建收藏夹  可见元素里 innerText == '新建收藏夹'
  名称输入框  placeholder == '请输入收藏夹的名称'
  确认按钮   可见 button 里 innerText == '确认'（名称为空时 disabled）

子命令：
  folders                    列出现有收藏夹（点标签 + 读接口 + DOM 交叉核对）
  create <名> [名2 ...]      建夹，可一次建多个；强制私密
  card                       把鼠标移到第一张收藏卡片上，dump 浮出的操作按钮（找"加入收藏夹"入口）
  add <aweme_id> <夹名>      把一条收藏移进指定夹（单条探针）
"""
import json
import re
import sys
import time
from pathlib import Path

from douyin_session import DouyinSession, FAVORITE_URL

HERE = Path(__file__).parent
LOG = HERE / "douyin_data" / "write_log"
WATCH = ("/aweme/", "/collects/")

CLICK_TAB = """
(txt) => {
  const vis = (e) => !!(e.offsetParent || e.getClientRects().length);
  let c = [...document.querySelectorAll('[class*="semi-tabs-tab"]')]
    .filter(e => vis(e) && (e.innerText || '').trim() === txt);
  if (!c.length) c = [...document.querySelectorAll('button,div,span,a,li')]
    .filter(e => vis(e) && (e.innerText || '').trim() === txt);
  if (!c.length) return null;
  const el = c[c.length - 1];
  const r = el.getBoundingClientRect();
  el.click();
  return {tag: el.tagName, cls: String(el.className).slice(0, 60),
          rect: [Math.round(r.x), Math.round(r.y), Math.round(r.width), Math.round(r.height)]};
}
"""

CLICK_BY_TEXT = """
(txt) => {
  const vis = (e) => !!(e.offsetParent || e.getClientRects().length);
  const c = [...document.querySelectorAll('button,div,span,a,li')]
    .filter(e => e.innerText && e.innerText.trim() === txt && vis(e));
  if (!c.length) return null;
  const el = c[c.length - 1];
  const r = el.getBoundingClientRect();
  el.click();
  return {tag: el.tagName, cls: String(el.className).slice(0, 60),
          rect: [Math.round(r.x), Math.round(r.y), Math.round(r.width), Math.round(r.height)]};
}
"""

PUBLIC_SWITCH = "() => { const e = document.querySelector('input.semi-switch-native-control'); return e ? e.checked : null; }"
CONFIRM_DISABLED = """
() => { const b = [...document.querySelectorAll('button')].filter(e => e.innerText.trim() === '确认');
        return b.length ? b[b.length-1].disabled : null; }
"""


class Watch:
    def __init__(self, page):
        self.reqs, self.resps = [], []
        page.on("request", self._on_req)
        page.on("response", self._on_resp)

    def _on_req(self, req):
        if "douyin.com" in req.url and any(w in req.url for w in WATCH):
            self.reqs.append({"m": req.method, "u": req.url, "body": req.post_data or ""})

    def _on_resp(self, resp):
        u = resp.url
        if any(k in u for k in ("/collects/list", "/collects/video/list",
                                "/collects/maintain", "/collects/video/move")):
            self.resps.append(resp)

    def read(self, key, timeout=40, since=0):
        """轮询等某个接口的响应并解析（这些请求往往比点击晚好几秒才发出）。"""
        deadline = time.time() + timeout
        last_err = None
        while time.time() < deadline:
            for resp in reversed(self.resps[since:]):
                if key not in resp.url:
                    continue
                try:
                    return resp.url, json.loads(resp.text())
                except Exception as e:
                    last_err = f"{type(e).__name__}: {str(e)[:70]}"
                    continue
            time.sleep(1)
        if last_err:
            print(f"   [诊断] {key} 响应读不出来: {last_err}")
        else:
            print(f"   [诊断] 没等到 {key} 响应")
        return None, None

    def since(self, n):
        return self.reqs[n:]


def folders_of(obj):
    """从 collects/list 响应里抽出收藏夹名单。"""
    out = []
    for c in (obj or {}).get("collects_list") or []:
        if isinstance(c, dict):
            out.append({
                "name": c.get("collects_name"),
                "id": c.get("collects_id"),
                "count": c.get("aweme_count"),
                "secret": c.get("secret"),
            })
    return out


def open_folder_tab(s, w):
    print(">>> 点「收藏夹」标签")
    print("   ", s.page.evaluate(CLICK_TAB, "收藏夹"))
    time.sleep(4)
    s.page.mouse.wheel(0, 600)
    time.sleep(2)


def make_folder(s, w, name):
    """建一个私密收藏夹。返回 True/False。"""
    print(f"\n--- 建夹 {name!r}")
    print("   点「新建收藏夹」:", s.page.evaluate(CLICK_BY_TEXT, "新建收藏夹"))
    time.sleep(3)

    pub = s.page.evaluate(PUBLIC_SWITCH)
    print(f"   「设置为公开」当前 = {pub}（抖音默认 True，必须关掉）")
    if pub:
        s.page.evaluate("() => document.querySelector('input.semi-switch-native-control').click()")
        time.sleep(1)
        print(f"   已关掉 -> {s.page.evaluate(PUBLIC_SWITCH)}")

    box = s.page.get_by_placeholder("请输入收藏夹的名称")
    if box.count() == 0:
        raise RuntimeError("没找到名称输入框，弹窗结构变了")
    box.first.fill(name)
    time.sleep(1.5)
    dis = s.page.evaluate(CONFIRM_DISABLED)
    print(f"   「确认」disabled = {dis}")
    if dis:
        print("   !! 确认按钮仍禁用，跳过（不硬点）")
        return False

    n1 = len(w.reqs)
    print("   提交:", s.page.evaluate(CLICK_BY_TEXT, "确认"))
    time.sleep(4)
    writes = [r for r in w.since(n1) if "maintain" in r["u"]]
    if writes:
        u = writes[0]["u"]
        q = dict(p.split("=", 1) for p in u.split("?", 1)[1].split("&") if "=" in p)
        print(f"   写请求参数: action={q.get('action')} collects_name={q.get('collects_name')} secret={q.get('secret')}")
    return True


def dump_card_buttons(s):
    """找「把这条移进收藏夹」的入口：卡片浮出的控件 + 页面里那个隐藏的选夹弹窗。"""
    links = s.page.locator('a[href*="/video/"]')
    print(f">>> 页面里 /video/ 链接 {links.count()} 个，把鼠标移到第一个上")
    try:
        links.first.hover(timeout=8000)
    except Exception as e:
        print("   hover 失败:", type(e).__name__, e)
    time.sleep(2.5)

    print("\n--- A. 第一张卡片容器内的可见交互元素")
    print(s.page.evaluate("""() => {
      const a = document.querySelector('a[href*="/video/"]');
      if (!a) return 'no card';
      let box = a;
      for (let i = 0; i < 5 && box.parentElement; i++) box = box.parentElement;
      const vis = e => !!(e.offsetParent || e.getClientRects().length);
      const cls = e => String(e.className && e.className.baseVal !== undefined ? e.className.baseVal : e.className).slice(0, 46);
      return [...box.querySelectorAll('*')].filter(vis)
        .map(e => ({tag: e.tagName, cls: cls(e),
                    title: e.getAttribute && e.getAttribute('title'),
                    aria: e.getAttribute && e.getAttribute('aria-label'),
                    txt: (e.innerText || '').trim().slice(0, 14)}))
        .filter(x => x.tag === 'BUTTON' || x.tag === 'SVG' || x.title || x.aria || x.txt)
        .slice(0, 45)
        .map(x => `      ${x.tag.padEnd(6)} ${x.cls.padEnd(46)} t=${JSON.stringify(x.txt)} title=${JSON.stringify(x.title)} aria=${JSON.stringify(x.aria)}`)
        .join('\\n');
    }"""))

    print("\n--- B. 页面里的「选择收藏夹 / 收藏视频到」弹窗（DOM 一直存在，只是隐藏）")
    print(s.page.evaluate("""() => {
      const out = [];
      for (const el of document.querySelectorAll('div,span')) {
        const t = (el.innerText || '').trim();
        if (!t || t.length > 120) continue;
        if (!/收藏视频到|选择收藏夹|暂无收藏夹/.test(t)) continue;
        out.push(`      tag=${el.tagName} cls=${String(el.className).slice(0,44)} vis=${!!(el.offsetParent||el.getClientRects().length)} text=${JSON.stringify(t.slice(0,90))}`);
      }
      return out.slice(-14).join('\\n');
    }"""))

    print("\n--- C. 收藏夹标签页里，卡片上是否多出「移入」类控件")
    s.page.evaluate(CLICK_TAB, "收藏夹")
    time.sleep(5)
    print(s.page.evaluate("""() => {
      const vis = e => !!(e.offsetParent || e.getClientRects().length);
      const cls = e => String(e.className && e.className.baseVal !== undefined ? e.className.baseVal : e.className).slice(0, 40);
      return [...document.querySelectorAll('button,[title],[aria-label],svg')].filter(vis)
        .map(e => ({tag: e.tagName, cls: cls(e), title: e.getAttribute && e.getAttribute('title'),
                    aria: e.getAttribute && e.getAttribute('aria-label')}))
        .filter(x => x.title || x.aria || x.tag === 'BUTTON')
        .slice(0, 25)
        .map(x => `      ${x.tag.padEnd(6)} ${x.cls.padEnd(40)} title=${JSON.stringify(x.title)} aria=${JSON.stringify(x.aria)}`)
        .join('\\n');
    }"""))


def open_folder(s, w, name):
    """点进某个收藏夹，dump 它的空状态/操作入口，并读该夹的视频列表。"""
    mark = len(w.resps)
    print(f"\n>>> 找并点开收藏夹 {name!r}")
    res = s.page.evaluate("""(txt) => {
      const vis = e => !!(e.offsetParent || e.getClientRects().length);
      const cands = [...document.querySelectorAll('div,span,a,li')]
        .filter(e => vis(e) && (e.innerText || '').trim() === txt);
      if (!cands.length) return null;
      // 取最内层那个（避免点到包裹整个列表的祖先）
      const el = cands[cands.length - 1];
      const r = el.getBoundingClientRect();
      el.click();
      return {tag: el.tagName, cls: String(el.className).slice(0, 60),
              rect: [Math.round(r.x), Math.round(r.y)]};
    }""", name)
    print("   ", res)
    time.sleep(6)
    url, obj = w.read("/collects/video/list", timeout=30, since=mark)
    if obj is not None:
        n = len(obj.get("aweme_list") or [])
        print(f"   夹内视频接口: {url}")
        print(f"   -> {n} 条; has_more={obj.get('has_more')} total={obj.get('total_number')}")
    print("\n   --- 夹内页面的可见文字（找'添加/去收藏/空'类入口）---")
    txt = s.page.evaluate("() => document.body.innerText")
    lines = [l.strip() for l in txt.split("\n") if l.strip()]
    hit = [l for l in lines if any(k in l for k in ("添加", "为空", "暂无", "去收藏", "移入", "选择"))]
    for l in hit[:15]:
        print("     ", l[:70])
    print("\n   --- 夹内可见按钮 ---")
    print(s.page.evaluate("""() => {
      const vis = e => !!(e.offsetParent || e.getClientRects().length);
      return [...document.querySelectorAll('button')].filter(vis)
        .map(e => ({t: (e.innerText||'').trim().slice(0, 20), dis: e.disabled,
                    cls: String(e.className).slice(0, 46)}))
        .map(x => `      ${JSON.stringify(x.t).padEnd(24)} dis=${x.dis} ${x.cls}`).join('\\n');
    }"""))


ADD_VIDEO_BTN = "添加视频"


def open_add_modal(s, w, folder):
    """打开某收藏夹 -> 点「添加视频」 -> dump 选择器弹窗。返回请求计数基线。"""
    open_folder_tab(s, w)
    open_folder(s, w, folder)
    print(f">>> 点「{ADD_VIDEO_BTN}」")
    print("   ", s.page.evaluate(CLICK_BY_TEXT, ADD_VIDEO_BTN))
    time.sleep(5)
    print("\n   --- 弹窗里的可见文字 ---")
    txt = s.page.evaluate("""() => {
      const vis = e => !!(e.offsetParent || e.getClientRects().length);
      const ms = [...document.querySelectorAll('[class*="modal"], [class*="pannel"], [class*="panel"]')]
        .filter(e => vis(e) && (e.innerText || '').trim());
      return ms.length ? ms[ms.length-1].innerText.slice(0, 400) : '(没找到弹窗)';
    }""")
    print("     ", txt.replace("\n", " | ")[:400])
    print("\n   --- 弹窗里的按钮 / 输入框 ---")
    print(s.page.evaluate("""() => {
      const vis = e => !!(e.offsetParent || e.getClientRects().length);
      const btns = [...document.querySelectorAll('button')].filter(vis)
        .map(e => `btn ${JSON.stringify((e.innerText||'').trim().slice(0,18))} dis=${e.disabled}`);
      const ins = [...document.querySelectorAll('input')].filter(vis)
        .map(e => `input ph=${JSON.stringify(e.placeholder)} type=${e.type}`);
      return btns.concat(ins).slice(-14).join('\\n');
    }"""))
    print("\n   --- 弹窗里可选视频数 ---")
    print(s.page.evaluate("""() => {
      const vis = e => !!(e.offsetParent || e.getClientRects().length);
      const links = [...document.querySelectorAll('a[href*="/video/"]')].filter(vis);
      return `可见卡片 ${links.length} 个；前 3 个 id: ` +
             links.slice(0,3).map(a => (a.getAttribute('href')||'').match(/video\\/(\\d+)/)?.[1]).join(', ');
    }"""))
    return len(w.reqs)


def add_video(s, w, folder, aid, desc=""):
    """把指定视频加进收藏夹，并抓出真实的 video/move 请求。"""
    mark = open_add_modal(s, w, folder)

    cb_handle = s.page.evaluate_handle("""(aid) => {
      const vis = e => !!(e.offsetParent || e.getClientRects().length);
      const a = [...document.querySelectorAll(`a[href*="${aid}"]`)].filter(vis)[0];
      if (!a) return null;
      // 往上找"内部只有一个 checkbox"的祖先 = 这张卡自己。
      // 更外层会命中全选/头部那个 checkbox（实测把「确定」点成禁用）。
      let el = a;
      for (let i = 0; i < 8 && el.parentElement; i++) {
        el = el.parentElement;
        const cbs = el.querySelectorAll('input[type="checkbox"]');
        if (cbs.length === 1) return cbs[0];
        if (cbs.length > 1) return null;
      }
      return null;
    }""", aid)
    cb = cb_handle.as_element()
    print("\n>>> 目标视频的复选框 element:", cb)
    if cb is None:
        print("   !! 弹窗里找不到这张卡，放弃提交")
        return None
    # 必须用真实鼠标事件：在 evaluate 里 el.click() 不触发 React 的 onChange
    try:
        cc = cb.bounding_box()
        print("   复选框 box:", cc)
        if cc and cc["width"] > 2 and cc["height"] > 2:
            s.page.mouse.click(cc["x"] + cc["width"] / 2, cc["y"] + cc["height"] / 2)
        else:
            cb.click(force=True, timeout=4000)
    except Exception as e:
        print("   真实点击失败:", type(e).__name__, str(e)[:120])
        return None
    time.sleep(2)
    cnt = s.page.evaluate("""() => {
      const vis = e => !!(e.offsetParent || e.getClientRects().length);
      const el = [...document.querySelectorAll('div,span')].filter(vis)
        .find(e => /添加视频[（(]\\d+[)）]/.test((e.innerText || '').trim()));
      return el ? el.innerText.trim() : null;
    }""")
    m = re.search(r"[（(](\d+)[)）]", cnt or "")
    n_sel = int(m.group(1)) if m else -1
    print(f"   弹窗计数: {cnt!r} -> 已选 {n_sel} 个")
    if n_sel < 1:
        print("   !! 没选中任何视频（计数仍为 0），放弃提交 —— 不硬点")
        return None
    dis = s.page.evaluate("""() => {
      const b = [...document.querySelectorAll('button')].filter(e => /^确定$|^确认$|^完成$/.test((e.innerText||'').trim()));
      return b.length ? {t: b[b.length-1].innerText.trim(), dis: b[b.length-1].disabled} : null;
    }""")
    print("   提交前按钮状态:", dis)
    print("   提交:", s.page.evaluate(CLICK_BY_TEXT, "确定")
          or s.page.evaluate(CLICK_BY_TEXT, "确认"))
    time.sleep(5)

    print("\n   --- 写请求 ---")
    hit = 0
    for r in w.since(mark):
        if "/im/" in r["u"] or "listcollection" in r["u"]:
            continue
        hit += 1
        print(f"   [{r['m']}] {r['u'].split('?')[0]}")
        if "?" in r["u"]:
            q = dict(p.split("=", 1) for p in r["u"].split("?", 1)[1].split("&") if "=" in p)
            interesting = {k: v for k, v in q.items()
                           if k in ("action", "collects_id", "collects_name", "secret", "aweme_ids",
                                    "aweme_id", "item_ids", "from_collects_id", "to_collects_id")}
            if interesting:
                print("        关键参数:", json.dumps(interesting, ensure_ascii=False))
        if r["body"]:
            print("        body:", r["body"][:250])
    if not hit:
        print("   （这段时间没有 /aweme/ 写请求）")

    # 关键：请求发出去不等于成功，必须读响应
    _, resp = w.read("/collects/video/move", timeout=15, since=mark)
    print("\n   --- 移入接口的响应 ---")
    if resp is None:
        print("       （没读到响应）")
    else:
        print("      ", json.dumps(resp, ensure_ascii=False)[:400])
    return resp


def probe_picker(s, w):
    """专门摸「添加视频」弹窗：分页机制、滚动容器、是否有搜索。"""
    from douyin_write import open_folder_tab, open_folder  # noqa
    open_folder_tab(s, w)
    open_folder(s, w, "2023")
    print(">>> 点「添加视频」:", s.page.evaluate(CLICK_BY_TEXT, ADD_VIDEO_BTN))
    time.sleep(5)

    print("\n--- 弹窗里所有输入框（含隐藏）---")
    print(s.page.evaluate("""() => [...document.querySelectorAll('input')]
        .map(e => `  type=${e.type} ph=${JSON.stringify(e.placeholder)} vis=${!!(e.offsetParent||e.getClientRects().length)} cls=${String(e.className).slice(0,40)}`)
        .slice(-20).join('\\n')"""))

    print("\n--- 弹窗里的滚动容器候选（按 scrollHeight 排）---")
    print(s.page.evaluate("""() => {
      const vis = e => !!(e.offsetParent || e.getClientRects().length);
      return [...document.querySelectorAll('div')].filter(vis)
        .map(e => ({e, st: getComputedStyle(e)}))
        .filter(x => /(auto|scroll)/.test(x.st.overflowY) && x.e.scrollHeight > x.e.clientHeight + 20)
        .sort((a, b) => b.e.scrollHeight - a.e.scrollHeight).slice(0, 6)
        .map(x => {
          const r = x.e.getBoundingClientRect();
          return `  scrollH=${x.e.scrollHeight} clientH=${x.e.clientHeight} rect=[${Math.round(r.x)},${Math.round(r.y)},${Math.round(r.width)},${Math.round(r.height)}] cls=${String(x.e.className).slice(0,44)}`;
        }).join('\\n');
    }"""))

    print("\n--- 弹窗里带「加载/更多/搜索/全选/共」的元素 ---")
    print(s.page.evaluate("""() => {
      const vis = e => !!(e.offsetParent || e.getClientRects().length);
      return [...document.querySelectorAll('div,span,button,input,p')].filter(vis)
        .map(e => ({t: (e.innerText||'').trim(), ph: e.placeholder || ''}))
        .filter(x => /加载|更多|搜索|全选|共\\s*\\d|全部/.test(x.t + x.ph))
        .slice(0, 12).map(x => `  ${JSON.stringify(x.t.slice(0,40))} ph=${JSON.stringify(x.ph)}`).join('\\n');
    }"""))

    print("\n--- 滚 5 次，看有没有新的 /aweme/ 或 /collects/ 请求（判断是否懒加载）---")
    n0 = len(w.reqs)
    for i in range(5):
        s.page.mouse.move(650, 500)
        s.page.mouse.wheel(0, 1200)
        time.sleep(1.2)
        n_ids = s.page.evaluate("""() => {
          const vis = e => !!(e.offsetParent || e.getClientRects().length);
          return [...document.querySelectorAll('a[href*="/video/"]')].filter(vis).length;
        }""")
        print(f"   第 {i+1} 次滚动后可见卡片 {n_ids} 张，新增请求 {len(w.reqs)-n0}")
        for r in w.since(n0)[-3:]:
            print(f"      [{r['m']}] {r['u'].split('?')[0]}")
    print("\n--- 键盘 End / PageDown 试试 ---")
    s.page.keyboard.press("End")
    time.sleep(1.5)
    print("   可见卡片:", s.page.evaluate("""() =>
      [...document.querySelectorAll('a[href*="/video/"]')].filter(e => !!(e.offsetParent||e.getClientRects().length)).length"""))


def probe_video_page(s, w, aid):
    """打开视频详情页，dump 操作栏里的收藏相关控件（不点任何东西）。"""
    url = f"https://www.douyin.com/video/{aid}"
    print(f">>> 打开 {url}")
    s.page.goto(url, wait_until="domcontentloaded")
    time.sleep(8)
    print("   当前地址:", s.page.url)
    print("\n--- 操作栏控件（收藏/合辑/更多 等）---")
    print(s.page.evaluate("""() => {
      const vis = e => !!(e.offsetParent || e.getClientRects().length);
      const cls = e => String(e.className && e.className.baseVal !== undefined ? e.className.baseVal : e.className).slice(0, 44);
      return [...document.querySelectorAll('button,[title],[aria-label],span,div,svg,use')].filter(vis)
        .map(e => ({tag: e.tagName, cls: cls(e), title: e.getAttribute && e.getAttribute('title'),
                    aria: e.getAttribute && e.getAttribute('aria-label'),
                    txt: (e.innerText || '').trim().slice(0, 12)}))
        .filter(x => x.title || x.aria || /收藏|夹|合辑|移入/.test(x.txt) || x.tag === 'BUTTON')
        .slice(0, 30)
        .map(x => `  ${x.tag.padEnd(6)} ${x.cls.padEnd(44)} t=${JSON.stringify(x.txt)} title=${JSON.stringify(x.title)} aria=${JSON.stringify(x.aria)}`)
        .join('\\n');
    }"""))
    print("\n--- 页面里出现「收藏到收藏夹/选择收藏夹」类文案 ---")
    print(s.page.evaluate("""() => {
      const out = [];
      for (const el of document.querySelectorAll('div,span')) {
        const t = (el.innerText || '').trim();
        if (t && t.length < 90 && /收藏视频到|选择收藏夹|收藏到/.test(t))
          out.push(`  vis=${!!(el.offsetParent||el.getClientRects().length)} ${JSON.stringify(t.slice(0,70))}`);
      }
      return out.slice(-8).join('\\n') || '  （无）';
    }"""))


def probe2(s, w, aid):
    """两件事一次问清：① 弹窗滚动到底能不能加载更多 ② 视频页有没有「收藏到收藏夹」入口。"""
    from douyin_write import open_folder_tab, open_folder  # noqa
    print("### ① 收藏夹弹窗的滚动行为")
    open_folder_tab(s, w)
    open_folder(s, w, "2023")
    s.page.evaluate(CLICK_BY_TEXT, ADD_VIDEO_BTN)
    time.sleep(5)
    n0 = len(w.reqs)
    for i in range(4):
        before = s.page.evaluate("""() => {
          const el = [...document.querySelectorAll('div')]
            .filter(e => /(auto|scroll)/.test(getComputedStyle(e).overflowY) && e.scrollHeight > e.clientHeight + 20)
            .sort((a,b) => b.scrollHeight - a.scrollHeight)[0];
          return el ? {top: el.scrollTop, h: el.scrollHeight, ch: el.clientHeight} : null;
        }""")
        # A: JS 直接设 scrollTop 到底
        js = s.page.evaluate("""() => {
          const el = [...document.querySelectorAll('div')]
            .filter(e => /(auto|scroll)/.test(getComputedStyle(e).overflowY) && e.scrollHeight > e.clientHeight + 20)
            .sort((a,b) => b.scrollHeight - a.scrollHeight)[0];
          if (!el) return null;
          el.scrollTop = el.scrollHeight;
          return {top: el.scrollTop, h: el.scrollHeight};
        }""")
        time.sleep(1.5)
        # B: 真实滚轮
        s.page.mouse.move(650, 450)
        s.page.mouse.wheel(0, 1500)
        time.sleep(1.5)
        after = s.page.evaluate("""() => {
          const el = [...document.querySelectorAll('div')]
            .filter(e => /(auto|scroll)/.test(getComputedStyle(e).overflowY) && e.scrollHeight > e.clientHeight + 20)
            .sort((a,b) => b.scrollHeight - a.scrollHeight)[0];
          return el ? {top: el.scrollTop, h: el.scrollHeight, ch: el.clientHeight} : null;
        }""")
        ids = set(ui_visible_ids(s)) if False else set(s.page.evaluate("""() => {
          const vis = e => !!(e.offsetParent || e.getClientRects().length);
          return [...document.querySelectorAll('a[href*="/video/"]')].filter(vis)
            .map(a => ((a.getAttribute('href')||'').match(/video\\/(\\d+)/)||[])[1]).filter(Boolean);
        }"""))
        print(f"   轮 {i+1}: 滚前 {before} -> JS到底 {js} -> 滚轮后 {after}; 卡片 {len(ids)}; 新增请求 {len(w.reqs)-n0}")
        for r in w.since(max(n0, len(w.reqs)-2))[:2]:
            print(f"      新请求 [{r['m']}] {r['u'].split('?')[0]}")

    print("\n### ② 视频页操作栏结构")
    s.page.goto(f"https://www.douyin.com/video/{aid}", wait_until="domcontentloaded")
    time.sleep(8)
    print(s.page.evaluate("""() => {
      const vis = e => !!(e.offsetParent || e.getClientRects().length);
      // 找右侧操作栏：包含多个 svg 的窄列
      const cands = [...document.querySelectorAll('div')].filter(vis)
        .filter(e => e.querySelectorAll('svg').length >= 3 && e.clientWidth < 340 && e.clientHeight < 700)
        .sort((a,b) => b.querySelectorAll('svg').length - a.querySelectorAll('svg').length).slice(0, 3);
      return cands.map(e => {
        const r = e.getBoundingClientRect();
        const icons = [...e.querySelectorAll('svg')].map(sv => {
          const p = sv.parentElement;
          return `      svg cls=${String(sv.getAttribute('class')||'').slice(0,30)} parent=${String(p.className||'').slice(0,34)} ptxt=${JSON.stringify((p.innerText||'').trim().slice(0,10))}`;
        }).join('\\n');
        return `  container cls=${String(e.className).slice(0,40)} rect=[${Math.round(r.x)},${Math.round(r.y)},${Math.round(r.width)},${Math.round(r.height)}]\\n${icons}`;
      }).join('\\n');
    }"""))
    print("\n   页面里所有含「收藏」文本的可见元素：")
    print(s.page.evaluate("""() => {
      const vis = e => !!(e.offsetParent || e.getClientRects().length);
      return [...document.querySelectorAll('*')].filter(vis)
        .filter(e => e.children.length === 0 && /收藏/.test(e.textContent || ''))
        .slice(0, 10).map(e => `      ${e.tagName} cls=${String(e.className).slice(0,40)} ${JSON.stringify((e.textContent||'').trim().slice(0,20))}`).join('\\n') || '      （没有）';
    }"""))


def probe_signer(s, w):
    """找页面里的签名函数（a_bogus 生成器）。找到就能自己签、走 HTTP 批量写。"""
    print("### 全局对象里跟签名相关的名字")
    print(s.page.evaluate("""() => {
      const out = [];
      for (const k of Object.keys(window)) {
        if (!/sign|bogus|acrawler|sdk|encrypt|crypt|webmssdk|byted|frontier/i.test(k)) continue;
        let d = typeof window[k];
        try {
          if (d === 'object' && window[k]) d += ':' + Object.keys(window[k]).slice(0, 10).join(',');
          if (d === 'function') d += ':' + String(window[k]).slice(0, 120);
        } catch (e) { d += '(err)'; }
        out.push('  ' + k + ' = ' + d);
      }
      return out.join('\\n') || '  （没有）';
    }"""))
    print("\n### 逐个试常见签名入口")
    print(s.page.evaluate("""() => {
      const tries = [
        ['window.byted_acrawler', () => window.byted_acrawler],
        ['byted_acrawler.sign', () => window.byted_acrawler && window.byted_acrawler.sign],
        ['byted_acrawler.frontierSign', () => window.byted_acrawler && window.byted_acrawler.frontierSign],
        ['window._0x... 类', () => Object.keys(window).filter(k => /^_0x/.test(k)).length],
        ['window.sign', () => window.sign],
        ['window.a_bogus', () => window.a_bogus],
      ];
      return tries.map(([n, f]) => { try { const v = f(); return '  ' + n + ' -> ' + typeof v + (typeof v === 'function' ? ' | ' + String(v).slice(0, 100) : ''); } catch (e) { return '  ' + n + ' -> ERR ' + e.message.slice(0, 50); } }).join('\\n');
    }"""))


BUNDLE_SEARCH = """
async (needle) => {
  const urls = [...document.querySelectorAll('script[src]')].map(s => s.src);
  const seen = new Set();
  const hits = [];
  const tried = [];
  for (const u of urls) {
    if (seen.has(u)) continue;
    seen.add(u);
    try {
      const r = await fetch(u);
      const t = await r.text();
      tried.push(u.split('/').pop() + '(' + (t.length/1024|0) + 'KB)');
      let i = -1, n = 0;
      while ((i = t.indexOf(needle, i + 1)) !== -1 && n < 4) {
        n++;
        hits.push({file: u.split('/').pop(), ctx: t.slice(Math.max(0, i - 500), i + 300)});
      }
    } catch (e) {
      tried.push(u.split('/').pop() + ' ERR ' + String(e).slice(0, 40));
    }
  }
  return {tried, hits};
}
"""


def bundle_search(s, needle):
    print(f"\n>>> 在页面已加载的 JS 里搜 {needle!r}")
    res = s.page.evaluate(BUNDLE_SEARCH, needle)
    print("   扫过的脚本:", ", ".join(res["tried"])[:600])
    print(f"   命中 {len(res['hits'])} 处")
    for h in res["hits"]:
        print(f"\n   --- {h['file']} ---")
        ctx = h["ctx"].replace("\\n", " ")
        for i in range(0, len(ctx), 150):
            print("     ", ctx[i:i + 150])


def main():
    LOG.mkdir(parents=True, exist_ok=True)
    args = sys.argv[1:]
    cmd = args[0] if args else "folders"
    names = args[1:]

    with DouyinSession(headless=False) as s:
        s.assert_logged_in("开始前检查")
        w = Watch(s.page)
        s.page.goto(FAVORITE_URL, wait_until="domcontentloaded")
        time.sleep(8)

        if cmd == "folders":
            mark = len(w.resps)
            open_folder_tab(s, w)
            url, obj = w.read("/collects/list", since=mark)
            print(f"\n--- 收藏夹接口 {url.split('?')[0] if url else '（没读到）'}")
            if obj:
                print("   total_number =", obj.get("total_number"))
                raw = (obj.get("collects_list") or [])
                if raw:
                    print("   第一个夹的完整字段（找计数字段名）:")
                    print("     ", json.dumps(raw[0], ensure_ascii=False)[:700])
                for c in folders_of(obj):
                    print("   ", json.dumps(c, ensure_ascii=False))
            txt = s.page.evaluate("() => document.body.innerText")
            print(">>> DOM 出现「暂无收藏夹」:", "暂无收藏夹" in txt)

        elif cmd == "create":
            if not names:
                print("用法: douyin_write.py create 2023 2024 ...")
                return
            mark = len(w.resps)
            open_folder_tab(s, w)
            for n in names:
                make_folder(s, w, n)
                time.sleep(2)
            s.page.reload(wait_until="domcontentloaded")
            time.sleep(7)
            open_folder_tab(s, w)
            url, obj = w.read("/collects/list", since=mark, timeout=30)
            print("\n--- 建夹后核对")
            for c in folders_of(obj):
                print("   ", json.dumps(c, ensure_ascii=False))

        elif cmd == "card":
            dump_card_buttons(s)

        elif cmd == "bundle":
            needle = names[0] if names else "collects/maintain"
            bundle_search(s, needle)

        elif cmd == "open":
            open_folder_tab(s, w)
            open_folder(s, w, names[0] if names else "2023")

        elif cmd == "addopen":
            open_add_modal(s, w, names[0] if names else "2023")

        elif cmd == "add":
            if len(names) < 2:
                print("用法: douyin_write.py add <夹名> <aweme_id>")
                return
            add_video(s, w, names[0], names[1])

        elif cmd == "picker":
            probe_picker(s, w)

        elif cmd == "vp":
            probe_video_page(s, w, names[0] if names else "7206176532316884236")

        elif cmd == "signer":
            probe_signer(s, w)

        elif cmd == "probe2":
            probe2(s, w, names[0] if names else "7206176532316884236")

        else:
            print(__doc__)

    if w.reqs:
        (LOG / f"{cmd}_{time.strftime('%H%M%S')}.json").write_text(
            json.dumps(w.reqs, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"\n>>> 请求已落盘 {LOG}")


if __name__ == "__main__":
    main()
