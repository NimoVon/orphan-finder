"""孤儿文件删除。

两种模式：
  trash      —— 移动到文件所在扫描根下的 .orphan_trash/<时间戳>/ 目录（同卷内移动，可手动恢复）
  permanent  —— 永久删除（shutil.rmtree / os.remove），不可恢复

安全边界：
  - 只允许删除扫描根目录范围内的路径（防止误删任意位置）；
  - 必须显式 confirm=True；
  - 删除日志以 JSONL 追加写入 log_path（默认 cwd/delete_history.json）。
"""

from __future__ import annotations

import json
import os
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional

from .pathmap import is_path_within, norm_compare

TRASH_DIR_NAME = ".orphan_trash"
VALID_KINDS = ("folder", "file", "empty_dir")
VALID_MODES = ("trash", "permanent")


class DeleteError(Exception):
    """删除参数/边界错误（非单个文件失败）。"""


def _norm(p: str) -> str:
    """统一路径比较形式（候选 1：收敛到 pathmap.norm_compare）。"""
    return norm_compare(os.path.abspath(p))


def find_root(path: str, scan_roots: List[str]) -> Optional[str]:
    """返回 path 所属的最长匹配扫描根；不在任何根内返回 None。"""
    best: Optional[str] = None
    for r in scan_roots:
        if is_path_within(path, r):
            if best is None or len(_norm(r)) > len(_norm(best)):
                best = r
    return best


def _tree_size_count(path: str) -> tuple[int, int]:
    """返回目录树 (总字节, 文件数)。删除与回收站统计共用（候选 8 去重）。"""
    total = 0
    count = 0
    for dp, _dirs, files in os.walk(path):
        for fn in files:
            try:
                total += os.path.getsize(os.path.join(dp, fn))
                count += 1
            except OSError:
                pass
    return total, count


def _unique(dest: str) -> str:
    """目标已存在时追加 _1/_2 序号。"""
    if not os.path.exists(dest):
        return dest
    base, ext = os.path.splitext(dest)
    i = 1
    while os.path.exists(f"{base}_{i}{ext}"):
        i += 1
    return f"{base}_{i}{ext}"


def delete_items(
    items: List[dict],
    mode: str = "trash",
    scan_roots: Optional[List[str]] = None,
    log_path: Optional[str] = None,
    confirm: bool = True,
) -> dict:
    """执行删除。

    items: [{"kind": "folder"|"file"|"empty_dir", "path": "..."}]
    返回 {"deleted": [{kind,path,size,mode}...], "failed": [{kind,path,detail}...]}
    """
    if not confirm:
        raise DeleteError("未确认，已取消")
    if mode not in VALID_MODES:
        raise DeleteError(f"未知删除模式: {mode}")
    if not scan_roots:
        raise DeleteError("未配置扫描根目录，拒绝删除")
    if not isinstance(items, list) or not items:
        return {"deleted": [], "failed": []}

    deleted: List[dict] = []
    failed: List[dict] = []
    stamp = time.strftime("%Y%m%d_%H%M%S")

    for it in items:
        kind = it.get("kind")
        path = it.get("path")
        if kind not in VALID_KINDS or not isinstance(path, str) or not path:
            failed.append({"kind": kind, "path": str(path), "detail": "无效条目"})
            continue
        if not os.path.exists(path):
            failed.append({"kind": kind, "path": path, "detail": "路径不存在"})
            continue
        root = find_root(path, scan_roots)
        if root is None:
            failed.append({"kind": kind, "path": path, "detail": "路径不在扫描范围内"})
            continue
        # 计算大小（日志用）
        try:
            if kind == "folder":
                size = _tree_size_count(path)[0]
            elif kind == "file":
                size = os.path.getsize(path)
            else:
                size = 0
        except OSError as e:
            failed.append({"kind": kind, "path": path, "detail": f"读取大小失败: {e}"})
            continue

        try:
            if mode == "trash":
                trash_root = os.path.join(root, TRASH_DIR_NAME, stamp)
                rel = os.path.relpath(path, root)
                dest = os.path.join(trash_root, rel)
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                dest = _unique(dest)
                shutil.move(path, dest)
                deleted.append({"kind": kind, "path": path, "size": size,
                                "mode": mode, "dest": dest})
            else:  # permanent
                if kind == "folder":
                    shutil.rmtree(path)
                elif kind == "empty_dir":
                    os.rmdir(path)
                else:
                    os.remove(path)
                deleted.append({"kind": kind, "path": path, "size": size,
                                "mode": mode, "dest": None})
        except OSError as e:
            failed.append({"kind": kind, "path": path, "detail": str(e)})

    # 追加删除日志（JSONL）
    if log_path:
        _append_log(log_path, {
            "time": time.strftime("%Y-%m-%d %H:%M:%S"),
            "mode": mode,
            "deleted": deleted,
            "failed": failed,
        })

    return {"deleted": deleted, "failed": failed}


# ---------------------------------------------------------------------------
# 回收站（.orphan_trash）管理
# ---------------------------------------------------------------------------

def _tree_size_count(path: str) -> tuple[int, int]:
    total = 0
    count = 0
    for dp, _dirs, files in os.walk(path):
        for fn in files:
            try:
                total += os.path.getsize(os.path.join(dp, fn))
                count += 1
            except OSError:
                pass
    return total, count


