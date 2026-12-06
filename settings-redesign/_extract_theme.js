/**
 * 从已安装的 DSH 主题插件里把设计令牌 CSS 抽出来，
 * 供预览页与重构样式表复用（保证与真实界面同色）。
 */
const fs = require("node:fs");
const path = require("node:path");

const SRC =
  "C:\\Users\\Rem\\AppData\\Local\\Programs\\DeepSeek Harness\\resources\\app\\dsh\\node_modules\\@deepseek-ai\\dsh-client-ui-theme\\lib\\client.js";
const OUT = path.join(__dirname, "build");

const text = fs.readFileSync(SRC, "utf8");

/** 取出 `var NAME = "..."` 的字符串值（JS 字符串字面量，用 eval 解转义）。 */
function grab(name) {
  const re = new RegExp("var\\s+" + name + "\\s*=\\s*(\"(?:[^\"\\\\]|\\\\.)*\")", "m");
  const m = text.match(re);
  if (!m) throw new Error("missing " + name);
  return eval(m[1]); // 字面量求值，只读本地构建产物
}

fs.mkdirSync(OUT, { recursive: true });

const design = grab("design_platform_css_default");
fs.writeFileSync(path.join(OUT, "tokens.css"), design, "utf8");

for (const name of ["base_css_default", "focus_css_default"]) {
  try {
    fs.writeFileSync(path.join(OUT, name.replace("_default", "") + ".css"), grab(name), "utf8");
  } catch (err) {
    console.warn("skip", name, err.message);
  }
}

// 打印关键令牌，浅色/深色各取一份，便于校对
const darkStart = design.indexOf("body[data-ds-dark-theme]");
const light = design.slice(0, darkStart);
const dark = design.slice(darkStart);
const pick = (block, token) => {
  const m = block.match(new RegExp("--" + token + "\\s*:\\s*([^;}]+)"));
  return m ? m[1].trim() : null;
};
const keys = [
  "dsw-alias-bg-layer-2",
  "dsw-alias-bg-layer-1",
  "dsw-alias-bg-base",
  "dsw-alias-label-primary",
  "dsw-alias-label-secondary",
  "dsw-alias-border-l2",
  "dsw-alias-border-l1",
  "dsw-alias-interactive-bg-hover",
  "dsw-alias-bg-mask-1",
];
for (const k of keys) console.log(k.padEnd(34), String(pick(light, k)).padEnd(28), pick(dark, k));
console.log("tokens.css bytes:", fs.statSync(path.join(OUT, "tokens.css")).size);
