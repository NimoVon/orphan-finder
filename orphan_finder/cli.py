"""命令行入口。"""

from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import dataclass, field
from typing import Callable, List, Optional

from .config import Config, default_config_dict, load_config
from .matcher import Matcher, OrphanResult
from .model import ClientError, TorrentFile
from .pathmap import PathMapper
from .qbittorrent import QbittorrentClient
from .report import build_text_report, write_json
from .scanner import ScanResult, scan_roots
from .transmission import TransmissionClient
from . import __version__

CONFIG_TEMPLATE = json.dumps(default_config_dict(), ensure_ascii=False, indent=2)


class ExecuteError(Exception):
    """核心流程硬错误（配置缺失、无种子文件等）。"""


@dataclass
class ExecuteResult:
    result: OrphanResult
    scan: ScanResult
    text: str
    qb_torrents: int
    tr_torrents: int
    client_errors: List[str] = field(default_factory=list)  # 候选 9：下载器拉取失败明细


def parse_maps(raw: list[str]) -> list[tuple[str, str]]:
    maps = []
    for item in raw:
        if "=" not in item:
            raise ValueError(f"--map 格式错误（应为 linux路径=windows路径）: {item}")
        linux, windows = item.split("=", 1)
        maps.append((linux.strip(), windows.strip()))
    return maps


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="orphan-finder",
        description="查找网络驱动器上的孤儿文件：磁盘上存在、但 qBittorrent / Transmission "
                    "中无任何种子引用的文件（含 BDMV 原盘文件夹折叠报告）。",
    )
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    p.add_argument("--config", help="JSON 配置文件路径（命令行参数优先）")
    p.add_argument("--init-config", metavar="FILE", help="生成配置模板并退出")
    p.add_argument("--web", action="store_true", help="启动本地 Web UI（浏览器访问 http://127.0.0.1:23410）")
    p.add_argument("--port", type=int, default=23410, help="Web UI 端口（默认 23410）")
    p.add_argument("--qb-url", help="qBittorrent WebUI 地址，如 http://host:8080")
    p.add_argument("--qb-user", help="qBittorrent 用户名")
    p.add_argument("--qb-pass", help="qBittorrent 密码（也可用环境变量 ORPHAN_FINDER_QB_PASS）")
    p.add_argument("--tr-url", help="Transmission RPC 地址，如 http://host:9091")
    p.add_argument("--tr-user", help="Transmission 用户名")
    p.add_argument("--tr-pass", help="Transmission 密码（也可用环境变量 ORPHAN_FINDER_TR_PASS）")
    p.add_argument("--map", action="append", metavar="LINUX=WINDOWS",
                   help="路径映射，可多次：/mnt/nas/media=Z:/media")
    p.add_argument("--scan", action="append", metavar="DIR", help="要扫描的 Windows 目录，可多次")
    p.add_argument("--verify-hash", action="store_true",
                   help="对孤儿候选与大小相同的种子文件做内容 Hash 校验，排除改名/移动的误报")
    p.add_argument("--threads", type=int, default=0, help="扫描并行线程数（默认 8）")
    p.add_argument("--timeout", type=int, default=0, help="API 请求超时秒数（默认 30）")
    p.add_argument("--exclude", action="append", metavar="GLOB", help="扫描排除规则(glob)，可多次")
    p.add_argument("--json", dest="json_out", metavar="FILE", help="额外导出 JSON 报告")
    return p


