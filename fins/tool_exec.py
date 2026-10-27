"""工具执行的共用适配层。

`fins` 命令与 `fins-mcp` server 都只是"协议转换器"：把一次外部调用翻译成
`FinsToolkit.execute()`，再把统一信封原样交回去。两者共享的执行语义（最小执行接口、
超时预算、超时错误信封）集中在本模块，避免同一份语义在两个入口各写一遍而漂移。

本模块不定义任何工具：工具名、JSON Schema、参数校验、结果截断与 `fetch_more` 续读
语义全部来自 `dayu.engine.ToolRegistry`。
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Callable
from typing import Any, Protocol

from dayu.log import Log

MODULE = "FINS.TOOL_EXEC"

# 同时真正在执行的工具调用上限。Python 线程无法强行中止，超时只是"调用方不再等待"，
# 工具线程仍会跑完；上限保证超时调用堆积时 CPU 负载有界，排队中已被放弃的调用直接跳过。
MAX_CONCURRENT_TOOL_CALLS = 4
_TOOL_SLOTS = threading.BoundedSemaphore(MAX_CONCURRENT_TOOL_CALLS)


class ToolExecutorProtocol(Protocol):
    """执行工具时依赖的最小接口。

    只要求"给工具名与参数、拿回统一信封"，因此 `FinsToolkit` 与测试替身都能满足，
    适配层不必依赖具体装配实现。
    """

    def execute(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """执行一次工具调用。

        Args:
            name: 工具名。
            arguments: 工具参数。

        Returns:
            统一信封字典。

        Raises:
            无。
        """

        ...


def build_timeout_envelope(name: str, timeout_seconds: float) -> dict[str, Any]:
    """构建工具执行超时的统一错误信封。

    与 `ToolRegistry.execute` 的失败信封保持同一形状，避免调用方需要区分两种错误来源。

    Args:
        name: 工具名。
        timeout_seconds: 超时秒数。

    Returns:
        统一错误信封字典。

    Raises:
        无。
    """

    return {
        "ok": False,
        "error": "tool_execution_timeout",
        "message": f"工具 {name} 执行超过 {timeout_seconds} 秒预算，已中止本次调用",
        "hint": "缩小查询范围（例如指定 document_id 或更具体的检索词）后重试",
    }


async def execute_with_timeout(
    toolkit: ToolExecutorProtocol,
    name: str,
    arguments: dict[str, Any],
    timeout_seconds: float,
) -> dict[str, Any]:
    """在超时预算内执行一次工具调用。

    工具执行本身是同步阻塞的（文档解析、XBRL 查询等），这里放进独立的 daemon 线程执行，
    使调用方的事件循环不被阻塞。不用 `asyncio.to_thread`：默认线程池会在 `asyncio.run`
    退出时被等待，超时后命令行进程仍要等工具跑完才能退出。等待执行槽位的时间计入预算。

    Args:
        toolkit: 满足最小执行接口的工具集合。
        name: 工具名。
        arguments: 工具参数。
        timeout_seconds: 超时秒数。

    Returns:
        统一信封字典；超时时返回超时错误信封。

    Raises:
        Exception: 工具执行抛出的异常原样向上传递。
    """

    loop = asyncio.get_running_loop()
    future: asyncio.Future[dict[str, Any]] = loop.create_future()
    abandoned = threading.Event()
    threading.Thread(
        target=_run_in_slot,
        args=(toolkit, name, arguments, loop, future, abandoned),
        name=f"fins-tool-{name}",
        daemon=True,
    ).start()
    try:
        return await asyncio.wait_for(future, timeout=timeout_seconds)
    except TimeoutError:
        Log.warn(f"工具执行超时: name={name}, timeout={timeout_seconds}s", module=MODULE)
        return build_timeout_envelope(name, timeout_seconds)
    finally:
        # 正常返回、超时或调用方被取消后，尚未拿到槽位的线程都不必再执行。
        abandoned.set()


def _run_in_slot(
    toolkit: ToolExecutorProtocol,
    name: str,
    arguments: dict[str, Any],
    loop: asyncio.AbstractEventLoop,
    future: asyncio.Future[dict[str, Any]],
    abandoned: threading.Event,
) -> None:
    """在工具线程中占用执行槽位并执行工具，把结果交回事件循环。

    Args:
        toolkit: 满足最小执行接口的工具集合。
        name: 工具名。
        arguments: 工具参数。
        loop: 调用方的事件循环。
        future: 承载结果的 future。
        abandoned: 调用方已放弃等待的标志；拿到槽位时已置位则跳过执行。

    Returns:
        无。

    Raises:
        无。
    """

    with _TOOL_SLOTS:
        if abandoned.is_set():
            return
        try:
            result = toolkit.execute(name, arguments)
        except Exception as exc:
            # 默认参数绑定：except 块结束时 exc 会被删除，回调执行时已取不到。
            _deliver(loop, future, lambda error=exc: future.set_exception(error))
            return
    _deliver(loop, future, lambda: future.set_result(result))


def _deliver(
    loop: asyncio.AbstractEventLoop,
    future: asyncio.Future[dict[str, Any]],
    settle: Callable[[], None],
) -> None:
    """线程安全地完成 future；调用方已超时或事件循环已关闭时静默丢弃。

    Args:
        loop: 调用方的事件循环。
        future: 承载结果的 future。
        settle: 在事件循环线程中设置结果或异常的回调。

    Returns:
        无。

    Raises:
        无。
    """

    def _settle_if_pending() -> None:
        if not future.done():
            settle()

    try:
        loop.call_soon_threadsafe(_settle_if_pending)
    except RuntimeError:
        pass  # 事件循环已关闭：调用方早已拿到超时信封
