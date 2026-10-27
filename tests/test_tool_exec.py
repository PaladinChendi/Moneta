"""``fins/tool_exec.py`` 超时执行语义单元测试。

覆盖点：
- 超时后调用方立即拿到信封，不等工具线程跑完（命令行进程因此能按时退出）。
- 工具异常原样向上传递。
- 并发执行槽位：排队期间已被放弃的调用不再执行。
"""

from __future__ import annotations

import asyncio
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from fins import tool_exec
from fins.tool_exec import execute_with_timeout

_ROOT = Path(__file__).resolve().parent.parent


class _BlockingToolkit:
    """阻塞到被释放才返回的工具集合替身，并记录实际执行次数。"""

    def __init__(self) -> None:
        """初始化替身。

        Returns:
            无。

        Raises:
            无。
        """

        self.release = threading.Event()
        self.calls: list[str] = []
        self._lock = threading.Lock()

    def execute(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """记录调用并阻塞到 `release` 置位。

        Args:
            name: 工具名。
            arguments: 工具参数。

        Returns:
            成功信封。

        Raises:
            无。
        """

        del arguments
        with self._lock:
            self.calls.append(name)
        self.release.wait(timeout=10)
        return {"ok": True, "value": {}}


class _FailingToolkit:
    """执行即抛异常的工具集合替身。"""

    def execute(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """抛出运行时异常。

        Args:
            name: 工具名。
            arguments: 工具参数。

        Returns:
            无。

        Raises:
            RuntimeError: 总是抛出。
        """

        del arguments
        raise RuntimeError(f"boom: {name}")


@pytest.mark.unit
def test_timeout_returns_without_waiting_for_tool_thread() -> None:
    """验证超时后 `asyncio.run` 立即返回，而不是等工具线程结束。

    Returns:
        无。

    Raises:
        AssertionError: 断言失败时抛出。
    """

    toolkit = _BlockingToolkit()
    try:
        started = time.monotonic()
        envelope = asyncio.run(execute_with_timeout(toolkit, "read_section", {}, 0.05))
        elapsed = time.monotonic() - started
    finally:
        toolkit.release.set()
    assert envelope["error"] == "tool_execution_timeout"
    assert elapsed < 2.0


@pytest.mark.unit
def test_tool_exception_propagates() -> None:
    """验证工具抛出的异常原样传给调用方。

    Returns:
        无。

    Raises:
        AssertionError: 断言失败时抛出。
    """

    with pytest.raises(RuntimeError, match="boom: list_documents"):
        asyncio.run(execute_with_timeout(_FailingToolkit(), "list_documents", {}, 5.0))


@pytest.mark.unit
def test_abandoned_queued_call_is_skipped(monkeypatch: pytest.MonkeyPatch) -> None:
    """验证槽位占满时排队超时的调用，拿到槽位后不再执行。

    Args:
        monkeypatch: pytest 提供的属性替换设施。

    Returns:
        无。

    Raises:
        AssertionError: 断言失败时抛出。
    """

    monkeypatch.setattr(tool_exec, "_TOOL_SLOTS", threading.BoundedSemaphore(1))
    toolkit = _BlockingToolkit()

    async def _run_both() -> list[dict[str, Any]]:
        return list(
            await asyncio.gather(
                execute_with_timeout(toolkit, "first", {}, 0.1),
                execute_with_timeout(toolkit, "second", {}, 0.1),
            )
        )

    try:
        envelopes = asyncio.run(_run_both())
    finally:
        toolkit.release.set()
    assert [envelope["error"] for envelope in envelopes] == ["tool_execution_timeout"] * 2

    # 第一个调用释放槽位后，第二个线程拿到槽位、发现已被放弃而直接返回。
    time.sleep(0.3)
    assert toolkit.calls == ["first"] or toolkit.calls == ["second"]


@pytest.mark.unit
def test_process_exits_promptly_after_timeout(tmp_path: Path) -> None:
    """验证真实进程在超时后按时退出，不被仍在运行的工具线程拖住。

    Args:
        tmp_path: pytest 提供的临时目录。

    Returns:
        无。

    Raises:
        AssertionError: 断言失败时抛出。
    """

    script = tmp_path / "slow_tool.py"
    script.write_text(
        "import asyncio, json, time\n"
        "from fins.tool_exec import execute_with_timeout\n"
        "class Slow:\n"
        "    def execute(self, name, arguments):\n"
        "        time.sleep(30)\n"
        "        return {'ok': True}\n"
        "print(json.dumps(asyncio.run(execute_with_timeout(Slow(), 'x', {}, 0.2))))\n",
        encoding="utf-8",
    )
    started = time.monotonic()
    completed = subprocess.run(
        [sys.executable, str(script)],
        check=False,
        cwd=_ROOT,
        capture_output=True,
        text=True,
        timeout=20,
    )
    elapsed = time.monotonic() - started
    assert completed.returncode == 0, completed.stderr
    assert "tool_execution_timeout" in completed.stdout
    assert elapsed < 15
