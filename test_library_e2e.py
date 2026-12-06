"""Integrated synthetic library E2E: real Edge, file origin, authenticated HTTP.

Run: venv/Scripts/python.exe -B test_library_e2e.py -v
Only temporary .bridge-isolated-test fixtures are written. No normal server
entry point, maintenance loop, manager worker, real profile or source is used.
Production authorization and business methods are never patched. Browser routes
only continue owned local files/the ephemeral manager, or abort; none fulfill.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import os
from pathlib import Path
from http.server import BaseHTTPRequestHandler
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from urllib.error import HTTPError
from urllib.parse import unquote, urlsplit
from urllib.request import ProxyHandler, Request, build_opener, url2pathname

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parent


def import_isolated_modules():
    # douyin_lib loads default categories at import. Pin process paths BEFORE
    # importing any Bridge module, including when unittest discovers this file.
    # Refuse a mixed test process whose cached paths refer to actual app data.
    cached = sys.modules.get('bridge_paths')
    if cached is not None and cached.HOME != Path(os.environ['BRIDGE_HOME']).resolve():
        raise RuntimeError('Bridge modules already use another home; run this file directly with the venv')
    global BoundedHTTPServer, Handler, Manager, Registry, atomic_json
    global load_template, prepare_local, bridge_maintenance
    from bridge_account_server import BoundedHTTPServer, Handler
    from bridge_accounts import Manager, Registry, atomic_json
    from bridge_frontend import load_template
    from bridge_private import prepare_local
    import bridge_maintenance
    import bridge_paths
    if bridge_paths.HOME != Path(os.environ['BRIDGE_HOME']).resolve():
        raise RuntimeError('Bridge modules already use another home; run this file directly with the venv')

A, B = 'a' * 32, 'b' * 32
SHARED, A_ONLY, LONG, UNKNOWN, B_ONLY = [str(8100000000000000000 + i) for i in range(1, 6)]


def synthetic_row(aid, desc, author, duration_ms):
    return dict(aweme_id=aid, desc=desc, author=author, author_uid='uid-' + author,
                duration_ms=duration_ms, dur=0 if duration_ms is None else duration_ms / 1000,
                collect_window='2026-10', like_window='2026-10', q='2026Q4',
                window='2026-10', kind='video', cover='',
                url='https://www.douyin.com/video/' + aid)


def stable_template(timeout=15):
    """Wait for concurrent frontend writers; never mix versions during assembly."""
    files = [ROOT / 'bridge_frontend.py', *(ROOT / 'assets/frontend').glob('*')]
    files = [p for p in files if p.is_file() and p.suffix in ('.py', '.js', '.css', '.html')]
    def fingerprint():
        return tuple((str(p), p.stat().st_mtime_ns, p.stat().st_size) for p in files)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        before = fingerprint()
        time.sleep(.25)
        if before != fingerprint():
            continue
        html = load_template()
        if before == fingerprint():
            return html
    raise AssertionError('Frontend files kept changing while assembling E2E fixture')


class LibraryE2E(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.import_temp = tempfile.TemporaryDirectory(prefix='bridge-e2e-import-')
        cls.addClassCleanup(cls.import_temp.cleanup)
        import_home = Path(cls.import_temp.name).resolve()
        (import_home / '.bridge-isolated-test').write_text('Synthetic import scope\n', 'utf-8')
        saved = {key: os.environ.get(key) for key in ('BRIDGE_HOME', 'BRIDGE_ACCOUNT_ID')}
        def restore_environment():
            for key, value in saved.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
        cls.addClassCleanup(restore_environment)
        os.environ.update(BRIDGE_HOME=str(import_home), BRIDGE_ACCOUNT_ID='legacy')
        import_isolated_modules()
        cls.template = stable_template()
        cls.pw = sync_playwright().start()
        try:
            # Deliberately require real installed Edge; no Chromium fallback.
            cls.browser = cls.pw.chromium.launch(channel='msedge', headless=True,
                args=['--no-first-run', '--disable-background-networking',
                      '--disable-component-update', '--disable-sync', '--no-proxy-server'])
        except BaseException:
            cls.pw.stop()
            raise

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.pw.stop()

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='bridge-library-e2e-')
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        (self.home / '.bridge-isolated-test').write_text('Synthetic E2E only\n', 'utf-8')
        self.registry = Registry(self.home)
        self.reservations = []
        self.addCleanup(lambda: [s.close() for s in self.reservations])
        ports = []
        for _ in range(2):
            reservation = socket.socket()
            reservation.bind(('127.0.0.1', 0))
            ports.append(reservation.getsockname()[1])
            self.reservations.append(reservation)
        # Close port reservations before bulk's own bind probe. No fixed app ports.
        atomic_json(self.registry.path, dict(version=1, active=B, accounts=[
            dict(id=A, name='Synthetic A', port=ports[0], identity='synthetic-a'),
            dict(id=B, name='Synthetic B', port=ports[1], identity='synthetic-b')]))
        self.rows_a = [synthetic_row(SHARED, '春日 上海 red blue', '小王', 15000),
                       synthetic_row(A_ONLY, '春日 上海 blue red', '小王', 90000),
                       synthetic_row(LONG, '春日 red only', '小李', 600000),
                       synthetic_row(UNKNOWN, '图集 blue only', '小王', None)]
        self.rows_b = [synthetic_row(SHARED, '乙号 春日 上海 red blue', '乙作者', 90000),
                       synthetic_row(B_ONLY, '乙号 私有内容', '乙作者', 15000)]
        for aid, rows in [(A, self.rows_a), (B, self.rows_b)]:
            data = self.registry.base(aid) / 'douyin_data'
            atomic_json(data / 'favorites.json', rows)
            atomic_json(data / 'likes.json', rows[:1])
            atomic_json(self.registry.base(aid) / 'categories.json', {'categories': [
                dict(id='hot', label='春日规则', tags=['春日'], min=3, author_score=0),
                dict(id='city', label='上海规则', tags=['上海'], min=3, author_score=0)]})
            atomic_json(data / 'account-sync.json', dict(state='running', stage='favorites', kind='sync',
                        processed=7 if aid == A else 91, total=10 if aid == A else 100,
                        message='PRIVATE-' + aid, url='https://forbidden.invalid/secret'))
        self.originals = {p: hashlib.sha256(p.read_bytes()).hexdigest()
                          for aid in (A, B) for name in ('favorites.json', 'likes.json')
                          for p in [self.registry.base(aid) / 'douyin_data' / name]}
        self.manager = Manager(self.registry)
        self.addCleanup(self.manager.close)
        self.token = prepare_local(self.home)
        self.server = BoundedHTTPServer(('127.0.0.1', 0), Handler, token=self.token)
        self.server.manager = self.manager
        self.port = self.server.server_port
        self.server_thread = threading.Thread(target=self.server.serve_forever,
                                              kwargs={'poll_interval': .05}, daemon=True)
        self.server_thread.start()
        self.addCleanup(self.stop_server)
        self.opener = build_opener(ProxyHandler({}))
        self.context = self.browser.new_context(viewport={'width': 1440, 'height': 1050},
                                               service_workers='block', accept_downloads=True)
        self.addCleanup(self.context.close)
        self.blocked, self.requests, self.responses, self.errors = [], [], [], []
        self.context.route('**/*', self.boundary)
        if hasattr(self.context, 'route_web_socket'):
            self.context.route_web_socket('**/*', lambda ws: ws.close())
        self.page = self.context.new_page()
        self.page.set_default_timeout(7000)
        self.page.on('pageerror', lambda error: self.errors.append(str(error)))
        self.page.on('response', self.record_response)
        self.fixture = self.write_page(A)
        for reservation in self.reservations:
            reservation.close()

    def stop_server(self):
        self.server.shutdown()
        self.server_thread.join(timeout=5)
        self.server.server_close()
        bridge_maintenance.stop(self.manager)

    def tearDown(self):
        for path, digest in self.originals.items():
            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), digest,
                             'Source snapshots changed: ' + path.name)
        if getattr(self, 'allow_rebuild', False):
            if self.manager.thread is not None:
                self.manager.thread.join(timeout=20)
                self.assertFalse(self.manager.thread.is_alive(), 'Local rebuild did not finish')
        else:
            self.assertIsNone(self.manager.thread, 'A real manager task was started')
        self.assertIsNone(self.manager.process, 'A real manager subprocess was started')
        self.assertEqual(self.manager.workers, {}, 'A real playback worker was started')
        maintenance = getattr(self.manager, '_maintenance', None)
        if maintenance is not None:
            self.assertIsNone(maintenance.thread, 'Daily maintenance loop was started')
            self.assertIsNone(maintenance.health_thread, 'Real health resolver was started')
        self.assertEqual(self.errors, [], 'Uncaught assembled frontend errors')

    def boundary(self, route):
        parsed = urlsplit(route.request.url)
        if parsed.scheme == 'file':
            candidate = Path(url2pathname(unquote(parsed.path))).resolve()
            if candidate.is_relative_to(self.home):
                route.continue_()
                return
        if parsed.scheme == 'http' and parsed.hostname == '127.0.0.1' and parsed.port == self.port:
            request = route.request
            # Prevent an accidental UI event from spawning a real manager task.
            safe_rebuild = getattr(self, 'allow_rebuild', False) and parsed.path in ('/accounts/rebuild', '/accounts')
            if (parsed.path.startswith('/accounts/') and not safe_rebuild) or parsed.path in ('/maintenance/check', '/quit'):
                self.blocked.append(request.url)
                route.abort()
                return
            self.requests.append(dict(path=parsed.path, method=request.method,
                                      body=request.post_data_json if request.method == 'POST' else None,
                                      token=request.headers.get('x-bridge-token'),
                                      origin=request.headers.get('origin')))
            route.continue_()
            return
        if parsed.scheme in ('data', 'blob', 'about'):
            route.continue_()
            return
        self.blocked.append(route.request.url)
        route.abort()

    def record_response(self, response):
        if urlsplit(response.url).port == self.port and response.request.method != 'OPTIONS':
            try:
                self.responses.append((urlsplit(response.url).path, response.status, response.json()))
            except Exception:
                pass

    def write_page(self, aid):
        data = self.registry.base(aid) / 'douyin_data'
        prepare_local(self.registry.base(aid))
        rows = self.rows_a if aid == A else self.rows_b
        payload = dict(fav=rows, like=rows[:1], hot=rows[:3], city=rows[:2], bin=[])
        batches = {key: [dict(name='2026Q4', q='2026Q4', part=1, parts=1,
                    count=len(value), ids=[row['aweme_id'] for row in value])] if value else []
                   for key, value in payload.items()}
        values = {'__DATA__': payload, '__BATCHES__': batches,
                  '__CATS__': {'hot': dict(label='春日规则', terms=['春日']),
                               'city': dict(label='上海规则', terms=['上海'])},
                  '__PROTOCOL__': 'bridge-synthetic:unused', '__BUILD__': 0}
        html = self.template
        for placeholder, value in values.items():
            html = html.replace(placeholder, json.dumps(value, ensure_ascii=False))
        html = html.replace('__FAVICON__', 'data:,').replace('__MARK__', '').replace('__SNAPSHOT__', 'synthetic')
        unresolved = sorted(set(re.findall(r'__[A-Z][A-Z_]+__', html)))
        self.assertEqual(unresolved, [], 'Unfilled runtime placeholders')
        config = dict(id=aid, port=self.registry.account(aid)['port'],
                      managerPort=self.port, managerToken=self.token, managed=True)
        (data / 'bridge-account.js').write_text('window.BRIDGE_ACCOUNT=' + json.dumps(config) + ';', 'utf-8')
        page = data / 'Bridge.html'
        page.write_text(html, 'utf-8')
        return page

    def open_page(self, aid=A):
        path = self.fixture if aid == A else self.write_page(aid)
        self.page.goto(path.as_uri(), wait_until='domcontentloaded')
        expect(self.page.locator('#grid .card')).to_have_count(4 if aid == A else 2)
        self.dismiss_offline_guide()
        self.page.locator('#library-tools > summary').click()
        self.assertEqual(self.page.evaluate('location.protocol'), 'file:')

    def dismiss_offline_guide(self):
        # No remote identity is performed in this fixture. Wait for the
        # actual login guide and choose its normal offline browsing action.
        self.page.locator('#account-guide-later').click()

    def http(self, path, payload=None, token=True, origin='null'):
        headers = {'Origin': origin}
        if token is not False:
            headers['X-Bridge-Token'] = self.token if token is True else token
        if payload is not None:
            headers['Content-Type'] = 'application/json'
        request = Request('http://127.0.0.1:' + str(self.port) + path,
                          data=None if payload is None else json.dumps(payload).encode(), headers=headers)
        try:
            response = self.opener.open(request, timeout=5)
        except HTTPError as error:
            response = error
        with response:
            return response.status, json.loads(response.read()), dict(response.headers)

    def api(self, path, payload=None):
        status, body, _ = self.http(path, payload)
        self.assertEqual(status, 200, (path, status, body))
        self.assertTrue(body['ok'], body)
        return body

    def search(self, text):
        if not self.page.locator('#search').is_visible():
            self.page.locator('#searchBtn').click()
        self.page.locator('#search').fill(text)

    def remote_keys(self):
        return [json.loads(key) for key in self.page.locator('#lt-results .lt-result').evaluate_all(
            'rows=>rows.map(row=>row.dataset.ltKey)')]

    def indexed(self):
        self.page.locator('#lt-indexed').check()
        expect(self.page.locator('#lt-results .lt-result')).to_have_count(4)

    def pick_remote(self, aid, item):
        self.page.locator('#lt-select').click()
        self.page.locator('#lt-results .lt-result').filter(
            has=self.page.locator('small', has_text='[' + aid + ']')).filter(
            has=self.page.locator('a[href$="/' + item + '"]')).click(position={'x': 15, 'y': 15})
        expect(self.page.locator('#lt-count')).to_have_text('已选 1 项')
        self.assertIn([aid, item], self.remote_keys())

    def download(self, fmt):
        self.page.locator('#lt-format').select_option(fmt)
        with self.page.expect_response(lambda r: urlsplit(r.url).path == '/library/export') as response_event:
            with self.page.expect_download() as event:
                self.page.locator('#lt-export').click()
                response = response_event.value
                self.assertEqual(response.status, 200,
                    'Export HTTP failure: ' + json.dumps(response.json(), ensure_ascii=False))
        content = Path(event.value.path()).read_text('utf-8-sig')
        expect(self.page.locator('#lt-status')).to_contain_text('已导出')
        return content

    def test_authenticated_http_denial_and_explicit_account_isolation(self):
        path = '/library/search?account=' + A
        for token in (False, 'wrong-synthetic-token'):
            for route, payload in [(path, None), ('/library/bulk', dict(account=A, action='recycle', ids=[SHARED], confirm=True)),
                                   ('/maintenance/settings?account=' + A, None), ('/progress?account=' + A, None)]:
                self.assertEqual(self.http(route, payload, token=token)[0], 401)
        self.assertEqual(self.http(path, origin='https://forbidden.invalid')[0], 403)
        self.assertEqual(self.http('/library/search')[0], 400)
        self.assertEqual(self.http('/library/search?account=' + 'c' * 32)[0], 404)
        a = self.api(path)
        b = self.api('/library/search?account=' + B)
        self.assertEqual({r['account'] for r in a['items']}, {A})
        self.assertEqual({r['id'] for r in a['items']}, {SHARED, A_ONLY, LONG, UNKNOWN})
        self.assertEqual({r['account'] for r in b['items']}, {B})
        self.assertNotIn(B_ONLY, {r['id'] for r in a['items']})
        self.assertEqual(self.registry.load()['active'], B)
        self.assertFalse((self.registry.base(A) / 'douyin_data/recycle.json').exists())

    def test_real_indexed_and_chinese_author_duration_search(self):
        self.open_page()
        self.indexed()
        self.search('上海 春日')
        expect(self.page.locator('#lt-results .lt-result')).to_have_count(2)
        self.page.locator('#lt-author').fill('小王')
        self.page.locator('#lt-duration').select_option('medium')
        expect(self.page.locator('#lt-results .lt-result')).to_have_count(1)
        self.assertEqual(self.remote_keys(), [[A, A_ONLY]])
        self.page.locator('#lt-duration').select_option('short')
        expect(self.page.locator('#lt-results .lt-result')).to_have_count(1)
        expect(self.page.locator('#lt-results')).to_contain_text('red blue')
        self.assertEqual(self.remote_keys(), [[A, SHARED]])
        expect(self.page.locator('#lt-status')).to_contain_text('索引：')
        result = self.api('/library/search', dict(account=A, q='上海 春日', author='小王', duration='medium'))
        self.assertEqual([row['id'] for row in result['items']], [A_ONLY])
        self.assertRegex(result['backend'], r'fts5|scan')
        self.assertTrue((self.registry.base(A) / 'douyin_data/.library-index.sqlite3').exists())
        calls = [r for r in self.requests if r['path'] == '/library/search' and r['method'] == 'POST']
        self.assertTrue(calls)
        self.assertTrue(all(r['token'] == self.token and r['origin'] == 'null' for r in calls))
        # Deliberately try an external fetch to prove the deny gate is exercised.
        self.assertFalse(self.page.evaluate("async()=>{try{await fetch('https://forbidden.invalid/e2e');return true;}catch(_){return false;}}"))
        self.assertIn('https://forbidden.invalid/e2e', self.blocked)

    def test_merged_sources_and_exact_source_selection_export(self):
        self.open_page()
        self.page.locator('#lt-scope').select_option('all')
        expect(self.page.locator('#lt-results .lt-result')).to_have_count(6)
        self.assertCountEqual(self.remote_keys(), [[A, r['aweme_id']] for r in self.rows_a] +
                                                   [[B, r['aweme_id']] for r in self.rows_b])
        expect(self.page.locator('#lt-results')).to_contain_text('来源：Synthetic A')
        expect(self.page.locator('#lt-results')).to_contain_text('来源：Synthetic B')
        self.pick_remote(A, SHARED)
        # Validate the available backend contract independently, so a UI
        # payload mismatch cannot be mistaken for broken export rendering.
        for fmt in ('csv', 'markdown', 'html'):
            exported = self.api('/library/export', dict(account='all',
                selections=[dict(account=A, id=SHARED)], format=fmt))
            self.assertIn('Synthetic A', exported['content'])
            self.assertNotIn('Synthetic B', exported['content'])
        for action in ('recycle', 'exclude', 'restore'):
            expect(self.page.locator('[data-lt-action=' + action + ']')).to_be_disabled()
        # A shared video in B is not selected. Every export format must preserve
        # the selected (account, ID) pair, rather than broadening it to both rows.
        for fmt in ('csv', 'markdown', 'html'):
            with self.subTest(format=fmt):
                content = self.download(fmt)
                self.assertIn('Synthetic A', content)
                self.assertNotIn('Synthetic B', content,
                    'Merged export widened one selected source row to the same ID in B')
                self.assertNotIn(A_ONLY, content)
                self.assertNotIn(B_ONLY, content)
                if fmt == 'csv':
                    rows = list(csv.DictReader(io.StringIO(content)))
                    self.assertEqual([(r['account'], r['id']) for r in rows], [(A, SHARED)])

    def test_current_account_exports_only_exact_selected_item(self):
        self.open_page()
        self.indexed()
        self.pick_remote(A, A_ONLY)
        for fmt in ('csv', 'markdown', 'html'):
            with self.subTest(format=fmt):
                content = self.download(fmt)
                self.assertIn(A_ONLY, content)
                self.assertNotIn(SHARED, content)
                self.assertNotIn(LONG, content)
                self.assertNotIn('Synthetic B', content)
                if fmt == 'csv':
                    self.assertEqual([(r['account'], r['id']) for r in csv.DictReader(io.StringIO(content))], [(A, A_ONLY)])

    def test_rules_actual_hit_counts_and_readable_ui(self):
        self.open_page()
        stats = self.api('/library/rules?account=' + A)['accounts'][0]
        self.assertEqual({r['id']: r['hits'] for r in stats['rules']}, {'hot': 3, 'city': 2})
        self.assertEqual((stats['matched'], stats['overlap_items'], stats['total']), (3, 2, 4))
        self.page.locator('#lt-rules > summary').click()
        expect(self.page.locator('#lt-rule-text')).to_contain_text('春日规则')
        expect(self.page.locator('#lt-rule-text')).to_contain_text('上海规则')
        expect(self.page.locator('#lt-rule-text > p')).to_contain_text('2')
        self.assertEqual(self.api('/library/rules?account=' + B)['accounts'][0]['matched'], 1)

    def test_settings_save_read_restart_and_account_scope(self):
        self.open_page()
        self.page.locator('#lt-maintenance > summary').click()
        expect(self.page.locator('#lt-daily')).to_be_checked()
        self.page.locator('#lt-daily').uncheck()
        self.page.locator('#lt-time').fill('08:37')
        self.page.locator('#lt-health').check()
        self.page.locator('#lt-save').click()
        expect(self.page.locator('#lt-maint-status')).to_contain_text('已提交')
        expected = dict(enabled=False, daily_time='08:37', health_enabled=True)
        settings = self.api('/maintenance/settings?account=' + A)
        self.assertEqual({k: settings[k] for k in expected}, expected)
        other = self.api('/maintenance/settings?account=' + B)
        self.assertEqual((other['enabled'], other['daily_time'], other['health_enabled']), (True, '09:00', False))
        persisted = bridge_maintenance.Maintenance(self.manager).settings(A)
        self.assertEqual({k: persisted[k] for k in expected}, expected)
        self.page.reload(wait_until='domcontentloaded')
        self.dismiss_offline_guide()
        self.page.locator('#library-tools > summary').click()
        self.page.locator('#lt-maintenance > summary').click()
        expect(self.page.locator('#lt-time')).to_have_value('08:37')
        expect(self.page.locator('#lt-daily')).not_to_be_checked()
        expect(self.page.locator('#lt-health')).to_be_checked()

    def test_scoped_progress_real_http_and_displayed_count(self):
        self.manager.task = dict(account=A, state='running', kind='sync', mode='incremental')
        a = self.api('/progress?account=' + A)
        b = self.api('/progress?account=' + B)
        self.assertEqual(a['task']['state'], 'running')
        self.assertEqual(a['progress']['count'], 7)
        self.assertEqual(b['task'], {'state': 'idle'})
        self.assertEqual(b['progress']['count'], 91)
        self.assertNotIn('PRIVATE-', json.dumps(a))
        self.assertNotIn('forbidden.invalid', json.dumps(a))
        self.assertEqual(self.http('/progress')[0], 400)
        self.assertEqual(self.http('/progress?account=' + A + '&account=' + B)[0], 400)
        # The production account UI opens its normal task dialog for this
        # synthetic running task. Progress should still paint underneath it.
        self.page.goto(self.fixture.as_uri(), wait_until='domcontentloaded')
        expect(self.page.locator('#updlbl')).to_contain_text('已处理 7', timeout=12000)
        self.assertNotIn('91', self.page.locator('#updlbl').inner_text())
        self.manager.task = {'state': 'idle'}

    def test_confirmed_bulk_refreshes_actual_cards_without_source_deletion(self):
        self.open_page()
        data = self.registry.base(A) / 'douyin_data'
        bad, body, _ = self.http('/library/bulk', dict(account=A, action='recycle', ids=[SHARED], confirm=False))
        self.assertEqual(bad, 400, body)
        self.assertFalse((data / 'recycle.json').exists())
        self.page.locator('#lt-select').click()
        self.page.locator('#grid .card[data-id="' + SHARED + '"] .lt-pick').click()
        expect(self.page.locator('#lt-count')).to_have_text('已选 1 项')
        self.page.once('dialog', lambda dialog: dialog.dismiss())
        self.page.locator('[data-lt-action=recycle]').click()
        self.assertFalse((data / 'recycle.json').exists())
        self.page.once('dialog', lambda dialog: dialog.accept())
        with self.page.expect_response(lambda r: urlsplit(r.url).path == '/library/bulk') as event:
            self.page.locator('[data-lt-action=recycle]').click()
        result = event.value.json()
        self.assertEqual(event.value.status, 200, result)
        self.assertEqual((result['changed'], result['local_only']), (1, True))
        self.assertIn(SHARED, json.loads((data / 'recycle.json').read_text('utf-8')))
        self.assertFalse((self.registry.base(B) / 'douyin_data/recycle.json').exists())
        refreshed = self.api('/library/search', dict(account=A, q='上海'))
        self.assertTrue(next(r for r in refreshed['items'] if r['id'] == SHARED)['recycled'])
        # No real Manager worker is permitted by this fixture. Perform the
        # actual local-only production build explicitly, with an audit guard
        # rejecting every network connect/DNS attempt in that build process.
        # This tests real ledger -> generator -> displayed cards, while the
        # UI's attempted /accounts/rebuild stays blocked and observable.
        code = r'''
import runpy, sys

def offline(event, args):
    if event in ('socket.connect', 'socket.getaddrinfo', 'socket.sendto'):
        raise AssertionError('Offline synthetic builder attempted network: ' + event)
sys.addaudithook(offline)
sys.dont_write_bytecode = True
sys.argv = ['douyin_lib.py', '--no-covers']
runpy.run_path(sys.argv[0], run_name='__main__')
'''
        result = subprocess.run([sys.executable, '-B', '-c', code], cwd=ROOT,
            env=dict(self.registry.env(A), BRIDGE_MANAGER_PORT=str(self.port)),
            capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 0,
                         result.stderr.decode('utf-8', errors='replace'))
        # Existing synthetic account/token scripts remain beside the rebuilt
        # production page; no account preparation or worker launch is needed.
        self.page.reload(wait_until='domcontentloaded')
        expect(self.page.locator('#grid .card[data-id="' + SHARED + '"]')).to_have_count(0)
        expect(self.page.locator('#grid .card')).to_have_count(3)

    def test_bulk_actual_manager_rebuild_reloads_generated_library(self):
        self.check_actual_manager_rebuild()

    def test_favorite_right_click_moves_one_item_and_preserves_other_account(self):
        self.check_actual_manager_rebuild(right_click=True)

    def check_actual_manager_rebuild(self, right_click=False):
        # These cases permit the production local-only rebuild command.
        # An inherited audit hook rejects every remote network attempt in its
        # worker and builder subprocesses, without replacing business methods.
        self.allow_rebuild = True
        guard = self.home / 'offline-python-guard'
        guard.mkdir()
        (guard / 'sitecustomize.py').write_text('''import sys
sys.dont_write_bytecode = True
def deny(event, args):
    if event in ('socket.connect', 'socket.getaddrinfo', 'socket.sendto'):
        raise RuntimeError('offline local rebuild must not access network')
sys.addaudithook(deny)
''', 'utf-8')
        previous = os.environ.get('PYTHONPATH')
        os.environ['PYTHONPATH'] = str(guard)
        try:
            self.open_page()
            card = self.page.locator('#grid .card[data-id="' + SHARED + '"]')
            if right_click:
                menu = self.page.locator('#lt-favorite-menu')
                card.click(button='right'); expect(menu).to_be_visible()
                self.page.keyboard.press('Escape'); expect(menu).to_be_hidden()
                self.page.evaluate("setTab('like')"); card.click(button='right'); expect(menu).to_be_hidden()
                self.page.evaluate("setTab('fav')"); card.click(button='right')
                dialogs = []
                def dismiss_dialog(dialog):
                    dialogs.append(dialog.message)
                    dialog.dismiss()
                self.page.on('dialog', dismiss_dialog)
                with self.page.expect_navigation(wait_until='domcontentloaded', timeout=40000):
                    menu.click()
                self.page.remove_listener('dialog', dismiss_dialog)
                self.assertEqual(dialogs, [])
            else:
                self.page.locator('#lt-select').click()
                card.locator('.lt-pick').click()
                self.page.once('dialog', lambda dialog: dialog.accept())
                with self.page.expect_navigation(wait_until='domcontentloaded', timeout=40000):
                    self.page.locator('[data-lt-action=recycle]').click()
            expect(card).to_have_count(0)
            expect(self.page.locator('#grid .card')).to_have_count(3)
            if right_click:
                self.page.reload(wait_until='domcontentloaded'); expect(card).to_have_count(0)
                self.dismiss_offline_guide()
                self.page.evaluate("setTab('bin')"); expect(card).to_have_count(1)
                expect(card).to_contain_text('手动移出')
                ledger = self.registry.base(A) / 'douyin_data/recycle.json'
                self.assertEqual(set(json.loads(ledger.read_text('utf-8'))), {SHARED})
                self.assertFalse((self.registry.base(B) / 'douyin_data/recycle.json').exists())
                self.page.locator('#library-tools > summary').click()
                self.page.locator('#lt-select').click()
                card.locator('.lt-pick').click()
                self.page.once('dialog', lambda dialog: dialog.accept())
                with self.page.expect_navigation(wait_until='domcontentloaded', timeout=40000):
                    self.page.locator('[data-lt-action=restore]').click()
                self.page.evaluate("setTab('fav')"); expect(card).to_have_count(1)
                self.assertEqual(json.loads(ledger.read_text('utf-8')), {})
            task = self.manager.status()['task']
            self.assertEqual((task['account'], task['kind'], task['state']), (A, 'rebuild', 'complete'))
            self.assertEqual(self.registry.load()['active'], B)
            self.assertFalse(any(request['path'] == '/accounts/sync' for request in self.requests))
        finally:
            if previous is None:
                os.environ.pop('PYTHONPATH', None)
            else:
                os.environ['PYTHONPATH'] = previous

    def test_live_worker_ledger_capability_allows_bulk_without_real_worker(self):
        # A synthetic listener advertises the real worker ping contract. The
        # manager still runs its actual capability check over a real socket.
        # No real app worker/process or business method is substituted.
        import bridge_ledger
        marker = dict(account=A, home=str(self.home), features=[bridge_ledger.FEATURE])
        class SyntheticWorkerPing(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass
            def do_GET(self):
                value = json.dumps(marker if self.path == '/ping' else {}).encode()
                self.send_response(200 if self.path == '/ping' else 404)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(value)))
                self.end_headers()
                self.wfile.write(value)
        port = self.registry.account(A)['port']
        worker = BoundedHTTPServer(('127.0.0.1', port), SyntheticWorkerPing)
        thread = threading.Thread(target=worker.serve_forever, kwargs={'poll_interval': .05}, daemon=True)
        thread.start()
        try:
            result = self.api('/library/bulk', dict(account=A, action='recycle', ids=[SHARED], confirm=True))
            self.assertEqual(result['changed'], 1,
                             'An active ledger-capable worker must allow local bulk')
        finally:
            worker.shutdown()
            thread.join(timeout=5)
            worker.server_close()

    def test_bulk_exclude_restore_real_ledger_and_index_refresh(self):
        self.open_page()
        self.indexed()
        self.pick_remote(A, SHARED)
        self.page.once('dialog', lambda dialog: dialog.accept())
        with self.page.expect_response(lambda r: urlsplit(r.url).path == '/library/bulk') as event:
            self.page.locator('[data-lt-action=exclude]').click()
        self.assertEqual(event.value.status, 200, event.value.json())
        # A rebuild request is deliberately denied by this fixture's no-worker
        # boundary. Verify the persisted change through HTTP and refresh the
        # actual indexed view using its normal checkbox, without fabricating a
        # completed rebuild task or replacing the generated page.
        expect(self.page.locator('#lt-export')).to_be_enabled()
        self.page.locator('#lt-clear').click()
        self.page.locator('#lt-indexed').uncheck()
        self.page.locator('#lt-indexed').check()
        expect(self.page.locator('#lt-results .lt-result')).to_have_count(4)
        result = self.api('/library/search', dict(account=A, q='上海'))
        self.assertEqual(next(r for r in result['items'] if r['id'] == SHARED)['excluded'], ['hot'])
        stats = self.api('/library/rules?account=' + A)['accounts'][0]
        self.assertEqual(next(r for r in stats['rules'] if r['id'] == 'hot')['hits'], 2)
        # Selection mode stays active after a bulk action.
        self.page.locator('#lt-results .lt-result').filter(has=self.page.locator('a[href$="/' + SHARED + '"]')).locator('.lt-pick').click()
        expect(self.page.locator('#lt-count')).to_have_text('已选 1 项')
        self.page.once('dialog', lambda dialog: dialog.accept())
        with self.page.expect_response(lambda r: urlsplit(r.url).path == '/library/bulk') as event:
            self.page.locator('[data-lt-action=restore]').click()
        self.assertEqual(event.value.status, 200, event.value.json())
        restored = self.api('/library/search', dict(account=A, q='上海'))
        self.assertEqual(next(r for r in restored['items'] if r['id'] == SHARED)['excluded'], [])
        self.assertEqual(json.loads((self.registry.base(A) / 'douyin_data/exclude.json').read_text('utf-8')), {'hot': {}})


if __name__ == '__main__':
    unittest.main(verbosity=2)
