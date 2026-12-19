"""Small, side-effect-free boundaries shared by the builder and local service."""
import json
import re
from urllib.parse import urlsplit


_RUNTIME_TOKEN = re.compile(r"__(?:DATA|BATCHES|CATS|PROTOCOL|BUILD|SHELL|SNAPSHOT|FAVICON|MARK)__")


def html_json(value):
    """JSON safe inside an HTML script element (including literal end tags)."""
    text = json.dumps(value, ensure_ascii=False, allow_nan=False)
    for char, escaped in (("&", "\\u0026"), ("<", "\\u003c"), (">", "\\u003e"),
                          ("\u2028", "\\u2028"), ("\u2029", "\\u2029")):
        text = text.replace(char, escaped)
    return text


def render_page(template, *, data, batches, cats, protocol, build, snapshot, favicon, mark,
                shell=""):
    """Substitute original template tokens once; inserted data is never re-scanned."""
    values = {"DATA": html_json(data), "BATCHES": html_json(batches),
              "CATS": html_json(cats), "PROTOCOL": html_json(protocol),
              "BUILD": str(int(build)), "SHELL": html_json(shell), "SNAPSHOT": snapshot,
              "FAVICON": favicon, "MARK": mark}
    return _RUNTIME_TOKEN.sub(lambda m: values[m.group()[2:-2]], template)


def aweme_id(value):
    value = str(value)
    if not re.fullmatch(r"[0-9]{1,24}", value):
        raise ValueError("invalid aweme_id")
    return value


def cover_path(directory, value):
    root = directory.resolve()
    target = (root / (aweme_id(value) + ".jpg")).resolve()
    if target.parent != root:
        raise ValueError("cover path escapes directory")
    return target


def media_url(value):
    """Only HTTPS Douyin/ByteDance CDN names, including redirect destinations."""
    url = urlsplit(value)
    host = (url.hostname or "").lower()
    domains = ("douyin.com", "douyinvod.com", "douyinpic.com", "byteimg.com",
               "ibytedtos.com", "pstatp.com", "snssdk.com", "bdxiguaimg.com")
    if (url.scheme != "https" or url.username or url.password or url.port not in (None, 443)
            or not any(host == d or host.endswith("." + d) for d in domains)):
        raise ValueError("untrusted media URL")
    return value


def raise_tls_failure(error):
    """Prevent legacy best-effort fallbacks from swallowing certificate failures."""
    code = getattr(error, "code", None)
    if (code in (35, 51, 58, 59, 60, 64, 66, 77, 80, 82, 83, 90, 91)
            or "ssl" in type(error).__name__.lower()
            or "certificate" in str(error).lower()):
        raise RuntimeError("TLS verification/handshake failed; check the trusted CA configuration") from error


def open_media(get, url, **options):
    """Validate each HTTPS redirect before sending a request; caller closes result."""
    from urllib.parse import urljoin
    for _ in range(4):
        response = get(media_url(url), allow_redirects=False, verify=True, stream=True, **options)
        if response.status_code not in (301, 302, 303, 307, 308):
            return response
        location = response.headers.get("location", "")
        response.close()
        if not location:
            raise ValueError("missing media redirect location")
        url = urljoin(url, location)
    raise ValueError("too many media redirects")


MAX_COVER_BYTES = 5 * 1024 * 1024


def download_cover(get, url, **options):
    response = open_media(get, url, **options)
    try:
        if response.status_code != 200:
            raise ValueError("cover HTTP status")
        kind = response.headers.get("content-type", "").lower()
        if not kind.startswith("image/"):
            raise ValueError("cover is not an image")
        length = response.headers.get("content-length")
        if length and int(length) > MAX_COVER_BYTES:
            raise ValueError("cover too large")
        result = bytearray()
        for chunk in response.iter_content(64 * 1024):
            if len(result) + len(chunk) > MAX_COVER_BYTES:
                raise ValueError("cover too large")
            result.extend(chunk)
        if len(result) <= 500:
            raise ValueError("cover too small")
        return bytes(result)
    finally:
        response.close()
