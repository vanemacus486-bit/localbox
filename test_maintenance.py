"""Offline maintenance tests: all accounts/data are temporary, no remote sync."""
from datetime import datetime, timedelta
import http.client
import json
from pathlib import Path
import tempfile
import threading
import types
import unittest
from unittest.mock import patch

from bridge_accounts import Manager, Registry, atomic_json, operation_lock, read_json
import bridge_maintenance as maintenance
from bridge_account_server import Handler
from bridge_local_http import BoundedHTTPServer

A, B = 'a' * 32, 'b' * 32


class Clock:
    def __init__(self):
        self.now = datetime(2026, 11, 23, 10)

    def __call__(self):
        return self.now


class ManagerFake(Manager):
    def __init__(self, registry):
        super().__init__(registry)
        self.calls = []
        self.fail_busy = False

    def start(self, kind, aid=None, mode='full'):
        if self.fail_busy:
            raise RuntimeError('busy')
        self.calls.append((kind, aid, mode))
        self.task = {'state': 'running', 'kind': kind, 'account': aid, 'mode': mode, 'id': 'fake-task-' + str(len(self.calls))}
        return {'ok': True}


class Fixture(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.home = Path(self.temp.name)
        self.registry = Registry(self.home)
        atomic_json(self.registry.path, {'version': 1, 'active': B, 'accounts': [
            {'id': A, 'identity': '1', 'port': 19021},
            {'id': B, 'identity': '2', 'port': 19022}]})
        self.manager = ManagerFake(self.registry)
        self.clock = Clock()
        self.resolved = []
        self.service = maintenance.Maintenance(self.manager, clock=self.clock, resolver=self.resolve)
        self.manager._maintenance = self.service
        self.source = {}
        for aid in (A, B):
            for name in ('favorites.json', 'likes.json'):
                path = self.registry.base(aid) / 'douyin_data' / name
                atomic_json(path, [{'aweme_id': str(n), 'custom': {'keep': True}} for n in range(1, 5)])
                self.source[path] = path.read_bytes()

    def tearDown(self):
        self.service.stop()
        self.temp.cleanup()

    def resolve(self, aid, item):
        self.resolved.append((aid, item))
        return {'ok': True}

    def next_day(self):
        self.service.tick()  # establish both accounts' first day
        self.clock.now += timedelta(days=1)

    def idle(self):
        self.manager.task = {'state': 'idle'}

    def enabled(self, aid=A):
        self.service.settings(aid, {'health_enabled': True})

    def check_and_wait(self, aid=A, limit=1):
        result = self.service.check(aid, limit)
        self.service.health_thread.join(8)
        self.assertFalse(self.service.health_thread.is_alive())
        return result

    def assert_sources_preserved(self):
        for path, value in self.source.items():
            self.assertEqual(path.read_bytes(), value)


class SchedulingTests(Fixture):
    def test_defaults_and_no_first_day_sync(self):
        value = self.service.settings(A)
        self.assertTrue(value['enabled'])
        self.assertEqual(value['daily_time'], '09:00')
        self.assertFalse(value['health_enabled'])
        self.service.tick()
        self.assertEqual(self.manager.calls, [])

    def test_daily_incremental_each_account_once_and_restart(self):
        self.next_day()
        self.service.tick()
        self.assertEqual(self.manager.calls, [('sync', A, 'incremental')])
        self.idle()
        self.service.tick()
        self.assertEqual(self.manager.calls[-1], ('sync', B, 'incremental'))
        self.idle()
        restored = maintenance.Maintenance(self.manager, clock=self.clock)
        restored.tick()
        self.assertEqual(len(self.manager.calls), 2)
        self.clock.now += timedelta(days=1)
        restored.tick()
        self.assertEqual(len(self.manager.calls), 3)
        self.assert_sources_preserved()

    def test_busy_retries_without_consuming_date(self):
        self.next_day()
        self.manager.task = {'state': 'running', 'account': B}
        self.service.tick()
        self.assertIsNone(self.service.settings(A)['last_run_date'])
        self.idle()
        self.service.tick()
        self.assertEqual(self.manager.calls, [('sync', A, 'incremental')])

    def test_live_thread_blocks_even_terminal_task(self):
        self.next_day()
        self.manager.thread = types.SimpleNamespace(is_alive=lambda: True)
        self.service.tick()
        self.assertEqual(self.manager.calls, [])

    def test_start_race_retries(self):
        self.next_day()
        self.manager.fail_busy = True
        self.service.tick()
        self.assertIsNone(self.service.settings(A)['last_run_date'])
        self.manager.fail_busy = False
        self.service.tick()
        self.assertEqual(len(self.manager.calls), 1)

    def test_external_operation_lock_busy_retry(self):
        self.next_day()
        ready, release = threading.Event(), threading.Event()
        def hold():
            with operation_lock(self.home):
                ready.set()
                release.wait(5)
        thread = threading.Thread(target=hold)
        thread.start()
        self.assertTrue(ready.wait(2))
        try:
            self.service.tick()
            self.assertEqual(self.manager.calls, [])
            self.assertIsNone(self.service.settings(A)['last_run_date'])
        finally:
            release.set()
            thread.join(3)
        self.service.tick()
        self.assertEqual(len(self.manager.calls), 1)

    def test_time_disabled_and_unverified(self):
        self.next_day()
        self.service.settings(A, {'enabled': False})
        self.service.settings(B, {'daily_time': '11:00'})
        self.service.tick()
        self.assertEqual(self.manager.calls, [])
        self.clock.now = self.clock.now.replace(hour=11)
        state = self.registry.load()
        state['accounts'][1]['identity'] = None
        atomic_json(self.registry.path, state)
        self.service.tick()
        self.assertEqual(self.manager.calls, [])

    def test_clock_rollback_no_duplicate(self):
        self.next_day()
        self.service.tick()
        self.idle()
        self.clock.now -= timedelta(days=2)
        self.service.tick()
        self.assertEqual(len(self.manager.calls), 1)

    def test_new_account_gets_own_first_day(self):
        self.service.settings(A)
        self.clock.now += timedelta(days=1)
        self.service.settings(B)
        self.service.tick()
        self.idle()
        self.service.tick()
        self.assertEqual(self.manager.calls, [('sync', A, 'incremental')])

    def test_atomic_write_failure_does_not_launch(self):
        self.next_day()
        with patch.object(maintenance, 'atomic_json', side_effect=OSError('disk full')):
            with self.assertRaises(OSError):
                self.service.tick()
        self.assertEqual(self.manager.calls, [])
        self.assertIsNone(self.service.settings(A)['last_run_date'])
        self.service.tick()
        self.assertEqual(len(self.manager.calls), 1)

    def test_real_manager_lifecycle_with_offline_worker(self):
        worker = self.home / 'fake_worker.py'
        worker.write_text("import os, pathlib, sys\n"
                          "base = pathlib.Path(os.environ['BRIDGE_HOME'])\n"
                          "(base / ('worker-' + os.environ['BRIDGE_ACCOUNT_ID'])).write_text(' '.join(sys.argv[1:]))\n",
                          encoding='utf-8')
        manager = Manager(self.registry, worker_script=worker)
        service = maintenance.Maintenance(manager, clock=self.clock)
        service.tick()
        self.clock.now += timedelta(days=1)
        service.tick()
        manager.thread.join(5)
        self.assertFalse(manager.thread.is_alive())
        self.assertEqual(manager.task['state'], 'complete')
        self.assertEqual((self.home / ('worker-' + A)).read_text(), 'sync --mode incremental')
        self.assertFalse((self.home / ('worker-' + B)).exists())
        service.tick()
        manager.thread.join(5)
        self.assertEqual((self.home / ('worker-' + B)).read_text(), 'sync --mode incremental')
        self.assert_sources_preserved()

    def test_validation_and_settings_rollback(self):
        before = self.service.settings(A)
        for payload in ({'daily_time': '24:00'}, {'enabled': 1}, {'health_enabled': 'yes'}, {'extra': True}):
            with self.assertRaises(ValueError):
                self.service.settings(A, payload)
        with patch.object(maintenance, 'atomic_json', side_effect=OSError('disk full')):
            with self.assertRaises(OSError):
                self.service.settings(A, {'enabled': False})
        self.assertEqual(self.service.settings(A), before)
        with self.assertRaises(ValueError):
            self.service.settings('../escape')

    def test_corrupt_settings_preserved(self):
        self.service.path.write_text('{broken', encoding='utf-8')
        with self.assertRaises(ValueError):
            maintenance.Maintenance(self.manager)
        self.assertEqual(self.service.path.read_text('utf-8'), '{broken')

    def test_lifecycle_idempotent_stop(self):
        self.assertIs(maintenance.start(self.manager), self.service)
        thread = self.service.thread
        maintenance.start(self.manager)
        self.assertIs(self.service.thread, thread)
        maintenance.stop(self.manager)
        self.assertFalse(thread.is_alive())
        self.assertEqual(self.manager.calls, [])


class HealthTests(Fixture):
    def test_manual_without_auto_opt_in_and_bounded_limit(self):
        self.assertFalse(self.service.settings(A)['health_enabled'])
        self.check_and_wait(limit=1)
        for limit in (0, 21, True, '2', -1):
            with self.assertRaises(ValueError):
                self.service.check(A, limit)

    def test_definitive_vs_unknown(self):
        for value, expected in (({'ok': True}, 'available'),
                                ({'reason': 'aweme_deleted'}, 'gone'),
                                ({'reason': 'status_self_see'}, 'private'),
                                ({'err': 'gone'}, 'unknown'),
                                ({'err': 'cookie'}, 'unknown'),
                                ({'err': 'net'}, 'unknown'),
                                ({'status_code': 403}, 'unknown'), ({}, 'unknown')):
            self.assertEqual(maintenance.classify(value), expected)

    def test_isolation_separate_ledger_rotation_no_snapshot_mutation(self):
        self.enabled()
        self.check_and_wait()
        self.clock.now += timedelta(seconds=1)
        self.check_and_wait()
        self.assertEqual(self.resolved, [(A, '1'), (A, '2')])
        ledger = read_json(self.registry.base(A) / 'douyin_data' / 'maintenance-health.json')
        self.assertEqual(set(ledger['items']), {'1', '2'})
        self.assertFalse((self.registry.base(B) / 'douyin_data' / 'maintenance-health.json').exists())
        self.assertFalse((self.registry.base(A) / 'douyin_data' / 'recycle.json').exists())
        self.assert_sources_preserved()

    def test_production_resolver_uses_account_environment_and_timeout(self):
        result = types.SimpleNamespace(returncode=0, stdout=b'{"ok": false, "reason": "aweme_deleted"}\n')
        with patch.object(maintenance.subprocess, 'run', return_value=result) as run:
            self.assertEqual(maintenance.classify(maintenance._resolve(self.manager, A, '1')), 'gone')
        args, options = run.call_args
        self.assertEqual(options['env']['BRIDGE_ACCOUNT_ID'], A)
        self.assertEqual(options['env']['BRIDGE_HOME'], str(self.home))
        self.assertEqual(options['timeout'], 25)
        self.assertIn('-B', args[0])
        self.assertNotIn('record_gone', args[0][3])
        self.assertEqual(self.resolved, [])

    def test_cooldown_also_applies_between_manual_jobs(self):
        self.enabled()
        self.check_and_wait()
        self.service.last_sample_at = 100.0
        cancel = threading.Event()
        with patch.object(maintenance.time, 'monotonic', return_value=100.5), \
                patch.object(cancel, 'wait', return_value=True) as wait:
            self.service._check(A, ['2'], {'version': 1, 'items': {}}, cancel)
        wait.assert_called_once_with(1.5)
        self.assertEqual(len(self.resolved), 1)

    def test_exception_unknown_no_secret_text(self):
        self.enabled()
        def fail(*args):
            raise TimeoutError('SECRET_COOKIE')
        self.service.resolver = fail
        self.check_and_wait()
        text = (self.registry.base(A) / 'douyin_data' / 'maintenance-health.json').read_text('utf-8')
        self.assertNotIn('SECRET_COOKIE', text)
        self.assertEqual(json.loads(text)['items']['1']['state'], 'unknown')

    def test_rate_limit_and_stop_interrupts_wait(self):
        self.enabled()
        waits = []
        def wait(seconds):
            waits.append(seconds)
            self.service.stopped.set()
            return True
        cancel = threading.Event()
        self.service.health = {'state': 'running', 'checked': 0}
        with patch.object(cancel, 'wait', side_effect=wait):
            self.service._check(A, ['1', '2', '3'], {'version': 1, 'items': {}}, cancel)
        self.assertEqual(len(self.resolved), 1)
        self.assertEqual(waits, [maintenance.SAMPLE_INTERVAL])
        self.assertEqual(self.service.health['state'], 'stopped')

    def test_busy_blocks_health_and_health_blocks_schedule(self):
        self.enabled()
        self.manager.task = {'state': 'running'}
        with self.assertRaises(RuntimeError):
            self.service.check(A)
        self.idle()
        self.next_day()
        self.service.health_thread = types.SimpleNamespace(is_alive=lambda: True, join=lambda timeout: None)
        self.service.tick()
        self.assertEqual(self.manager.calls, [])
        with self.assertRaises(RuntimeError):
            self.service.check(A)

    def test_corrupt_ledger_and_snapshot_preserved(self):
        self.enabled()
        path = self.registry.base(A) / 'douyin_data' / 'maintenance-health.json'
        path.write_text('{bad', encoding='utf-8')
        with self.assertRaises(ValueError):
            self.service.check(A)
        self.assertEqual(path.read_text('utf-8'), '{bad')
        self.assert_sources_preserved()

    def test_health_has_no_balloon_notification(self):
        self.check_and_wait()
        restored = maintenance.Maintenance(self.manager, clock=self.clock)
        self.assertEqual(restored.notifications(A)['notifications'], [])


class DispatchTests(Fixture):
    def test_contract(self):
        dispatch = maintenance.dispatch
        self.assertIsNone(dispatch(self.manager, 'GET', '/other'))
        self.assertEqual(dispatch(self.manager, 'GET', '/maintenance/settings')[1], 400)
        self.assertEqual(dispatch(self.manager, 'GET', '/maintenance/settings?account=' + A)[1], 200)
        self.assertEqual(dispatch(self.manager, 'POST', '/maintenance/settings', {'account': A, 'health_enabled': True})[1], 200)
        self.assertEqual(dispatch(self.manager, 'GET', '/maintenance/check?account=' + A)[1], 405)
        self.assertEqual(dispatch(self.manager, 'POST', '/maintenance/check', {'account': A, 'limit': 1})[1], 202)
        self.service.health_thread.join(4)
        self.assertEqual(dispatch(self.manager, 'GET', '/maintenance/status')[1], 200)
        self.assertEqual(dispatch(self.manager, 'GET', '/maintenance/notifications')[1], 200)
        self.assertEqual(dispatch(self.manager, 'GET', '/maintenance/status?account=x&account=y')[1], 400)
        self.assertEqual(dispatch(self.manager, 'POST', '/maintenance/settings?account=' + B, {'account': A})[1], 400)
        self.assertEqual(dispatch(self.manager, 'GET', '/maintenance/status?account=')[1], 400)

    def test_progress_scoped_and_no_secrets(self):
        self.manager.task = {'account': B, 'state': 'running', 'message': 'SECRET_COOKIE'}
        atomic_json(self.registry.base(A) / 'douyin_data' / 'account-sync.json',
                    {'state': 'complete', 'added': 3, 'cookie': 'SECRET_COOKIE', 'message': 'SECRET_COOKIE', 'url': 'SECRET_COOKIE'})
        result = maintenance.progress(self.manager, A)
        self.assertEqual(result['task'], {'state': 'idle'})
        self.assertEqual(result['progress'], {})
        self.assertNotIn('SECRET_COOKIE', json.dumps(result))
        self.assertNotIn(B, json.dumps(result))


class HTTPTests(Fixture):
    def setUp(self):
        super().setUp()
        self.server = BoundedHTTPServer(('127.0.0.1', 0), Handler, token='test-token')
        self.server.manager = self.manager
        self.server_thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.server_thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.server_thread.join(3)
        super().tearDown()

    def request(self, method, path, payload=None, auth=True, origin=None):
        connection = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=5)
        headers = {'Content-Type': 'application/json'}
        if auth:
            headers['X-Bridge-Token'] = 'test-token'
        if origin:
            headers['Origin'] = origin
        connection.request(method, path, body=json.dumps(payload) if payload is not None else None, headers=headers)
        response = connection.getresponse()
        result = response.status, json.loads(response.read())
        connection.close()
        return result

    def test_routes_require_auth_and_origin(self):
        for path in ('/maintenance/settings?account=' + A, '/maintenance/status', '/maintenance/notifications', '/progress?account=' + A):
            self.assertEqual(self.request('GET', path, auth=False)[0], 401)
            self.assertEqual(self.request('GET', path, origin='https://evil.example')[0], 403)
            self.assertEqual(self.request('GET', path)[0], 200)
        self.assertEqual(self.request('POST', '/maintenance/check', {'account': A}, auth=False)[0], 401)
        self.assertEqual(self.request('GET', '/progress')[0], 400)
        self.assertEqual(self.request('GET', '/progress?account=../x')[0], 400)

    def test_cancel_auth_origin_and_scope(self):
        self.assertEqual(self.request('POST', '/maintenance/cancel', {'account': A}, auth=False)[0], 401)
        self.assertEqual(self.request('POST', '/maintenance/cancel', {'account': A}, origin='https://evil.example')[0], 403)
        self.assertEqual(self.request('POST', '/maintenance/cancel', {'account': A})[0], 200)
        self.assertEqual(self.request('POST', '/maintenance/cancel', {'account': '../x'})[0], 400)
        self.assertEqual(self.request('GET', '/maintenance/cancel?account=' + A)[0], 405)

    def test_http_settings_check_notifications(self):
        self.assertEqual(self.request('POST', '/maintenance/settings', {'account': A, 'health_enabled': True})[0], 200)
        self.assertEqual(self.request('POST', '/maintenance/check', {'account': A, 'limit': 1})[0], 202)
        self.service.health_thread.join(4)
        status, body = self.request('GET', '/maintenance/status?account=' + A)
        self.assertEqual(status, 200)
        self.assertEqual(body['health']['state'], 'complete')
        self.assertEqual(self.request('GET', '/maintenance/notifications?account=' + A)[1]['notifications'], [])
        self.assert_sources_preserved()

    def test_optional_modules_dispatch_after_auth(self):
        calls = []
        def dispatch(expected):
            def handle(manager, method, path, payload=None):
                calls.append((expected, method, path, payload))
                return ({'ok': True, 'module': expected}, 200) if path == expected else None
            return handle
        library = types.SimpleNamespace(dispatch=dispatch('/library-test'))
        playback = types.SimpleNamespace(dispatch=dispatch('/playback-test'))
        with patch.dict('sys.modules', {'bridge_library_api': library, 'bridge_playback_state': playback}):
            self.assertEqual(self.request('GET', '/library-test', auth=False)[0], 401)
            self.assertEqual(calls, [])
            self.assertEqual(self.request('GET', '/library-test')[0], 200)
            self.assertEqual(self.request('POST', '/playback-test', {'account': A})[0], 200)

    def test_missing_optional_modules_and_existing_accounts(self):
        import bridge_account_server as server_module
        original = server_module.importlib.import_module
        def load(name):
            if name in ('bridge_library_api', 'bridge_playback_state'):
                raise ModuleNotFoundError(name, name=name)
            return original(name)
        with patch.object(server_module.importlib, 'import_module', side_effect=load):
            self.assertEqual(self.request('GET', '/unmatched')[0], 404)
            self.assertEqual(self.request('GET', '/accounts')[0], 200)
            self.assertEqual(self.request('POST', '/accounts/sync', {'id': A, 'mode': 'incremental'})[0], 200)
        self.assertEqual(self.manager.calls, [('sync', A, 'incremental')])


if __name__ == '__main__':
    unittest.main()
