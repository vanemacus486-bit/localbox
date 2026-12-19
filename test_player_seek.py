# -*- coding: utf-8 -*-
"""Offline browser regression. The embedded VP8 clip contains 5 s red, then 5 s blue."""
import base64
import json
import re
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import sync_playwright

from bridge_test_util import launch
from diagnostics_ui_interactions_offline import ORIGIN, fixture_html

MODULE = Path(__file__).resolve().parent / 'assets' / 'frontend' / 'player-seek.js'
VIDEO = base64.b64decode('''
GkXfo59ChoEBQveBAULygQRC84EIQoKEd2VibUKHgQJChYECGFOAZwEAAAAAAATxEU2bdLpNu4tTq4QVSalmU6yBoU27i1Or
hBZUrmtTrIHWTbuMU6uEElTDZ1OsggEyTbuMU6uEHFO7a1OsggR/7AEAAAAAAABZAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA
AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAVSalmsCrX
sYMPQkBNgIxMYXZmNjMuMS4xMDJXQYxMYXZmNjMuMS4xMDJEiYhAw4gAAAAAABZUrmvXrgEAAAAAAABO14EBc8WIEdVlZRz8
zVycgQAitZyDdW5kiIEAhoVWX1ZQOIOBASPjg4QdzWUA4JCwgSC6gRKagQJVsIRVuYEBVe6BAOwBAAAAAAAAAgAAElTDZ/pz
c59jwIBnyJlFo4dFTkNPREVSRIeMTGF2ZjYzLjEuMTAyc3PVY8CLY8WIEdVlZRz8zVxnyKBFo4dFTkNPREVSRIeTTGF2YzYz
LjEuMTAyIGxpYnZweGfIoUWjiERVUkFUSU9ORIeTMDA6MDA6MTAuMDAwMDAwMDAwAB9DtnVBneeBAKO+gQAAgBADAJ0BKiAA
EgAARwiFhYiFhIgCAgJ1qgP4A/oCCFkMvQD+/W7z/+OZNzDE/45t//FhPA4oyP/xUQCjlYEB9ACxAQAFEKwAGAAYWC/0AAhw
AKOVgQPoALEBAAUQrAAYABhYL/QACHAAo5WBBdwAsQEABRCsABgAGFgv9AAIcACjvoEH0IAQAwCdASogABIAAEcIhYWIhYSI
AgICdaoD+AP6AghZDL0A/v1u8//jmTcwxP+Obf/xYTwOKMj/8VEAo5WBCcQAsQEABRCsABgAGFgv9AAIcACjlYELuACxAQAF
EKwAGAAYWC/0AAhwAKOVgQ2sALEBAAUQrAAYABhYL/QACHAAo76BD6CAEAMAnQEqIAASAABHCIWFiIWEiAICAnWqA/gD+gII
WQy9AP79bvP/45k3MMT/jm3/8WE8DijI//FRAKOVgRGUALEBAAUQrAAYABhYL/QACHAAo7eBE4iAMAIAnQEqIAASAAQHCIWF
iIWEiBWCAAqSuadA/vJmr//64D//nAf/84D+Zb/1VT1+KTGAH0O2dUEl54IVfKOXgQAAANEBABAQrAAYAB5AL/QAAvYA5ECj
lYEB9ACxAQAQEKwAGAAYWC/0AAhwAKOVgQPoALEBABAQrAAYABhYL/QACHAAo72BBdyA0AIAnQEqIAASAABHCIWFiIWEiAIC
AnWqA/gCCCEIPQD+/00S//xYV/FhX8WFf/FhX/z8zu3F/OYAo5WBB9AAsQEABRCsABgAGFgv9AAIcACjlYEJxACxAQAFEKwA
GAAYWC/0AAhwAKOVgQu4ALEBAAUQrAAYABhYL/QACHAAo72BDayA0AIAnQEqIAASAABHCIWFiIWEiAICAnWqA/gCCCEIPQD+
/00S//xYV/FhX8WFf/FhX/z8zu3F/OYAo5WBD6AAsQEABRCsABgAGFgv9AAIcAAcU7tr7buPs4EAt4r3gQHxggGx8IEDu5Cz
ggfQt4r3gQHxggGx8IGIu5Gzgg+gt4v3gQHxggGx8IIBDbuRs4ITiLeL94EB8YIBsfCCAWS7kLOCG1i3iveBAfGCA1TwgUu7
kLOCIyi3iveBAfGCA1Twgc8=
''')


