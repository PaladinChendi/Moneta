# Moneta
可复用的财报分析工具包，作为 Claude Code skill 即插即用，也能接入任意 agent 框架。
它把源仓库 dayu-agent 给模型的财报工具集原样剥离出来，不需要配置 LLM、不依赖 dayu 宿主：

| 工具集 | 工具 | 说明 |
|---|---|---|
| 财报只读工具 | `list_documents` / `get_document_sections` / `read_section` / `search_document` / `list_tables` / `get_table` / `get_page_content` / `get_financial_statement` / `query_xbrl_facts` | 文档导航、检索、表格、标准财务报表、XBRL |
| 财报下载 job | `start_financial_filing_download_job` / `get_financial_filing_download_job_status` / `cancel_financial_filing_download_job` | 后台下载，轮询与取消；仅 MCP / Python API |
| 同步下载 | `download` | 命令行专用：在单个进程内跑完下载 job，返回终态 |
| 续读 | `fetch_more` | 续读被截断的结果 |

三条通道是同一套工具定义：`bin/fins` 命令（skill 用）、Python API（`FinsToolkit`）、MCP server（`bin/fins-mcp`，stdio）。
job 状态与源仓库一样只在进程内存里，因此 job 工具只在常驻进程（MCP server、Python 宿主）中暴露；
每次调用都是新进程的 `fins` 命令改用同步的 `download`，异步执行交给宿主（如 Claude Code 的后台 Bash）。

支持市场：美股（SEC EDGAR）、A 股（巨潮资讯）、港股（披露易）。

## 安装

项目自包含：依赖装在项目内的 `.venv`，入口是 `bin/` 下的两个脚本，不需要改 PATH，也不在项目外创建任何东西。

```bash
scripts/setup.sh           # 建 .venv 并可编辑安装（首次需下载 docling / torch，耗时较长）
scripts/setup.sh --dev     # 另装测试与静态检查工具
```

| 入口 | 用途 |
|---|---|
| `bin/fins` | 命令行通道，skill（模型经 Bash）调用 |
| `bin/fins-mcp` | MCP server（stdio），MCP 宿主配置里写它的绝对路径 |

两个入口启动时会检查 `.venv`：缺失、或 `pyproject.toml` 在上次 setup 之后改过，就先自动执行
`scripts/setup.sh`（输出走 stderr）。因此不先手动 setup 也能用，但首次安装耗时可能超过宿主启动 MCP
server 的超时，建议先手动运行一次。可编辑安装直接读项目源码，改 `.py` 不需要重装；已在运行的
MCP server 要在宿主里重启才会加载新代码。

美股下载建议设置 SEC 要求的真实联系信息（未设置时使用内置默认值并记录警告）：

```bash
export SEC_USER_AGENT="Your Name your@email.com"
export FMP_API_KEY="..."    # 可选，用于跨市场 ticker alias 推断
```

工作区默认是 `~/moneta-workspace`，`fins` / `fins-mcp` / `FinsToolkit` 一致。默认值不依赖当前
工作目录，因此同一台机器上的所有会话、所有 agent 天然落在同一个工作区，已下载的结果
直接复用，无需任何配置。优先级：`--base` > `MONETA_WORKSPACE` > `~/moneta-workspace`。

```bash
export MONETA_WORKSPACE="/data/moneta"   # 仅在需要换工作区时设置
```

## 快速开始

```bash
# 不传 --base 即用 ~/moneta-workspace
bin/fins schema                                                      # 全部工具的 JSON Schema
bin/fins download --json '{"ticker": "AAPL"}'                        # 同步下载，结束后输出终态信封
bin/fins list_documents --json '{"ticker": "AAPL"}'

claude mcp add fins -- "$(pwd)/bin/fins-mcp"                         # 或者走 MCP server（写绝对路径）
```

```python
# 或者在任意 agent 框架里直接用 Python API（用 .venv/bin/python 运行）
from pathlib import Path
from dayu.workspace_paths import resolve_default_workspace
from fins.toolkit import FinsToolkit

toolkit = FinsToolkit(Path(resolve_default_workspace()))  # 与 CLI 同一工作区
tools = toolkit.get_schemas()                      # OpenAI function calling 格式，可直接投喂模型
envelope = toolkit.execute("list_documents", {"ticker": "AAPL"})
```

## 工作区布局

```text
~/moneta-workspace/
├── portfolio/{ticker}/
│   ├── filings/      # 下载或上传的原始财报（只读工具实时读取这里）
│   ├── materials/    # 补充材料
│   └── processed/    # 预处理产物（能力标志与 CI 快照）
└── .dayu/            # SEC 缓存、限流、下载闸门与仓储事务等内部状态，可安全删除后重建
```

## 工具

