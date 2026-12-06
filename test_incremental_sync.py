"""Incremental sync regressions: synthetic pages and isolated files only."""
from contextlib import ExitStack
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import bridge_account_worker as worker
from bridge_accounts import Manager, Registry, atomic_json, read_json


def page(ids, cursor, more=1, kind='favorites'):
    return {'status_code': 0, 'aweme_list': [value if isinstance(value, dict) else {'aweme_id': value, 'desc': 'remote'} for value in ids],
            'cursor' if kind == 'favorites' else 'max_cursor': str(cursor), 'has_more': more}


class IncrementalTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='Bridge-inc-')
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.data = self.home / 'douyin_data'
        self.data.mkdir()
        self.run = self.data / 'run'
        self.old = [{'aweme_id': '100', 'desc': 'local', 'seq': 27, 'custom': {'x': [1, 2]}},
                    {'aweme_id': '101', 'desc': 'unchanged', 'seq': 28}]
        atomic_json(self.data / 'favorites.json', self.old)
        atomic_json(self.data / 'likes.json', self.old)

    def crawl(self, pages, *, known=('100', '101'), directory=None, kind='favorites'):
        calls = []
        def fetch(cursor):
            calls.append(cursor)
            return pages[cursor]
        result = worker.crawl_all(kind, fetch, directory or self.run, lambda *a: None,
                                  delay=0, known_ids=known)
        return result, calls

    def test_incremental_requests_three_pages_while_full_requests_ten(self):
        pages = {str(i): page(['200'] if i == 0 else ['100'], i + 1, int(i < 9)) for i in range(10)}
        inc, inc_calls = self.crawl(pages)
        full, full_calls = self.crawl(pages, known=None, directory=self.data / 'full')
        self.assertEqual(inc_calls, ['0', '1', '2'])
        self.assertEqual(len(full_calls), 10)
        self.assertEqual(inc['stop_reason'], 'known_pages')
        self.assertEqual(full['stop_reason'], 'end')
        self.assertEqual(inc['seen_new_ids'], ['200'])

    def test_new_page_resets_streak_and_wrapped_ids_are_recognized(self):
        pages = {'0': page(['100'], 1), '1': page([{'aweme_info': {'aweme_id': '200'}}], 2),
                 '2': page(['100'], 3), '3': page(['101'], 4)}
        result, calls = self.crawl(pages)
        self.assertEqual(calls, ['0', '1', '2', '3'])
        self.assertEqual(result['seen_new_ids'], ['200'])

    def test_duplicate_new_ids_do_not_reset_no_new_streak(self):
        pages = {'0': page(['200', '200'], 1), '1': page(['200'], 2), '2': page(['200'], 3)}
        result, calls = self.crawl(pages)
        self.assertEqual(len(calls), 3)
        self.assertEqual(result['seen_new_ids'], ['200'])

    def test_empty_intermediate_pages_cannot_trigger_early_stop(self):
        pages = {'0': page(['100'], 1), '1': page([], 2), '2': page([], 3),
                 '3': page(['200'], 4), '4': page(['100'], 5), '5': page(['101'], 6)}
        result, calls = self.crawl(pages)
        self.assertEqual(len(calls), 6)
        self.assertEqual(result['seen_new_ids'], ['200'])

    def test_empty_local_library_runs_to_end_even_with_remote_duplicates(self):
        pages = {'0': page(['200'], 1), '1': page(['200'], 2),
                 '2': page(['200'], 3), '3': page(['201'], 0, 0)}
        result, calls = self.crawl(pages, known=())
        self.assertEqual(len(calls), 4)
        self.assertEqual(result['stop_reason'], 'end')

    def test_malformed_items_do_not_advance_checkpoint(self):
        for row in ({}, None, {'aweme_id': True}, {'aweme_id': ''}):
            with self.subTest(row=row), self.assertRaises(worker.Incomplete):
                self.crawl({'0': page([row] if isinstance(row, dict) else [], 1)} if row is not None else
                           {'0': {'status_code': 0, 'aweme_list': [None], 'cursor': '1', 'has_more': 1}})
            self.assertFalse((self.run / 'favorites-position.json').exists())

    def test_resume_keeps_streak_and_retries_exact_failed_cursor(self):
        calls = []
        def failing(cursor):
            calls.append(cursor)
            if cursor == '2':
                raise OSError('synthetic disconnect')
            return page(['200'] if cursor == '0' else ['100'], int(cursor) + 1)
        with self.assertRaises(OSError):
            worker.crawl_all('favorites', failing, self.run, lambda *a: None, delay=0, known_ids={'100'})
        self.assertEqual(calls, ['0', '1', '2'])
        checkpoint = read_json(self.run / 'favorites-position.json')
        self.assertEqual(checkpoint['no_new_pages'], 1)
        result, calls = self.crawl({'2': page(['100'], 3)}, known={'100'})
        self.assertEqual(calls, ['2'])
        self.assertEqual(result['stop_reason'], 'known_pages')
        self.assertEqual(result['seen_new_ids'], ['200'])

    def test_incremental_publish_preserves_old_rows_and_is_idempotent(self):
        self.crawl({'0': page(['200', '200', '100'], 1), '1': page(['100'], 2), '2': page(['101'], 3)})
        before = copy.deepcopy(self.old)
        with patch.object(worker, 'DATA', self.data):
            self.assertEqual(worker.publish('favorites', self.run, baseline_ids={'100', '101'}), 1)
            output = read_json(self.data / 'favorites.json')
            self.assertEqual([r['aweme_id'] for r in output], ['200', '100', '101'])
            self.assertEqual(output[1:], before)
            from douyin_lib import load_rows
            self.assertEqual([r['aweme_id'] for r in load_rows(self.data / 'favorites.json', 'fav')], ['200', '100', '101'])
            saved = (self.data / 'favorites.json').read_bytes()
            self.assertEqual(worker.publish('favorites', self.run, baseline_ids={'100', '101'}), 1)
            self.assertEqual((self.data / 'favorites.json').read_bytes(), saved)

    def test_no_additions_leave_library_bytes_untouched(self):
        self.crawl({'0': page(['100'], 1), '1': page(['101'], 2)})
        path = self.data / 'favorites.json'
        before = path.read_bytes()
        with patch.object(worker, 'DATA', self.data):
            self.assertEqual(worker.publish('favorites', self.run, baseline_ids={'100', '101'}), 0)
        self.assertEqual(path.read_bytes(), before)

    def test_bad_library_is_preserved_and_never_treated_as_empty(self):
        path = self.data / 'favorites.json'
        for content in ('broken json', '{}', '[{}]'):
            path.write_text(content, 'utf-8')
            with patch.object(worker, 'DATA', self.data), self.assertRaises((worker.Incomplete, ValueError)):
                worker.library_rows('favorites')
            self.assertEqual(path.read_text('utf-8'), content)


    def test_legacy_incremental_checkpoint_reconstructs_no_new_streak(self):
        atomic_json(self.run / 'favorites/000001.json', page(['200'], 1))
        atomic_json(self.run / 'favorites/000002.json', page(['100'], 2))
        atomic_json(self.run / 'favorites-position.json',
                    {'cursor': '2', 'pages': 2, 'count': 2, 'complete': False, 'visited': ['0', '1']})
        result, calls = self.crawl({'2': page(['101'], 3)})
        self.assertEqual(calls, ['2'])
        self.assertEqual(result['seen_new_ids'], ['200'])
        self.assertEqual(result['stop_reason'], 'known_pages')

    def test_legacy_checkpoint_missing_pages_fails_without_remote_request(self):
        atomic_json(self.run / 'favorites-position.json',
                    {'cursor': '2', 'pages': 2, 'count': 2, 'complete': False, 'visited': ['0', '1']})
        fetch = Mock()
        with self.assertRaises(worker.Incomplete):
            worker.crawl_all('favorites', fetch, self.run, lambda *a: None, known_ids={'100'}, delay=0)
        fetch.assert_not_called()

    def test_new_pages_are_prepended_across_multiple_updates(self):
        atomic_json(self.run / 'favorites/000001.json', page(['200'], 0, 0))
        with patch.object(worker, 'DATA', self.data):
            worker.publish('favorites', self.run, baseline_ids={'100', '101'})
            previous = read_json(self.data / 'favorites.json')
            run2 = self.data / 'run2'
            atomic_json(run2 / 'favorites/000001.json', page(['201', '202', '200'], 0, 0))
            worker.publish('favorites', run2, baseline_ids={'100', '101', '200'})
            after = read_json(self.data / 'favorites.json')
            self.assertEqual(after[2:], previous)
            from douyin_lib import load_rows
            self.assertEqual([r['aweme_id'] for r in load_rows(self.data / 'favorites.json', 'fav')],
                             ['201', '202', '200', '100', '101'])


