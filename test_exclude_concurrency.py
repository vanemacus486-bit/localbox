"""Regression tests for the resolver's threaded exclusion ledger writes.

All writes use an isolated TemporaryDirectory; the user's ledger is untouched.
"""
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
import unittest
from unittest.mock import patch

import bridge_exclude as bx


class ExcludeConcurrencyTests(unittest.TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory(prefix="bridge-exclude-test-")
        self.addCleanup(self.directory.cleanup)
        self.ledger = Path(self.directory.name) / "exclude.json"
        override = patch.object(bx, "EXCLUDE", self.ledger)
        override.start()
        self.addCleanup(override.stop)

    def run_concurrently(self, operations):
        """Release 64 workers together to exercise overlapping HTTP-like writes."""
        barrier = Barrier(64)

        def perform(operation):
            barrier.wait(timeout=20)
            return operation()

        with ThreadPoolExecutor(max_workers=64) as pool:
            return list(pool.map(perform, operations))

    def assert_no_temporary_files(self):
        # The stable sidecar is part of cross-process locking, not a scratch
        # output. Deleting it would let different processes lock different files.
        self.assertEqual(sorted(p.name for p in self.ledger.parent.iterdir()),
                         ['.bridge-ledger.lock', self.ledger.name])

    def test_concurrent_adds_and_mixed_removes_preserve_all_categories(self):
        tabs = ("hot", "category_a", "category_b", "category_c")
        expected = {tab: set() for tab in tabs}
        additions = []
        for i in range(64):
            tab = tabs[i % len(tabs)]
            aid = "original-{}".format(i)
            expected[tab].add(aid)
            additions.append(lambda aid=aid, tab=tab: bx.add(aid, "author", "desc", tab))
        self.run_concurrently(additions)
        for tab in tabs:
            self.assertEqual(bx.ids(tab), expected[tab])
        self.assert_no_temporary_files()

        # Concurrent removals and additions exercise both read/modify/write paths.
        changes = []
        for i in range(32):
            old_tab = tabs[i % len(tabs)]
            old_id = "original-{}".format(i)
            expected[old_tab].remove(old_id)
            changes.append(lambda aid=old_id, tab=old_tab: bx.remove(aid, tab))
            new_tab = tabs[(i + 1) % len(tabs)]
            new_id = "replacement-{}".format(i)
            expected[new_tab].add(new_id)
            changes.append(lambda aid=new_id, tab=new_tab: bx.add(aid, tab=tab))
        self.run_concurrently(changes)
        stored = json.loads(self.ledger.read_text(encoding="utf-8"))
        self.assertEqual(set(stored), set(tabs))
        for tab in tabs:
            self.assertEqual(set(stored[tab]), expected[tab])
            self.assertEqual(bx.count(tab), len(expected[tab]))
        self.assert_no_temporary_files()

    def test_failed_replace_preserves_ledger_and_cleans_temporary_file(self):
        bx.add("retained")
        original = self.ledger.read_bytes()
        with patch.object(bx.os, "replace", side_effect=OSError("replace probe")):
            with self.assertRaisesRegex(OSError, "replace probe"):
                bx.add("not-committed")
        self.assertEqual(self.ledger.read_bytes(), original)
        self.assertEqual(bx.ids(), {"retained"})
        self.assert_no_temporary_files()
        # Check from another thread: the calling thread could reacquire an RLock.
        def lock_is_released():
            with bx.bridge_ledger.lock_for(self.ledger):
                return True

        with ThreadPoolExecutor(max_workers=1) as pool:
            self.assertTrue(pool.submit(lock_is_released).result(timeout=5))
            self.assertEqual(pool.submit(bx.add, "after-failure").result(timeout=5), 2)
        self.assert_no_temporary_files()


if __name__ == "__main__":
    unittest.main()
