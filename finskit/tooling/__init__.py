"""工具执行框架。

本包提供与具体领域无关的工具注册与执行机制：

- `ToolRegistry`：工具注册表与统一执行入口，负责 schema 管理、参数校验、
  路径白名单、结果截断与统一成功/错误信封。
- `tool` 装饰器（`finskit.tooling.tools.base`）：把 JSON Schema 与运行时元数据
  挂到工具函数上，供注册表读取。
- `TruncationManager`：大结果截断与 `fetch_more` 续读。

领域工具（财报读取工具）只依赖这里的注册与执行约定，不依赖任何具体宿主。
"""

from .tool_contracts import DupCallSpec, ToolFunctionSchema, ToolSchema, ToolTruncateSpec
from .tool_errors import ToolBusinessError
from .tool_registry import ToolRegistry
from .truncation_manager import TruncationManager

__all__ = [
    "DupCallSpec",
    "ToolBusinessError",
    "ToolFunctionSchema",
    "ToolRegistry",
    "ToolSchema",
    "ToolTruncateSpec",
    "TruncationManager",
]
