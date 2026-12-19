"""Synthetic player-frame regression. Run python -B test_player_frame.py.

Requires Playwright and Edge. The embedded video is a synthetic color pattern.
"""
from base64 import b64decode
import struct
import tempfile
import unittest
from pathlib import Path

from playwright.sync_api import sync_playwright


MODULE = Path(__file__).resolve().parent / 'assets/frontend/player-frame.js'
ORIGIN = 'http://127.0.0.1:43101/'
FOREIGN_VIDEO = 'http://127.0.0.1:43102/video.webm'
# A 64 × 48 red/blue VP8 clip generated from lavfi color and drawbox.
VIDEO = b64decode(
    'GkXfo59ChoEBQveBAULygQRC84EIQoKEd2VibUKHgQJChYECGFOAZwH/////////EU2bdKtNu4tTq4QVSalm'
    'U6yBoU27i1OrhBZUrmtTrIHLTbuMU6uEElTDZ1OsggEY7AEAAAAAAABoAAAAAAAAAAAAAAAAAAAAAAAAAAAA'
    'AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA'
    'AAAAAAAAAAAAAAAAAAAAAAAAAAAVSalmpSrXsYMPQkBNgIxMYXZmNjMuMS4xMDJXQYxMYXZmNjMuMS4xMDIW'
    'VK5ryK4BAAAAAAAAP9eBAXPFiAOmQM5dldaAnIEAIrWcg3VuZIiBAIaFVl9WUDiDgQEj44OEBfXhAOCQsIFA'
    'uoEwmoECVbCEVbmBARJUw2fWc3OfY8CAZ8iZRaOHRU5DT0RFUkSHjExhdmY2My4xLjEwMnNzsWPAi2PFiAOm'
    'QM5dldaAZ8igRaOHRU5DT0RFUkSHk0xhdmM2My4xLjEwMiBsaWJ2cHgfQ7Z1QNHngQCj1IEAAIDwBACdASpA'
    'ADAAAEcIhYWIhYSIAgICddUL+A/gDylTEeA/gD+wH8BA+N3fhx548ZOA/v4MsBAV7/Aqp/hfwf+2aP1cJGMY'
    'c4v/s6OiP/+hQKOWgQBkANEBAAUQrAAYABhYL/QACIwAAKOWgQDIANEBAAUQrAAYABhYL/QACIwAAKOWgQEs'
    'ANEBAAUQrAAYABhYL/QACIwAAKOWgQGQANEBAAUQrAAYABhYL/QACIwAAKOWgQH0ANEBAAUQrAAYABhYL/QA'
    'CIwAAA=='
)
PAGE = '''<!doctype html><meta charset="utf-8"><title>Local Box</title>
<style>
  #play { background: #262628; color: white; padding: 12px; }
  video { display: block; width: 160px; }
</style>
<div class="card"></div>
<button id="full">全屏</button>
<div id="play" class="on" data-media="video">
  <div class="player-media"></div>
  <div id="playerMore"><div class="pbody"><div class="psec">
    <div class="plab">动作</div>
    <div class="two"><button id="plopen">在抖音打开</button></div>
  </div></div></div>
</div>
<script>
const box = document.querySelector('#play');
const media = box.querySelector('.player-media');
let video;
document.querySelector('#full').onclick = () => box.requestFullscreen();
window.loadVideo = (url, id, reuse = false) => {
  box.classList.add('on');
  box.dataset.media = 'video';
  if (!reuse) {
    video = document.createElement('video');
    video.className = 'vp';
    video.muted = true;
    video.preload = 'auto';
    media.replaceChildren(video);
  }
  video.dataset.aid = id;
  video.src = url;
  document.dispatchEvent(new CustomEvent('bridge:playchange', {detail: {id}}));
};
window.closeVideo = () => {
  document.dispatchEvent(new Event('bridge:playclose'));
  box.classList.remove('on');
  video.pause();
  video.removeAttribute('src');
  video.load();
  media.replaceChildren();
};
</script>'''


class PlayerFrameTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pw = sync_playwright().start()
        cls.addClassCleanup(cls.pw.stop)
        cls.browser = cls.pw.chromium.launch(channel='msedge')
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        self.page = self.browser.new_page(accept_downloads=True)
        self.page.set_default_timeout(5000)
        self.addCleanup(self.page.close)
        self.errors = []
        self.page.on('pageerror', lambda error: self.errors.append(str(error)))
        self.page.route('**/*', self.route)
        self.page.goto(ORIGIN)
        self.page.add_script_tag(path=MODULE)
        self.preview = self.page.locator('#playerFramePreview')
        self.notice = self.page.locator('#playerFrameNotice')

    def tearDown(self):
        self.assertEqual(self.errors, [])

    def route(self, route):
        url = route.request.url
        if url == ORIGIN:
            route.fulfill(content_type='text/html; charset=utf-8', body=PAGE)
        elif url in (ORIGIN + 'video.webm', ORIGIN + 'second.webm', FOREIGN_VIDEO):
            route.fulfill(content_type='video/webm', body=VIDEO)
        else:
            route.abort()

    def load(self, url=ORIGIN + 'video.webm', work='first', reuse=False):
        self.page.evaluate('args => loadVideo(...args)', [url, work, reuse])
        self.page.wait_for_function('video.readyState >= 2 && video.videoWidth === 64')

    def pixels(self):
        return self.preview.locator('img').evaluate('''async image => {
          await image.decode();
          const canvas = document.createElement('canvas');
          canvas.width = image.naturalWidth;
          canvas.height = image.naturalHeight;
          const context = canvas.getContext('2d');
          context.drawImage(image, 0, 0);
          return [canvas.width, canvas.height,
            ...context.getImageData(10, 24, 1, 1).data,
            ...context.getImageData(54, 24, 1, 1).data];
        }''')

    def test_capture_download_and_escape(self):
        self.load()
        self.page.add_script_tag(path=MODULE)
        self.assertEqual(self.page.locator('#playerMore .pbody .psec #plsnapshot').count(), 1)
        self.page.locator('#plsnapshot').press('Space')
        self.preview.wait_for(state='visible')
        width, height, red, _, blue, alpha, red2, _, blue2, alpha2 = self.pixels()
        self.assertEqual((width, height, alpha, alpha2), (64, 48, 255, 255))
        self.assertGreater(red, 190)
        self.assertLess(blue, 50)
        self.assertLess(red2, 50)
        self.assertGreater(blue2, 190)
        with self.page.expect_download() as download:
            self.page.get_by_role('button', name='保存 PNG').click()
        with tempfile.TemporaryDirectory() as directory:
            saved = Path(directory) / 'capture.png'
            download.value.save_as(saved)
            self.assertTrue(download.value.suggested_filename.endswith('.png'))
            data = saved.read_bytes()
            self.assertEqual(data[:8], b'\x89PNG\r\n\x1a\n')
            self.assertEqual(struct.unpack_from('>II', data, 16), (64, 48))
        self.page.keyboard.press('Escape')
        self.assertFalse(self.preview.is_visible())
        self.assertTrue(self.page.locator('#play.on').is_visible())

    def test_copy_reports_completion_or_failure(self):
        self.load()
        self.assertTrue(self.page.evaluate('playerFrame.snapshot()'))
        self.page.evaluate('''() => {
          window.finishCopy = null;
          window.copyTypes = null;
          Object.defineProperty(navigator.clipboard, 'write', {value: ([item]) => {
            window.copyTypes = item.types;
            return new Promise((resolve, reject) => {
              window.finishCopy = ok => ok ? resolve() : reject(new Error('clipboard unavailable'));
            });
          }});
        }''')
        copy = self.page.get_by_role('button', name='复制 PNG')
        status = self.preview.get_by_role('status')
        copy.click()
        self.assertEqual(self.page.evaluate('copyTypes'), ['image/png'])
        self.assertEqual(status.inner_text(), '')
        self.page.evaluate('finishCopy(true)')
        self.assertEqual(status.inner_text(), '已复制 PNG')
        copy.click()
        self.assertEqual(status.inner_text(), '')
        self.page.evaluate('finishCopy(false)')
        self.assertIn('复制失败', status.inner_text())
        self.assertTrue(self.preview.is_visible())

    def test_no_unready_seeking_iframe_gallery_or_tainted_capture(self):
        self.assertFalse(self.page.evaluate('playerFrame.snapshot()'))
        self.assertIn('尚未就绪', self.notice.inner_text())
        self.load(FOREIGN_VIDEO)
        self.assertFalse(self.page.evaluate('playerFrame.snapshot()'))
        self.assertIn('视频源限制', self.notice.inner_text())
        self.assertFalse(self.preview.is_visible())
        self.load()
        self.assertFalse(self.page.evaluate('video.currentTime = .15; playerFrame.snapshot()'))
        self.assertIn('定位', self.notice.inner_text())
        self.page.evaluate("media.replaceChildren(document.createElement('iframe'))")
        self.assertFalse(self.page.evaluate('playerFrame.pip()'))
        self.assertIn('外部播放器', self.notice.inner_text())
        self.page.evaluate("media.replaceChildren(); box.dataset.media = 'gallery'")
        self.assertFalse(self.page.evaluate('playerFrame.snapshot()'))
        self.assertIn('图文和实况', self.notice.inner_text())

    def test_fullscreen_switch_close_and_pending_encode(self):
        self.load()
        self.page.locator('#full').click()
        self.page.wait_for_function('document.fullscreenElement === box')
        self.assertTrue(self.page.evaluate('playerFrame.snapshot()'))
        self.preview.wait_for(state='visible')
        self.assertEqual(self.pixels()[:2], [64, 48])
        self.load(ORIGIN + 'second.webm', 'second', reuse=True)
        self.assertFalse(self.preview.is_visible())
        self.assertTrue(self.page.evaluate('document.fullscreenElement === box'))
        self.assertFalse(self.page.evaluate('''async () => {
          const pending = playerFrame.snapshot();
          closeVideo();
          return await pending;
        }'''))
        self.assertFalse(self.preview.is_visible())
        self.load()
        self.assertTrue(self.page.evaluate('playerFrame.snapshot()'))
        self.page.evaluate('closeVideo()')
        self.assertFalse(self.preview.is_visible())
        self.assertIsNone(self.preview.locator('img').get_attribute('src'))

    def test_video_element_fullscreen_snapshot(self):
        self.load()
        self.page.locator('#full').evaluate('button => button.onclick = () => video.requestFullscreen()')
        self.page.locator('#full').click()
        self.page.wait_for_function('document.fullscreenElement === video')
        self.assertTrue(self.page.evaluate('playerFrame.snapshot()'))
        self.preview.wait_for(state='visible')
        self.assertEqual(self.pixels()[:2], [64, 48])
        self.page.get_by_role('button', name='关闭预览').click()
        self.assertTrue(self.page.evaluate('document.fullscreenElement === video'))

    def test_picture_in_picture_toggle_switch_and_close(self):
        self.load()
        self.assertTrue(self.page.evaluate('document.pictureInPictureEnabled'))
        button = self.page.locator('#plpip')
        button.click()
        self.page.wait_for_function('document.pictureInPictureElement === video')
        self.assertEqual(button.inner_text(), '退出画中画')
        button.click()
        self.page.wait_for_function('!document.pictureInPictureElement')
        self.page.locator('#full').click()
        self.page.wait_for_function('document.fullscreenElement === box')
        button.click()
        self.page.wait_for_function('document.pictureInPictureElement === video')
        self.load(ORIGIN + 'second.webm', 'second', reuse=True)
        self.page.wait_for_function('!document.pictureInPictureElement')
        button.click()
        self.page.wait_for_function('document.pictureInPictureElement === video')
        self.page.evaluate('closeVideo()')
        self.page.wait_for_function('!document.pictureInPictureElement')
        self.load()
        self.page.evaluate('video.disablePictureInPicture = true')
        self.assertFalse(self.page.evaluate('playerFrame.pip()'))
        self.assertIn('不支持画中画', self.notice.inner_text())


if __name__ == '__main__':
    unittest.main(verbosity=2)
