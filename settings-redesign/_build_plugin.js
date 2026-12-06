/**
 * 由 core/dsp.css + core/dsp-decorate.js 生成插件浏览器半侧 client.js。
 *   node _build_plugin.js
 * 产物：settings-redesign/plugin/dsh-settings-pro/client.js
 */
const fs = require("node:fs");
const path = require("node:path");

const HERE = __dirname;
const css = fs.readFileSync(path.join(HERE, "core", "dsp.css"), "utf8");
const decorator = fs.readFileSync(path.join(HERE, "core", "dsp-decorate.js"), "utf8");
const outDir = path.join(HERE, "plugin", "dsh-settings-pro");
const outFile = path.join(outDir, "client.js");

const indent = (text, prefix) =>
  text
    .split("\n")
    .map((line) => (line.length ? prefix + line : line))
    .join("\n");

const banner = `/**
 * dsh-settings-pro — 设置面板重写（浏览器半侧）
 *
 * 本文件由 settings-redesign/_build_plugin.js 从 core/dsp.css 与
 * core/dsp-decorate.js 生成，不要手改；改源文件后重新构建。
 *
 * 做的事：
 *   1. 注入样式表：面板尺寸、顶栏、分组导航、卡片内容，全部走 --dsw-* 令牌，
 *      浅色/深色主题自动跟随，没有任何硬编码颜色。
 *   2. 装饰面板 DOM：把原 header 搬进全宽顶栏，加搜索框与展开按钮，
 *      左栏插入分组标题，右侧内容包成卡片（标题 / 说明 / 作用域脚注）。
 */`;

const source = `${banner}
window.__ModuleLoader__.load({
  id: "dsh-settings-pro",
  factory: (require) => {
    var module = { exports: {} };
    var exports = module.exports;
    Object.defineProperty(exports, Symbol.toStringTag, { value: "Module" });

    const CSS_TAG = "dsh-settings-pro/panel.css";
    const CSS_TEXT = ${JSON.stringify(css)};

    /** 注入样式表；已存在就复用，避免 HMR 反复插 style */
    function injectStyle() {
      const selector = 'style[data-plugin-css="' + CSS_TAG + '"]';
      let tag = document.querySelector(selector);
      if (!tag) {
        tag = document.createElement("style");
        tag.dataset.plugin = "dsh-settings-pro";
        tag.dataset.pluginCss = CSS_TAG;
        document.head.appendChild(tag);
      }
      if (tag.textContent !== CSS_TEXT) tag.textContent = CSS_TEXT;
      return tag;
    }

    if (typeof document !== "undefined" && document.head) injectStyle();
    else if (typeof document !== "undefined")
      document.addEventListener("DOMContentLoaded", injectStyle, { once: true });

${indent(decorator, "    ")}

    /** 挂载：装饰层在被求值时就已自动挂载，这里只接管卸载。 */
    function apply(ctx) {
      try {
        if (ctx && typeof ctx.effect === "function") {
          ctx.effect(() => () => {
            try {
              if (typeof window.__dspMountDispose === "function") window.__dspMountDispose();
            } catch {}
            const tag = document.querySelector('style[data-plugin-css="' + CSS_TAG + '"]');
            if (tag) tag.remove();
            document
              .querySelectorAll(".dsp-head")
              .forEach((node) => node.remove());
            document.querySelectorAll(".dsp-group").forEach((node) => node.remove());
            window.__dspMounted = false;
          });
        }
      } catch {}
    }

    exports.apply = apply;
    exports.inject = [];
    return module.exports;
  },
});
`;

fs.mkdirSync(outDir, { recursive: true });
fs.writeFileSync(outFile, source, "utf8");
console.log("wrote", outFile, fs.statSync(outFile).size, "bytes");
