"""Temporary-fixture tests for hygiene, runner tiers/budgets, and JS cleanup only."""
import contextlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import check_bridge_js as jscheck
import run_tests as runner
from tools import project_hygiene as hygiene


class HygieneTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='bridge-hygiene-test-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def put(self, name, content='fixture'):
        p = self.root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding='utf-8')
        return p

    def rows(self, report):
        return {r['name']: r for r in report['candidates']}

    def test_dry_run_default_never_mutates(self):
        name = '_' + 'g.txt'
        source = self.put(name)
        before = source.read_bytes(), source.stat().st_mtime_ns
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(0, hygiene.main(['--root', str(self.root)]))
        self.assertEqual(before, (source.read_bytes(), source.stat().st_mtime_ns))
        self.assertFalse((self.root / 'archive').exists())

    def test_apply_moves_only_allowlist_preserves_bytes_and_is_idempotent(self):
        candidate = '_' + 'tokens_fixture.css'
        source = self.put(candidate, 'body {color: red}')
        data = source.read_bytes()
        preserved = ['_' + p for p in ['repro_case.py', 'probe_case.py', 'verify_case.py', 'helper.py']]
        preserved += ['test_keep.py', 'douyin_data/source.json', 'douyin_data/covers/cover.jpg',
                      'history/backups/data.bak']
        for name in preserved:
            self.put(name)
        result = hygiene.execute(self.root, apply=True)
        self.assertEqual([candidate], result['moved'])
        self.assertEqual(1, result['root_file_reduction'])
        self.assertEqual(data, (self.root / hygiene.ARCHIVE / candidate).read_bytes())
        self.assertTrue(all((self.root / name).exists() for name in preserved))
        self.assertEqual([], hygiene.execute(self.root, apply=True)['moved'])

    def test_references_in_imports_launchers_docs_and_other_candidates_block(self):
        for i, ext in enumerate(['py', 'ps1', 'cmd', 'vbs', 'md', 'cs']):
            name = '_' + 'check_fixture%d.py' % i
            self.put(name, 'print(1)')
            self.put('references/ref.' + ext, 'import ' + Path(name).stem)
        first, second = '_' + 'g.txt', '_' + 'h.txt'
        self.put(first, second)
        self.put(second)
        rows = self.rows(hygiene.inspect(self.root))
        self.assertTrue(all(not r['eligible'] for n, r in rows.items() if n != first))
        self.assertIn('referenced', rows[second]['reasons'])

    def test_unreadable_source_blocks_all_moves(self):
        self.put('_' + 'g.txt')
        (self.root / 'launcher.ps1').write_bytes(b'\xff\x80bad')
        report = hygiene.execute(self.root, apply=True)
        self.assertTrue(report['scan_errors'])
        self.assertEqual([], report['moved'])

    def test_utf16_launcher_reference_is_seen(self):
        name = '_' + 'g.txt'
        self.put(name)
        (self.root / 'launch.ps1').write_text(name, encoding='utf-16')
        self.assertFalse(self.rows(hygiene.inspect(self.root))[name]['eligible'])

    def test_collision_and_relocation_sensitive_script_stay(self):
        name = '_' + 'g.txt'
        self.put(name)
        self.put(str(hygiene.ARCHIVE / name), 'old evidence')
        script = '_' + 'shot_fixture.py'
        self.put(script, 'from pathlib import Path\nROOT = Path(__file__).parent')
        rows = self.rows(hygiene.inspect(self.root))
        self.assertIn('archive target exists', rows[name]['reasons'])
        self.assertIn('relocation-sensitive paths', rows[script]['reasons'])
        self.assertEqual([], hygiene.execute(self.root, apply=True)['moved'])

    def test_project_import_blocks_move(self):
        self.put('bridge_fixture.py', 'VALUE = 1')
        candidate = '_' + 'analyze_fixture.py'
        self.put(candidate, 'from bridge_fixture import VALUE')
        self.assertIn('project imports', self.rows(hygiene.inspect(self.root))[candidate]['reasons'])

    def test_non_python_stem_is_not_an_import_reference(self):
        candidate = '_' + 'g.txt'
        self.put(candidate)
        self.put('unrelated.py', '_g = 42')
        self.assertTrue(self.rows(hygiene.inspect(self.root))[candidate]['eligible'])

    def test_safe_python_moves_and_import_reference_is_retained(self):
        safe = '_' + 'check_fixture.py'
        self.put(safe, 'print(42)')
        report = hygiene.execute(self.root, apply=True)
        self.assertEqual([safe], report['moved'])
        archived = self.root / hygiene.ARCHIVE / safe
        result = subprocess.run([sys.executable, '-B', str(archived)], capture_output=True, text=True, timeout=5)
        self.assertEqual(0, result.returncode)
        self.assertEqual('42', result.stdout.strip())

    def test_reference_scan_drift_aborts(self):
        report = hygiene.inspect(self.root)
        changed = dict(report, root_files_before=99)
        with patch.object(hygiene, 'inspect', side_effect=[report, changed]):
            with self.assertRaisesRegex(RuntimeError, 'changed'):
                hygiene.execute(self.root, apply=True)


