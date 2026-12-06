"""Offline resolver binding and threaded-write regressions; isolated ports/data."""
import json
import socket
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch
from urllib.request import Request, build_opener, ProxyHandler

import bridge_exclude
import play_resolve


class ResolverLifecycleTests(unittest.TestCase):
    def test_duplicate_listener_rejected_and_port_reusable_after_close(self):
        for _ in range(4):
            first = play_resolve.BridgeHTTPServer(('127.0.0.1', 0), play_resolve.Handler)
            address = first.server_address
            try:
                with self.assertRaises(OSError):
                    duplicate = play_resolve.BridgeHTTPServer(address, play_resolve.Handler)
                    duplicate.server_close()
            finally:
                first.server_close()
            # No requests were accepted, so immediate restart must remain possible.
            replacement = play_resolve.BridgeHTTPServer(address, play_resolve.Handler)
            replacement.server_close()

    def test_parallel_http_exclude_keeps_every_record(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(bridge_exclude, 'EXCLUDE', Path(directory) / 'exclude.json'), patch.object(play_resolve, 'log'):
                server = play_resolve.BridgeHTTPServer(('127.0.0.1', 0), play_resolve.Handler, token='synthetic-capability')
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                base = 'http://127.0.0.1:' + str(server.server_port)
                def send(i):
                    http = build_opener(ProxyHandler({}))
                    body = json.dumps({'id':str(i),'tab':'other' if i%2 else 'hot'}).encode()
                    request = Request(base + '/exclude',data=body,headers={'Content-Type':'application/json', 'X-Bridge-Token':'synthetic-capability'})
                    with http.open(request, timeout=15) as response:
                        result = json.load(response)
                        self.assertTrue(result['ok'])
                try:
                    with ThreadPoolExecutor(max_workers=12) as pool:
                        list(pool.map(send, range(64)))
                    self.assertEqual(bridge_exclude.ids('hot'), {str(i) for i in range(0,64,2)})
                    self.assertEqual(bridge_exclude.ids('other'), {str(i) for i in range(1,64,2)})
                    self.assertEqual(list(Path(directory).glob('*.tmp')), [])
                finally:
                    server.shutdown()
                    server.server_close()
                    thread.join(timeout=5)


if __name__ == '__main__':
    unittest.main(verbosity=2)
