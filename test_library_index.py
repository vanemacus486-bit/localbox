"""Synthetic offline tests and opt-in measured index benchmarks."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import platform
import sqlite3
import statistics
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from bridge_library import LibraryError, LibraryIndex, export_rows


def fixture(base, rows, likes=None):
    data = Path(base) / 'douyin_data'
    data.mkdir(parents=True, exist_ok=True)
    (data / 'favorites.json').write_text(json.dumps(rows, ensure_ascii=False), 'utf-8')
    if likes is not None:
        (data / 'likes.json').write_text(json.dumps(likes, ensure_ascii=False), 'utf-8')
    return data


class IndexTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='bridge-library-index-')
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.rows = [dict(aweme_id='1', desc='春日 Shanghai STRASSE', author='小王', duration_ms=59999,
                          collect_window='2026-11-01', seq=0),
                     dict(aweme_id='2', desc='春日 café Straße', author='Alice', duration_ms=60000,
                          collect_window='2026-11-01', seq=1),
                     dict(aweme_id='3', desc='上海 春日', author='Bob', duration_ms=300000),
                     dict(aweme_id='4', desc='上海', author='Alice', duration_ms=900000),
                     dict(aweme_id='5', desc='无时长', author='图集', duration_ms=1000, aweme_type=68)]
        self.data = fixture(self.base, self.rows, [self.rows[0]])

    def test_fts_and_fallback_have_identical_literal_and_semantics(self):
        queries = ['春', '春日', '春日 小王', 'alice 春日', '上海', 'STRASSE', '" OR 1=1 --', 'café', '春日 absent', '---', '100%', '春日 上海', '春日园', 'i̇x', 'straße', '上海\"']
        expected = None
        for enabled in (False, True):
            idx = LibraryIndex(self.base, use_fts=enabled)
            results = [[r['id'] for r in idx.search(q=q)['items']] for q in queries]
            if expected is None:
                expected = results
            else:
                self.assertEqual(results, expected)
        self.assertEqual(expected[2], ['1'])
        self.assertEqual(expected[3], ['2'])
        self.assertEqual(expected[5], ['1', '2'])

    def test_duration_exact_boundaries_and_unknown_nonvideo(self):
        idx = LibraryIndex(self.base)
        for duration, ids in [('short', ['1']), ('medium', ['2']), ('long', ['3']),
                              ('longest', ['4']), ('unknown', ['5'])]:
            self.assertEqual([r['id'] for r in idx.search(duration=duration)['items']], ids)

    def test_author_batch_dedupe_and_pagination(self):
        idx = LibraryIndex(self.base)
        result = idx.search(author='alice', duration='medium', batch='2026Q4')
        self.assertEqual(result['total'], 1)
        self.assertEqual(idx.search(limit=1, offset=1)['items'][0]['id'], '2')
        self.assertEqual(idx.search(ids=['1'])['items'][0]['sources'], ['fav', 'like'])
        self.assertEqual(idx.search()['total'], 5)

    def test_cache_reuse_and_source_invalidation(self):
        idx = LibraryIndex(self.base)
        idx.ensure()
        with patch('bridge_library._normalize', side_effect=AssertionError('must not rebuild')):
            self.assertEqual(idx.search()['total'], 5)
        fixture(self.base, self.rows + [dict(aweme_id='9', desc='new')])
        self.assertEqual(idx.search(q='new')['total'], 1)

    def test_damaged_source_never_replaces_previous_index(self):
        idx = LibraryIndex(self.base)
        idx.ensure()
        before = idx.path.read_bytes()
        (self.data / 'favorites.json').write_text('{broken', 'utf-8')
        with self.assertRaises(LibraryError):
            idx.ensure()
        self.assertEqual(idx.path.read_bytes(), before)

    def test_unavailable_fts_automatically_uses_scan(self):
        original_connect = sqlite3.connect
        class NoFTS(sqlite3.Connection):
            def execute(self, sql, *args, **kwargs):
                if sql.startswith('CREATE VIRTUAL TABLE'):
                    raise sqlite3.OperationalError('no such tokenizer: trigram')
                return super().execute(sql, *args, **kwargs)
        with patch('bridge_library.sqlite3.connect', side_effect=lambda *a, **kw: original_connect(*a, **kw, factory=NoFTS)):
            result = LibraryIndex(self.base).search(q='春日 小王')
        self.assertEqual(result['total'], 1)
        self.assertTrue(result['backend'].startswith('scan'))

    def test_failed_build_transaction_preserves_published_index(self):
        idx = LibraryIndex(self.base)
        idx.ensure()
        original_connect = sqlite3.connect
        class FailInsert(sqlite3.Connection):
            def executemany(self, sql, *args, **kwargs):
                if sql.startswith('INSERT INTO items'):
                    raise sqlite3.OperationalError('synthetic insert failure')
                return super().executemany(sql, *args, **kwargs)
        with patch('bridge_library.sqlite3.connect', side_effect=lambda *a, **kw: original_connect(*a, **kw, factory=FailInsert)):
            with self.assertRaises(sqlite3.OperationalError):
                idx.ensure(force=True)
        self.assertEqual(idx.search()['total'], 5)

    def test_batch_cap_and_maximum_four_parts(self):
        fixture(self.base, [dict(aweme_id=str(i), collect_window='2026-11-01', seq=i) for i in range(321)])
        result = LibraryIndex(self.base).search(batch='2026Q4 · 1/4', limit=1000)
        self.assertEqual(result['total'], 81)
        self.assertEqual(LibraryIndex(self.base).search(batch='2026Q4 · 4/4')['total'], 80)

    def test_threaded_rebuild_and_search(self):
        def run(_):
            return LibraryIndex(self.base).search(q='春日')['total']
        with ThreadPoolExecutor(max_workers=6) as pool:
            self.assertEqual(list(pool.map(run, range(18))), [3] * 18)

    def test_exports_escape_untrusted_metadata(self):
        row = {'account': 'legacy', 'account_name': '=cmd', 'id': '1',
               'author': ' \t=1+2', 'desc': '<script>alert(1)</script>|[x](javascript:alert(1))\nnew',
               'sources': ['fav'], 'url': 'javascript:alert(2)'}
        csv, _ = export_rows([row], 'csv')
        self.assertIn("'=cmd", csv)
        self.assertIn("' \t=1+2", csv)
        html, _ = export_rows([row], 'html')
        self.assertNotIn('<script>', html)
        self.assertNotIn('href=', html)
        self.assertIn('&lt;script&gt;', html)
        md, _ = export_rows([row], 'markdown')
        self.assertNotIn('<script>', md)
        self.assertIn('\\|', md)
        self.assertIn('\\[x\\]', md)


def benchmark(output, sizes=(54000, 100000)):
    """Independent synthetic build/search timer; no application startup or user data."""
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    report = {'python': sys.version, 'sqlite': sqlite3.sqlite_version, 'platform': platform.platform(),
              'argv': sys.argv, 'scope': 'synthetic index build and warm search, not application startup',
              'source_sha256': {p: hashlib.sha256(Path(p).read_bytes()).hexdigest()
                                for p in ('bridge_library.py', 'bridge_library_api.py', 'test_library_index.py')},
              'measurements': []}
    for size in sizes:
        with tempfile.TemporaryDirectory(prefix='synthetic-', dir=output) as temp:
            rows = [dict(aweme_id=str(1000000000000000000 + i), desc=f'春日 上海 needle {i % 97}',
                         author=f'作者{i % 311}', duration_ms=(i % 1000 + 1) * 1000,
                         collect_window='2026-11-01', seq=i) for i in range(size)]
            fixture(temp, rows)
            for enabled in (True, False):
                idx = LibraryIndex(temp, use_fts=enabled)
                started = time.perf_counter()
                backend = idx.ensure(force=True)
                build_ms = (time.perf_counter() - started) * 1000
                samples = {}
                for q in ('needle', '春日', '春日 作者1', 'needle absent'):
                    timings = []
                    for _ in range(7):
                        started = time.perf_counter()
                        result = idx.search(q=q, limit=50)
                        timings.append((time.perf_counter() - started) * 1000)
                    samples[q] = {'total': result['total'], 'median_ms': statistics.median(timings),
                                  'max_ms': max(timings), 'samples_ms': timings}
                report['measurements'].append({'rows': size, 'backend': backend, 'build_ms': build_ms,
                                               'database_bytes': idx.path.stat().st_size, 'search': samples})
    (output / 'benchmark.json').write_text(json.dumps(report, indent=2, ensure_ascii=False), 'utf-8')
    print(json.dumps(report, indent=2, ensure_ascii=False))


if __name__ == '__main__':
    if '--benchmark' in sys.argv:
        parser = argparse.ArgumentParser()
        parser.add_argument('--benchmark', default='_runs/library')
        benchmark(parser.parse_args().benchmark)
    else:
        unittest.main()
