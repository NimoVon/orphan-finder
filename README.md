# 孤儿文件查找工具 (orphan-finder)

查找网络驱动器上的**孤儿文件**：磁盘上存在、但在 qBittorrent / Transmission 中
**没有任何种子任务引用**的文件（通常是种子被删除后残留的下载内容），并统计占用空间。

- 纯 Python 标准库实现，**零第三方依赖**（Windows 上装好 Python 即可直接运行）。
- 默认只生成报告；删除功能默认走 `.orphan_trash` 回收文件夹（可恢复），
  可选永久删除，均有二次确认与操作日志。
- 支持 **BDMV 原盘**：原盘在 Windows 中是一个文件夹（`BDMV/` + `CERTIFICATE/`），
  报告会把整目录折叠为一个单元，而不是拆成几百个小文件。

## 原理

```
qBittorrent WebUI API ─┐
                       ├─ 种子引用的 Linux 文件路径清单
Transmission RPC ──────┘         │
                                 ▼
                    Linux 路径 --映射--> Windows 网络盘路径
                                 │
  扫描 Windows 网络驱动器 ────────┤
                                 ▼
        磁盘文件 - 种子引用文件 = 孤儿文件（含文件夹折叠、可选 Hash 校验）
```

1. 从两个下载器拉取所有种子的文件列表（Linux 侧绝对路径 + 文件大小）；
2. 通过 `path_maps` 把 Linux 路径前缀映射为 Windows 网络盘路径
   （例如 `/mnt/nas/media` → `Z:/media`），支持多个映射、最长前缀匹配；
3. 扫描 Windows 网络驱动器目录树（并行遍历）；
4. 磁盘上**未被任何种子引用**的文件即为孤儿；
5. 完全未被引用的目录整体折叠为一个单元报告；含 `BDMV`/`CERTIFICATE` 的目录标记
   `[BDMV 原盘]`；
6. （可选 `--verify-hash`）对孤儿候选与**大小相同**的种子文件做 BLAKE2b 内容校验，
   排除"文件被移动/改名导致路径对不上"的误报——只对大小相同的文件对计算，
   避免全盘 Hash 的漫长耗时。

## 环境要求

- Windows（工具运行侧，访问网络驱动器）
- Python 3.8+
- qBittorrent 已启用 WebUI（工具 → 选项 → Web UI），或 Transmission 已启用 RPC
  （默认 `http://<主机>:9091`）

## 快速开始

> Windows 控制台若中文显示乱码，先执行 `chcp 65001`（PowerShell 5.1 可加
> `[Console]::OutputEncoding = [System.Text.Encoding]::UTF8`）。程序输出统一为 UTF-8。

```powershell
# 0. 克隆后先复制配置模板（不含任何密码）
Copy-Item config.example.json config.json

# 1. 生成配置文件模板，按需修改（也可直接改上一步复制出的 config.json）
python orphan-finder.py --init-config config.json
# 2. 编辑 config.json（下载器地址、账号、路径映射、扫描目录）

# 3. 运行
python orphan-finder.py --config config.json

# 只接 qBittorrent、全部用命令行参数
python orphan-finder.py --qb-url http://192.168.1.10:8080 --qb-user admin --qb-pass xxxx `
    --map /mnt/nas/media=Z:/media --scan Z:/media

# 追加 Hash 校验（较慢，仅对大小相同的文件对计算）
python orphan-finder.py --config config.json --verify-hash

# 导出 JSON 报告（供脚本/程序使用）
python orphan-finder.py --config config.json --json report.json

# 启动 Web UI（浏览器访问 http://127.0.0.1:23410）
python orphan-finder.py --web
# 或：
python -m orphan_finder.webui --port 23410
```

## Web UI

启动后在浏览器打开 `http://127.0.0.1:23410`（仅监听本机），可在页面上：

- 填写/修改 qBittorrent、Transmission 的连接信息（密码在页面上显示为 `******`，保存时留 `******` 表示不修改）
- 用"＋ 添加映射 / ＋ 添加扫描目录"按行维护 `path_maps` 与 `scan`
- 点"保存配置"写入 `./config.json`，点"开始扫描"后台运行，页面实时显示运行日志与进度
- 完成后展示报告：统计卡片、孤儿文件夹（含 `[BDMV 原盘]` 标记）、孤儿文件、空目录、
  Hash 排除项与完整文本报告
- **删除孤儿文件**：报告里每项前有勾选框（支持全选），选择删除方式后点"删除选中"，
  二次确认后执行。两种方式：
  - **移入回收文件夹**（默认）：移动到各扫描根下的 `.orphan_trash/<时间戳>/` 目录，
    同盘内移动、可手动恢复，仍占用磁盘空间；
  - **永久删除**：不可恢复，确认框有强警告。

Web UI 与命令行共用同一套 `execute()` 核心流程与同一个 `config.json`，两边配置互通。
命令行参数（`--config`、`--port`、`--host`）同样适用于 Web UI。

## 删除功能与安全说明

- 删除是**破坏性操作**：默认走 `.orphan_trash` 回收文件夹；只有显式选择"永久删除"才会
  真正删除。无论哪种方式，执行前都有二次确认弹窗。
- 后端只允许删除**扫描根目录范围内**的路径，且要求显式 `confirm=true`，防止误删任意位置。
- 每次删除操作（成功与失败明细）都会以 JSONL 追加写入 `./delete_history.json`，可追溯。
- 永久删除后不可恢复，建议先"移入回收文件夹"观察一段时间，确认无误后再清空
  `.orphan_trash` 目录。
