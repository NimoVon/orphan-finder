"""数据模型与公共 HTTP 工具。"""

from __future__ import annotations

import base64
import json
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass


class ClientError(Exception):
    """下载器 API 客户端错误。"""


@dataclass
class TorrentFile:
    """种子引用的一个文件（Linux 侧绝对路径）。"""
    linux_path: str
    size: int
    torrent_name: str
    info_hash: str
    client: str  # "qBittorrent" / "Transmission"


def http_request(
    url: str,
    method: str = "GET",
    data=None,
    headers: dict | None = None,
    timeout: int = 30,
    username: str = "",
    password: str = "",
    expect_status: int = 200,
) -> tuple[int, dict, bytes]:
    """发 HTTP 请求，返回 (状态码, 响应头, 响应体字节)。"""
    hdrs = dict(headers or {})
    if username:
        token = base64.b64encode(f"{username}:{password}".encode("utf-8")).decode("ascii")
        hdrs["Authorization"] = "Basic " + token
    body = None
    if data is not None:
        body = urllib.parse.urlencode(data).encode("utf-8") if isinstance(data, dict) else data
        hdrs.setdefault("Content-Type", "application/x-www-form-urlencoded")
    req = urllib.request.Request(url, data=body, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, dict(resp.headers), resp.read()
    except urllib.error.HTTPError as e:
        # 读取并关闭响应体，避免连接泄漏（如 Transmission 409 握手）
        try:
            body = e.read()
        finally:
            e.close()
        return e.code, dict(e.headers), body
    except urllib.error.URLError as e:
        raise ClientError(f"无法连接 {url}: {e.reason}") from e


def json_response(status: int, body: bytes, what: str):
    try:
        return json.loads(body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as e:
        raise ClientError(f"{what}：响应不是有效 JSON（HTTP {status}）：{body[:200]!r}") from e


def format_size(n: int) -> str:
    """格式化字节数为人类可读格式。"""
    size = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{size:.2f} {unit}" if unit != "B" else f"{int(size)} B"
        size /= 1024
    return f"{n} B"