def execute(cfg: Config, log: Optional[Callable[[str], None]] = None) -> ExecuteResult:
    """核心流程：拉取种子文件 → 扫描磁盘 → 对比 → 生成报告。

    CLI 与 Web UI 共用。log 为日志回调（默认 print 到 stdout）。
    配置缺失或无种子文件时抛 ExecuteError。
    """
    if log is None:
        def log(msg): print(msg)

    if not cfg.path_maps:
        raise ExecuteError("未配置任何路径映射（--map 或配置文件 path_maps）")
    if not cfg.scan:
        raise ExecuteError("未配置扫描目录（--scan 或配置文件 scan）")
    if not (cfg.qb_url or cfg.tr_url):
        raise ExecuteError("至少需要配置 qBittorrent 或 Transmission 之一")

    mapper = PathMapper(cfg.path_maps)
    log(f"路径映射: {mapper.count()} 条 (Linux -> Windows)")

    # ---- 拉取所有种子的文件清单 ----
    torrent_files: list[TorrentFile] = []
    qb_torrents = tr_torrents = 0
    client_errors: list[str] = []

    if cfg.qb_url:
        try:
            qb = QbittorrentClient(cfg.qb_url, cfg.qb_username, cfg.qb_password, cfg.timeout)
            qb.login()
            entries = qb.list_torrent_files()
            torrent_files.extend(entries)
            qb_torrents = len({e.info_hash for e in entries})
            log(f"qBittorrent: {qb_torrents} 个任务, {len(entries)} 个文件")
        except ClientError as e:
            client_errors.append(f"qBittorrent: {e}")
            log(f"警告: {client_errors[-1]}")

    if cfg.tr_url:
        try:
            tr = TransmissionClient(cfg.tr_url, cfg.tr_username, cfg.tr_password, cfg.timeout)
            entries = tr.list_torrent_files()
            torrent_files.extend(entries)
            tr_torrents = len({e.info_hash for e in entries})
            log(f"Transmission: {tr_torrents} 个任务, {len(entries)} 个文件")
        except ClientError as e:
            client_errors.append(f"Transmission: {e}")
            log(f"警告: {client_errors[-1]}")

    if not torrent_files:
        raise ExecuteError("未从任何下载器获取到种子文件（检查 API 地址/认证/权限）")

    # ---- 扫描磁盘 ----
    threads = cfg.threads or 8
    log(f"开始扫描 {len(cfg.scan)} 个目录 (线程数 {threads}) ...")
    scan = scan_roots(cfg.scan, threads=threads, exclude=cfg.exclude)
    log(f"扫描完成: {scan.files_scanned} 个文件, {scan.dirs_scanned} 个目录, "
        f"{len(scan.empty_dirs)} 个空目录")

    # ---- 对比 ----
    matcher = Matcher(mapper, verify_hash=cfg.verify_hash, log=log)
    if cfg.verify_hash:
        log("正在进行 Hash 校验（仅对大小相同的候选对），大文件可能较慢 ...")
    roots = [os.path.normpath(r) for r in cfg.scan]
    result = matcher.run(torrent_files, scan, roots)

    # ---- 报告 ----
    text = build_text_report(result, scan, cfg.verify_hash, roots, client_errors)
    return ExecuteResult(result=result, scan=scan, text=text,
                         qb_torrents=qb_torrents, tr_torrents=tr_torrents,
                         client_errors=client_errors)


def main(argv: list[str] | None = None) -> int:
    # 统一输出为 UTF-8（Windows 控制台建议 chcp 65001；PowerShell 5.1 可用 [Console]::OutputEncoding）
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass

    args = build_parser().parse_args(argv)

    if args.init_config:
        with open(args.init_config, "w", encoding="utf-8") as f:
            f.write(CONFIG_TEMPLATE)
        print(f"已生成配置模板: {args.init_config}")
        return 0

    if args.web:
        from .webui import run_webui
        return run_webui(config_file=args.config, port=args.port)

    if args.map:
        try:
            args.path_maps = parse_maps(args.map)
        except ValueError as e:
            print(f"错误: {e}", file=sys.stderr)
            return 2

    cfg = load_config(args.config, args)

    try:
        exec_result = execute(cfg)
    except ExecuteError as e:
        print(f"错误: {e}", file=sys.stderr)
        return 2

    print(exec_result.text)

    out = cfg.json_out or args.json_out
    if out:
        write_json(out, exec_result.result)
        print(f"JSON 报告已写入: {out}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
