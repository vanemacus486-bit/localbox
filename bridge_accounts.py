"""Account registry and serialized login/sync lifecycle. Workers pin their scope at launch."""
from __future__ import annotations
import contextlib
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
import uuid

from bridge_paths import HOME, ROOT

_held_locks = threading.local()

NOTICE = '部分视频已隐藏、删除或设为私密，无法获取很正常；可见数量可能少于抖音显示，不代表软件漏了。网络或登录失败会单独报告，不计为隐藏、删除。'


def read_json(path, fallback=None):
    # Windows can briefly deny opening a progress file during atomic replacement.
    # Retry only sharing/access errors, and preserve persistent failures for callers.
    for attempt in range(4):
        try:
            return json.loads(Path(path).read_text('utf-8'))
        except FileNotFoundError:
            return fallback
        except PermissionError:
            if attempt == 3:
                raise
            time.sleep(0.02 * (2 ** attempt))


def _clear_stale_progress(data):
    """Remove pre-existing progress markers once global operation lock is held."""
    data = Path(data)
    for name in ('progress.png', 'progress.json', 'progress.tmp.png'):
        try:
            (data / name).unlink(missing_ok=True)
        except OSError:
            pass
    try:
        for item in data.glob('.progress-*.tmp'):
            try:
                item.unlink(missing_ok=True)
            except OSError:
                pass
    except OSError:
        pass


def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
    try:
        with tmp.open('w', encoding='utf-8') as f:
            json.dump(value, f, ensure_ascii=False, indent=1)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


@contextlib.contextmanager
def operation_lock(home=HOME):
    """OS lock also covers legacy update.ps1 and independent processes; no stale PID lock."""
    key = str(Path(home).resolve())
    held = getattr(_held_locks, 'homes', set())
    if key in held:
        yield
        return
    path = Path(home) / '.bridge-operation.lock'
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a+b') as f:
        f.seek(0, 2)
        if not f.tell():
            f.write(b'0'); f.flush()
        f.seek(0)
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as e:
            raise RuntimeError('已有登录、同步或切换任务，请等待完成或取消后重试') from e
        _held_locks.homes = held | {key}
        try:
            yield
        finally:
            _held_locks.homes = held
            f.seek(0)
            if os.name == 'nt':
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(f, fcntl.LOCK_UN)