class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='bridge-runner-test-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        for name, value in [('HERE', self.root), ('RUNS', self.root / '_runs'), ('PY', sys.executable)]:
            self.stack.enter_context(patch.object(runner, name, value))
        self.output = self.stack.enter_context(contextlib.redirect_stdout(io.StringIO()))

    def test_tiers_partition_existing_registry_and_default_is_compatible(self):
        default = runner.select_tests()
        self.assertEqual(runner.TESTS + runner.OPTIONAL_TESTS, default)
        quick, slow = runner.select_tests('quick'), runner.select_tests('slow')
        self.assertFalse(set(quick) & set(slow))
        self.assertEqual(set(default), set(quick + slow))
        self.assertEqual(runner.DESKTOP_TESTS, runner.select_tests('desktop'))
        self.assertEqual(default + runner.DESKTOP_TESTS, runner.select_tests('all'))
        self.assertEqual(default + runner.DESKTOP_TESTS, runner.select_tests(desktop=True))

    def test_only_desktop_legacy_and_offline_filters(self):
        target = 'desktop/test_caption.py'
        self.assertEqual([target], [t[0] for t in runner.select_tests(desktop=True, only='./desktop\\test_caption.py')])
        with self.assertRaises(ValueError):
            runner.select_tests(only=target)
        self.assertEqual([], [t for t in runner.select_tests(with_legacy=True, offline=True) if t[1]])
        self.assertTrue(any(t[0] == runner.LEGACY[0] for t in runner.select_tests(with_legacy=True)))

    def test_list_has_no_launch_or_writes_even_with_baseline_options(self):
        with patch.object(runner, 'run_one', side_effect=AssertionError('launched')), patch.object(
                runner, 'ensure_resolver', side_effect=AssertionError('resolver started')):
            self.assertEqual(0, runner.main(['--tier', 'all', '--list', '--baseline', str(self.root / 'absent')]))
        self.assertEqual([], list(self.root.iterdir()))

    def test_optional_missing_skips_without_launch_but_required_missing_fails(self):
        optional = runner.OPTIONAL_TESTS[0][0]
        self.assertEqual(0, runner.main(['--only', optional]))
        report = json.loads((self.root / 'test_report.json').read_text(encoding='utf-8'))
        self.assertEqual([optional], report['optional_skipped'])
        self.assertTrue(report['rows'][0]['skipped'])
        self.assertEqual(1, runner.main(['--only', 'check_bridge_js.py']))

    def test_real_fixture_execution_and_baseline_save(self):
        name = runner.OPTIONAL_TESTS[0][0]
        (self.root / name).write_text('print("fixture executed")', encoding='utf-8')
        baseline = self.root / 'baseline.json'
        self.assertEqual(0, runner.main(['--only', name, '--save-baseline', str(baseline)]))
        report = json.loads(baseline.read_text(encoding='utf-8'))
        self.assertTrue(report['rows'][0]['ok'])
        self.assertIn('fixture executed', (self.root / '_runs' / (name + '.out')).read_text())
        self.assertEqual(0, runner.main(['--only', name, '--baseline', str(baseline)]))

    def test_failed_or_incomplete_run_does_not_replace_baseline(self):
        baseline = self.root / 'baseline.json'
        baseline.write_text('keep previous')
        self.assertEqual(0, runner.main(['--only', runner.OPTIONAL_TESTS[0][0], '--save-baseline', str(baseline)]))
        self.assertEqual('keep previous', baseline.read_text())

    def test_budget_exhaustion_skips_remaining_and_fails(self):
        name = runner.OPTIONAL_TESTS[0][0]
        (self.root / name).write_text('print(1)')
        with patch.object(runner.time, 'monotonic', side_effect=[0, 2, 2]), patch.object(runner, 'run_one') as run:
            self.assertEqual(1, runner.main(['--only', name, '--suite-budget', '1']))
            run.assert_not_called()
        report = json.loads((self.root / 'test_report.json').read_text(encoding='utf-8'))
        self.assertEqual('suite-budget', report['rows'][0]['code'])

    def test_remaining_budget_caps_child_timeout(self):
        name = runner.OPTIONAL_TESTS[0][0]
        (self.root / name).write_text('print(1)')
        with patch.object(runner.time, 'monotonic', side_effect=[0, 2, 3]), patch.object(
                runner, 'run_one', return_value=dict(name=name, ok=True, code=0, secs=1, reason='')) as run:
            self.assertEqual(0, runner.main(['--only', name, '--suite-budget', '5']))
        self.assertEqual(3, run.call_args.args[1])

    def test_resolver_wait_is_bounded_by_suite_cap(self):
        with patch.object(runner, 'ensure_resolver', return_value=(False, False)) as ensure:
            self.assertEqual(1, runner.main(['--only', 'check_bridge_render.py', '--suite-budget', '0.1']))
        ensure.assert_called_once_with(0.1)

    def test_invalid_baseline_and_report_collision_rejected_before_launch(self):
        baseline = self.root / 'baseline.json'
        baseline.write_text(json.dumps({'rows': [{'name': [], 'secs': 1}]}))
        with patch.object(runner, 'run_one') as run, contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as error:
                runner.main(['--only', 'check_bridge_js.py', '--baseline', str(baseline)])
            self.assertEqual(2, error.exception.code)
            with self.assertRaises(SystemExit):
                runner.main(['--baseline', str(baseline), '--report', str(baseline)])
            run.assert_not_called()

    def test_timeouts_and_child_failure_are_real(self):
        (self.root / 'sleep.py').write_text('import time; time.sleep(2)')
        self.assertEqual('timeout', runner.run_one('sleep.py', 0.1)['code'])
        (self.root / 'bad.py').write_text('raise RuntimeError("fixture failure")')
        self.assertFalse(runner.run_one('bad.py', 5)['ok'])

    def test_baseline_regression_warns_without_changing_test_result(self):
        rows = [dict(name='fixture', ok=True, secs=4)]
        warnings = runner.budget_warnings(rows, {'rows': [dict(name='fixture', ok=True, secs=1)]}, 4, 10)
        self.assertEqual(1, len(warnings))
        self.assertTrue(rows[0]['ok'])


