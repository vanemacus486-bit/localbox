# -*- coding: utf-8 -*-
"""Decode local synthetic WAV in real media elements, then verify cleanup."""
import io
import json
import wave
from playwright.sync_api import sync_playwright
from bridge_test_util import launch
from diagnostics_ui_interactions_offline import fixture_html

ORIGIN = 'http://bridge-media.fixture.test/'

def wav_fixture():
    output = io.BytesIO()
    with wave.open(output, 'wb') as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(8000)
        wav.writeframes(b'\x00\x00' * 8000 * 30)
    return output.getvalue()

def main():
    failures, errors = [], []
    html, media = fixture_html(3), wav_fixture()
    with sync_playwright() as pw:
        browser = launch(pw)
        try:
            context = browser.new_context(service_workers='block')
            def route(r):
                if r.request.url == ORIGIN:
                    r.fulfill(status=200,content_type='text/html; charset=utf-8',body=html)
                elif r.request.url.startswith(ORIGIN+'fixture.wav'):
                    r.fulfill(status=200,content_type='audio/wav',body=media,headers={'Accept-Ranges':'bytes'})
                else:
                    r.abort()
            context.route('**/*',route)
            page = context.new_page()
            page.on('pageerror',lambda e: errors.append(str(e)))
            for tag in ('audio','video'):
                for action in ('clearScreen','closePlay'):
                    page.goto(ORIGIN,wait_until='load')
                    page.evaluate('''async (tag) => {
                        playMedia=()=>{}; openPlay(DATA.fav[0].aweme_id);
                        const el=document.createElement(tag); el.muted=true; el.loop=true;
                        el.src='/fixture.wav'; screenBox().appendChild(el); window.__media=el;
                        await el.play();
                    }''',tag)
                    page.wait_for_function('__media.readyState >= 2 && __media.currentTime > 0.05')
                    before=page.evaluate('({ready:__media.readyState,paused:__media.paused,time:__media.currentTime})')
                    page.evaluate('(action)=>window[action]()',action)
                    result=page.evaluate('''() => ({paused:__media.paused,src:__media.hasAttribute('src'),
                        connected:__media.isConnected,ready:__media.readyState})''')
                    ok=result['paused'] and not result['src'] and not result['connected'] and result['ready']==0
                    name=f'{action} releases decoded {tag}'
                    print(('PASS ' if ok else 'FAIL ')+name+' '+json.dumps(dict(before=before,after=result)),flush=True)
                    if not ok: failures.append(name)
            print('Browser errors:',errors)
            if errors: failures.append('browser errors')
        finally:
            browser.close()
    return 1 if failures else 0

if __name__=='__main__':
    raise SystemExit(main())
