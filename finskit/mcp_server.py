"""财报只读工具的 MCP server 入口。

本模块把 `finskit.toolkit.FinsToolkit` 装配出的工具原样映射到 MCP 协议，使任何支持
MCP 的客户端（Claude Code、Claude Desktop、其它 agent 框架）都能调用同一套财报读取
能力。

它只做协议转换，不定义任何工具：工具名、JSON Schema、参数校验、结果截断与
`fetch_more` 续读语义全部来自 `finskit.tooling.ToolRegistry`，因此 MCP 客户端看到的
行为与直接调用 `FinsToolkit.execute()` 完全一致。

启动：

```bash
fins-mcp --base ./workspace
```
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any, Protocol, Sequence

from finskit.runtime.log import Log, route_all_logs_to_stderr, set_level_from_flags
from finskit.toolkit import DEFAULT_TOOL_TIMEOUT_SECONDS, FinsToolkit

MODULE = "FINSKIT.MCP"

_SERVER_NAME = "finskit-fins"
_DEFAULT_WORKSPACE = "./workspace"
_MISSING_MCP_HINT = (
    "缺少 MCP 依赖。请先安装：pip install 'fins-skill[mcp]'（或 pip install mcp）。"
)


class ToolExecutorProtocol(Protocol):
    """本模块执行工具时依赖的最小接口。

    只要求"给工具名与参数、拿回统一信封"，因此 `FinsToolkit` 与测试替身都能满足，
    协议适配层不必依赖具体装配实现。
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


def build_parser() -> argparse.ArgumentParser:
    """构建 MCP server 参数解析器。

    Args:
        无。

    Returns:
        已注册参数的解析器。

    Raises:
        无。
    """

    parser = argparse.ArgumentParser(
        prog="fins-mcp",
        description="通过 MCP 暴露财报只读工具（数据摄取请使用 fins CLI）",
    )
    parser.add_argument("--base", default=_DEFAULT_WORKSPACE, help=f"工作区根目录，默认 {_DEFAULT_WORKSPACE}")
    parser.add_argument(
        "--tool-timeout",
        dest="tool_timeout",
        type=float,
        default=DEFAULT_TOOL_TIMEOUT_SECONDS,
        help=f"单次工具调用超时秒数，默认 {DEFAULT_TOOL_TIMEOUT_SECONDS}",
    )
    parser.add_argument("--verbose", action="store_true", help="输出详细日志")
    parser.add_argument("--debug", action="store_true", help="输出调试日志")
    parser.add_argument("--quiet", action="store_true", help="只输出错误日志")
    return parser


def _build_timeout_envelope(name: str, timeout_seconds: float) -> dict[str, Any]:
    """构建工具执行超时的统一错误信封。

    与 `ToolRegistry.execute` 的失败信封保持同一形状，避免客户端需要区分两种错误来源。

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


async def _execute_with_timeout(
    toolkit: ToolExecutorProtocol,
    name: str,
    arguments: dict[str, Any],
    timeout_seconds: float,
) -> dict[str, Any]:
    """在超时预算内执行一次工具调用。

    工具执行本身是同步阻塞的（文档解析、XBRL 查询等），这里放进线程池执行，避免
    阻塞 MCP 事件循环。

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
        return _build_timeout_envelope(name, timeout_seconds)


async def serve(toolkit: FinsToolkit, *, tool_timeout_seconds: float) -> None:
    """以 stdio 传输运行 MCP server。

    Args:
        toolkit: 已装配的财报工具集合。
        tool_timeout_seconds: 单次工具调用超时秒数。

    Returns:
        无。

    Raises:
        ImportError: 未安装 MCP 依赖时抛出。
    """

    try:
        from mcp.server import Server
        from mcp.server.stdio import stdio_server
        from mcp.types import TextContent, Tool
    except ImportError as exc:  # pragma: no cover - 依赖缺失属于部署问题
        raise ImportError(_MISSING_MCP_HINT) from exc

    server: Server = Server(_SERVER_NAME)

    @server.list_tools()
    async def list_tools() -> list[Tool]:
        """返回全部财报只读工具。

        Returns:
            MCP 工具定义列表。

        Raises:
            无。
        """

        tools: list[Tool] = []
        for schema in toolkit.get_schemas():
            function = schema["function"]
            tools.append(
                Tool(
                    name=function["name"],
                    description=function["description"],
                    inputSchema=function["parameters"],
                )
            )
        return tools

    @server.call_tool()
    async def call_tool(name: str, arguments: dict[str, Any]) -> list[TextContent]:
        """执行一次工具调用并返回 JSON 文本结果。

        Args:
            name: 工具名。
            arguments: 工具参数。

        Returns:
            单元素列表，内容为统一信封的 JSON 文本。

        Raises:
            无。
        """

        envelope = await _execute_with_timeout(toolkit, name, arguments, tool_timeout_seconds)
        return [TextContent(type="text", text=json.dumps(envelope, ensure_ascii=False))]

    async with stdio_server() as (read_stream, write_stream):
        await server.run(read_stream, write_stream, server.create_initialization_options())


def main(argv: Sequence[str] | None = None) -> int:
    """MCP server 主入口。

    Args:
        argv: 可选参数序列；为 None 时使用 `sys.argv[1:]`。

    Returns:
        进程退出码，0 表示正常结束。

    Raises:
        无。
    """

    args = build_parser().parse_args(argv)
    # stdio 传输占用 stdout 作为协议通道，所有日志必须先改道 stderr 再产生第一条日志。
    route_all_logs_to_stderr()
    set_level_from_flags(
        verbose=bool(args.verbose),
        debug=bool(args.debug),
        info=False,
        quiet=bool(args.quiet),
        log_level=None,
    )
    try:
        toolkit = FinsToolkit(
            Path(args.base),
            tool_timeout_seconds=float(args.tool_timeout),
        )
        Log.info(
            f"MCP server 启动: workspace={toolkit.workspace_root}, 工具={len(toolkit.get_tool_names())} 个",
            module=MODULE,
        )
        asyncio.run(serve(toolkit, tool_timeout_seconds=float(args.tool_timeout)))
    except KeyboardInterrupt:
        Log.info("MCP server 已停止", module=MODULE)
    except Exception as exc:
        Log.error(f"MCP server 异常退出: {exc}", module=MODULE)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())


__all__ = [
    "ToolExecutorProtocol",
    "build_parser",
    "main",
    "serve",
]