class JsCleanupTests(unittest.TestCase):
    def test_own_intermediate_removed_on_success_failure_and_exception(self):
        with tempfile.TemporaryDirectory(prefix='bridge-js-test-') as home:
            root = Path(home)
            html = root / 'fixture.html'
            html.write_text('<script>const value = 1;</script>')
            runs = root / '_runs'
            runs.mkdir()
            sentinel = runs / 'other-invocation.js'
            sentinel.write_text('preserve')
            for result in [subprocess.CompletedProcess([], 0, '', ''),
                           subprocess.CompletedProcess([], 1, '', 'syntax error'), OSError('node missing')]:
                def check(command, **kwargs):
                    intermediate = Path(command[-1])
                    self.assertTrue(intermediate.is_file())
                    self.assertEqual(runs, intermediate.parent.parent)
                    if isinstance(result, Exception):
                        raise result
                    return result
                with patch.object(jscheck, 'HTML', html), patch.object(jscheck, 'RUNS', runs), patch.object(
                        jscheck.subprocess, 'run', side_effect=check), contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(0 if getattr(result, 'returncode', 1) == 0 else 2, jscheck.main())
                self.assertEqual([sentinel], list(runs.iterdir()))


if __name__ == '__main__':
    unittest.main(verbosity=2)
