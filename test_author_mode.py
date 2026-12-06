# -*- coding: utf-8 -*-
"""验「作者模式」（docs/adr/0001、0002）。

全数据级：把 playMedia / ensurePreload 换成桩，不碰网络、不碰解析服务。
断言：
  1. 点右栏作者行 → 进作者模式：池子 = 同一个 author_uid 的喜欢∪收藏（去重），名字只做显示
  2. 池子跨批：列表里能看到别的批次的条目，但点它**不切批**、nextForPlay **不接下一批**
  3. 播完模式继承进去（作者模式下按 L 换了，退出来还原成进去前的那个）
  4. Esc 一次：整套还原 —— 播完模式、焦点、正在播的那条都回到进去之前
  5. 漫游池也缩到 TA：连走几步都不会跑到别人身上
  6. 0 条空态：author_uid 缺失的条目 → 「库里没有 TA 的作品」+ 抖音搜索页链接
  7. 关播放层（✕ / closePlay）也离开作者模式，不残留

用法：venv\\Scripts\\python.exe test_author_mode.py
"""
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

from bridge_test_util import launch

PAGE = Path(__file__).resolve().parent / 'douyin_data' / 'Bridge.html'
fails = []


def ck(name, cond, extra=""):
    print(("  OK   " if cond else "  FAIL ") + name + (("  <- " + str(extra)) if extra else ""))
    if not cond:
        fails.append(name)


STUB = """() => {
  window.__played = [];
  playMedia = (id) => { window.__played.push(id); };
  ensurePreload = () => {};
  clearPreload = () => {};
}"""

