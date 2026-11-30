import io
import unittest
from email.message import Message

from panweb import proxy_body, upstream
from panweb.proxy_body import BodyError


def message(**headers):
    out = Message()
    for name, value in headers.items():
        out[name] = value
    return out


class RequestBodyTests(unittest.TestCase):
    def read(self, raw, headers=None, limit=1024):
        return proxy_body.read_request_body(headers or message(), io.BytesIO(raw), limit)

    def assert_body_error(self, status, raw, headers=None, limit=1024):
        with self.assertRaises(BodyError) as caught:
            self.read(raw, headers, limit)
        self.assertEqual(caught.exception.status, status)

    def test_content_length_and_no_body(self):
        self.assertEqual(self.read(b"hello", message(**{"Content-Length": "5"})), b"hello")
        self.assertIsNone(self.read(b"", message(**{"Content-Length": "0"})))
        self.assertIsNone(self.read(b"", message()))

    def test_invalid_content_lengths_are_rejected(self):
        for value in ("-1", "+5", "5, 5", "five", ""):
            with self.subTest(value=value):
                self.assert_body_error(400, b"", message(**{"Content-Length": value}))

    def test_duplicate_framing_headers_are_rejected(self):
        headers = Message()
        headers["Content-Length"] = "5"
        headers["Content-Length"] = "5"
        self.assert_body_error(400, b"hello", headers)
        headers = Message()
        headers["Transfer-Encoding"] = "chunked"
        headers["Transfer-Encoding"] = "chunked"
        self.assert_body_error(400, b"0\r\n\r\n", headers)

    def test_transfer_encoding_and_content_length_conflict_is_rejected(self):
        headers = message(**{"Transfer-Encoding": "chunked", "Content-Length": "999"})
        self.assert_body_error(400, b"5\r\nhello\r\n0\r\n\r\n", headers)

    def test_unsupported_transfer_codings_are_rejected(self):
        for value in ("gzip", "gzip, chunked", "chunked, gzip"):
            with self.subTest(value=value):
                self.assert_body_error(411, b"", message(**{"Transfer-Encoding": value}))

    def test_chunked_extensions_and_trailers_are_accepted(self):
        raw = b"5;name=value\r\nhello\r\n0\r\nX-Trace: ok\r\n\r\n"
        self.assertEqual(self.read(raw, message(**{"Transfer-Encoding": "chunked"})), b"hello")

    def test_negative_and_oversized_chunk_sizes_are_rejected(self):
        for size in (b"-1", b"+1", b"xyz", b"10000000000000000"):
            with self.subTest(size=size):
                self.assert_body_error(400, size + b"\r\n",
                                       message(**{"Transfer-Encoding": "chunked"}))
        self.assert_body_error(413, b"401\r\n", message(**{"Transfer-Encoding": "chunked"}))

    def test_bare_lf_lines_are_rejected(self):
        headers = message(**{"Transfer-Encoding": "chunked"})
        # 块大小、块分隔符、trailer 都必须是 CRLF；裸 LF 会被拒绝。
        self.assert_body_error(400, b"5\nhello\r\n0\r\n\r\n", headers)
        self.assert_body_error(400, b"5\r\nhello\n0\r\n\r\n", headers)
        self.assert_body_error(400, b"0\r\nX-Trace: ok\n\r\n", headers)

    def test_chunk_separator_and_incomplete_body_are_rejected(self):
        headers = message(**{"Transfer-Encoding": "chunked"})
        self.assert_body_error(400, b"5\r\nhello\n0\r\n\r\n", headers)
        self.assert_body_error(400, b"5\r\nhell", headers)

    def test_trailer_eof_malformed_and_size_limit_are_rejected(self):
        headers = message(**{"Transfer-Encoding": "chunked"})
        self.assert_body_error(400, b"0\r\n", headers)
        self.assert_body_error(400, b"0\r\nNot-A-Header\r\n\r\n", headers)
        raw = b"0\r\nX-Long: " + b"a" * proxy_body.MAX_TRAILER_BYTES + b"\r\n\r\n"
        self.assert_body_error(400, raw, headers)

    def test_forwarding_drops_inbound_framing_headers(self):
        items = [("Content-Length", "999"), ("Transfer-Encoding", "chunked"),
                 ("Trailer", "X-End"), ("Host", "public.example")]
        forwarded = dict(upstream.forward_headers(items, "127.0.0.1",
                                                 host_value="127.0.0.1:3000"))
        for name in ("Content-Length", "Transfer-Encoding", "Trailer"):
            self.assertNotIn(name, forwarded)


if __name__ == "__main__":
    unittest.main()
