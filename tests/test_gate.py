"""``dayu/services/fins_download_lane_gate.py`` CN/HK 下载闸门单元测试。

覆盖点：
- permit 在限额内可正常获取与释放。
- 超过限额时会等待，并在等待期间响应取消。
- 未登记的 provider 直接报错，而不是静默放行。
"""

from __future__ import annotations

from pathlib import Path
from typing import cast

import pytest

from dayu.contracts.cancellation import CancelledError
from dayu.fins.pipelines.cn_download_models import CnSourceProvider
from dayu.services.fins_download_lane_gate import FileLockCnDownloadPdfGate


@pytest.mark.unit
def test_gate_grants_permit_within_limit(tmp_path: Path) -> None:
    """验证限额内可以正常拿到 permit 并在退出后释放。

    Args:
        tmp_path: pytest 提供的临时工作区目录。

    Returns:
        无。

    Raises:
        AssertionError: 断言失败时抛出。
    """

    gate = FileLockCnDownloadPdfGate(tmp_path, max_concurrency={"cninfo": 1})
    with gate.lease_for_provider("cninfo"):
        pass
    # 释放后应能再次获取，说明锁已被正确解除。
    with gate.lease_for_provider("cninfo"):
        pass


@pytest.mark.unit
def test_gate_blocks_when_limit_exhausted_and_honors_cancel(tmp_path: Path) -> None:
    """验证限额耗尽时等待，并在等待期间响应取消请求。

    Args:
        tmp_path: pytest 提供的临时工作区目录。

    Returns:
        无。

    Raises:
        AssertionError: 断言失败时抛出。
    """

    gate = FileLockCnDownloadPdfGate(tmp_path, max_concurrency={"cninfo": 1})
    with gate.lease_for_provider("cninfo"):
        with pytest.raises(CancelledError, match="取消"):
            with gate.lease_for_provider("cninfo", cancel_checker=lambda: True):
                pass


@pytest.mark.unit
def test_gate_rejects_unknown_provider(tmp_path: Path) -> None:
    """验证未登记的 provider 直接报错。

    Args:
        tmp_path: pytest 提供的临时工作区目录。

    Returns:
        无。

    Raises:
        AssertionError: 断言失败时抛出。
    """

    gate = FileLockCnDownloadPdfGate(tmp_path)
    with pytest.raises(ValueError, match="未知的下载 provider"):
        gate.lease_for_provider(cast(CnSourceProvider, "unknown"))


@pytest.mark.unit
def test_gate_rejects_invalid_limit(tmp_path: Path) -> None:
    """验证非正数并发上限在构造阶段就被拒绝。

    Args:
        tmp_path: pytest 提供的临时工作区目录。

    Returns:
        无。

    Raises:
        AssertionError: 断言失败时抛出。
    """

    with pytest.raises(ValueError, match="正整数"):
        FileLockCnDownloadPdfGate(tmp_path, max_concurrency={"cninfo": 0})
