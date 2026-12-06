/** 把设置面板各模块的原始 CSS 抽出来，供预览页复刻真实级联。 */
const fs = require("node:fs");
const path = require("node:path");

const SRC =
  "C:\\Users\\Rem\\AppData\\Local\\Programs\\DeepSeek Harness\\resources\\app\\dsh\\node_modules\\@deepseek-ai\\dsh-client-ui-settings-general\\lib\\client.js";
const OUT = path.join(__dirname, "build", "original-settings.css");

const text = fs.readFileSync(SRC, "utf8");
const re = /const css(?:\$\d+)? = ("(?:[^"\\]|\\.)*");/g;
const parts = [];
let m;
while ((m = re.exec(text))) parts.push(eval(m[1]));
fs.mkdirSync(path.dirname(OUT), { recursive: true });
fs.writeFileSync(OUT, parts.join("\n"), "utf8");
console.log("blocks:", parts.length, "bytes:", fs.statSync(OUT).size);

// 顺手把触发控件那几条无关键（trigger/nav 只在侧栏用）确认存在
for (const key of ["_overlay", "_mask", "_panel", "_navList", "_navCell", "_options", "_header", "_close", "_hiddenLabel", "_actions", "_content"]) {
  console.log(key.padEnd(14), parts.join("").includes(key) ? "ok" : "MISSING");
}
