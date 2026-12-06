"""Offline security regressions: temporary files/ports, synthetic capability only.

No account requests, real server startup, library rebuild, or real credential reads.
"""
import ast
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
import http.client
import json
from pathlib import Path
import socket
import ssl
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

import bridge_local_http as boundary
import bridge_play
import bridge_private
from bridge_frontend import load_template
from bridge_security import (aweme_id, cover_path, download_cover, html_json,
                             MAX_COVER_BYTES, media_url, open_media, render_page)
import play_resolve

ROOT = Path(__file__).resolve().parent
TOKEN = "a" * 64  # synthetic, never loaded from the application


class SerializationTests(unittest.TestCase):
    def test_inline_end_tags_and_unicode_round_trip(self):
        value = {"hint": '</sCrIpT><img src=x onerror=alert(1)> & \u2028\u2029',
                 "desc": "__DATA__ __BATCHES__ __CATS__ __MARK__"}
        encoded = html_json(value)
        self.assertNotIn("<", encoded)
        self.assertNotIn("&", encoded)
        self.assertNotIn("\u2028", encoded)
        self.assertNotIn("\u2029", encoded)
        self.assertEqual(json.loads(encoded), value)

    def test_all_json_tokens_single_pass(self):
        page = render_page('__DATA__\n__BATCHES__\n__CATS__\n__PROTOCOL__',
                           data="__CATS__ </script>", batches={"hint": "__DATA__"},
                           cats={"hint": "__PROTOCOL__ </script>"}, protocol="__DATA__",
                           build=1, snapshot="", favicon="", mark="")
        lines = page.splitlines()
        self.assertEqual(json.loads(lines[0]), "__CATS__ </script>")
        self.assertEqual(json.loads(lines[1]), {"hint": "__DATA__"})
        self.assertEqual(json.loads(lines[2])["hint"], "__PROTOCOL__ </script>")
        self.assertEqual(json.loads(lines[3]), "__DATA__")
        self.assertNotIn("</script>", page.lower())

    def test_non_finite_json_rejected(self):
        with self.assertRaises(ValueError):
            html_json(float("nan"))

    def test_actual_template_javascript_syntax_and_injection(self):
        page = render_page(load_template(), data={"fav": [], "like": [], "hot": [], "bin": []},
                           batches={}, cats={"hot": {"hint": "</script><script>throw 1</script>__DATA__"}},
                           protocol="fixture:no-op", build=0, snapshot="synthetic", favicon="", mark="")
        import re
        scripts = re.findall(r"<script\b[^>]*>(.*?)</script>", page, re.S | re.I)
        self.assertEqual(len(scripts), 4)  # capability, account scope, theme, runtime
        self.assertIn('<script src="bridge-account.js"></script>', page)
        result = subprocess.run(["node", "--check"], input="\n;\n".join(scripts),
                                capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)


