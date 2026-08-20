"""本地 Web UI 后端。

启动一个仅监听 127.0.0.1 的 HTTP 服务器（默认端口 23410），提供：
  GET  /              前端页面
  GET  /api/config    当前配置（密码脱敏）
  POST /api/config    保存配置到 config.json
  POST /api/run       后台启动一次扫描
  GET  /api/status    任务状态 + 实时日志
  GET  /api/result    最近一次报告结果 JSON

零第三方依赖，纯标准库。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Optional

from .cli import ExecuteError, execute
from .config import default_config_dict, load_config
from .deleter import DeleteError, delete_items, empty_trash, restore_trash, trash_status
from .report import build_json

MASK = "******"  # 密码占位符


def _delete_log_path() -> str:
    """删除/回收站操作日志路径（候选 10：单一来源）。"""
    return str(Path.cwd() / "delete_history.json")


class WebUIState:
    """后端共享状态：配置、任务状态、日志、最近结果。"""

    def __init__(self, config_path: Path):
        self.config_path = config_path
        self.config: dict = self._load_config()
        self.lock = threading.Lock()
        self.status = "idle"          # idle | running | done | failed
        self.logs: list[str] = []
        self.text: str = ""
        self.result: dict | None = None
        self._worker: Optional[threading.Thread] = None
        self.log_path: str = _delete_log_path()

    # ---- 配置 ----
    def _load_config(self) -> dict:
        if self.config_path.is_file():
            try:
                with open(self.config_path, "r", encoding="utf-8") as f:
                    return json.load(f)
            except (ValueError, OSError):
                pass
        return default_config_dict()

    def save_config(self, data: dict) -> dict:
        """保存配置。密码为 MASK 时保留原值。"""
        current = self.config
        for key in ("qb", "transmission"):
            cur = current.get(key) or {}
            new = data.get(key) or {}
            for field in ("username", "password"):
                if field == "password" and new.get(field) == MASK:
                    new[field] = cur.get(field, "")
            data[key] = new
        with open(self.config_path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        self.config = data
        return self.public_config()

    def public_config(self) -> dict:
        """返回给前端的配置（密码脱敏）。"""
        data = json.loads(json.dumps(self.config))  # 深拷贝
        for key in ("qb", "transmission"):
            sec = data.get(key) or {}
            if sec.get("password"):
                sec["password"] = MASK
        return data

    # ---- 任务 ----
    def start_run(self) -> bool:
        """启动后台扫描；已在运行时返回 False。"""
        with self.lock:
            if self.status == "running":
                return False
            self.status = "running"
            self.logs = []
            self.text = ""
            self.result = None
            self._worker = threading.Thread(target=self._run, daemon=True)
            self._worker.start()
        return True

    def append_log(self, msg: str) -> None:
        self.logs.append(str(msg))

    def _run(self) -> None:
        # 从已保存的配置文件重新加载（保证与 UI 显示一致）
        cfg = load_config(str(self.config_path), argparse.Namespace())
        try:
            exec_result = execute(cfg, log=self.append_log)
            with self.lock:
                self.text = exec_result.text
                self.result = build_json(exec_result.result)
                self.status = "done"
        except ExecuteError as e:
            self.append_log(f"错误: {e}")
            with self.lock:
                self.status = "failed"
        except Exception as e:  # noqa: BLE001
            self.append_log(f"异常: {e}")
            self.append_log(traceback.format_exc())
            with self.lock:
                self.status = "failed"

    def status_payload(self) -> dict:
        with self.lock:
            return {
                "status": self.status,
                "logs": list(self.logs),
                "has_result": self.result is not None,
            }

    def result_payload(self) -> dict:
        with self.lock:
            return {
                "status": self.status,
                "text": self.text,
                "result": self.result,
            }


class WebUIHandler(BaseHTTPRequestHandler):
    server: "WebUIServer"  # type: ignore[assignment]

    # ---- 工具 ----
    def log_message(self, fmt, *args):  # 静默访问日志
        pass

    def _json(self, obj, status: int = 200) -> None:
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.end_headers()
        self.wfile.write(body)

    def _html(self, body: bytes, status: int = 200) -> None:
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.end_headers()
        self.wfile.write(body)

    def _read_body(self) -> dict:
        length = int(self.headers.get("Content-Length", 0) or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            return json.loads(raw.decode("utf-8")) if raw else {}
        except ValueError:
            return {}

    def _delete_endpoint(self, fn, data: dict) -> None:
        """候选 10：删除类端点统一处理（confirm 读取、DeleteError → 400、log_path）。"""
        try:
            result = fn(
                scan_roots=self.server.state.config.get("scan", []),
                items=data.get("items", []),
                confirm=bool(data.get("confirm", False)),
                log_path=self.server.state.log_path,
            )
            self._json(result)
        except DeleteError as e:
            self._json({"error": str(e)}, 400)
    # ---- 路由 ----
    def do_GET(self) -> None:
        if self.path == "/" or self.path == "/index.html":
            index = Path(__file__).parent / "webui" / "index.html"
            if index.is_file():
                self._html(index.read_bytes())
            else:
                self._html(b"index.html not found", 500)
        elif self.path == "/api/config":
            self._json(self.server.state.public_config())
        elif self.path == "/api/status":
            self._json(self.server.state.status_payload())
        elif self.path == "/api/result":
            self._json(self.server.state.result_payload())
        elif self.path == "/api/trash":
            self._json(trash_status(self.server.state.config.get("scan", [])))
        else:
            self._json({"error": "not found"}, 404)

    def do_POST(self) -> None:
        if self.path == "/api/config":
            data = self._read_body()
            try:
                self._json(self.server.state.save_config(data))
            except OSError as e:
                self._json({"error": f"配置保存失败: {e}"}, 500)
        elif self.path == "/api/run":
            ok = self.server.state.start_run()
            if ok:
                self._json({"ok": True})
            else:
                self._json({"error": "任务运行中"}, 409)
        elif self.path == "/api/delete":
            data = self._read_body()
            self._delete_endpoint(lambda scan_roots, items, confirm, log_path: delete_items(
                items=items, mode=data.get("mode", "trash"),
                scan_roots=scan_roots, log_path=log_path, confirm=confirm,
            ), data)
        elif self.path == "/api/trash/empty":
            self._delete_endpoint(empty_trash, self._read_body())
        elif self.path == "/api/trash/restore":
            self._delete_endpoint(restore_trash, self._read_body())
        else:
            self._json({"error": "not found"}, 404)


class WebUIServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, addr, handler, state: WebUIState):
        super().__init__(addr, handler)
        self.state = state


def run_webui(config_file: Optional[str] = None, port: int = 23410,
              host: str = "127.0.0.1") -> int:
    """启动 Web UI 并阻塞（Ctrl+C 退出）。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass

    config_path = Path(config_file) if config_file else Path.cwd() / "config.json"
    state = WebUIState(config_path)
    try:
        server = WebUIServer((host, port), WebUIHandler, state)
    except OSError as e:
        print(f"无法启动 Web UI（端口 {port} 可能被占用）: {e}", file=sys.stderr)
        return 1

    url = f"http://{host}:{port}"
    print("=" * 56)
    print("孤儿文件查找工具 - Web UI")
    print(f"请用浏览器打开: {url}")
    print(f"配置文件    : {config_path}")
    print("按 Ctrl+C 退出")
    print("=" * 56)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="启动孤儿文件查找工具 Web UI")
    parser.add_argument("--config", help="配置文件路径（默认 ./config.json）")
    parser.add_argument("--port", type=int, default=23410, help="监听端口（默认 23410）")
    parser.add_argument("--host", default="127.0.0.1", help="监听地址（默认 127.0.0.1）")
    args = parser.parse_args()
    sys.exit(run_webui(config_file=args.config, port=args.port, host=args.host))
