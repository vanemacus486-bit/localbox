"""Seven review regressions. Every mutation uses an isolated temporary home."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from bridge_accounts import Registry, Manager, atomic_json, operation_lock, prepare_page
from bridge_account_worker import SessionExpired, verify_template
from refresh_bridge_page import SCRIPTS, runtime_values

ROOT = Path(__file__).resolve().parent


class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='Bridge-review-')
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.registry = Registry(self.home)
        self.a, self.b = 'a' * 32, 'b' * 32
        self.user = {'uid': '101', 'sec_uid': 'sec_101', 'nickname': 'fixture A'}

    def run_python(self, code, *args, env=None):
        return subprocess.run([sys.executable, '-c', code, *map(str, args)], cwd=ROOT,
                              env=env, capture_output=True, text=True, encoding='utf-8', timeout=30)

    def test_old_page_upgrades_on_prepare_without_rederiving_data(self):
        self.registry.register(self.a, self.user)
        page = prepare_page(self.registry, self.a)
        html = page.read_text('utf-8')
        match = next(m for m in SCRIPTS.finditer(html) if 'const DATA =' in m[1])
        before = runtime_values(match[1])
        old = '\n'.join('const ' + name + ' = ' + json.dumps(before[key]) + ';'
                        for key, name in [('DATA', 'DATA'), ('BATCHES', 'BATCH_META'),
                                          ('CATS', 'CAT_META'), ('PROTOCOL', 'PROTOCOL'), ('BUILD', 'BUILD')])
        old += '\n// old runtime without account UI\n'
        html = html[:match.start(1)] + old + html[match.end(1):]
        html = html.replace('<script src="bridge-account.js"></script>', '')
        page.write_text(html, 'utf-8')
        data = page.parent / 'likes.json'
        data.write_bytes(b'[{"aweme_id":"12345678","desc":"untouched"}]')
        data_before = data.read_bytes()
        prepare_page(self.registry, self.a)
        updated = page.read_text('utf-8')
        self.assertIn('account-guide-title', updated)
        self.assertIn('bridge-account.js', updated)
        self.assertIn('bridgeAccountCommand', updated)
        current = next(m for m in SCRIPTS.finditer(updated) if 'const DATA =' in m[1])
        self.assertEqual(runtime_values(current[1]), before)
        self.assertEqual(data.read_bytes(), data_before)
        stamp = page.stat().st_mtime_ns
        prepare_page(self.registry, self.a)
        self.assertEqual(page.stat().st_mtime_ns, stamp)

    def test_exact_template_cookie_identity_is_checked_and_secrets_not_reported(self):
        tpl = {'url': 'https://www.douyin.com/aweme/v1/web/aweme/listcollection/?aid=6383',
               'cookie': 'sessionid=FIXTURE_ONLY', 'headers': {'cookie': 'wrong', 'host': 'wrong', 'User-Agent': 'fixture'}}
        response = Mock(status_code=200, url='https://www.douyin.com/aweme/v1/web/user/profile/self/')
        response.json.return_value = {'status_code': 0, 'user': self.user}
        with patch('curl_cffi.requests.get', return_value=response) as request:
            self.assertIs(verify_template(tpl, self.user), tpl)
            self.assertEqual(request.call_args.kwargs['headers']['cookie'], tpl['cookie'])
            response.json.return_value = {'status_code': 0, 'user': self.user | {'uid': '202'}}
            with self.assertRaises(SessionExpired) as error:
                verify_template(tpl, self.user)
            self.assertNotIn(tpl['cookie'], str(error.exception))
            response.json.return_value = {'status_code': 0, 'user': self.user | {'sec_uid': 'other'}}
            with self.assertRaises(SessionExpired):
                verify_template(tpl, self.user)
            response.status_code = 302
            with self.assertRaises(SessionExpired):
                verify_template(tpl, self.user)
        with patch('curl_cffi.requests.get') as request:
            with self.assertRaises(SessionExpired):
                verify_template(tpl | {'url': 'https://untrusted.invalid/aweme/v1/web/aweme/listcollection/'}, self.user)
            request.assert_not_called()

    def test_crash_recovery_at_each_profile_registry_boundary(self):
        code = '''import os,sys
from pathlib import Path
import bridge_accounts as ba
r=ba.Registry(sys.argv[1]); point=sys.argv[2]; base=r.base('a'*32)
rename=Path.rename; atomic=ba.atomic_json
def crash_rename(path,target):
 result=rename(path,target)
 if (point=='saved' and path.name=='.browser-profile') or (point=='installed' and path.name=='.login-profile'): os._exit(71)
 return result
def crash_atomic(path,value):
 atomic(path,value)
 if (point=='journal' and Path(path).name=='.bridge-profile-transaction.json') or (point=='committed' and Path(path)==r.path): os._exit(71)
Path.rename=crash_rename; ba.atomic_json=crash_atomic
r.register('a'*32,{'uid':'101','sec_uid':'sec_101','nickname':'updated','staged_profile':True})
'''
        for point in ['journal', 'saved', 'installed', 'committed']:
            with self.subTest(point=point), tempfile.TemporaryDirectory(prefix='Bridge-crash-') as tmp:
                registry = Registry(tmp)
                registry.register(self.a, self.user)
                base = registry.base(self.a)
                profile, stage = base / '.browser-profile', base / '.login-profile'
                profile.mkdir(parents=True); stage.mkdir()
                (profile / 'marker').write_text('original')
                (stage / 'marker').write_text('replacement')
                data = base / 'douyin_data'; data.mkdir()
                (data / 'fav_http_template.json').write_text('old template')
                result = self.run_python(code, tmp, point)
                self.assertEqual(result.returncode, 71, result.stderr)
                state = Registry(tmp).load()
                self.assertEqual((profile / 'marker').read_text(), 'replacement' if point == 'committed' else 'original')
                self.assertEqual(state['accounts'][0]['name'], 'updated' if point == 'committed' else self.user['nickname'])
                self.assertFalse((Path(tmp) / '.bridge-profile-transaction.json').exists())
                if point == 'committed':
                    self.assertFalse((data / 'fav_http_template.json').exists())
                else:
                    self.assertEqual((stage / 'marker').read_text(), 'replacement')
                self.assertEqual(Registry(tmp).load(), state)

    def test_nonlegacy_rebuild_uses_explicit_account_and_global_lock(self):
        self.registry.register(self.a, self.user)
        self.registry.register(self.b, self.user | {'uid': '202', 'sec_uid': 'sec_202'})
        for aid in [self.a, self.b]:
            prepare_page(self.registry, aid)
        bpage = self.registry.base(self.b) / 'douyin_data/Bridge.html'
        before = hashlib.sha256(bpage.read_bytes()).hexdigest()
        env = self.registry.env(self.a, self.registry.account(self.a)['port'])
        command = [sys.executable, str(ROOT / 'bridge_accounts.py'), 'rebuild', '--account', self.a]
        with operation_lock(self.home):
            blocked = subprocess.run(command, env=env, capture_output=True, timeout=15)
        self.assertNotEqual(blocked.returncode, 0)
        self.assertEqual(hashlib.sha256(bpage.read_bytes()).hexdigest(), before)
        result = subprocess.run(command, env=env, capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(hashlib.sha256(bpage.read_bytes()).hexdigest(), before)
        self.assertEqual(self.registry.account()['id'], self.b)
        self.assertFalse((self.home / 'douyin_data/Bridge.html').exists())


if __name__ == '__main__':
    unittest.main(verbosity=2)
