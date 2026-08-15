"""Linux(下载器) -> Windows(网络映射盘) 路径映射。

qBittorrent / Transmission 运行在 Linux 上，报告的保存路径形如
/mnt/nas/media/xxx；Windows 上通过映射网络驱动器访问同一位置，形如
Z:/media/xxx。本模块负责前缀替换，并处理分隔符、大小写、路径段边界。
"""

from __future__ import annotations

import os
import re
from typing import List, Optional, Tuple

# Windows 路径比较时大小写不敏感；Linux 大小写敏感。
# 由于映射的目标是 Windows 盘，统一按小写规范化用于比较。
_DRIVE_RE = re.compile(r"^[a-zA-Z]:")


def normalize(path: str) -> str:
    """规范化路径：反斜杠转正斜杠、合并重复分隔符、去掉末尾斜杠。保留大小写，不处理 ..。"""
    p = path.replace("\\", "/").strip()
    while "//" in p:
        p = p.replace("//", "/")
    while len(p) > 1 and p.endswith("/"):
        p = p[:-1]
    return p


def norm_compare(path: str) -> str:
    """用于比较的规范化形式：正斜杠 + 处理 .. + 小写。

    这是全项目唯一的"路径如何比较"权威实现（候选 1：PathUtils 收敛）。
    其它模块（deleter、scanner、matcher）应引用本函数而不是各自实现。
    """
    p = os.path.normpath(normalize(path)).replace("\\", "/")
    return p.lower()


def is_absolute_windows(path: str) -> bool:
    n = normalize(path)
    return bool(_DRIVE_RE.match(n)) or n.startswith("\\\\")


class PathMapper:
    """把 Linux 绝对路径映射为 Windows 绝对路径（最长前缀匹配）。"""

    def __init__(self, maps: List[Tuple[str, str]]):
        # 只保留映射双方都是绝对路径的项，按 linux 前缀长度降序（最长优先）
        self._maps: List[Tuple[str, str]] = []
        for linux, windows in maps:
            l, w = normalize(linux), normalize(windows)
            if not l.startswith("/") or not is_absolute_windows(w):
                continue
            self._maps.append((l, w))
        self._maps.sort(key=lambda m: len(m[0]), reverse=True)

    def map_to_windows(self, linux_path: str) -> Optional[str]:
        """返回映射后的 Windows 绝对路径；无法映射返回 None。"""
        n = normalize(linux_path)
        for lpre, wpre in self._maps:
            if self._matches(n, lpre):
                rest = n[len(lpre):]
                return wpre + rest
        return None

    @staticmethod
    def _matches(candidate: str, prefix: str) -> bool:
        """按路径段边界判断 candidate 是否以 prefix 开头。"""
        if candidate == prefix:
            return True
        return candidate.startswith(prefix + "/")

    def count(self) -> int:
        return len(self._maps)


def is_same_windows_path(a: str, b: str) -> bool:
    """Windows 语义下的路径相等：大小写不敏感、分隔符统一。"""
    return norm_compare(a) == norm_compare(b)


def is_path_within(path: str, prefix: str) -> bool:
    """path 是否等于 prefix 或位于其下（按路径段边界，Windows 语义）。

    替代 deleter.find_root 与各处的 startswith(rn + os.sep) 重复实现。
    """
    p, pre = norm_compare(path), norm_compare(prefix)
    return p == pre or p.startswith(pre + "/")


def windows_native(path: str) -> str:
    """转换为 Windows 原生分隔符形式（用于展示/文件系统操作）。"""
    return os.path.normpath(normalize(path))
