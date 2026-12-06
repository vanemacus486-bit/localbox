/**
 * dsp-decorate.js — DSH 设置面板结构装饰层
 *
 * 只做 DOM 层的「搬家 + 插桩」，不改 React 状态，不碰任何 DSH 内部 store：
 *   1. 把面板原本的 header（打开配置文件 + 关闭）搬进新建的全宽顶栏
 *   2. 顶栏里加「搜索设置」输入框和「展开」按钮
 *   3. 左栏按分区归组，插入分组小标题
 *   4. 右侧内容包成卡片：卡片标题 / 说明 / 作用域脚注
 *
 * 全部操作幂等：面板重开、切换分区、语言变化都会 reconcile 一遍。
 */
(function (root) {
  "use strict";

  const MARK = "data-dsp";
  const LS_WIDE = "dsh-settings-pro:wide";

  /* ---------- 分区归类 ---------- */
  // 按导航文案归类，zh / en 都覆盖；认不出的落到「其他」
  const GROUP_RULES = [
    // 本轮执行：这次会话里当场生效的东西
    { group: { zh: "本轮执行", en: "This run" }, match: /^(?!.*(?:日志|log|轨迹)).*(?:会话|session|对话)/i },
    { group: { zh: "本轮执行", en: "This run" }, match: /预设|preset|agent|人设|角色|persona/i },
    { group: { zh: "本轮执行", en: "This run" }, match: /模型|model|provider|通道/i },
    { group: { zh: "本轮执行", en: "This run" }, match: /工具|tool|权限|permission|审批|approval/i },
    { group: { zh: "本轮执行", en: "This run" }, match: /自动化|automat|定时|schedule|子代理|subagent/i },
    // 运行环境
    { group: { zh: "运行环境", en: "Runtime" }, match: /网络|network|代理|proxy|搜索|search/i },
    { group: { zh: "运行环境", en: "Runtime" }, match: /远程|remote|终端|shell|terminal/i },
    { group: { zh: "运行环境", en: "Runtime" }, match: /存储|storage|文件|file/i },
    // 扩展
    { group: { zh: "扩展", en: "Extensions" }, match: /插件|plugin|扩展|extension|market|市场/i },
    // 记录与用量
    { group: { zh: "记录与用量", en: "History & usage" }, match: /日志|log|轨迹|trajectory/i },
    { group: { zh: "记录与用量", en: "History & usage" }, match: /记忆|memory|用量|usage|统计|stat/i },
    // 这台机器
    { group: { zh: "这台机器", en: "This machine" }, match: /账号|account|登录|sign|billing|账单|余额/i },
    { group: { zh: "这台机器", en: "This machine" }, match: /通用|general|版本|version|开发者|developer|外观|theme/i },
  ];
  const GROUP_FALLBACK = { zh: "其他", en: "Other" };
  // 分组固定顺序：跟参考图一致
  const GROUP_SEQUENCE = {
    zh: ["本轮执行", "运行环境", "扩展", "记录与用量", "这台机器", "其他"],
    en: ["This run", "Runtime", "Extensions", "History & usage", "This machine", "Other"],
  };

  /* ---------- 分区说明（卡片副标题） ---------- */
  const DESC_RULES = [
    { match: /^(?!.*(?:日志|log|轨迹)).*(?:会话|session|对话)/i, zh: "当前会话的模型、思考强度与消息管理。", en: "Model, reasoning effort, and message management for this session." },
    { match: /预设|preset|agent|人设/i, zh: "为当前会话与新会话选择 Agent 预设，并管理预设加载的插件。", en: "Pick the agent preset for this and new sessions, and manage the plugins it loads." },
    { match: /模型|model/i, zh: "管理模型服务、接入通道，以及各通道可用的模型。", en: "Manage model services, their credentials, and the models each channel exposes." },
    { match: /工具|tool|权限|permission/i, zh: "选择新会话的默认权限模式与工具可用范围。", en: "Choose the default permission mode and tool surface for new sessions." },
    { match: /自动化|automat|定时|schedule|子代理|subagent/i, zh: "自动化规则与子代理的默认行为。", en: "Automation rules and default subagent behaviour." },
    { match: /网络|network|代理|proxy|搜索|search/i, zh: "网页搜索与网络代理的接入配置。", en: "Web search and network proxy settings." },
    { match: /远程|remote|终端|shell|terminal/i, zh: "远程接入与本地终端的执行限制。", en: "Remote access and local terminal execution limits." },
    { match: /存储|storage|文件|file/i, zh: "工作区文件、会话记录与本地存储的位置。", en: "Where workspace files, session records, and local storage live." },
    { match: /插件|plugin/i, zh: "按功能开关内置插件；每个标签页对应一个插件自己的设置页。", en: "Toggle built-in plugins; each tab is a plugin's own settings page." },
    { match: /日志|log|轨迹|trajectory/i, zh: "会话日志与工具轨迹的记录方式。", en: "How session logs and tool trajectories are recorded." },
    { match: /记忆|memory|用量|usage|统计|stat/i, zh: "记忆条目与用量统计。", en: "Memory entries and usage statistics." },
    { match: /账号|account/i, zh: "登录状态、订阅与平台账单入口。", en: "Sign-in state, subscription, and the platform billing entry." },
    { match: /通用|general/i, zh: "版本信息、开发者工具与配置文件入口。", en: "Version info, developer tools, and the settings document entry." },
  ];

  const COPY = {
    zh: { searchPlaceholder: "搜索设置…", empty: "没有匹配的设置", expand: "展开", collapse: "收起", foot: "本机 · 已保存" },
    en: { searchPlaceholder: "Search settings…", empty: "No matching settings", expand: "Expand", collapse: "Collapse", foot: "This machine · Saved" },
  };

  const isZh = () => /[\u4e00-\u9fa5]/.test(document.documentElement.lang || navigator.language || "zh");
  const copyFor = (lang) => COPY[lang === "en" ? "en" : "zh"];

  const cls = (node) => (node && typeof node.className === "string" ? node.className : "");
  const has = (node, part) => !!node && cls(node).indexOf(part) >= 0;

  /** 在子树里按「类名包含」找第一个 */
  function find(rootNode, part) {
    if (!rootNode) return null;
    const all = rootNode.querySelectorAll("*");
    for (const el of all) if (has(el, part)) return el;
    return null;
  }

  /** 只找直接子元素 */
  function child(parent, part) {
    if (!parent) return null;
    for (const el of parent.children) if (has(el, part)) return el;
    return null;
  }

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function icon(path, size) {
    const ns = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(ns, "svg");
    svg.setAttribute("viewBox", "0 0 16 16");
    svg.setAttribute("width", String(size || 14));
    svg.setAttribute("height", String(size || 14));
    svg.setAttribute("fill", "none");
    svg.setAttribute("stroke", "currentColor");
    svg.setAttribute("stroke-width", "1.3");
    svg.setAttribute("stroke-linecap", "round");
    svg.setAttribute("stroke-linejoin", "round");
    svg.setAttribute("aria-hidden", "true");
    const p = document.createElementNS(ns, "path");
    p.setAttribute("d", path);
    svg.appendChild(p);
    return svg;
  }

  const ICON_SEARCH = "M7.2 12.4a5.2 5.2 0 1 0 0-10.4 5.2 5.2 0 0 0 0 10.4Zm3.8-1.4 3.4 3.4";
  const ICON_EXPAND = "M6 2.5H3.2A.7.7 0 0 0 2.5 3.2V6M10 2.5h2.8a.7.7 0 0 1 .7.7V6M6 13.5H3.2a.7.7 0 0 1-.7-.7V10M10 13.5h2.8a.7.7 0 0 0 .7-.7V10";

  /* ---------- 主装饰逻辑 ---------- */

  function decorate(panel) {
    if (!panel || panel.getAttribute(MARK) === "1") return;
    const nav = child(panel, "_nav");
    const content = child(panel, "_content");
    if (!nav || !content) return;

    const navTitle = child(nav, "_navTitle");
    const navList = child(nav, "_navList");
    const ownHeader = child(content, "_header");
    const options = child(content, "_options");
    if (!navList || !options) return;

    const titleText = (navTitle && navTitle.textContent.trim()) || "设置";
    const lang = /[A-Za-z]/.test(titleText) || !/[一-龥]/.test(titleText) ? "en" : "zh";
    const copy = copyFor(lang);

    /* --- 顶栏 --- */
    const head = el("div", "dsp-head");
    head.setAttribute("role", "presentation");
    const title = el("div", "dsp-title", titleText);

    const search = el("div", "dsp-search");
    const searchWrap = el("div", "dsp-search-icon");
    searchWrap.appendChild(icon(ICON_SEARCH, 13));
    const input = el("input");
    input.type = "search";
    input.placeholder = copy.searchPlaceholder;
    input.setAttribute("aria-label", copy.searchPlaceholder);
    input.spellcheck = false;
    search.append(searchWrap, input);

    const expand = el("button", "dsp-btn dsp-expand");
    expand.type = "button";
    expand.setAttribute("aria-label", copy.expand);
    expand.title = copy.expand;
    expand.appendChild(icon(ICON_EXPAND, 14));

    head.append(title, search, expand);
    if (ownHeader) {
      ownHeader.classList.add("dsp-actions");
      head.appendChild(ownHeader);
    }
    /* 关闭按钮后面挂 Esc 键帽 */
    const closeBtn = ownHeader ? find(ownHeader, "_close") : null;
    if (closeBtn && !closeBtn.querySelector(".dsp-kbd")) {
      const kbd = el("span", "dsp-kbd", "Esc");
      closeBtn.appendChild(kbd);
    }

    panel.insertBefore(head, panel.firstChild);

    /* --- 展开开关 --- */
    let wide = false;
    try {
      wide = localStorage.getItem(LS_WIDE) === "1";
    } catch {}
    const applyWide = (next) => {
      wide = next;
      panel.classList.toggle("dsp-wide", wide);
      expand.classList.toggle("dsp-on", wide);
      expand.title = wide ? copy.collapse : copy.expand;
      expand.setAttribute("aria-label", wide ? copy.collapse : copy.expand);
      try {
        localStorage.setItem(LS_WIDE, wide ? "1" : "0");
      } catch {}
    };
    applyWide(wide);
    expand.addEventListener("click", () => applyWide(!wide));

    panel.setAttribute(MARK, "1");

    /* --- 分组导航 ---
       不搬动 React 的节点：给导航项写 inline order，让 flex 排序把同组的项聚到一起，
       分组标题也用 order 插到每组最前。React 重渲染时节点位置不变，排序不会互相打架。 */
    const captions = new Map();
    const groupFor = (label) => {
      for (const rule of GROUP_RULES) if (rule.match.test(label)) return rule.group[lang];
      return GROUP_FALLBACK[lang];
    };

    function syncGroups() {
      const present = [];
      for (const node of Array.from(navList.children)) {
        if (!has(node, "_navCell")) continue;
        const group = groupFor((node.textContent || "").trim());
        if (!present.includes(group)) present.push(group);
      }
      const sequence = GROUP_SEQUENCE[lang];
      const order = present.slice().sort((a, b) => {
        const ia = sequence.indexOf(a);
        const ib = sequence.indexOf(b);
        return (ia < 0 ? 99 : ia) - (ib < 0 ? 99 : ib);
      });
      const single = order.length <= 1;
      for (const [group, caption] of captions) {
        if (!order.includes(group)) {
          caption.remove();
          captions.delete(group);
        }
      }
      if (single) {
        for (const caption of captions.values()) caption.style.display = "none";
        for (const node of navList.querySelectorAll('[class*="_navCell"]')) node.style.removeProperty("order");
        return;
      }
      for (const caption of captions.values()) caption.style.removeProperty("display");
      const counters = new Map();
      for (const node of Array.from(navList.children)) {
        if (!has(node, "_navCell")) continue;
        const group = groupFor((node.textContent || "").trim());
        const index = order.indexOf(group);
        const nth = counters.get(group) || 0;
        counters.set(group, nth + 1);
        node.style.setProperty("order", String(index * 100 + 10 + nth));
      }
      order.forEach((group, index) => {
        let caption = captions.get(group);
        if (!caption) {
          caption = el("div", "dsp-group", group);
          navList.appendChild(caption);
          captions.set(group, caption);
        }
        caption.style.setProperty("order", String(index * 100 + 5));
      });
    }

    /* --- 卡片外壳 ---
       分区节点由 React 渲染并重建，这里保证：options 下面永远只有一个 .dsp-card，
       卡片头/说明/脚注按当前分区文案就地更新（幂等，可以反复 reconcile）。 */
    function activeLabel() {
      const active = navList.querySelector('[class*="_navCell"][class*="_active"]');
      return active ? (active.textContent || "").trim() : "";
    }

    function syncCard() {
      let card = child(options, "dsp-card");
      if (!card) {
        card = el("div", "dsp-card");
        options.appendChild(card);
      }
      let body = card.querySelector(":scope > .dsp-card-body");
      if (!body) {
        body = el("div", "dsp-card-body");
        card.appendChild(body);
      }
      for (const node of Array.from(options.children)) {
        if (node !== card) body.appendChild(node);
      }

      const label = activeLabel();

      let cardHead = card.querySelector(":scope > .dsp-card-head");
      if (!cardHead) {
        cardHead = el("div", "dsp-card-head");
        card.insertBefore(cardHead, card.firstChild);
      }
      let titleNode = cardHead.querySelector(".dsp-card-title");
      if (!titleNode) {
        titleNode = el("div", "dsp-card-title");
        cardHead.appendChild(titleNode);
      }
      if (titleNode.textContent !== label) titleNode.textContent = label;

      const descRule = DESC_RULES.find((rule) => rule.match.test(label));
      let desc = card.querySelector(":scope > .dsp-card-desc");
      if (descRule) {
        if (!desc) {
          desc = el("p", "dsp-card-desc");
          cardHead.insertAdjacentElement("afterend", desc);
        }
        if (desc.textContent !== descRule[lang]) desc.textContent = descRule[lang];
      } else if (desc) {
        desc.remove();
      }

      let foot = card.querySelector(":scope > .dsp-card-foot");
      if (!foot) {
        foot = el("div", "dsp-card-foot", copy.foot);
        card.appendChild(foot);
      }
      if (foot.textContent !== copy.foot) foot.textContent = copy.foot;

      /* 分区页自带带边框卡片时，让外壳退成透明，避免卡中卡。
         判定：页面里存在「有边框 + 有圆角 + 宽度过半」的块，说明它自己就在画卡片。 */
      let selfCarded = false;
      const bodyWidth = body.clientWidth || 1;
      let scanned = 0;
      for (const node of body.querySelectorAll("*")) {
        if (++scanned > 160) break;
        const style = getComputedStyle(node);
        if (parseFloat(style.borderTopWidth) > 0 && parseFloat(style.borderTopLeftRadius) > 3) {
          if (node.getBoundingClientRect().width > bodyWidth * 0.5) {
            selfCarded = true;
            break;
          }
        }
      }
      card.classList.toggle("dsp-flat", selfCarded);
    }

    /* --- 搜索过滤 --- */
    function syncFilter() {
      const query = input.value.trim().toLowerCase();
      const visibleGroups = new Set();
      let shown = 0;
      for (const node of navList.querySelectorAll('[class*="_navCell"]')) {
        const label = (node.textContent || "").trim();
        const hit = !query || label.toLowerCase().includes(query);
        node.setAttribute("data-dsp-hidden", hit ? "0" : "1");
        if (hit) {
          shown += 1;
          visibleGroups.add(groupFor(label));
        }
      }
      for (const [group, caption] of captions) {
        caption.setAttribute("data-dsp-hidden", visibleGroups.has(group) ? "0" : "1");
      }
      let empty = navList.querySelector(".dsp-empty");
      if (shown === 0) {
        if (!empty) {
          empty = el("div", "dsp-empty", copy.empty);
          empty.style.setProperty("order", "99999");
          navList.appendChild(empty);
        }
      } else if (empty) {
        empty.remove();
      }
    }

    const reconcile = () => {
      applying = true;
      try {
        syncGroups();
        syncCard();
        syncFilter();
      } finally {
        applying = false;
      }
    };

    let applying = false;
    let frame = 0;
    const schedule = () => {
      if (applying || frame) return;
      frame = requestAnimationFrame(() => {
        frame = 0;
        reconcile();
      });
    };

    input.addEventListener("input", syncFilter);
    input.addEventListener("keydown", (event) => {
      if (event.key === "Escape") {
        event.stopPropagation();
        input.value = "";
        syncFilter();
        input.blur();
      }
    });
    // Ctrl/⌘+F 面板内搜索
    panel.addEventListener(
      "keydown",
      (event) => {
        if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "f") {
          event.preventDefault();
          input.focus();
          input.select();
        }
      },
      { capture: true },
    );

    /* 兜底：万一残留下上一轮的插桩（例如面板被克隆复用），先还原再装饰 */
    function resetLeftovers() {
      navList.querySelectorAll(".dsp-group").forEach((node) => node.remove());
      navList.querySelectorAll('[class*="_navCell"]').forEach((node) => node.style.removeProperty("order"));
      for (const card of Array.from(options.querySelectorAll(":scope > .dsp-card"))) {
        const body = card.querySelector(":scope > .dsp-card-body");
        if (body) for (const node of Array.from(body.children)) options.insertBefore(node, card);
        card.remove();
      }
    }
    resetLeftovers();
    reconcile();
    // 分区切换 / 选中态变化 / 文案变化后自愈
    const observer = new MutationObserver(schedule);
    observer.observe(navList, { childList: true, subtree: true, attributes: true, attributeFilter: ["class"] });
    observer.observe(options, { childList: true });
    const cardBody = options.querySelector(".dsp-card-body");
    if (cardBody) observer.observe(cardBody, { childList: true });
    panel.__dspObserver = observer;
    panel.__dspTeardown = () => {
      observer.disconnect();
      head.remove();
      panel.removeAttribute(MARK);
    };
  }

  /* ---------- 自动挂载 ---------- */

  function findPanel() {
    const nodes = document.querySelectorAll('[role="dialog"]');
    for (const node of nodes) if (has(node, "_panel")) return node;
    return null;
  }

  function mount() {
    let current = null;
    let frame = 0;

    // 聊天流式输出时 body 每秒可能变更上百次，这里合并到一帧一次，
    // 已装饰且仍在文档里的面板直接跳过，不做无谓查询。
    const check = () => {
      if (current && current.isConnected && current.getAttribute(MARK) === "1") return;
      const panel = findPanel();
      if (!panel) {
        current = null;
        return;
      }
      decorate(panel);
      current = panel;
    };

    const schedule = () => {
      if (frame) return;
      frame = requestAnimationFrame(() => {
        frame = 0;
        check();
      });
    };

    check();
    const observer = new MutationObserver(schedule);
    observer.observe(document.body, { childList: true, subtree: true });
    return () => observer.disconnect();
  }

  root.__dspDecorate = { mount, decorate };
  if (!root.__dspMounted) {
    root.__dspMounted = true;
    const boot = () => {
      if (document.body) root.__dspMountDispose = mount();
      else
        document.addEventListener("DOMContentLoaded", () => {
          root.__dspMountDispose = mount();
        }, { once: true });
    };
    boot();
  }
})(typeof window !== "undefined" ? window : globalThis);

