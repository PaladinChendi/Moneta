"""`fins` 命令行（`fins/cli.py`）单元测试。

覆盖点：
- `--json` 参数解析：默认值、合法对象、非法 JSON、非对象、从 stdin 读取。
- 工作区默认值：`MONETA_WORKSPACE` 环境变量优先于内置 `~/moneta-workspace`。
- 退出码语义：工具失败仍退出 0（信封里表达），只有用法错误退出非 0。
- stdout 只承载信封 / schema，且始终是合法 JSON。
- 子命令清单 `TOOL_NAMES` 与 ToolRegistry 实际注册的工具一致，且包含源仓库的下载 job 工具。
- 命令行不暴露 job 工具，改由同步 `download` 子命令承载，其 schema 与启动工具参数一致。
"""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from dayu.workspace_paths import DEFAULT_WORKSPACE_DIR
from fins.cli import (
    COMMAND_NAMES,
    DOWNLOAD_COMMAND,
    EXIT_OK,
    EXIT_USAGE_ERROR,
    build_parser,
    main,
    parse_arguments_json,
)
from fins.toolkit import DEFAULT_TOOL_TIMEOUT_SECONDS, DOWNLOAD_START_TOOL_NAME, JOB_TOOL_NAMES, TOOL_NAMES, FinsToolkit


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
    """验证工具子命令的工作区默认值与超时默认值。

    Args:
        monkeypatch: pytest 提供的替换工具。

    Returns:
        无。

    Raises:
        AssertionError: 断言失败时抛出。
    """

    monkeypatch.delenv("MONETA_WORKSPACE", raising=False)
    args = build_parser().parse_args(["list_documents"])
    # 默认值是展开后的绝对路径，与当前工作目录无关
    assert args.base == str(Path(DEFAULT_WORKSPACE_DIR).expanduser())
    assert not args.base.startswith(".")
    assert args.tool_timeout == DEFAULT_TOOL_TIMEOUT_SECONDS
    assert args.arguments_json == "{}"

    monkeypatch.setenv("MONETA_WORKSPACE", "/tmp/moneta-ws")
    assert build_parser().parse_args(["list_documents"]).base == "/tmp/moneta-ws"


@pytest.mark.unit
def test_read_tool_names_match_registry(tmp_path: Path) -> None:
    """验证命令行子命令清单与 ToolRegistry 实际注册的工具一致。

    `TOOL_NAMES` 是为了在不装配工作区的前提下构建 parser 而维护的静态清单，
    新增或改名工具时若忘记同步，这里会直接失败。

    Args:
        tmp_path: pytest 提供的临时工作区目录。

    Returns:
        无。

    Raises:
        AssertionError: 断言失败时抛出。
    """

    toolkit = FinsToolkit(tmp_path)
    assert sorted(toolkit.get_tool_names()) == sorted(TOOL_NAMES)
    # 与源仓库一致：只注册下载 job 工具，不注册预处理 job 工具
    assert "start_financial_filing_download_job" in TOOL_NAMES
    assert "start_financial_document_preprocess_job" not in TOOL_NAMES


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
def test_main_rejects_unknown_tool_name(capsys: pytest.CaptureFixture[str]) -> None:
    """验证未知工具名在 argparse 层被拒绝，且不污染 stdout。

    工具名是 `fins` 的一等子命令，拼错时应像任何未知子命令一样按用法错误退出，
    并在 stderr 列出可选子命令供调用方自我纠正。

    Args:
        capsys: pytest 提供的输出捕获器。

    Returns:
        无。

    Raises:
        AssertionError: 断言失败时抛出。
    """

    with pytest.raises(SystemExit) as exc_info:
        main(["no_such_tool"])
    assert exc_info.value.code == EXIT_USAGE_ERROR
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "list_documents" in captured.err


