"""现状体检：喜欢接口现在到底返回什么？（怀疑会话还在风控，接口返回空体）

用 Playwright 自己的 response API 读真身（它能正确处理流式响应，比 CDP 在响应头阶段取值可靠）。
只读：打开一次喜欢页，打印接口的真实状态码/长度/前 200 字，以及页面可见文字。

用法: venv\\Scripts\\python.exe douyin_health_check.py
"""
import json
import time

from douyin_session import DouyinSession, LIKE_URL


def main():
    hits = []
    with DouyinSession(headless=False) as s:
        s.assert_logged_in("开始前检查")

        def on_resp(resp):
            if "aweme/favorite" in resp.url or "listcollection" in resp.url:
                try:
                    body = resp.text()
                except Exception as e:
                    body = "<读不到: {}>".format(type(e).__name__)
                hits.append({
                    "path": resp.url.split("?")[0].split("douyin.com")[-1],
                    "status": resp.status,
                    "ct": resp.headers.get("content-type"),
                    "len": len(body),
                    "head": body[:200],
                })

        s.page.on("response", on_resp)
        s.page.goto(LIKE_URL, wait_until="domcontentloaded")
        time.sleep(10)
        txt = s.page.evaluate("document.body ? document.body.innerText.slice(-400) : ''")
        cards = s.page.evaluate(
            "document.querySelectorAll('a[href*=\"/video/\"]').length")
        print("=== 接口响应 ===")
        for h in hits:
            print(json.dumps(h, ensure_ascii=False)[:400])
        if not hits:
            print("（这次一次 favorite/listcollection 请求都没有）")
        print("\n=== 页面 ===")
        print("视频链接数:", cards)
        print("标题:", s.page.title())
        print("可见文字尾部:\n", txt)
        print("\n=== 会话 ===")
        print("is_logged_in:", s.is_logged_in())


if __name__ == "__main__":
    main()
