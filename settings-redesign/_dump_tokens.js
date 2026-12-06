/** 打印 tokens.css 中浅色/深色关键别名令牌，便于设计校对。 */
const fs = require("node:fs");
const path = require("node:path");

const css = fs.readFileSync(path.join(__dirname, "build", "tokens.css"), "utf8");

/** 按选择器切块：返回 selector -> 声明串 */
function blocks(text) {
  const out = new Map();
  const re = /([^{}]+)\{([^{}]*)\}/g;
  let m;
  while ((m = re.exec(text))) {
    const sel = m[1].trim();
    const body = m[2];
    out.set(sel, (out.get(sel) ?? "") + body);
  }
  return out;
}

const map = blocks(css);
const light = map.get("body") ?? "";
const dark = map.get("body[data-ds-dark-theme]") ?? "";

const read = (body, name) => {
  const m = body.match(new RegExp("--" + name.replace(/[-]/g, "\\-") + ":([^;}]+)"));
  return m ? m[1].trim() : "-";
};

const keys = [
  "dsw-alias-bg-base",
  "dsw-alias-bg-layer-1",
  "dsw-alias-bg-layer-2",
  "dsw-alias-bg-layer-3",
  "dsw-alias-label-primary",
  "dsw-alias-label-secondary",
  "dsw-alias-label-tertiary",
  "dsw-alias-label-quaternary",
  "dsw-alias-border-l1",
  "dsw-alias-border-l2",
  "dsw-alias-border-l3",
  "dsw-alias-interactive-bg-hover",
  "dsw-alias-interactive-bg-active",
  "dsw-alias-bg-mask-1",
  "dsw-specific-sidebar-nav-item-active",
  "dsw-specific-sidebar-nav-item-hover",
  "dsw-elevation-prominent",
  "dsw-radius-md",
  "dsw-radius-lg",
  "dsw-radius-panel",
];

for (const k of keys) console.log(k.padEnd(36), String(read(light, k)).padEnd(46), read(dark, k));

// 列出全部 --dsw-alias-* 名称，写一份清单
const names = [...new Set([...light.matchAll(/--(dsw-alias-[a-z0-9-]+):/g)].map((m) => m[1]))].sort();
fs.writeFileSync(path.join(__dirname, "build", "alias-names.txt"), names.join("\n"), "utf8");
console.log("\nalias token count:", names.length);
