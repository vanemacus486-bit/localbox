"""THROWAWAY: compare three layouts on Bridge's existing library page.
Run: venv/Scripts/python.exe proto/appearance_prototype.py
Only synthetic data. Production template and real account/library files are untouched.
"""
import argparse
import html
import json
from pathlib import Path
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import quote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from bridge_frontend import load_template


def preview_html():
    names = ['海边散步，等一场日落', '在山间找到自己的节奏', '把日常过成喜欢的样子', '城市的另一面，藏在夜色里', '周末出逃计划', '留一点时间给自己', '那些让人停下来的风景', '一段刚刚好的旋律', '咖啡与午后的一点空闲', '沿着光的方向走', '生活有自己的答案', '再看一次，还是很喜欢']
    palettes = [('#718f8d','#c7a886'),('#323f37','#8c9b6a'),('#b58968','#e3c8a4'),('#3c4659','#b58479'),('#b1bca2','#6d8b85'),('#8f7e73','#c9b6a2')]
    rows = []
    for i in range(36):
        a,b = palettes[i % len(palettes)]
        svg = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 640 400"><defs><linearGradient id="g" x2=".8" y2="1"><stop stop-color="{a}"/><stop offset="1" stop-color="{b}"/></linearGradient></defs><rect width="640" height="400" fill="url(#g)"/><circle cx="{440-i%4*60}" cy="115" r="56" fill="#f5dfb9" opacity=".7"/><path d="M0 320L170 145 340 300 480 210 640 330V400H0Z" fill="#182b30" opacity=".38"/><path d="M0 355Q180 250 350 340T640 310V400H0Z" fill="#182b30" opacity=".3"/><text x="32" y="55" fill="#ffffffb0" font-family="Georgia" font-size="14" letter-spacing="5">BRIDGE / COLLECTION {i+1:02}</text></svg>'
        rows.append(dict(aweme_id=str(880000000+i),desc=names[i%len(names)],author=['山野来信','慢慢生活','游牧日记','光影之间'][i%4],author_uid=str(1000+i%4),cover='data:image/svg+xml,'+quote(svg),url='',dur=60+i*13,duration_ms=(60+i*13)*1000,create_time=1795086000-i*86400,win='2026Q4',q='2026Q4',publish='2026-11-20',kind='video'))
    data = dict(fav=rows, like=rows[::2], hot=rows[1::3], bin=rows[-3:])
    batches = {k:[dict(name='2026 年 · 第四季度',q='2026Q4',part=1,parts=1,count=len(v),ids=[r['aweme_id'] for r in v])] for k,v in data.items()}
    page = load_template()
    values = {'__DATA__':json.dumps(data,ensure_ascii=False),'__BATCHES__':json.dumps(batches,ensure_ascii=False),'__CATS__':json.dumps({'hot':{'label':'灵感收藏','hint':'合成演示分类','terms':[]}},ensure_ascii=False),'__PROTOCOL__':json.dumps('prototype:no-op'),'__BUILD__':'0','__SNAPSHOT__':'2026-11-21 21:22','__FAVICON__':'data:,','__MARK__':''}
    for key,value in values.items():
        page = page.replace(key,value)
    page = page.replace('<script src="bridge-auth.js"></script>','').replace('<script src="bridge-account.js"></script>','')
    css = (ROOT/'assets/frontend/appearance-prototype.css').read_text(encoding='utf-8')
    js = (ROOT/'assets/frontend/appearance-prototype.js').read_text(encoding='utf-8')
    # Explicit preview-only assembly: load_template() stays unchanged.
    page = page.replace('</head>','<style>'+css+'</style></head>')
    guard = '''<script>window.BRIDGE_AUTH='synthetic-prototype';window.BRIDGE_ACCOUNT={};window.fetch=async()=>new Response(JSON.stringify({ok:false,error:'仅外观原型：未连接真实服务'}),{status:503,headers:{'Content-Type':'application/json'}});</script>'''
    page = page.replace('<body data-tab="fav">','<body data-tab="fav">'+guard)
    return page.replace('</body>','<script>'+js+'</script></body>')


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if urlsplit(self.path).path not in ('/', '/Bridge.html'):
            self.send_error(404)
            return
        body = preview_html().encode('utf-8')
        self.send_response(200)
        self.send_header('Content-Type','text/html; charset=utf-8')
        self.send_header('Cache-Control','no-store')
        self.send_header('Content-Length',str(len(body)))
        self.send_header('Content-Security-Policy',"default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:; media-src data: blob:; connect-src 'none'; font-src data:; base-uri 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):
        pass


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=9037)
    args = parser.parse_args()
    server = ThreadingHTTPServer(('127.0.0.1',args.port),Handler)
    print(f'Bridge appearance prototype: http://127.0.0.1:{args.port}/?variant=A',flush=True)
    print('A: 侧栏工作台 / B: 沉浸画廊 / C: 紧凑资料库. Ctrl+C to stop.',flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
