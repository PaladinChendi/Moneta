"""``fins/mcp_server.py`` MCP 适配层单元测试。

覆盖点：
- 参数解析默认值。
- 工具执行的超时信封与正常转发。
- 真实 stdio 往返：子进程启动 `fins.mcp_server`，用 MCP 客户端握手、列工具、调用工具、
  关闭 stdin 后进程退出。
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path
from typing import Any

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from fins.mcp_server import _build_timeout_envelope, _execute_with_timeout, build_parser
from dayu.workspace_paths import DEFAULT_WORKSPACE_DIR
from fins.toolkit import DEFAULT_TOOL_TIMEOUT_SECONDS, FinsToolkit


class _StubToolkit:
    """按指定行为响应的工具集合替身。

    Args:
        delay_seconds: 每次调用前的睡眠秒数，用于制造超时。
        envelope: 期望返回的统一信封。
    """

    def __init__(self, *, delay_seconds: float, envelope: dict[str, Any]) -> None:
        """初始化替身。

        Args:
            delay_seconds: 每次调用前的睡眠秒数。
            envelope: 期望返回的统一信封。

        Returns:
            无。

        Raises:
            无。
        """

        self._delay_seconds = delay_seconds
        self._envelope = envelope

    def execute(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """模拟一次工具执行。

        Args:
            name: 工具名。
            arguments: 工具参数。

        Returns:
            构造好的统一信封。

        Raises:
            无。
        """

        del name, arguments
        time.sleep(self._delay_seconds)
        return self._envelope


@pytest.mark.unit
def test_parser_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    """验证 MCP server 参数默认值。

    工作区默认值会读 `MONETA_WORKSPACE`，因此断言前先清掉该变量，避免受宿主环境影响。

    Args:
        monkeypatch: pytest 提供的替换工具。

    Returns:
        无。

    Raises:
        AssertionError: 断言失败时抛出。
    """

    monkeypatch.delenv("MONETA_WORKSPACE", raising=False)
    args = build_parser().parse_args([])
    # 默认值是展开后的绝对路径，与当前工作目录无关
    assert args.base == str(Path(DEFAULT_WORKSPACE_DIR).expanduser())
    assert not args.base.startswith(".")
    assert args.tool_timeout == DEFAULT_TOOL_TIMEOUT_SECONDS

    monkeypatch.setenv("MONETA_WORKSPACE", "/tmp/moneta-ws")
    assert build_parser().parse_args([]).base == "/tmp/moneta-ws"


@pytest.mark.unit
def test_timeout_envelope_shape() -> None:
    """验证超时信封与工具失败信封同形。

    Returns:
        无。

    Raises:
        AssertionError: 断言失败时抛出。
    """

    envelope = _build_timeout_envelope("read_section", 1.5)
    assert envelope["ok"] is False
    assert envelope["error"] == "tool_execution_timeout"
    assert "read_section" in envelope["message"]
    assert envelope["hint"]


@pytest.mark.unit
def test_execute_with_timeout_returns_timeout_envelope() -> None:
    """验证超出预算时返回超时信封而不是抛异常。

    Returns:
        无。

    Raises:
        AssertionError: 断言失败时抛出。
    """

    stub = _StubToolkit(delay_seconds=0.3, envelope={"ok": True, "value": {}})
    envelope = asyncio.run(_execute_with_timeout(stub, "read_section", {}, 0.05))
    assert envelope["error"] == "tool_execution_timeout"


@pytest.mark.unit
def test_execute_with_timeout_forwards_success_envelope() -> None:
    """验证预算内正常返回工具原始信封。

    Returns:
        无。

    Raises:
        AssertionError: 断言失败时抛出。
    """

    expected = {"ok": True, "value": {"documents": []}}
    stub = _StubToolkit(delay_seconds=0.0, envelope=expected)
    envelope = asyncio.run(_execute_with_timeout(stub, "list_documents", {"ticker": "AAPL"}, 5.0))
    assert envelope == expected


@pytest.mark.unit
def test_execute_with_timeout_uses_real_toolkit(tmp_path: Path) -> None:
    """验证真实 toolkit 也能经由该路径返回信封。

    Args:
        tmp_path: pytest 提供的临时工作区目录。

    Returns:
        无。

    Raises:
        AssertionError: 断言失败时抛出。
    """

    toolkit = FinsToolkit(tmp_path)
    envelope = asyncio.run(_execute_with_timeout(toolkit, "list_documents", {"ticker": "AAPL"}, 30.0))
    assert "ok" in envelope


@pytest.mark.unit
def test_stdio_round_trip_with_real_mcp_client(tmp_path: Path) -> None:
    """验证真实 MCP 客户端能经 stdio 完成握手、列工具与调用工具。

    这条用例锁住与 mcp SDK 版本的兼容性：SDK 的低层 Server API 发生不兼容变更时，
    这里会在启动阶段直接失败，而不是等到用户接入宿主时才暴露。

    Args:
        tmp_path: pytest 提供的临时工作区目录。

    Returns:
        无。

    Raises:
        AssertionError: 断言失败时抛出。
    """

    async def run() -> tuple[str, list[str], dict[str, Any], bool]:
        """启动 server 子进程并完成一轮调用。"""

        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "fins.mcp_server", "--base", str(tmp_path), "--quiet"],
        )
        async with stdio_client(params) as (read_stream, write_stream):
            async with ClientSession(read_stream, write_stream) as session:
                init = await session.initialize()
                tools = (await session.list_tools()).tools
                result = await session.call_tool("list_documents", {"ticker": "AAPL"})
                envelope = json.loads(result.content[0].text)  # type: ignore[union-attr]
                return init.server_info.name, [tool.name for tool in tools], envelope, result.is_error

    server_name, tool_names, envelope, is_error = asyncio.run(asyncio.wait_for(run(), timeout=60))

    assert server_name == "fins"
    assert sorted(tool_names) == sorted(FinsToolkit(tmp_path).get_tool_names())
    assert envelope["ok"] is False
    assert envelope["error"] == "not_found"
    assert is_error is True
