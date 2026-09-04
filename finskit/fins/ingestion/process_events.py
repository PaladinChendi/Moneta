"""`process` 长事务事件模型。"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from finskit.fins.domain.document_models import now_iso8601


class ProcessEventType(StrEnum):
    """`process` 长事务事件类型。"""

    PIPELINE_STARTED = "pipeline_started"
    DOCUMENT_STARTED = "document_started"
    DOCUMENT_SKIPPED = "document_skipped"
    DOCUMENT_COMPLETED = "document_completed"
    DOCUMENT_FAILED = "document_failed"
    PIPELINE_COMPLETED = "pipeline_completed"


@dataclass(frozen=True)
class ProcessEvent:
    """`process` 事件。

    Attributes:
        event_type: 事件类型。
        ticker: 股票代码。
        document_id: 可选文档 ID。
        payload: 事件负载。
        emitted_at: 事件生成时间（ISO8601）。
    """

    event_type: ProcessEventType
    ticker: str
    document_id: str | None = None
    payload: dict[str, Any] = field(default_factory=dict)
    emitted_at: str = field(default_factory=now_iso8601)