class SyncIntegrationTests(unittest.TestCase):
    setUp = IncrementalTests.setUp
    def run_sync(self, mode, *, fail_favorites=None, fail_build=False):
        registry = Registry(self.home)
        aid = 'a' * 32
        user = {'uid': '101', 'sec_uid': 'sec_101', 'nickname': 'synthetic'}
        registry.register(aid, user)
        calls = {'favorites': [], 'likes': []}
        session = Mock()
        session.__enter__ = Mock(return_value=session)
        session.__exit__ = Mock(return_value=False)
        def fetch(kind, cursor):
            calls[kind].append(cursor)
            if kind == 'favorites' and cursor == fail_favorites:
                raise OSError('synthetic disconnect')
            i = int(cursor)
            return page(['200'] if i == 0 else ['100'], i + 1, int(i < 9), kind)
        crawl = worker.crawl_all
        with ExitStack() as stack:
            for obj, name, value in ((worker, 'DATA', self.data), (worker, 'ACCOUNT', aid)):
                stack.enter_context(patch.object(obj, name, value))
            stack.enter_context(patch('bridge_accounts.Registry', return_value=registry))
            stack.enter_context(patch('douyin_session.DouyinSession', return_value=session))
            stack.enter_context(patch.object(worker, 'identity', return_value=user))
            stack.enter_context(patch('douyin_fav_http.load_template', return_value={'cookie': 'SYNTHETIC'}))
            stack.enter_context(patch.object(worker, 'verify_template', side_effect=lambda t, u: t))
            stack.enter_context(patch('douyin_fav_http.http_page', side_effect=lambda t, c: fetch('favorites', c)))
            stack.enter_context(patch('douyin_like_http.http_page', side_effect=lambda a, u, c, **kw: fetch('likes', c)))
            stack.enter_context(patch('douyin_like_http.Auth'))
            stack.enter_context(patch('douyin_like_http._webid_from_template', return_value='synthetic'))
            stack.enter_context(patch.object(worker, 'crawl_all', side_effect=lambda *a, **kw: crawl(*a, **kw, delay=0)))
            stack.enter_context(patch('subprocess.run', side_effect=OSError('build') if fail_build else None))
            if fail_favorites is not None or fail_build:
                with self.assertRaises(OSError):
                    worker.sync(mode)
            else:
                worker.sync(mode)
        return calls, read_json(self.data / 'account-sync.json')

    def test_real_sync_dispatch_stops_both_libraries_after_three_pages(self):
        calls, state = self.run_sync('incremental')
        self.assertEqual(calls, {'favorites': ['0', '1', '2'], 'likes': ['0', '1', '2']})
        self.assertEqual(state['mode'], 'incremental')
        self.assertEqual(state['counts'], {'favorites': 1, 'likes': 1})
        self.assertEqual(state['stop_reasons'], {'favorites': 'known_pages', 'likes': 'known_pages'})
        self.assertIn('增量', state['message'])
        for kind in calls:
            rows = read_json(self.data / (kind + '.json'))
            self.assertEqual(rows[1:], self.old)
            self.assertEqual(rows[0]['aweme_id'], '200')
        self.assertIn('like_window', rows[0])
        self.assertNotIn('collect_window', rows[0])

    def test_real_sync_full_dispatch_reaches_end_of_both_libraries(self):
        calls, state = self.run_sync('full')
        self.assertEqual([len(c) for c in calls.values()], [10, 10])
        self.assertEqual(state['stop_reasons'], {'favorites': 'end', 'likes': 'end'})

    def test_resume_twice_keeps_original_mode_and_no_new_streak(self):
        calls, failed = self.run_sync('incremental', fail_favorites='2')
        self.assertEqual(calls['favorites'], ['0', '1', '2'])
        calls, failed_again = self.run_sync('resume', fail_favorites='2')
        self.assertEqual(calls['favorites'], ['2'])
        self.assertEqual(failed_again['mode'], 'incremental')
        calls, done = self.run_sync('resume')
        self.assertEqual(calls, {'favorites': ['2'], 'likes': ['0', '1', '2']})
        self.assertEqual(done['run'], failed['run'])
        self.assertEqual(done['counts'], {'favorites': 1, 'likes': 1})
        self.assertEqual(done['mode'], 'incremental')

    def test_build_failure_resume_does_not_fetch_or_rewrite_libraries(self):
        calls, failed = self.run_sync('incremental', fail_build=True)
        snapshots = {kind: (self.data / (kind + '.json')).read_bytes() for kind in calls}
        calls, done = self.run_sync('resume')
        self.assertEqual(calls, {'favorites': [], 'likes': []})
        self.assertEqual(done['counts'], {'favorites': 1, 'likes': 1})
        for kind, before in snapshots.items():
            self.assertEqual((self.data / (kind + '.json')).read_bytes(), before)

    def test_old_incremental_run_uses_prior_mode_when_creating_scan_config(self):
        run = '123'
        directory = self.data / 'account-sync-runs' / run
        atomic_json(self.data / 'account-sync.json',
                    {'state': 'failed', 'run': run, 'mode': 'incremental'})
        atomic_json(directory / 'favorites/000001.json', page(['200'], 1))
        atomic_json(directory / 'favorites/000002.json', page(['100'], 2))
        atomic_json(directory / 'favorites-position.json',
                    {'cursor': '2', 'pages': 2, 'count': 2, 'complete': False, 'visited': ['0', '1']})
        calls, done = self.run_sync('resume')
        self.assertEqual(calls['favorites'], ['2'])
        self.assertEqual(done['mode'], 'incremental')
        self.assertEqual(read_json(directory / 'scan-config.json')['mode'], 'incremental')

    def test_bad_local_library_reports_failure_and_remains_untouched(self):
        path = self.data / 'favorites.json'
        path.write_text('[] invalid json', 'utf-8')
        with self.assertRaises(ValueError):
            self.run_sync('incremental')
        self.assertEqual(path.read_text('utf-8'), '[] invalid json')
        self.assertEqual(read_json(self.data / 'account-sync.json')['state'], 'failed')

    def test_manager_restores_incremental_completion_message(self):
        registry = Registry(self.home)
        aid = 'a' * 32
        registry.register(aid, {'uid': '101', 'sec_uid': 'sec_101', 'nickname': 'synthetic'})
        atomic_json(registry.base(aid) / 'douyin_data/account-sync.json',
                    {'state': 'complete', 'message': '增量同步完成：只添加新内容'})
        atomic_json(self.home / '.bridge-account-task.json',
                    {'kind': 'sync', 'account': aid, 'state': 'running', 'mode': 'incremental'})
        manager = Manager(registry)
        self.assertIn('增量', manager.task['message'])
        self.assertNotIn('均已翻到接口末页', manager.task['message'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
