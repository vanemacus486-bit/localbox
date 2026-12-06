"""Account-local, disposable SQLite library index. No remote operations."""
from __future__ import annotations

from collections import Counter
from contextlib import ExitStack, contextmanager
import csv
import html
import io
import json
import math
from pathlib import Path
import re
import sqlite3
import socket
import urllib.request

import bridge_ledger
import threading
import time

from bridge_accounts import atomic_json, operation_lock

_LOCK = threading.RLock()
SOURCES = ('favorites.json', 'likes.json', 'recycle.json', 'exclude.json')
DURATIONS = {'all': None, 'short': (0, 60000), 'medium': (60000, 300000),
             'long': (300000, 900000), 'longest': (900000, None), 'unknown': None}


class LibraryError(ValueError):
    def __init__(self, code, message, status=400):
        super().__init__(message)
        self.code, self.status = code, status


def read_source(path, expected):
    path = Path(path)
    if path.resolve() != path.absolute():
        raise LibraryError('unsafe_scope', 'Library source must not redirect outside account', 409)
    try:
        value = json.loads(Path(path).read_text('utf-8'))
    except FileNotFoundError:
        return expected()
    except (ValueError, UnicodeError) as exc:
        raise LibraryError('invalid_source', 'Local library JSON is damaged; original preserved', 409) from exc
    if not isinstance(value, expected):
        raise LibraryError('invalid_source', 'Unexpected local library schema; original preserved', 409)
    return value


def selected_accounts(registry, account):
    if not isinstance(account, str) or not account:
        raise LibraryError('account_required', 'Specify an explicit account')
    rows = registry.load()['accounts']
    selected = rows if account == 'all' else [a for a in rows if a['id'] == account]
    if not selected and account != 'all':
        raise LibraryError('unknown_account', 'Account is not registered', 404)
    out = []
    for row in selected:
        base = registry.base(row['id']).resolve()
        expected = registry.home.resolve() if row['id'] == 'legacy' else (
            registry.home / 'accounts' / row['id']).absolute()
        if base != expected or (base / 'douyin_data').resolve() != base / 'douyin_data':
            raise LibraryError('unsafe_scope', 'Account directory must not redirect to another scope', 409)
        out.append((dict(row), base))
    return out


def _duration(row):
    ms = row.get('duration_ms')
    kinds = {str(row.get(k, '')).lower() for k in ('media_kind', 'kind', 'media_type')}
    nonvideo = bool(kinds & {'image', 'album', 'live', 'photo', '图文', '图集', '实况'})
    nonvideo |= str(row.get('aweme_type')) == '68' or bool(row.get('images'))
    info = row.get('image_post_info')
    nonvideo |= isinstance(info, dict) and bool(info.get('images'))
    nonvideo |= any(row.get(k) is True for k in ('is_live', 'is_live_photo', 'is_image'))
    if nonvideo or isinstance(ms, bool) or not isinstance(ms, (float, int)) or not math.isfinite(ms) or ms <= 0:
        return None
    return ms


def _batches(rows, cap):
    groups = {}
    for row in sorted(rows, key=lambda r: r['seq']):
        match = re.match(r'(\d{4})-(\d{2})', row['window'])
        quarter = f'{match[1]}Q{(int(match[2]) - 1) // 3 + 1}' if match else '时间未知'
        groups.setdefault(quarter, []).append(row)
    for quarter, members in groups.items():
        parts = min(4, max(1, math.ceil(len(members) / cap)))
        count, extra = divmod(len(members), parts)
        cursor = 0
        for part in range(parts):
            size = count + (part < extra)
            label = quarter if parts == 1 else f'{quarter} · {part + 1}/{parts}'
            for row in members[cursor:cursor + size]:
                row['batch'] = label
            cursor += size


def _ledgers(data):
    recycle = read_source(data / 'recycle.json', dict)
    exclude = read_source(data / 'exclude.json', dict)
    if (any(not isinstance(entry, dict) for entry in recycle.values()) or
            any(not isinstance(book, dict) or any(not isinstance(v, dict) for v in book.values())
                for book in exclude.values())):
        raise LibraryError('invalid_source', 'Invalid local ledger schema; original preserved', 409)
    return recycle, exclude


