"""Account-scoped daily scheduling and conservative, non-destructive health checks."""
from __future__ import annotations

import copy
from datetime import datetime
import json
import math
import re
import subprocess
import sys
import threading
import time
from urllib.parse import parse_qs, urlsplit

from bridge_accounts import atomic_json, operation_lock, read_json
from bridge_paths import ROOT

MAX_SAMPLES = 20
DEFAULT_SAMPLES = 20
AUTO_SAMPLES = 5
SAMPLE_INTERVAL = 2.0
# Exact operation_lock failure emitted by the current Manager._run catch path.
LOCK_BUSY_MESSAGE = '已有登录、同步或切换任务，请等待完成或取消后重试'
START_BUSY_MESSAGE = '已有任务正在进行，请先取消或等待完成'
_SERVICE_LOCK = threading.RLock()
# bridge_play's generic 'gone' includes missing media, so require remote evidence.
DEFINITIVE_REASONS = {
    'status_self_see': 'private', 'private': 'private',
    'aweme_private': 'private', 'aweme_deleted': 'gone', 'deleted': 'gone',
}


def _safe_read(path, fallback):
    value = read_json(path, fallback)
    if not isinstance(value, type(fallback)):
        raise ValueError('Invalid maintenance data; existing file preserved')
    return value


def _resolve(manager, account, item):
    """Isolate module globals/credentials by account; never use playback's recycle route."""
    script = '''import json, bridge_play
try:
    r = bridge_play.resolve(__import__('sys').argv[1], use_cache=False)
    out = {'ok': bool(r.get('ok'))}
except Exception as e:
    out = {'ok': False, 'reason': getattr(e, 'reason', ''), 'err': getattr(e, 'kind', 'unknown')}
print(json.dumps(out))
'''
    result = subprocess.run(
        [sys.executable, '-B', '-c', script, item], cwd=ROOT,
        env=manager.registry.env(account), capture_output=True, timeout=25,
        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    if result.returncode:
        return {'ok': False, 'err': 'resolver_failed'}
    return json.loads(result.stdout.decode('utf-8').strip().splitlines()[-1])


def classify(result):
    """Only explicit removal/privacy evidence is definitive. Errors remain unknown."""
    if not isinstance(result, dict):
        return 'unknown'
    if result.get('ok') is True:
        return 'available'
    return DEFINITIVE_REASONS.get(str(result.get('reason', '')), 'unknown')


class Maintenance:
    def __init__(self, manager, *, clock=None, resolver=None, interval=SAMPLE_INTERVAL):
        self.manager = manager
        self.clock = clock or datetime.now
        self.resolver = resolver or (lambda account, item: _resolve(manager, account, item))
        self.interval = max(SAMPLE_INTERVAL, interval)
        self.path = manager.registry.home / '.bridge-maintenance.json'
        self.lock = threading.RLock()
        self.stopped = threading.Event()
        self.thread = None
        self.health_thread = None
        self.health_cancel = threading.Event()
        self.health = {'state': 'idle'}
        self.error = None
        self.last_sample_at = None
        self.state = _safe_read(self.path, {'version': 1, 'accounts': {}, 'notifications': []})
        if (self.state.get('version') != 1 or not isinstance(self.state.get('accounts'), dict)
                or not isinstance(self.state.get('notifications'), list)):
            raise ValueError('Invalid maintenance settings; existing file preserved')
        for aid, value in self.state['accounts'].items():
            if (not isinstance(aid, str) or not isinstance(value, dict)
                    or type(value.get('enabled')) is not bool
                    or type(value.get('health_enabled')) is not bool
                    or not isinstance(value.get('daily_time'), str)
                    or not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d', value['daily_time'])):
                raise ValueError('Invalid saved maintenance settings; file preserved')
            for key in ('first_seen_date', 'last_run_date', 'last_health_date'):
                date = value.get(key)
                if date is None and key != 'first_seen_date':
                    continue
                if not isinstance(date, str) or datetime.strptime(date, '%Y-%m-%d').strftime('%Y-%m-%d') != date:
                    raise ValueError('Invalid maintenance date; file preserved')
            value.setdefault('last_health_date', None)

    def _save(self):
        atomic_json(self.path, self.state)

    def _account(self, aid):
        if not isinstance(aid, str) or not aid:
            raise ValueError('An explicit account is required')
        account = self.manager.registry.account(aid)
        if account is None:
            raise ValueError('Unknown account')
        return account

    def _settings(self, aid):
        self._account(aid)
        if aid not in self.state['accounts']:
            self.state['accounts'][aid] = {
                'enabled': True, 'daily_time': '09:00', 'health_enabled': False,
                'first_seen_date': self.clock().date().isoformat(), 'last_run_date': None,
                'last_health_date': None,
            }
            try:
                self._save()
            except Exception:
                del self.state['accounts'][aid]
                raise
        return self.state['accounts'][aid]

    @staticmethod
    def _public_settings(value):
        # Run matching/baseline IDs are internal evidence, not UI progress data.
        return copy.deepcopy({k: v for k, v in value.items() if k != 'scheduled_run'})

    def settings(self, aid, payload=None):
        with self.lock:
            if payload is not None:
                if set(payload) - {'account', 'enabled', 'daily_time', 'health_enabled'}:
                    raise ValueError('Unknown settings field')
                for key in ('enabled', 'health_enabled'):
                    if key in payload and type(payload[key]) is not bool:
                        raise ValueError(key + ' must be boolean')
                if 'daily_time' in payload and (not isinstance(payload['daily_time'], str)
                        or not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d', payload['daily_time'])):
                    raise ValueError('daily_time must be HH:MM')
            value = self._settings(aid)
            if payload is not None:
                previous = copy.deepcopy(value)
                value.update({k: payload[k] for k in ('enabled', 'daily_time', 'health_enabled') if k in payload})
                try:
                    self._save()
                except Exception:
                    self.state['accounts'][aid] = previous
                    raise
            return {'ok': True, 'account': aid, **self._public_settings(value)}

    def _busy(self):
        manager = self.manager
        return ((manager.thread is not None and manager.thread.is_alive())
                or manager.task.get('state') in ('running', 'cancelling'))

    @staticmethod
    def _lock_busy(task):
        # Manager currently exposes the exact operation_lock message, without a
        # code. Match it exactly, never substrings such as 'busy' in remote errors.
        return (task.get('code') in ('lock_busy', 'busy')
                or (not task.get('code') and task.get('message') == LOCK_BUSY_MESSAGE))

    def _observe(self, aid, settings):
        run = settings.get('scheduled_run')
        if not isinstance(run, dict) or run.get('observed'):
            return
        with self.manager.lock:
            task = dict(self.manager.task)
            if task.get('id') == run.get('id') and self._busy():
                return
            self._record_outcome(aid, settings, run, task)

    def _record_outcome(self, aid, settings, run, task):
        # Called with Manager lock held: a newer worker cannot replace evidence
        # between matching the scheduled task ID and reading its counters.
        previous = copy.deepcopy(self.state)
        try:
            if task.get('id') != run.get('id') or task.get('account') != aid:
                # Replaced/missing terminal evidence cannot justify retry or toast.
                run.update(observed=True, outcome='unobserved')
            elif task.get('state') == 'failed' and self._lock_busy(task):
                if settings.get('last_run_date') == run['date']:
                    settings['last_run_date'] = run.get('previous_date')
                run.update(observed=True, outcome='lock_busy')
            else:
                outcome = task.get('state')
                run.update(observed=True, outcome=outcome if outcome in
                           ('complete', 'failed', 'cancelled') else 'unobserved')
                if outcome == 'complete':
                    detail = _safe_read(self.manager.registry.base(aid) / 'douyin_data' / 'account-sync.json', {})
                    # Real incremental worker counts are additions per collection.
                    # Never consume a previous run's completed counters.
                    if (detail.get('state') == 'complete' and detail.get('mode') == 'incremental'
                            and detail.get('run') and detail.get('run') != run.get('previous_sync_run')):
                        counts = detail.get('counts', {})
                        count = sum(counts.get(k, 0) for k in ('favorites', 'likes')
                                    if type(counts.get(k)) is int and counts[k] > 0) if isinstance(counts, dict) else 0
                        if count > 0:
                            self._notify(aid, run['id'], run['date'], count)
            self._save()  # outcome + notification commit together, replay-safe
        except Exception:
            self.state = previous
            raise

    def tick(self):
        """Observe accepted runs before dispatching; only lock contention retries."""
        with self.lock:
            now = self.clock()
            today = now.date().isoformat()
            accounts = self.manager.registry.load()['accounts']
            for account in accounts:
                aid = account['id']
                self._observe(aid, self._settings(aid))
            if self.stopped.is_set() or self._busy() or (self.health_thread and self.health_thread.is_alive()):
                return
            for account in accounts:
                aid = account['id']
                settings = self._settings(aid)
                if (not account.get('identity') or today <= settings['first_seen_date']
                        or now.strftime('%H:%M') < settings['daily_time']):
                    continue
                sync_due = settings['enabled'] and (not settings.get('last_run_date')
                                                     or today > settings['last_run_date'])
                if sync_due:
                    with self.manager.lock:
                        if self._busy():
                            return
                        try:
                            with operation_lock(self.manager.registry.home):
                                pass
                        except RuntimeError:
                            return
                        prior = _safe_read(self.manager.registry.base(aid) / 'douyin_data' / 'account-sync.json', {})
                        previous = copy.deepcopy(settings)
                        settings['last_run_date'] = today
                        try:
                            self._save()  # reserve before launch; never replay on crash
                        except Exception:
                            settings.clear()
                            settings.update(previous)
                            raise
                        try:
                            self.manager.start('sync', aid, 'incremental')
                        except RuntimeError as exc:
                            if str(exc) in ('busy', START_BUSY_MESSAGE, LOCK_BUSY_MESSAGE):
                                settings.clear()
                                settings.update(previous)
                                self._save()
                                return
                            raise  # uncertain failure consumes date, no duplicate requests
                        settings['scheduled_run'] = {
                            'id': self.manager.task['id'], 'date': today,
                            'previous_date': previous.get('last_run_date'),
                            'previous_sync_run': prior.get('run'), 'observed': False,
                        }
                        self._save()
                    return
                if (settings['health_enabled'] and
                        (not settings.get('last_health_date') or today > settings['last_health_date'])):
                    try:
                        self.check(aid, AUTO_SAMPLES, automatic=True)
                    except RuntimeError:
                        pass  # external work won the lock; no daily health reservation
                    return

    def _notify(self, aid, run_id, date, count):
        event_id = 'scheduled-sync:' + aid + ':' + run_id
        if not any(n.get('id') == event_id for n in self.state['notifications']):
            self.state['notifications'].append({
                'id': event_id, 'account': aid, 'kind': 'sync_complete', 'date': date,
                'count': count, 'message': '同步完成，新增 ' + str(count) + ' 项',
            })
            self.state['notifications'] = self.state['notifications'][-100:]

    def _items(self, aid):
        data = self.manager.registry.base(aid) / 'douyin_data'
        ids = set()
        for name in ('favorites.json', 'likes.json'):
            rows = _safe_read(data / name, [])
            for row in rows:
                if isinstance(row, dict):
                    item = str(row.get('aweme_id', ''))
                    if re.fullmatch(r'[0-9]{1,24}', item):
                        ids.add(item)
        return sorted(ids)

    def check(self, aid, limit=DEFAULT_SAMPLES, *, automatic=False):
        if type(limit) is not int or not 1 <= limit <= MAX_SAMPLES:
            raise ValueError('limit must be an integer from 1 to 20')
        with self.lock:
            if self.stopped.is_set():
                raise RuntimeError('Maintenance is stopped')
            settings = self._settings(aid)
            if automatic and not settings['health_enabled']:
                raise ValueError('Automatic health checks are disabled')
            if self.health_thread and self.health_thread.is_alive():
                raise RuntimeError('Health check already running')
            with self.manager.lock:
                if self._busy():
                    raise RuntimeError('Account manager is busy')
                with operation_lock(self.manager.registry.home):
                    pass
            data = self.manager.registry.base(aid) / 'douyin_data'
            ledger = _safe_read(data / 'maintenance-health.json', {'version': 1, 'items': {}})
            if ledger.get('version') != 1 or not isinstance(ledger.get('items'), dict):
                raise ValueError('Invalid health ledger; existing file preserved')
            items = self._items(aid)
            # Oldest/unseen first, deterministically; repeated checks rotate coverage.
            items.sort(key=lambda item: (ledger['items'].get(item, {}).get('checked_at', ''), item))
            if automatic:
                previous = settings.get('last_health_date')
                settings['last_health_date'] = self.clock().date().isoformat()
                try:
                    self._save()  # at most one automatic attempt, even across restarts
                except Exception:
                    settings['last_health_date'] = previous
                    raise
            cancel = self.health_cancel = threading.Event()
            self.health = {'state': 'running', 'account': aid, 'checked': 0, 'total': min(limit, len(items))}
            self.health_thread = threading.Thread(target=self._check, args=(aid, items[:limit], ledger, cancel), daemon=True)
            self.health_thread.start()
            return {'ok': True, **self.health}

    def cancel(self, aid):
        with self.lock:
            self._account(aid)
            if self.health.get('account') == aid and self.health_thread and self.health_thread.is_alive():
                self.health_cancel.set()
                self.health['state'] = 'cancelling'
            return {'ok': True, 'account': aid, 'health': dict(self.health) if self.health.get('account') == aid else {'state': 'idle'}}

    def _check(self, aid, items, ledger, cancel):
        try:
            for index, item in enumerate(items):
                delay = self.interval if index else (max(0, self.interval - (time.monotonic() - self.last_sample_at))
                                                       if self.last_sample_at is not None else 0)
                if self.stopped.is_set() or cancel.is_set() or (delay and cancel.wait(delay)):
                    break
                busy = False
                with self.manager.lock:
                    if cancel.is_set() or self.stopped.is_set():
                        break
                    if self._busy():
                        busy = True
                    else:
                        with operation_lock(self.manager.registry.home):
                            try:
                                result = self.resolver(aid, item)
                            except Exception:
                                result = None  # never persist exception text/credentials
                            finally:
                                self.last_sample_at = time.monotonic()
                with self.lock:
                    if busy:
                        self.health['state'] = 'deferred'
                        return
                    ledger['items'][item] = {'state': classify(result), 'checked_at': self.clock().isoformat()}
                    atomic_json(self.manager.registry.base(aid) / 'douyin_data' / 'maintenance-health.json', ledger)
                    self.health['checked'] += 1
            with self.lock:
                self.health['state'] = ('stopped' if self.stopped.is_set() else
                                        'cancelled' if cancel.is_set() else 'complete')
        except RuntimeError:
            with self.lock:
                self.health['state'] = 'deferred'
        except Exception:
            with self.lock:
                self.health['state'] = 'failed'

    def status(self, aid=None):
        with self.lock:
            if aid is not None:
                self._account(aid)
            values = {aid: self._settings(aid)} if aid else self.state['accounts']
            health = self.health if not aid or self.health.get('account') == aid else {'state': 'idle'}
            return {'ok': True, 'accounts': {k: self._public_settings(v) for k, v in values.items()},
                    'health': dict(health), 'error': self.error}

    def notifications(self, aid=None):
        with self.lock:
            if aid is not None:
                self._account(aid)
            # Non-destructive queue read: polling cannot lose another account's events.
            return {'ok': True, 'notifications': [dict(n) for n in self.state['notifications']
                    if isinstance(n, dict) and n.get('kind') == 'sync_complete'
                    and isinstance(n.get('id'), str) and n['id']
                    and type(n.get('count')) is int and n['count'] > 0
                    and (not aid or n.get('account') == aid)]}

    def _loop(self):
        while not self.stopped.is_set():
            try:
                self.tick()
                self.error = None
            except Exception:
                self.error = 'maintenance_unavailable'  # preserve corrupt files, expose no secrets
            self.stopped.wait(30)

    def start(self):
        with self.lock:
            if not self.thread or not self.thread.is_alive():
                self.stopped.clear()
                self.thread = threading.Thread(target=self._loop, name='bridge-maintenance', daemon=True)
                self.thread.start()
        return self

    def stop(self):
        self.stopped.set()
        self.health_cancel.set()
        for thread in (self.thread, self.health_thread):
            if thread and thread is not threading.current_thread():
                thread.join(timeout=30)


def service(manager):
    with _SERVICE_LOCK:
        instance = getattr(manager, '_maintenance', None)
        if instance is None:
            instance = manager._maintenance = Maintenance(manager)
        return instance


def start(manager):
    return service(manager).start()


def stop(manager):
    instance = getattr(manager, '_maintenance', None)
    if instance is not None:
        instance.stop()


PROGRESS_MAX_AGE = 120  # older structured data must yield to PNG
STAGE_LABELS = {
    'session': '验证登录状态', 'favorites': '同步收藏', 'likes': '同步喜欢',
    'rebuild': '补封面与生成页面', 'limited': '限流等待恢复',
    'complete': '同步完成', 'error': '同步出错，请查看更新日志',
}
STAGES = {0: 'complete', 1: 'session', 2: 'favorites', 3: 'likes',
          4: 'rebuild', 5: 'error', 6: 'limited', 'verify': 'session',
          'login': 'session', 'fav': 'favorites', 'like': 'likes', 'build': 'rebuild',
          **{k: k for k in STAGE_LABELS}}
STATE_ALIASES = {'done': 'complete', 'completed': 'complete', 'success': 'complete',
                 'error': 'failed', 'canceled': 'cancelled', 'stopping': 'cancelling',
                 'pending': 'running', 'starting': 'running'}
STATES = {'idle', 'running', 'cancelling', 'cancelled', 'complete', 'failed', 'duplicate'}
REASON_CODES = {'lock_busy', 'busy', 'cancelled', 'session_expired', 'incomplete',
                'interrupted', 'failed', 'page_failed', 'sync_start_failed'}


def _state(value):
    if not isinstance(value, str):
        return None
    value = STATE_ALIASES.get(value, value)
    return value if value in STATES else None


def _number(value):
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


def _optional_progress(path):
    try:
        value = read_json(path, {})
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}  # optional channel failures must not suppress PNG fallback


def progress(manager, aid):
    """Normalize account-local channels with Manager lifecycle as final authority."""
    instance = service(manager)
    instance._account(aid)
    with manager.lock:
        task = copy.deepcopy(manager.task) if manager.task.get('account') == aid else {}
    public = {}
    task_state = _state(task.get('state'))
    if task_state:
        public['state'] = task_state
    for key, values in (('kind', {'login', 'sync', 'rebuild', 'check'}),
                        ('mode', {'full', 'incremental', 'resume'})):
        if isinstance(task.get(key), str) and task[key] in values:
            public[key] = task[key]
    if not task:
        public['state'] = 'idle'
    data = manager.registry.base(aid) / 'douyin_data'
    channels = [task.get('progress', {}), _optional_progress(data / 'progress.json'),
                _optional_progress(data / 'account-sync.json')]
    now = time.time()
    result = {}
    for index, detail in enumerate(channels):
        if not isinstance(detail, dict) or detail.get('account', aid) != aid:
            continue
        stamp = detail.get('updated_at')
        # Worker account-sync lacks timestamps: mtime is its freshness evidence.
        if not _number(stamp) and index == 2:
            try:
                stamp = (data / 'account-sync.json').stat().st_mtime
            except OSError:
                continue
        # Inline progress is tied to the current live task; no timestamp needed.
        if index != 0 or stamp is not None:
            if not _number(stamp) or not -5 <= now - stamp <= PROGRESS_MAX_AGE:
                continue
        elif task_state not in ('running', 'cancelling'):
            continue
        raw_stage = detail.get('stage', detail.get('kind'))
        stage = STAGES.get(raw_stage) if type(raw_stage) in (int, str) else None
        if not stage:
            continue
        state = _state(detail.get('state')) or ('complete' if stage == 'complete' else
                                                'failed' if stage == 'error' else 'running')
        # A completed marker from an earlier round cannot hide current running/failed work.
        if stage == 'complete' and task_state and task_state != 'complete':
            continue
        state = task_state or state
        if task.get('kind') in ('login', 'check') and index != 0:
            continue  # an earlier sync cannot label unrelated Manager work
        if task.get('kind') == 'rebuild' and index == 2:
            continue  # rebuild has its own progress channel; never reuse account-sync
        message = STAGE_LABELS[stage]
        if state == 'cancelling':
            message = '正在取消同步'
        elif state == 'cancelled':
            message = '同步已取消'
        elif state == 'failed':
            message = STAGE_LABELS['error']
        elif state == 'complete':
            message = STAGE_LABELS['complete']
        count = next((detail[k] for k in ('count', 'received', 'processed')
                      if type(detail.get(k)) is int and detail[k] >= 0), None)
        counts = detail.get('counts')
        if count is None and isinstance(counts, dict):
            count = sum(counts[k] for k in ('favorites', 'likes')
                        if type(counts.get(k)) is int and counts[k] >= 0)
        elapsed = detail.get('elapsed_seconds')
        started = detail.get('started_at')
        if state in ('running', 'cancelling') and _number(started) and started <= now:
            elapsed = now - started
        elif not _number(elapsed):
            elapsed = max(0, (stamp or now) - started) if _number(started) else 0
        result = {'state': state, 'stage': stage, 'message': message,
                  'count': count or 0, 'elapsed_seconds': round(elapsed, 2)}
        code = task.get('code', detail.get('error'))
        if isinstance(code, str) and code in REASON_CODES:
            result['error'] = code
        break
    return {'ok': True, 'account': aid, 'task': public, 'progress': result,
            'maintenance': instance.status(aid)}


def dispatch(manager, method, path, payload=None):
    url = urlsplit(path)
    if url.path not in ('/maintenance/settings', '/maintenance/check', '/maintenance/cancel', '/maintenance/status', '/maintenance/notifications'):
        return None
    try:
        query = parse_qs(url.query, keep_blank_values=True)
        if any(len(v) != 1 for v in query.values()):
            raise ValueError('Duplicate query parameter')
        payload = {} if payload is None else payload
        if not isinstance(payload, dict):
            raise ValueError('Expected object')
        aid = payload.get('account', query.get('account', [None])[0])
        if 'account' in payload and 'account' in query and payload['account'] != query['account'][0]:
            raise ValueError('Conflicting account scopes')
        if aid is not None and (not isinstance(aid, str) or not aid):
            raise ValueError('Invalid account')
        instance = service(manager)
        if url.path == '/maintenance/settings' and method in ('GET', 'POST'):
            return instance.settings(aid, payload if method == 'POST' else None), 200
        if url.path == '/maintenance/check' and method == 'POST':
            if set(payload) - {'account', 'limit'}:
                raise ValueError('Unknown check field')
            return instance.check(aid, payload.get('limit', DEFAULT_SAMPLES)), 202
        if url.path == '/maintenance/cancel' and method == 'POST':
            if set(payload) - {'account'}:
                raise ValueError('Unknown cancel field')
            return instance.cancel(aid), 200
        if url.path == '/maintenance/status' and method == 'GET':
            return instance.status(aid), 200
        if url.path == '/maintenance/notifications' and method == 'GET':
            return instance.notifications(aid), 200
        return {'ok': False, 'error': 'method_not_allowed'}, 405
    except ValueError:
        return {'ok': False, 'error': 'invalid_request'}, 400
    except RuntimeError:
        return {'ok': False, 'error': 'busy'}, 409
    except (OSError, TypeError, KeyError):
        return {'ok': False, 'error': 'maintenance_unavailable'}, 503
