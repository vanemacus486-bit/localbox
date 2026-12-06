"""Read-only comment pages, using the selected playback account's signer/cookie.

No comment/profile/library persistence. Never forward upstream errors or auth data.
"""
import re
import threading

from bridge_security import aweme_id


# Leave the shared HTTP worker pool available for playback resolution.
_SLOTS = threading.BoundedSemaphore(4)


class CommentsError(RuntimeError):
    def __init__(self, kind, message):
        super().__init__(message)
        self.kind = kind


def _number(value, maximum=2**63 - 1):
    raw = str(value)
    if not re.fullmatch(r"[0-9]{1,19}", raw) or int(raw) > maximum:
        raise ValueError("invalid comment pagination")
    return int(raw)


def _text(value, limit=4000):
    return value[:limit] if isinstance(value, str) else ""


def _count(value):
    try:
        return _number(value)
    except ValueError:
        return 0


def _comment(row):
    if not isinstance(row, dict):
        raise CommentsError("response", "评论数据格式异常，请重试")
    try:
        cid = aweme_id(row.get("cid"))
    except (ValueError, TypeError):
        raise CommentsError("response", "评论数据格式异常，请重试") from None
    user = row.get("user") if isinstance(row.get("user"), dict) else {}
    return {"id": cid, "text": _text(row.get("text")),
            "author": _text(user.get("nickname"), 120) or "抖音用户",
            "likes": _count(row.get("digg_count")),
            "created_at": _count(row.get("create_time")),
            "location": _text(row.get("ip_label"), 80),
            "reply_count": _count(row.get("reply_comment_total"))}


def _request(aid, cursor, count, comment_id):
    # _auth resolves TEMPLATE from bridge_paths: the same account as /resolve.
    import bridge_play
    try:
        library, auth = bridge_play._auth()
    except Exception:
        raise CommentsError("cookie", "无法读取当前账号登录状态，请在设置中检查账号") from None
    from builder.header import HeaderBuilder, HeaderType
    from builder.params import Params
    refer = "https://www.douyin.com/video/" + aid
    headers = HeaderBuilder.build(HeaderType.GET)
    headers.set_referer(refer)
    headers.with_uifid(auth)
    headers.with_bd_readonly(auth)
    params = Params()
    params.add_param("device_platform", "webapp")
    params.add_param("aid", "6383")
    params.add_param("channel", "channel_pc_web")
    params.add_param("item_id" if comment_id else "aweme_id", aid)
    if comment_id:
        params.add_param("comment_id", comment_id)
    params.add_param("cursor", str(cursor))
    params.add_param("count", str(count))
    params.with_platform(auth=auth, url=refer, uifid=not bool(comment_id))
    params.with_a_bogus()
    endpoint = "https://www.douyin.com/aweme/v1/web/comment/list/"
    if comment_id:
        endpoint += "reply/"
    # Comments are outside secsdk PROTECTED_PATHS_GET. The captured reply
    # protocol omits UIFID; signed_url would append it back unconditionally.
    url = endpoint + "?" + params.toString()
    try:
        data, error = library._fetch(auth, url, headers.get())
    except Exception:
        raise CommentsError("cookie", "评论访问受限或登录已失效，请检查账号后重试") from None
    if data is None:
        raise CommentsError("net", "评论请求失败，可能遇到网络或访问限制，请重试")
    return data


def page(aid, cursor="0", count="20", comment_id=""):
    """Return a normalized page. Input errors are ValueError (HTTP 400)."""
    aid = aweme_id(aid)
    cursor = _number(cursor)
    count = _number(count, 50)
    if count < 1:
        raise ValueError("invalid count")
    comment_id = aweme_id(comment_id) if comment_id else ""
    if not _SLOTS.acquire(blocking=False):
        raise CommentsError("busy", "评论请求繁忙，请稍后重试")
    try:
        data = _request(aid, cursor, count, comment_id)
        if not isinstance(data, dict) or data.get("status_code") not in (0, None):
            raise CommentsError("response", "评论接口返回异常，请重试")
        rows = data.get("comments")
        if not isinstance(rows, list) or data.get("has_more") not in (0, 1, False, True):
            raise CommentsError("response", "评论数据不完整，请重试")
        try:
            next_cursor = _number(data.get("cursor"))
        except ValueError:
            raise CommentsError("response", "评论分页数据异常，请重试") from None
        more = bool(data["has_more"])
        if more and next_cursor <= cursor:
            raise CommentsError("pagination", "评论分页未前进，请重试")
        if len(rows) > 100:
            raise CommentsError("response", "评论数据超出单页限制，请重试")
        return {"ok": True, "aweme_id": aid, "comment_id": comment_id,
                "comments": [_comment(row) for row in rows],
                "cursor": str(next_cursor), "has_more": more,
                "total": _count(data.get("total"))}
    finally:
        _SLOTS.release()
