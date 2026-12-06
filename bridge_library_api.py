"""Dispatch seam for an already authenticated manager server; no HTTP server here."""
from __future__ import annotations

import sqlite3
from urllib.parse import parse_qs, urlsplit

from bridge_library import (DURATIONS, LibraryError, LibraryIndex, bulk, export_rows,
                            rule_stats, selected_accounts)

ROUTES = {'/library/search': {'GET', 'POST'}, '/library/bulk': {'POST'},
          '/library/export': {'GET', 'POST'}, '/library/rules': {'GET', 'POST'}}


def _string(payload, key, default='', maximum=1000):
    value = payload.get(key, default)
    if not isinstance(value, str) or len(value) > maximum or '\x00' in value:
        raise LibraryError('invalid_' + key, f'{key} must be text of at most {maximum} characters')
    return value


def _integer(payload, key, default, lower, upper):
    value = payload.get(key, default)
    if type(value) is not int:
        if not isinstance(value, str) or not value.isascii() or not value.isdecimal():
            raise LibraryError('invalid_' + key, f'{key} must be an integer')
        value = int(value)
    if not lower <= value <= upper:
        raise LibraryError('invalid_' + key, f'{key} must be between {lower} and {upper}')
    return value


def _ids(payload):
    ids = payload.get('ids')
    if not isinstance(ids, list) or not 1 <= len(ids) <= 10000:
        raise LibraryError('invalid_ids', 'ids must contain 1–10000 strings')
    if any(not isinstance(aid, str) or not aid or len(aid) > 128 or '\x00' in aid for aid in ids):
        raise LibraryError('invalid_ids', 'Every ID must be a nonempty string of at most 128 characters')
    return list(dict.fromkeys(ids))


def _items(info, rows):
    return [dict(r, account=info['id'], account_name=str(info.get('name') or info['id'])) for r in rows]


def dispatch(manager, method, path, payload=None):
    """Return (JSON object, HTTP status), or None for routes owned by other modules.

    Caller MUST enforce manager origin/token authorization before calling this function.
    GET accepts URL query parameters; explicit payload values may not conflict with them.
    Account is mandatory and never defaults to registry.active.
    """
    route = urlsplit(path).path
    if route not in ROUTES:
        return None
    try:
        if method not in ROUTES[route]:
            raise LibraryError('method_not_allowed', 'Method is not supported for this route', 405)
        if payload is None:
            payload = {}
        if not isinstance(payload, dict):
            raise LibraryError('invalid_payload', 'Payload must be an object')
        values = dict(payload)
        for key, entries in parse_qs(urlsplit(path).query, keep_blank_values=True).items():
            if len(entries) != 1 or (key in values and values[key] != entries[0]):
                raise LibraryError('ambiguous_parameter', 'Repeated or conflicting parameters')
            values[key] = entries[0]
        account = _string(values, 'account', maximum=64)
        if route == '/library/bulk':
            return bulk(manager, account, _string(values, 'action'), _ids(values), values.get('confirm')), 200
        scopes = selected_accounts(manager.registry, account)
        if route == '/library/search':
            q = _string(values, 'q')
            author = _string(values, 'author')
            batch = _string(values, 'batch')
            duration = _string(values, 'duration', 'all')
            if duration not in DURATIONS:
                raise LibraryError('invalid_duration', 'Unknown duration range')
            offset = _integer(values, 'offset', 0, 0, 10000000)
            limit = _integer(values, 'limit', 100, 1, 1000)
            total, rows, backends, batches = 0, [], set(), set()
            # Deterministic global order is (account ID, item ID), including tied IDs.
            remaining_offset = offset
            for info, base in sorted(scopes, key=lambda pair: pair[0]['id']):
                result = LibraryIndex(base).search(q, author, duration, batch,
                                                   remaining_offset, max(1, limit - len(rows)))
                total += result['total']
                backends.add(result['backend'])
                batches.update(result['batches'])
                remaining_offset = max(0, remaining_offset - result['total'])
                if len(rows) < limit:
                    rows.extend(_items(info, result['items'])[:limit - len(rows)])
            return {'ok': True, 'items': rows, 'total': total,
                    'backend': ','.join(sorted(backends)) or 'empty',
                    'batches': sorted(batches)}, 200
        if route == '/library/export':
            selections = values.get('selections')
            if selections is not None:
                if 'ids' in values or not isinstance(selections, list) or not 1 <= len(selections) <= 10000:
                    raise LibraryError('invalid_selections', 'Provide 1–10000 account/id selections without ids')
                wanted = {}
                allowed = {info['id'] for info, _ in scopes}
                for selection in selections:
                    if not isinstance(selection, dict) or set(selection) != {'account', 'id'}:
                        raise LibraryError('invalid_selections', 'Every selection requires exactly account and id')
                    source = _string(selection, 'account', maximum=64)
                    aid = _ids({'ids': [selection['id']]})[0]
                    if source not in allowed:
                        raise LibraryError('unknown_account', 'Selection account is outside the requested scope', 404)
                    wanted.setdefault(source, set()).add(aid)
            else:
                if account == 'all':
                    raise LibraryError('selections_required', 'Merged export requires account/id selections')
                wanted = {account: set(_ids(values))}
            fmt = _string(values, 'format', 'csv')
            if fmt not in ('csv', 'markdown', 'html'):
                raise LibraryError('invalid_format', 'Expected csv, markdown or html')
            rows = []
            for info, base in sorted(scopes, key=lambda pair: pair[0]['id']):
                ids = wanted.get(info['id'])
                if not ids:
                    continue
                result = LibraryIndex(base).search(ids=sorted(ids), limit=-1)
                if {r['id'] for r in result['items']} != ids:
                    raise LibraryError('unknown_item', 'An export ID does not belong to its selected account', 404)
                rows.extend(_items(info, result['items']))
            content, mime = export_rows(rows, fmt)
            return {'ok': True, 'content': content, 'filename': 'bridge-library.' + ('md' if fmt == 'markdown' else fmt),
                    'mime': mime}, 200
        accounts = []
        for info, base in scopes:
            rows = LibraryIndex(base).search(limit=-1)['items']
            accounts.append({'account': info['id'], 'account_name': info.get('name', info['id']),
                             **rule_stats(base, rows)})
        rules, overlaps = [], []
        for stats in accounts:
            source = {key: stats[key] for key in ('account', 'account_name')}
            labels = {rule['id']: rule['label'] for rule in stats['rules']}
            rules.extend(dict(rule, **source) for rule in stats['rules'])
            overlaps.extend(dict(pair, **source, left_label=labels[pair['left']],
                                 right_label=labels[pair['right']]) for pair in stats['overlaps'])
        return {'ok': True, 'accounts': accounts, 'rules': rules, 'overlaps': overlaps}, 200
    except LibraryError as exc:
        return {'ok': False, 'error': exc.code, 'message': str(exc)}, exc.status
    except (ValueError, TypeError, KeyError):
        return {'ok': False, 'error': 'invalid_local_state',
                'message': 'Invalid local account or rule data; originals preserved'}, 409
    except RuntimeError:
        return {'ok': False, 'error': 'local_busy', 'message': 'A local account operation is busy; retry later'}, 409
    except (OSError, sqlite3.Error):
        return {'ok': False, 'error': 'local_storage',
                'message': 'Local library storage is unavailable; originals preserved'}, 503
