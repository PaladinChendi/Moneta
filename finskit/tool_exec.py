"""工具执行的共用适配层。

`fins-tool` 命令行与 `fins-mcp` server 都只是"协议转换器"：把一次外部调用翻译成
`FinsToolkit.execute()`，再把统一信封原样交回去。两者共享的执行语义（最小执行接口、
超时预算、超时错误信封）集中在本模块，避免同一份语义在两个入口各写一遍而漂移。

本模块不定义任何工具：工具名、JSON Schema、参数校验、结果截断与 `fetch_more` 续读
语义全部来自 `finskit.tooling.ToolRegistry`。
"""

from __future__ import annotations

import asyncio
from typing import Any, Protocol

from finskit.runtime.log import Log

MODULE = "FINSKIT.TOOL_EXEC"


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

    工具执行本身是同步阻塞的（文档解析、XBRL 查询等），这里放进线程池执行，使调用方的
    事件循环不被阻塞。

    Args:
        toolkit: 满足最小执行接口的工具集合。
        name: 工具名。
        arguments: 工具参数。
        timeout_seconds: 超时秒数。

    Returns:
        统一信封字典；超时时返回超时错误信封。

    Raises:
        无。
    """

    try:
        return await asyncio.wait_for(
            asyncio.to_thread(toolkit.execute, name, arguments),
            timeout=timeout_seconds,
        )
    except asyncio.TimeoutError:
        Log.warn(f"工具执行超时: name={name}, timeout={timeout_seconds}s", module=MODULE)
        return build_timeout_envelope(name, timeout_seconds)
