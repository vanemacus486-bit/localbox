"""Loopback HTTP boundaries; no credential I/O or account imports at import time."""
import hmac
import json
import socket
import threading
import urllib.parse
from http.server import ThreadingHTTPServer

MAX_BODY = 64 * 1024
READ_TIMEOUT = 5
MAX_CONNECTIONS = 16


class BoundedHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = False
    daemon_threads = True
    request_queue_size = 32

    def __init__(self, address, handler, *, token=None):
        self.capability = token
        self._slots = threading.BoundedSemaphore(MAX_CONNECTIONS)
        super().__init__(address, handler)

    def server_bind(self):
        if self.server_address[0] != "127.0.0.1":
            raise ValueError("resolver must bind IPv4 loopback")
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def process_request(self, request, address):
        request.settimeout(READ_TIMEOUT)
        if not self._slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, address)
        except BaseException:
            self._slots.release()
            raise

    def process_request_thread(self, request, address):
        try:
            super().process_request_thread(request, address)
        finally:
            self._slots.release()


class LocalBoundary:
    """Origin is a browser restriction, never authentication (including null)."""
    def _local_request(self):
        port = self.server.server_port
        hosts = {"127.0.0.1:" + str(port), "localhost:" + str(port)}
        host = self.headers.get_all("Host", [])
        if len(host) != 1 or host[0].lower() not in hosts:
            self.close_connection = True
            self._send({"ok": False, "err": "host"}, 403)
            return False
        origins = self.headers.get_all("Origin", [])
        allowed = {"null"} | {"http://" + h for h in hosts}
        if len(origins) > 1 or (origins and origins[0] not in allowed):
            self.close_connection = True
            self._send({"ok": False, "err": "origin"}, 403)
            return False
        return True

    def _authorized(self):
        values = self.headers.get_all("X-Bridge-Token", [])
        expected = self.server.capability
        if (not expected or len(values) != 1
                or not hmac.compare_digest(values[0].encode("utf-8"), expected.encode("ascii"))):
            self.close_connection = True
            self._send({"ok": False, "err": "unauthorized"}, 401)
            return False
        return True

    def _cors(self):
        origin = self.headers.get("Origin")
        hosts = {"http://127.0.0.1:" + str(self.server.server_port),
                 "http://localhost:" + str(self.server.server_port)}
        if origin == "null" or origin in hosts:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Bridge-Token")
            self.send_header("Access-Control-Allow-Private-Network", "true")
            self.send_header("Access-Control-Max-Age", "600")

    def _payload(self, max_body=MAX_BODY):
        """Bound framing before reading; malformed/incomplete bodies fail closed."""
        sizes = self.headers.get_all("Content-Length", [])
        if self.headers.get("Transfer-Encoding") or len(sizes) != 1:
            raise ValueError("invalid framing")
        if not sizes[0].isascii() or not sizes[0].isdigit():
            raise ValueError("invalid content length")
        size = int(sizes[0])
        if size > max_body:
            raise OverflowError("body too large")
        raw = self.rfile.read(size)
        if len(raw) != size:
            raise ValueError("incomplete body")
        text = raw.decode("utf-8").strip()
        kind = self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
        if kind == "application/json" or text.startswith(("{", "[")) or not text:
            payload = json.loads(text or "{}")
        else:
            payload = {k: v[0] for k, v in urllib.parse.parse_qs(
                text, max_num_fields=128).items()}
        if not isinstance(payload, dict):
            raise ValueError("body must be an object")
        return payload