def _normalize(data):
    recycle, exclude = _ledgers(data)
    by_id = {}
    for filename, source, window, cap in (
            ('favorites.json', 'fav', 'collect_window', 80),
            ('likes.json', 'like', 'like_window', 200)):
        rows = []
        for position, raw in enumerate(read_source(data / filename, list)):
            if not isinstance(raw, dict):
                raise LibraryError('invalid_source', 'Invalid source row; original preserved', 409)
            aid = str(raw.get('aweme_id') or '')
            if not aid:
                continue
            row = {'id': aid, 'desc': str(raw.get('desc') or ''),
                   'author': str(raw.get('author') or ''),
                   'author_uid': str(raw.get('author_uid') or ''),
                   'duration_ms': _duration(raw), 'publish': str(raw.get('publish') or ''),
                   'seq': raw.get('seq') if type(raw.get('seq')) is int else position,
                   'window': str(raw.get(window) or '?'),
                   'url': 'https://www.douyin.com/video/' + aid if aid.isdecimal() else '',
                   'batch': str(raw.get('batch') or '')}
            rows.append(row)
        active = [r for r in rows if r['id'] not in recycle]
        _batches(active, cap)
        for row in rows:
            item = by_id.setdefault(row['id'], {**row, 'sources': [], 'batches': [],
                                               'recycled': row['id'] in recycle,
                                               'excluded': [k for k, b in exclude.items() if row['id'] in b]})
            if source not in item['sources']:
                item['sources'].append(source)
            if row['batch'] and row['batch'] not in item['batches']:
                item['batches'].append(row['batch'])
    return list(by_id.values())


class LibraryIndex:
    """One database per account; construction does not read or build the index."""
    def __init__(self, base, use_fts=True):
        self.base = Path(base)
        self.data = self.base / 'douyin_data'
        self.path = self.data / '.library-index.sqlite3'
        self.use_fts = use_fts

    def _stamp(self):
        out = []
        for name in SOURCES:
            try:
                s = (self.data / name).stat()
                out.append((name, s.st_mtime_ns, s.st_size, s.st_ctime_ns))
            except FileNotFoundError:
                out.append((name, None))
        return json.dumps([2, self.use_fts, out])

    @contextmanager
    def connect(self):
        self.data.mkdir(parents=True, exist_ok=True)
        if self.path.is_symlink():
            raise LibraryError('unsafe_scope', 'Index must not redirect outside account', 409)
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def ensure(self, force=False):
        with _LOCK:
            with self.connect() as db:
                db.execute('CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)')
                stamp = self._stamp()
                saved = dict(db.execute('SELECT key,value FROM meta').fetchall())
                if not force and saved.get('stamp') == stamp:
                    return saved['backend']
                rows = _normalize(self.data)
                if stamp != self._stamp():
                    raise LibraryError('source_changed', 'Library changed while indexing; retry', 409)
                # DDL and data publication share one explicit transaction: readers see old or new.
                db.execute('BEGIN IMMEDIATE')
                db.execute('DROP TABLE IF EXISTS search_fts')
                db.execute('DROP TABLE IF EXISTS items')
                db.execute('CREATE TABLE items (id TEXT PRIMARY KEY, description TEXT, author TEXT, '
                           'author_uid TEXT, duration REAL, text_fold TEXT, author_fold TEXT, item TEXT)')
                db.execute('CREATE INDEX duration_idx ON items(duration)')
                backend = 'scan'
                if self.use_fts:
                    try:
                        db.execute("CREATE VIRTUAL TABLE search_fts USING fts5(description,author,tokenize='trigram')")
                        backend = 'fts5-trigram'
                    except sqlite3.OperationalError as exc:
                        if not any(t in str(exc).lower() for t in ('no such module', 'no such tokenizer')):
                            raise
                db.executemany('INSERT INTO items VALUES (?,?,?,?,?,?,?,?)', (
                    (r['id'], r['desc'], r['author'], r['author_uid'], r['duration_ms'],
                     r['desc'].casefold() + '\n' + r['author'].casefold(), r['author'].casefold(),
                     json.dumps(r, ensure_ascii=False)) for r in rows))
                if backend == 'fts5-trigram':
                    db.executemany('INSERT INTO search_fts(rowid,description,author) VALUES (?,?,?)',
                                   ((i + 1, r['desc'].casefold(), r['author'].casefold())
                                    for i, r in enumerate(rows)))
                db.executemany('INSERT OR REPLACE INTO meta VALUES (?,?)',
                               [('stamp', stamp), ('backend', backend)])
                return backend

    def search(self, q='', author='', duration='all', batch='', offset=0, limit=100, ids=None):
        backend = self.ensure()
        clauses, args = [], []
        words = list(dict.fromkeys(q.casefold().split()))
        # Both stores contain Python-casefolded text. FTS narrows candidates only;
        # instr supplies literal AND semantics, including one/two-character Chinese.
        fts_words = [w for w in words if len(w) >= 3]
        if backend == 'fts5-trigram' and fts_words:
            expr = ' AND '.join('"' + w.replace('"', '""') + '"' for w in fts_words)
            clauses.append('items.rowid IN (SELECT rowid FROM search_fts WHERE search_fts MATCH ?)')
            args.append(expr)
        elif words:
            backend += '+short-unicode-scan'
        for word in words:
            clauses.append('instr(text_fold,?) > 0')
            args.append(word)
        if author:
            clauses.append('(instr(author_fold,?) > 0 OR author_uid=?)')
            args.extend([author.casefold(), author])
        if duration == 'unknown':
            clauses.append('duration IS NULL')
        elif duration != 'all':
            lower, upper = DURATIONS[duration]
            clauses.append('duration >= ?')
            args.append(lower)
            if upper is not None:
                clauses.append('duration < ?')
                args.append(upper)
        if batch:
            clauses.append('EXISTS (SELECT 1 FROM json_each(items.item,\'$.batches\') WHERE value=?)')
            args.append(batch)
        if ids is not None:
            clauses.append('id IN (SELECT value FROM json_each(?))')
            args.append(json.dumps(ids))
        where = ' WHERE ' + ' AND '.join(clauses) if clauses else ''
        with self.connect() as db:
            db.execute('BEGIN')
            total = db.execute('SELECT count(*) FROM items' + where, args).fetchone()[0]
            rows = db.execute('SELECT item FROM items' + where + ' ORDER BY id LIMIT ? OFFSET ?',
                              args + [limit, offset]).fetchall()
            batches = [r[0] for r in db.execute(
                "SELECT DISTINCT value FROM items,json_each(items.item,'$.batches') ORDER BY value")]
        return {'items': [json.loads(r[0]) for r in rows], 'total': total,
                'backend': backend, 'batches': batches}


