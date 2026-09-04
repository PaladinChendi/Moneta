"""工作区内部隐藏状态路径真源。

本模块统一声明工作区下 `.finskit/` 隐藏目录的稳定布局，是该目录名在整个包内的
唯一定义处；存储事务区、SEC 缓存与 SEC 限流状态都必须从这里派生路径，
不得在调用侧各自拼接隐藏目录名。

工作区布局：

```text
workspace_root/
├── portfolio/{ticker}/...      # 财报文档正式存放位置
└── .finskit/                   # 内部状态，可安全删除后重建
    ├── repo_batches/           # 仓储批处理暂存区
    ├── repo_backups/           # 提交失败回滚备份
    ├── batch_locks/            # ticker 级跨进程文件锁
    ├── download_locks/         # CN/HK PDF 下载段跨进程闸门
    ├── sec_cache/              # SEC HTTP 响应缓存
    └── sec_throttle/           # SEC 全局限流状态
```
"""

from __future__ import annotations

import os
from pathlib import Path

from finskit.contracts.env_keys import FINSKIT_WORKSPACE_ENV

DEFAULT_WORKSPACE_DIR = "./workspace"
"""未显式指定且环境变量未设置时使用的工作区根目录（相对当前工作目录）。"""

INTERNAL_ROOT_DIRNAME = ".finskit"
INTERNAL_ROOT_RELATIVE_DIR = Path(INTERNAL_ROOT_DIRNAME)
SEC_CACHE_RELATIVE_DIR = INTERNAL_ROOT_RELATIVE_DIR / "sec_cache"
SEC_THROTTLE_RELATIVE_DIR = INTERNAL_ROOT_RELATIVE_DIR / "sec_throttle"
DOWNLOAD_GATE_RELATIVE_DIR = INTERNAL_ROOT_RELATIVE_DIR / "download_locks"


def build_internal_root_path(workspace_root: Path) -> Path:
    """构造工作区内部隐藏目录根路径。

    Args:
        workspace_root: 工作区根目录。

    Returns:
        工作区下 `.finskit` 根目录路径。

    Raises:
        无。
    """

    return workspace_root / INTERNAL_ROOT_RELATIVE_DIR


def build_sec_cache_dir(workspace_root: Path) -> Path:
    """构造 SEC HTTP 缓存默认目录。

    Args:
        workspace_root: 工作区根目录。

    Returns:
        SEC HTTP 缓存默认目录。

    Raises:
        无。
    """

    return workspace_root / SEC_CACHE_RELATIVE_DIR


def build_sec_throttle_dir(workspace_root: Path) -> Path:
    """构造 SEC 全局限流状态默认目录。

    Args:
        workspace_root: 工作区根目录。

    Returns:
        SEC 全局限流状态默认目录。

    Raises:
        无。
    """

    return workspace_root / SEC_THROTTLE_RELATIVE_DIR


def build_download_gate_dir(workspace_root: Path) -> Path:
    """构造 CN/HK PDF 下载闸门锁目录。

    Args:
        workspace_root: 工作区根目录。

    Returns:
        下载闸门锁文件所在目录。

    Raises:
        无。
    """

    return workspace_root / DOWNLOAD_GATE_RELATIVE_DIR


def resolve_default_workspace() -> str:
    """解析未显式传 `--base` 时使用的工作区根目录。

    三个入口（`fins` / `fins-tool` / `fins-mcp`）共用同一套解析规则，优先级为：
    显式 `--base` > `FINSKIT_WORKSPACE` 环境变量 > `./workspace`。

    作为 skill 使用时当前工作目录并不固定，因此环境变量是让三个入口指向同一个
    工作区的唯一可靠手段。

    Args:
        无。

    Returns:
        工作区根目录字符串；未设置环境变量时返回 `./workspace`。

    Raises:
        无。
    """

    return os.environ.get(FINSKIT_WORKSPACE_ENV, "").strip() or DEFAULT_WORKSPACE_DIR


__all__ = [
    "DEFAULT_WORKSPACE_DIR",
    "DOWNLOAD_GATE_RELATIVE_DIR",
    "INTERNAL_ROOT_DIRNAME",
    "INTERNAL_ROOT_RELATIVE_DIR",
    "SEC_CACHE_RELATIVE_DIR",
    "SEC_THROTTLE_RELATIVE_DIR",
    "build_download_gate_dir",
    "build_internal_root_path",
    "build_sec_cache_dir",
    "build_sec_throttle_dir",
    "resolve_default_workspace",
]
