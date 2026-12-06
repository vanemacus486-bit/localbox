"""Focused account UI patches: synthetic DOM/API only, no remote login."""
from pathlib import Path
import unittest
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent


class AccountPatchUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.playwright = sync_playwright().start()
        cls.browser = cls.playwright.chromium.launch(channel='msedge', headless=True)

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()

    def setUp(self):
        self.page = self.browser.new_page()
        self.page.route('**/*', lambda route: route.abort())
        self.addCleanup(self.page.close)
        self.page.set_content('''<div id="setnav"><i class="snone"></i></div>
<div id="set"><div class="spane"></div></div>
<section id="account-update-help"><h3>旧标题</h3><p>旧说明1</p><p>旧说明2</p><p>旧说明3</p></section>
<button id="updBtn"></button><button id="updFullBtn"></button>''')
        self.page.evaluate('''() => {
window.BRIDGE_ACCOUNT={managed:true,id:'legacy'};
window.state={ok:true,active:'legacy',accounts:[{id:'legacy',name:'原有账号',verified:false}],task:{state:'idle'}};
window.calls=[]; window.poll=null;
// Match the globals supplied by the assembled base runtime in production.
window.updBtn=document.getElementById('updBtn');
window.updFullBtn=document.getElementById('updFullBtn');
window.setSyncStatus=(state,message)=>{window.lastSyncStatus={state,message};};
window.setInterval=fn=>{window.poll=fn;};
window.fetch=async(url,opts)=>{calls.push({url,opts});return {ok:!window.fail,json:async()=>window.fail?{ok:false,message:'合成网络错误'}:state};};
}''')
        self.page.add_script_tag(path=str(ROOT / 'assets/frontend/accounts.js'))
        self.page.wait_for_function('window.poll!==null && document.getElementById("account-current").textContent.includes("原有账号")')

    def test_unverified_scan_buttons_explain_and_offer_both_login_paths(self):
        for selector in ('#updBtn', '#updFullBtn', '#account-sync'):
            self.page.evaluate('calls.length=0')
            self.page.locator('#account-guide').evaluate('(e)=>e.hidden=true')
            self.page.locator(selector).evaluate('(e)=>e.click()')
            self.assertTrue(self.page.locator('#account-guide').is_visible())
            self.assertIn('扫码确认后自动同步', self.page.locator('#account-guide-status').inner_text())
            self.assertFalse(self.page.locator('#account-sync').is_disabled())
            self.assertFalse(self.page.evaluate('calls.some(c=>c.url.endsWith("/sync"))'))
            self.assertTrue(self.page.locator('#account-guide-login').is_visible())
            self.assertTrue(self.page.locator('#account-guide-add').is_visible())
            self.page.evaluate('poll()')
            self.assertIn('旧库归属不变', self.page.locator('#account-guide-status').inner_text())
        self.assertIn('均保留本地已有作品', self.page.locator('#account-update-help').inner_text())

    def test_cancellation_message_depends_on_kind(self):
        for kind, expected in [('login', '已取消登录'), ('sync', '可从断点继续')]:
            self.page.evaluate('(kind)=>{state.task={kind,state:"cancelled"};return poll();}', kind)
            text = self.page.locator('#account-status').inner_text()
            self.assertIn(expected, text)
            if kind == 'login':
                self.assertNotIn('同步进度已保存', text)

    def test_login_success_is_independent_of_sync_task_and_survives_reinitialization(self):
        self.page.evaluate('''() => {
          state.accounts=[{id:'legacy',name:'合成账号',verified:true,session:{state:'logged_in'}}];
          state.task={id:'sync-1',kind:'sync',account:'legacy',state:'running',
            login_result:{state:'success',account:'legacy'},progress:{kind:'verify'}};
          return poll();
        }''')
        for selector in ('#account-login-result', '#account-guide-login-result'):
            self.assertIn('登录成功', self.page.locator(selector).inner_text())
            self.assertFalse(self.page.locator(selector).get_attribute('hidden'))
        self.page.evaluate('''() => {
          state.task.state='failed';state.task.message='合成网络中断';return poll();
        }''')
        self.assertIn('登录成功', self.page.locator('#account-guide-login-result').inner_text())
        self.assertIn('同步失败', self.page.locator('#account-status').inner_text())
        self.assertIn('合成网络中断', self.page.locator('#account-status').inner_text())
        self.assertFalse(self.page.locator('#account-guide-retry').is_hidden())
        # Simulate loading the frontend after manager restart, without ever seeing
        # a login task or its short-lived complete state.
        self.page.evaluate('initAccounts()')
        self.page.wait_for_function('document.getElementById("account-status").textContent.includes("同步失败")')
        self.assertIn('登录成功', self.page.locator('#account-login-result').inner_text())

    def test_login_success_marker_is_scoped_to_task_account(self):
        self.page.evaluate('''() => {
          state.task={kind:'sync',account:'other',state:'failed',
            login_result:{state:'success',account:'legacy'}};return poll();
        }''')
        self.assertTrue(self.page.locator('#account-login-result').is_hidden())

    def test_page_build_failure_keeps_distinct_login_success(self):
        self.page.evaluate('''() => {
          state.accounts=[{id:'legacy',name:'合成账号',verified:true}];
          state.task={kind:'login',account:'legacy',state:'complete',code:'page_failed',
            message:'登录成功；本地页面生成失败，请重试',login_result:{state:'success',account:'legacy'}};
          return poll();
        }''')
        self.assertIn('登录成功', self.page.locator('#account-login-result').inner_text())
        self.assertIn('页面生成失败', self.page.locator('#account-status').inner_text())
        self.assertNotIn('已取消登录', self.page.locator('#account-status').inner_text())
        self.assertFalse(self.page.evaluate('calls.some(c=>c.url.endsWith("/sync"))'))
        self.page.locator('#account-guide').evaluate('(e)=>e.hidden=false')
        self.assertEqual(self.page.locator('#account-guide-retry').inner_text(), '重试生成本地库')
        self.page.locator('#account-guide-retry').click()
        self.page.wait_for_function('calls.some(c=>c.url.endsWith("/rebuild"))')
        self.assertEqual(self.page.evaluate('JSON.parse(calls.find(c=>c.url.endsWith("/rebuild")).opts.body)'), {'id': 'legacy'})
        self.assertFalse(self.page.evaluate('calls.some(c=>c.url.endsWith("/login")||c.url.endsWith("/sync"))'))

    def test_command_error_survives_idle_poll(self):
        self.page.evaluate('fail=true')
        self.page.locator('#account-guide-add').click()
        self.page.wait_for_function('document.getElementById("account-status").textContent==="合成网络错误"')
        self.page.evaluate('fail=false;poll()')
        self.assertEqual(self.page.locator('#account-status').inner_text(), '合成网络错误')


if __name__ == '__main__':
    unittest.main()
