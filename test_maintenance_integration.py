"""Parent API regressions, isolated accounts and offline Manager worker only."""
from contextlib import contextmanager
from datetime import timedelta
import copy
import json
import os
import threading
import time
import unittest
from unittest.mock import patch

import bridge_accounts
from bridge_accounts import Manager, atomic_json, operation_lock
import bridge_maintenance as maintenance
from test_maintenance import Fixture, A, B


class CompletionTests(Fixture):
    def due(self):
        self.service.settings(B, {'enabled': False})
        self.next_day()
        self.service.tick()
        self.assertEqual(self.service.notifications(A)['notifications'], [])
        return self.manager.task['id']

    def complete(self, count=3, state='complete', run='new-run'):
        self.manager.task['state'] = state
        atomic_json(self.registry.base(A) / 'douyin_data' / 'account-sync.json', {
            'state': 'complete', 'mode': 'incremental', 'run': run,
            'counts': {'favorites': count, 'likes': 2 if count > 0 else 0},
            'message': 'SECRET_COOKIE'})
        self.service.tick()

    def test_positive_completion_stable_persisted_nondestructive_event(self):
        task_id = self.due()
        self.complete()
        first = self.service.notifications(A)
        event = first['notifications'][0]
        self.assertEqual(event, {'id': 'scheduled-sync:' + A + ':' + task_id,
                                 'account': A, 'kind': 'sync_complete',
                                 'date': self.clock().date().isoformat(),
                                 'count': 5, 'message': '同步完成，新增 5 项'})
        self.service.tick()
        self.assertEqual(first, self.service.notifications(A))
        restored = maintenance.Maintenance(self.manager, clock=self.clock)
        restored.tick()
        self.assertEqual(first, restored.notifications(A))
        self.assertEqual(restored.notifications(B)['notifications'], [])
        self.assertNotIn('SECRET_COOKIE', json.dumps(first))
        self.assert_sources_preserved()

    def test_restart_before_observation_keeps_task_id(self):
        task_id = self.due()
        self.complete(0)
        # Recreate the unobserved state to exercise crash after worker, before tick.
        run = self.service.state['accounts'][A]['scheduled_run']
        run['observed'] = False
        self.service._save()
        atomic_json(self.registry.base(A) / 'douyin_data' / 'account-sync.json', {
            'state': 'complete', 'mode': 'incremental', 'run': 'fresh',
            'counts': {'favorites': 2}})
        restored = maintenance.Maintenance(self.manager, clock=self.clock)
        restored.tick()
        self.assertTrue(restored.notifications(A)['notifications'][0]['id'].endswith(task_id))

    def test_zero_failed_cancelled_never_notify_or_retry(self):
        self.due()
        for state in ('failed', 'cancelled', 'complete'):
            self.manager.task['state'] = state
            run = self.service.state['accounts'][A]['scheduled_run']
            run['observed'] = False
            self.complete(0, state)
            self.assertEqual(self.service.notifications(A)['notifications'], [])
            self.assertEqual(len(self.manager.calls), 1)

    def test_network_failure_containing_busy_is_not_retried(self):
        self.due()
        self.manager.task.update(state='failed', message='remote busy SECRET_COOKIE')
        self.service.tick()
        self.service.tick()
        self.assertEqual(len(self.manager.calls), 1)
        self.assertEqual(self.service.state['accounts'][A]['scheduled_run']['outcome'], 'failed')

    def test_explicit_busy_codes_retry_only_failed_task(self):
        self.due()
        self.manager.task.update(state='failed', code='lock_busy')
        self.service.tick()
        self.assertEqual(len(self.manager.calls), 2)
        self.manager.task.update(state='failed', code='busy')
        self.service.tick()
        self.assertEqual(len(self.manager.calls), 3)

    def test_internal_baseline_evidence_is_not_public_progress(self):
        atomic_json(self.registry.base(A) / 'douyin_data' / 'account-sync.json', {
            'state': 'complete', 'mode': 'incremental', 'run': 'SECRET_COOKIE'})
        self.due()
        self.assertNotIn('SECRET_COOKIE', json.dumps(maintenance.progress(self.manager, A)))
        self.assertNotIn('scheduled_run', self.service.settings(A))
        self.assertNotIn('SECRET_COOKIE', json.dumps(self.service.status(A)))

    def test_previous_completed_sync_counters_never_notify(self):
        atomic_json(self.registry.base(A) / 'douyin_data' / 'account-sync.json', {
            'state': 'complete', 'mode': 'incremental', 'run': 'old-run',
            'counts': {'favorites': 99}})
        self.due()
        self.manager.task['state'] = 'complete'
        self.service.tick()
        self.assertEqual(self.service.notifications(A)['notifications'], [])

    def test_observation_save_failure_rolls_back_and_retries_once(self):
        self.due()
        self.manager.task['state'] = 'complete'
        atomic_json(self.registry.base(A) / 'douyin_data' / 'account-sync.json', {
            'state': 'complete', 'mode': 'incremental', 'run': 'fresh',
            'counts': {'favorites': 2}})
        with patch.object(maintenance, 'atomic_json', side_effect=OSError('disk')):
            with self.assertRaises(OSError):
                self.service.tick()
        self.assertEqual(self.service.notifications(A)['notifications'], [])
        self.service.tick()
        self.assertEqual(len(self.service.notifications(A)['notifications']), 1)

    def test_obsolete_notification_kinds_hidden_without_destructive_read(self):
        self.service.state['notifications'] = [
            {'account': A, 'kind': 'scheduled_sync', 'date': '2026-11-22'},
            {'id': 'old-health', 'account': A, 'kind': 'health_complete', 'count': 2}]
        before = copy.deepcopy(self.service.state)
        self.assertEqual(self.service.notifications(A)['notifications'], [])
        self.assertEqual(before, self.service.state)

    def test_completed_replaced_task_never_reuses_other_task_evidence(self):
        self.due()
        self.manager.task = {'id': 'different-task', 'account': A, 'kind': 'sync', 'state': 'complete'}
        atomic_json(self.registry.base(A) / 'douyin_data' / 'account-sync.json', {
            'state': 'complete', 'mode': 'incremental', 'run': 'different-run',
            'counts': {'favorites': 99}})
        self.service.tick()
        self.assertEqual(self.service.notifications(A)['notifications'], [])
        self.assertEqual(self.service.state['accounts'][A]['scheduled_run']['outcome'], 'unobserved')
        self.assertEqual(len(self.manager.calls), 1)

    def test_actual_manager_remote_failure_is_not_retried(self):
        worker = self.home / 'offline-failure.py'
        worker.write_text("import os,pathlib,json,sys\n"
                          "home=pathlib.Path(os.environ['BRIDGE_HOME'])\n"
                          "(home/'attempts').open('a').write('attempt\\n')\n"
                          "p=home/'accounts'/os.environ['BRIDGE_ACCOUNT_ID']/'douyin_data'/'account-sync.json'\n"
                          "p.write_text(json.dumps({'state':'failed','error':'incomplete',"
                          "'message':'remote busy SECRET_COOKIE'}))\n"
                          "sys.exit(1)\n", 'utf-8')
        manager = Manager(self.registry, worker_script=worker)
        service = maintenance.Maintenance(manager, clock=self.clock)
        service.settings(B, {'enabled': False})
        service.tick()
        self.clock.now += timedelta(days=1)
        service.tick()
        manager.thread.join(5)
        self.assertEqual(manager.task['state'], 'failed')
        self.assertEqual(manager.task['code'], 'incomplete')
        service.tick()
        restored = maintenance.Maintenance(manager, clock=self.clock)
        restored.tick()
        self.assertEqual((self.home / 'attempts').read_text(), 'attempt\n')
        self.assertEqual(service.notifications(A)['notifications'], [])
        self.assert_sources_preserved()

    def test_actual_manager_worker_lock_takeover_retries_without_subprocess(self):
        manager = Manager(self.registry)
        service = maintenance.Maintenance(manager, clock=self.clock)
        service.settings(B, {'enabled': False})
        service.tick()
        self.clock.now += timedelta(days=1)
        worker_entered, takeover = threading.Event(), threading.Event()
        original_lock = bridge_accounts.operation_lock

        @contextmanager
        def gated_lock(home):
            worker_entered.set()
            if not takeover.wait(3):
                raise AssertionError('test takeover not injected')
            with original_lock(home):
                yield

        # Patch only Manager._run lock acquisition, leaving scheduler probe real.
        with patch.object(bridge_accounts, 'operation_lock', gated_lock), \
                patch.object(bridge_accounts.subprocess, 'Popen') as spawn:
            service.tick()
            self.assertTrue(worker_entered.wait(3))
            held, release = threading.Event(), threading.Event()
            def hold_external():
                with operation_lock(self.home):
                    held.set()
                    release.wait(5)
            holder = threading.Thread(target=hold_external)
            holder.start()
            try:
                self.assertTrue(held.wait(2))
                takeover.set()
                manager.thread.join(3)
                self.assertFalse(manager.thread.is_alive())
                self.assertEqual(manager.task['state'], 'failed')
                self.assertEqual(manager.task['message'], maintenance.LOCK_BUSY_MESSAGE)
                self.assertNotIn('code', manager.task)
                service.tick()  # observe lock failure; occupied probe defers retry
                self.assertIsNone(service.settings(A)['last_run_date'])
            finally:
                release.set()
                holder.join(3)
            spawn.assert_not_called()

        worker = self.home / 'offline-worker.py'
        worker.write_text("import os,pathlib,json\n"
                          "p=pathlib.Path(os.environ['BRIDGE_HOME'])/'accounts'/os.environ['BRIDGE_ACCOUNT_ID']/'douyin_data'/'account-sync.json'\n"
                          "p.write_text(json.dumps({'state':'complete','mode':'incremental',"
                          "'run':'takeover-retry','counts':{'favorites':2}}))\n", 'utf-8')
        manager.worker_script = worker
        service.tick()
        manager.thread.join(5)
        self.assertFalse(manager.thread.is_alive())
        self.assertEqual(manager.task['state'], 'complete')
        service.tick()
        self.assertEqual(service.notifications(A)['notifications'][0]['count'], 2)
        self.assert_sources_preserved()


