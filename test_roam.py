# -*- coding: utf-8 -*-
"""验「漫游」模式（apply_roam_mode.py 的产物）。

分两段：
  A 数据级（把 playMedia 换成记录器，不碰网络）—— 随机不重复 / 网格跟着跳批 /
    ← 回到刚才那条 / 一轮走完自动开第二轮 / 坏条不进池子 / 顺序模式没被改坏。
  B 真播放（解析服务在跑时）—— 漫游下播完自动接**预载好的那一条**（这是漫游的关键不变式：
    预载的必须就是真播的，否则预载白做），状态行带「漫游 · 第 N 轮」。

用法：venv\\Scripts\\python.exe test_roam.py
"""
import json
import sys
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

from bridge_test_util import launch

PAGE = Path(__file__).resolve().parent / "douyin_data" / "Bridge.html"
RESOLVER = "http://127.0.0.1:9021"

fails = []

JS_LABEL = '''() => [playMode, (document.querySelector('#iMode button[aria-pressed="true"]')||{}).textContent]'''


def ck(name, cond, extra=""):
    print(("  OK   " if cond else "  FAIL ") + name + (("  <- " + str(extra)) if extra else ""))
    if not cond:
        fails.append(name)


def resolver_up():
    try:
        with urllib.request.urlopen(RESOLVER + "/ping", timeout=2) as r:
            return json.load(r).get("ok") is True
    except Exception:
        return False


