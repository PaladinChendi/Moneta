"""工具定义原语。

`tool` 装饰器是所有领域工具的统一声明方式：它构建 JSON Schema 与运行时元数据
（截断规格、去重规格、展示名等），并挂到函数对象上，由 `ToolRegistry.register`
读取后完成注册。
"""

from .base import tool
from .error_contract import ErrorCode

__all__ = [
    "ErrorCode",
    "tool",
]
