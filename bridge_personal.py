"""Account-scoped personal state and portable snapshots for the manager service."""
import hashlib
import json
import math
import os
from pathlib import Path
import re
import tempfile
import time
import uuid
from urllib.parse import urlsplit

from bridge_accounts import operation_lock
from bridge_categories import WORDS, NUMS, ID_RE
from bridge_ledger import lock_for
from bridge_security import media_url

ROUTES = {'/personal/load', '/personal/save', '/personal/backup', '/personal/restore'}
MAX_SAVE_BODY = 4 * 1024 * 1024
MAX_CONTROL_BODY = 32 * 1024
MAX_BACKUP_BYTES = 128 * 1024 * 1024
STATE = 'douyin_data/personal.json'
JOURNAL = 'douyin_data/.personal-restore.json'
FILES = ('categories.json', 'douyin_data/favorites.json', 'douyin_data/likes.json',
         'douyin_data/exclude.json', 'douyin_data/recycle.json')
COLLECTIONS = FILES[1:3]


class PersonalError(ValueError):
    def __init__(self, code, status=400, **details):
        super().__init__(code)
        self.code, self.status, self.details = code, status, details


def _require(condition):
    if not condition:
        raise ValueError('schema')


def _object(value, allowed):
    _require(isinstance(value, dict) and value.keys() <= allowed)
    return value


def _text(value, limit=4096):
    return isinstance(value, str) and len(value) <= limit and '\x00' not in value


def _id(value):
    return _text(value, 128) and bool(value) and value == value.strip()


def _number(value, low=0, high=2**53 - 1):
    return type(value) in (int, float) and low <= value <= high and math.isfinite(value)


def _settings(settings):
    validators = {
        'theme': lambda v: v in ('dark', 'light', 'auto'),
        'columns': lambda v: type(v) is int and 0 <= v <= 12,
        'settingsWide': _toggle,
        'sidebarCollapsed': _toggle,
        'volume': lambda v: isinstance(v, dict) and v.keys() == {'v', 'm'}
        and _number(v['v'], 0, 1) and type(v['m']) is bool,
        'rotation': lambda v: isinstance(v, dict)
        and all(_id(k) and type(angle) is int and angle in (90, 180, 270)
                for k, angle in v.items()),
    }
    _object(settings, validators.keys())
    _require(all(value is None or validators[key](value) for key, value in settings.items()))


def _toggle(value):
    return type(value) is bool or (type(value) is int and value in (0, 1))


def _personal(value):
    _object(value, {'clips', 'history', 'settings', 'following', 'progress', 'bookmarks'})
    if 'bookmarks' in value:
        _require(isinstance(value['bookmarks'], dict))
        for ident, marks in value['bookmarks'].items():
            _require(_id(ident) and isinstance(marks, list))
            seen = set()
            for mark in marks:
                _object(mark, {'id', 'time', 'note'})
                mark_id = mark.get('id')
                _require(_id(mark_id) and mark_id not in seen
                         and _number(mark.get('time')) and _text(mark.get('note'), 240))
                seen.add(mark_id)
    if 'clips' in value:
        clips = _object(value['clips'], {'version', 'folders', 'items'})
        _require(type(clips.get('version')) is int and clips['version'] == 2)
        folders = clips.get('folders')
        _require(isinstance(folders, list) and len(folders) == 1)
        folder = _object(folders[0], {'id', 'name', 'order', 'createdAt'})
        _require(folder.get('id') == 'one' and _text(folder.get('name'), 128)
                 and _number(folder.get('order')) and _number(folder.get('createdAt')))
        _validate_entries(clips.get('items'), 'vid', 'addedAt', {'folderId'})
        _require(all(item.get('folderId') == 'one' for item in clips['items']))
    if 'history' in value:
        _validate_entries(value['history'], 'id', 't', set(), repeat_id=True)
    if 'progress' in value:
        _require(isinstance(value['progress'], dict))
        for ident, entry in value['progress'].items():
            _object(entry, {'position', 'duration'})
            duration = entry.get('duration')
            _require(_id(ident) and _number(duration, 3)
                     and _number(entry.get('position'), 3, duration))
    if 'settings' in value:
        _settings(value['settings'])
    if 'following' in value:
        _require(isinstance(value['following'], list) and all(_id(uid) for uid in value['following']))
    _require(len(_encode(value)) <= MAX_SAVE_BODY)
    return value


def _validate_entries(items, key, timestamp, extra, repeat_id=False):
    _require(isinstance(items, list))
    seen = set()
    for item in items:
        _object(item, {key, timestamp} | extra)
        ident, when = item.get(key), item.get(timestamp)
        _require(_id(ident) and _number(when))
        unique = (ident, when) if repeat_id else ident
        _require(unique not in seen)
        seen.add(unique)


