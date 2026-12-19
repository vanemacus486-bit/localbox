"""Local Box regression cases with no real account or network access."""
import unittest
from bridge_personal import _collection
from bridge_play import ResolveError


class ReliabilityTests(unittest.TestCase):
    def test_prepend_sequence_survives_backup(self):
        rows = [{'aweme_id': '123', 'seq': -631, 'duration_ms': 30}]
        self.assertEqual(_collection(rows), rows)
        with self.assertRaises(ValueError):
            _collection([dict(rows[0], duration_ms=-631)])

    def test_ambiguous_failures_do_not_trigger_recycle(self):
        for reason in ('', None, 'status_review', 'unknown', 'status_friend_see', {}):
            self.assertEqual(ResolveError('gone', 'missing media', reason).kind, 'unavailable')
        for reason in ('status_self_see', 'private', 'aweme_private', 'status_delete', 'aweme_deleted', 'deleted'):
            self.assertEqual(ResolveError('gone', 'confirmed', reason).kind, 'gone')
            self.assertEqual(ResolveError('net', 'timeout', reason).kind, 'net')


if __name__ == '__main__':
    unittest.main()
