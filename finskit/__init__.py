"""finskit —— 可复用的财报分析工具包。

本包把"读财报"这件事拆成两条互不混淆的路径，任何 agent 都可以直接复用：

1. 数据摄取（确定性，不经 LLM）：`finskit.cli`
   从 SEC / 巨潮 / 披露易下载 filings 并做本地预处理，把结果落到一个工作区目录。
   这条路径是批处理，不需要模型逐步决策。

2. 财报分析（LLM in the loop）：`finskit.toolkit.FinsToolkit`
   在已就绪的工作区上装配一组只读工具（文档列举、章节导航、全文检索、表格读取、
   标准财务报表、XBRL 事实查询），交给模型按需多轮调用。

对外入口：

```python
from finskit.toolkit import FinsToolkit     # 通用 Python API
from finskit.limits import FinsToolLimits   # 工具返回上限配置
```

- `finskit.mcp_server`：把同一套工具通过 MCP 暴露给任意 MCP 客户端。
- `finskit.cli`：数据摄取命令行（控制台入口 `fins`）。

本模块本身保持轻量，不导入领域实现——只 import 需要的子模块，避免为了读一个配置常量
就加载 Docling、edgartools 这类重依赖。
"""

__version__ = "0.1.0"

__all__ = ["__version__"]
