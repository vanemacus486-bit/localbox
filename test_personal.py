"""Exercise the real authenticated manager with synthetic data and ephemeral paths."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import shutil
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from bridge_account_server import Handler
from bridge_accounts import Registry, operation_lock
from bridge_local_http import BoundedHTTPServer
import bridge_personal as personal
from douyin_lib import load_categories, load_rows

A, B = 'a' * 32, 'b' * 32
TOKEN = 'test-capability'
DATA = {
    'clips': {'version': 2, 'folders': [{'id': 'one', 'name': '一条收藏夹', 'order': 0, 'createdAt': 0}],
              'items': [{'vid': '321', 'folderId': 'one', 'addedAt': 100}]},
    'history': [{'id': '321', 't': 86401}, {'id': '321', 't': 200}],
    'progress': {'321': {'position': 21, 'duration': 32.5}},
    'following': ['123'],
    'settings': {'theme': 'auto', 'columns': 4, 'settingsWide': None, 'sidebarCollapsed': 1,
                 'volume': {'v': .4, 'm': False}, 'rotation': {'321': 180}},
}


class PersonalTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name).resolve()
        self.registry = self.make_registry(self.home)
        self.base = self.registry.base(A)
        self.server = BoundedHTTPServer(('127.0.0.1', 0), Handler, token=TOKEN)
        self.server.manager = SimpleNamespace(registry=self.registry)
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    @staticmethod
    def make_registry(home, account=A):
        home.mkdir(parents=True, exist_ok=True)
        registry = Registry(home)
        registry.path.write_text(json.dumps({'version': 1, 'active': B, 'accounts': [
            {'id': account, 'identity': 'private-identity'}, {'id': B}]}), encoding='utf-8')
        return registry

    def request(self, route, payload, *, token=TOKEN, origin='null', method='POST'):
        headers = {'Content-Type': 'application/json', 'Origin': origin}
        if token is not None:
            headers['X-Bridge-Token'] = token
        req = Request(f'http://127.0.0.1:{self.server.server_port}/personal/{route}',
                      data=json.dumps(payload).encode() if method == 'POST' else None,
                      headers=headers, method=method)
        try:
            reply = urlopen(req, timeout=10)
        except HTTPError as exc:
            reply = exc
        with reply:
            return reply.code, json.load(reply)

    def call(self, route, account=A, **payload):
        return self.request(route, {'account': account, **payload})

    def put(self, name, data):
        path = self.base / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
        return path

    def seed_library(self):
        cover = 'https://p1.douyinpic.com/some.jpg?secret=private-cover#private-fragment'
        row = {'aweme_id': '321', 'seq': 0, 'desc': '合成条目', 'author_uid': '123',
               'duration_ms': 1000, 'collect_year': 2026, 'collect_confident': True,
               'cover': cover, 'cookie': 'private-cookie', 'url': 'https://bad.invalid/?token=private-url'}
        categories = {'categories': [{'id': 'custom', 'label': '示例', 'kw': ['标记'], 'min': 3}]}
        self.put('categories.json', categories)
        self.put('douyin_data/favorites.json', [row])
        self.put('douyin_data/likes.json', [{'aweme_id': '322', 'duration_ms': None}])
        self.put('douyin_data/exclude.json', {'custom': {'321': {'at': '2026-12-01', 'desc': '移出'}}})
        self.put('douyin_data/recycle.json', {'322': {'ts': 100, 'reason': 'gone'}})
        self.put('douyin_data/.private/resolver.token', 'private-token')
        self.put('douyin_data/fav_http_template.json', {'cookie': 'private-template'})
        self.put('.browser-profile/test.json', {'session': 'private-profile'})
        return categories

    def test_boundary_and_explicit_account(self):
        self.assertEqual(self.request('save', {'account': A, 'revision': 0, 'data': DATA}, token=None)[0], 401)
        self.assertEqual(self.request('load', {'account': A}, origin='https://other.invalid')[0], 403)
        self.assertEqual(self.request('load', {}, method='GET')[0], 405)
        self.assertEqual(self.request('load', {})[0], 400)
        self.assertEqual(self.call('load', '../elsewhere')[0], 400)
        self.assertEqual(self.call('load', 'c' * 32)[0], 404)
        self.assertEqual(self.call('load'), (200, {'ok': True, 'data': None, 'revision': 0}))
        self.assertFalse(self.base.exists())

    def test_unregistered_legacy_scope_is_available_only_in_empty_installation(self):
        self.assertEqual(self.call('load', 'legacy')[0], 404)
        self.registry.path.unlink()
        self.assertEqual(self.call('load', 'legacy'), (200, {'ok': True, 'data': None, 'revision': 0}))
        backup = self.call('backup', 'legacy')[1]['path']
        self.assertEqual(self.call('save', 'legacy', data=DATA, revision=0)[0], 200)
        self.assertEqual(self.call('restore', 'legacy', path=backup)[1]['revision'], 2)
        self.assertEqual(self.call('load', 'legacy')[1]['data'], {})

    def test_save_revisions_concurrent_and_persistent(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: self.call('save', data=DATA, revision=0), range(2)))
        self.assertIn((200, {'ok': True, 'revision': 1}), results)
        self.assertIn((409, {'ok': False, 'error': 'revision_conflict', 'revision': 1}), results)
        self.server.manager = SimpleNamespace(registry=Registry(self.home))
        self.assertEqual(self.call('load'), (200, {'ok': True, 'data': DATA, 'revision': 1}))
        self.assertEqual(self.call('load', B), (200, {'ok': True, 'data': None, 'revision': 0}))

    def test_invalid_payload_and_route_specific_size_limit(self):
        for data in ({'settings': {'cookie': 'private-cookie'}}, {'history': [{'id': 'x', 't': float('nan')}]},
                     {'progress': {'321': {'position': 10, 'duration': 5}}},
                     {'clips': {**DATA['clips'], 'items': [{'vid': '321', 'folderId': 'other', 'addedAt': 0}]}}):
            self.assertEqual(self.call('save', revision=0, data=data)[0], 400)
        self.assertEqual(self.call('save', revision=True, data={})[0], 400)
        self.assertEqual(self.call('load', padding='x' * personal.MAX_CONTROL_BODY)[0], 413)
        large = {'clips': {**DATA['clips'], 'items': [
            {'vid': str(i), 'folderId': 'one', 'addedAt': i} for i in range(2000)]}}
        self.assertGreater(len(json.dumps(large)), 65536)
        self.assertEqual(self.call('save', revision=0, data=large)[0], 200)
        self.assertEqual(self.call('load')[1]['data'], large)

    def test_portable_restore_round_trip_and_pre_restore_snapshot(self):
        categories = self.seed_library()
        self.assertEqual(self.call('save', data=DATA, revision=0)[0], 200)
        backup = Path(self.call('backup')[1]['path'])
        self.assertNotIn('private-', backup.read_text(encoding='utf-8'))
        self.assertEqual(self.call('restore', B, path=str(backup))[1]['error'], 'backup_account_mismatch')

        new_id = 'd' * 32
        target = self.make_registry(self.home / 'new-installation', new_id)
        copied = self.home / 'new-installation' / 'copied.json'
        shutil.copyfile(backup, copied)
        self.server.manager = SimpleNamespace(registry=target)
        self.assertEqual(self.call('save', new_id, data={'history': []}, revision=0)[0], 200)
        result = self.call('restore', new_id, path=str(copied))[1]
        self.assertEqual(result['revision'], 2)
        self.assertTrue(result['rebuildRequired'])
        self.assertEqual(self.call('load', new_id)[1]['data'], DATA)
        base = target.base(new_id)
        self.assertEqual(json.loads((base / 'categories.json').read_text(encoding='utf-8')), categories)
        rows = json.loads((base / 'douyin_data/favorites.json').read_text(encoding='utf-8'))
        self.assertEqual(rows[0]['url'], 'https://www.douyin.com/video/321')
        self.assertEqual(rows[0]['cover'], 'https://p1.douyinpic.com/some.jpg')
        self.assertEqual(json.loads((base / 'douyin_data/favorites.jsonl').read_text(encoding='utf-8')), rows[0])
        self.assertIn('custom', [key for key, _, _ in load_categories(base / 'categories.json')])
        self.assertEqual(load_rows(base / 'douyin_data/favorites.json', 'fav')[0]['aweme_id'], '321')
        for name in ('likes', 'exclude', 'recycle'):
            self.assertTrue((base / f'douyin_data/{name}.json').is_file())
        self.assertEqual(self.call('save', new_id, data={}, revision=1)[0], 409)
        undo = self.call('restore', new_id, path=result['backupPath'])[1]
        self.assertEqual(undo['revision'], 3)
        self.assertEqual(self.call('load', new_id)[1]['data'], {'history': []})
        self.assertFalse((base / 'categories.json').exists())
        self.assertFalse((base / 'douyin_data/favorites.jsonl').exists())

    def test_bad_archive_and_busy_lock_leave_existing_state(self):
        self.seed_library()
        self.call('save', data=DATA, revision=0)
        backup = Path(self.call('backup')[1]['path'])
        value = json.loads(backup.read_text(encoding='utf-8'))
        value['snapshot']['data'] = {}
        backup.write_text(json.dumps(value), encoding='utf-8')
        self.assertEqual(self.call('restore', path=str(backup))[1]['error'], 'invalid_backup')
        self.assertEqual(self.call('restore', path='relative.json')[1]['error'], 'invalid_backup_path')
        self.assertEqual(self.call('restore', path=str(self.home / 'absent.localbox'))[1]['error'], 'invalid_backup_path')
        self.assertEqual(self.call('restore', path=str(self.home / 'absent.json'))[0], 404)
        with operation_lock(self.home):
            self.assertEqual(self.call('backup')[1]['error'], 'local_busy')
        self.assertEqual(self.call('load')[1]['data'], DATA)
        self.assertEqual(list(backup.parent.glob('before-restore-*')), [])

    def test_failed_restore_rolls_back_exact_bytes(self):
        self.seed_library()
        self.call('save', data=DATA, revision=0)
        backup = self.call('backup')[1]['path']
        categories = self.put('categories.json', {'categories': []})
        original = categories.read_bytes()
        write = personal._write

        def fail(path, raw):
            if path == self.base / 'douyin_data/likes.json':
                raise OSError('simulated publication failure')
            return write(path, raw)

        with patch.object(personal, '_write', side_effect=fail):
            status, result = self.call('restore', path=backup)
        self.assertEqual((status, result['error']), (503, 'restore_failed'))
        self.assertTrue(Path(result['backupPath']).is_file())
        self.assertEqual(categories.read_bytes(), original)
        self.assertEqual(self.call('load')[1]['revision'], 1)
        self.assertFalse((self.base / personal.JOURNAL).exists())

    def test_interrupted_restore_can_replay_on_service_start(self):
        expected = self.seed_library()
        self.call('save', data=DATA, revision=0)
        backup = self.call('backup')[1]['path']
        self.put('categories.json', {'categories': []})
        self.call('save', data={}, revision=1)
        write = personal._write

        def interrupt(path, raw):
            if path == self.base / personal.STATE:
                raise KeyboardInterrupt
            return write(path, raw)

        with patch.object(personal, '_write', side_effect=interrupt), self.assertRaises(KeyboardInterrupt):
            personal.dispatch(self.server.manager, 'POST', '/personal/restore', {'account': A, 'path': backup})
        self.assertTrue((self.base / personal.JOURNAL).is_file())
        personal.recover_pending(Registry(self.home))
        self.assertEqual(self.call('load')[1], {'ok': True, 'data': DATA, 'revision': 3})
        self.assertEqual(json.loads((self.base / 'categories.json').read_text(encoding='utf-8')), expected)
        self.assertFalse((self.base / personal.JOURNAL).exists())


if __name__ == '__main__':
    unittest.main()
