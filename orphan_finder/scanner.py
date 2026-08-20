"""扫描 Windows 网络驱动器目录树。

网络盘 IO 慢，默认对根目录下的顶层子目录做并行遍历。
返回：文件列表 (绝对路径, 字节大小)、空目录列表、总览统计。
"""

from __future__ import annotations

import fnmatch
import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from typing import List, Tuple

from .deleter import TRASH_DIR_NAME  # 回收站常量单一来源（候选 6）
from .pathmap import normalize


@dataclass
class ScanResult:
    files: List[Tuple[str, int]] = field(default_factory=list)          # (绝对路径, size)
    empty_dirs: List[str] = field(default_factory=list)                 # 空目录绝对路径
    dirs_scanned: int = 0
    files_scanned: int = 0
    total_bytes: int = 0
    errors: List[str] = field(default_factory=list)                     # 无法访问的目录


def _walk(dirpath: str, exclude: List[str]) -> ScanResult:
    """递归遍历单个目录。符号链接目录不跟随（避免循环）。返回独立的 ScanResult。"""
    res = ScanResult()
    _walk_impl(dirpath, exclude, res)
    return res


def _walk_impl(dirpath: str, exclude: List[str], res: ScanResult) -> None:
    """递归遍历单个目录的实现。"""
    try:
        entries = list(os.scandir(dirpath))
    except OSError as e:
        res.errors.append(f"{dirpath}: {e}")
        return
    res.dirs_scanned += 1

    files_here = 0
    subdirs = []
    for entry in entries:
        try:
            if entry.is_dir(follow_symlinks=False):
                subdirs.append(entry.path)
            elif entry.is_file(follow_symlinks=False):
                if _excluded(entry.path, entry.name, exclude):
                    continue
                try:
                    size = entry.stat(follow_symlinks=True).st_size
                except OSError:
                    size = 0
                res.files.append((entry.path, size))
                res.files_scanned += 1
                res.total_bytes += size
                files_here += 1
        except OSError:
            res.errors.append(f"{dirpath}: 无法访问条目 {entry.name}")
    for sub in subdirs:
        if os.path.basename(sub) == TRASH_DIR_NAME:
            continue  # 跳过回收站目录
        if _excluded(sub, os.path.basename(sub), exclude):
            continue
        _walk_impl(sub, exclude, res)
    if files_here == 0 and not subdirs:
        res.empty_dirs.append(dirpath)


def _excluded(path: str, name: str, exclude: List[str]) -> bool:
    norm = normalize(path)
    for pat in exclude:
        p = normalize(pat)
        if fnmatch.fnmatch(name, p) or fnmatch.fnmatch(norm, p) or fnmatch.fnmatch(norm, p + "/*"):
            return True
    return False


def scan_roots(roots: List[str], threads: int = 8, exclude: List[str] | None = None) -> ScanResult:
    """并行扫描多个根目录（或其顶层子目录）。"""
    exclude = exclude or []
    res = ScanResult()
    tasks: List[Tuple[str, str]] = []  # (根, 顶层子项)

    for root in roots:
        root = os.path.normpath(root)
        if not os.path.isdir(root):
            res.errors.append(f"扫描根不存在或不可访问: {root}")
            continue
        if threads <= 1:
            sub_res = _walk(root, exclude)
            _merge_result(res, sub_res)
            continue
        try:
            for entry in os.scandir(root):
                if entry.is_dir(follow_symlinks=False) and not _excluded(entry.path, entry.name, exclude):
                    if entry.name == TRASH_DIR_NAME:
                        continue  # 跳过回收站目录
                    tasks.append((root, entry.path))
                elif entry.is_file(follow_symlinks=False) and not _excluded(entry.path, entry.name, exclude):
                    try:
                        size = entry.stat(follow_symlinks=True).st_size
                    except OSError:
                        size = 0
                    res.files.append((entry.path, size))
                    res.files_scanned += 1
                    res.total_bytes += size
        except OSError as e:
            res.errors.append(f"{root}: {e}")

    if threads > 1 and tasks:
        workers = min(threads, len(tasks))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(_walk, sub, exclude) for _, sub in tasks]
            for fut in as_completed(futures):
                sub_res = fut.result()
                _merge_result(res, sub_res)

    # 根目录本身为空的情况
    for root in roots:
        root = os.path.normpath(root)
        if os.path.isdir(root) and not os.listdir(root):
            res.empty_dirs.append(root)

    return res


def _merge_result(target: ScanResult, source: ScanResult) -> None:
    """将源 ScanResult 合并到目标中。"""
    target.files.extend(source.files)
    target.empty_dirs.extend(source.empty_dirs)
    target.dirs_scanned += source.dirs_scanned
    target.files_scanned += source.files_scanned
    target.total_bytes += source.total_bytes
    target.errors.extend(source.errors)
