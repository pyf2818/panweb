"""读取公网代理的请求体：支持 chunked，拒绝歧义和畸形帧。"""
MAX_TRAILER_BYTES = 64 * 1024
MAX_LINE_BYTES = 64 * 1024
MAX_CHUNKS = 100000


class BodyError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


def _header_values(headers, name):
    get_all = getattr(headers, "get_all", None)
    if get_all:
        return get_all(name) or []
    value = headers.get(name)
    return [value] if value is not None else []


def _read_line(rfile):
    line = rfile.readline(MAX_LINE_BYTES + 1)
    if not line:
        raise BodyError(400, "chunked 请求体提前结束")
    if len(line) > MAX_LINE_BYTES or not line.endswith(b"\r\n"):
        raise BodyError(400, "chunked 请求行必须 CRLF 结尾")
    return line


def read_request_body(headers, rfile, limit):
    """返回 bytes 或 None；越界/畸形抛 BodyError（带 HTTP 状态）。"""
    transfer_encodings = _header_values(headers, "Transfer-Encoding")
    content_lengths = _header_values(headers, "Content-Length")
    if transfer_encodings and content_lengths:
        raise BodyError(400, "Transfer-Encoding 与 Content-Length 不能同时出现")
    if len(transfer_encodings) > 1 or len(content_lengths) > 1:
        raise BodyError(400, "Transfer-Encoding 或 Content-Length 不能重复")
    if transfer_encodings:
        tokens = [t.strip().lower() for t in transfer_encodings[0].split(",")
                  if t.strip()]
        if tokens != ["chunked"]:
            raise BodyError(411, "不支持的 Transfer-Encoding，请用 chunked 或 Content-Length")
        return _read_chunked(rfile, limit)
    if not content_lengths:
        return None
    raw_length = content_lengths[0].strip()
    if not raw_length.isascii() or not raw_length.isdigit():
        raise BodyError(400, "Content-Length 不合法")
    length = int(raw_length)
    if length > limit:
        raise BodyError(413, "请求体超过 %d MB 上限" % (limit // (1024 * 1024)))
    if length == 0:
        return None
    data = rfile.read(length)
    if len(data) != length:
        raise BodyError(400, "请求体不完整")
    return data


def _read_chunked(rfile, limit):
    body = bytearray()
    chunk_count = 0
    while True:
        line = _read_line(rfile)
        size_text = line.split(b";", 1)[0].strip()
        if not size_text or len(size_text) > 16 or any(
                c not in b"0123456789abcdefABCDEF" for c in size_text):
            raise BodyError(400, "chunked 块大小不合法")
        size = int(size_text, 16)
        if size == 0:
            _read_trailers(rfile)
            return bytes(body)
        chunk_count += 1
        if chunk_count > MAX_CHUNKS:
            raise BodyError(400, "chunked 块数量超过上限")
        if len(body) + size > limit:
            raise BodyError(413, "请求体超过 %d MB 上限" % (limit // (1024 * 1024)))
        data = rfile.read(size)
        if len(data) != size:
            raise BodyError(400, "chunked 数据不完整")
        body.extend(data)
        if _read_line(rfile) != b"\r\n":
            raise BodyError(400, "chunked 块分隔符不合法")


def _read_trailers(rfile):
    total = 0
    while True:
        line = _read_line(rfile)
        total += len(line)
        if total > MAX_TRAILER_BYTES:
            raise BodyError(400, "chunked trailer 超过上限")
        if line == b"\r\n":
            return
        content = line[:-2]
        name, separator, _value = content.partition(b":")
        if not separator or not name or any(c <= 32 or c >= 127 for c in name):
            raise BodyError(400, "chunked trailer 格式不合法")
        if any((c < 32 and c != 9) or c == 127 for c in content):
            raise BodyError(400, "chunked trailer 含控制字符")
