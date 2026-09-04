"""财报读取工具的装配入口。

`FinsToolkit` 是本包对外的通用 Python 接口：它把工作区目录装配成一组可被任意 LLM
调用框架消费的工具。

设计边界：

- 工具的 JSON Schema、参数校验、结果截断与 `fetch_more` 续读，全部由
  `finskit.tooling.ToolRegistry` 提供；本模块不重新定义任何工具，只负责装配与转发。
- 工具集合固定为财报**只读**工具。下载、上传、预处理属于确定性批处理，走
  `finskit.cli`，不暴露给模型自行决策。
- 装配对宿主没有任何假设：不需要 run / session / 权限系统，只需要一个工作区目录。

典型用法：

```python
toolkit = FinsToolkit(Path("./workspace"))
schemas = toolkit.get_schemas()           # OpenAI function calling 格式
result = toolkit.execute("list_documents", {"ticker": "AAPL"})
```
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from finskit.exec_context import ToolExecutionContext
from finskit.fins.service_runtime import DefaultFinsRuntime
from finskit.fins.tools.fins_tools import register_fins_read_tools
from finskit.fins.tools.service import FinsToolService
from finskit.gate import FileLockCnDownloadPdfGate
from finskit.limits import FinsToolLimits, build_fins_tool_limits_from_env
from finskit.runtime.log import Log
from finskit.tooling.tool_registry import ToolRegistry

MODULE = "FINSKIT.TOOLKIT"

DEFAULT_TOOL_TIMEOUT_SECONDS = 90.0


class FinsToolkit:
    """财报只读工具集合。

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
        """装配财报只读工具。

        Args:
            workspace_root: 工作区根目录，即 `download` / `process` 写入数据的目录。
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


__all__ = [
    "DEFAULT_TOOL_TIMEOUT_SECONDS",
    "FinsToolkit",
]
