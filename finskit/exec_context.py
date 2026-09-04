"""单次工具调用的执行上下文契约。

`ToolExecutionContext` 是装配层与工具执行层之间唯一的上下文载体：装配层负责构造它，
`ToolRegistry` 与 `TruncationManager` 只读消费它。所有字段都可选，因此在没有 run /
iteration 概念的宿主里（例如 MCP server、脚本直调）可以只传超时与取消令牌。
"""

from __future__ import annotations

from dataclasses import dataclass

from finskit.contracts.cancellation import CancellationToken


@dataclass(frozen=True)
class ToolExecutionContext:
    """单次 tool call 的强类型执行上下文。

    Args:
        run_id: 宿主侧的一次运行 ID；无该概念时传 None。
        iteration_id: 宿主侧的一轮推理 ID；无该概念时传 None。
        tool_call_id: 本次工具调用 ID，用于关联模型返回的 tool_call。
        index_in_iteration: 本次工具在同一轮中的顺序索引。
        timeout_seconds: 本次工具调用的预算秒数。
        cancellation_token: 本次工具调用可观察的取消令牌。

    Returns:
        无。

    Raises:
        无。
    """

    run_id: str | None = None
    iteration_id: str | None = None
    tool_call_id: str | None = None
    index_in_iteration: int = 0
    timeout_seconds: float | None = None
    cancellation_token: CancellationToken | None = None


__all__ = [
    "ToolExecutionContext",
]