def _worker_ping(port):
    # Never use environment proxies for the loopback capability handshake.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open('http://127.0.0.1:%s/ping' % int(port), timeout=.5) as response:
        return json.loads(response.read(65537))


def _check_worker(manager, info):
    worker = getattr(manager, 'workers', {}).get(info['id'])
    tracked = worker is not None and worker.poll() is None
    # An unused port has no writer to negotiate with. An occupied port is normal
    # in the app: require the capability rather than treating presence as busy.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        if hasattr(socket, 'SO_EXCLUSIVEADDRUSE'):
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            probe.bind(('127.0.0.1', int(info['port'])))
            occupied = False
        except OSError:
            occupied = True
    if not occupied and not tracked:
        return
    try:
        ping = _worker_ping(info['port'])
    except (OSError, ValueError):
        ping = {}
    if (not isinstance(ping, dict) or ping.get('account') != info['id'] or
            ping.get('home') != str(manager.registry.home) or
            not isinstance(ping.get('features'), list) or
            bridge_ledger.FEATURE not in ping['features']):
        raise LibraryError('worker_restart_required',
                           '请重启旧版账号管理器和播放服务后重试本地批量操作', 409)


def bulk(manager, account, action, ids, confirm):
    if account == 'all':
        raise LibraryError('merged_read_only', 'Merged accounts are read-only', 409)
    if confirm is not True:
        raise LibraryError('confirmation_required', 'Local batch changes require confirm:true')
    if action not in ('recycle', 'exclude', 'restore'):
        raise LibraryError('invalid_action', 'Unsupported local action')
    with manager.lock, _LOCK, operation_lock(manager.registry.home), ExitStack() as stack:
        info, base = selected_accounts(manager.registry, account)[0]
        task = getattr(manager, 'task', {})
        if (task.get('state') in ('running', 'cancelling') and
                task.get('account') in (None, account)):
            raise LibraryError('task_busy', 'Wait for the account task to finish', 409)
        _check_worker(manager, info)
        data = base / 'douyin_data'
        stack.enter_context(bridge_ledger.lock_for(data / 'recycle.json'))
        index = LibraryIndex(base)
        found = index.search(ids=ids, limit=len(ids))['items']
        if len(found) != len(ids):
            raise LibraryError('unknown_item', 'Every selected ID must belong to this account', 404)
        recycle, exclude = _ledgers(data)
        changed = sum((r['id'] not in recycle if action == 'recycle' else
                       r['id'] not in exclude.get('hot', {}) if action == 'exclude' else
                       r['id'] in recycle or any(r['id'] in book for book in exclude.values()))
                      for r in found)
        if not changed:
            return {'ok': True, 'account': info['id'], 'action': action, 'changed': 0,
                    'local_only': True, 'rebuild_required': False}
        now = time.time()
        if action == 'recycle':
            for row in found:
                recycle.setdefault(row['id'], {'at': time.strftime('%Y-%m-%d %H:%M', time.localtime(now)),
                    'ts': int(now), 'reason': 'manual', 'msg': 'Local library batch recycle', 'src': 'library'})
            atomic_json(data / 'recycle.json', recycle)
        elif action == 'exclude':
            book = exclude.setdefault('hot', {})
            for row in found:
                book.setdefault(row['id'], {'at': time.strftime('%Y-%m-%d %H:%M', time.localtime(now)),
                                            'author': row['author'][:60], 'desc': row['desc'][:80]})
            atomic_json(data / 'exclude.json', exclude)
        else:
            # Restore clears recycling and exclusions from all category tabs.
            for aid in ids:
                recycle.pop(aid, None)
                for book in exclude.values():
                    book.pop(aid, None)
            atomic_json(data / 'recycle.json', recycle)
            atomic_json(data / 'exclude.json', exclude)
        return {'ok': True, 'account': info['id'], 'action': action, 'changed': changed,
                'local_only': True, 'rebuild_required': True}


