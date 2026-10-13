"""财报工具的装配入口。

`FinsToolkit` 是本包对外的通用 Python 接口：它把工作区目录装配成一组可被任意 LLM
调用框架消费的工具，与源仓库 dayu-agent 给模型的财报工具集一致：

- `fins` 工具集：9 个财报只读工具 + 框架级续读工具 `fetch_more`。
- `ingestion` 工具集：财报下载 job 的启动 / 状态 / 取消。job 管理器沿用源仓库的进程内
  实现，状态只存在于当前进程内存，适合 MCP server 这类常驻进程。
- `download()`：同步下载。在当前进程内启动下载 job 并轮询到终态，供每次调用都是新进程、
  无法跨调用持有 job 的命令行使用。

设计边界：

- 工具的 JSON Schema、参数校验、结果截断与 `fetch_more` 续读，全部由
  `dayu.engine.ToolRegistry` 提供；本模块不重新定义任何工具，只负责装配与转发。
- 装配对宿主没有任何假设：不需要 run / session / 权限系统，只需要一个工作区目录。

典型用法：

```python
toolkit = FinsToolkit(Path("./workspace"))
schemas = toolkit.get_schemas()           # OpenAI function calling 格式
result = toolkit.execute("list_documents", {"ticker": "AAPL"})
```
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Callable

from dayu.contracts.protocols import ToolExecutionContext
from dayu.fins.service_runtime import DefaultFinsRuntime
from dayu.fins.tools.fins_tools import register_fins_ingestion_tools, register_fins_read_tools
from dayu.fins.tools.service import FinsToolService
from dayu.services.fins_download_lane_gate import FileLockCnDownloadPdfGate
from dayu.contracts.tool_configs import FinsToolLimits, build_fins_tool_limits_from_env
from dayu.log import Log
from dayu.engine.tool_registry import ToolRegistry

MODULE = "FINS.TOOLKIT"

DEFAULT_TOOL_TIMEOUT_SECONDS = 90.0
DEFAULT_DOWNLOAD_POLL_SECONDS = 1.0

DOWNLOAD_START_TOOL_NAME = "start_financial_filing_download_job"
DOWNLOAD_STATUS_TOOL_NAME = "get_financial_filing_download_job_status"
DOWNLOAD_CANCEL_TOOL_NAME = "cancel_financial_filing_download_job"

# 下载 job 工具：job 状态只在进程内存里，只有常驻进程（MCP server / Python 宿主）能跨调用使用。
JOB_TOOL_NAMES: tuple[str, ...] = (
    DOWNLOAD_START_TOOL_NAME,
    DOWNLOAD_STATUS_TOOL_NAME,
    DOWNLOAD_CANCEL_TOOL_NAME,
)

_POLL_ACTION = "poll_status"

# 已注册工具名的静态清单，供 `fins` 命令行在不装配工作区的前提下构建子命令。
# 真源仍是 ToolRegistry；测试会断言两者一致，新增或改名工具时必须同步这里。
TOOL_NAMES: tuple[str, ...] = (
    "list_documents",
    "get_document_sections",
    "read_section",
    "search_document",
    "list_tables",
    "get_table",
    "get_page_content",
    "get_financial_statement",
    "query_xbrl_facts",
    *JOB_TOOL_NAMES,
    "fetch_more",
)


class FinsToolkit:
    """财报工具集合。

    一个实例对应一个工作区。实例内部持有共享的 `FinsToolService`（含 processor 缓存）
    与已注册工具的 `ToolRegistry`，因此应尽量长期复用，而不是每次调用都重建。
    """

    def __init__(
        self,
        workspace_root: Path,
        *,
        limits: FinsToolLimits | None = None,
        tool_timeout_seconds: float = DEFAULT_TOOL_TIMEOUT_SECONDS,
    ) -> None:
        """装配财报工具。

        Args:
            workspace_root: 工作区根目录，下载 job 写入、只读工具读取的都是这里。
            limits: 工具返回上限配置；为 None 时从环境变量构建。
            tool_timeout_seconds: 单次工具调用的预算秒数，随执行上下文下传。

        Returns:
            无。

        Raises:
            ValueError: 工作区路径非法或限制配置非法时抛出。
        """

        if tool_timeout_seconds <= 0:
            raise ValueError(f"tool_timeout_seconds 必须为正数，当前值: {tool_timeout_seconds}")
        resolved_root = workspace_root.expanduser().resolve()
        if resolved_root.exists() and not resolved_root.is_dir():
            raise ValueError(f"工作区根目录不是目录: {resolved_root}")

        self._workspace_root = resolved_root
        self._limits = limits or build_fins_tool_limits_from_env()
        self._tool_timeout_seconds = tool_timeout_seconds
        self._runtime = DefaultFinsRuntime.create(
            workspace_root=resolved_root,
            cn_download_pdf_gate=FileLockCnDownloadPdfGate(resolved_root),
        )
        self._service = self._runtime.get_tool_service(
            processor_cache_max_entries=self._limits.processor_cache_max_entries
        )
        self._registry = ToolRegistry()
        register_fins_read_tools(
            self._registry,
            service=self._service,
            limits=self._limits,
            timeout_budget=tool_timeout_seconds,
        )
        register_fins_ingestion_tools(
            self._registry,
            service_factory=self._runtime.build_ingestion_service_factory(),
            manager_key=self._runtime.get_ingestion_manager_key(),
            timeout_budget=tool_timeout_seconds,
        )
        Log.verbose(
            f"财报工具装配完成: workspace={resolved_root}, 工具数={len(self._registry.tools)}",
            module=MODULE,
        )

    @property
    def workspace_root(self) -> Path:
        """返回工作区根目录。

        Returns:
            已解析的工作区绝对路径。
        """

        return self._workspace_root

    @property
    def tool_service(self) -> FinsToolService:
        """返回底层财报工具服务。

        需要绕开工具信封、直接以强类型方式调用读取能力的调用方可以用它。

        Returns:
            共享的 `FinsToolService` 实例。
        """

        return self._service

    def get_schemas(self) -> list[dict[str, Any]]:
        """返回全部工具的 OpenAI function calling schema。

        返回值包含框架级续读工具 `fetch_more`；当某次调用结果被截断时，模型必须用
        返回里的 `truncation.fetch_more_args` 调用它继续读取。

        Args:
            无。

        Returns:
            工具 schema 列表，可直接作为 OpenAI / Anthropic 请求的 tools 参数来源。

        Raises:
            无。
        """

        return self._registry.get_schemas()

    def get_tool_names(self) -> list[str]:
        """返回已注册工具名列表。

        Args:
            无。

        Returns:
            按注册顺序排列的工具名，含 `fetch_more`。

        Raises:
            无。
        """

        return list(self._registry.tools.keys())

    def execute(
        self,
        name: str,
        arguments: dict[str, Any],
        *,
        tool_call_id: str | None = None,
    ) -> dict[str, Any]:
        """执行一次工具调用。

        该方法不抛业务异常：参数非法、文档不存在、处理器不支持等失败都以统一错误
        信封返回，调用方按 `ok` 字段判断。

        Args:
            name: 工具名，必须来自 `get_tool_names()`。
            arguments: 工具参数字典。
            tool_call_id: 可选的调用 ID，用于把结果关联回模型返回的 tool_call。

        Returns:
            统一信封字典。成功为 ``{"ok": True, "value": ..., "truncation": ...}``；
            失败为 ``{"ok": False, "error": "<code>", "message": ...}``。

        Raises:
            无。
        """

        context = ToolExecutionContext(
            tool_call_id=tool_call_id,
            timeout_seconds=self._tool_timeout_seconds,
        )
        return self._registry.execute(name, arguments, context)

    def download(
        self,
        arguments: dict[str, Any],
        *,
        poll_interval_seconds: float = DEFAULT_DOWNLOAD_POLL_SECONDS,
        cancel_requested: Callable[[], bool] | None = None,
        on_update: Callable[[dict[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
        """同步下载财报：启动下载 job 并在当前进程内轮询到终态。

        参数与 `start_financial_filing_download_job` 完全相同，返回其最后一次状态信封，
        因此 job / progress / result_summary / recent_issues / failure / next_step 的语义
        与 job 工具一致。job 只存在于当前进程内存，函数返回后即无需再查询。

        Args:
            arguments: 下载参数，同 `start_financial_filing_download_job`。
            poll_interval_seconds: 两次状态查询之间的间隔秒数。
            cancel_requested: 可选取消探针；返回 True 时取消 job，并继续等到它进入终态。
            on_update: 可选回调，每拿到一次未终态的信封调用一次，用于输出进度。

        Returns:
            统一信封字典。启动失败（参数非法、市场不支持等）时为启动工具的信封；
            否则为 job 进入终态后的状态工具信封。

        Raises:
            ValueError: 轮询间隔不是正数时抛出。
        """

        if poll_interval_seconds <= 0:
            raise ValueError(f"poll_interval_seconds 必须为正数，当前值: {poll_interval_seconds}")
        envelope = self.execute(DOWNLOAD_START_TOOL_NAME, arguments)
        cancel_sent = False
        while (job_id := _pending_job_id(envelope)) is not None:
            if on_update is not None:
                on_update(envelope)
            if not cancel_sent and cancel_requested is not None and cancel_requested():
                Log.info(f"收到取消请求，正在取消下载 job: {job_id}", module=MODULE)
                self.execute(DOWNLOAD_CANCEL_TOOL_NAME, {"job_id": job_id})
                cancel_sent = True
            time.sleep(poll_interval_seconds)
            envelope = self.execute(DOWNLOAD_STATUS_TOOL_NAME, {"job_id": job_id})
        return envelope


def _pending_job_id(envelope: dict[str, Any]) -> str | None:
    """从下载信封中取出仍需轮询的 job_id。

    Args:
        envelope: 启动或状态工具的统一信封。

    Returns:
        `next_step.action` 为轮询时返回 job_id；已终态、启动失败或信封异常时返回 None。

    Raises:
        无。
    """

    if not envelope.get("ok"):
        return None
    value = envelope.get("value")
    if not isinstance(value, dict):
        return None
    next_step = value.get("next_step")
    if not isinstance(next_step, dict) or next_step.get("action") != _POLL_ACTION:
        return None
    job_id = next_step.get("job_id")
    return job_id if isinstance(job_id, str) and job_id else None


__all__ = [
    "DEFAULT_DOWNLOAD_POLL_SECONDS",
    "DEFAULT_TOOL_TIMEOUT_SECONDS",
    "DOWNLOAD_CANCEL_TOOL_NAME",
    "DOWNLOAD_START_TOOL_NAME",
    "DOWNLOAD_STATUS_TOOL_NAME",
    "JOB_TOOL_NAMES",
    "FinsToolkit",
    "TOOL_NAMES",
]
