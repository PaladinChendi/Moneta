"""CN/HK PDF 下载段的跨进程并发闸门实现。

`finskit.fins.pipelines.cn_download_pdf_gate` 只定义窄协议与空实现；本模块提供装配层
默认注入的真实闸门：按 provider 分别限制同时进行的 PDF 下载数量，避免多个进程同时
对巨潮 / 披露易发起过多请求。

实现方式是每个 permit 对应工作区 `.finskit/download_locks/` 下的一个锁文件，用
`finskit.runtime.file_lock` 的跨平台文件锁抢占。因此限流在同一台机器的多个进程之间
有效；跨机器部署需要自行替换为集中式实现（实现同一个协议即可）。
"""

from __future__ import annotations

import time
from contextlib import AbstractContextManager, contextmanager
from pathlib import Path
from typing import Callable, Iterator, TextIO

from finskit.contracts.cancellation import CancelledError
from finskit.fins.pipelines.cn_download_models import CnSourceProvider
from finskit.runtime.file_lock import (
    acquire_text_file_lock,
    is_lock_contention_error,
    release_text_file_lock,
)
from finskit.runtime.log import Log
from finskit.runtime.workspace_paths import build_download_gate_dir

MODULE = "FINSKIT.GATE"

_DEFAULT_MAX_CONCURRENCY: dict[str, int] = {
    "cninfo": 2,
    "hkexnews": 2,
}
_POLL_INTERVAL_SEC = 0.2
_LOCK_NAME = "CN/HK PDF 下载闸门"


class FileLockCnDownloadPdfGate:
    """基于文件锁的 CN/HK PDF 下载段闸门。

    同一 provider 最多允许 `max_concurrency[provider]` 个下载段同时进行；超出的调用
    方会在 `lease_for_provider()` 内轮询等待，并在等待期间响应取消。
    """

    def __init__(
        self,
        workspace_root: Path,
        *,
        max_concurrency: dict[str, int] | None = None,
    ) -> None:
        """初始化闸门。

        Args:
            workspace_root: 工作区根目录，锁文件写在其下的内部状态目录。
            max_concurrency: 每个 provider 的并发上限；未指定的 provider 使用默认值。

        Returns:
            无。

        Raises:
            ValueError: 并发上限不是正整数时抛出。
        """

        resolved = dict(_DEFAULT_MAX_CONCURRENCY)
        for provider, limit in (max_concurrency or {}).items():
            if limit <= 0:
                raise ValueError(f"provider={provider} 的并发上限必须是正整数，当前值: {limit}")
            resolved[provider] = limit
        self._max_concurrency = resolved
        self._lock_dir = build_download_gate_dir(workspace_root)

    def lease_for_provider(
        self,
        provider: CnSourceProvider,
        *,
        cancel_checker: Callable[[], bool] | None = None,
    ) -> AbstractContextManager[None]:
        """获取指定 provider 的下载段 lease。

        Args:
            provider: CN/HK 主源 provider。
            cancel_checker: 可选取消检查函数，等待 permit 期间会被反复调用。

        Returns:
            进入后持有一个 permit、退出时释放的上下文管理器。

        Raises:
            ValueError: provider 未登记并发上限时抛出。
            CancelledError: 等待 permit 期间收到取消请求时抛出。
            OSError: 锁文件创建或加锁失败时抛出。
        """

        limit = self._max_concurrency.get(provider)
        if limit is None:
            raise ValueError(f"未知的下载 provider: {provider}")
        return self._lease(provider, limit, cancel_checker)

    @contextmanager
    def _lease(
        self,
        provider: str,
        limit: int,
        cancel_checker: Callable[[], bool] | None,
    ) -> Iterator[None]:
        """轮询抢占一个 permit 并在退出时释放。

        Args:
            provider: CN/HK 主源 provider。
            limit: 该 provider 的并发上限。
            cancel_checker: 可选取消检查函数。

        Returns:
            上下文管理器迭代器。

        Raises:
            CancelledError: 等待期间收到取消请求时抛出。
            OSError: 锁文件创建或加锁失败时抛出。
        """

        self._lock_dir.mkdir(parents=True, exist_ok=True)
        stream: TextIO | None = None
        slot = -1
        while stream is None:
            if cancel_checker is not None and cancel_checker():
                raise CancelledError("等待 PDF 下载 permit 时收到取消请求")
            for index in range(limit):
                stream = self._try_acquire_slot(provider, index)
                if stream is not None:
                    slot = index
                    break
            if stream is None:
                time.sleep(_POLL_INTERVAL_SEC)
        Log.verbose(f"获得 PDF 下载 permit: provider={provider}, slot={slot}", module=MODULE)
        try:
            yield
        finally:
            try:
                release_text_file_lock(stream, lock_name=_LOCK_NAME)
            finally:
                stream.close()
            Log.verbose(f"释放 PDF 下载 permit: provider={provider}, slot={slot}", module=MODULE)

    def _try_acquire_slot(self, provider: str, index: int) -> TextIO | None:
        """尝试以非阻塞方式抢占一个 permit 槽位。

        Args:
            provider: CN/HK 主源 provider。
            index: 槽位序号。

        Returns:
            抢占成功时返回已持锁的文件流；槽位被占用时返回 None。

        Raises:
            OSError: 除锁竞争外的文件系统错误时抛出。
        """

        lock_path = self._lock_dir / f"{provider}.{index}.lock"
        stream = lock_path.open("a+", encoding="utf-8")
        try:
            acquire_text_file_lock(stream, blocking=False, lock_name=_LOCK_NAME)
        except OSError as exc:
            stream.close()
            if is_lock_contention_error(exc):
                return None
            raise
        return stream


__all__ = [
    "FileLockCnDownloadPdfGate",
]