EXPORT_FIELDS = ('account', 'account_name', 'id', 'author', 'desc', 'duration_ms', 'publish', 'sources', 'url')


def export_rows(rows, fmt):
    def value(row, key):
        v = row.get(key, '')
        return ', '.join(map(str, v)) if isinstance(v, list) else '' if v is None else str(v)

    def safe_csv(text):
        return "'" + text if text.lstrip().startswith(('=', '+', '-', '@', '\t', '\r', '\n')) or text.startswith(('\t', '\r', '\n')) else text

    if fmt == 'csv':
        output = io.StringIO(newline='')
        writer = csv.writer(output)
        writer.writerow(EXPORT_FIELDS)
        writer.writerows([[safe_csv(value(r, k)) for k in EXPORT_FIELDS] for r in rows])
        return '\ufeff' + output.getvalue(), 'text/csv; charset=utf-8'
    if fmt == 'markdown':
        def cell(text):
            text = html.escape(text, quote=True).replace('\r', ' ').replace('\n', ' ')
            return re.sub(r'([\\`*_{}\[\]()#+.!|>~-])', r'\\\1', text)
        lines = ['| ' + ' | '.join(EXPORT_FIELDS) + ' |', '| ' + ' | '.join(['---'] * len(EXPORT_FIELDS)) + ' |']
        lines.extend('| ' + ' | '.join(cell(value(r, k)) for k in EXPORT_FIELDS) + ' |' for r in rows)
        return '\n'.join(lines) + '\n', 'text/markdown; charset=utf-8'
    if fmt == 'html':
        head = '<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'; base-uri \'none\'; form-action \'none\'"><title>Bridge 本地库导出</title><style>body{font:14px system-ui}table{border-collapse:collapse}th,td{border:1px solid #bbb;padding:6px;text-align:left;white-space:pre-wrap}</style><body><h1>Bridge 本地库导出</h1><table><thead><tr>'
        labels = ('账号标识', '来源账号', '作品 ID', '作者', '作品描述', '时长（毫秒）', '发布时间', '所属库', '来源作品')
        head += ''.join('<th scope="col">' + label + '</th>' for label in labels) + '</tr></thead><tbody>'
        def cell(row, key):
            text = value(row, key)
            if key == 'url' and re.fullmatch(r'https://www\.douyin\.com/video/[0-9]+', text):
                return '<a href="' + html.escape(text, quote=True) + '" target="_blank" rel="noopener noreferrer">打开来源作品（' + html.escape(value(row, 'id')) + '）</a>'
            return html.escape(text, quote=True)
        content = ''.join('<tr>' + ''.join('<td>' + cell(r, k) + '</td>' for k in EXPORT_FIELDS) + '</tr>' for r in rows)
        return head + content + '</tbody></table></body></html>', 'text/html; charset=utf-8'
    raise LibraryError('invalid_format', 'Expected csv, markdown or html')


def rule_stats(base, rows):
    # Explicit path, never mutate process-global CATEGORIES / account environment.
    import douyin_lib as dl
    path = Path(base) / 'categories.json'
    if path.exists():
        raw = read_source(path, dict)
        if not isinstance(raw.get('categories', []), list):
            raise LibraryError('invalid_source', 'Invalid category rules', 409)
    rules = dl.load_categories(path)
    hits, counts = {}, Counter()
    for key, label, rule in rules:
        eligible = [dict(r, aweme_id=r['id']) for r in rows if not r['recycled'] and key not in r['excluded']]
        picked = dl._cat_hits(eligible, rule)
        hits[key] = {r['id'] for r in picked}
        counts.update(hits[key])
    return {'rules': [{'id': key, 'label': label, 'hits': len(hits[key]),
                       'unique_hits': sum(counts[aid] == 1 for aid in hits[key])} for key, label, _ in rules],
            'overlaps': [{'left': a, 'right': b, 'count': len(hits[a] & hits[b])}
                         for i, a in enumerate(hits) for b in list(hits)[i + 1:]],
            'matched': len(counts), 'overlap_items': sum(n > 1 for n in counts.values()),
            'total': len(rows)}
