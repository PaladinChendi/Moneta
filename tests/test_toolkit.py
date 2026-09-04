"""``finskit/toolkit.py`` 装配层单元测试。

覆盖点：
- 工具集合与 schema 形状（含框架级 `fetch_more` 自动挂载）。
- 空工作区下的错误信封语义（不抛异常，只返回失败信封）。
- 限制配置的注入与非法参数校验。

策略：全部在 `tmp_path` 工作区上运行，不联网、不依赖已下载数据。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from finskit.limits import FinsToolLimits, build_fins_tool_limits_from_env
from finskit.toolkit import FinsToolkit

_EXPECTED_READ_TOOLS = {
    "list_documents",
    "get_document_sections",
    "read_section",
    "search_document",
    "list_tables",
    "get_table",
    "get_page_content",
    "get_financial_statement",
    "query_xbrl_facts",
}


@pytest.mark.unit
def test_toolkit_registers_all_read_tools(tmp_path: Path) -> None:
    """验证装配后暴露全部只读工具，并自动挂载 fetch_more。

    Args:
        tmp_path: pytest 提供的临时工作区目录。

    Returns:
        无。

    Raises:
        AssertionError: 断言失败时抛出。
    """

    toolkit = FinsToolkit(tmp_path)
    names = set(toolkit.get_tool_names())
    assert _EXPECTED_READ_TOOLS.issubset(names)
    assert "fetch_more" in names


@pytest.mark.unit
def test_toolkit_schema_is_openai_function_shape(tmp_path: Path) -> None:
    """验证 schema 为 OpenAI function calling 结构，可直接投喂模型。

    Args:
        tmp_path: pytest 提供的临时工作区目录。

    Returns:
        无。

    Raises:
        AssertionError: 断言失败时抛出。
    """

    schemas = FinsToolkit(tmp_path).get_schemas()
    assert schemas
    for schema in schemas:
        assert schema["type"] == "function"
        function = schema["function"]
        assert isinstance(function["name"], str) and function["name"]
        assert isinstance(function["description"], str) and function["description"]
        assert function["parameters"]["type"] == "object"


@pytest.mark.unit
def test_toolkit_execute_returns_error_envelope_for_unknown_ticker(tmp_path: Path) -> None:
    """验证空工作区查询返回失败信封而不是抛异常。

    Args:
        tmp_path: pytest 提供的临时工作区目录。

    Returns:
        无。

    Raises:
        AssertionError: 断言失败时抛出。
    """

    envelope = FinsToolkit(tmp_path).execute("list_documents", {"ticker": "AAPL"})
    assert envelope["ok"] is False
    assert isinstance(envelope["error"], str) and envelope["error"]


@pytest.mark.unit
def test_toolkit_execute_rejects_unknown_tool(tmp_path: Path) -> None:
    """验证调用未注册工具时返回失败信封。

    Args:
        tmp_path: pytest 提供的临时工作区目录。

    Returns:
        无。

    Raises:
        AssertionError: 断言失败时抛出。
    """

    envelope = FinsToolkit(tmp_path).execute("not_a_tool", {})
    assert envelope["ok"] is False


@pytest.mark.unit
def test_toolkit_rejects_non_positive_timeout(tmp_path: Path) -> None:
    """验证非法超时预算在装配阶段就被拒绝。

    Args:
        tmp_path: pytest 提供的临时工作区目录。

    Returns:
        无。

    Raises:
        AssertionError: 断言失败时抛出。
    """

    with pytest.raises(ValueError, match="tool_timeout_seconds"):
        FinsToolkit(tmp_path, tool_timeout_seconds=0.0)


@pytest.mark.unit
def test_toolkit_rejects_file_as_workspace(tmp_path: Path) -> None:
    """验证工作区路径指向文件时直接报错。

    Args:
        tmp_path: pytest 提供的临时工作区目录。

    Returns:
        无。

    Raises:
        AssertionError: 断言失败时抛出。
    """

    file_path = tmp_path / "not_a_dir"
    file_path.write_text("x", encoding="utf-8")
    with pytest.raises(ValueError, match="不是目录"):
        FinsToolkit(file_path)


@pytest.mark.unit
def test_limits_from_env_overrides_default(monkeypatch: pytest.MonkeyPatch) -> None:
    """验证限制配置可由环境变量覆盖。

    Args:
        monkeypatch: pytest 环境变量补丁夹具。

    Returns:
        无。

    Raises:
        AssertionError: 断言失败时抛出。
    """

    monkeypatch.setenv("FINSKIT_SEARCH_DOCUMENT_MAX_ITEMS", "7")
    limits = build_fins_tool_limits_from_env()
    assert limits.search_document_max_items == 7
    assert limits.list_documents_max_items == FinsToolLimits().list_documents_max_items


@pytest.mark.unit
@pytest.mark.parametrize("raw", ["0", "-1", "abc"])
def test_limits_from_env_rejects_invalid_value(monkeypatch: pytest.MonkeyPatch, raw: str) -> None:
    """验证非法环境变量不会被静默降级成默认值。

    Args:
        monkeypatch: pytest 环境变量补丁夹具。
        raw: 非法环境变量取值。

    Returns:
        无。

    Raises:
        AssertionError: 断言失败时抛出。
    """

    monkeypatch.setenv("FINSKIT_LIST_TABLES_MAX_ITEMS", raw)
    with pytest.raises(ValueError, match="FINSKIT_LIST_TABLES_MAX_ITEMS"):
        build_fins_tool_limits_from_env()


@pytest.mark.unit
def test_toolkit_uses_injected_limits(tmp_path: Path) -> None:
    """验证显式传入的限制配置会被装配层采用。

    Args:
        tmp_path: pytest 提供的临时工作区目录。

    Returns:
        无。

    Raises:
        AssertionError: 断言失败时抛出。
    """

    limits = FinsToolLimits(search_document_max_items=3)
    toolkit = FinsToolkit(tmp_path, limits=limits)
    assert toolkit.workspace_root == tmp_path.resolve()
    assert toolkit.tool_service is not None
