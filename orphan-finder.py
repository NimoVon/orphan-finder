#!/usr/bin/env python3
"""孤儿文件查找工具入口。

用法示例：
    python orphan-finder.py --init-config config.json
    python orphan-finder.py --config config.json
    python orphan-finder.py --qb-url http://192.168.1.10:8080 --tr-url http://192.168.1.10:9091 \
        --map /mnt/nas/media=Z:/media --scan Z:/media
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from orphan_finder.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
