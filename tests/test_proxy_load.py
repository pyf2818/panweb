"""代理并发：并发 HTTP 与并行 WebSocket 会话必须互不串线、互不拖死。"""
import base64
import os
import socket
import threading
import unittest
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from helpers import temp_home
from panweb import runtime, store
from panweb.proxy import ProxyHandler, ProxyServer
from test_websocket import EchoWsServer, read_frame, send_masked_text

CLIENTS = 24
ROUNDS = 6

BODY_PAD = b"x" * 4096


class LoadBackend(BaseHTTPRequestHandler):
    """稳定返回 200 + 请求路径回显，用来判断并发下有没有串响应。"""

    server_version = "load-backend/1.0"

    def log_message(self, fmt, *args):
        pass

    def do_GET(self):
        body = self.path.encode("utf-8") + b"|" + BODY_PAD
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class LoadBackendServer(ThreadingHTTPServer):
    """测试后端也要有足够 backlog，否则压的就是测试桩而不是代理。"""

    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 128


class ProxyLoadTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ctx = temp_home("panweb-load-")
        cls.ctx.__enter__()
        store.ensure_private_dirs()
        cls.backend = LoadBackendServer(("127.0.0.1", 0), LoadBackend)
        cls.backend_port = cls.backend.server_address[1]
        threading.Thread(target=cls.backend.serve_forever,
                         daemon=True).start()
        cls.server = ProxyServer(("127.0.0.1", 0), ProxyHandler)
        cls.server.entry_id = "load1"
        cls.server.serve_dir = None
        cls.server.target_host = "127.0.0.1"
        cls.server.target_port = cls.backend_port
        cls.server.entry_cache = None
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever,
                         daemon=True).start()
        store.save_json(runtime.STATE_FILE, [{
            "id": "load1", "name": "并发演示", "kind": "port",
            "target": cls.backend_port, "proxy_port": cls.port,
            "url": "https://load.trycloudflare.com"}])

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.backend.shutdown()
        cls.backend.server_close()
        cls.ctx.__exit__(None, None, None)

    def test_parallel_requests_do_not_cross_answers(self):
        errors = []
        lock = threading.Lock()

        def worker(client):
            for round_no in range(ROUNDS):
                path = "/c%d/r%d" % (client, round_no)
                try:
                    conn = HTTPConnection("127.0.0.1", self.port, timeout=10)
                    try:
                        conn.request("GET", path,
                                     headers={"Accept": "text/plain"})
                        resp = conn.getresponse()
                        body = resp.read()
                    finally:
                        conn.close()
                    if resp.status != 200:
                        raise AssertionError("状态码 %s" % resp.status)
                    if not body.startswith(path.encode()):
                        raise AssertionError("响应串线：%r" % body[:40])
                except Exception as e:  # noqa: BLE001 - 汇总所有失败
                    with lock:
                        errors.append("%s: %s" % (path, e))

        threads = [threading.Thread(target=worker, args=(i,))
                   for i in range(CLIENTS)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(60)
        self.assertFalse([t for t in threads if t.is_alive()], "有请求线程未结束")
        self.assertEqual(errors, [], "并发请求失败 %d 个" % len(errors))

    def test_parallel_websocket_sessions_stay_isolated(self):
        ws_backend = EchoWsServer()
        self.addCleanup(ws_backend.close)
        proxy = ProxyServer(("127.0.0.1", 0), ProxyHandler)
        proxy.entry_id = "ws-load"
        proxy.serve_dir = None
        proxy.target_host = "127.0.0.1"
        proxy.target_port = ws_backend.port
        proxy.entry_cache = None
        threading.Thread(target=proxy.serve_forever, daemon=True).start()
        self.addCleanup(proxy.server_close)
        self.addCleanup(proxy.shutdown)
        port = proxy.server_address[1]

        def session(index):
            conn = socket.create_connection(("127.0.0.1", port), timeout=10)
            try:
                key = base64.b64encode(os.urandom(16)).decode("ascii")
                conn.sendall((
                    "GET /ws/%d HTTP/1.1\r\n"
                    "Host: 127.0.0.1:%d\r\n"
                    "Upgrade: websocket\r\n"
                    "Connection: Upgrade\r\n"
                    "Sec-WebSocket-Key: %s\r\n"
                    "Sec-WebSocket-Version: 13\r\n"
                    "\r\n" % (index, port, key)).encode("ascii"))
                head = b""
                while b"\r\n\r\n" not in head:
                    chunk = conn.recv(4096)
                    if not chunk:
                        raise AssertionError("握手被提前关闭")
                    head += chunk
                if b" 101 " not in head.split(b"\r\n", 1)[0]:
                    raise AssertionError("握手失败：%r" % head[:60])
                send_masked_text(conn, "hello-%d" % index)
                opcode, payload = read_frame(conn)
                expect = b"echo:hello-%d" % index
                if opcode != 0x1 or payload != expect:
                    raise AssertionError("会话串线：%r" % payload[:40])
            finally:
                conn.close()

        errors = []

        def worker(index):
            try:
                session(index)
            except Exception as e:  # noqa: BLE001 - 汇总所有失败
                errors.append("会话 %d：%s" % (index, e))

        threads = [threading.Thread(target=worker, args=(i,))
                   for i in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(60)
        self.assertFalse([t for t in threads if t.is_alive()], "有 WS 会话未结束")
        self.assertEqual(errors, [])


if __name__ == "__main__":
    unittest.main()