class PrivateTests(unittest.TestCase):
    def test_migration_preserves_legacy_and_private_bytes(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            data = root / "douyin_data"
            data.mkdir()
            content = b'{"cookie":"synthetic-session-do-not-change"}\r\n'
            legacy = data / "fav_http_template.json"
            legacy.write_bytes(content)
            self.assertEqual(bridge_private.template_path(root=root), legacy)
            self.assertEqual(bridge_private.migrate_templates(root), [legacy.name])
            self.assertEqual(legacy.read_bytes(), content)
            self.assertEqual(bridge_private.template_path(root=root).read_bytes(), content)
            self.assertEqual(bridge_private.migrate_templates(root), [])

    def test_private_copy_is_never_overwritten_by_legacy(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            data = root / "douyin_data"
            (data / ".private").mkdir(parents=True)
            (data / "like_http_template.json").write_bytes(b"old")
            private = data / ".private" / "like_http_template.json"
            private.write_bytes(b"new")
            self.assertEqual(bridge_private.migrate_templates(root), [])
            self.assertEqual(bridge_private.template_path(private.name, root), private)
            self.assertEqual(private.read_bytes(), b"new")

    def test_capability_stable_and_only_adjacent_private_script(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            first = bridge_private.prepare_local(root)
            second = bridge_private.prepare_local(root)
            self.assertEqual(first, second)
            self.assertEqual(len(first), 64)
            self.assertIn(first, (root / "douyin_data" / "bridge-auth.js").read_text())
            self.assertFalse((root / "douyin_data" / "Bridge.html").exists())
            self.assertEqual(list(root.rglob("*.tmp")), [])

    def test_corrupt_capability_is_not_replaced(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            path = root / "douyin_data" / ".private" / "resolver.token"
            path.parent.mkdir(parents=True)
            path.write_text("broken")
            with self.assertRaises(ValueError):
                bridge_private.capability(root)
            self.assertEqual(path.read_text(), "broken")


class HttpTests(unittest.TestCase):
    def setUp(self):
        self.logs = patch("play_resolve.log")
        self.logs.start()
        self.server = play_resolve.BridgeHTTPServer(("127.0.0.1", 0), play_resolve.Handler, token=TOKEN)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(3)
        self.logs.stop()

    def request(self, path, *, method="GET", body=None, headers=None, auth=False):
        h = dict(headers or {})
        if auth:
            h["X-Bridge-Token"] = TOKEN
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=3)
        try:
            if isinstance(body, str):
                body = body.encode("utf-8")
            conn.request(method, path, body=body, headers=h)
            response = conn.getresponse()
            return response.status, dict(response.getheaders()), response.read()
        finally:
            conn.close()

    def test_public_health_contains_no_capability(self):
        code, _, body = self.request("/ping", headers={"Origin": "null"})
        self.assertEqual(code, 200)
        self.assertTrue(json.loads(body)["ok"])
        self.assertNotIn(TOKEN.encode(), body)

    def test_all_sensitive_reads_require_auth_even_null_origin(self):
        for path in ["/resolve?aweme_id=123", "/excluded", "/cats", "/log", "/quit", "/bridge-auth.js", "/.private/resolver.token"]:
            with self.subTest(path=path):
                self.assertEqual(self.request(path, headers={"Origin": "null"})[0], 401)

    def test_all_writes_require_auth_before_dispatch(self):
        with patch.object(play_resolve.Handler, "_exclude") as exclude, patch.object(play_resolve.Handler, "_cats_save") as save:
            for path in ["/exclude", "/cats", "/cats/delete", "/cats/rebuild", "/log", "/quit"]:
                for content in ["{}", "id=123"]:
                    self.assertEqual(self.request(path, method="POST", body=content)[0], 401)
            exclude.assert_not_called()
            save.assert_not_called()

    def test_bad_token_rejected(self):
        self.assertEqual(self.request("/cats", headers={"X-Bridge-Token": "wrong"})[0], 401)

    def test_bad_origin_even_with_capability_rejected(self):
        for origin in ["https://evil.example", "http://127.0.0.1.evil.example", "file://", "http://localhost:1"]:
            self.assertEqual(self.request("/ping", headers={"Origin": origin}, auth=True)[0], 403)

    def test_bad_host_even_with_capability_rejected(self):
        for host in ["evil.example", "127.0.0.1.evil.example", "localhost", "127.0.0.1:1"]:
            self.assertEqual(self.request("/cats", headers={"Host": host}, auth=True)[0], 403)

    def test_null_preflight_allows_only_explicit_headers(self):
        code, headers, _ = self.request("/cats", method="OPTIONS", headers={"Origin": "null"})
        self.assertEqual(code, 204)
        self.assertEqual(headers["Access-Control-Allow-Origin"], "null")
        self.assertIn("X-Bridge-Token", headers["Access-Control-Allow-Headers"])
        self.assertNotIn("*", str(headers))
        self.assertEqual(self.request("/cats", method="OPTIONS", headers={"Origin": "https://evil.example"})[0], 403)

    def test_authenticated_file_origin_and_native_read(self):
        import bridge_exclude
        with patch.object(bridge_exclude, "ids", return_value={"123"}), patch.object(bridge_exclude, "items", return_value=[]):
            for headers in [{}, {"Origin": "null"}, {"Origin": "http://localhost:" + str(self.server.server_port)}]:
                code, _, body = self.request("/excluded", headers=headers, auth=True)
                self.assertEqual(code, 200)
                self.assertEqual(json.loads(body)["ids"], ["123"])

    def test_authenticated_json_and_form_writes(self):
        import bridge_exclude
        with patch.object(bridge_exclude, "add", return_value=1) as add:
            for body in ['{"id":"123"}', "id=123&tab=hot"]:
                self.assertEqual(self.request("/exclude", method="POST", body=body, auth=True)[0], 200)
            self.assertEqual(add.call_count, 2)

    def test_get_quit_never_stops_server(self):
        self.assertEqual(self.request("/quit", auth=True)[0], 405)
        self.assertEqual(self.request("/ping")[0], 200)

    def test_authenticated_post_quit_shuts_down_only_test_server(self):
        self.assertEqual(self.request("/quit", method="POST", body="{}", auth=True)[0], 200)
        self.thread.join(2)
        self.assertFalse(self.thread.is_alive())

    def test_oversized_body_rejected_before_read(self):
        self.assertEqual(self.request("/exclude", method="POST", body="", auth=True,
                                      headers={"Content-Length": str(boundary.MAX_BODY + 1)})[0], 413)

    def test_chunked_and_negative_length_rejected(self):
        for h in [{"Content-Length": "-1"}, {"Transfer-Encoding": "chunked"}]:
            self.assertEqual(self.request("/exclude", method="POST", body="", auth=True, headers=h)[0], 400)

    def test_malformed_json_and_invalid_id_rejected(self):
        for body in ['{"id":', '{"id":"../x"}', '{"ids":"123"}', '{"id":"１２３"}']:
            self.assertEqual(self.request("/exclude", method="POST", body=body, auth=True)[0], 400)
        for query in ["../x", "%2Fetc%2Fpasswd", "123&gear=999999999999", "123&gear=oops"]:
            self.assertEqual(self.request("/resolve?aweme_id=" + query, auth=True)[0], 400)

    def test_incomplete_body_times_out_and_releases_worker(self):
        with patch.object(boundary, "READ_TIMEOUT", 0.2):
            conn = socket.create_connection(self.server.server_address, timeout=2)
            try:
                conn.sendall(("POST /exclude HTTP/1.1\r\nHost: 127.0.0.1:" + str(self.server.server_port) +
                              "\r\nX-Bridge-Token: " + TOKEN + "\r\nContent-Length: 10\r\n\r\n{").encode())
                self.assertIn(b"408", conn.recv(4096))
            finally:
                conn.close()
        self.assertEqual(self.request("/ping")[0], 200)

    def test_concurrency_overflow_closed_without_spawning_worker(self):
        import queue
        entered = queue.Queue()
        release = threading.Event()
        def serve(request, address):
            entered.put(True)
            release.wait(2)
        with patch.object(self.server, "finish_request", side_effect=serve):
            clients = []
            try:
                for _ in range(boundary.MAX_CONNECTIONS):
                    clients.append(socket.create_connection(self.server.server_address, timeout=2))
                    entered.get(timeout=2)
                extra = socket.create_connection(self.server.server_address, timeout=2)
                try:
                    self.assertEqual(extra.recv(1), b"")
                finally:
                    extra.close()
                self.assertEqual(entered.qsize(), 0)
            finally:
                release.set()
                for client in clients:
                    client.close()

    def test_http_never_serves_private_files(self):
        for path in ["/bridge-auth.js", "/.private/resolver.token", "/../fav_http_template.json"]:
            self.assertEqual(self.request(path, auth=True)[0], 404)


class CacheTests(unittest.TestCase):
    def setUp(self):
        self.override = patch.object(bridge_play, "_cache", OrderedDict())
        self.override.start()
        self.addCleanup(self.override.stop)

    def test_cache_capacity_lru(self):
        with patch.object(bridge_play, "CACHE_CAPACITY", 2), patch.object(bridge_play.time, "monotonic", return_value=10):
            bridge_play._cache_put("a", {"id": "a"})
            bridge_play._cache_put("b", {"id": "b"})
            bridge_play._cache_get("a", 11)
            bridge_play._cache_put("c", {"id": "c"})
            self.assertEqual(list(bridge_play._cache), ["a", "c"])

    def test_expiry_removed_even_for_other_key_and_fresh(self):
        with patch.object(bridge_play.time, "monotonic", return_value=10):
            bridge_play._cache_put("a", {})
        self.assertIsNone(bridge_play._cache_get("other", 10 + bridge_play.CACHE_TTL))
        self.assertEqual(len(bridge_play._cache), 0)

    def test_cache_is_bounded_under_concurrency_and_returns_copies(self):
        def put(i):
            bridge_play._cache_put(i, {"urls": [str(i)]})
        with ThreadPoolExecutor(max_workers=12) as pool:
            list(pool.map(put, range(1000)))
        self.assertEqual(len(bridge_play._cache), bridge_play.CACHE_CAPACITY)
        key = next(iter(bridge_play._cache))
        value = bridge_play._cache_get(key, time.monotonic())
        value["urls"].append("changed")
        self.assertEqual(len(bridge_play._cache_get(key, time.monotonic())["urls"]), 1)

    def test_invalid_resolve_id_rejected_before_auth_or_network(self):
        with patch.object(bridge_play, "_auth") as auth:
            with self.assertRaises(ValueError):
                bridge_play.resolve("../bad")
            auth.assert_not_called()


class DownloadTests(unittest.TestCase):
    def response(self, *, code=200, headers=None, chunks=None):
        r = Mock(status_code=code, headers=headers or {"content-type": "image/jpeg"})
        r.iter_content.return_value = iter(chunks or [b"x" * 600])
        return r

    def test_numeric_id_and_containment_symlink(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            self.assertEqual(cover_path(root, "123"), root.resolve() / "123.jpg")
            for bad in ["../x", "1/2", "１２３", "1\\2", "1:ads", "", "1" * 25]:
                with self.assertRaises(ValueError):
                    aweme_id(bad)
            try:
                (root / "123.jpg").symlink_to(root.parent / "outside.jpg")
            except OSError:
                return  # Windows may deny symlink privilege; other assertions still run.
            with self.assertRaises(ValueError):
                cover_path(root, "123")

    def test_url_allowlist_exact_suffix_https_and_no_credentials(self):
        for bad in ["http://p3.douyinpic.com/a", "https://127.0.0.1/a", "https://localhost/a",
                    "https://p3.douyinpic.com.evil.test/a", "https://user@p3.douyinpic.com/a",
                    "file:///tmp/a", "https://p3.douyinpic.com:8443/a"]:
            with self.assertRaises(ValueError):
                media_url(bad)
        self.assertEqual(media_url("https://p3.douyinpic.com/a"), "https://p3.douyinpic.com/a")

    def test_redirect_checked_before_request(self):
        r = self.response(code=302, headers={"location": "http://127.0.0.1/private"})
        get = Mock(return_value=r)
        with self.assertRaises(ValueError):
            open_media(get, "https://p3.douyinpic.com/a")
        self.assertEqual(get.call_count, 1)
        self.assertTrue(get.call_args.kwargs["verify"])
        self.assertFalse(get.call_args.kwargs["allow_redirects"])
        r.close.assert_called_once()

    def test_stream_and_header_size_limits_close_response(self):
        for r in [self.response(headers={"content-type": "image/jpeg", "content-length": str(MAX_COVER_BYTES + 1)}),
                  self.response(chunks=[b"x" * MAX_COVER_BYTES, b"x"]),
                  self.response(headers={"content-type": "text/html"})]:
            with self.assertRaises(ValueError):
                download_cover(Mock(return_value=r), "https://p3.douyinpic.com/a")
            r.close.assert_called_once()

    def test_valid_cover_and_tls_failure_propagate(self):
        get = Mock(return_value=self.response())
        self.assertEqual(len(download_cover(get, "https://p3.douyinpic.com/a")), 600)
        with self.assertRaises(ssl.SSLError):
            download_cover(Mock(side_effect=ssl.SSLError("certificate failed")), "https://p3.douyinpic.com/a")

    def test_probe_never_swallows_tls_failure(self):
        from utils import http_client
        with patch.object(http_client, "get", side_effect=ssl.SSLError("certificate failed")):
            with self.assertRaisesRegex(RuntimeError, "TLS"):
                bridge_play.probe_url("https://v11-weba.douyinvod.com/a")


class QualityTests(unittest.TestCase):
    def test_targeted_python_sources_parse_and_no_tls_disable(self):
        sources = ["bridge_security.py", "bridge_private.py", "bridge_local_http.py", "play_resolve.py",
                   "bridge_play.py", "douyin_lib.py", "douyin_like_http.py", "douyin_fav_http.py",
                   "douyin_signer/utils/dy_util.py", "douyin_signer/utils/http_client.py",
                   "douyin_signer/utils/bd_ticket.py", "douyin_signer/utils/dtrait.py"]
        for name in sources:
            with self.subTest(name=name):
                tree = ast.parse((ROOT / name).read_text(encoding="utf-8-sig"), filename=name)
                for node in ast.walk(tree):
                    if isinstance(node, ast.keyword) and node.arg == "verify":
                        self.assertFalse(isinstance(node.value, ast.Constant) and node.value.value is False)

    def test_launcher_exact_allowlist_and_check_has_no_probe_file(self):
        script = (ROOT / "update-launcher.vbs").read_text()
        self.assertNotIn("InStr(uri", script)
        self.assertIn('Select Case uri', script)
        self.assertIn('WScript.Quit 2', script)
        self.assertNotIn('bridge_probe_deps.py', (ROOT / 'install.ps1').read_text(encoding='utf-8-sig'))

    def test_frontend_only_fetches_via_capability_wrapper(self):
        import re
        script = (ROOT / "assets/frontend/bridge.js").read_text(encoding="utf-8")
        self.assertEqual(len(re.findall(r"(?<![\w])fetch\s*\(", script)), 1)
        self.assertNotIn("navigator.sendBeacon(", script)
        self.assertIn("'X-Bridge-Token': token", script)
        self.assertIn('src="bridge-auth.js"', load_template())


if __name__ == "__main__":
    unittest.main(verbosity=2)