class AutomaticHealthTests(Fixture):
    def test_default_off_and_first_day_safe(self):
        self.service.settings(A, {'enabled': False})
        self.service.settings(B, {'enabled': False})
        self.next_day()
        self.service.tick()
        self.assertIsNone(self.service.health_thread)
        self.service.settings(A, {'health_enabled': True})
        self.clock.now -= timedelta(days=1)
        self.service.tick()
        self.assertIsNone(self.service.health_thread)

    def test_due_health_daily_and_restart_dedup_separate_date(self):
        self.service.settings(A, {'enabled': False, 'health_enabled': True})
        self.service.settings(B, {'enabled': False})
        self.next_day()
        with patch.object(self.service, '_items', return_value=['1']):
            self.service.tick()
            self.service.health_thread.join(3)
        self.assertEqual(self.resolved, [(A, '1')])
        self.assertIsNone(self.service.settings(A)['last_run_date'])
        self.assertEqual(self.service.settings(A)['last_health_date'], self.clock().date().isoformat())
        restored = maintenance.Maintenance(self.manager, clock=self.clock, resolver=self.resolve)
        restored.tick()
        self.assertIsNone(restored.health_thread)
        self.assertEqual(restored.notifications(A)['notifications'], [])

    def test_health_waits_for_sync_terminal_then_runs(self):
        self.service.settings(A, {'health_enabled': True})
        self.service.settings(B, {'enabled': False})
        self.next_day()
        self.service.tick()
        self.assertIsNone(self.service.health_thread)
        self.service.tick()
        self.assertIsNone(self.service.health_thread)
        self.manager.task['state'] = 'complete'
        with patch.object(self.service, '_items', return_value=['1']):
            self.service.tick()
            self.service.health_thread.join(3)
        self.assertEqual(self.resolved, [(A, '1')])
        self.assertEqual(self.service.notifications(A)['notifications'], [])

    def test_health_does_not_lose_reservation_to_probe_contention(self):
        self.service.settings(A, {'enabled': False, 'health_enabled': True})
        self.service.settings(B, {'enabled': False})
        self.next_day()
        with patch.object(maintenance, 'operation_lock', side_effect=RuntimeError('busy')):
            self.service.tick()
        self.assertIsNone(self.service.settings(A)['last_health_date'])

    def test_cancel_scoped_independent_and_new_check_uses_new_event(self):
        entered, release = threading.Event(), threading.Event()
        def resolve(aid, item):
            entered.set()
            release.wait(3)
            return {'ok': True}
        self.service.resolver = resolve
        try:
            self.service.check(A, 3)
            self.assertTrue(entered.wait(2))
            first_event = self.service.health_cancel
            self.assertEqual(self.service.cancel(B)['health'], {'state': 'idle'})
            self.assertFalse(first_event.is_set())
            result, code = maintenance.dispatch(self.manager, 'POST', '/maintenance/cancel', {'account': A})
            self.assertEqual(code, 200)
            self.assertEqual(result['health']['state'], 'cancelling')
            self.assertFalse(self.service.stopped.is_set())
        finally:
            release.set()
            self.service.health_thread.join(3)
        self.assertEqual(self.service.health['state'], 'cancelled')
        self.assertEqual(self.service.health['checked'], 1)
        self.service.last_sample_at = None
        self.service.check(A, 1)
        self.service.health_thread.join(3)
        self.assertIsNot(first_event, self.service.health_cancel)
        self.assertFalse(self.service.health_cancel.is_set())
        self.assertEqual(self.service.health['state'], 'complete')
        self.service.settings(B, {'enabled': False})
        self.next_day()
        self.service.tick()
        self.assertEqual(self.manager.calls, [('sync', A, 'incremental')])
        self.assert_sources_preserved()

    def test_manual_default_twenty_and_api_bounds(self):
        with patch.object(self.service, 'check', return_value={'ok': True}) as check:
            result, code = maintenance.dispatch(self.manager, 'POST', '/maintenance/check', {'account': A})
            self.assertEqual(code, 202)
            check.assert_called_once_with(A, 20)
        for value in (21, 200, 0, True, 1.5, '20'):
            self.assertEqual(maintenance.dispatch(self.manager, 'POST', '/maintenance/check',
                             {'account': A, 'limit': value})[1], 400)
        for payload in ({}, {'account': B, 'other': True}):
            self.assertEqual(maintenance.dispatch(self.manager, 'POST', '/maintenance/cancel', payload)[1], 400)


