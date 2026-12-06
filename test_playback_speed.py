# -*- coding: utf-8 -*-
"""Offline Edge regression for playback speed, using generated media only."""
import base64
import io
import json
import wave
from pathlib import Path
from urllib.parse import urlsplit, parse_qs

from playwright.sync_api import sync_playwright
from diagnostics_ui_interactions_offline import fixture_html, ORIGIN
from bridge_test_util import launch

ROOT = Path(__file__).resolve().parent


def main():
    results, errors = [], []
    def check(name, ok, evidence=None):
        results.append(dict(name=name, passed=bool(ok), evidence=evidence))
        print(('PASS ' if ok else 'FAIL ') + name, flush=True)
        assert ok, evidence

    with sync_playwright() as pw:
        browser = launch(pw)
        generator = browser.new_page()
        encoded = generator.evaluate("""async () => {
          const canvas = document.createElement('canvas'); canvas.width=160; canvas.height=90;
          const g=canvas.getContext('2d'); g.fillStyle='#bba782'; g.fillRect(0,0,160,90);
          const stream=canvas.captureStream(10), chunks=[];
          const recorder=new MediaRecorder(stream,{mimeType:'video/webm;codecs=vp8'});
          const stopped=new Promise(resolve=>recorder.onstop=resolve);
          recorder.ondataavailable=e=>chunks.push(e.data);
          recorder.start();
          const timer=setInterval(()=>{g.fillStyle='#bba782';g.fillRect(0,0,160,90);g.fillStyle='#202020';g.fillText(String(Date.now()),5,45);},100);
          await new Promise(resolve=>setTimeout(resolve,3000)); recorder.stop(); await stopped;
          clearInterval(timer); stream.getTracks().forEach(t=>t.stop());
          return await new Promise(resolve=>{const reader=new FileReader();reader.onload=()=>resolve(reader.result.split(',')[1]);reader.readAsDataURL(new Blob(chunks,{type:'video/webm'}));});
        }""")
        video = base64.b64decode(encoded)
        generator.close()
        wav = io.BytesIO()
        with wave.open(wav, 'wb') as out:
            out.setnchannels(1); out.setsampwidth(2); out.setframerate(8000)
            out.writeframes(b'\0\0' * 8000 * 10)
        audio = wav.getvalue()
        context = browser.new_context(viewport={'width':1536,'height':864})
        html = fixture_html(3)
        def route_request(route):
            url = route.request.url
            parts = urlsplit(url)
            headers = {'Access-Control-Allow-Origin':'*'}
            if url == ORIGIN:
                route.fulfill(status=200,content_type='text/html; charset=utf-8',body=html)
            elif parts.path == '/resolve':
                aid = parse_qs(parts.query)['aweme_id'][0]
                route.fulfill(status=200,content_type='application/json',headers=headers,
                              body=json.dumps(dict(ok=True,kind='video',url=ORIGIN+'media/'+aid+'.webm')))
            elif parts.path.endswith('.webm'):
                route.fulfill(status=200,content_type='video/webm',body=video,headers=headers)
            elif parts.path.endswith('.wav'):
                route.fulfill(status=200,content_type='audio/wav',body=audio,headers=headers)
            elif route.request.resource_type == 'image':
                route.fulfill(status=200,content_type='image/png',body=base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aLs8AAAAASUVORK5CYII='))
            else:
                route.fulfill(status=200,content_type='application/json',body='{}',headers=headers)
        context.route('**/*', route_request)
        page = context.new_page()
        page.on('pageerror', lambda e: errors.append(str(e)))
        page.goto(ORIGIN)
        page.click('.tab[data-tab=like]')
        page.click('#grid .card[data-id="300000000"] .desc')
        page.wait_for_function("curVideo() && curVideo().readyState >= 2 && !curVideo().paused")
        page.evaluate('curVideo().pause()')
        check('normal speed by default', page.locator('#plspeed').input_value() == '1')
        for rate in ['0.5','0.75','1','1.25','1.5','1.75','2']:
            page.select_option('#plspeed', rate)
            value = page.evaluate('({rate:curVideo().playbackRate, pitch:curVideo().preservesPitch, paused:curVideo().paused})')
            check('select '+rate+'x immediately without resuming', value['rate'] == float(rate) and value['pitch'] and value['paused'], value)
        # Real decoded frames and clock progression prove the control affects actual playback.
        page.evaluate('curVideo().currentTime=0; startPlay(curVideo(),playId)')
        page.wait_for_function('!curVideo().paused && curVideo().currentTime > 0.1')
        clock = page.evaluate('({time:curVideo().currentTime,now:performance.now()})')
        page.wait_for_timeout(300)
        progress = page.evaluate('({time:curVideo().currentTime,now:performance.now()})')
        ratio = (progress['time']-clock['time']) / ((progress['now']-clock['now'])/1000)
        check('2x advances actual video clock', 1.4 < ratio < 2.6, ratio)
        page.evaluate('curVideo().pause()')
        page.click('#plnext')
        page.wait_for_function("curVideo() && curVideo().dataset.aid === '300000001' && curVideo().readyState >= 2")
        page.evaluate('curVideo().pause()')
        check('next/preloaded video inherits speed', page.evaluate('curVideo().playbackRate') == 2)
        page.evaluate('curVideo().dispatchEvent(new Event("ended"))')
        page.wait_for_function("curVideo() && curVideo().dataset.aid === '300000002' && curVideo().readyState >= 2")
        page.evaluate('curVideo().pause()')
        check('automatic advance inherits speed', page.evaluate('curVideo().playbackRate') == 2)
        page.locator('#plspeed').focus()
        old_id = page.evaluate('playId')
        old_volume = page.evaluate('volLevel')
        page.keyboard.press('ArrowDown')
        page.keyboard.press('ArrowLeft')
        check('select keyboard does not change volume or item', page.evaluate('playId') == old_id and page.evaluate('volLevel') == old_volume)
        page.select_option('#plspeed','1.5')
        page.locator('#plspeed').blur()
        page.evaluate("showImages({kind:'live',images:[{url:'"+ORIGIN+"photo.png',live:{url:'"+ORIGIN+"media/live.webm'}}],music:{url:'"+ORIGIN+"media/music.wav'}},playId)")
        page.wait_for_function("document.querySelector('video.vplive') && document.querySelector('audio.imgmusic').readyState >= 2")
        rates = page.evaluate("[...screenBox().querySelectorAll('video,audio')].map(v=>v.playbackRate)")
        check('live video and music inherit speed', rates == [1.5,1.5], rates)
        page.select_option('#plspeed','0.75')
        rates = page.evaluate("[...screenBox().querySelectorAll('video,audio')].map(v=>v.playbackRate)")
        check('live video and music update together', rates == [0.75,0.75], rates)
        page.evaluate('setVolEnabled(false)')
        check('official iframe mode disables speed', page.locator('#plspeed').is_disabled())
        page.evaluate('setVolEnabled(true)')
        check('local playback re-enables speed', page.locator('#plspeed').is_enabled())
        page.select_option('#plspeed','2')
        page.click('#plclose')
        page.click('#grid .card[data-id="300000000"] .desc')
        page.wait_for_function('curVideo() && curVideo().readyState >= 2')
        page.evaluate('curVideo().pause()')
        check('reopen retains session speed', page.evaluate('curVideo().playbackRate') == 2)
        page.select_option('#plspeed','1.25')
        page.locator('#plspeed').blur()
        output = ROOT / '_runs' / 'playback_speed'
        output.mkdir(parents=True,exist_ok=True)
        page.screenshot(path=str(output/'player.png'))
        rect = page.locator('#plspeed').bounding_box()
        check('selector fits viewport', rect and rect['x'] >= 0 and rect['y']+rect['height'] <= 864, rect)
        for width, height in [(1280,720),(900,700),(700,600)]:
            page.set_viewport_size({'width':width,'height':height})
            page.locator('#plspeed').scroll_into_view_if_needed()
            bounds = page.locator('#plspeed').bounding_box()
            check('selector visible at %dx%d' % (width,height), bounds and bounds['x'] >= 0 and bounds['x']+bounds['width'] <= width and bounds['y'] >= 0 and bounds['y']+bounds['height'] <= height, bounds)
        check('no JavaScript errors', not errors, errors)
        # Check the rebuilt deliverable, with all external requests still intercepted.
        context.unroute('**/*',route_request)
        production = (ROOT/'douyin_data'/'Bridge.html').read_text(encoding='utf-8')
        html = production
        context.route('**/*',route_request)
        page.goto(ORIGIN)
        check('rebuilt production page contains speed choices', page.locator('#plspeed option').count() == 7)
        check('production page initializes without errors', not errors, errors)
        (output/'report.json').write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding='utf-8')
        browser.close()
    print('All %d playback speed checks passed.' % len(results))


if __name__ == '__main__':
    main()