class Registry:
    def __init__(self, home=HOME):
        self.home = Path(home).resolve()
        self.path = self.home / '.bridge-accounts.json'

    def recover(self):
        journal = self.home / '.bridge-profile-transaction.json'
        if not journal.exists():
            return
        with operation_lock(self.home):
            tx = read_json(journal)
            if not tx:
                return
            base = self.base(tx['account'])
            profile, stage = base / '.browser-profile', base / '.login-profile'
            backup = base / tx['backup']
            if backup.parent != base or not backup.name.startswith('.browser-profile.saved-'):
                raise ValueError('登录恢复记录损坏，请保留文件')
            committed = (read_json(self.path, {}) or {}).get('profile_transaction') == tx['id']
            if not committed:
                if backup.exists():
                    if profile.exists():
                        if stage.exists():
                            raise RuntimeError('登录恢复目录冲突，已保留全部资料，请联系维护者')
                        profile.rename(stage)
                    backup.rename(profile)
                elif not tx['had_profile'] and profile.exists() and not stage.exists():
                    profile.rename(stage)
            else:
                # A crash after registry publication must still invalidate old credentials.
                for name in ('fav_http_template.json', 'like_http_template.json'):
                    for folder in (base / 'douyin_data', base / 'douyin_data' / '.private'):
                        (folder / name).unlink(missing_ok=True)
            journal.unlink(missing_ok=True)

    def load(self):
        self.recover()
        state = read_json(self.path)
        if state is None:
            legacy = any((self.home / n).exists() for n in ('.browser-profile', 'douyin_data/favorites.json', 'douyin_data/likes.json'))
            state = {'version': 1, 'active': 'legacy' if legacy else None,
                     'accounts': [{'id': 'legacy', 'name': '原有账号', 'port': 9021, 'identity': None}] if legacy else []}
        if state.get('version') != 1 or not isinstance(state.get('accounts'), list):
            raise ValueError('账号索引损坏，请保留文件并联系维护者')
        return state

    def base(self, aid):
        if aid == 'legacy':
            return self.home
        if not isinstance(aid, str) or len(aid) != 32 or any(c not in '0123456789abcdef' for c in aid):
            raise ValueError('无效账号')
        return self.home / 'accounts' / aid

    def account(self, aid=None):
        state = self.load()
        aid = aid or state['active']
        return next((a for a in state['accounts'] if a['id'] == aid), None)

    def env(self, aid, port=None):
        env = dict(os.environ, BRIDGE_HOME=str(self.home), BRIDGE_ACCOUNT_ID=aid,
                   PYTHONIOENCODING='utf-8', PYTHONUTF8='1')
        if port is not None:
            env['BRIDGE_PORT'] = str(port)
        return env

    def register(self, aid, user):
        with operation_lock(self.home):
            return self._register(aid, user)

    def _register(self, aid, user):
        uid = str(user.get('uid') or '')
        sec = str(user.get('sec_uid') or '')
        if not uid or not sec:
            raise ValueError('登录已返回，但未能确认本人账号身份，请重试')
        state = self.load()
        duplicate = next((a for a in state['accounts'] if a.get('identity') == uid), None)
        if duplicate and duplicate['id'] != aid:
            return duplicate, True
        existing = next((a for a in state['accounts'] if a['id'] == aid), None)
        if aid == 'legacy' and existing and not existing.get('identity'):
            if user.get('staged_profile') or not user.get('legacy_profile_verified'):
                raise ValueError('无法证明扫码身份属于原有账号；原有库保留，请使用「添加账号」建立隔离库')
        if existing and existing.get('identity') not in (None, uid):
            raise ValueError('扫码账号与此账号不同；请取消并使用「添加账号」')
        if existing is None:
            used = {a['port'] for a in state['accounts']}
            port = next(p for p in range(19021, 20021) if p not in used)
            existing = {'id': aid, 'port': port}
            state['accounts'].append(existing)
        existing.update(identity=uid, sec_uid=sec, name=str(user.get('nickname') or '抖音账号'))
        state['active'] = aid
        base = self.base(aid)
        profile, stage = base / '.browser-profile', base / '.login-profile'
        backup = base / ('.browser-profile.saved-' + uuid.uuid4().hex)
        saved = installed = False
        journal = self.home / '.bridge-profile-transaction.json'
        try:
            if user.get('staged_profile'):
                if not stage.is_dir():
                    raise FileNotFoundError('扫码资料不存在，请重新扫码；原登录资料未修改')
                txid = uuid.uuid4().hex
                atomic_json(journal, {'id': txid, 'account': aid, 'backup': backup.name,
                                      'had_profile': profile.exists()})
                state['profile_transaction'] = txid
                if profile.exists():
                    profile.rename(backup)
                    saved = True
                stage.rename(profile)
                installed = True
            # Publish the account only after its browser profile is in place.
            atomic_json(self.path, state)
        except Exception:
            try:
                if installed:
                    profile.rename(stage)
                if saved:
                    backup.rename(profile)
                journal.unlink(missing_ok=True)
            except OSError as recovery:
                raise RuntimeError('登录资料恢复受阻，已保留原资料于 ' + str(backup) +
                                   '；请解除目录占用后恢复，勿删除备份') from recovery
            raise
        self.recover()
        return existing, False

    def select(self, aid):
        state = self.load()
        if not any(a['id'] == aid for a in state['accounts']):
            raise ValueError('账号不存在')
        state['active'] = aid
        atomic_json(self.path, state)

    def session(self, account):
        """Historical registration never proves a currently usable remote session."""
        try:
            value = read_json(self.base(account['id']) / 'douyin_data' / 'account-session.json', {})
            if (value.get('account') != account['id'] or
                    value.get('registered_identity') != account.get('identity') or
                    not 0 <= time.time() - float(value.get('checked_at', 0)) < 300):
                return {'state': 'unknown', 'message': '尚未验证当前登录状态'}
            keys = ('state', 'nickname', 'checked_at', 'source', 'message')
            return {k: value[k] for k in keys if k in value}
        except (ValueError, TypeError, OSError):
            return {'state': 'unknown', 'message': '当前登录状态无法确认'}

    def public(self):
        state = self.load()
        return {'active': state['active'], 'accounts': [
            {k: a.get(k) for k in ('id', 'name', 'port')} |
            {'verified': bool(a.get('identity')), 'session': self.session(a)}
            for a in state['accounts']], 'notice': NOTICE}