def trash_status(scan_roots: List[str]) -> dict:
    """列出各扫描根下 .orphan_trash 的批次（一次删除操作 = 一个时间戳批次）。"""
    batches = []
    total_size = 0
    for root in scan_roots:
        trash = os.path.join(root, TRASH_DIR_NAME)
        if not os.path.isdir(trash):
            continue
        for stamp in sorted(os.listdir(trash)):
            sp = os.path.join(trash, stamp)
            if not os.path.isdir(sp):
                continue
            size, count = _tree_size_count(sp)
            total_size += size
            batches.append({
                "root": root, "trash": trash, "stamp": stamp,
                "size": size, "count": count,
            })
    return {"total_size": total_size, "batches": batches}


def _check_root(root: str, scan_roots: List[str]) -> bool:
    return any(_norm(r) == _norm(root) for r in scan_roots)


def empty_trash(
    scan_roots: List[str],
    items: List[dict],
    confirm: bool = True,
    log_path: Optional[str] = None,
) -> dict:
    """清空回收站。

    items: [{"root": "...", "stamp": "..."}]，stamp 缺省表示清空该扫描根的整个回收站。
    返回 {"deleted": [{root, stamp, size}...], "failed": [...]}
    """
    if not confirm:
        raise DeleteError("未确认，已取消")
    if not scan_roots:
        raise DeleteError("未配置扫描根目录，拒绝操作")

    deleted: List[dict] = []
    failed: List[dict] = []
    for it in items:
        root = it.get("root")
        stamp = it.get("stamp") or ""
        if not _check_root(root, scan_roots):
            failed.append({"root": root, "stamp": stamp, "detail": "根目录不在扫描范围内"})
            continue
        target = os.path.join(root, TRASH_DIR_NAME, stamp) if stamp else os.path.join(root, TRASH_DIR_NAME)
        if not os.path.exists(target):
            failed.append({"root": root, "stamp": stamp, "detail": "回收站不存在"})
            continue
        size, _ = _tree_size_count(target)
        try:
            shutil.rmtree(target)
            deleted.append({"root": root, "stamp": stamp, "size": size})
        except OSError as e:
            failed.append({"root": root, "stamp": stamp, "detail": str(e)})

    if log_path:
        _append_log(log_path, {"mode": "empty_trash", "deleted": deleted, "failed": failed})
    return {"deleted": deleted, "failed": failed}


def _load_dest_map(log_path: Optional[str]) -> dict:
    """从删除日志构建 dest 规范化路径 -> 原路径 的映射（还原用）。"""
    dest_map: dict = {}
    if not log_path or not os.path.isfile(log_path):
        return dest_map
    try:
        with open(log_path, encoding="utf-8") as f:
            for line in f:
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                for d in rec.get("deleted", []):
                    if d.get("dest"):
                        dest_map[_norm(d["dest"])] = d.get("path")
    except OSError:
        pass
    return dest_map


def restore_trash(
    scan_roots: List[str],
    items: List[dict],
    confirm: bool = True,
    log_path: Optional[str] = None,
) -> dict:
    """把回收站批次还原到原位置。

    items: [{"root": "...", "stamp": "..."}]。
    目标位置优先取删除日志记录的原路径，否则按 批次内相对路径 反推。
    若目标已存在同名文件，跳过并提示（不覆盖）。
    """
    if not confirm:
        raise DeleteError("未确认，已取消")
    if not scan_roots:
        raise DeleteError("未配置扫描根目录，拒绝操作")

    dest_map = _load_dest_map(log_path)
    restored: List[dict] = []
    failed: List[dict] = []

    for it in items:
        root = it.get("root")
        stamp = it.get("stamp") or ""
        if not stamp or not _check_root(root, scan_roots):
            failed.append({"root": root, "stamp": stamp, "detail": "无效条目或不在扫描范围"})
            continue
        batch = os.path.join(root, TRASH_DIR_NAME, stamp)
        if not os.path.isdir(batch):
            failed.append({"root": root, "stamp": stamp, "detail": "批次不存在"})
            continue

        # 收集文件条目，深的先移
        entries = []
        for dp, _dirs, files in os.walk(batch):
            for fn in files:
                entries.append(os.path.join(dp, fn))
        entries.sort(key=lambda p: p.count(os.sep), reverse=True)

        for entry in entries:
            rel = os.path.relpath(entry, batch)
            target = dest_map.get(_norm(entry)) or os.path.join(root, rel)
            if os.path.exists(target):
                failed.append({"root": root, "stamp": stamp, "path": entry,
                               "detail": f"目标已存在: {target}"})
                continue
            try:
                os.makedirs(os.path.dirname(target), exist_ok=True)
                shutil.move(entry, target)
                restored.append({"root": root, "stamp": stamp, "path": entry,
                                 "target": target})
            except OSError as e:
                failed.append({"root": root, "stamp": stamp, "path": entry,
                               "detail": str(e)})

        # 清理批次内残留的空目录壳
        _prune_empty(batch)

    if log_path:
        _append_log(log_path, {"mode": "restore_trash", "restored": restored, "failed": failed})
    return {"restored": restored, "failed": failed}


def _prune_empty(path: str) -> None:
    """自底向上删除空目录（保留仍有文件的目录）。"""
    while os.path.isdir(path):
        removed = False
        for dp, dirs, files in os.walk(path, topdown=False):
            if not dirs and not files:
                try:
                    os.rmdir(dp)
                    removed = True
                except OSError:
                    pass
        if not removed:
            break


def _append_log(log_path: str, record: dict) -> None:
    try:
        Path(log_path).parent.mkdir(parents=True, exist_ok=True)
        with open(log_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
    except OSError:
        pass
