"""Account-scoped playback positions for the authenticated manager boundary.

The HTTP caller must authenticate before dispatch. GET never creates or rewrites
files. This ledger is independent of collections, resolver caches and credentials.
"""
import json
import math
import os
from pathlib import Path
import re
import tempfile
import threading
import time
from urllib.parse import parse_qs, urlsplit

MAX_ENTRIES = 512
MAX_BYTES = 256 * 1024
MAX_AGE = 30 * 86400
MAX_DURATION = 7 * 86400
_LOCK = threading.RLock()


def _number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError('invalid position or duration')
    if not math.isfinite(value):
        raise ValueError('invalid position or duration')
    return float(value)


def resumable(position, duration):
    return duration > 0 and 5 <= position < duration - max(5, duration * .02)


def _read_text(path):
    try:
        with path.open('rb') as stream:
            raw = stream.read(MAX_BYTES + 1)
        return raw.decode('utf-8') if len(raw) <= MAX_BYTES else ''
    except (FileNotFoundError, UnicodeError):
        return ''


def _read(path, now, raw=None):
    try:
        data = json.loads(_read_text(path) if raw is None else raw)
    except (ValueError, UnicodeError, RecursionError):
        return {}
    if not isinstance(data, dict) or data.get('version') != 1:
        return {}
    entries = data.get('entries')
    if not isinstance(entries, dict):
        return {}
    clean = {}
    for aid, item in entries.items():
        try:
            if not isinstance(aid, str) or not re.fullmatch(r'[0-9]{1,32}', aid) or not isinstance(item, dict):
                continue
            p, d, at = (_number(item[k]) for k in ('position', 'duration', 'updated_at'))
            if not (0 <= now - at < MAX_AGE and 0 < d <= MAX_DURATION and resumable(p, d)):
                continue
            clean[aid] = dict(position=p, duration=d, updated_at=at)
        except (ValueError, KeyError, OverflowError):
            continue
    return dict(sorted(clean.items(), key=lambda pair: pair[1]['updated_at'])[-MAX_ENTRIES:])


def _write(path, entries):
    path.parent.mkdir(parents=True, exist_ok=True)
    name = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent,
                                         prefix='.playback-', suffix='.tmp', delete=False) as stream:
            name = stream.name
            json.dump({'version': 1, 'entries': entries}, stream, separators=(',', ':'), allow_nan=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        if name:
            Path(name).unlink(missing_ok=True)


def dispatch(manager, method, path, payload=None):
    """Return (JSON dict, status), or None for another manager route.

    GET /playback/state?account=...&id=...
    POST /playback/state {account, id, position, duration}
    Authentication belongs to the manager HTTP handler, before this function.
    """
    parsed = urlsplit(path)
    if parsed.path != '/playback/state':
        return None
    if method not in ('GET', 'POST'):
        return {'ok': False, 'err': 'method'}, 405
    try:
        if method == 'GET':
            query = parse_qs(parsed.query, max_num_fields=8, keep_blank_values=True)
            if any(len(values) != 1 for values in query.values()):
                raise ValueError('duplicate query')
            data = {key: value[0] for key, value in query.items()}
        else:
            data = payload
        if not isinstance(data, dict):
            raise ValueError('body')
        account, aid = data.get('account'), data.get('id')
        if not isinstance(account, str) or not re.fullmatch(r'legacy|[a-f0-9]{32}', account):
            raise ValueError('account')
        if not isinstance(aid, str) or not re.fullmatch(r'[0-9]{1,32}', aid):
            raise ValueError('id')
        if not manager.registry.account(account):
            return {'ok': False, 'err': 'account not found'}, 404
        ledger = Path(manager.registry.base(account)) / 'douyin_data' / 'playback-state.json'
        if method == 'POST':
            position, duration = _number(data.get('position')), _number(data.get('duration'))
            if not (0 <= position <= duration <= MAX_DURATION) or duration <= 0:
                raise ValueError('position or duration')
        from bridge_paths import local_call
        with _LOCK:
            now = time.time()
            raw = _read_text(ledger)
            request = dict(id=aid, now=now, raw=raw, limit=MAX_ENTRIES)
            if method == 'POST':
                request['update'] = dict(position=position, duration=duration)
            result = local_call('playback', request)
            if result is not None:
                if method == 'POST':
                    _write(ledger, result['entries'])
                return {'ok': True, 'account': account, 'id': aid, 'state': result['state']}, 200
            entries = _read(ledger, now, raw)
            if method == 'POST':
                entries.pop(aid, None)
                if resumable(position, duration):
                    entries[aid] = dict(position=position, duration=duration, updated_at=now)
                entries = dict(sorted(entries.items(), key=lambda pair: pair[1]['updated_at'])[-MAX_ENTRIES:])
                _write(ledger, entries)
            state = entries.get(aid)
        return {'ok': True, 'account': account, 'id': aid, 'state': state}, 200
    except (ValueError, TypeError, OverflowError):
        return {'ok': False, 'err': 'invalid playback state'}, 400
    except OSError:
        return {'ok': False, 'err': 'playback state unavailable'}, 503