with sync_playwright() as pw:
    b = launch(pw, headless=True)
    pg = b.new_page(viewport={"width": 1536, "height": 864})
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.goto(PAGE.as_uri())
    pg.wait_for_load_state("load")
    time.sleep(0.8)

    print("\n== A. 数据级（playMedia 换成记录器）==")
    # 把真正的播放换掉：只记录「谁被播了」，这样测导航逻辑不需要网络
    pg.evaluate("""() => {
      window.__log = [];
      playMedia = (id) => { window.__log.push(id); };
    }""")

    # --- 模式循环：顺序 -> 循环 -> 漫游 -> 顺序 ---
    labels = []
    for _ in range(4):
        labels.append(pg.evaluate(JS_LABEL))
        pg.evaluate("cycleMode()")
    ck("L 键循环三态并回到顺序",
       [x[0] for x in labels] == ["seq", "loop", "roam", "seq"], [x[0] for x in labels])
    ck("分段控件高亮跟着模式走", labels[2][1] == "漫游", labels[2][1])

    # --- 顺序模式没被改坏（回归）：下一条就是批内下一条（用批次里的池子比，别拿 DATA 顺序比）---
    seq_run = pg.evaluate("""() => {
      setMode('seq');
      setBatch(1);                                 // 让可见池就是第 1 批（26 条），头尾都有邻居
      const pool = batchItems(1);
      const a = pool[0].aweme_id, b2 = pool[1].aweme_id, last = pool[pool.length - 1].aweme_id;
      return {n: pool.length, a: a, b: b2, last: last,
              nx: (nextForPlay(a) || {}).id, pv: (prevForPlay(b2) || {}).id,
              pv0: (prevForPlay(a) || {}).id, want0: lastIdOf(0), end: nextForPlay(last)};
    }""")
    ck("顺序模式：下一条仍是批内下一条",
       seq_run["nx"] == seq_run["b"] and seq_run["pv"] == seq_run["a"], seq_run)
    ck("顺序模式：批首的「上一条」仍接上一批的最后一条",
       seq_run["pv0"] == seq_run["want0"], seq_run)
    ck("顺序模式：批末的「下一条」仍接下一批的第一条",
       seq_run["end"] and seq_run["end"].get("batch") == 2 and seq_run["end"].get("crossed"), seq_run["end"])

    # --- 漫游：连走 20 步，不重复 / 都在本标签 / 网格跟上批次 ---
    roam = pg.evaluate("""() => {
      setMode('roam');
      const all = new Set(DATA.fav.map(d => d.aweme_id));
      const first = DATA.fav[0].aweme_id;
      openPlay(first);
      const seq = [first];
      const bad = [];
      for (let i = 0; i < 20; i++) {
        stepPlay(1);
        const id = playId;
        seq.push(id);
        if (!all.has(id)) bad.push('不在收藏库里:' + id);
        if (ST.fav.batch !== roamBatchOf(id)) bad.push('网格没跟上批次:' + id);
        if (seq.indexOf(id) !== seq.length - 1) bad.push('重复抽到:' + id);
      }
      const batches = new Set(seq.map(id => roamBatchOf(id)));
      return {n: seq.length, uniq: new Set(seq).size, bad: bad, batches: batches.size,
              played: window.__log.length, round: roamRound, seen: roamSeen.size};
    }""")
    ck("漫游 21 条（1 + 20 步）全不重复", roam["n"] == 21 and roam["uniq"] == 21, roam)
    ck("抽到的都在本标签、网格跟着跳到那一批", roam["bad"] == [], roam["bad"])
    ck("真的跨批跳了（不只是在本批里换）", roam["batches"] > 1, roam["batches"])
    ck("每步都真播了一条", roam["played"] == 21, roam["played"])
    ck("第一轮还在走（没提前重开）", roam["round"] == 1, roam["round"])

    # --- ← 回到刚才那条（不是又随机一条）---
    back = pg.evaluate("""() => {
      const hist = roamHist.slice(-4);
      const cur = hist[hist.length - 1];
      stepPlay(-1);
      return {want: hist[hist.length - 2], got: playId, again: (stepPlay(-1), playId),
              want2: hist[hist.length - 3]};
    }""")
    ck("← 回到刚才那条", back["got"] == back["want"], back)
    ck("再按一次 ← 继续往回走", back["again"] == back["want2"], back)

    # --- 一轮走完自动开第二轮（用只有 4 条的回收站测）---
    rnd = pg.evaluate("""() => {
      document.querySelector("#tabs .tab[data-tab='bin']").click();
      setMode('roam');
      const pool = DATA.bin.map(d => d.aweme_id);
      openPlay(pool[0]);
      const played = [playId];
      let guard = 0;
      // 上限得跟着池子走：回收站是「被动累积」的，条目会长（2026-11-09 涨到 14 条，
      // 写死的 12 步就再也走不完一轮了 —— 断言红在那儿，其实功能是好的）。
      while (roamRound === 1 && guard++ <= pool.length) { stepPlay(1); played.push(playId); }
      return {pool: pool.length, len: played.length, uniqAll: new Set(played).size,
              inPool: played.every(x => pool.indexOf(x) >= 0), round: roamRound,
              next: roamNext && roamNext.id,
              nextInPool: !!(roamNext && pool.indexOf(roamNext.id) >= 0)};
    }""")
    # 别用 played 的**次数**断言：进漫游前 openPlay 的那条也记在里面，
    # 计数会多 1。一轮走完的语义是「池子里每条都被抽到一次，然后轮次推进」。
    ck("漫游第一轮把这一批每条播一次（不重复、走完就进第 2 轮）",
       rnd["uniqAll"] == rnd["pool"] and rnd["inPool"] and rnd["round"] == 2, rnd)
    ck("抽到的都在本池子里", rnd["inPool"], rnd)
    ck("一轮走完 → 自动开第 2 轮（轮次 +1、接着抽本池子里那条）",
       rnd["round"] == 2 and rnd["nextInPool"], {"round": rnd["round"], "next": rnd["next"]})

    # --- 坏条不进池子；全是坏的就返回 null ---
    stub = pg.evaluate("""() => {
      setMode('roam');
      const ids = DATA.bin.map(d => d.aweme_id);
      const originalBad = new Set(badIds);
      // 留两条好的、其余标坏：验证「坏的不进池子、抽到的是另一条好的」。
      // （别把池子缩到只剩当前这一条 —— 那时返回 null 是对的，验不出「排除坏条」）
      ids.slice(2).forEach(markBad);
      roamNext = null; roamSeen = new Set();
      const t = ids.length >= 2 ? nextForPlay(ids[0]) : null;
      ids.forEach(markBad);                        // 现在全坏了
      roamNext = null; roamSeen = new Set();
      const t2 = nextForPlay(ids[0]);
      badIds = originalBad;
      roamNext = null; roamSeen = new Set();
      return {n: ids.length, only: t && t.id, want: ids.length >= 2 ? ids[1] : null, none: t2};
    }""")
    if stub["n"] < 2:
        print("  ... 回收站只有 %d 条，跳过「坏条不进池子」（被动累积，攒够了再验）" % stub["n"])
    else:
        ck("坏条目不进池子（只留两条好的 → 抽到的是另一条）", stub["only"] == stub["want"], stub)
    ck("全是坏的 → 不返回任何东西（页面自己报一句）", stub["none"] is None, stub)

    # --- 搜索态：只在你筛出来的结果里随机 ---
    sch = pg.evaluate("""() => {
      setMode('roam');
      function findQ(){
        const freq = {};
        for (const d of (DATA[tab] || [])) {
          if (d.author) freq[d.author] = (freq[d.author] || 0) + 1;
          const m = (d.desc || '').match(/#([^\\s#]+)/g) || [];
          for (const t of m) freq[t] = (freq[t] || 0) + 1;
        }
        const cands = Object.keys(freq).sort((a, b) => freq[b] - freq[a]).slice(0, 40);
        for (const c of cands) { const h = hitAll(c); if (h.length >= 2 && h.length <= 200) return c; }
        return null;
      }
      let q = findQ();
      if (!q) { document.querySelector("#tabs .tab[data-tab='like']").click(); setMode('roam'); q = findQ(); }
      if (!q) return {q: null};
      const box = document.getElementById('search');
      box.value = q; box.dispatchEvent(new Event('input'));
      const hitSet = new Set(visible().map(d => d.aweme_id));
      const ok = [];
      for (let i = 0; i < 5; i++) { stepPlay(1); ok.push(hitSet.has(playId)); }
      const qAfter = ST[tab].q;
      box.value = ''; box.dispatchEvent(new Event('input'));
      return {tab: tab, q: q, qAfter: qAfter, hits: hitSet.size, ok: ok};
    }""")
    ck("搜索态只在命中结果里随机", bool(sch["q"]) and len(sch.get("ok") or []) == 5 and all(sch["ok"]), sch)
    ck("漫游跨批时不会把搜索词清掉（setBatch 会清，所以搜索态不切批）",
       sch.get("qAfter") == sch.get("q"), sch)

    # --- 离开漫游：随机的下一条不该带进顺序模式 ---
    leave = pg.evaluate("""() => { setMode('roam'); const a = DATA.fav[3].aweme_id; openPlay(a);
      nextForPlay(a); setMode('seq'); return roamNext; }""")
    ck("离开漫游后 roamNext 清空（不污染顺序模式）", leave is None, leave)

    ck("A 段没有 JS 报错", not errs, errs[:2])

    print("\n== B. 真播放（解析服务 %s）==" % ("在" if resolver_up() else "不在"))
    if resolver_up():
        pg2 = b.new_page(viewport={"width": 1536, "height": 864})
        errs2 = []
        pg2.on("pageerror", lambda e: errs2.append(str(e)))
        pg2.goto(PAGE.as_uri())
        pg2.wait_for_load_state("load")
        time.sleep(0.8)

        first = pg2.evaluate("() => { setMode('roam'); const id = DATA.fav[0].aweme_id; openPlay(id); return id; }")

        def wait_for(expr, secs=30, step=0.25):
            t0 = time.time()
            while time.time() - t0 < secs:
                if pg2.evaluate(expr):
                    return True
                time.sleep(step)
            return False

        ok_play = wait_for("() => { const v = document.querySelector('#play video'); "
                           "return !!v && v.readyState >= 2; }")
        ck("漫游下点一条就播（直链 <video> 出画面）", ok_play)
        ck("下一条被提前抽好并预载", wait_for("() => !!roamNext && !!preFwd", 25),
           pg2.evaluate("() => [roamNext && roamNext.id, preFwd && preFwd.id]"))
        stat = pg2.evaluate("document.getElementById('plstat').textContent")
        ck("状态行单独一行写着「漫游 · 第 1 轮」",
           "漫游 · 第 1 轮" in stat.split("\n")[-1], stat)

        want = pg2.evaluate("() => roamNext.id")
        pg2.evaluate("onEnded()")                     # 模拟播完
        ck("播完自动接的**就是预载好的那条**（漫游的关键不变式）",
           wait_for("() => playId === '" + want + "'", 12),
           {"want": want, "got": pg2.evaluate("playId")})
        follow = pg2.evaluate("() => ({id: playId, batch: ST.fav.batch, b: roamBatchOf(playId), "
                              "inLib: DATA.fav.some(d => d.aweme_id === playId)})")
        ck("接上的那条也真出画面了", wait_for("() => { const v = document.querySelector('#play video'); "
                                             "return !!v && v.readyState >= 2; }", 25))
        ck("网格/批次跟着跳到它那一批", follow["batch"] == follow["b"] and follow["inLib"], follow)

        # 真鼠标点右栏「播完 →」按钮：循环三态（键盘 L 已在 A 段验过）
        # 此刻是漫游，所以点三下 = 漫游 → 顺序 → 循环 → 漫游（正好一整圈）
        clicks = []
        for m in ("seq", "loop", "roam"):      # 分段控件：点谁就是谁（旧版单按钮是循环一格）
            pg2.click('#iMode button[data-mode="%s"]' % m)
            time.sleep(0.2)
            clicks.append(pg2.evaluate(JS_LABEL))
        ck("真鼠标点「播完 →」按钮能循环三态并回到漫游",
           [c[0] for c in clicks] == ["seq", "loop", "roam"], clicks)
        ck("分段控件逐次高亮", [c[1] for c in clicks] == ["顺序", "循环", "漫游"], clicks)
        ck("回到漫游后预载照旧在（模式切完得等解析回来）",
           wait_for("() => playMode === 'roam' && !!preFwd && !!roamNext", 12),
           pg2.evaluate("() => [playMode, !!preFwd, !!roamNext]"))
        ck("B 段没有 JS 报错", not errs2, errs2[:2])
    else:
        print("  ... 解析服务没在跑，跳过 B 段（先起 play_resolve.py 再跑）")

    b.close()

print()
print("FAILED: %s" % (fails or "无，全部通过"))
sys.exit(1 if fails else 0)
