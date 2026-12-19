"""Targeted startup preparation cache tests. Only synthetic temporary homes."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from bridge_accounts import Registry, atomic_json, prepare_page, operation_lock
from bridge_private import prepare_local
from diagnostics_ui_interactions_offline import fixture_html
from refresh_bridge_page import refresh, runtime_values, SCRIPTS


class PreparationCacheTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='Bridge-cache-test-')
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.registry = Registry(self.home)
        self.data = self.home/'douyin_data'
        self.data.mkdir()
        self.page = self.data/'Bridge.html'
        self.page.write_text(fixture_html(20).replace(
            '<script>window.BRIDGE_AUTH="synthetic-offline";</script>',
            '<script src="bridge-auth.js"></script>').replace('offline-fixture', '2026-01-01 00:00'), 'utf-8')
        self.cache = self.data/'.bridge-page-cache.json'

    def prepare(self):
        return prepare_page(self.registry)

    def test_hit_never_parses_or_rewrites_page_or_scripts(self):
        self.prepare()
        files = [self.page, self.cache, self.data/'bridge-auth.js', self.data/'bridge-account.js']
        before = [(p.read_bytes(), p.stat().st_mtime_ns) for p in files]
        with patch('refresh_bridge_page.refresh', side_effect=AssertionError('cache hit parsed runtime')):
            self.prepare()
        self.assertEqual(before, [(p.read_bytes(), p.stat().st_mtime_ns) for p in files])

    def test_same_size_page_edit_with_restored_mtime_invalidates(self):
        self.prepare()
        stat = self.page.stat()
        original = self.page.read_bytes()
        changed = original.replace(b'fixture searchable', b'fixture searchablE', 1)
        self.assertNotEqual(original, changed)
        self.assertEqual(len(original), len(changed))
        self.page.write_bytes(changed)
        os.utime(self.page, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        with patch('refresh_bridge_page.refresh', wraps=refresh) as called:
            self.prepare()
            self.assertEqual(called.call_count, 1)

    def test_source_upgrade_invalidates_and_failed_refresh_does_not_certify(self):
        self.prepare()
        from bridge_accounts import _file_digest
        def code_upgrade(path):
            value = _file_digest(path)
            return 'updated-source' if str(path).endswith('accounts.js') else value
        previous = self.cache.read_bytes()
        with patch('bridge_accounts._file_digest', side_effect=code_upgrade):
            with patch('refresh_bridge_page.refresh', side_effect=ValueError('synthetic invalid migration')):
                with self.assertRaises(ValueError): self.prepare()
            self.assertEqual(previous, self.cache.read_bytes())
            with patch('refresh_bridge_page.refresh', wraps=refresh) as called:
                self.prepare()
                self.assertEqual(called.call_count, 1)
            with patch('refresh_bridge_page.refresh', side_effect=AssertionError('repeat parse')):
                self.prepare()

    def test_post_refresh_concurrent_page_edit_is_not_certified(self):
        self.prepare()
        previous = self.cache.read_bytes()
        # Force a miss, then replace bytes after refresh has validated its output.
        self.page.write_text(self.page.read_text('utf-8') + '\n', 'utf-8')
        def concurrent_refresh(path, write=False):
            result = refresh(path, write=write)
            path.write_bytes(path.read_bytes() + b'\n<!-- concurrent writer -->')
            return result
        with patch('refresh_bridge_page.refresh', side_effect=concurrent_refresh):
            with self.assertRaisesRegex(RuntimeError, 'changed concurrently'):
                self.prepare()
        self.assertEqual(previous, self.cache.read_bytes())
        with patch('refresh_bridge_page.refresh', wraps=refresh) as called:
            self.prepare()
            self.assertEqual(called.call_count, 1)
        with patch('refresh_bridge_page.refresh', side_effect=AssertionError('retry did not cache')):
            self.prepare()

    def test_bad_or_missing_manifest_is_a_miss(self):
        self.prepare()
        for value in ('{broken', '{}', None):
            if value is None: self.cache.unlink()
            else: self.cache.write_text(value)
            with patch('refresh_bridge_page.refresh', wraps=refresh) as called:
                self.prepare()
                self.assertEqual(called.call_count, 1)

    def test_credentials_are_prepared_on_hit_and_configuration_changes(self):
        self.prepare()
        auth = self.data/'bridge-auth.js'
        auth.unlink()
        private = self.data/'.private'
        (private/'resolver.token').write_text('b'*64)
        (self.data/'fav_http_template.json').write_text('{"synthetic":"only"}')
        with patch('refresh_bridge_page.refresh', side_effect=AssertionError('credential repair parsed page')):
            self.prepare()
            self.assertIn('b'*64, auth.read_text())
            self.assertTrue((private/'fav_http_template.json').exists())
            with patch.dict(os.environ, {'BRIDGE_MANAGER_PORT': '19999'}): self.prepare()
        config = (self.data/'bridge-account.js').read_text()
        self.assertIn('19999', config)
        self.assertIn('b'*64, config)
        (private/'resolver.token').write_text('invalid')
        with self.assertRaisesRegex(ValueError, 'capability'): self.prepare()

    def test_account_switch_and_identity_changes_cannot_reuse_other_scope(self):
        a, b = 'a'*32, 'b'*32
        for aid in (a,b):
            self.registry.register(aid, {'uid': aid, 'sec_uid': 'sec_'+aid})
            folder = self.registry.base(aid)/'douyin_data'
            folder.mkdir(parents=True)
            (folder/'Bridge.html').write_bytes(self.page.read_bytes())
        self.registry.select(a)
        apage = self.prepare()
        self.registry.select(b)
        bpage = self.prepare()
        self.assertNotEqual(apage, bpage)
        self.assertIn(b, (bpage.parent/'bridge-account.js').read_text())
        self.registry.select(a)
        with patch('refresh_bridge_page.refresh', side_effect=AssertionError('unchanged A parsed')): self.prepare()
        state = self.registry.load()
        state['accounts'][0]['identity'] = 'changed-identity'
        atomic_json(self.registry.path, state)
        with patch('refresh_bridge_page.refresh', wraps=refresh) as called:
            self.prepare()
            self.assertEqual(called.call_count, 1)
        state['active'] = 'c'*32
        atomic_json(self.registry.path, state)
        with self.assertRaisesRegex(ValueError, '账号不存在'): self.prepare()

    def test_recovery_runs_even_with_valid_cache(self):
        (self.home/'.browser-profile').mkdir()
        self.prepare()
        # Simulate crash before profile publication; recovery must precede hit.
        (self.home/'.browser-profile').rename(self.home/'.browser-profile.saved-test')
        (self.home/'.browser-profile').mkdir()
        (self.home/'.browser-profile'/'new').write_text('synthetic')
        atomic_json(self.home/'.bridge-profile-transaction.json', {
            'id': 'not-committed', 'account': 'legacy', 'backup': '.browser-profile.saved-test', 'had_profile': True})
        with patch('refresh_bridge_page.refresh', side_effect=AssertionError('recovery should hit')): self.prepare()
        self.assertFalse((self.home/'.bridge-profile-transaction.json').exists())
        self.assertTrue((self.home/'.login-profile'/'new').exists())
        self.assertFalse((self.home/'.browser-profile'/'new').exists())

    def test_old_page_migrates_without_changing_embedded_values(self):
        self.prepare()
        text = self.page.read_text('utf-8').replace('<script src="bridge-account.js"></script>', '')
        self.assertIn('queueMicrotask(initAccounts);', text)
        text = text.replace('queueMicrotask(initAccounts);', 'initAccounts();')
        self.page.write_text(text, 'utf-8')
        before = next(runtime_values(m[1]) for m in SCRIPTS.finditer(text) if 'const DATA =' in m[1])
        self.prepare()
        text = self.page.read_text('utf-8')
        after = next(runtime_values(m[1]) for m in SCRIPTS.finditer(text) if 'const DATA =' in m[1])
        self.assertEqual(before, after)
        self.assertIn('src="bridge-account.js"', text)
        self.assertIn('queueMicrotask(initAccounts);', text)
        self.assertTrue(self.cache.exists())

    def test_stale_progress_markers_are_cleared_before_page_use(self):
        self.prepare()
        for name in ('progress.png', 'progress.json', 'progress.tmp.png', '.progress-old.tmp'):
            (self.data / name).write_bytes(b'stale')
        with patch('refresh_bridge_page.refresh', side_effect=AssertionError('cache hit')):
            self.prepare()
        self.assertEqual(list(self.data.glob('*progress*')), [])

    def test_missing_page_regenerates_and_lock_remains_enforced(self):
        self.page.unlink()
        self.prepare()
        self.assertTrue(self.cache.exists())
        self.assertIn('account-guide-title', self.page.read_text('utf-8'))
        with patch('bridge_accounts.operation_lock', side_effect=RuntimeError('locked')):
            with self.assertRaisesRegex(RuntimeError, 'locked'): self.prepare()


if __name__ == '__main__':
    unittest.main()