| 工具 | 用途 |
|---|---|
| `list_documents` | 列出已下载文档，返回 `document_id` 与确定性排序的 `recommended_documents` |
| `get_document_sections` | 章节树，返回可定位的 `ref` |
| `read_section` | 按 `ref` 精读章节正文 |
| `search_document` | 文档内关键词检索（BM25F 排序） |
| `list_tables` / `get_table` | 列出与读取文档内表格 |
| `get_page_content` | 按页码读取同页内容 |
| `get_financial_statement` | 标准财务报表（income / balance_sheet / cash_flow / equity / comprehensive_income） |
| `query_xbrl_facts` | 按 concept 与期间查询 XBRL 事实，适合算跨期趋势 |
| `start_financial_filing_download_job` | 启动单个 ticker 的财报下载后台任务，同一请求复用进行中的 job（MCP / Python API） |
| `get_financial_filing_download_job_status` | 查询任务状态、进度、最近问题与 `next_step` 建议（MCP / Python API） |
| `cancel_financial_filing_download_job` | 协作式取消任务（MCP / Python API） |
| `download` | 同步下载，参数同启动工具，返回终态状态信封（仅命令行） |
| `fetch_more` | 续读被截断的结果（框架自动挂载） |

工具返回统一信封：成功为 `{"ok": true, "value": ..., "truncation": ...}`，失败为
`{"ok": false, "error": "<code>", "message": ..., "hint": ...}`。参数校验、路径白名单、
结果截断与续读全部由 `dayu.engine.ToolRegistry` 统一处理，`fins` 命令行、MCP 与 Python API 行为一致。

命令行调用形式为 `bin/fins <工具名> --json '{...}'`，`bin/fins schema [工具名]` 查看参数定义。退出码
只表示调用是否完成——工具本身的失败（含超时、找不到文档）通过 stdout 上的错误信封表达，进程仍退出 0；
退出码 2 表示用法错误，1 表示工具集装配失败。日志一律写 stderr，stdout 只承载信封。

下载 job 直接使用源仓库的 `IngestionJobManager`（同请求复用 active job、同类型 job 串行、终态保留
60 分钟），状态只在进程内存里。`fins download` 在当前进程内启动 job 并轮询到终态后输出状态信封，
`next_step` 的重试建议指向 `download`；收到 SIGINT / SIGTERM 时协作式取消 job，并在其进入终态后输出信封。
与源仓库一致，模型侧不注册预处理 job：只读工具实时读取源文档，A 股 / 港股 PDF 在下载时已转为 Docling JSON。

限制项可用环境变量覆盖，例如 `FINS_SEARCH_DOCUMENT_MAX_ITEMS=30`。

## 运维命令行（不暴露给模型）

源仓库面向人的直接操作命令保留在 `utils/admin.py`，不随包分发、不注册命令，也不写进 SKILL.md。
用项目 venv 的解释器运行：

```bash
.venv/bin/python utils/admin.py download --ticker AAPL --forms 10K 10Q --start 2023 --end 2025
.venv/bin/python utils/admin.py download --ticker AAPL --rebuild      # 仅用本地文件重建 meta/manifest
.venv/bin/python utils/admin.py process  --ticker AAPL --overwrite
.venv/bin/python utils/admin.py upload_filing --ticker 0300 --files a.pdf --fiscal-year 2025 --fiscal-period FY
.venv/bin/python utils/admin.py upload_material --ticker AAPL --forms MATERIAL_OTHER --material-name deck --files deck.pdf
```

命令幂等：已下载、已处理的文档会被跳过。`Ctrl-C` 是协作式取消——在当前阶段边界停止，
不会撕裂已落盘的结果。

## 作为 Claude Code skill 使用

仓库根目录本身就是一个 skill 目录：`SKILL.md` 承载源仓库给模型的提示词（工具使用规则、财报与
下载工具指引、事实与引用规则），工具则由 skill 目录下的 `bin/fins` 提供，不需要额外配置 MCP 或 LLM。

```bash
git clone <repo> ~/.claude/skills/fins       # 或把已有仓库软链过去
~/.claude/skills/fins/scripts/setup.sh       # 预装依赖（不装也行，首次调用 bin/fins 时自动安装）
export SEC_USER_AGENT="Your Name your@email.com"   # 仅美股下载需要
```

重启 Claude Code 后 skill 即可用。SKILL.md 让模型用 skill 目录下 `bin/fins` 的完整路径调用，不依赖 PATH。
`examples/mcp.json` 是给 MCP 客户端的接入示例（`command` 换成本机 `bin/fins-mcp` 的绝对路径），
与 skill 路径互不依赖：SKILL.md 只写 `bin/fins` 一条路径，避免给模型两条等价通道。

## 包结构

`dayu/` 下每个文件都与源仓库 dayu-agent **同路径**（只保留给模型的财报工具集所需的子集），
可直接逐文件 diff 与迁移；skill 独有、源仓库没有对应文件的适配模块放在 `fins/`。

