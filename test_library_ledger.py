"""Offline regression coverage for normal-app bulk and account ledger writers."""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import threading
import time
import unittest
from unittest.mock import patch

import bridge_ledger
from bridge_accounts import atomic_json
from bridge_library import export_rows
import test_library_api as api

A, B = api.A, api.B


class LedgerIntegrationTests(unittest.TestCase):
    setUp = api.APITests.setUp
    call = api.APITests.call

    def test_running_new_worker_accepts_and_old_requires_restart(self):
        class Worker:
            def poll(self):
                return None
        self.manager.workers[A] = Worker()
        args = dict(account=A, action='recycle', ids=['1'], confirm=True)
        marker = {'account': A, 'home': str(self.home), 'features': [bridge_ledger.FEATURE]}
        with patch('bridge_library._worker_ping', return_value=marker):
            self.assertEqual(self.call('/library/bulk', **args)[1], 200)
        for response in ({}, dict(marker, features=[]), dict(marker, account=B),
                         dict(marker, home='wrong'), dict(marker, features=None)):
            with patch('bridge_library._worker_ping', return_value=response):
                result, status = self.call('/library/bulk', **args)
            self.assertEqual((status, result['error']), (409, 'worker_restart_required'))

    def test_untracked_new_worker_occupied_port_is_normal(self):
        marker = {'account': A, 'home': str(self.home), 'features': [bridge_ledger.FEATURE]}
        with socket.socket() as listener:
            listener.bind(('127.0.0.1', self.registry.account(A)['port']))
            listener.listen(1)
            with patch('bridge_library._worker_ping', return_value=marker) as ping:
                result, status = self.call('/library/bulk', account=A, action='exclude', ids=['1'], confirm=True)
            self.assertEqual(status, 200, result)
            ping.assert_called_once()

    def test_actual_same_account_tasks_still_reject(self):
        for state in ('running', 'cancelling'):
            self.manager.task = {'state': state, 'account': A}
            result, status = self.call('/library/bulk', account=A, action='exclude', ids=['1'], confirm=True)
            self.assertEqual((status, result['error']), (409, 'task_busy'))
        self.assertFalse((self.data_a / 'exclude.json').exists())

    def test_merged_export_selects_exact_account_id_pairs(self):
        for fmt in ('csv', 'markdown', 'html'):
            result, status = self.call('/library/export', account='all',
                                      selections=[{'account': A, 'id': '1'}], format=fmt)
            self.assertEqual(status, 200, result)
            self.assertIn('Account A', result['content'])
            self.assertNotIn('Account B', result['content'])
        for values, status in [({'ids': ['1']}, 400),
                               ({'selections': [{'account': B, 'id': '2'}]}, 404),
                               ({'selections': [{'account': 'unknown', 'id': '1'}]}, 404),
                               ({'selections': [{'id': '1'}]}, 400),
                               ({'selections': []}, 400),
                               ({'selections': [{'account': A, 'id': 1}]}, 400),
                               ({'selections': [{'account': A, 'id': '1'}], 'ids': ['1']}, 400)]:
            self.assertEqual(self.call('/library/export', account='all', **values)[1], status)
        self.assertEqual(self.call('/library/export', account=A,
                                  selections=[{'account': B, 'id': '1'}])[1], 404)

    def test_rules_flattened_and_batch_options_are_queryable(self):
        atomic_json(self.registry.base(A) / 'categories.json', {'categories': [
            {'id': 'one', 'label': '一', 'tags': ['春日'], 'min': 3},
            {'id': 'two', 'label': '二', 'tags': ['春日'], 'min': 3}]})
        result, status = self.call('/library/rules', account='all')
        self.assertEqual(status, 200, result)
        self.assertEqual(len(result['accounts']), 3)
        rule = next(r for r in result['rules'] if r['account'] == A and r['id'] == 'one')
        self.assertEqual((rule['account_name'], rule['hits']), ('Account A', 2))
        pair = next(r for r in result['overlaps'] if r['account'] == A and r['left'] == 'one')
        self.assertEqual((pair['account_name'], pair['left_label'], pair['right_label']), ('Account A', '一', '二'))
        result, _ = self.call(account='all', limit=1)
        self.assertTrue(result['batches'])
        for batch in result['batches']:
            found, status = self.call(account='all', batch=batch)
            self.assertEqual(status, 200)
            self.assertGreater(found['total'], 0)
            self.assertTrue(all(batch in r['batches'] for r in found['items']))

    def test_html_clickable_safe_links_and_chinese_labels(self):
        rows = [{'id': '1', 'url': 'https://www.douyin.com/video/1', 'desc': '<script>alert(1)</script>'},
                {'id': '2', 'url': 'javascript:alert(2)', 'author': '\" onmouseover=evil'}]
        content, _ = export_rows(rows, 'html')
        self.assertIn('lang="zh-CN"', content)
        self.assertIn('来源账号', content)
        self.assertIn('href="https://www.douyin.com/video/1"', content)
        self.assertIn('rel="noopener noreferrer"', content)
        self.assertNotIn('<script>', content)
        self.assertNotIn('href="javascript:', content)

    def test_lock_reentrant_same_account_and_independent_accounts(self):
        path = self.data_a / 'recycle.json'
        with bridge_ledger.lock_for(path), bridge_ledger.lock_for(self.data_a / 'exclude.json'):
            entered = threading.Event()
            thread = threading.Thread(target=lambda: self._enter_other(entered))
            thread.start()
            self.assertTrue(entered.wait(2), 'unrelated account lock should remain available')
            thread.join(2)

    def _enter_other(self, entered):
        with bridge_ledger.lock_for(self.registry.base(B) / 'douyin_data' / 'recycle.json'):
            entered.set()

    def test_real_subprocess_bulk_exclusion_and_recycle_no_lost_updates(self):
        # Every bulk iteration adds a fresh ID, forcing a real read/modify/replace.
        atomic_json(self.data_a / 'favorites.json', [
            {'aweme_id': str(100 + i), 'desc': 'synthetic'} for i in range(25)])
        # Real processes, one account, both JSON files; no user files or HTTP.
        code = r'''
import json, sys, time
from pathlib import Path
from bridge_accounts import Manager, Registry, atomic_json
from bridge_library_api import dispatch
import bridge_ledger, bridge_exclude
home, account, kind = sys.argv[1:]
data = Registry(home).base(account) / 'douyin_data'
bridge_exclude.EXCLUDE = data / 'exclude.json'
manager = Manager(Registry(home))
print('ready', flush=True)
sys.stdin.readline()
for i in range(25):
    if kind == 'bulk':
        for action in ('exclude', 'recycle'):
            result, status = dispatch(manager, 'POST', '/library/bulk',
                dict(account=account, action=action, ids=[str(100 + i)], confirm=True))
            assert status == 200, result
    elif kind == 'exclude':
        bridge_exclude.add('worker-' + str(i), desc='synthetic')
    else:
        path = data / 'recycle.json'
        with bridge_ledger.lock_for(path):
            raw = json.loads(path.read_text('utf-8')) if path.exists() else {}
            time.sleep(.002)
            raw['worker-' + str(i)] = {'ts': i, 'reason': 'synthetic'}
            atomic_json(path, raw)
'''
        processes = [subprocess.Popen([sys.executable, '-B', '-c', code, str(self.home), A, kind],
                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                     for kind in ('bulk', 'exclude', 'recycle')]
        try:
            for process in processes:
                self.assertEqual(process.stdout.readline().strip(), 'ready')
            for process in processes:
                process.stdin.write('\n')
                process.stdin.flush()
            for process in processes:
                out, err = process.communicate(timeout=40)
                self.assertEqual(process.returncode, 0, out + err)
        finally:
            for process in processes:
                if process.poll() is None:
                    process.kill()
                    process.communicate()
        expected = {str(100 + i) for i in range(25)} | {'worker-' + str(i) for i in range(25)}
        self.assertEqual(set(json.loads((self.data_a / 'exclude.json').read_text('utf-8'))['hot']), expected)
        self.assertEqual(set(json.loads((self.data_a / 'recycle.json').read_text('utf-8'))), expected)


if __name__ == '__main__':
    unittest.main()