def route_fixture(route, html):
    url = route.request.url
    parts = urlsplit(url)
    headers = {'Access-Control-Allow-Origin': '*'}
    if url == ORIGIN:
        route.fulfill(content_type='text/html; charset=utf-8', body=html)
    elif parts.path == '/resolve':
        item = parse_qs(parts.query)['aweme_id'][0]
        route.fulfill(content_type='application/json', headers=headers,
                      body=json.dumps(dict(ok=True, kind='video', url=f'{ORIGIN}{item}.webm')))
    elif parts.path == '/preview-unavailable.webm':
        route.fulfill(status=404)
    elif parts.path.endswith('.webm') and url.startswith(ORIGIN):
        headers['Accept-Ranges'] = 'bytes'
        byte_range = re.fullmatch(r'bytes=(\d+)-(\d*)', route.request.headers.get('range', ''))
        if byte_range:
            first, last = byte_range.groups()
            start, end = int(first), min(int(last) if last else len(VIDEO) - 1, len(VIDEO) - 1)
            headers['Content-Range'] = f'bytes {start}-{end}/{len(VIDEO)}'
            route.fulfill(status=206, content_type='video/webm', headers=headers, body=VIDEO[start:end + 1])
        else:
            route.fulfill(content_type='video/webm', headers=headers, body=VIDEO)
    else:
        route.fulfill(content_type='application/json', headers=headers, body='{}')