```text
dayu/                         ← 与 dayu-agent 的 dayu/ 同路径
├── fins/                     财报领域：tools/ ingestion/ downloaders/ pipelines/ processors/ storage/ ...
├── engine/                   工具注册与执行框架（tool_registry.py ...）、tools/、processors/ 处理器基座
├── contracts/                cancellation / env_keys / fins / protocols / tool_configs
├── services/                 fins_download_lane_gate.py（CN/HK PDF 下载段的跨进程并发闸门）
├── log.py  file_lock.py  workspace_paths.py  docling_runtime.py

fins/                         ← skill 独有的适配层
├── cli.py                    fins 命令：每个工具一个子命令 + 同步 download（只做转换，不定义工具）
├── toolkit.py                工具装配（只读工具 + 下载 job 工具）与同步下载，对外通用 Python API
├── mcp_server.py             fins-mcp：MCP 协议适配（stdio）
└── tool_exec.py              命令行与 MCP 共用的执行语义（超时信封）

bin/                          ← 自包含入口（.venv 缺失或过期时自动 setup）
├── fins                      skill 命令行通道
└── fins-mcp                  MCP server

scripts/setup.sh              建 / 同步项目内 .venv（可编辑安装）

utils/
├── admin.py                  运维摄取命令行（下载 / 上传 / 预处理 / CI 快照，不暴露给模型）
└── llm_ci_*.py               开发期批量 CI 评分脚本
```

与源仓库内容有差异的文件（其余逐字节一致），同步上游时需要人工合并：

| 文件 | 差异原因 |
|---|---|
| `dayu/fins/tools/service.py`、`domain/tool_models.py` | A 股 / 港股引用来源类型与中文文档检索提示修复；`not_found` 提示改为引导下载（无公司 / 网页来源工具） |
| `dayu/fins/processors/sec_xbrl_query.py` | 兼容 edgartools 新版期末列名 `2025-09-27 (FY)`（否则标准财务报表 periods / values 为空） |
| `dayu/engine/processors/docling_processor.py`、`base.py` | 合并单元格表头去重（`uniquify_table_columns`）后仍输出结构化行；`TYPE_CHECKING` 下的 `NodeItem` / `TableItem` 改从 docling-core 的定义模块导入（新版不再从 `document` 导出） |
| `dayu/fins/cli_support.py` | 运维入口改为 `utils/admin.py` |
| `dayu/fins/downloaders/sec_downloader.py` | 未配置 User-Agent 的提示文案（无 `dayu-cli init`） |
| `dayu/workspace_paths.py`、`contracts/env_keys.py` | 默认工作区 `~/moneta-workspace`、`MONETA_WORKSPACE`、下载闸门目录 |
| `dayu/log.py` | 新增 `route_all_logs_to_stderr`（stdout 只承载信封 / MCP 帧） |
| `dayu/docling_runtime.py` | AMD GPU（ROCm）/ XPU 设备链，设备环境变量改为 `FINS_DOCLING_DEVICE` |
| `dayu/contracts/protocols.py`、`tool_configs.py` | 只保留 `ToolExecutionContext` / `FinsToolLimits`，新增环境变量构建限额 |
| `dayu/services/fins_download_lane_gate.py` | 文件锁实现的跨进程闸门（源仓库为 Host 内 governor） |
| 各包 `__init__.py` | 源仓库的导出依赖未迁移的模块，这里只导出已保留部分 |

## 测试

```bash
scripts/setup.sh --dev
.venv/bin/python -m pytest tests -q                 # 全程离线：tmp_path 工作区 + httpx MockTransport
.venv/bin/pyright --pythonpath .venv/bin/python
```

## 文档质量评分（开发用）

改动处理器后，用可喂性评分量化回归，别靠肉眼看快照。评分只读 `process --ci` 导出的
`tool_snapshot_*`，不重跑处理，也不联网。

```bash
# 1. 先带 --ci 处理，导出快照
.venv/bin/python utils/admin.py process --ticker AAPL --ci --overwrite

# 2a. SEC 路线（110 分制，按 form 选 profile）
.venv/bin/python -m dayu.fins.score_sec_ci --form 10-K --tickers AAPL,AMZN

# 2b. CN/HK Docling 路线（独立评分规则，不复用 SEC Item 覆盖率）
.venv/bin/python -m dayu.fins.score_docling_ci --tickers 0700.HK,BABA
```

退出码 0 表示批次达标，1 表示未达标，可直接接进 CI。`--output-json` / `--output-md`
指定报告落盘路径。

`utils/` 下是覆盖整个工作区的批量驱动，跑法固定、结果按 `--tag` 归档：

| 脚本 | 用途 |
|---|---|
| `utils/llm_ci_process.py` | 并行跑 `process --ci --overwrite`，按 ticker 分批并汇总失败文档 |
| `utils/llm_ci_score.py` | 逐 form 调 `score_sec_ci`，输出 form 级与全局 summary，外加"未纳入评分"的缺口诊断 |
| `utils/llm_docling_ci_score.py` | CN/HK Docling 路线的批量 score runner |

评分口径与调优方法记在 `docs/llm_consumability.md`（SEC）与 `docs/cn_hk_docling_ci.md`（CN/HK）。

## 与并发限流有关的说明

CN/HK 的 PDF 下载段有并发闸门（默认每个来源 2 个并发），基于工作区内的文件锁实现，
在同一台机器的多个进程间有效。跨机器部署需要自行实现
`dayu.fins.pipelines.cn_download_pdf_gate.CnDownloadPdfGateProtocol` 并注入。

## 来源

本包的财报领域实现与文档处理器提取自 dayu-agent（源 commit `2115c86`），
已完全去除对原项目的依赖，可独立安装运行。