- 被其他程序占用的文件（如正在播放的原盘）删除会失败，并在页面上逐条提示原因。

## 回收站管理（Web UI）

页面下方有"回收站管理"卡片，所有移入 `.orphan_trash` 的内容都按批次（一次删除操作 =
一个时间戳批次）列出，显示所属扫描根、批次时间、占用大小与条目数：

- **还原**：把该批次文件移回原位置（优先按 `delete_history.json` 记录的原始路径恢复；
  若无记录则按批次内相对路径反推）。若原位置已有同名文件则跳过并提示，不会覆盖。
- **删除**：永久删除该批次（不可恢复）。
- **清空全部回收站**：按扫描根整根清空所有批次（强确认）。

还原后的文件如需重新纳入孤儿判定，请重新扫描。清空/还原/删除操作同样写入
`delete_history.json` 日志。扫描时会自动跳过 `.orphan_trash` 回收站目录（任何层级），
回收站内容不会出现在孤儿报告中。

## 配置说明（config.json）

```jsonc
{
  "qb": {                       // qBittorrent WebUI（不需要可整段留空/删除）
    "url": "http://192.168.1.10:8080",
    "username": "admin",
    "password": ""              // 建议留空，改用环境变量 ORPHAN_FINDER_QB_PASS
  },
  "transmission": {             // Transmission RPC（不需要可整段留空/删除）
    "url": "http://192.168.1.10:9091",
    "username": "",             // 无认证留空
    "password": ""              // 或环境变量 ORPHAN_FINDER_TR_PASS
  },
  "path_maps": [                // 关键：Linux 路径前缀 → Windows 路径前缀（最长匹配优先）
    ["/mnt/nas/media", "Z:/media"],
    ["/mnt/nas/downloads", "Z:/downloads"]
  ],
  "scan": ["Z:/media", "Z:/downloads"],   // 要扫描的 Windows 目录（可多个）
  "verify_hash": false,         // 是否做内容 Hash 校验
  "threads": 8,                 // 扫描并行线程数
  "timeout": 30,                // API 请求超时（秒）
  "exclude": [],                // 扫描排除规则（glob），如 ["*@eaDir*", "Thumbs.db"]
  "json_out": ""                // 非空则额外导出 JSON 报告到该文件
}
```

密码优先级：环境变量 `ORPHAN_FINDER_QB_PASS` / `ORPHAN_FINDER_TR_PASS` > 配置文件 > 命令行参数。
命令行参数（`--qb-url`、`--map`、`--scan` 等）优先于配置文件。

## 命令行参数

| 参数 | 说明 |
|---|---|
| `--config FILE` | 配置文件（命令行参数优先） |
| `--init-config FILE` | 生成配置模板 |
| `--qb-url / --qb-user / --qb-pass` | qBittorrent WebUI |
| `--tr-url / --tr-user / --tr-pass` | Transmission RPC |
| `--map LINUX=WINDOWS` | 路径映射，可多次 |
| `--scan DIR` | 扫描目录，可多次 |
| `--verify-hash` | 内容 Hash 校验 |
| `--threads N` | 扫描线程数（默认 8） |
| `--exclude GLOB` | 排除规则，可多次 |
| `--json FILE` | 导出 JSON 报告 |
| `--timeout N` | API 超时秒数 |

## 路径映射注意事项

- 下载器在 Linux 上报告绝对路径（如 `/mnt/nas/media/movies/x.mkv`），Windows 通过
  映射网络驱动器访问（`Z:\media\movies\x.mkv`）。`path_maps` 提供前缀对应关系。
- 前缀按**路径段边界**匹配：`/mnt/nas` 不会误匹配 `/mnt/nas2/...`；
  多个映射时取**最长**前缀。
- Windows 侧比较**大小写不敏感**（`Z:\Media\A.mkv` 与 `z:/media/a.mkv` 视为同一文件）。
- 无法映射到 Windows 的种子路径会被跳过并在报告中提示数量（常见原因：下载目录不在
  映射表内，或该目录未挂载为网络盘）。

## 报告示例

```
================================================================
孤儿文件报告 (磁盘上存在、但无任何种子引用)
================================================================
扫描根目录        : Z:\media
磁盘文件数        : 18420  (2.31 TB)
种子引用文件数    : 17325 (映射成功 17325, 无法映射 0)
被引用的磁盘文件  : 16550
----------------------------------------------------------------
孤儿文件单元数    : 32
孤儿总大小        : 186.40 GB
----------------------------------------------------------------
--- 孤儿文件夹（整目录未被任何种子引用）: 28 ---
  Z:\media\movies\Dune (2021)  (42.10 GB, 14 个文件)  [BDMV 原盘]
  Z:\media\downloads\old.iso   (8.50 GB, 1 个文件)
  ...
--- 孤儿文件: 4 ---
  Z:\media\movies\poster.jpg  (2.30 MB)
  ...
--- 孤儿空目录: 3 ---
  Z:\media\old
  ...
```

## 运行测试

```powershell
python -m unittest discover -s tests -v
```

测试含本地模拟的 qBittorrent / Transmission API 服务器与真实临时目录的端到端流程，
不需要真实下载器。

## 局限与提示

- 删除前请人工核对；永久删除不可恢复，优先使用回收文件夹模式。
- 网络驱动器扫描为 IO 密集，速度取决于网络与文件数量；可用 `--threads` 调节。
- `--verify-hash` 需要完整读取参与校验的文件（网络盘上大文件较慢），
  仅对**大小相同**的孤儿候选与种子文件计算。
- 若下载器有种子任务正在下载（未完成），其文件同样计入"被引用"，不会被误报。
