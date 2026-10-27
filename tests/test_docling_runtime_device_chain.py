"""``dayu/docling_runtime.py`` 转换尝试链单元测试。

覆盖真源的两条契约：

- `_plan_conversion_attempts` 按「设备 × backend」笛卡尔积展开，且在 ``resolved``
  不是 ``cpu`` 时追加 CPU 兜底档（``cpu`` 自身不重复追加）；
- `run_docling_pdf_conversion` 沿该链逐档回退，命中即返回；全链失败时抛最后一次
  异常并以**首次**失败作为 ``__cause__``。

平台与 CUDA 可用性通过 monkeypatch 注入，不依赖真实运行环境；也不真实跑 docling，
转换器构造被替换成占位对象。
"""

from __future__ import annotations

from typing import Any

import pytest

from dayu import docling_runtime


def _set_platform(
    monkeypatch: pytest.MonkeyPatch,
    *,
    is_windows: bool,
    cuda_available: bool = False,
) -> None:
    """固定平台与 CUDA 探测结果，隔离宿主环境差异。

    Args:
        monkeypatch: pytest 提供的属性替换设施。
        is_windows: True 表示模拟 Windows 平台。
        cuda_available: Windows ``auto`` 分支使用的 CUDA 可用性。

    Returns:
        无。

    Raises:
        无。
    """

    monkeypatch.setattr(docling_runtime, "_is_windows_platform", lambda: is_windows)
    monkeypatch.setattr(
        docling_runtime, "_is_windows_cuda_available", lambda: cuda_available
    )


def _chain(resolved_device_name: str) -> list[tuple[str, str]]:
    """把尝试链摊平成 ``(backend, device)`` 二元组列表，便于断言。

    Args:
        resolved_device_name: 已规范化的 Docling 设备名。

    Returns:
        有序的 ``(backend_name, device_name)`` 列表。

    Raises:
        无。
    """

    return [
        (attempt.backend_name, attempt.device_name)
        for attempt in docling_runtime._plan_conversion_attempts(resolved_device_name)
    ]


def test_unix_auto_chain_appends_cpu_tier(monkeypatch: pytest.MonkeyPatch) -> None:
    """非 Windows + ``auto``：加速器档优先 docling-parse，并整档兜底到 CPU。"""

    _set_platform(monkeypatch, is_windows=False)

    assert _chain("auto") == [
        ("docling-parse", "auto"),
        ("pypdfium2", "auto"),
        ("docling-parse", "cpu"),
        ("pypdfium2", "cpu"),
    ]


def test_unix_explicit_cuda_chain_appends_cpu_tier(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """非 Windows + 显式 ``cuda``（含 ROCm）：同样追加 CPU 兜底档。"""

    _set_platform(monkeypatch, is_windows=False)

    assert _chain("cuda") == [
        ("docling-parse", "cuda"),
        ("pypdfium2", "cuda"),
        ("docling-parse", "cpu"),
        ("pypdfium2", "cpu"),
    ]


def test_windows_auto_without_cuda_prefers_pypdfium2_in_every_tier(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Windows + ``auto`` 且 CUDA 不可用：两档都把 pypdfium2 提到首位。"""

    _set_platform(monkeypatch, is_windows=True, cuda_available=False)

    assert _chain("auto") == [
        ("pypdfium2", "auto"),
        ("docling-parse", "auto"),
        ("pypdfium2", "cpu"),
        ("docling-parse", "cpu"),
    ]


def test_windows_explicit_cuda_keeps_docling_parse_first_on_accelerator_tier(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Windows + 显式 ``cuda``：加速器档 docling-parse 优先，CPU 档按 Windows 策略反转。"""

    _set_platform(monkeypatch, is_windows=True, cuda_available=True)

    assert _chain("cuda") == [
        ("docling-parse", "cuda"),
        ("pypdfium2", "cuda"),
        ("pypdfium2", "cpu"),
        ("docling-parse", "cpu"),
    ]


@pytest.mark.parametrize("is_windows", [False, True])
def test_cpu_device_does_not_duplicate_cpu_tier(
    monkeypatch: pytest.MonkeyPatch, is_windows: bool
) -> None:
    """``resolved == cpu`` 时只有一档，不重复追加 CPU。"""

    _set_platform(monkeypatch, is_windows=is_windows)

    chain = _chain("cpu")

    assert len(chain) == 2
    assert {device_name for _, device_name in chain} == {"cpu"}


class _StubConverter:
    """占位转换器，仅用于把尝试参数透传给测试回调。

    与 `DocumentConverter` 不同型，测试回调的参数因此标注为 `Any`。
    """

    def __init__(self, backend_name: str, device_name: str) -> None:
        self.backend_name = backend_name
        self.device_name = device_name


def _stub_converter_builder(monkeypatch: pytest.MonkeyPatch) -> None:
    """把转换器构造替换成占位实现，避免真实装配 docling。

    Args:
        monkeypatch: pytest 提供的属性替换设施。

    Returns:
        无。

    Raises:
        无。
    """

    def _build(
        attempt: docling_runtime._DoclingConversionAttempt,
        **_: object,
    ) -> _StubConverter:
        return _StubConverter(attempt.backend_name, attempt.device_name)

    monkeypatch.setattr(docling_runtime, "_build_attempt_converter", _build)


def test_run_conversion_falls_back_to_cpu_on_explicit_cuda(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """显式 ``cuda`` 下加速器档全败时，最终由 CPU 档完成转换。"""

    _set_platform(monkeypatch, is_windows=False)
    monkeypatch.setenv(docling_runtime.DOCLING_DEVICE_ENV, "cuda")
    _stub_converter_builder(monkeypatch)

    attempted: list[tuple[str, str]] = []

    def _convert(converter: Any) -> str:
        attempted.append((converter.backend_name, converter.device_name))
        if converter.device_name != "cpu":
            raise RuntimeError(f"加速器失败: {converter.device_name}")
        return f"ok:{converter.backend_name}"

    assert docling_runtime.run_docling_pdf_conversion(_convert) == "ok:docling-parse"
    assert attempted == [
        ("docling-parse", "cuda"),
        ("pypdfium2", "cuda"),
        ("docling-parse", "cpu"),
    ]


def test_run_conversion_reports_first_failure_as_cause(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """全链失败时抛最后一次异常，并保留首次失败作为 ``__cause__``。"""

    _set_platform(monkeypatch, is_windows=False)
    monkeypatch.setenv(docling_runtime.DOCLING_DEVICE_ENV, "cuda")
    _stub_converter_builder(monkeypatch)

    def _convert(converter: Any) -> str:
        raise RuntimeError(f"失败: {converter.backend_name}/{converter.device_name}")

    with pytest.raises(RuntimeError) as excinfo:
        docling_runtime.run_docling_pdf_conversion(_convert)

    assert str(excinfo.value) == "失败: pypdfium2/cpu"
    assert isinstance(excinfo.value.__cause__, RuntimeError)
    assert str(excinfo.value.__cause__) == "失败: docling-parse/cuda"