class ProgressTests(Fixture):
    def structured(self, **changes):
        now = time.time()
        value = {'account': A, 'stage': 2, 'state': 'running', 'count': 7,
                 'message': 'SECRET_COOKIE', 'updated_at': now,
                 'started_at': now - 65, 'elapsed_seconds': 65}
        value.update(changes)
        atomic_json(self.registry.base(A) / 'douyin_data' / 'progress.json', value)

    def test_dual_json_fixed_label_elapsed_and_task_authority(self):
        self.structured()
        self.manager.task = {'account': A, 'kind': 'sync', 'state': 'cancelled',
                             'message': 'SECRET_COOKIE', 'code': 'cancelled'}
        result = maintenance.progress(self.manager, A)
        self.assertEqual(result['progress'], {'state': 'cancelled', 'stage': 'favorites',
                         'message': '同步已取消', 'count': 7, 'elapsed_seconds': 65, 'error': 'cancelled'})
        self.assertNotIn('SECRET_COOKIE', json.dumps(result))

    def test_alias_states_and_stage_enums(self):
        for alias, expected in [('completed', 'complete'), ('done', 'complete'), ('error', 'failed'),
                                ('canceled', 'cancelled'), ('starting', 'running')]:
            self.structured(stage='verify', state=alias)
            result = maintenance.progress(self.manager, A)['progress']
            self.assertEqual(result['state'], expected)
            self.assertEqual(result['stage'], 'session')
        self.manager.task = {'account': A, 'state': 'canceled'}
        self.structured(state='running')
        self.assertEqual(maintenance.progress(self.manager, A)['progress']['state'], 'cancelled')

    def test_nested_worker_progress_kind_received_pages_counts(self):
        self.manager.task = {'account': A, 'state': 'running', 'kind': 'sync',
                             'progress': {'kind': 'likes', 'received': 18, 'pages': 4,
                                          'counts': {'favorites': 2}, 'message': 'SECRET_COOKIE'}}
        result = maintenance.progress(self.manager, A)['progress']
        self.assertEqual(result['stage'], 'likes')
        self.assertEqual(result['count'], 18)
        self.assertEqual(result['message'], '同步喜欢')
        self.manager.task['progress'] = {'kind': 'build', 'counts': {'favorites': 2, 'likes': 3}}
        self.assertEqual(maintenance.progress(self.manager, A)['progress']['count'], 5)

    def test_current_nested_progress_beats_older_dual_writer_stage(self):
        self.structured(stage=2, count=200)
        self.manager.task = {'account': A, 'state': 'running', 'kind': 'sync',
                             'progress': {'kind': 'likes', 'received': 8, 'pages': 1}}
        result = maintenance.progress(self.manager, A)['progress']
        self.assertEqual(result['stage'], 'likes')
        self.assertEqual(result['count'], 8)

    def test_worker_file_fallback_and_running_overrides_complete(self):
        self.manager.task = {'account': A, 'kind': 'sync', 'state': 'running'}
        self.structured(stage=0, state='complete')
        atomic_json(self.registry.base(A) / 'douyin_data' / 'account-sync.json',
                    {'kind': 'favorites', 'state': 'complete', 'pages': 3, 'received': 12})
        result = maintenance.progress(self.manager, A)['progress']
        self.assertEqual(result['stage'], 'favorites')
        self.assertEqual(result['state'], 'running')
        self.assertEqual(result['count'], 12)

    def test_stale_empty_unmeaningful_malformed_cross_account_fallback(self):
        self.manager.task = {'account': A, 'state': 'running', 'kind': 'sync'}
        for changes in ({'updated_at': time.time() - 121}, {'stage': 'SECRET_COOKIE'},
                        {'stage': {}}, {'account': B}, {'updated_at': float('nan')}):
            self.structured(**changes)
            self.assertEqual(maintenance.progress(self.manager, A)['progress'], {})
        path = self.registry.base(A) / 'douyin_data' / 'progress.json'
        path.write_text('{bad', 'utf-8')
        self.assertEqual(maintenance.progress(self.manager, A)['progress'], {})
        path.unlink()
        self.assertEqual(maintenance.progress(self.manager, A)['progress'], {})

    def test_stale_worker_file_and_unrelated_task_do_not_mask_png(self):
        path = self.registry.base(A) / 'douyin_data' / 'account-sync.json'
        atomic_json(path, {'state': 'running', 'kind': 'likes', 'received': 4})
        old = time.time() - maintenance.PROGRESS_MAX_AGE - 1
        os.utime(path, (old, old))
        self.manager.task = {'account': A, 'state': 'running', 'kind': 'sync'}
        self.assertEqual(maintenance.progress(self.manager, A)['progress'], {})
        self.structured(stage=2)
        self.manager.task['kind'] = 'login'
        self.assertEqual(maintenance.progress(self.manager, A)['progress'], {})

    def test_only_allowlisted_reason_codes(self):
        self.structured(state='failed', stage=5, error='SECRET_COOKIE')
        result = maintenance.progress(self.manager, A)
        self.assertNotIn('error', result['progress'])
        self.assertNotIn('SECRET_COOKIE', json.dumps(result))
        self.structured(state='failed', stage=5, error='session_expired')
        self.assertEqual(maintenance.progress(self.manager, A)['progress']['error'], 'session_expired')

    def test_rebuild_progress_is_visible_when_current_and_not_stale_login(self):
        self.structured(stage=4, state='running', count=12, elapsed_seconds=3)
        atomic_json(self.registry.base(A) / 'douyin_data' / 'account-sync.json',
                    {'kind': 'favorites', 'state': 'failed', 'received': 9})
        self.manager.task = {'id': 'r1', 'account': A, 'kind': 'rebuild', 'state': 'running'}
        result = maintenance.progress(self.manager, A)['progress']
        self.assertEqual(result['state'], 'running')
        self.assertEqual(result['stage'], 'rebuild')
        self.assertEqual(result['count'], 12)
        (self.registry.base(A) / 'douyin_data' / 'progress.json').unlink()
        self.assertEqual(maintenance.progress(self.manager, A)['progress'], {})
        self.manager.task['kind'] = 'login'
        self.structured(stage=2, state='running')
        self.assertEqual(maintenance.progress(self.manager, A)['progress'], {})

    def test_stale_complete_marker_does_not_mask_failed_or_cancelled_work(self):
        self.structured(stage=0, state='complete', count=0)
        self.manager.task = {'account': A, 'kind': 'sync', 'state': 'failed', 'code': 'incomplete'}
        self.assertEqual(maintenance.progress(self.manager, A)['progress'], {})
        self.manager.task['state'] = 'cancelled'
        self.assertEqual(maintenance.progress(self.manager, A)['progress'], {})
        self.manager.task = {'account': A, 'kind': 'rebuild', 'state': 'failed'}
        self.assertEqual(maintenance.progress(self.manager, A)['progress'], {})

    def test_actual_dual_writer_json_and_png_in_temp_dir(self):
        import bridge_progress
        data = self.registry.base(A) / 'douyin_data'
        with patch.object(bridge_progress, 'DATA', data), patch.object(bridge_progress, 'ACCOUNT', A), \
                patch.object(bridge_progress, 'PROGRESS', data / 'progress.png'):
            bridge_progress.set_stage(3, 17, 'SECRET_COOKIE')
        self.assertTrue((data / 'progress.png').read_bytes().startswith(b'\x89PNG'))
        result = maintenance.progress(self.manager, A)['progress']
        self.assertEqual(result['stage'], 'likes')
        self.assertEqual(result['count'], 17)
        self.assertNotIn('SECRET_COOKIE', json.dumps(result))


if __name__ == '__main__':
    unittest.main()