def _encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(',', ':'),
                      sort_keys=True).encode('utf-8')


def _decode(raw):
    return json.loads(raw.decode('utf-8'))


def _safe_path(path):
    if path.resolve() != path or path.is_symlink():
        raise PersonalError('unsafe_path', 409)
    return path


def _read(path, limit=MAX_BACKUP_BYTES):
    _safe_path(path)
    if not path.is_file():
        if path.exists():
            raise ValueError('expected a regular file')
        return None
    try:
        with path.open('rb') as stream:
            raw = stream.read(limit + 1)
    except FileNotFoundError:
        # Atomic replacement or a restore can remove a previously present file.
        return None
    _require(len(raw) <= limit)
    return raw


def _replace(source, target):
    # Windows readers can briefly hold the old file without delete sharing.
    for attempt in range(4):
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if attempt == 3:
                raise
            time.sleep(.02 * (2 ** attempt))


def _write(path, raw):
    _safe_path(path)
    if raw is None:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix='.personal-', suffix='.tmp')
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        _replace(temp, path)
    finally:
        Path(temp).unlink(missing_ok=True)


def _state(raw):
    if raw is None:
        return {'data': None, 'revision': 0}
    value = _object(_decode(raw), {'data', 'revision'})
    revision = value['revision']
    _require(type(revision) is int and 0 < revision < 2**53 - 1)
    if value['data'] is not None:
        _personal(value['data'])
    return value


def _categories(value):
    _require(isinstance(value, dict) and isinstance(value.get('categories'), list))
    result = {key: value[key] for key in ('_doc', '_usage') if key in value and _text(value[key])}
    rows, seen = [], set()
    for row in value['categories']:
        _require(isinstance(row, dict) and _text(row.get('id'), 32) and ID_RE.fullmatch(row['id'])
                 and row['id'] not in seen)
        seen.add(row['id'])
        clean = {'id': row['id']}
        for key in ('label', 'hint', 'why'):
            if key in row:
                _require(_text(row[key]))
                clean[key] = row[key]
        for key in WORDS:
            if row.get(key) is not None:
                _require(isinstance(row[key], list) and all(_text(word) for word in row[key]))
                clean[key] = row[key]
        for key in NUMS:
            if row.get(key) is not None:
                _require(type(row[key]) is int and _number(row[key], -100000, 100000))
                clean[key] = row[key]
        rows.append(clean)
    return result | {'categories': rows}


def _collection(value):
    _require(isinstance(value, list))
    rows = []
    for row in value:
        _require(isinstance(row, dict) and re.fullmatch(r'[0-9]{1,24}', str(row.get('aweme_id', ''))))
        aid = row['aweme_id']
        clean = {'aweme_id': aid}
        for key in ('desc', 'author', 'publish', 'collect_window', 'like_window',
                    'media_kind', 'kind', 'media_type'):
            if key in row:
                _require(row[key] is None or _text(row[key], 32768))
                clean[key] = row[key]
        for key in ('seq', 'create_time', 'duration_ms', 'digg', 'collect_year', 'like_year'):
            if key in row:
                # Incremental imports prepend rows using negative sequence numbers.
                _require(row[key] is None or _number(row[key], 1 - 2**53 if key == 'seq' else -1))
                clean[key] = row[key]
        for key in ('collect_confident', 'like_confident', 'is_live', 'is_live_photo', 'is_image'):
            if key in row:
                _require(type(row[key]) is bool)
                clean[key] = row[key]
        for key in ('author_uid', 'aweme_type'):
            if key in row:
                _require(row[key] is None or re.fullmatch(r'[0-9]{0,32}', str(row[key])))
                clean[key] = row[key]
        info = row.get('image_post_info')
        if row.get('images') or (isinstance(info, dict) and info.get('images')):
            clean['is_image'] = True
        if 'url' in row:
            clean['url'] = 'https://www.douyin.com/video/' + str(aid)
        if 'cover' in row:
            try:
                cover = urlsplit(media_url(row['cover']))
                clean['cover'] = cover._replace(query='', fragment='').geturl()
            except (ValueError, TypeError, AttributeError):
                clean['cover'] = ''
        rows.append(clean)
    return rows


def _ledger(value, fields):
    _require(isinstance(value, dict))
    clean = {}
    for ident, row in value.items():
        _require(_id(ident) and isinstance(row, dict))
        entry = {key: row[key] for key in fields if key in row}
        _require(all(_number(v) if k == 'ts' else _text(v) for k, v in entry.items()))
        clean[ident] = entry
    return clean


