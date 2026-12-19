"""Exercise the built settings panel in Edge without connecting to a real account."""
from pathlib import Path
from urllib.parse import urlsplit
from playwright.sync_api import expect, sync_playwright
from bridge_test_util import launch

PAGE = Path(__file__).resolve().parent / 'douyin_data' / 'Bridge.html'
URL = 'http://127.0.0.1:39022/'


def respond(route):
    path = urlsplit(route.request.url).path
    if route.request.url == URL:
        route.fulfill(content_type='text/html; charset=utf-8', body=PAGE.read_bytes())
    elif path == '/bridge-account.js':
        route.fulfill(content_type='application/javascript', body=(
            'window.BRIDGE_ACCOUNT={managed:true,id:"legacy",managerPort:39022,managerToken:"fixture"};'))
    elif path == '/accounts':
        route.fulfill(json={'ok': True, 'active': 'legacy', 'task': {'state': 'idle'},
                            'accounts': [{'id': 'legacy', 'verified': True, 'name': 'Test'}]})
    elif path == '/personal/load':
        route.fulfill(json={'ok': True, 'revision': 1, 'data': {}})
    elif path == '/excluded':
        route.fulfill(json={'ok': True, 'items': [], 'ids': []})
    else:
        route.abort()


def main():
    with sync_playwright() as pw:
        browser = launch(pw, headless=True)
        page = browser.new_page(viewport={'width': 1536, 'height': 864}, service_workers='block')
        page.set_default_timeout(5000)
        page.route('**/*', respond)
        errors = []
        page.on('pageerror', lambda exc: errors.append(str(exc)))
        page.goto(URL)
        page.wait_for_function('personalReady')
        panel = page.locator('body > #set')
        expect(panel).to_be_hidden()
        expect(page.locator('.hint #setopen2')).to_have_count(1)
        expect(page.locator('#setopen')).to_be_visible()
        for button in ('upd', 'updfull'):
            expect(page.locator('#' + button)).to_have_count(1)
        page.keyboard.press(',')
        expect(panel).to_be_visible()
        expect(page.locator('#setclose')).to_be_focused()
        expect(panel.locator('#setnav .snavitem')).to_have_text(['显示', '维护', '账号'])
        expect(panel.locator('.pane.on h3')).to_have_text(['外观', '每行视频数', '这一页', '播放快捷键'])
        page.keyboard.press('3')
        expect(page.locator('body')).to_have_attribute('data-tab', 'fav')
        panel.locator('#setnav [data-pane="misc"]').click()
        expect(panel.locator('.pane.on h3')).to_have_text(['已移出（分类）', '个人数据'])
        for name in ('excsum', 'personalBackup', 'personalRestore', 'personalPath'):
            expect(panel.locator('#' + name)).to_be_visible()
        expect(panel.locator('#personalBackup')).to_be_enabled()
        expect(panel.locator('#personalRestore')).to_be_disabled()
        search = panel.locator('#setsearch')
        search.fill('账号')
        expect(panel.locator('#account-panel')).to_be_visible()
        for term in ('个人数据', '备份', '恢复', '迁移'):
            search.fill(term)
            expect(panel.locator('#setnav [data-pane="misc"]')).to_be_visible()
            expect(panel.locator('#personalBackup')).to_be_visible()
        search.fill('')
        panel.locator('#setclose').focus()
        page.keyboard.press('Escape')
        expect(panel).to_be_hidden()
        page.keyboard.press('4')
        expect(page.locator('body')).to_have_attribute('data-tab', 'bin')
        page.locator('#setopen').click()
        expect(panel).to_be_visible()
        page.mouse.click(12, 12)
        expect(panel).to_be_hidden()
        page.locator('#setopen').click()
        panel.locator('#setclose').click()
        expect(panel).to_be_hidden()
        assert not errors, errors
        browser.close()
    print('PASS built settings, keyboard guard, search, personal controls, overlay and close')


if __name__ == '__main__':
    main()
