"""孤儿文件对比核心逻辑。

流程：
1. 把种子引用的 Linux 路径通过 PathMapper 映射为 Windows 路径；
2. 磁盘上"未被任何种子引用"的文件为孤儿候选；
3. （可选 --verify-hash）对孤儿候选与大小相同的种子文件做内容 Hash 对比，
   排除"路径对不上但内容属于某种子"的误报（如文件被移动/改名）；
4. 文件夹折叠：完全未被引用的目录整体报告为一个单元（BDMV 原盘在 Windows
   中是一个文件夹，折叠后不会把几百个 BDMV 小文件拆开报）。
"""

from __future__ import annotations

import hashlib
import os
import sys
from dataclasses import dataclass, field
from typing import Dict, List, Set, Tuple

from .model import TorrentFile
from .pathmap import PathMapper, norm_compare
from .scanner import ScanResult

_HASH_BLOCK = 1 << 20  # 1 MiB


@dataclass
class FolderUnit:
    path: str                      # Windows 原始路径
    size: int
    file_count: int
    is_bluray: bool


@dataclass
class FileUnit:
    path: str
    size: int


@dataclass
class OrphanResult:
    orphan_folders: List[FolderUnit] = field(default_factory=list)
    orphan_files: List[FileUnit] = field(default_factory=list)
    empty_dirs: List[str] = field(default_factory=list)
    hash_excluded: List[FileUnit] = field(default_factory=list)  # hash 匹配种子、被排除的候选
    stats: Dict[str, int] = field(default_factory=dict)


def _fmt_size(n: int) -> str:
    v = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if v < 1024 or unit == "TB":
            return f"{int(v)} B" if unit == "B" else f"{v:.2f} {unit}"
        v /= 1024
    return f"{n} B"


def _blake2b(path: str, size: int = 0, log=None) -> str:
    """全量 BLAKE2b；size>0 且 log 存在时每读约 1GB 报一次进度。"""
    h = hashlib.blake2b()
    read_total = 0
    next_report = _HASH_BLOCK * 1024  # 1 GiB
    with open(path, "rb") as f:
        while True:
            chunk = f.read(_HASH_BLOCK)
            if not chunk:
                break
            h.update(chunk)
            read_total += len(chunk)
            if log and read_total >= next_report:
                next_report += _HASH_BLOCK * 1024
                log(f"      ... 已读取 {_fmt_size(read_total)} / {_fmt_size(size)}")
    return h.hexdigest()


def _hash_verify(
    orphan_candidates: List[Tuple[str, int]],
    referenced_windows: List[Tuple[str, int]],
    log=None,
) -> Tuple[List[Tuple[str, int]], List[FileUnit]]:
    """对孤儿候选与同大小种子文件做内容对比。

    返回 (排除后的孤儿候选, 被排除的匹配项)。仅当两者大小相同才计算 Hash，
    避免对不相关的文件做无谓的全量读取。
    """
    if log is None:
        log = lambda msg: print(msg, file=sys.stderr)
    by_size: Dict[int, List[str]] = {}
    for path, size in referenced_windows:
        by_size.setdefault(size, []).append(path)

    hash_cache: Dict[str, str] = {}
    kept: List[Tuple[str, int]] = []
    excluded: List[FileUnit] = []
    done = 0
    total = len(orphan_candidates)
    for path, size in orphan_candidates:
        done += 1
        peers = by_size.get(size)
        if peers:
            # 只对与种子文件大小相同的候选做全量内容对比（大文件可能较慢）
            log(f"[hash] {done}/{total} 正在校验: {os.path.basename(path)} ({_fmt_size(size)})")
            cand_hash = _blake2b(path, size, log=log)
            hash_cache[norm_compare(path)] = cand_hash
            matched = False
            for peer in peers:
                if not os.path.isfile(peer):
                    continue
                key = norm_compare(peer)
                peer_hash = hash_cache.get(key)
                if peer_hash is None:
                    peer_hash = _blake2b(peer, size, log=log)
                    hash_cache[key] = peer_hash
                if peer_hash == cand_hash:
                    excluded.append(FileUnit(path, size))
                    matched = True
                    break
            log(f"[hash] {done}/{total} 完成: {'与种子内容一致，排除' if matched else '内容不同，保留为孤儿'}")
            if matched:
                continue
        kept.append((path, size))
    return kept, excluded


