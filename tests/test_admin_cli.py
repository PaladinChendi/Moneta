"""``utils/admin.py`` 独立命令行入口单元测试。

覆盖点：
- argparse → `FinsCommand` 的映射与流式标记。
- 结果状态到退出码的显式归类（未知状态必须报错而不是被当成功）。

策略：只测参数构建与状态归类，不真正发起下载 / 处理。
"""

from __future__ import annotations

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import sys
from types import ModuleType

import pytest

from dayu.contracts.fins import (
    DownloadCommandPayload,
    DownloadResultData,
    DownloadSummary,
    FinsCommandName,
    ProcessCommandPayload,
)


ADMIN_SCRIPT_PATH = Path(__file__).resolve().parents[1] / "utils" / "admin.py"


def _load_admin_module() -> ModuleType:
    """按路径加载 `utils/admin.py`（它是脚本，不在包内）。

    Returns:
        已执行模块体的脚本模块。

    Raises:
        RuntimeError: 无法构建模块 spec 时抛出。
    """

    spec = spec_from_file_location("fins_admin_script", ADMIN_SCRIPT_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"无法加载脚本: {ADMIN_SCRIPT_PATH}")
    module = module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


_admin = _load_admin_module()
_classify_status = _admin._classify_status
_is_failure = _admin._is_failure
build_command = _admin.build_command
build_parser = _admin.build_parser


@pytest.mark.unit
def test_build_download_command_marks_stream() -> None:
    """验证 download 被构建成流式命令且载荷类型正确。

    Returns:
        无。

    Raises:
        AssertionError: 断言失败时抛出。
    """

    args = build_parser().parse_args(["download", "--ticker", "AAPL", "--forms", "10K", "--base", "./workspace"])
    command = build_command(args)
    assert command.name == FinsCommandName.DOWNLOAD
    assert command.stream is True
    assert isinstance(command.payload, DownloadCommandPayload)
    assert command.payload.form_type == ("10K",)


@pytest.mark.unit
def test_build_process_command_collects_document_ids() -> None:
    """验证 process 的多个 --document-id 会被规范化收集。

    Returns:
        无。

    Raises:
        AssertionError: 断言失败时抛出。
    """

    args = build_parser().parse_args(
        ["process", "--ticker", "AAPL", "--document-id", "fil_1", "--document-id", "fil_2"]
    )
    command = build_command(args)
    assert isinstance(command.payload, ProcessCommandPayload)
    assert set(command.payload.document_ids) == {"fil_1", "fil_2"}


@pytest.mark.unit
def test_process_filing_is_not_streaming() -> None:
    """验证单文档处理走同步路径。

    Returns:
        无。

    Raises:
        AssertionError: 断言失败时抛出。
    """

    args = build_parser().parse_args(["process_filing", "--ticker", "AAPL", "--document-id", "fil_1"])
    assert build_command(args).stream is False


@pytest.mark.unit
def test_classify_status_rejects_unknown_status() -> None:
    """验证未显式归类的状态会抛错，避免被静默当成功。

    Returns:
        无。

    Raises:
        AssertionError: 断言失败时抛出。
    """

    assert _classify_status("failed", frozenset({"ok"})) is True
    assert _classify_status("ok", frozenset({"ok"})) is False
    with pytest.raises(ValueError, match="未显式归类"):
        _classify_status("weird", frozenset({"ok"}))


@pytest.mark.unit
def test_is_failure_for_download_result() -> None:
    """验证下载结果状态能被正确归类为成功/失败。

    Returns:
        无。

    Raises:
        AssertionError: 断言失败时抛出。
    """

    summary = DownloadSummary(total=0, downloaded=0, skipped=0, failed=0, elapsed_ms=0)
    ok_result = DownloadResultData(pipeline="sec", status="ok", ticker="AAPL", summary=summary)
    failed_result = DownloadResultData(pipeline="sec", status="failed", ticker="AAPL", summary=summary)
    assert _is_failure(ok_result) is False
    assert _is_failure(failed_result) is True
