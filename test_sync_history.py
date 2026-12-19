"""Synthetic tests for sync history archiving. Never touches real user data."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import sync_history as hist


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False), encoding='utf-8')


def snapshot(root):
    root = Path(root)
    return {p.relative_to(root).as_posix(): p.read_bytes()
            for p in root.rglob('*') if p.is_file()}


class SyncHistoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='LocalBox-history-')
        self.addCleanup(self.tmp.cleanup)
        self.data = Path(self.tmp.name) / 'douyin_data'
        self.data.mkdir(parents=True)

    # ------------------------------------------------------------ fixtures

    def like_run(self, name, *, pages=2, complete=True, marker=False):
        root = self.data / 'like_http_runs' / name
        root.mkdir(parents=True, exist_ok=True)
        for no in range(1, pages + 1):
            last = no == pages
            payload = {
                'status_code': 0,
                'aweme_list': [{'aweme_id': '%s-%d' % (name, no),
                                'desc': 'synthetic ' * (no + 1)}],
                'max_cursor': str(1000 - no),
                'has_more': 0 if (last and complete) else 1,
            }
            write_json(root / ('s%04d_aweme_v1_web_aweme_favorite_%d.json' % (no, no)), payload)
        if marker:
            write_json(root / '.run-complete.json', {'complete': True, 'mode': 'incremental'})
        return root

    def account_run(self, name, *, favorites_complete=True, likes_complete=True,
                    favorites_pages=2, likes_pages=2, marker=False, legacy_replay=False):
        root = self.data / 'account-sync-runs' / name
        root.mkdir(parents=True, exist_ok=True)
        for kind, pages, complete in (
                ('favorites', favorites_pages, favorites_complete),
                ('likes', likes_pages, likes_complete)):
            for no in range(1, pages + 1):
                write_json(root / kind / ('%06d.json' % no), {
                    'status_code': 0,
                    'aweme_list': [{'aweme_id': '%s-%s-%d' % (name, kind, no)}],
                    'cursor' if kind == 'favorites' else 'max_cursor': str(no),
                    'has_more': int(no < pages or not complete),
                })
            pos = {'cursor': str(pages), 'pages': pages, 'count': pages,
                   'complete': complete, 'visited': [str(i) for i in range(pages)]}
            if not legacy_replay:
                pos['seen_new_ids'] = []
                pos['no_new_pages'] = 2 if complete else 1
            write_json(root / (kind + '-position.json'), pos)
        write_json(root / 'scan-config.json', {'mode': 'incremental'})
        if marker:
            write_json(root / '.run-complete.json', {'complete': True, 'mode': 'incremental'})
        return root

    def archive_path(self, category, name):
        return self.data / 'run-archives' / category / (name + '.tar.gz')

    # ------------------------------------------------------------ archive / restore bytes

    def test_archive_verify_and_restore_are_byte_identical(self):
        source = self.data / 'like_http_runs' / '20260101_000000'
        source.mkdir(parents=True)
        (source / 'nested').mkdir()
        (source / 's0001_x.json').write_bytes(b'{"a":1}\r\n')
        (source / 'nested' / 'binary.dat').write_bytes(bytes(range(256)) * 10)
        (source / 'empty.txt').write_bytes(b'')
        (source / 'empty-dir').mkdir()
        before = snapshot(source)
        archive = self.data / 'run-archives' / 'like_http_runs' / '20260101_000000.tar.gz'
        archive.parent.mkdir(parents=True)
        hist.build_archive(source, archive)
        manifest = hist.verify_archive(archive, source)
        self.assertEqual(set(manifest['files']), set(before))
        restored = hist.restore_archive(archive, Path(self.tmp.name) / 'restored')
        self.assertEqual(snapshot(restored), before)
        self.assertTrue((restored / 'empty-dir').is_dir())
        # Deterministic output: same bytes yield the same archive bytes.
        archive2 = archive.with_name('copy.tar.gz')
        hist.build_archive(source, archive2)
        self.assertEqual(archive.read_bytes(), archive2.read_bytes())

    # ------------------------------------------------------------ retention + incomplete

    def test_like_keep_recent_three_and_archive_only_completed(self):
        protected = self.like_run('20251231_000000', complete=True)
        write_json(self.data / 'like_http_checkpoint.json',
                   {'run_dir': str(protected), 'pages': 2, 'next_cursor': '5'})
        old_ok = self.like_run('20260101_000000', complete=True)
        old_incomplete = self.like_run('20260102_000000', complete=False)
        old_inc = self.like_run('20260103_000000', complete=False)  # legacy inc w/o marker
        old_inc.rename(old_inc.parent / 'inc_20260103_000000')
        old_inc = old_inc.parent / 'inc_20260103_000000'
        recent = [self.like_run('2026010%d_000000' % d, complete=True) for d in (4, 5, 6)]
        old_ok_before = snapshot(old_ok)
        preview = hist.preview(self.data)
        by_name = {row['name']: row for row in preview['runs']}
        self.assertEqual(by_name['20251231_000000']['status'], 'keep_protected')
        self.assertEqual(by_name['20260101_000000']['status'], 'archive')
        self.assertEqual(by_name['20260102_000000']['status'], 'keep_incomplete')
        self.assertEqual(by_name['inc_20260103_000000']['status'], 'keep_incomplete')
        for root in recent:
            self.assertEqual(by_name[root.name]['status'], 'keep_recent')
        self.assertGreater(preview['eligible_bytes'], 0)
        self.assertGreater(preview['estimated_savings_bytes'], 0)

        report = hist.apply(self.data)
        self.assertTrue(report['ok'], report)
        self.assertEqual([r['name'] for r in report['archived']], ['20260101_000000'])
        self.assertFalse(old_ok.exists())
        self.assertTrue(old_incomplete.exists())
        self.assertTrue(old_inc.exists())
        self.assertTrue(protected.exists())
        archive = self.archive_path('like_http_runs', '20260101_000000')
        self.assertTrue(archive.is_file())
        restored = hist.restore_archive(archive, Path(self.tmp.name) / 'restored-like')
        self.assertEqual(snapshot(restored), old_ok_before)
        # Idempotent second run does not touch anything or rewrite the archive.
        archive_bytes = archive.read_bytes()
        kept = snapshot(self.data / 'like_http_runs')
        again = hist.apply(self.data)
        self.assertTrue(again['ok'])
        self.assertEqual(again['archived'], [])
        self.assertEqual(archive.read_bytes(), archive_bytes)
        self.assertEqual(snapshot(self.data / 'like_http_runs'), kept)

    def test_marker_only_archives_marked_incremental_and_rejects_bad_marker(self):
        for d in (1, 2, 3):
            self.like_run('2026010%d_000000' % d, complete=True)
        marked = self.like_run('inc_20251201_000000', complete=False, marker=True)
        bad = self.like_run('inc_20251202_000000', complete=False, marker=True)
        write_json(bad / '.run-complete.json', {'complete': False})
        report = hist.preview(self.data)
        by_name = {r['name']: r for r in report['runs']}
        self.assertEqual(by_name['inc_20251201_000000']['status'], 'archive')
        self.assertEqual(by_name['inc_20251202_000000']['status'], 'keep_incomplete')
        self.assertTrue(marked.exists())

    def test_account_keep_recent_and_protect_incomplete_failed_resume_and_legacy(self):
        # Newest 3 completed runs stay uncompressed.
        recent = [self.account_run(str(n), marker=True) for n in (102, 103, 104)]
        old_complete = self.account_run('100')
        old_complete2 = self.account_run('101')
        incomplete = self.account_run('90', likes_complete=False, legacy_replay=True)
        failed_no_evidence = self.data / 'account-sync-runs' / '91'
        write_json(failed_no_evidence / 'scan-config.json', {'mode': 'incremental'})
        current_failed = self.account_run('92', favorites_complete=True, likes_complete=True)
        write_json(self.data / 'account-sync.json',
                   {'state': 'failed', 'run': '92', 'mode': 'incremental'})
        # Completed positions but a missing page file must not archive (legacy replay needs it).
        missing_page = self.account_run('93')
        (missing_page / 'likes' / '000002.json').unlink()

        preview = hist.preview(self.data)
        by_name = {r['name']: r for r in preview['runs']}
        self.assertEqual(by_name['100']['status'], 'archive')
        self.assertEqual(by_name['101']['status'], 'archive')
        self.assertEqual(by_name['90']['status'], 'keep_incomplete')
        self.assertEqual(by_name['91']['status'], 'keep_incomplete')
        self.assertEqual(by_name['92']['status'], 'keep_protected')
        self.assertEqual(by_name['93']['status'], 'keep_incomplete')
        for root in recent:
            self.assertEqual(by_name[root.name]['status'], 'keep_recent')

        old_before = snapshot(old_complete)
        report = hist.apply(self.data)
        self.assertTrue(report['ok'], report)
        self.assertEqual(sorted(r['name'] for r in report['archived']), ['100', '101'])
        self.assertFalse(old_complete.exists())
        self.assertFalse(old_complete2.exists())
        for kept in (incomplete, failed_no_evidence, current_failed, missing_page, *recent):
            self.assertTrue(kept.exists(), kept)
        restored = hist.restore_archive(
            self.archive_path('account-sync-runs', '100'),
            Path(self.tmp.name) / 'restored-account')
        self.assertEqual(snapshot(restored), old_before)
        # Current state now complete on a newer run: old failed run is still protected only
        # while it is referenced; new runs with complete positions can be archived later.
        write_json(self.data / 'account-sync.json', {'state': 'complete', 'run': '104'})
        report2 = hist.preview(self.data)
        by_name2 = {r['name']: r for r in report2['runs']}
        self.assertEqual(by_name2['92']['status'], 'archive')
        self.assertEqual(by_name2['93']['status'], 'keep_incomplete')

    # ------------------------------------------------------------ failure / retry / interruption

    def test_verification_failure_is_lossless_and_retryable(self):
        for d in (1, 2, 3):
            self.like_run('2026020%d_000000' % d, complete=True)
        old = self.like_run('20260101_000000', complete=True)
        before = snapshot(old)
        real_verify = hist.verify_archive

        def fail_once(archive, source_dir=None, **kwargs):
            if source_dir is not None:
                raise hist.ArchiveError('synthetic verify failure')
            return real_verify(archive, source_dir, **kwargs)

        with patch.object(hist, 'verify_archive', side_effect=fail_once):
            failed = hist.apply(self.data)
        self.assertFalse(failed['ok'])
        self.assertEqual(failed['archived'], [])
        self.assertTrue(old.exists())
        self.assertEqual(snapshot(old), before)
        self.assertFalse(self.archive_path('like_http_runs', '20260101_000000').exists())
        leftovers = list((self.data / 'run-archives' / 'like_http_runs').glob('*.tmp'))
        self.assertEqual(leftovers, [])

        retried = hist.apply(self.data)
        self.assertTrue(retried['ok'], retried)
        self.assertEqual([r['name'] for r in retried['archived']], ['20260101_000000'])
        self.assertFalse(old.exists())
        hist.verify_archive(self.archive_path('like_http_runs', '20260101_000000'))

    def test_corrupt_or_mismatched_archive_is_rebuilt_from_intact_source(self):
        for d in (2, 3, 4):
            self.like_run('2026030%d_000000' % d, complete=True)
        old = self.like_run('20260301_000000', complete=True)
        before = snapshot(old)
        archive = self.archive_path('like_http_runs', '20260301_000000')
        archive.parent.mkdir(parents=True)
        archive.write_bytes(b'not a gzip archive')
        report = hist.apply(self.data)
        self.assertTrue(report['ok'], report)
        self.assertEqual(report['archived'][0]['action'], 'archived_and_recycled_source')
        self.assertFalse(old.exists())
        restored = hist.restore_archive(archive, Path(self.tmp.name) / 'rebuilt')
        self.assertEqual(snapshot(restored), before)

    def test_existing_valid_archive_is_verified_before_recycling_source(self):
        for d in (2, 3, 4):
            self.like_run('2026040%d_000000' % d, complete=True)
        old = self.like_run('20260401_000000', complete=True)
        archive = self.archive_path('like_http_runs', '20260401_000000')
        archive.parent.mkdir(parents=True)
        hist.build_archive(old, archive)
        archive_bytes = archive.read_bytes()
        report = hist.apply(self.data)
        self.assertTrue(report['ok'], report)
        self.assertEqual(report['archived'][0]['action'],
                         'verified_existing_archive_recycled_source')
        self.assertFalse(old.exists())
        self.assertEqual(archive.read_bytes(), archive_bytes)

    def test_stale_temp_and_verified_recycling_are_cleaned_safely(self):
        for d in (1, 2, 3):
            self.like_run('2026050%d_000000' % d, complete=True)
        old = self.like_run('20260501_000000', complete=True)
        archive = self.archive_path('like_http_runs', '20260501_000000')
        archive.parent.mkdir(parents=True)
        hist.build_archive(old, archive)
        trash = old.parent / ('.recycling-' + old.name + '-deadbeef')
        old.rename(trash)
        stale_temp = archive.parent / '.stale.tar.gz.123.tmp'
        stale_temp.write_bytes(b'partial')
        report = hist.apply(self.data)
        self.assertTrue(report['ok'], report)
        self.assertFalse(trash.exists())
        self.assertFalse(stale_temp.exists())
        self.assertTrue(archive.is_file())
        hist.verify_archive(archive)

    def test_recycle_failure_keeps_data_in_trash_and_archive_until_retry(self):
        for d in (2, 3, 4):
            self.like_run('2026060%d_000000' % d, complete=True)
        old = self.like_run('20260601_000000', complete=True)
        before = snapshot(old)
        with patch.object(hist.shutil, 'rmtree', side_effect=OSError('synthetic lock')):
            report = hist.apply(self.data)
        self.assertFalse(report['ok'])
        # Source left original path into .recycling-* but data still exists there.
        self.assertFalse(old.exists())
        trash = [p for p in old.parent.iterdir() if p.name.startswith('.recycling-')]
        self.assertEqual(len(trash), 1)
        self.assertEqual(snapshot(trash[0]), before)
        archive = self.archive_path('like_http_runs', '20260601_000000')
        hist.verify_archive(archive, trash[0], expected_root='20260601_000000')
        # Retry verifies the recycling copy against archive, then cleans it.
        retry = hist.apply(self.data)
        self.assertTrue(retry['ok'], retry)
        self.assertEqual([p for p in old.parent.iterdir() if p.name.startswith('.recycling-')], [])

    # ------------------------------------------------------------ concurrency

    def test_lock_busy_preserves_data_and_other_process_is_safe(self):
        for d in (2, 3, 4):
            self.like_run('2026070%d_000000' % d, complete=True)
        old = self.like_run('20260701_000000', complete=True)
        with hist.archive_lock(self.data, timeout=0):
            busy = hist.apply(self.data, lock_timeout=0)
        self.assertTrue(busy['busy'])
        self.assertTrue(old.exists())
        # Actual two-process race: both fully consume/verify archives, no corruption.
        code = ('import json,sys; from sync_history import apply; '
                'print(json.dumps(apply(sys.argv[1], lock_timeout=0)))')
        procs = [subprocess.Popen([sys.executable, '-c', code, str(self.data)],
                                  cwd=Path(__file__).resolve().parent,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                 for _ in range(2)]
        outputs = []
        for proc in procs:
            out, err = proc.communicate(timeout=60)
            self.assertEqual(proc.returncode, 0, err)
            outputs.append(json.loads(out))
        self.assertFalse(old.exists())
        archive = self.archive_path('like_http_runs', '20260701_000000')
        hist.verify_archive(archive)
        self.assertEqual(list((self.data / 'run-archives' / 'like_http_runs').glob('*.tmp')), [])
        self.assertEqual(list(old.parent.glob('.recycling-*')), [])

    # ------------------------------------------------------------ sync entry triggers

    def test_like_http_marker_and_auto_trigger_helpers(self):
        import douyin_like_http as like
        root = self.data / 'like_http_runs' / '20260801_000000'
        root.mkdir(parents=True)
        like._write_completion_marker(root, 'full', 12)
        self.assertEqual(json.loads((root / '.run-complete.json').read_text('utf-8'))['complete'], True)
        for d in (1, 2, 3):
            self.like_run('2026080%d_000000' % d, complete=True)
        old = self.like_run('20260701_000000', complete=True)
        with patch.object(like, 'DATA', self.data):
            like._auto_manage_history()
        self.assertFalse(old.exists())
        self.assertTrue(self.archive_path('like_http_runs', '20260701_000000').is_file())


if __name__ == '__main__':
    unittest.main(verbosity=2)