@pytest.mark.unit
def test_schema_prints_all_tools(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """验证 `fins schema` 输出 OpenAI function calling 格式的完整 schema。

    Args:
        tmp_path: pytest 提供的临时工作区目录。
        capsys: pytest 提供的输出捕获器。

    Returns:
        无。

    Raises:
        AssertionError: 断言失败时抛出。
    """

    assert main(["schema", "--base", str(tmp_path)]) == EXIT_OK
    schemas = json.loads(capsys.readouterr().out)
    names = {schema["function"]["name"] for schema in schemas}
    assert names == set(COMMAND_NAMES)


@pytest.mark.unit
def test_schema_prints_single_tool(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """验证 `fins schema <工具名>` 只输出该工具的 schema。

    Args:
        tmp_path: pytest 提供的临时工作区目录。
        capsys: pytest 提供的输出捕获器。

    Returns:
        无。

    Raises:
        AssertionError: 断言失败时抛出。
    """

    assert main(["schema", "read_section", "--base", str(tmp_path)]) == EXIT_OK
    schema = json.loads(capsys.readouterr().out)
    assert schema["function"]["name"] == "read_section"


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
    assert envelope["ok"] is False
    assert envelope["error"]


@pytest.mark.unit
def test_cli_hides_job_tools_and_exposes_download() -> None:
    """验证命令行不暴露依赖进程内存的 job 工具，而是提供同步 `download`。

    Args:
        无。

    Returns:
        无。

    Raises:
        AssertionError: 断言失败时抛出。
    """

    assert DOWNLOAD_COMMAND in COMMAND_NAMES
    assert not set(JOB_TOOL_NAMES) & set(COMMAND_NAMES)
    parser = build_parser()
    for name in JOB_TOOL_NAMES:
        with pytest.raises(SystemExit):
            parser.parse_args([name, "--json", "{}"])


@pytest.mark.unit
def test_schema_lists_cli_commands_and_download_mirrors_start_tool(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """验证 `schema` 与子命令一一对应，且 `download` 的参数与启动工具完全一致。

    Args:
        tmp_path: pytest 提供的临时工作区目录。
        capsys: pytest 提供的输出捕获器。

    Returns:
        无。

    Raises:
        AssertionError: 断言失败时抛出。
    """

    assert main(["schema", "--base", str(tmp_path)]) == EXIT_OK
    schemas = json.loads(capsys.readouterr().out)
    assert [schema["function"]["name"] for schema in schemas] == list(COMMAND_NAMES)

    start = next(
        schema for schema in FinsToolkit(tmp_path).get_schemas() if schema["function"]["name"] == DOWNLOAD_START_TOOL_NAME
    )
    download = next(schema for schema in schemas if schema["function"]["name"] == DOWNLOAD_COMMAND)
    assert download["function"]["parameters"] == start["function"]["parameters"]


@pytest.mark.unit
def test_download_returns_terminal_envelope_and_rewrites_retry_tool(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """验证 `download` 输出终态信封，并把重试建议指向 `download` 子命令。

    Args:
        tmp_path: pytest 提供的临时工作区目录。
        monkeypatch: pytest 提供的补丁工具。
        capsys: pytest 提供的输出捕获器。

    Returns:
        无。

    Raises:
        AssertionError: 断言失败时抛出。
    """

    captured: dict[str, object] = {}

    def fake_download(self: FinsToolkit, arguments: dict[str, object], **kwargs: object) -> dict[str, object]:
        """记录参数并返回一个失败终态信封。"""

        captured["arguments"] = arguments
        return {
            "ok": True,
            "value": {
                "job": {"job_id": "job_x", "status": "failed"},
                "next_step": {"action": "stop_or_retry", "tool_name": DOWNLOAD_START_TOOL_NAME, "job_id": "job_x"},
            },
        }

    monkeypatch.setattr(FinsToolkit, "download", fake_download)
    exit_code = main([DOWNLOAD_COMMAND, "--json", '{"ticker": "AAPL"}', "--base", str(tmp_path), "--quiet"])

    assert exit_code == EXIT_OK
    assert captured["arguments"] == {"ticker": "AAPL"}
    stdout = capsys.readouterr().out
    assert stdout.count("\n") == 1
    assert json.loads(stdout)["value"]["next_step"]["tool_name"] == DOWNLOAD_COMMAND


@pytest.mark.unit
def test_download_invalid_argument_is_envelope(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """验证下载参数非法时直接输出启动工具的错误信封，不进入轮询。

    Args:
        tmp_path: pytest 提供的临时工作区目录。
        capsys: pytest 提供的输出捕获器。

    Returns:
        无。

    Raises:
        AssertionError: 断言失败时抛出。
    """

    exit_code = main([DOWNLOAD_COMMAND, "--json", '{"ticker": "AAPL", "form_types": ["BOGUS"]}', "--base", str(tmp_path)])

    assert exit_code == EXIT_OK
    envelope = json.loads(capsys.readouterr().out)
    assert envelope["ok"] is False
    assert envelope["error"]
