"""qBittorrent WebUI API 客户端。

需要 qBittorrent 启用 WebUI（工具 > 选项 > Web UI），默认 http://<host>:8080。
参考：https://github.com/qbittorrent/qBittorrent/wiki/WebUI-API-(qBittorrent-4.1)
"""

from __future__ import annotations

import urllib.parse

from .model import ClientError, TorrentFile, http_request, json_response


class QbittorrentClient:
    def __init__(self, url: str, username: str = "", password: str = "", timeout: int = 30):
        self.base = url.rstrip("/")
        self.username = username
        self.password = password
        self.timeout = timeout

    # ---- 内部请求 ----
    def _get(self, path: str, params: dict | None = None) -> list | dict:
        qs = ("?" + urllib.parse.urlencode(params)) if params else ""
        status, headers, body = http_request(
            self.base + path + qs, timeout=self.timeout,
            username=self.username, password=self.password,
        )
        if status != 200:
            raise ClientError(f"qBittorrent {path} 返回 HTTP {status}")
        return json_response(status, body, "qBittorrent")

    def _post(self, path: str, data: dict) -> str:
        status, headers, body = http_request(
            self.base + path, method="POST", data=data, timeout=self.timeout,
            username=self.username, password=self.password,
        )
        if status != 200:
            raise ClientError(f"qBittorrent {path} 返回 HTTP {status}")
        return body.decode("utf-8", "replace")

    # ---- 对外接口 ----
    def login(self) -> None:
        """WebUI 需要认证时先登录（可选调用）。"""
        if not (self.username or self.password):
            return
        resp = self._post("/api/v2/auth/login", {"username": self.username, "password": self.password})
        if "Ok." not in resp:
            raise ClientError("qBittorrent 登录失败：用户名或密码错误")

    def list_torrent_files(self) -> list[TorrentFile]:
        """拉取所有种子及其文件，返回 TorrentFile 列表（Linux 绝对路径）。"""
        torrents = self._get("/api/v2/torrents/info")
        if not isinstance(torrents, list):
            raise ClientError("qBittorrent /api/v2/torrents/info 返回格式异常")

        entries: list[TorrentFile] = []
        for t in torrents:
            info_hash = str(t.get("hash", ""))
            save_path = (t.get("save_path") or "").rstrip("/")
            torrent_name = str(t.get("name", ""))
            files = self._get("/api/v2/torrents/files", {"hash": info_hash})
            if not isinstance(files, list):
                continue
            for f in files:
                rel = str(f.get("name", "")).strip("/")
                size = int(f.get("size", 0) or 0)
                if not rel:
                    continue
                entries.append(TorrentFile(
                    linux_path=f"{save_path}/{rel}",
                    size=size,
                    torrent_name=torrent_name,
                    info_hash=info_hash,
                    client="qBittorrent",
                ))
        return entries
