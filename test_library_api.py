"""Offline API contract tests. Every ledger and registry is temporary/synthetic."""
from concurrent.futures import ThreadPoolExecutor
import csv
import io
import json
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from bridge_accounts import Manager, Registry, atomic_json, operation_lock
from bridge_library_api import dispatch
from test_library_index import fixture

A = 'a' * 32
B = 'b' * 32


class APITests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='bridge-library-api-')
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.registry = Registry(self.home)
        # Tests never reserve actual application ports.
        ports = []
        for _ in range(3):
            with socket.socket() as reservation:
                reservation.bind(('127.0.0.1', 0))
                ports.append(reservation.getsockname()[1])
        atomic_json(self.registry.path, {'version': 1, 'active': B, 'accounts': [
            {'id': 'legacy', 'name': 'Old', 'port': ports[0]},
            {'id': A, 'name': 'Account A', 'port': ports[1]},
            {'id': B, 'name': 'Account B', 'port': ports[2]}]})
        self.data_a = fixture(self.registry.base(A), [
            {'aweme_id': '1', 'desc': '春日 上海 needle', 'author': '=formula', 'duration_ms': 60000},
            {'aweme_id': '2', 'desc': '春日 garden', 'author': 'Alice', 'duration_ms': 300000}])
        fixture(self.registry.base(B), [{'aweme_id': '1', 'desc': 'private B', 'author': 'Bob'}])
        fixture(self.home, [{'aweme_id': '0', 'desc': 'legacy only'}])
        self.manager = Manager(self.registry)
        self.network = patch('socket.socket.connect', side_effect=AssertionError('network forbidden'))
        self.network.start()
        self.addCleanup(self.network.stop)
        # Capability handshake is injected; never contact a live playback server.
        self.ping = patch('bridge_library._worker_ping', side_effect=OSError('no synthetic worker'))
        self.ping.start()
        self.addCleanup(self.ping.stop)

    def call(self, route='/library/search', method='POST', **payload):
        return dispatch(self.manager, method, route, payload)

    def test_dispatch_nonowned_routes_and_methods(self):
        self.assertIsNone(dispatch(self.manager, 'POST', '/accounts/sync', {}))
        result, status = self.call('/library/bulk', 'GET', account=A)
        self.assertEqual(status, 405)
        self.assertEqual(result['error'], 'method_not_allowed')

    def test_explicit_account_never_uses_active(self):
        result, status = self.call(account=A)
        self.assertEqual(status, 200)
        self.assertEqual(result['total'], 2)
        self.assertTrue(all(r['account'] == A and r['account_name'] == 'Account A' for r in result['items']))
        self.assertEqual(self.call()[1], 400)
        self.assertEqual(self.call(account='c' * 32)[1], 404)
        self.assertEqual(self.call(account='../legacy')[1], 404)
        self.assertEqual(self.registry.load()['active'], B)

    def test_get_query_and_validation(self):
        result, status = dispatch(self.manager, 'GET', '/library/search?account=' + A + '&q=needle&limit=1')
        self.assertEqual((status, result['total']), (200, 1))
        for values in ({'limit': True}, {'offset': -1}, {'limit': 1001}, {'q': []},
                       {'duration': 'bogus'}, {'author': None}, {'limit': '1.5'}):
            self.assertEqual(self.call(account=A, **values)[1], 400)
        self.assertEqual(dispatch(self.manager, 'POST', '/library/search', [])[1], 400)
        self.assertEqual(dispatch(self.manager, 'GET', '/library/search?account=' + A + '&account=' + B)[1], 400)

    def test_merged_provenance_counts_and_global_pagination(self):
        result, status = self.call(account='all')
        self.assertEqual((status, result['total']), (200, 4))
        self.assertEqual(sum(r['id'] == '1' for r in result['items']), 2)
        paged = []
        for offset in range(4):
            page, _ = self.call(account='all', limit=1, offset=offset)
            paged += [(r['account'], r['id']) for r in page['items']]
        self.assertEqual(paged, [(r['account'], r['id']) for r in result['items']])
        self.assertEqual(self.call(account='all', offset=50)[0]['items'], [])

    def test_confirmed_local_recycle_exclude_restore_actual_schemas(self):
        before_b = (self.registry.base(B) / 'douyin_data' / 'favorites.json').read_bytes()
        original = (self.data_a / 'favorites.json').read_bytes()
        for action in ('recycle', 'exclude'):
            result, status = self.call('/library/bulk', account=A, action=action, ids=['1'], confirm=True)
            self.assertEqual(status, 200, result)
        recycle = json.loads((self.data_a / 'recycle.json').read_text('utf-8'))
        self.assertEqual(set(recycle['1']), {'at', 'ts', 'reason', 'msg', 'src'})
        exclude = json.loads((self.data_a / 'exclude.json').read_text('utf-8'))
        self.assertEqual(set(exclude['hot']['1']), {'at', 'author', 'desc'})
        row = self.call(account=A, q='needle')[0]['items'][0]
        self.assertTrue(row['recycled'])
        self.assertEqual(row['excluded'], ['hot'])
        self.assertEqual(self.call('/library/bulk', account=A, action='restore', ids=['1'], confirm=True)[1], 200)
        self.assertEqual(json.loads((self.data_a / 'recycle.json').read_text()), {})
        self.assertEqual(json.loads((self.data_a / 'exclude.json').read_text()), {'hot': {}})
        self.assertEqual((self.data_a / 'favorites.json').read_bytes(), original)
        self.assertEqual((self.registry.base(B) / 'douyin_data' / 'favorites.json').read_bytes(), before_b)

    def test_bulk_rejects_unconfirmed_merged_unknown_and_remote_actions(self):
        for values, expected in [({'confirm': False}, 400), ({'confirm': 1}, 400),
                                 ({'account': 'all'}, 409), ({'ids': ['missing']}, 404),
                                 ({'action': 'unfavorite'}, 400), ({'ids': []}, 400),
                                 ({'ids': [1]}, 400)]:
            args = dict(account=A, action='recycle', ids=['1'], confirm=True)
            args.update(values)
            self.assertEqual(self.call('/library/bulk', **args)[1], expected)
        self.assertFalse((self.data_a / 'recycle.json').exists())

    def test_preserves_other_ledger_entries_and_first_recycle_timestamp(self):
        atomic_json(self.data_a / 'recycle.json', {'1': {'ts': 7, 'reason': 'old'}, 'foreign': {'ts': 8}})
        atomic_json(self.data_a / 'exclude.json', {'hot': {'other': {'desc': 'keep'}}, 'dance': {'1': {'at': 'old'}}})
        args = dict(account=A, ids=['1'], confirm=True)
        self.assertEqual(self.call('/library/bulk', action='recycle', **args)[1], 200)
        self.assertEqual(json.loads((self.data_a / 'recycle.json').read_text())['1']['ts'], 7)
        self.assertEqual(self.call('/library/bulk', action='restore', **args)[1], 200)
        self.assertEqual(json.loads((self.data_a / 'exclude.json').read_text())['hot'], {'other': {'desc': 'keep'}})
        self.assertIn('foreign', json.loads((self.data_a / 'recycle.json').read_text()))

    def test_busy_manager_and_worker_reject_without_writes(self):
        self.manager.task = {'state': 'running', 'account': A}
        args = dict(account=A, action='recycle', ids=['1'], confirm=True)
        self.assertEqual(self.call('/library/bulk', **args)[1], 409)
        self.manager.task = {'state': 'idle'}
        class Worker:
            def poll(self):
                return None
        self.manager.workers[A] = Worker()
        self.assertEqual(self.call('/library/bulk', **args)[1], 409)
        self.assertFalse((self.data_a / 'recycle.json').exists())

    def test_untracked_existing_worker_port_rejects(self):
        port = self.registry.account(A)['port']
        with socket.socket() as listener:
            listener.bind(('127.0.0.1', port))
            listener.listen(1)
            result, status = self.call('/library/bulk', account=A, action='recycle', ids=['1'], confirm=True)
        self.assertEqual(status, 409, result)
        self.assertEqual(result['error'], 'worker_restart_required')
        self.assertFalse((self.data_a / 'recycle.json').exists())

    def test_idempotent_recycle_reports_actual_changed_count(self):
        args = dict(account=A, action='recycle', ids=['1', '1'], confirm=True)
        self.assertEqual(self.call('/library/bulk', **args)[0]['changed'], 1)
        self.assertEqual(self.call('/library/bulk', **args)[0]['changed'], 0)

    def test_external_operation_lock_rejects(self):
        code = 'from bridge_accounts import operation_lock; from pathlib import Path; import sys; c=operation_lock(Path(sys.argv[1])); c.__enter__(); print("locked",flush=True); sys.stdin.readline(); c.__exit__(None,None,None)'
        process = subprocess.Popen([sys.executable, '-B', '-c', code, str(self.home)], stdin=subprocess.PIPE,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            self.assertEqual(process.stdout.readline().strip(), 'locked')
            result, status = self.call('/library/bulk', account=A, action='recycle', ids=['1'], confirm=True)
            self.assertEqual(status, 409, result)
            self.assertFalse((self.data_a / 'recycle.json').exists())
        finally:
            process.communicate('\n', timeout=10)

    def test_parallel_bulk_updates_do_not_lose_entries(self):
        def run(aid):
            return self.call('/library/bulk', account=A, action='exclude', ids=[aid], confirm=True)[1]
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(list(pool.map(run, ['1', '2'])), [200, 200])
        self.assertEqual(set(json.loads((self.data_a / 'exclude.json').read_text())['hot']), {'1', '2'})

    def test_corrupt_ledger_fails_closed(self):
        path = self.data_a / 'exclude.json'
        path.write_text('{damaged', 'utf-8')
        result, status = self.call('/library/bulk', account=A, action='exclude', ids=['1'], confirm=True)
        self.assertEqual(status, 409, result)
        self.assertEqual(path.read_text(), '{damaged')

    def test_exports_selected_ids_and_merged_provenance(self):
        for fmt in ('csv', 'markdown', 'html'):
            result, status = self.call('/library/export', account='all',
                                       selections=[{'account': A, 'id': '1'}, {'account': B, 'id': '1'}], format=fmt)
            self.assertEqual(status, 200, result)
            self.assertIn('Account A', result['content'])
            self.assertIn('Account B', result['content'])
            self.assertNotIn('legacy only', result['content'])
        result, _ = self.call('/library/export', account=A, ids=['1'], format='csv')
        rows = list(csv.reader(io.StringIO(result['content'].lstrip('\ufeff'))))
        self.assertEqual(rows[1][3], "'=formula")
        self.assertEqual(self.call('/library/export', account=A, ids=['missing'], format='csv')[1], 404)
        self.assertEqual(self.call('/library/export', account=A, ids=['1'], format='../../file')[1], 400)

    def test_rule_overlap_is_account_local_and_exclusions_apply(self):
        atomic_json(self.registry.base(A) / 'categories.json', {'categories': [
            {'id': 'one', 'label': 'One', 'tags': ['春日'], 'min': 3},
            {'id': 'two', 'label': 'Two', 'tags': ['春日'], 'min': 3}]})
        result, status = self.call('/library/rules', account=A)
        self.assertEqual(status, 200, result)
        stats = result['accounts'][0]
        self.assertEqual(stats['matched'], 2)
        self.assertEqual(stats['overlap_items'], 2)
        self.assertIn({'left': 'one', 'right': 'two', 'count': 2}, stats['overlaps'])
        atomic_json(self.data_a / 'exclude.json', {'one': {'1': {'at': 'now'}}})
        stats = self.call('/library/rules', account=A)[0]['accounts'][0]
        self.assertEqual(next(r['hits'] for r in stats['rules'] if r['id'] == 'one'), 1)
        self.assertEqual(self.call('/library/rules', account=B)[0]['accounts'][0]['matched'], 0)


if __name__ == '__main__':
    unittest.main()
