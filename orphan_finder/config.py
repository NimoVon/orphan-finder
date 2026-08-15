"""配置加载：支持 JSON 配置文件 + 命令行参数覆盖 + 环境变量。"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import List, Optional, Tuple


@dataclass
class Config:
    qb_url: str = ""
    qb_username: str = ""
    qb_password: str = ""
    tr_url: str = ""
    tr_username: str = ""
    tr_password: str = ""
    path_maps: List[Tuple[str, str]] = field(default_factory=list)  # (linux前缀, windows前缀)
    scan: List[str] = field(default_factory=list)                   # 要扫描的 Windows 根目录
    verify_hash: bool = False
    threads: int = 8
    timeout: int = 30
    exclude: List[str] = field(default_factory=list)                # glob 排除规则
    json_out: str = ""                                              # 可选 JSON 报告输出路径


def _env(name: str) -> str:
    return os.environ.get(name, "")


def default_config_dict() -> dict:
    """配置结构的唯一权威定义（候选 3：schema 单一来源）。

    cli.CONFIG_TEMPLATE 与 webui 的默认配置均由本函数生成。
    """
    return {
        "qb": {"url": "http://192.168.1.10:8080", "username": "admin", "password": ""},
        "transmission": {"url": "http://192.168.1.10:9091", "username": "", "password": ""},
        "path_maps": [
            ["/mnt/nas/media", "Z:/media"],
            ["/mnt/nas/downloads", "Z:/downloads"],
        ],
        "scan": ["Z:/media", "Z:/downloads"],
        "verify_hash": False,
        "threads": 8,
        "timeout": 30,
        "exclude": [],
        "json_out": "",
    }


def load_config(config_file: Optional[str], args) -> Config:
    """合并顺序：默认值 < 配置文件 < 命令行参数 < 环境变量密码。"""
    cfg = Config()

    if config_file:
        with open(config_file, "r", encoding="utf-8") as f:
            data = json.load(f)
        qb = data.get("qb") or {}
        cfg.qb_url = qb.get("url", "")
        cfg.qb_username = qb.get("username", "")
        cfg.qb_password = qb.get("password", "")
        tr = data.get("transmission") or {}
        cfg.tr_url = tr.get("url", "")
        cfg.tr_username = tr.get("username", "")
        cfg.tr_password = tr.get("password", "")
        cfg.path_maps = [tuple(m) for m in data.get("path_maps", [])]
        cfg.scan = list(data.get("scan", []))
        cfg.verify_hash = bool(data.get("verify_hash", False))
        cfg.threads = int(data.get("threads", 8))
        cfg.timeout = int(data.get("timeout", 30))
        cfg.exclude = list(data.get("exclude", []))
        cfg.json_out = data.get("json_out", "")

    # 命令行覆盖
    if getattr(args, "qb_url", None):
        cfg.qb_url = args.qb_url
    if getattr(args, "qb_user", None):
        cfg.qb_username = args.qb_user
    if getattr(args, "qb_pass", None):
        cfg.qb_password = args.qb_pass
    if getattr(args, "tr_url", None):
        cfg.tr_url = args.tr_url
    if getattr(args, "tr_user", None):
        cfg.tr_username = args.tr_user
    if getattr(args, "tr_pass", None):
        cfg.tr_password = args.tr_pass
    if getattr(args, "path_maps", None):
        cfg.path_maps = args.path_maps
    if getattr(args, "scan", None):
        cfg.scan = args.scan
    if getattr(args, "verify_hash", False):
        cfg.verify_hash = True
    if getattr(args, "threads", None):
        cfg.threads = args.threads
    if getattr(args, "timeout", None):
        cfg.timeout = args.timeout
    if getattr(args, "exclude", None):
        cfg.exclude = args.exclude
    if getattr(args, "json_out", None):
        cfg.json_out = args.json_out

    # 环境变量密码优先（避免密码出现在命令行/配置文件中）
    if _env("ORPHAN_FINDER_QB_PASS"):
        cfg.qb_password = _env("ORPHAN_FINDER_QB_PASS")
    if _env("ORPHAN_FINDER_TR_PASS"):
        cfg.tr_password = _env("ORPHAN_FINDER_TR_PASS")

    return cfg
