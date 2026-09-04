"""``finskit/tool_cli.py`` 只读工具命令行适配层单元测试。

覆盖点：
- `--json` 参数解析：默认值、合法对象、非法 JSON、非对象、从 stdin 读取。
- 工作区默认值：`FINSKIT_WORKSPACE` 环境变量优先于内置 `./workspace`。
- 退出码语义：工具失败仍退出 0（信封里表达），只有用法错误退出非 0。
- stdout 只承载信封 / schema，且始终是合法 JSON。
"""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from finskit.runtime.workspace_paths import DEFAULT_WORKSPACE_DIR
from finskit.tool_cli import (
    EXIT_OK,
    EXIT_USAGE_ERROR,
    build_parser,
    main,
    parse_arguments_json,
)
from finskit.toolkit import DEFAULT_TOOL_TIMEOUT_SECONDS


@pytest.mark.unit
def test_parse_arguments_json_defaults_to_empty_dict() -> None:
    """验证空串与空白串都解析成空参数字典。

    Args:
        无。

    Returns:
        无。

    Raises:
        AssertionError: 断言失败时抛出。
    """

    assert parse_arguments_json("") == {}
    assert parse_arguments_json("   ") == {}
    assert parse_arguments_json("{}") == {}


@pytest.mark.unit
def test_parse_arguments_json_parses_object() -> None:
    """验证合法 JSON 对象被原样解析。

    Args:
        无。

    Returns:
        无。

    Raises:
        AssertionError: 断言失败时抛出。
    """

    assert parse_arguments_json('{"ticker": "AAPL", "limit": 3}') == {"ticker": "AAPL", "limit": 3}


@pytest.mark.unit
def test_parse_arguments_json_rejects_invalid_and_non_object() -> None:
    """验证非法 JSON 与非对象 JSON 都被拒绝。

    工具参数在 schema 层面恒为对象，这里提前拦截可以给出比 schema 校验更直白的报错。

    Args:
        无。

    Returns:
        无。

    Raises:
        AssertionError: 断言失败时抛出。
    """

    with pytest.raises(ValueError):
        parse_arguments_json("{not json}")
    with pytest.raises(ValueError):
        parse_arguments_json('["AAPL"]')


@pytest.mark.unit
def test_parse_arguments_json_reads_stdin(monkeypatch: pytest.MonkeyPatch) -> None:
    """验证 `-` 表示从 stdin 读取参数。

    Args:
        monkeypatch: pytest 提供的替换工具。

    Returns:
        无。

    Raises:
        AssertionError: 断言失败时抛出。
    """

    monkeypatch.setattr("sys.stdin", io.StringIO('{"ticker": "9988.HK"}'))
    assert parse_arguments_json("-") == {"ticker": "9988.HK"}


@pytest.mark.unit
def test_parser_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    """验证工作区默认值与超时默认值。

    Args:
        monkeypatch: pytest 提供的替换工具。

    Returns:
        无。

    Raises:
        AssertionError: 断言失败时抛出。
    """

    monkeypatch.delenv("FINSKIT_WORKSPACE", raising=False)
    args = build_parser().parse_args(["list_documents"])
    # 默认值是展开后的绝对路径，与当前工作目录无关
    assert args.base == str(Path(DEFAULT_WORKSPACE_DIR).expanduser())
    assert not args.base.startswith(".")
    assert args.tool_timeout == DEFAULT_TOOL_TIMEOUT_SECONDS
    assert args.arguments_json == "{}"

    monkeypatch.setenv("FINSKIT_WORKSPACE", "/tmp/fins-ws")
    assert build_parser().parse_args(["list_documents"]).base == "/tmp/fins-ws"


@pytest.mark.unit
def test_main_requires_tool_name_or_list(capsys: pytest.CaptureFixture[str]) -> None:
    """验证既不给工具名也不给 --list 时按用法错误退出。

    Args:
        capsys: pytest 提供的输出捕获器。

    Returns:
        无。

    Raises:
        AssertionError: 断言失败时抛出。
    """

    assert main([]) == EXIT_USAGE_ERROR
    assert capsys.readouterr().out == ""


@pytest.mark.unit
def test_main_rejects_invalid_json(capsys: pytest.CaptureFixture[str]) -> None:
    """验证非法 `--json` 按用法错误退出且不污染 stdout。

    Args:
        capsys: pytest 提供的输出捕获器。

    Returns:
        无。

    Raises:
        AssertionError: 断言失败时抛出。
    """

    assert main(["list_documents", "--json", "{oops}"]) == EXIT_USAGE_ERROR
    assert capsys.readouterr().out == ""


@pytest.mark.unit
def test_main_lists_tool_schemas(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """验证 --list 输出 OpenAI function calling 格式的完整 schema。

    Args:
        tmp_path: pytest 提供的临时工作区目录。
        capsys: pytest 提供的输出捕获器。

    Returns:
        无。

    Raises:
        AssertionError: 断言失败时抛出。
    """

    assert main(["--list", "--base", str(tmp_path)]) == EXIT_OK
    schemas = json.loads(capsys.readouterr().out)
    names = {schema["function"]["name"] for schema in schemas}
    assert "list_documents" in names
    assert "fetch_more" in names


@pytest.mark.unit
def test_main_executes_tool_and_prints_envelope(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """验证一次真实工具调用打印单行信封并退出 0。

    空工作区下 `list_documents` 必然失败，但失败属于信封语义而非进程失败，
    退出码仍应为 0。

    Args:
        tmp_path: pytest 提供的临时工作区目录。
        capsys: pytest 提供的输出捕获器。

    Returns:
        无。

    Raises:
        AssertionError: 断言失败时抛出。
    """

    exit_code = main(["list_documents", "--json", '{"ticker": "AAPL"}', "--base", str(tmp_path)])
    assert exit_code == EXIT_OK
    stdout = capsys.readouterr().out
    assert stdout.count("\n") == 1
    envelope = json.loads(stdout)
    assert "ok" in envelope


@pytest.mark.unit
def test_main_forwards_unknown_tool_as_error_envelope(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """验证未知工具名走信封错误而不是非 0 退出码。

    ToolRegistry 对未知工具返回统一错误信封，适配层不应把它升级成进程失败，
    否则调用方会把可读的 error/hint 当成命令崩溃。

    Args:
        tmp_path: pytest 提供的临时工作区目录。
        capsys: pytest 提供的输出捕获器。

    Returns:
        无。

    Raises:
        AssertionError: 断言失败时抛出。
    """

    assert main(["no_such_tool", "--base", str(tmp_path)]) == EXIT_OK
    envelope = json.loads(capsys.readouterr().out)
    assert envelope["ok"] is False
    assert envelope["error"]
