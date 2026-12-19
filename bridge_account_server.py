"""Authenticated loopback account controller, independent of account playback workers."""
import json
import os
import threading
import time
import importlib
from urllib.parse import parse_qs, urlsplit
import bridge_maintenance
import bridge_personal
from http.server import BaseHTTPRequestHandler
from bridge_local_http import LocalBoundary, BoundedHTTPServer
from bridge_accounts import Manager, Registry, prepare_page
from bridge_private import prepare_local
from bridge_paths import HOME

PORT = int(os.environ.get('BRIDGE_MANAGER_PORT', '9022'))


class Handler(LocalBoundary, BaseHTTPRequestHandler):
    server_version = 'BridgeAccounts/1.0'
    def log_message(self, *args):
        pass

    def _send(self, value, code=200):
        data = json.dumps(value, ensure_ascii=False).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self._cors()
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_OPTIONS(self):
        if self._local_request():
            self._send({})

    def _dispatch(self, method, payload=None):
        manager = self.server.manager
        if method == 'GET' and urlsplit(self.path).path == '/progress':
            query = parse_qs(urlsplit(self.path).query, keep_blank_values=True)
            accounts = query.get('account', [])
            if len(accounts) != 1 or not accounts[0]:
                raise ValueError('必须指定页面账号')
            return bridge_maintenance.progress(manager, accounts[0]), 200
        result = bridge_personal.dispatch(manager, method, self.path, payload)
        if result is not None:
            return result
        for name in ('bridge_maintenance', 'bridge_library_api', 'bridge_playback_state'):
            try:
                module = importlib.import_module(name)
            except ModuleNotFoundError as error:
                if error.name == name and name != 'bridge_maintenance':
                    continue
                raise
            result = module.dispatch(manager, method, self.path, payload)
            if result is not None:
                return result
        return None

    def do_GET(self):
        if not self._local_request():
            return
        if self.path == '/ping':
            return self._send({'ok': True, 'pid': os.getpid(), 'home': str(self.server.manager.registry.home)})
        if not self._authorized():
            return
        try:
            dispatched = self._dispatch('GET')
            if dispatched is not None:
                return self._send(*dispatched)
            if self.path != '/accounts':
                return self._send({'ok': False}, 404)
            return self._send(self.server.manager.status())
        except ValueError:
            return self._send({'ok': False, 'error': 'invalid_request'}, 400)
        except Exception:
            return self._send({'ok': False, 'error': 'local_service_failed'}, 500)

    def do_POST(self):
        if not self._local_request() or not self._authorized():
            return
        try:
            route = urlsplit(self.path).path
            if route in bridge_personal.ROUTES:
                limit = (bridge_personal.MAX_SAVE_BODY if route == '/personal/save'
                         else bridge_personal.MAX_CONTROL_BODY)
                try:
                    payload = self._payload(max_body=limit)
                except OverflowError:
                    return self._send({'ok': False, 'error': 'payload_too_large'}, 413)
                except (ValueError, RecursionError):
                    return self._send({'ok': False, 'error': 'invalid_request'}, 400)
            else:
                payload = self._payload()
            manager = self.server.manager
            dispatched = self._dispatch('POST', payload)
            if dispatched is not None:
                return self._send(*dispatched)
            if self.path == '/accounts/login':
                result = manager.start('login', payload.get('id'))
            elif self.path == '/accounts/sync':
                result = manager.start('sync', payload.get('id'), payload.get('mode', 'full'))
            elif self.path == '/accounts/check':
                if not payload.get('id'):
                    raise ValueError('必须指定页面账号')
                result = manager.start('check', payload['id'])
            elif self.path == '/accounts/ensure':
                if not payload.get('id'):
                    raise ValueError('必须指定页面账号')
                result = manager.ensure_account_worker(payload['id'])
            elif self.path == '/accounts/rebuild':
                if not payload.get('id'):
                    raise ValueError('必须指定页面账号')
                result = manager.start('rebuild', payload['id'])
            elif self.path == '/accounts/cancel':
                result = manager.cancel()
            elif self.path == '/accounts/switch':
                result = manager.activate(payload.get('id'))
            elif self.path == '/quit':
                self._send({'ok': True})
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return
            else:
                return self._send({'ok': False}, 404)
            self._send(result)
        except (ValueError, RuntimeError) as e:
            self._send({'ok': False, 'message': str(e)}, 409)
        except Exception:
            self._send({'ok': False, 'message': '本地账号任务失败，请重试；已有库已保留'}, 500)


def main():
    try:
        server = BoundedHTTPServer(('127.0.0.1', PORT), Handler, token=prepare_local(HOME))
    except OSError:
        return 2
    manager = Manager(Registry(HOME))
    server.manager = manager
    try:
        bridge_personal.recover_pending(manager.registry)
        account = manager.registry.account()
        prepare_page(manager.registry)
        if account and account['id'] != 'legacy':
            manager.ensure_worker(account)
        bridge_maintenance.start(manager)
        server.serve_forever(poll_interval=.2)
    finally:
        bridge_maintenance.stop(manager)
        try:
            manager.close()
        finally:
            server.server_close()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
