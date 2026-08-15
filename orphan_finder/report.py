"""报告生成：控制台文本报告 + 可选 JSON 导出。"""

from __future__ import annotations

import json
from typing import List

from .matcher import OrphanResult
from .scanner import ScanResult


def format_size(n: int) -> str:
    size = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{size:.2f} {unit}" if unit != "B" else f"{int(size)} B"
        size /= 1024
    return f"{n} B"


def build_text_report(
    result: OrphanResult,
    scan: ScanResult,
    verify_hash: bool,
    roots: List[str],
    client_errors: List[str] | None = None,
) -> str:
    s = result.stats
    lines: List[str] = []
    lines.append("=" * 64)
    lines.append("孤儿文件报告 (磁盘上存在、但无任何种子引用)")
    lines.append("=" * 64)
    lines.append(f"扫描根目录        : {', '.join(roots)}")
    lines.append(f"磁盘文件数        : {s['disk_files']}  ({format_size(scan.total_bytes)})")
    lines.append(f"种子引用文件数    : {s['torrent_files']} (映射成功 {s['mapped_ok']}, 无法映射 {s['mapped_fail']})")
    lines.append(f"被引用的磁盘文件  : {s['disk_referenced']}")
    lines.append("")

    if client_errors:
        lines.append(f"--- 下载器告警（本次未参与比对的下载器）: {len(client_errors)} ---")
        for e in client_errors:
            lines.append(f"  {e}")
        lines.append("")

    orphan_size = sum(u.size for u in result.orphan_folders) + sum(u.size for u in result.orphan_files)
    lines.append("-" * 64)
    lines.append(f"孤儿文件单元数    : {len(result.orphan_folders) + len(result.orphan_files)}")
    lines.append(f"孤儿总大小        : {format_size(orphan_size)}")
    if result.hash_excluded:
        lines.append(f"Hash 校验排除     : {len(result.hash_excluded)} 个候选与种子文件内容一致"
                     f"（疑似移动/改名，已从孤儿中移除）")
    lines.append("")

    if result.orphan_folders:
        lines.append(f"--- 孤儿文件夹（整目录未被任何种子引用）: {len(result.orphan_folders)} ---")
        for u in result.orphan_folders:
            tag = "  [BDMV 原盘]" if u.is_bluray else ""
            lines.append(f"  {u.path}  ({format_size(u.size)}, {u.file_count} 个文件){tag}")
        lines.append("")

    if result.orphan_files:
        lines.append(f"--- 孤儿文件: {len(result.orphan_files)} ---")
        for f in result.orphan_files:
            lines.append(f"  {f.path}  ({format_size(f.size)})")
        lines.append("")

    if result.empty_dirs:
        lines.append(f"--- 孤儿空目录: {len(result.empty_dirs)} ---")
        for d in result.empty_dirs:
            lines.append(f"  {d}")
        lines.append("")

    if result.hash_excluded and verify_hash:
        lines.append(f"--- Hash 匹配排除项（属于种子、不算孤儿）: {len(result.hash_excluded)} ---")
        for f in result.hash_excluded:
            lines.append(f"  {f.path}  ({format_size(f.size)})")
        lines.append("")

    if scan.errors:
        lines.append("--- 扫描告警 ---")
        for e in scan.errors[:20]:
            lines.append(f"  {e}")
        if len(scan.errors) > 20:
            lines.append(f"  ... 另有 {len(scan.errors) - 20} 条")
        lines.append("")

    if result.stats["mapped_fail"] > 0:
        lines.append("提示: 有种子文件路径无法映射到 Windows（请检查 --map 前缀是否覆盖所有下载目录）。")
    lines.append("=" * 64)
    return "\n".join(lines)


def build_json(result: OrphanResult) -> dict:
    return {
        "orphan_folders": [
            {"path": u.path, "size": u.size, "file_count": u.file_count, "bluray": u.is_bluray}
            for u in result.orphan_folders
        ],
        "orphan_files": [{"path": f.path, "size": f.size} for f in result.orphan_files],
        "empty_dirs": result.empty_dirs,
        "hash_excluded": [{"path": f.path, "size": f.size} for f in result.hash_excluded],
        "stats": result.stats,
    }


def write_json(path: str, result: OrphanResult) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(build_json(result), f, ensure_ascii=False, indent=2)
