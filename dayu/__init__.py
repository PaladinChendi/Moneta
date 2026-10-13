"""dayu 顶层包（fins-skill 子集）。

本目录按源仓库 dayu-agent 的路径原样保留"给模型的财报工具集"所需的模块，便于与上游
逐文件 diff 与迁移：

- ``dayu.fins``：财报领域能力（仓储、下载器、pipeline、处理器、工具服务）。
- ``dayu.engine``：工具注册与执行框架、文档处理器基座。
- ``dayu.contracts``：跨层稳定契约。
- ``dayu.services.fins_download_lane_gate``：CN/HK PDF 下载段的跨进程并发闸门。
- ``dayu.log`` / ``dayu.file_lock`` / ``dayu.workspace_paths`` / ``dayu.docling_runtime``：运行时基础设施。

skill 独有的适配层（`fins` 命令、`FinsToolkit`、MCP server、job worker）在顶层 ``fins`` 包，
源仓库没有对应文件。
"""
