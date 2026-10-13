"""fins —— 财报分析 skill 的适配层。

源仓库 dayu-agent 给模型的财报工具集按原路径保留在 ``dayu`` 包；本包只放 skill 独有、
源仓库没有对应文件的适配模块：

- `fins.cli`：`fins` 命令，每个工具一个子命令，Claude Code skill 通过它调用。
- `fins.toolkit.FinsToolkit`：通用 Python API，可直接投喂任意 LLM 调用框架。
- `fins.mcp_server`：`fins-mcp`，把同一套工具通过 MCP 暴露。
- `fins.tool_exec`：命令行与 MCP 共用的执行语义（超时信封）。

人工运维与开发期 CI 用的摄取命令行在仓库内的 `utils/admin.py`，不暴露给模型。
"""

__version__ = "0.1.0"

__all__ = ["__version__"]