def test_player_seek():
    html = fixture_html(3)
    errors = []
    with sync_playwright() as pw:
        browser = launch(pw)
        context = browser.new_context(viewport={'width': 1280, 'height': 720}, has_touch=True,
                                      service_workers='block')
        context.route('**/*', lambda route: route_fixture(route, html))
        page = context.new_page()
        page.set_default_timeout(6000)
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.add_init_script('''
            const source = Object.getOwnPropertyDescriptor(HTMLMediaElement.prototype, 'src');
            window.previewLoads = [];
            Object.defineProperty(HTMLMediaElement.prototype, 'src', {
              ...source,
              set(url) {
                // Adjacent preloads set data.aid before assigning src.
                if (this.tagName === 'VIDEO' && !this.isConnected && !this.dataset.aid) {
                  previewLoads.push(this);
                  if (window.breakPreview) url = '/preview-unavailable.webm';
                }
                source.set.call(this, url);
              }
            });
        ''')
        page.goto(ORIGIN)
        if not page.locator('#player-seek-style').count():
            page.add_script_tag(path=str(MODULE))
        page.click('.tab[data-tab=like]')
        page.click('#grid .card[data-id="300000000"] .desc')
        page.wait_for_function('curVideo()?.readyState >= 3 && !curVideo().paused')
        assert page.evaluate('previewLoads.length') == 0
        assert page.locator('#playerHud').is_hidden()
        if page.evaluate('Boolean(document.fullscreenElement)'):
            page.keyboard.press('f')
            page.wait_for_function('!document.fullscreenElement')
        page.keyboard.press('m')
        page.select_option('#plspeed', '1.25')
        page.locator('#plspeed').blur()
        surface = page.locator('#play video.vp')
        surface.click()
        page.wait_for_function('curVideo().paused')
        surface.click()
        page.wait_for_function('!curVideo().paused')
        page.mouse.down()
        page.wait_for_function('curVideo().playbackRate === 2')
        assert page.evaluate('curVideo().defaultPlaybackRate') == 1.25
        assert page.locator('#plspeed').input_value() == '1.25'
        page.mouse.up()
        assert page.evaluate('curVideo().playbackRate === 1.25 && !curVideo().paused')
        print('PASS tap toggles playback and hold restores the exact rate', flush=True)

        for event in ['pointercancel', 'blur']:
            page.mouse.down()
            page.wait_for_function('curVideo().playbackRate === 2')
            if event == 'pointercancel':
                page.evaluate("curVideo().dispatchEvent(new PointerEvent('pointercancel', {pointerId: 1, bubbles: true}))")
            else:
                page.evaluate("window.dispatchEvent(new Event('blur'))")
            assert page.evaluate('curVideo().playbackRate') == 1.25
            page.mouse.up()
            assert page.evaluate('!curVideo().paused')
        page.mouse.down()
        page.wait_for_function('curVideo().playbackRate === 2')
        page.evaluate('window.previousVideo = curVideo()')
        page.keyboard.press('ArrowRight')
        page.wait_for_function("curVideo()?.dataset.aid === '300000001' && curVideo().readyState >= 2")
        page.mouse.up()
        assert page.evaluate('previousVideo.playbackRate === 1.25 && curVideo().playbackRate === 1.25 && !curVideo().paused')
        print('PASS cancellation, blur and switching items clear the hold', flush=True)

        page.keyboard.press('Space')
        page.wait_for_function('curVideo().paused')
        page.evaluate('curVideo().currentTime = 1')
        page.wait_for_function('!curVideo().seeking')
        track = page.locator('#ctrack')
        tooltip = page.locator('#player-seek-preview')
        thumb = tooltip.locator('canvas')
        bounds = track.bounding_box()
        x, y = bounds['x'], bounds['y'] + bounds['height'] / 2
        width = bounds['width']
        page.mouse.move(x + width * .25, y)
        tooltip.wait_for(state='visible')
        assert re.fullmatch(r'0:02\.\d{3}', tooltip.locator('span').inner_text())
        thumb.wait_for(state='visible')
        pixel = '(c) => Array.from(c.getContext("2d").getImageData(80,45,1,1).data)'
        red = thumb.evaluate(pixel)
        assert red[0] > 200 and red[2] < 50, red
        assert page.evaluate('curVideo().currentTime') == 1
        page.mouse.down()
        page.mouse.move(x + width * .75, y, steps=4)
        assert re.fullmatch(r'0:07\.\d{3}', tooltip.locator('span').inner_text())
        thumb.wait_for(state='visible')
        blue = thumb.evaluate(pixel)
        assert blue[2] > 200 and blue[0] < 50, blue
        assert page.evaluate('curVideo().currentTime') == 1
        assert float(track.input_value()) > 700
        page.mouse.up()
        page.wait_for_function('!curVideo().seeking && Math.abs(curVideo().currentTime - 7.5) < .03')
        assert page.evaluate('curVideo().paused && previewLoads.length === 1')
        before = page.evaluate('curVideo().currentTime')
        page.keyboard.press('ArrowLeft')
        page.wait_for_function(
            "before => !curVideo().seeking && curVideo().currentTime < before && playId === '300000001'",
            arg=before,
        )
        print('PASS hover and drag decode the expected frames and seek only on commit', flush=True)

        page.mouse.move(x + width * .5, y)
        page.mouse.down()
        page.mouse.move(x + width * .9, y)
        before = page.evaluate('curVideo().currentTime')
        page.evaluate("document.querySelector('#ctrack').dispatchEvent(new PointerEvent('pointercancel', {pointerId:1,bubbles:true}))")
        page.mouse.up()
        assert page.evaluate('curVideo().currentTime') == before
        assert tooltip.is_hidden()
        assert page.evaluate("!previewLoads[0].hasAttribute('src')")
        page.mouse.move(x, y - 60)
        page.evaluate('window.breakPreview = true')
        page.mouse.move(x + width * .6, y)
        page.wait_for_function('previewLoads.length === 2 && !previewLoads[1].hasAttribute("src")')
        assert tooltip.is_visible() and thumb.is_hidden()
        assert re.fullmatch(r'0:0[56]\.\d{3}', tooltip.locator('span').inner_text())
        page.mouse.click(x + width * .4, y)
        page.wait_for_function('!curVideo().seeking && Math.abs(curVideo().currentTime - 4) < .03')
        assert page.evaluate('curVideo().paused')
        print('PASS cancelled drags and decoder failures preserve playback and time-only seeking', flush=True)

        page.click('#plbig')
        page.wait_for_function('document.fullscreenElement?.id === "play"')
        assert tooltip.is_hidden()
        track.hover()
        tooltip.wait_for(state='visible')
        assert tooltip.evaluate('(el) => document.fullscreenElement.contains(el)')
        page.keyboard.press('m')
        assert page.locator('#playerHud').is_hidden()
        tooltip.wait_for(state='hidden')
        surface.click()
        page.wait_for_function('!curVideo().paused')
        page.mouse.down()
        page.wait_for_function('curVideo().playbackRate === 2')
        page.mouse.up()
        assert page.evaluate('curVideo().playbackRate === 1.25 && !curVideo().paused')
        assert tooltip.is_hidden()
        print('PASS fullscreen remains clean', flush=True)

        touch = context.new_cdp_session(page)
        bounds = surface.bounding_box()
        center = {'x': bounds['x'] + bounds['width'] / 2, 'y': bounds['y'] + bounds['height'] / 2}
        touch.send('Input.dispatchTouchEvent', {'type': 'touchStart', 'touchPoints': [center]})
        page.wait_for_function('curVideo().playbackRate === 2')
        touch.send('Input.dispatchTouchEvent', {'type': 'touchEnd', 'touchPoints': []})
        assert page.evaluate('curVideo().playbackRate === 1.25 && !curVideo().paused')
        page.touchscreen.tap(center['x'], center['y'])
        page.wait_for_function('curVideo().paused')
        assert not errors, errors
        print('PASS touch hold and tap remain distinct in fullscreen', flush=True)
        browser.close()


if __name__ == '__main__':
    test_player_seek()