def native_builder():
    """Select the installed builder. A failed native write must never be replayed."""
    engine = os.environ.get('LOCALBOX_ENGINE', 'auto')
    if engine == 'python':
        return None
    tool = ROOT / 'rust' / 'bin' / ('lb-build.exe' if os.name == 'nt' else 'lb-build')
    if tool.is_file():
        return tool
    if engine == 'rust':
        raise FileNotFoundError('缺少 Rust 构建工具，请运行 rust/build.ps1')
    return None


def managed_build_command():
    # The manager already holds operation_lock, including for a child worker.
    tool = native_builder()
    if tool:
        return [str(tool), '--managed', '--no-covers']
    return [sys.executable, str(ROOT / 'douyin_lib.py'), '--no-covers']


def prepare_page(registry, aid=None):
    """Upgrade existing runtime without re-deriving any library data."""
    with operation_lock(registry.home):
        return _prepare_page(registry, aid)


def _file_digest(path):
    """Hash bytes, not timestamps: same-size edits/restores must invalidate the cache."""
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def _page_inputs(page, registry, aid, account):
    # These are the inputs to page migration, not to library collection. Existing
    # embedded data is authoritative; preparing must never rebuild it from ledgers.
    sources = ['bridge_accounts.py', 'refresh_bridge_page.py', 'bridge_security.py',
               'bridge_frontend.py', 'bridge_private.py', 'bridge_paths.py', 'douyin_lib.py',
               'assets/frontend/accounts.js', 'assets/frontend/bridge.js',
               'assets/frontend/bridge.html', 'assets/frontend/bridge.css']
    sources += sorted(str(p.relative_to(ROOT).as_posix()) for p in (ROOT / 'assets' / 'frontend').iterdir()
                      if p.suffix in {'.js', '.css'} and p.relative_to(ROOT).as_posix() not in sources)
    tool = native_builder()
    if tool:
        sources.append(tool.relative_to(ROOT).as_posix())
    return {'version': 2, 'home': str(registry.home), 'page': str(page.resolve()),
            'account': account or {'id': aid, 'port': 9021},
            'sources': {name: _file_digest(ROOT / name) for name in sources},
            'page_sha256': _file_digest(page)}


def _refresh_prepared_page(page, registry, aid, account):
    cache = page.parent / '.bridge-page-cache.json'
    before = _page_inputs(page, registry, aid, account)
    try:
        previous = read_json(cache)
    except (ValueError, OSError):
        previous = None  # Missing/corrupt hints are safe misses, never recovery bypasses.
    if previous == before:
        return
    from refresh_bridge_page import refresh
    result = refresh(page, write=True)
    after = _page_inputs(page, registry, aid, account)
    if after['page_sha256'] != result['page_sha256']:
        raise RuntimeError('Prepared page changed concurrently; please retry')
    # A concurrent edit must not certify bytes we did not validate. refresh itself
    # guards the page replacement; guard its other inputs before publishing a hint.
    if {k: v for k, v in before.items() if k != 'page_sha256'} != {
            k: v for k, v in after.items() if k != 'page_sha256'}:
        raise RuntimeError('Page preparation inputs changed; please retry')
    atomic_json(cache, after)


