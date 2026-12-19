"""Exercise the assembled player with real synthetic WebM and temporary accounts.

Run with venv/Scripts/python.exe -B test_player_marks.py.
"""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

from bridge_accounts import Registry
from bridge_personal import dispatch
from diagnostics_ui_interactions_offline import ORIGIN, fixture_html

A, B = 'a' * 32, 'b' * 32
FIRST, SECOND, GALLERY = '100000000', '100000001', '100000002'
MEDIA = ORIGIN + 'marks.webm'
PIXEL = ORIGIN + 'marks.svg'
PANEL = '#playerMore #playerMarks'


def main():
    media = (Path(__file__).parent / 'test_fixtures' / 'playback_keyboard.webm').read_bytes()
    # Extend the synthetic fixture to eight seconds using the WebM timecode scale.
    scale = bytes.fromhex('2ad7b1830f4240')
    assert media.count(scale) == 1
    media = media.replace(scale, bytes.fromhex('2ad7b1833d0900'))
    html = fixture_html(3).replace('<script src="bridge-account.js"></script>', '''<script>
      const params = new URL(location.href).searchParams;
      if (params.has('account')) {
        const id = params.get('account'), managed = params.has('managed');
        window.BRIDGE_ACCOUNT = {id, managed, managerPort:39023, managerToken:'marks-fixture'};
        if (id !== 'legacy') for (const name of ['getItem','setItem','removeItem']) {
          const original = Storage.prototype[name];
          Storage.prototype[name] = function(key, ...args) {
            const scoped = String(key).startsWith('bridge.') ? 'bridge.account.' + id + '.' + key : key;
            return original.call(this, scoped, ...args);
          };
        }
      }
    </script>''')

    with TemporaryDirectory(prefix='localbox-player-marks-') as tmp, sync_playwright() as pw:
        registry = Registry(Path(tmp))
        registry.path.write_text(json.dumps({'version': 1, 'active': B, 'accounts': [
            {'id': A}, {'id': B}]}), encoding='utf-8')
        manager = SimpleNamespace(registry=registry)
        browser = pw.chromium.launch(channel='msedge', headless=True, args=['--no-first-run'])
        context = browser.new_context(viewport={'width': 1200, 'height': 850}, service_workers='block')
        context.set_default_timeout(6000)

        def service(action, account=A, **payload):
            return dispatch(manager, 'POST', '/personal/' + action, {'account': account, **payload})

        def route(req):
            url = urlsplit(req.request.url)
            if req.request.url == MEDIA:
                headers = {'accept-ranges': 'bytes'}
                byte_range = req.request.headers.get('range')
                if byte_range:
                    start, end = byte_range.removeprefix('bytes=').split('-', 1)
                    first, last = int(start), int(end) if end else len(media) - 1
                    headers['content-range'] = f'bytes {first}-{last}/{len(media)}'
                    req.fulfill(status=206, content_type='video/webm', body=media[first:last + 1], headers=headers)
                else:
                    req.fulfill(content_type='video/webm', body=media, headers=headers)
            elif req.request.url == PIXEL:
                req.fulfill(content_type='image/svg+xml', body='<svg xmlns="http://www.w3.org/2000/svg" width="8" height="8"/>')
            elif url.hostname == urlsplit(ORIGIN).hostname and url.path == '/':
                req.fulfill(content_type='text/html; charset=utf-8', body=html)
            elif url.port == 39023 and url.path.startswith('/personal/'):
                assert req.request.headers['x-bridge-token'] == 'marks-fixture'
                result, status = dispatch(manager, req.request.method, url.path, req.request.post_data_json)
                req.fulfill(status=status, json=result)
            else:
                req.abort()

        def saved(account=A):
            result, status = service('load', account)
            assert status == 200, result
            return result['data'] or {}

        context.route('**/*', route)
        page = context.new_page()
        errors = []
        page.on('pageerror', lambda error: errors.append(str(error)))
        marks = page.locator(PANEL)
        a_button = marks.get_by_role('button', name='设 A 点')
        b_button = marks.get_by_role('button', name='设 B 点')
        clear = marks.get_by_role('button', name='清除区间')
        note = marks.get_by_role('textbox', name='书签备注')
        jumps = marks.locator('.mark-jump')
        status = marks.locator('output')

        def load(account, managed=False):
            page.goto(f'{ORIGIN}?account={account}' + ('&managed' if managed else ''))
            page.wait_for_selector('#grid .card')
            if managed:
                page.wait_for_function('personalReady && !personalLoading')
            page.evaluate('''({media, pixel, gallery}) => {
              resolverUp = true; _plog = () => {};
              window.fixtureResult = id => id === gallery ?
                {ok:true,kind:'album',url:pixel,images:[{url:pixel}]} : {ok:true,kind:'video',url:media};
              resolveUrl = id => Promise.resolve(fixtureResult(id));
            }''', dict(media=MEDIA, pixel=PIXEL, gallery=GALLERY))
            assert page.evaluate('Object.keys(playerMarks).sort()') == ['add', 'clear', 'markA', 'markB']

        def open_video(ident=FIRST, show_more=True):
            page.evaluate('(id) => openPlay(id)', ident)
            page.wait_for_function('curVideo()?.videoWidth && curVideo().duration > 4')
            if show_more and page.locator('#playerMore').is_hidden():
                page.evaluate('setPlayerHud(true)')
                page.locator('#plmore').click()
            if show_more:
                expect(marks).to_be_visible()

        def seek(at):
            page.evaluate('at => { const v = curVideo(); v.pause(); v.currentTime = at; }', at)
            page.wait_for_function('!curVideo().seeking')

        def settled():
            page.wait_for_function('!personalDirty() && !personalSaving')

        load(A, managed=True)
        assert page.evaluate('playerMarks.markA() === false && playerMarks.add("closed") === false')
        open_video()
        expect(b_button).to_be_disabled()
        seek(.25)
        a_button.focus()
        page.keyboard.down('Space')
        expect(status).to_have_text('未设置区间')
        page.keyboard.up('Space')
        expect(status).to_have_text('A 0:00.2')
        assert page.evaluate('curVideo().paused && playerMarks.markB() === false')
        seek(.85)
        b_button.click()
        expect(status).to_contain_text('循环中')
        page.wait_for_function('!curVideo().seeking && Math.abs(curVideo().currentTime - .25) < .04 && curVideo().paused')
        page.evaluate('''() => {
          const v = curVideo(); window.wraps = 0;
          v.addEventListener('seeked', () => {if (v.currentTime < .3) window.wraps++;});
          return v.play();
        }''')
        page.wait_for_function('wraps >= 2 && playId === ' + json.dumps(FIRST))
        clear.click()
        expect(status).to_have_text('未设置区间')
        expect(a_button).to_be_focused()
        page.wait_for_function('curVideo().currentTime > 1')

        # A loop that reaches the media end takes precedence over sequence playback.
        duration = page.evaluate('curVideo().duration')
        start = duration - 2
        seek(start)
        assert page.evaluate('playerMarks.markA()')
        seek(duration)
        assert page.evaluate('playerMarks.markB()')
        page.wait_for_function('!curVideo().seeking')
        page.evaluate('''start => {
          window.nearEndWraps = 0;
          const v = curVideo();
          v.playbackRate = 2;
          v.addEventListener('seeked', () => {
            if (Math.abs(v.currentTime - start) < .3) nearEndWraps++;
          });
          return v.play();
        }''', start)
        page.wait_for_function('nearEndWraps >= 2 && playId === ' + json.dumps(FIRST))
        assert page.evaluate('playerMarks.clear()')

        seek(1.4)
        note.focus()
        page.keyboard.type('key j k f m')
        assert page.evaluate('curVideo().paused && playId === ' + json.dumps(FIRST))
        expect(note).to_have_value('key j k f m')
        page.keyboard.press('Enter')
        expect(jumps).to_have_count(1)
        expect(note).to_have_value('')
        seek(2.25)
        assert page.evaluate('playerMarks.add("<b>纯文本</b>")')
        expect(jumps.nth(1)).to_contain_text('<b>纯文本</b>')
        expect(jumps.nth(1).locator('b')).to_have_count(0)
        jumps.first.focus()
        page.keyboard.press('Space')
        page.wait_for_function('!curVideo().seeking && Math.abs(curVideo().currentTime - 1.4) < .04 && curVideo().paused')
        settled()
        assert [mark['note'] for mark in saved()['bookmarks'][FIRST]] == ['key j k f m', '<b>纯文本</b>']
        assert 'bookmarks' not in saved(B)

        # Switching while the old video and an old control callback still exist.
        a_button.click()
        note.fill('discard on switch')
        page.evaluate('''() => {
          window.oldVideo = curVideo(); window.oldDelete = document.querySelector('#playerMarks li button:last-child');
          resolveUrl = id => new Promise(resolve => {window.finishResolve = () => resolve(fixtureResult(id));});
        }''')
        page.evaluate('(id) => openPlay(id)', SECOND)
        page.wait_for_function('!!window.finishResolve')
        expect(marks).to_be_hidden()
        assert page.evaluate('playerMarks.add("while resolving") === false')
        page.evaluate('finishResolve()')
        expect(marks).to_be_visible()
        expect(status).to_have_text('未设置区间')
        expect(note).to_have_value('')
        expect(jumps).to_have_count(0)
        page.evaluate('''() => {
          oldDelete.click();
          for (const event of ['timeupdate','seeked','ended']) oldVideo.dispatchEvent(new Event(event));
          resolveUrl = id => Promise.resolve(fixtureResult(id));
        }''')
        assert page.evaluate('playId') == SECOND
        assert len(saved()['bookmarks'][FIRST]) == 2
        page.evaluate('(id) => openPlay(id)', GALLERY)
        page.wait_for_function('playBox.dataset.media === "gallery"')
        expect(marks).to_be_hidden()
        assert page.evaluate('playerMarks.markA() === false && playerMarks.add("gallery") === false')
        page.evaluate('''id => {
          resolveUrl = () => Promise.resolve({ok:false,err:'cookie'});
          openPlay(id);
        }''', SECOND)
        expect(page.locator('#play iframe')).to_have_count(1)
        expect(marks).to_be_hidden()
        assert page.evaluate('playerMarks.add("iframe") === false')
        page.evaluate('resolveUrl = id => Promise.resolve(fixtureResult(id))')
        open_video()
        expect(jumps).to_have_count(2)
        settled()
        print('PASS 真实 WebM 循环、清除、观看焦点、书签跳转及媒体切换', flush=True)

        backup, code = service('backup')
        assert code == 200, backup
        remove = marks.get_by_role('button', name='删除书签 0:01.4 key j k f m')
        remove.focus()
        page.keyboard.press('Space')
        expect(note).to_be_focused()
        expect(jumps).to_have_count(1)
        settled()
        assert len(saved()['bookmarks'][FIRST]) == 1
        page.evaluate('path => runPersonalAction("restore", path)', backup['path'])
        expect(jumps).to_have_count(2)
        assert len(saved()['bookmarks'][FIRST]) == 2
        page.evaluate('BRIDGE_ACCOUNT.id = ' + json.dumps(B))
        assert page.evaluate('playerMarks.add("wrong owner") === false')
        expect(marks).to_be_hidden()
        assert 'bookmarks' not in saved(B)
        load(B, managed=True)
        open_video()
        expect(jumps).to_have_count(0)
        load(A, managed=True)
        open_video()
        expect(jumps).to_have_count(2)
        expect(status).to_have_text('未设置区间')
        print('PASS 托管账号保存、备份恢复、切号与重新载入', flush=True)

        revision = service('load')[0]['revision']
        valid = {'id': 'sample', 'time': 0, 'note': ''}
        invalid = [[], {FIRST: {}}, {' ': [valid]}, {FIRST: [valid, valid]},
                   *({FIRST: [{**valid, **change}]} for change in (
                       {'id': ''}, {'time': -1}, {'time': True}, {'time': float('inf')},
                       {'note': 'x' * 241}, {'note': '\x00'}, {'note': None}, {'extra': 1}))]
        for bad in invalid:
            result, code = service('save', revision=revision, data={'bookmarks': bad})
            assert code == 400 and result['error'] == 'invalid_data', bad
        assert service('load')[0]['revision'] == revision

        load(A)
        open_video()
        expect(jumps).to_have_count(0)
        seek(.5)
        assert page.evaluate('playerMarks.add("fallback A")')
        assert page.evaluate('''key => !!localStorage[key] && !localStorage[acctPref() + key] && !localStorage['bridge.bookmarks']''',
                             'bridge.account.' + A + '.bridge.bookmarks')
        load(B)
        open_video()
        expect(jumps).to_have_count(0)
        seek(.7)
        assert page.evaluate('playerMarks.add("fallback B")')
        load('legacy')
        open_video()
        expect(jumps).to_have_count(0)
        load(A)
        open_video()
        expect(jumps).to_have_text('0:00.5fallback A')
        page.evaluate('closePlay()')
        assert page.evaluate('playerMarks.clear() === false')
        expect(marks).to_be_hidden()
        assert not errors, errors
        print('PASS 书签数据校验、非托管账号隔离与关闭清理', flush=True)
        page.keyboard.press(',')
        page.locator('#playerKeys summary').click()
        fields = page.locator('#playerKeys select')
        expect(fields).to_have_count(10)
        fields.nth(3).select_option('a')
        expect(fields.first).to_have_value('d')
        load(A)
        expect(fields.nth(3)).to_have_value('a')
        open_video()
        seek(.5)
        note.fill('')
        note.press('a')
        expect(note).to_have_value('a')
        expect(jumps).to_have_count(1)
        page.evaluate('document.activeElement.blur()')
        page.keyboard.press('a')
        expect(jumps).to_have_count(2)
        page.keyboard.press('d')
        expect(b_button).to_be_enabled()
        seek(1.5)
        page.keyboard.press('b')
        page.wait_for_function('Math.abs(curVideo().currentTime - .5) < .1')
        page.keyboard.press('c')
        expect(status).to_have_text('未设置区间')
        page.keyboard.press('x')
        assert page.evaluate('curVideo().playbackRate === 1.25')
        page.keyboard.press('g')
        page.wait_for_function('curVideo().currentTime > 5')
        page.keyboard.press('h')
        page.wait_for_function('curVideo().currentTime < 1 && !curVideo().seeking')
        page.keyboard.press('s')
        expect(page.locator('#playerFramePreview')).to_be_visible()
        assert not errors, errors
        print('PASS 快捷键改键、跨重载、备注输入、循环、书签、调速、定位与截图', flush=True)
        browser.close()


if __name__ == '__main__':
    main()
