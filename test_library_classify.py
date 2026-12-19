# -*- coding: utf-8 -*-
"""Run with python -B test_library_classify.py. All account files are temporary."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from playwright.sync_api import expect, sync_playwright

from bridge_test_util import launch

ROOT = Path(__file__).resolve().parent
ACCOUNT = 'a' * 32
OTHER = 'b' * 32


def write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False), encoding='utf-8')


def row(aid, desc, month='02', author='作者'):
    date = f'2026-{month}-01'
    return dict(aweme_id=str(aid), seq=aid, desc=desc, author=author,
                publish=date, collect_window=date, like_window=date)


def rebuild():
    subprocess.run([sys.executable, '-B', str(ROOT / 'douyin_lib.py'), '--no-covers'],
                   cwd=ROOT, check=True, timeout=30)


def payload(data):
    raw = (data / 'Bridge-data.js').read_text(encoding='utf-8')
    return json.loads(raw.removeprefix('window.__BRIDGE_DATA=').strip().removesuffix(';'))


def post(origin, body, token):
    request = Request(origin + '/cats/preview', json.dumps(body).encode(), headers={
        'Content-Type': 'application/json', 'X-Bridge-Token': token,
    })
    with urlopen(request, timeout=10) as response:
        return json.load(response)


def browser_checks(data, origin, favorites, ledgers):
    with sync_playwright() as pw, launch(pw) as browser:
        page = browser.new_page(viewport={'width': 1400, 'height': 900})
        page.route('**/*', lambda route: route.continue_()
                   if route.request.url.startswith(('file:', origin + '/')) else route.abort())
        errors = []
        page.on('pageerror', lambda error: errors.append(str(error)))
        requests = []
        page.on('request', lambda req: requests.append(req.url) if req.method == 'POST' else None)
        page.goto((data / 'Bridge.html').as_uri())
        add = page.locator('#sidebarCatsAdd')
        add.click()
        expect(page.locator('#crlabel')).to_be_focused()
        page.keyboard.type('Wood Work')
        expect(page.locator('#crlabel')).to_have_value('Wood Work')
        page.locator('#crlabel').fill('木工')
        page.locator('#crid').fill('wood')
        suggest = page.locator('[data-lc=suggest]')
        preview = page.locator('[data-lc=preview]')
        status = page.locator('.lc-status')
        suggest.click()
        expect(page.locator('.lc-terms').get_by_text('教程 · 2')).to_be_visible()
        page.locator('.lc-terms').get_by_role('button', name='#木工 · 4', exact=True).click()
        expect(page.locator('#crtags')).to_have_value('木工')
        expect(page.locator('#crtags')).to_be_focused()
        page.locator('#crneg').fill('广告')
        preview.click()
        expect(status).to_have_text('预计命中 3 条')
        expect(page.locator('.lc-samples li')).to_have_count(3)
        expect(page.locator('.lc-samples')).to_contain_text('<b>教程</b>')
        assert page.locator('.lc-samples b').count() == 0
        assert all(r == origin + '/cats/preview' for r in requests)
        assert all(path.read_bytes() == before for path, before in ledgers.items())

        # A forced data-only swap invalidates the preview without dropping the draft or focus.
        page.locator('#crneg').focus()
        page.evaluate('''p => {
            if (!userBusy()) throw Error('editing should defer background refresh');
            applyPayload(p);
        }''', dict(payload(data), build=2))
        expect(status).to_have_text('库已更新，可以重新预览。')
        expect(page.locator('#crneg')).to_be_focused()
        expect(page.locator('#crneg')).to_have_value('广告')
        expect(page.locator('.lc-samples')).to_be_hidden()
        preview.click()
        expect(status).to_have_text('预计命中 3 条')
        # A response racing a later keystroke must never repaint results from the old draft.
        page.evaluate('''() => {
            const original = bridgeFetch;
            bridgeFetch = (url, opts) => {
                if (!url.endsWith('/cats/preview')) return original(url, opts);
                bridgeFetch = original;
                return new Promise(resolve => {
                    window.finishOldPreview = () => resolve({ok: true, json: async () => ({
                        ok: true, account: window.BRIDGE_ACCOUNT.id, count: 999, samples: []
                    })});
                });
            };
        }''')
        preview.click()
        page.wait_for_function('typeof window.finishOldPreview === "function"')
        page.locator('#crneg').fill('广告、榫卯')
        page.evaluate('async () => { window.finishOldPreview(); await Promise.resolve(); }')
        expect(status).to_be_empty()
        preview.click()
        expect(status).to_have_text('预计命中 2 条')
        page.locator('#crsave').click()
        expect(page.locator('#catrule')).to_be_hidden()
        assert origin + '/cats' in requests

        # The original save route spawns the real account-scoped rebuild.
        for _ in range(100):
            result = payload(data)
            if 'wood' in result['cats']:
                break
            time.sleep(0.1)
        assert result['cats']['wood']['count'] == 2, result['cats']
        assert {r['aweme_id'] for r in result['data']['wood']} == {'1', '6'}
        assert result['cats']['old']['label'] == '旧分类'
        assert not errors, errors
        assert all(path.read_bytes() == before for path, before in ledgers.items()
                   if path.name != 'categories.json')

    # A later library build picks up the saved rule, along with new source rows.
    write(data / 'favorites.json', favorites + [row(90, '#木工 新同步')])
    rebuild()
    assert {r['aweme_id'] for r in payload(data)['data']['wood']} == {'1', '6', '90'}


def main():
    with tempfile.TemporaryDirectory(prefix='localbox-classify-') as directory, patch.dict(os.environ, {
        'BRIDGE_HOME': directory, 'BRIDGE_ACCOUNT_ID': ACCOUNT, 'PYTHONUTF8': '1',
    }):
        from bridge_paths import BASE, DATA
        from bridge_private import prepare_local
        from play_resolve import BridgeHTTPServer, Handler

        DATA.mkdir(parents=True)
        favorites = [row(1, '#木工 <b>教程</b>'), row(2, '#木工 广告'), row(3, '#木工 移出'),
                     row(4, '#木工 回收'), row(5, '榫卯 #木工'), row(7, '前' * 160 + ' #木工')]
        likes = [row(1, '#另一份'), row(6, '教程 #木工'), row(8, '展示', author='木工作者')]
        write(DATA / 'favorites.json', favorites)
        write(DATA / 'likes.json', likes)
        write(DATA / 'exclude.json', {'wood': {'3': {}}})
        write(DATA / 'recycle.json', {'4': {'reason': 'manual'}})
        categories = BASE / 'categories.json'
        old = {'id': 'old', 'label': '旧分类', 'tags': ['榫卯']}
        write(categories, {'categories': [old]})
        ledgers = {path: path.read_bytes() for path in (
            DATA / 'favorites.json', DATA / 'likes.json', DATA / 'exclude.json', DATA / 'recycle.json',
            categories,
        )}
        other_data = Path(directory) / 'accounts' / OTHER / 'douyin_data'
        other_data.mkdir(parents=True)
        write(other_data / 'favorites.json', [row(200, '#其他账号')])
        token = prepare_local()
        with BridgeHTTPServer(('127.0.0.1', 0), Handler, token=token) as server:
            origin = f'http://127.0.0.1:{server.server_port}'
            write(Path(directory) / '.bridge-accounts.json', {
                'version': 1, 'active': OTHER, 'accounts': [
                    {'id': ACCOUNT, 'name': '合成账号', 'port': server.server_port},
                    {'id': OTHER, 'name': '另一账号', 'port': 9021},
                ],
            })
            (DATA / 'bridge-account.js').write_text('window.BRIDGE_ACCOUNT=' + json.dumps({
                'id': ACCOUNT, 'port': server.server_port, 'managed': False,
            }) + ';', encoding='utf-8')
            rebuild()
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                body = dict(account=ACCOUNT, id='wood', tags='木工', neg='广告', min=3, cap=20)
                result = post(origin, body, token)
                assert result['count'] == 3
                assert [r['id'] for r in result['samples']] == ['1', '5', '6']
                try:
                    post(origin, dict(body, account=OTHER), token)
                except HTTPError as error:
                    assert error.code == 409
                else:
                    raise AssertionError('accepted another account')
                browser_checks(DATA, origin, favorites, ledgers)
                assert old == json.loads(categories.read_text('utf-8'))['categories'][0]
                assert not (other_data / 'Bridge.html').exists()
            finally:
                server.shutdown()
                thread.join(timeout=5)
    print('PASS: suggestions, draft preview, account scope, hot swap, save and later rebuild')


if __name__ == '__main__':
    main()
