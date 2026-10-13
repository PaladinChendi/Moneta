"""财报工具的 MCP server 入口。

本模块把 `fins.toolkit.FinsToolkit` 装配出的工具原样映射到 MCP 协议，使任何支持
MCP 的客户端（Claude Code、Claude Desktop、其它 agent 框架）都能调用同一套财报读取
能力。

它只做协议转换，不定义任何工具：工具名、JSON Schema、参数校验、结果截断与
`fetch_more` 续读语义全部来自 `dayu.engine.ToolRegistry`，因此 MCP 客户端看到的
行为与直接调用 `FinsToolkit.execute()` 完全一致。

启动：

```bash
# 工作区默认 ~/moneta-workspace；需要换时加 --base <WORKSPACE> 或设 MONETA_WORKSPACE
fins-mcp
```
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any, Sequence

from mcp.server import Server, ServerRequestContext
from mcp.server.stdio import stdio_server
from mcp.types import (
    CallToolRequestParams,
    CallToolResult,
    ListToolsResult,
    PaginatedRequestParams,
    TextContent,
    Tool,
)

from dayu.log import Log, route_all_logs_to_stderr, set_level_from_flags
from dayu.workspace_paths import DEFAULT_WORKSPACE_DIR, resolve_default_workspace
from fins.tool_exec import (
    ToolExecutorProtocol as ToolExecutorProtocol,
    build_timeout_envelope as _build_timeout_envelope,
    execute_with_timeout as _execute_with_timeout,
)
from fins import __version__
from fins.toolkit import DEFAULT_TOOL_TIMEOUT_SECONDS, FinsToolkit

MODULE = "FINS.MCP"

_SERVER_NAME = "fins"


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
        description="通过 MCP 暴露财报工具（只读工具 + 下载 job 工具）",
    )
    parser.add_argument(
        "--base",
        default=resolve_default_workspace(),
        help=f"工作区根目录；默认取环境变量 MONETA_WORKSPACE，未设置时为 {DEFAULT_WORKSPACE_DIR}",
    )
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


async def serve(toolkit: FinsToolkit, *, tool_timeout_seconds: float) -> None:
    """以 stdio 传输运行 MCP server。

    Args:
        toolkit: 已装配的财报工具集合。
        tool_timeout_seconds: 单次工具调用超时秒数。

    Returns:
        无。

    Raises:
        无。
    """

    tools = [
        Tool(
            name=schema["function"]["name"],
            description=schema["function"]["description"],
            input_schema=schema["function"]["parameters"],
        )
        for schema in toolkit.get_schemas()
    ]

    async def list_tools(
        ctx: ServerRequestContext[Any], params: PaginatedRequestParams | None
    ) -> ListToolsResult:
        """返回全部财报工具。

        Args:
            ctx: 请求上下文。
            params: 分页参数；工具数量固定且很少，不分页。

        Returns:
            MCP 工具列表。

        Raises:
            无。
        """

        del ctx, params
        return ListToolsResult(tools=tools)

    async def call_tool(ctx: ServerRequestContext[Any], params: CallToolRequestParams) -> CallToolResult:
        """执行一次工具调用并返回 JSON 文本结果。

        工具失败（信封 `ok=false`）同时标记 `is_error`，让宿主能识别失败；信封本身
        原样放在文本内容里，模型仍按 `error` / `hint` 决定下一步。

        Args:
            ctx: 请求上下文。
            params: 工具名与参数。

        Returns:
            单条文本内容的工具结果，内容为统一信封的 JSON 文本。

        Raises:
            无。
        """

        del ctx
        envelope = await _execute_with_timeout(toolkit, params.name, params.arguments or {}, tool_timeout_seconds)
        return CallToolResult(
            content=[TextContent(text=json.dumps(envelope, ensure_ascii=False))],
            is_error=not envelope.get("ok", False),
        )

    server: Server[Any] = Server(
        _SERVER_NAME,
        version=__version__,
        on_list_tools=list_tools,
        on_call_tool=call_tool,
    )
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
