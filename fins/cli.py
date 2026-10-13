"""`fins` 命令行入口：给模型调用的财报工具。

`fins` 只承载模型侧渠道：每个工具都是一等子命令，参数经 `--json` 传入，结果以统一
信封 JSON 输出到 stdout。

- 财报只读工具：`list_documents` / `read_section` / `get_financial_statement` / ...
- `download`：同步下载财报，阻塞到下载结束。参数与源仓库的
  `start_financial_filing_download_job` 相同，返回该 job 终态时的状态信封。
- `fetch_more`：续读被截断的结果。
- `schema [工具名]`：打印工具的 JSON Schema。

源仓库的下载 job 工具（start / status / cancel）把 job 状态放在进程内存里，而这里每次
调用都是新进程，跨调用轮询不成立，因此命令行不暴露这三个工具，改为在单个进程内跑完
整个 job 的 `download`。需要异步下载的宿主由宿主自己放后台执行；常驻进程的 `fins-mcp`
仍然暴露完整的 job 工具。收到 SIGINT / SIGTERM 时取消 job，并在其进入终态后输出信封。

本模块只做协议转换，不定义任何工具：工具名、JSON Schema、参数校验、结果截断与
`fetch_more` 续读语义全部来自 `dayu.engine.ToolRegistry`，与 `fins-mcp`、
`FinsToolkit` 的行为一致。面向人的运维命令（上传、重建、CI 快照）见仓库内的 `utils/admin.py`。

```bash
# 工作区默认 ~/moneta-workspace；需要换时加 --base <WORKSPACE> 或设 MONETA_WORKSPACE
fins list_documents --json '{"ticker": "AAPL"}'
fins download --json '{"ticker": "AAPL"}'
fins schema read_section
```

退出码：0 表示已产出信封（工具成败看信封里的 `error`）；2 表示用法错误；1 表示工具集
装配失败或执行异常。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import signal
import sys
import threading
from pathlib import Path
from types import FrameType
from typing import Any, Sequence

from dayu.log import Log, route_all_logs_to_stderr, set_level_from_flags
from dayu.workspace_paths import DEFAULT_WORKSPACE_DIR, resolve_default_workspace
from fins.tool_exec import execute_with_timeout
from fins.toolkit import (
    DEFAULT_TOOL_TIMEOUT_SECONDS,
    DOWNLOAD_START_TOOL_NAME,
    JOB_TOOL_NAMES,
    TOOL_NAMES,
    FinsToolkit,
)

MODULE = "FINS.CLI"

_SCHEMA_COMMAND = "schema"
DOWNLOAD_COMMAND = "download"
_DOWNLOAD_DESCRIPTION = (
    "同步下载单个 ticker 的财报，支持美股、A 股和港股；命令阻塞到下载结束，返回 job 终态。"
    "已下载的文件会跳过，可放心重复执行。耗时可能达数分钟，宿主支持时放后台执行。"
)

# 命令行直接暴露的注册表工具：job 工具依赖跨调用存活的进程内存，由 `download` 代替。
CLI_TOOL_NAMES: tuple[str, ...] = tuple(name for name in TOOL_NAMES if name not in JOB_TOOL_NAMES)
COMMAND_NAMES: tuple[str, ...] = (*CLI_TOOL_NAMES, DOWNLOAD_COMMAND)

# 退出码语义：工具本身的失败（含超时、找不到文档）通过 stdout 上的错误信封表达，进程
# 仍然退出 0；非零只代表"这次调用根本没能产生信封"，即命令行用法错误或装配失败。
EXIT_OK = 0
EXIT_INTERNAL_ERROR = 1
EXIT_USAGE_ERROR = 2


def _add_common_args(parser: argparse.ArgumentParser) -> None:
    """追加所有子命令共用的参数。

    Args:
        parser: 子命令解析器。

    Returns:
        无。

    Raises:
        无。
    """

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
    parser.add_argument("--verbose", action="store_true", help="输出详细日志（写 stderr）")
    parser.add_argument("--debug", action="store_true", help="输出调试日志（写 stderr）")
    parser.add_argument("--quiet", action="store_true", help="只输出错误日志（写 stderr）")


def build_parser() -> argparse.ArgumentParser:
    """构建命令行参数解析器。

    Args:
        无。

    Returns:
        已注册全部工具子命令与 `schema` 的解析器。

    Raises:
        无。
    """

    parser = argparse.ArgumentParser(
        prog="fins",
        description="财报分析工具：每个工具是一个子命令，参数经 --json 传入，结果为一行统一信封 JSON",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    for name in COMMAND_NAMES:
        tool = subparsers.add_parser(name, help=f"参数见 fins schema {name}")
        tool.add_argument(
            "--json",
            dest="arguments_json",
            default="{}",
            help="工具参数，JSON 对象字符串，默认 {}；传 - 表示从 stdin 读取",
        )
        _add_common_args(tool)

    schema = subparsers.add_parser(_SCHEMA_COMMAND, help="打印工具的 JSON Schema（OpenAI function calling 格式）")
    schema.add_argument("tool", nargs="?", default=None, choices=COMMAND_NAMES, help="只打印该工具；省略时打印全部")
    _add_common_args(schema)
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


def _build_toolkit(base: str, tool_timeout: float) -> FinsToolkit | None:
    """装配工具集合，失败时记录日志并返回 None。

    Args:
        base: 工作区根目录。
        tool_timeout: 单次工具调用超时秒数。

    Returns:
        已装配的工具集合；装配失败时为 None。

    Raises:
        无。
    """

    try:
        return FinsToolkit(Path(base), tool_timeout_seconds=tool_timeout)
    except Exception as exc:
        Log.error(f"工具集装配失败: {exc}", module=MODULE)
        return None


def _run_tool(base: str, tool: str, arguments_json: str, tool_timeout: float) -> int:
    """执行一次工具调用，把统一信封打印到 stdout。

    Args:
        base: 工作区根目录。
        tool: 工具名。
        arguments_json: `--json` 原始字符串。
        tool_timeout: 单次工具调用超时秒数。

    Returns:
        进程退出码；0 表示已产生信封（无论工具成功与否）。

    Raises:
        无。
    """

    try:
        arguments = parse_arguments_json(arguments_json)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_USAGE_ERROR

    toolkit = _build_toolkit(base, tool_timeout)
    if toolkit is None:
        return EXIT_INTERNAL_ERROR

    try:
        envelope = asyncio.run(execute_with_timeout(toolkit, tool, arguments, tool_timeout))
    except Exception as exc:
        Log.error(f"工具执行异常退出: name={tool}, error={exc}", module=MODULE)
        return EXIT_INTERNAL_ERROR

    print(json.dumps(envelope, ensure_ascii=False))
    return EXIT_OK


def build_cli_schemas(registry_schemas: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """把注册表 schema 转成命令行可见的子命令 schema。

    去掉 job 工具，并以下载启动工具的参数定义生成 `download` 的 schema，保证两者参数
    始终一致。

    Args:
        registry_schemas: `FinsToolkit.get_schemas()` 的返回。

    Returns:
        按 `COMMAND_NAMES` 顺序排列的 schema 列表。

    Raises:
        ValueError: 注册表中缺少下载启动工具时抛出。
    """

    by_name = {schema["function"]["name"]: schema for schema in registry_schemas}
    start = by_name.get(DOWNLOAD_START_TOOL_NAME)
    if start is None:
        raise ValueError(f"注册表缺少下载启动工具: {DOWNLOAD_START_TOOL_NAME}")
    download = json.loads(json.dumps(start))
    download["function"]["name"] = DOWNLOAD_COMMAND
    download["function"]["description"] = _DOWNLOAD_DESCRIPTION
    by_name[DOWNLOAD_COMMAND] = download
    return [by_name[name] for name in COMMAND_NAMES]


def _rewrite_retry_tool_name(envelope: dict[str, Any]) -> dict[str, Any]:
    """把信封里指向下载启动工具的重试建议改写为 `download` 子命令。

    Args:
        envelope: 下载终态信封。

    Returns:
        原信封（原地改写）。

    Raises:
        无。
    """

    value = envelope.get("value")
    next_step = value.get("next_step") if isinstance(value, dict) else None
    if isinstance(next_step, dict) and next_step.get("tool_name") == DOWNLOAD_START_TOOL_NAME:
        next_step["tool_name"] = DOWNLOAD_COMMAND
    return envelope


def _print_download_progress(envelope: dict[str, Any], last_line: list[str]) -> None:
    """进度有变化时向 stderr 输出一行。

    Args:
        envelope: 未终态的下载信封。
        last_line: 单元素列表，保存上一次输出的内容，用于去重。

    Returns:
        无。

    Raises:
        无。
    """

    value = envelope.get("value") or {}
    job = value.get("job") or {}
    progress = value.get("progress") or {}
    line = (
        f"[fins download] {job.get('ticker')} {job.get('status')}"
        f" stage={job.get('stage')} {progress.get('completed') or 0}/{progress.get('total') or '?'}"
    )
    if line != last_line[0]:
        last_line[0] = line
        print(line, file=sys.stderr, flush=True)


def _run_download(base: str, arguments_json: str, tool_timeout: float, quiet: bool) -> int:
    """同步执行一次下载，把 job 终态信封打印到 stdout。

    Args:
        base: 工作区根目录。
        arguments_json: `--json` 原始字符串。
        tool_timeout: 单次内部工具调用（启动 / 查询 / 取消）的超时秒数。
        quiet: 为 True 时不输出进度行。

    Returns:
        进程退出码；0 表示已产生信封（无论下载成功与否）。

    Raises:
        无。
    """

    try:
        arguments = parse_arguments_json(arguments_json)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_USAGE_ERROR

    toolkit = _build_toolkit(base, tool_timeout)
    if toolkit is None:
        return EXIT_INTERNAL_ERROR

    cancel_event = threading.Event()

    def _request_cancel(signum: int, frame: FrameType | None) -> None:
        """首次信号请求取消 job；再次收到信号时立即中断。"""

        del frame
        if cancel_event.is_set():
            raise KeyboardInterrupt
        print(f"[fins download] 收到信号 {signum}，正在取消下载……", file=sys.stderr, flush=True)
        cancel_event.set()

    previous_handlers = {
        signum: signal.signal(signum, _request_cancel) for signum in (signal.SIGINT, signal.SIGTERM)
    }
    last_line = [""]
    try:
        envelope = toolkit.download(
            arguments,
            cancel_requested=cancel_event.is_set,
            on_update=None if quiet else lambda current: _print_download_progress(current, last_line),
        )
    except Exception as exc:
        Log.error(f"下载异常退出: error={exc}", module=MODULE)
        return EXIT_INTERNAL_ERROR
    finally:
        for signum, handler in previous_handlers.items():
            signal.signal(signum, handler)

    print(json.dumps(_rewrite_retry_tool_name(envelope), ensure_ascii=False))
    return EXIT_OK


def _run_schema(base: str, tool: str | None, tool_timeout: float) -> int:
    """打印工具的 JSON Schema。

    Args:
        base: 工作区根目录。
        tool: 只打印该工具的 schema；为 None 时打印全部工具。
        tool_timeout: 单次工具调用超时秒数，仅用于装配。

    Returns:
        进程退出码。

    Raises:
        无。
    """

    toolkit = _build_toolkit(base, tool_timeout)
    if toolkit is None:
        return EXIT_INTERNAL_ERROR

    schemas = build_cli_schemas(toolkit.get_schemas())
    if tool is not None:
        schemas = [schema for schema in schemas if schema["function"]["name"] == tool]
    print(json.dumps(schemas[0] if tool is not None else schemas, ensure_ascii=False, indent=2))
    return EXIT_OK


def main(argv: Sequence[str] | None = None) -> int:
    """命令行主入口。

    Args:
        argv: 可选参数序列；为 None 时使用 `sys.argv[1:]`。

    Returns:
        进程退出码；0 表示已产生信封或 schema，2 表示用法错误，1 表示装配或执行异常。

    Raises:
        SystemExit: argparse 遇到未知子命令等用法错误时以退出码 2 抛出。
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
    if args.command == _SCHEMA_COMMAND:
        return _run_schema(args.base, args.tool, float(args.tool_timeout))
    if args.command == DOWNLOAD_COMMAND:
        return _run_download(args.base, args.arguments_json, float(args.tool_timeout), bool(args.quiet))
    return _run_tool(args.base, args.command, args.arguments_json, float(args.tool_timeout))


if __name__ == "__main__":
    sys.exit(main())


__all__ = [
    "CLI_TOOL_NAMES",
    "COMMAND_NAMES",
    "DOWNLOAD_COMMAND",
    "EXIT_INTERNAL_ERROR",
    "EXIT_OK",
    "EXIT_USAGE_ERROR",
    "build_cli_schemas",
    "build_parser",
    "main",
    "parse_arguments_json",
]