with sync_playwright() as pw:
    b = launch(pw, headless=True)
    pg = b.new_page(viewport={"width": 1536, "height": 864})
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.goto(PAGE.as_uri())
    pg.wait_for_load_state("load")
    time.sleep(0.8)
    pg.evaluate(STUB)

    # 找一个"作品最多"的 uid，作为被测作者
    target = pg.evaluate("""() => {
      const cnt = {};
      for (const t of ['like','fav']) for (const d of (DATA[t]||[])) {
        if (!d.author_uid) continue;
        (cnt[d.author_uid] = cnt[d.author_uid] || []).push(d);
      }
      let best = null;
      for (const uid of Object.keys(cnt)) if (!best || cnt[uid].length > cnt[best].length) best = uid;
      const items = cnt[best];
      const ids = [...new Set(items.map(d => d.aweme_id))];
      const batches = [...new Set(items.map(d => d.batch))];
      return {uid: best, n: ids.length, name: items[0].author, first: ids[0],
              nameOfFirst: items[0].author, batches: batches.length};
    }""")
    print("被测作者：{} 条作品（{} 个批次）uid={}".format(target["n"], target["batches"], target["uid"]))
    ck("数据里能按 author_uid 分组（作者池有东西可看）", target["n"] >= 2, target)

    # ---- 1. 点作者行 → 进作者模式 ----
    print("\n== 1. 点作者行进入作者模式 ==")
    before = pg.evaluate("""(id) => {
      setTab('like');
      setBatch(0);
      setMode('seq');
      openPlay(id);
      return {batch: ST[tab].batch, playId: playId, mode: playMode,
              row: document.getElementById('plmeta').textContent,
              hidden: document.getElementById('pauth').hidden};
    }""", target["first"])
    ck("进之前：作者面板是藏着的", before["hidden"] is True, before)
    pg.click("#plmeta")
    after = pg.evaluate("""() => {
      const rows = document.querySelectorAll('#pauth .arow');
      return {on: !!authorMode, n: authorMode ? authorMode.list.length : -1,
              rows: rows.length, hidden: document.getElementById('pauth').hidden,
              row: document.getElementById('plmeta').textContent,
              name: authorMode ? authorMode.name : '',
              stat: document.getElementById('plstat').textContent};
    }""")
    ck("进了作者模式", after["on"] is True, after)
    ck("池子条数 = 该 uid 的库内去重条数", after["n"] == target["n"], [after["n"], target["n"]])
    ck("右栏列表渲染出同样多的行", after["rows"] == target["n"], after["rows"])
    ck("面板现身", after["hidden"] is False, after)
    ck("作者行变成返回入口（← 开头、带条数）",
       after["row"].startswith("← ") and "条" in after["row"], after["row"])
    ck("显示名取的是 author 字段（不是 uid）", after["name"] == target["name"], after["name"])
    ck("状态行常驻「作者模式 · Esc 返回」", "作者模式" in after["stat"], after["stat"])

    # ---- 2. 池子跨批：点别批的条目也不切批，nextForPlay 不接下一批 ----
    print("\n== 2. 跨批：不切批、不接下一批 ==")
    cross = pg.evaluate("""() => {
      const before = ST[tab].batch;
      const list = authorMode.list;
      const other = list.find(d => d.batch !== (BATCHES[tab][before] || {}).name);
      const jumped = other ? other.aweme_id : null;
      if (jumped) gotoPlay({id: jumped, batch: ST[tab].batch});
      const lastId = list[list.length - 1].aweme_id;
      return {before: before, after: ST[tab].batch, jumped: jumped,
              playing: playId, nxt: nextForPlay(lastId), prv: prevForPlay(list[0].aweme_id)};
    }""")
    ck("作者池里确实有条目属于别的批次（不然这条断言没意义）", cross["jumped"] is not None, cross)
    ck("点别批的条目，网格批次原地不动", cross["before"] == cross["after"], cross)
    ck("池子最后一条的「下一条」= null（不接下一批）", cross["nxt"] is None, cross["nxt"])
    ck("池子第一条的「上一条」= null（不往上一批退）", cross["prv"] is None, cross["prv"])

    # ---- 2b. 真鼠标点列表行 ----
    print("\n== 2b. 真鼠标点列表行 ==")
    want = pg.evaluate("() => document.querySelectorAll('#pauth .arow')[1].dataset.id")
    pg.click("#pauth .arow:nth-child(3)")     # 第 1 个子元素是 .ahead 标题，所以 nth-child(3) = 第 2 行
    time.sleep(0.15)
    clicked = pg.evaluate("""() => ({id: playId,
      on: (document.querySelector('#pauth .arow.on') || {}).dataset
            ? document.querySelector('#pauth .arow.on').dataset.id : ''})""")
    ck("点列表第 2 行就播它", clicked["id"] == want, [clicked, want])
    ck("高亮跟着跳到那一行", clicked["on"] == want, clicked)

    # ---- 3. 播完模式继承进去、退出还原 ----
    print("\n== 3. 播完模式：继承进去，退出还原 ==")
    mode = pg.evaluate("""() => {
      setMode('loop');
      const inMode = playMode;
      cycleMode();                       // 作者模式下换成「漫游」
      const changed = playMode;
      return {inMode: inMode, changed: changed};
    }""")
    ck("作者模式下 L 照样能换播完模式", mode["changed"] != mode["inMode"], mode)

    # ---- 4. Esc：整套还原 ----
    print("\n== 4. Esc 一次退回之前的模式 ==")
    pg.keyboard.press("Escape")
    time.sleep(0.15)
    back = pg.evaluate("""() => ({
      on: !!authorMode, playId: playId, mode: playMode,
      batch: ST[tab].batch, rows: document.querySelectorAll('#pauth .arow').length,
      hidden: document.getElementById('pauth').hidden,
      row: document.getElementById('plmeta').textContent,
      focus: ST[tab].focus})""")
    ck("退出了作者模式", back["on"] is False, back)
    ck("播完模式还原成进去之前的那个（不是里面改成 roam）",
       back["mode"] == before["mode"] and back["mode"] != mode["changed"],
       [back["mode"], before["mode"], mode["changed"]])
    ck("正在播的那条回到进去之前", back["playId"] == before["playId"], [back["playId"], before["playId"]])
    ck("批次还是原来那个", back["batch"] == before["batch"], back)
    ck("面板收起、行清空", back["hidden"] is True and back["rows"] == 0, back)
    ck("作者行还原成「作者 · ♥ n」", "♥" in back["row"] and back["row"].startswith("← ") is False, back["row"])

    # ---- 5. 漫游池缩到 TA ----
    print("\n== 5. 漫游也只在 TA 的作品里抽 ==")
    roam = pg.evaluate("""(id) => {
      setTab('like'); setMode('seq'); openPlay(id);
      document.getElementById('plmeta').click();       // 进作者模式
      setMode('roam');
      const pool = new Set(authorMode.list.map(d => d.aweme_id));
      const seen = [];
      for (let i = 0; i < 6; i++) { stepPlay(1); seen.push(playId); }
      return {n: authorMode.list.length, outside: seen.filter(x => !pool.has(x)), seen: seen,
              poolSize: roamPool().length};
    }""", target["first"])
    ck("漫游池 = 作者池", roam["poolSize"] == roam["n"], [roam["poolSize"], roam["n"]])
    ck("连走 6 步都没跑到别人身上", roam["outside"] == [], roam)

    # ---- 6. 空态（author_uid 缺失） ----
    print("\n== 6. 0 条空态 ==")
    empty = pg.evaluate("""(id) => {
      exitAuthorMode();
      const d = itemOf(id);
      const keep = d.author_uid;
      d.author_uid = '';                       // 模拟老条目 / uid 对不上
      openPlay(id);
      document.getElementById('plmeta').click();
      const box = document.getElementById('pauth');
      const a = box.querySelector('a');
      const out = {on: !!authorMode, empty: authorMode ? authorMode.empty : null,
                   text: box.textContent, href: a ? a.getAttribute('href') : ''};
      exitAuthorMode(); d.author_uid = keep;
      return out;
    }""", target["first"])
    ck("uid 对不上时仍进得去作者模式，但池子是空的", empty["on"] is True and empty["empty"] is True, empty)
    ck("空态文案对", "库里没有 TA 的作品" in empty["text"], empty["text"])
    ck("给的是抖音搜索页（库里没有 sec_uid，拼不出主页）",
       empty["href"].startswith("https://www.douyin.com/search/") and "type=user" in empty["href"],
       empty["href"])

    # ---- 7. 关播放层也离开作者模式 ----
    print("\n== 7. closePlay 不残留作者模式 ==")
    close = pg.evaluate("""(id) => {
      setTab('like'); openPlay(id);
      document.getElementById('plmeta').click();
      const wasOn = !!authorMode;
      closePlay();
      return {wasOn: wasOn, on: !!authorMode, rows: document.querySelectorAll('#pauth .arow').length};
    }""", target["first"])
    ck("关播放层后作者模式没了", close["wasOn"] is True and close["on"] is False, close)
    ck("右栏列表也清空了", close["rows"] == 0, close)

    ck("全程零 pageerror", errs == [], errs)
    b.close()

print("\n" + ("ALL GREEN" if not fails else "FAILED: " + ", ".join(fails)))
raise SystemExit(0 if not fails else 1)