def _library_file(name, value):
    if value is None:
        return None
    if name == FILES[0]:
        return _categories(value)
    if name in COLLECTIONS:
        return _collection(value)
    if name == FILES[3]:
        _require(isinstance(value, dict) and all(_id(key) for key in value))
        return {key: _ledger(book, ('at', 'author', 'desc')) for key, book in value.items()}
    return _ledger(value, ('at', 'ts', 'reason', 'msg', 'src'))


def _snapshot(account, identity, state, originals):
    files = {}
    for name in FILES:
        raw = originals[name]
        value = _decode(raw) if raw is not None else None
        _require(raw is None or value is not None)
        files[name] = _library_file(name, value)
    return {'format': 'localbox-personal', 'version': 1, 'account': account,
            'identity': identity, 'data': state['data'], 'files': files}


def _archive(snapshot):
    return {'snapshot': snapshot, 'sha256': hashlib.sha256(_encode(snapshot)).hexdigest()}


def _parse_backup(raw, account, identity):
    try:
        value = _object(_decode(raw), {'snapshot', 'sha256'})
        snapshot = _object(value['snapshot'], {'format', 'version', 'account', 'identity', 'data', 'files'})
        _require(snapshot['format'] == 'localbox-personal' and type(snapshot['version']) is int
                 and snapshot['version'] == 1
                 and hashlib.sha256(_encode(snapshot)).hexdigest() == value['sha256'])
        source, binding = snapshot['account'], snapshot['identity']
        _require(isinstance(source, str) and re.fullmatch(r'legacy|[a-f0-9]{32}', source))
        _require(binding is None or (isinstance(binding, str) and re.fullmatch(r'[a-f0-9]{64}', binding)))
        if (source != account and (identity is None or binding != identity)) or (
                source == account and identity is not None and binding is not None and binding != identity):
            raise PersonalError('backup_account_mismatch', 409)
        if snapshot['data'] is not None:
            _personal(snapshot['data'])
        files = snapshot['files']
        _require(isinstance(files, dict) and files.keys() == set(FILES))
        _require(all(_library_file(name, item) == item for name, item in files.items()))
        return snapshot
    except PersonalError:
        raise
    except (ValueError, KeyError, TypeError, RecursionError, OverflowError) as exc:
        raise PersonalError('invalid_backup') from exc


def _backup(base, snapshot, prefix='backup'):
    path = base / 'douyin_data' / 'personal-backups' / f'{prefix}-{uuid.uuid4().hex}.json'
    raw = _encode(_archive(snapshot))
    _require(len(raw) <= MAX_BACKUP_BYTES)
    _write(path, raw)
    return str(path)


def _targets(base, account, snapshot, revision):
    files = snapshot['files']
    result = {name: None if value is None else _encode(value) for name, value in files.items()}
    for name in COLLECTIONS:
        rows = files[name]
        result[name + 'l'] = None if rows is None else b''.join(_encode(row) + b'\n' for row in rows)
    # An unregistered legacy scope can be discovered solely from these source files.
    if account == 'legacy' and all(files[name] is None for name in COLLECTIONS):
        for name in COLLECTIONS:
            if (base / name).exists():
                result[name], result[name + 'l'] = b'[]', b''
    result[STATE] = _encode({'data': snapshot['data'] or {}, 'revision': revision})
    return result


def _publish(base, targets):
    for name, raw in targets.items():
        _write(base / name, raw)


def _recover(base, account, identity):
    raw = _read(base / JOURNAL, MAX_BACKUP_BYTES + 128)
    if raw is not None:
        journal = _object(_decode(raw), {'revision', 'backup'})
        snapshot = _parse_backup(_encode(journal['backup']), account, identity)
        revision = journal['revision']
        _require(type(revision) is int and 0 < revision < 2**53 - 1)
        _publish(base, _targets(base, account, snapshot, revision))
        _write(base / JOURNAL, None)


def _scope(registry, account):
    if not isinstance(account, str) or not re.fullmatch(r'legacy|[a-f0-9]{32}', account):
        raise PersonalError('invalid_account')
    state = registry.load()
    info = next((row for row in state['accounts'] if row['id'] == account), None)
    if info is None and (account != 'legacy' or state['accounts']):
        raise PersonalError('unknown_account', 404)
    base = _safe_path(registry.base(account))
    _safe_path(base / 'douyin_data')
    uid = info.get('identity') if info is not None else None
    identity = hashlib.sha256(f'localbox-personal:{uid}'.encode()).hexdigest() if uid else None
    return base, identity