def _prepare_page(registry, aid=None):
    state = registry.load()  # Always recover before consulting any cached page.
    selected = aid or state['active']
    account = next((a for a in state['accounts'] if a['id'] == selected), None)
    if selected is not None and account is None:
        raise ValueError('所选账号不存在，请保留账号索引并修复后重试')
    aid = account['id'] if account else 'legacy'
    base = registry.base(aid)
    data = base / 'douyin_data'
    data.mkdir(parents=True, exist_ok=True)
    _clear_stale_progress(data)
    env = registry.env(aid, account['port'] if account else 9021)
    from bridge_private import prepare_local
    token = prepare_local(registry.home)
    if base != registry.home:
        prepare_local(base)
    page = data / 'Bridge.html'
    if not page.exists():
        subprocess.run(managed_build_command(), env=env, cwd=ROOT, check=True,
                       stdout=subprocess.DEVNULL, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    _refresh_prepared_page(page, registry, aid, account)
    config = {'id': aid, 'port': account['port'] if account else 9021,
              'managerPort': int(os.environ.get('BRIDGE_MANAGER_PORT', '9022')),
              'managerToken': token, 'managed': True}
    script = 'window.BRIDGE_ACCOUNT=' + json.dumps(config) + ';\n'
    # Theme/display preferences stay global; account content state never crosses scopes.
    script += """(function(){const p='bridge.account.'+window.BRIDGE_ACCOUNT.id+'.';
const shared=new Set(['bridge.theme','bridge.cols','bridge.setwide']);
const key=k=>String(k).startsWith('bridge.')&&!shared.has(String(k))?p+k:k;
const proto=Storage.prototype,g=proto.getItem,s=proto.setItem,r=proto.removeItem;
proto.getItem=function(k){return g.call(this,key(k));};
proto.setItem=function(k,v){return s.call(this,key(k),v);};
proto.removeItem=function(k){return r.call(this,key(k));};})();\n"""
    # Preserve existing legacy browsing preferences: legacy keeps historical keys.
    if aid == 'legacy':
        script = script[:script.index('(function()')]
    dest = data / 'bridge-account.js'
    if not dest.exists() or dest.read_text('utf-8') != script:
        temp = dest.with_name(dest.name + '.' + uuid.uuid4().hex + '.tmp')
        try:
            temp.write_text(script, 'utf-8')
            os.replace(temp, dest)
        finally:
            temp.unlink(missing_ok=True)
    return page


class Manager:
    def __init__(self, registry=None, worker_script=None):
        self.registry = registry or Registry()
        self.worker_script = Path(worker_script) if worker_script else ROOT / 'bridge_account_worker.py'
        self.lock = threading.RLock()
        self.process = None
        self.task = {'state': 'idle'}
        self.workers = {}
        self.cancelled = False
        self.thread = None
        self.task_path = self.registry.home / '.bridge-account-task.json'
        try:
            saved = read_json(self.task_path, {})
            if isinstance(saved, dict) and saved.get('kind') in ('login', 'sync', 'rebuild', 'check') and saved.get('account'):
                data = self.registry.base(saved['account']) / 'douyin_data'
                self.task = {k: saved[k] for k in ('id', 'kind', 'account', 'state', 'mode', 'message', 'code', 'existing', 'login_result') if k in saved}
                if self.task.get('state') in ('running', 'cancelling'):
                    detail = {}
                    if saved['kind'] == 'login':
                        detail = read_json(data / 'login-error.json', {})
                    elif saved['kind'] == 'sync':
                        detail = read_json(data / 'account-sync.json', {})
                    if not isinstance(detail, dict):
                        detail = {}
                    if saved['kind'] == 'sync' and detail.get('state') == 'complete':
                        self.task.update(state='complete', message=detail.get('message') or '喜欢与收藏同步已完成')
                    else:
                        cancelled = detail.get('error') == 'cancelled'
                        self.task.update(state='cancelled' if cancelled else 'failed',
                                         message=detail.get('message') or '上次任务已中断，现有本地库保留；可重试或继续同步',
                                         code=detail.get('error', 'interrupted'))
        except (ValueError, TypeError, OSError):
            self.task = {'state': 'idle'}

    def _save_task(self):
        value = {k: self.task[k] for k in
                 ('id', 'kind', 'account', 'state', 'mode', 'message', 'code', 'existing', 'login_result') if k in self.task}
        try:
            if read_json(self.task_path, {}) == value:
                return
        except (ValueError, OSError):
            pass
        atomic_json(self.task_path, value)

    def status(self):
        with self.lock:
            self._save_task()
            task = dict(self.task)
            aid = task.get('account')
            if aid and task.get('kind') in ('sync', 'login'):
                filename = 'login-progress.json' if task['kind'] == 'login' else 'account-sync.json'
                progress = read_json(self.registry.base(aid) / 'douyin_data' / filename, {})
                task['progress'] = progress
            return self.registry.public() | {'ok': True, 'task': task}

    def _run(self, kind, aid, mode='full'):
        try:
            with operation_lock(self.registry.home):
                _clear_stale_progress(self.registry.base(aid) / 'douyin_data')
                with self.lock:
                    if self.cancelled:
                        return
                    if kind == 'login':
                        output = self.registry.base(aid) / 'douyin_data' / '.private' / 'login-result.json'
                        output.parent.mkdir(parents=True, exist_ok=True)
                        output.unlink(missing_ok=True)
                        for filename in ('login-error.json', 'login-progress.json'):
                            (self.registry.base(aid) / 'douyin_data' / filename).unlink(missing_ok=True)
                        args = ['login', '--result', str(output)]
                    elif kind in ('rebuild', 'check'):
                        args = [kind]
                    else:
                        args = ['sync', '--mode', mode]
                    self.process = subprocess.Popen([sys.executable, str(self.worker_script), *args],
                        cwd=ROOT, env=self.registry.env(aid), stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
                    process = self.process
                code = process.wait()
                with self.lock:
                    self.process = None
                    if self.cancelled:
                        self.task['state'] = 'cancelled'
                        return
                    if code != 0:
                        detail = {}
                        if kind == 'login':
                            detail = read_json(self.registry.base(aid) / 'douyin_data' / 'login-error.json', {})
                        elif kind == 'sync':
                            detail = read_json(self.registry.base(aid) / 'douyin_data' / 'account-sync.json', {})
                        if not isinstance(detail, dict):
                            detail = {}
                        failed_state = 'cancelled' if detail.get('error') == 'cancelled' else 'failed'
                        fallback = ('本地库重建失败，已有库保留，请重试' if kind == 'rebuild' else
                                    '登录状态检查失败，请重试' if kind == 'check' else '任务未完成，请重试')
                        self.task.update(state=failed_state, message=detail.get('message', fallback), code=detail.get('error', 'failed'))
                        return
                    if kind == 'login':
                        user = read_json(output, {})
                        account, duplicate = self.registry.register(aid, user)
                        output.unlink(missing_ok=True)
                        if duplicate:
                            self.task.update(state='duplicate', message='此账号已经登录，请从已登录列表切换', existing=account['id'])
                            return
                        base = self.registry.base(aid)
                        atomic_json(base / 'douyin_data' / 'account-session.json', {
                            'state': 'logged_in', 'account': aid,
                            'registered_identity': account['identity'],
                            'checked_at': time.time(), 'source': 'browser_self',
                            'nickname': str(user.get('nickname') or ''), 'message': '扫码验证成功'})
                        # Every successful verification refreshes HTTP credentials, including
                        # legacy verification without a staged profile. Old templates may
                        # belong to a different historical session.
                        for name in ('fav_http_template.json', 'like_http_template.json'):
                            for folder in (base / 'douyin_data', base / 'douyin_data' / '.private'):
                                (folder / name).unlink(missing_ok=True)
                        # Publish and persist authentication before any page build or
                        # automatic sync can fail or replace this task's state.
                        self.task.update(state='complete', message='登录成功，开始完整采集喜欢与收藏',
                                         login_result={'state': 'success', 'account': aid, 'checked_at': time.time()})
                        self._save_task()
                        try:
                            prepare_page(self.registry, aid)
                        except Exception:
                            self.task.update(code='page_failed', message='登录成功；本地页面生成失败，已有库保留，请重试生成本地库')
                            return
                    elif kind == 'check':
                        evidence = self.registry.session(self.registry.account(aid))
                        self.task.update(state='complete', message=evidence.get('message', '当前登录状态无法确认'))
                    elif kind == 'rebuild':
                        self.task.update(state='complete', message='本页账号的本地库已重建')
                    else:
                        detail = read_json(self.registry.base(aid) / 'douyin_data' / 'account-sync.json', {})
                        self.task.update(state='complete', message=(detail.get('message') or '喜欢与收藏同步已完成') + '。' + NOTICE)
            if kind == 'login':
                try:
                    self.start('sync', aid)
                except Exception:
                    with self.lock:
                        self.task.update(kind='sync', state='failed', code='sync_start_failed',
                                         message='登录成功；后续同步未能启动，已有库保留，可重试同步')
        except Exception as e:
            with self.lock:
                self.process = None
                self.task.update(state='failed', message=str(e)[:300])
        finally:
            with self.lock:
                self._save_task()

    def start(self, kind, aid=None, mode='full'):
        if kind not in ('login', 'sync', 'rebuild', 'check'):
            raise ValueError('无效任务')
        if kind == 'sync' and mode not in ('full', 'incremental', 'resume'):
            raise ValueError('无效同步模式')
        with self.lock:
            if self.thread and self.thread.is_alive() and self.thread is not threading.current_thread():
                raise RuntimeError('已有任务正在进行，请先取消或等待完成')
            if kind == 'login':
                if aid is not None and not self.registry.account(aid):
                    raise ValueError('账号不存在')
                aid = aid or uuid.uuid4().hex
                self.registry.base(aid)
            else:
                account = self.registry.account(aid)
                if not account or (kind == 'sync' and not account.get('identity')):
                    raise ValueError('请先扫码验证当前账号')
                aid = account['id']
            self.cancelled = False
            login_result = self.task.get('login_result')
            self.task = {'id': uuid.uuid4().hex, 'kind': kind, 'account': aid, 'state': 'running', 'mode': mode}
            if kind != 'login' and isinstance(login_result, dict) and login_result.get('account') == aid:
                self.task['login_result'] = dict(login_result)
            self.thread = threading.Thread(target=self._run, args=(kind, aid, mode), daemon=True)
            self.thread.start()
            return self.status()

    def cancel(self):
        with self.lock:
            self.cancelled = True
            if self.process and self.process.poll() is None:
                # Kill browser children too; never touch an existing user browser/profile.
                if os.name == 'nt':
                    subprocess.run(['taskkill', '/PID', str(self.process.pid), '/T', '/F'], capture_output=True)
                else:
                    self.process.terminate()
            if self.task.get('state') == 'running':
                self.task['state'] = 'cancelling'
            thread = self.thread
        if thread and thread.is_alive():
            thread.join(timeout=10)
        with self.lock:
            if thread and thread.is_alive():
                raise RuntimeError('任务正在停止，请稍后重试')
            self.task['state'] = 'cancelled'
        return self.status()

    def activate(self, aid):
        with self.lock:
            if self.thread and self.thread.is_alive():
                raise RuntimeError('任务尚未结束，请先取消后切换')
            with operation_lock(self.registry.home):
                account = self.registry.account(aid)
                if account is None:
                    raise ValueError('账号不存在')
                prepare_page(self.registry, aid)
                if aid != 'legacy':
                    self.ensure_worker(account)
                self.registry.select(aid)
        return self.status()

    def ensure_account_worker(self, aid):
        with self.lock:
            account = self.registry.account(aid)
            if account is None:
                raise ValueError('账号不存在')
            self.ensure_worker(account)
        return self.status()

    def ensure_worker(self, account):
        aid = account['id']
        import urllib.request
        def ping():
            try:
                with urllib.request.urlopen('http://127.0.0.1:%s/ping' % account['port'], timeout=.5) as r:
                    result = json.load(r)
                    return result.get('account') == aid and result.get('home') == str(self.registry.home)
            except Exception:
                return False
        if ping():
            return
        old = self.workers.get(aid)
        if old is None or old.poll() is not None:
            self.workers[aid] = subprocess.Popen([sys.executable, str(ROOT / 'play_resolve.py'), '--serve'],
                env=self.registry.env(aid, account['port']), cwd=ROOT,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        for _ in range(60):
            if ping():
                return
            time.sleep(.1)
        raise RuntimeError('此账号的播放服务未能启动（端口可能被占用），请重试')

    def close(self):
        self.cancel()
        for process in self.workers.values():
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=10)


if __name__ == '__main__':
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument('command', choices=['prepare', 'update', 'rebuild'])
    ap.add_argument('--account')
    ap.add_argument('--full', action='store_true')
    args = ap.parse_args()
    registry = Registry()
    if args.command == 'prepare':
        print(prepare_page(registry))
    else:
        from bridge_paths import ACCOUNT
        with operation_lock(registry.home):
            account = registry.account(args.account or (ACCOUNT if 'BRIDGE_ACCOUNT_ID' in os.environ else None))
            if not account:
                raise SystemExit('请在 Bridge 设置中扫码登录')
            command = ['rebuild'] if args.command == 'rebuild' else ['sync', '--mode', 'full' if args.full else 'incremental']
            result = subprocess.run([sys.executable, str(ROOT / 'bridge_account_worker.py'), *command],
                                    env=registry.env(account['id'], account['port']), cwd=ROOT)
        raise SystemExit(result.returncode)
