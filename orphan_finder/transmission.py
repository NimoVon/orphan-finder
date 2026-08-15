"""Transmission RPC 客户端。

RPC 默认监听 http://<host>:9091/transmission/rpc，需先获取
X-Transmission-Session-Id（首次请求返回 409 + 该头）。可选基本认证。
参考：https://github.com/transmission/transmission/blob/main/docs/rpc-spec.md
"""

from __future__ import annotations

import json

from .model import ClientError, TorrentFile, http_request, json_response


class TransmissionClient:
    RPC_PATH = "/transmission/rpc"

    def __init__(self, url: str, username: str = "", password: str = "", timeout: int = 30):
        self.base = url.rstrip("/")
        self.username = username
        self.password = password
        self.timeout = timeout
        self._session_id: str | None = None

    def _rpc(self, method: str, arguments: dict | None = None) -> dict:
        payload = json.dumps({"method": method, "arguments": arguments or {}}).encode("utf-8")

        def attempt(session_id: str | None) -> tuple[int, dict, bytes]:
            headers = {"Content-Type": "application/json"}
            if session_id:
                headers["X-Transmission-Session-Id"] = session_id
            return http_request(
                self.base + self.RPC_PATH, method="POST", data=payload, headers=headers,
                timeout=self.timeout, username=self.username, password=self.password,
            )

        status, headers, body = attempt(self._session_id)
        if status == 409:  # 需要新的 session id
            sid = headers.get("X-Transmission-Session-Id")
            if not sid:
                raise ClientError("Transmission 返回 409 但未携带 X-Transmission-Session-Id")
            self._session_id = sid
            status, headers, body = attempt(self._session_id)
        if status != 200:
            raise ClientError(f"Transmission RPC {method} 返回 HTTP {status}")
        result = json_response(status, body, "Transmission")
        if result.get("result") != "success":
            raise ClientError(f"Transmission RPC {method} 失败：{result.get('result')}")
        return result

    def list_torrent_files(self) -> list[TorrentFile]:
        result = self._rpc("torrent-get", {
            "fields": ["id", "hashString", "name", "downloadDir", "files"],
        })
        entries: list[TorrentFile] = []
        for t in (result.get("arguments") or {}).get("torrents", []):
            download_dir = (t.get("downloadDir") or "").rstrip("/")
            torrent_name = str(t.get("name", ""))
            info_hash = str(t.get("hashString", ""))
            for f in t.get("files", []):
                rel = str(f.get("name", "")).strip("/")
                size = int(f.get("length", 0) or 0)
                if not rel:
                    continue
                entries.append(TorrentFile(
                    linux_path=f"{download_dir}/{rel}",
                    size=size,
                    torrent_name=torrent_name,
                    info_hash=info_hash,
                    client="Transmission",
                ))
        return entries