def recover_pending(registry):
    """Finish interrupted restores before the manager starts workers or maintenance."""
    accounts = registry.load()['accounts'] or [{'id': 'legacy'}]
    for row in accounts:
        account = row['id']
        base = registry.base(account)
        journal = base / JOURNAL
        if journal.exists():
            base, identity = _scope(registry, account)
            with operation_lock(registry.home), lock_for(base / STATE):
                _recover(base, account, identity)


def _restore_path(value):
    if not _text(value, 4096) or not value or value.startswith(('//', '\\\\')):
        raise PersonalError('invalid_backup_path')
    path = Path(value)
    if not path.is_absolute() or '..' in path.parts or path.suffix.lower() != '.json':
        raise PersonalError('invalid_backup_path')
    return path


def _backup_or_restore(route, base, account, identity, payload):
    incoming = None
    if route == '/personal/restore':
        try:
            raw = _read(_restore_path(payload.get('path')))
        except (ValueError, OSError) as exc:
            if isinstance(exc, PersonalError):
                raise
            raise PersonalError('invalid_backup') from exc
        if raw is None:
            raise PersonalError('backup_not_found', 404)
        incoming = _parse_backup(raw, account, identity)
    names = (*FILES, STATE)
    if incoming is not None:
        names += tuple(name + 'l' for name in COLLECTIONS)
    originals = {name: _read(base / name) for name in names}
    current = _state(originals[STATE])
    snapshot = _snapshot(account, identity, current, originals)
    if incoming is None:
        return {'ok': True, 'path': _backup(base, snapshot)}

    revision = current['revision'] + 1
    _require(revision < 2**53 - 1)
    targets = _targets(base, account, incoming, revision)
    before = _backup(base, snapshot, 'before-restore')
    journal = {'revision': revision, 'backup': _archive(incoming)}
    # The published journal allows an interrupted commit to be replayed after restart.
    _write(base / JOURNAL, _encode(journal))
    changed = {}
    try:
        for name, raw in targets.items():
            if raw != originals[name]:
                _write(base / name, raw)
                changed[name] = originals[name]
        _write(base / JOURNAL, None)
    except OSError as exc:
        try:
            _publish(base, dict(reversed(tuple(changed.items()))))
            _write(base / JOURNAL, None)
        except OSError:
            raise PersonalError('restore_pending', 503, backupPath=before) from exc
        raise PersonalError('restore_failed', 503, backupPath=before) from exc
    return {'ok': True, 'revision': revision, 'backupPath': before,
            'rebuildRequired': any(name in changed for name in FILES)}


def dispatch(manager, method, path, payload=None):
    """Handle personal routes after the account handler verifies the capability."""
    url = urlsplit(path)
    route = url.path
    if route not in ROUTES:
        return None
    if method != 'POST':
        return {'ok': False, 'error': 'method_not_allowed'}, 405
    try:
        fields = {'/personal/save': {'data', 'revision'}, '/personal/restore': {'path'}}
        _require(not url.query and isinstance(payload, dict)
                 and payload.keys() == {'account'} | fields.get(route, set()))
        registry = manager.registry
        account = payload['account']
        base, identity = _scope(registry, account)
        state_path = base / STATE
        journal = base / JOURNAL
        if route in ('/personal/load', '/personal/save') and journal.exists():
            with operation_lock(registry.home), lock_for(state_path):
                _recover(base, account, identity)
        if route == '/personal/load':
            return {'ok': True, **_state(_read(state_path, MAX_SAVE_BODY + 128))}, 200
        if route == '/personal/save':
            data = _personal(payload['data'])
            revision = payload['revision']
            _require(type(revision) is int and 0 <= revision < 2**53 - 2)
            with lock_for(state_path):
                if journal.exists():
                    raise PersonalError('restore_pending', 503)
                current = _state(_read(state_path, MAX_SAVE_BODY + 128))
                if revision != current['revision']:
                    raise PersonalError('revision_conflict', 409, revision=current['revision'])
                _write(state_path, _encode({'data': data, 'revision': revision + 1}))
            return {'ok': True, 'revision': revision + 1}, 200
        with operation_lock(registry.home), lock_for(state_path):
            _recover(base, account, identity)
            return _backup_or_restore(route, base, account, identity, payload), 200
    except PersonalError as exc:
        return {'ok': False, 'error': exc.code, **exc.details}, exc.status
    except RuntimeError:
        return {'ok': False, 'error': 'local_busy'}, 409
    except OSError:
        return {'ok': False, 'error': 'local_storage'}, 503
    except (ValueError, TypeError, KeyError, RecursionError, OverflowError):
        return {'ok': False, 'error': 'invalid_data'}, 400