class FolderCollapser:
    """从扫描结果构建目录树并折叠"完全孤儿目录"。

    候选 2：把 Matcher.run 中最有价值的算法提炼为可独立测试的类——
    记忆化后序完全孤儿判定、BDMV 识别、空目录处理、根展开规则。
    """

    BLURAY_MARKERS = ("BDMV", "CERTIFICATE")

    def __init__(self, scan_files: List[Tuple[str, int]], empty_dirs: List[str],
                 orphan_norm: Set[str]):
        self.orphan_norm = orphan_norm
        self.file_size: Dict[str, int] = {}
        self.dir_children: Dict[str, Set[str]] = {}   # 目录 -> 直接子目录
        self.dir_files: Dict[str, Set[str]] = {}      # 目录 -> 直接文件
        self.dir_size: Dict[str, int] = {}            # 目录子树总大小
        self.dir_count: Dict[str, int] = {}           # 目录子树文件数
        self.all_dirs: Set[str] = set()
        self._memo: Dict[str, bool] = {}

        for fpath, size in scan_files:
            self.file_size[fpath] = size
            self._ensure_dir(os.path.dirname(fpath))
            parent = os.path.dirname(fpath)
            self.dir_files.setdefault(parent, set()).add(fpath)
            # 沿父链向上累加子树统计（折叠单元报告整个目录的占用）
            d = parent
            while d:
                self.dir_size[d] = self.dir_size.get(d, 0) + size
                self.dir_count[d] = self.dir_count.get(d, 0) + 1
                nd = os.path.dirname(d)
                if nd == d:
                    break
                d = nd
        for d in empty_dirs:
            self._ensure_dir(d)

    def _ensure_dir(self, d: str) -> None:
        if d in self.all_dirs:
            return
        self.all_dirs.add(d)
        parent = os.path.dirname(d)
        if parent and parent != d:
            self._ensure_dir(parent)
            self.dir_children.setdefault(parent, set()).add(d)

    def is_empty_dir(self, d: str) -> bool:
        return not self.dir_files.get(d) and not self.dir_children.get(d)

    def is_bluray(self, d: str) -> bool:
        """目录是否含 BDMV/CERTIFICATE 子目录（原盘结构，Windows 中按文件夹整体对待）。"""
        for c in self.dir_children.get(d, ()):
            if os.path.basename(c).upper() in self.BLURAY_MARKERS:
                return True
        return False

    def fully_orphan(self, d: str) -> bool:
        """目录内所有直接文件都是孤儿、且所有子目录都完全孤儿（后序 + 记忆化）。"""
        if d in self._memo:
            return self._memo[d]
        for f in self.dir_files.get(d, ()):
            if norm_compare(f) not in self.orphan_norm:
                self._memo[d] = False
                return False
        for c in self.dir_children.get(d, ()):
            if not self.fully_orphan(c):
                self._memo[d] = False
                return False
        self._memo[d] = True
        return True

    def collapse(self, scan_roots: List[str]) -> Tuple[List[FolderUnit], List[FileUnit], List[str]]:
        """返回 (孤儿文件夹单元, 孤儿文件, 空目录)。"""
        folders: List[FolderUnit] = []
        files: List[FileUnit] = []
        empties: List[str] = []

        def emit(d: str) -> None:
            for c in sorted(self.dir_children.get(d, ())):
                if self.is_empty_dir(c):
                    empties.append(c)
                elif self.fully_orphan(c):
                    folders.append(FolderUnit(
                        path=c,
                        size=self.dir_size.get(c, 0),
                        file_count=self.dir_count.get(c, 0),
                        is_bluray=self.is_bluray(c),
                    ))
                else:
                    emit(c)
            for f in sorted(self.dir_files.get(d, ())):
                if norm_compare(f) in self.orphan_norm:
                    files.append(FileUnit(f, self.file_size[f]))

        for root in scan_roots:
            if root not in self.all_dirs:
                continue
            if self.is_empty_dir(root):
                empties.append(root)
            else:
                # 根目录即使整体孤儿也展开其内容，不把根作为一个单元
                emit(root)

        folders.sort(key=lambda u: u.size, reverse=True)
        files.sort(key=lambda u: u.size, reverse=True)
        return folders, files, sorted(empties)


class Matcher:
    def __init__(self, mapper: PathMapper, verify_hash: bool = False, log=None):
        self.mapper = mapper
        self.verify_hash = verify_hash
        self.log = log

    def run(self, torrent_files: List[TorrentFile], scan: ScanResult, scan_roots: List[str]) -> OrphanResult:
        # ---- 1. 种子路径映射 ----
        referenced_windows: List[Tuple[str, int]] = []  # (映射后路径, size)
        mapped_fail = 0
        for tf in torrent_files:
            w = self.mapper.map_to_windows(tf.linux_path)
            if w is None:
                mapped_fail += 1
            else:
                referenced_windows.append((w, tf.size))

        referenced_set: Set[str] = {norm_compare(p) for p, _ in referenced_windows}

        # ---- 2. 孤儿候选 ----
        orphan_candidates: List[Tuple[str, int]] = [
            (p, s) for p, s in scan.files if norm_compare(p) not in referenced_set
        ]
        disk_referenced = sum(1 for p, _ in scan.files if norm_compare(p) in referenced_set)

        # ---- 3. 可选 Hash 校验 ----
        hash_excluded: List[FileUnit] = []
        if self.verify_hash and orphan_candidates:
            orphan_candidates, hash_excluded = _hash_verify(
                orphan_candidates, referenced_windows, log=self.log,
            )

        # ---- 4. 目录树构建 + 完全孤儿折叠（候选 2：FolderCollapser）----
        orphan_norm: Set[str] = {norm_compare(p) for p, _ in orphan_candidates}
        collapser = FolderCollapser(scan.files, scan.empty_dirs, orphan_norm)
        orphan_folders, orphan_files, empty_dirs = collapser.collapse(scan_roots)

        return OrphanResult(
            orphan_folders=orphan_folders,
            orphan_files=orphan_files,
            empty_dirs=empty_dirs,
            hash_excluded=hash_excluded,
            stats={
                "torrent_files": len(torrent_files),
                "mapped_ok": len(referenced_windows),
                "mapped_fail": mapped_fail,
                "disk_files": scan.files_scanned,
                "disk_referenced": disk_referenced,
                "orphan_files": len(orphan_candidates),
            },
        )



