"""财报只读工具的命令行入口。

本模块把 `finskit.toolkit.FinsToolkit` 装配出的只读工具暴露成一条命令，使不依赖 MCP
的宿主（Claude Code skill、任意 shell、其它 agent 框架）也能调用同一套财报读取能力。

它与 `fins` 是两个刻意分开的入口，分界是"谁在决策"：

- `fins`：下载 / 上传 / 预处理。确定性批处理，不由模型逐步决策。
- `fins-tool`：财报只读工具。需要模型多轮探索、按结果决定下一步。

分成两个可执行文件而不是一个命令的两组子命令，是为了让这条边界结构化：`fins --help`
里看不到只读工具，`fins-tool --help` 里也看不到摄取命令，两类语义不会互相渗透。

与 `fins-mcp` 一样，本模块只做协议转换，不定义任何工具：工具名、JSON Schema、参数
校验、结果截断与 `fetch_more` 续读语义全部来自 `finskit.tooling.ToolRegistry`。

用法：

```bash
# 工作区默认 ~/fins-workspace；需要换时加 --base <WORKSPACE> 或设 FINSKIT_WORKSPACE
fins-tool --list
fins-tool list_documents --json '{"ticker": "AAPL"}'
```
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any, Sequence

from finskit.runtime.log import Log, route_all_logs_to_stderr, set_level_from_flags
from finskit.runtime.workspace_paths import DEFAULT_WORKSPACE_DIR, resolve_default_workspace
from finskit.tool_exec import execute_with_timeout
from finskit.toolkit import DEFAULT_TOOL_TIMEOUT_SECONDS, FinsToolkit

MODULE = "FINSKIT.TOOL_CLI"


# 退出码语义：工具本身的失败（含超时、找不到文档）通过 stdout 上的错误信封表达，进程
# 仍然退出 0；非零只代表"这次调用根本没能产生信封"，即命令行用法错误或装配失败。
EXIT_OK = 0
EXIT_INTERNAL_ERROR = 1
EXIT_USAGE_ERROR = 2


def build_parser() -> argparse.ArgumentParser:
    """构建只读工具命令行的参数解析器。

    Args:
        无。

    Returns:
        已注册参数的解析器。

    Raises:
        无。
    """

    parser = argparse.ArgumentParser(
        prog="fins-tool",
        description="调用财报只读工具（下载 / 上传 / 预处理请使用 fins CLI）",
    )
    parser.add_argument("tool", nargs="?", default=None, help="工具名；省略时必须传 --list")
    parser.add_argument(
        "--json",
        dest="arguments_json",
        default="{}",
        help='工具参数，JSON 对象字符串，默认 {}；传 - 表示从 stdin 读取',
    )
    parser.add_argument(
        "--list",
        dest="list_tools",
        action="store_true",
        help="打印全部工具的 JSON Schema（OpenAI function calling 格式）后退出",
    )
    parser.add_argument(
        "--base",
        default=resolve_default_workspace(),
        help=f"工作区根目录；默认取环境变量 FINSKIT_WORKSPACE，未设置时为 {DEFAULT_WORKSPACE_DIR}",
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


def parse_arguments_json(raw: str) -> dict[str, Any]:
    """把 `--json` 的原始字符串解析成工具参数字典。

    Args:
        raw: JSON 对象字符串；`-` 表示从 stdin 读取；空串等价于 `{}`。

    Returns:
        工具参数字典。

    Raises:
        ValueError: 内容不是合法 JSON，或不是 JSON 对象时抛出。
    """

    text = sys.stdin.read() if raw == "-" else raw
    text = text.strip()
    if not text:
        return {}
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"--json 不是合法 JSON: {exc}") from exc
    if not isinstance(parsed, dict):
        raise ValueError(f"--json 必须是 JSON 对象，实际为 {type(parsed).__name__}")
    return parsed


def main(argv: Sequence[str] | None = None) -> int:
    """只读工具命令行主入口。

    Args:
        argv: 可选参数序列；为 None 时使用 `sys.argv[1:]`。

    Returns:
        进程退出码；0 表示已产生信封（无论工具成功与否）。

    Raises:
        无。
    """

    args = build_parser().parse_args(argv)
    # stdout 是数据通道（信封 / schema），日志必须先改道 stderr 再产生第一条日志。
    route_all_logs_to_stderr()
    set_level_from_flags(
        verbose=bool(args.verbose),
        debug=bool(args.debug),
        info=False,
        quiet=bool(args.quiet),
        log_level=None,
    )

    if not args.list_tools and not args.tool:
        print("需要指定工具名，或使用 --list 查看全部工具", file=sys.stderr)
        return EXIT_USAGE_ERROR

    try:
        arguments = parse_arguments_json(args.arguments_json)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_USAGE_ERROR

    try:
        toolkit = FinsToolkit(Path(args.base), tool_timeout_seconds=float(args.tool_timeout))
    except Exception as exc:
        Log.error(f"工具集装配失败: {exc}", module=MODULE)
        return EXIT_INTERNAL_ERROR

    if args.list_tools:
        print(json.dumps(toolkit.get_schemas(), ensure_ascii=False, indent=2))
        return EXIT_OK

    try:
        envelope = asyncio.run(
            execute_with_timeout(toolkit, args.tool, arguments, float(args.tool_timeout))
        )
    except Exception as exc:
        Log.error(f"工具执行异常退出: name={args.tool}, error={exc}", module=MODULE)
        return EXIT_INTERNAL_ERROR

    print(json.dumps(envelope, ensure_ascii=False))
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())


__all__ = [
    "EXIT_INTERNAL_ERROR",
    "EXIT_OK",
    "EXIT_USAGE_ERROR",
    "build_parser",
    "main",
    "parse_arguments_json",
]
