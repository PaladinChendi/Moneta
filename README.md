# fins-skill

可复用的财报分析工具包。把"读财报"这件事拆成两条互不混淆的路径，任何 agent 都能直接接入：

| 路径 | 是否经过 LLM | 入口 |
|---|---|---|
| 数据摄取：下载 / 上传 / 预处理 | 否，确定性批处理 | `fins` CLI |
| 财报分析：文档导航、检索、财务报表、XBRL | 是，模型按需多轮调用 | `fins-tool` CLI / `FinsToolkit` / MCP server |

这条边界是设计的一部分：下载是批处理，不该由模型逐步决策；分析需要语义判断，才交给模型。
把两者混在一起（例如让模型用只读工具去拼下载逻辑）会同时损失确定性和可追溯性。

支持市场：美股（SEC EDGAR）、A 股（巨潮资讯）、港股（披露易）。

## 安装

```bash
pip install -e .            # 核心
pip install -e '.[mcp]'     # 需要 MCP server 时
pip install -e '.[test]'    # 跑测试
```

美股下载需要设置 SEC 要求的真实联系信息：

```bash
export SEC_USER_AGENT="Your Name your@email.com"
export FMP_API_KEY="..."    # 可选，用于跨市场 ticker alias 推断
```

工作区默认是 `~/fins-workspace`，`fins` / `fins-tool` / `fins-mcp` 三个入口一致。默认值不依赖当前
工作目录，因此同一台机器上的所有会话、所有 agent 天然落在同一个工作区，已下载与已预处理的结果
直接复用，无需任何配置。优先级：`--base` > `FINSKIT_WORKSPACE` > `~/fins-workspace`。

```bash
export FINSKIT_WORKSPACE="/data/fins"   # 仅在需要换工作区时设置
```

## 快速开始

```bash
# 1. 准备数据（确定性，不经 LLM）；不传 --base 即用 ~/fins-workspace
fins download --ticker AAPL
fins process  --ticker AAPL

# 2. 分析（模型多轮调用；下面三条通道是同一套工具）
fins-tool --list                                          # 全部工具的 JSON Schema
fins-tool list_documents --json '{"ticker": "AAPL"}'      # 2a. 命令行
claude mcp add fins -- fins-mcp                          # 2b. MCP server
```

```python
# 2c. 或者在任意 agent 框架里直接用 Python API
from pathlib import Path
from finskit.runtime.workspace_paths import resolve_default_workspace
from finskit.toolkit import FinsToolkit

toolkit = FinsToolkit(Path(resolve_default_workspace()))  # 与 CLI 同一工作区
tools = toolkit.get_schemas()                      # OpenAI function calling 格式，可直接投喂模型
envelope = toolkit.execute("list_documents", {"ticker": "AAPL"})
```

## 工作区布局

```text
~/fins-workspace/
├── portfolio/{ticker}/
│   ├── filings/      # 下载或上传的原始财报
│   ├── materials/    # 补充材料
│   └── processed/    # 预处理产物（工具读取的就是这里）
└── .finskit/         # 内部状态，可安全删除后重建
```

## 只读工具

| 工具 | 用途 |
|---|---|
| `list_documents` | 列出已导入文档，返回 `document_id` 与确定性排序的 `recommended_documents` |
| `get_document_sections` | 章节树，返回可定位的 `ref` |
| `read_section` | 按 `ref` 精读章节正文 |
| `search_document` | 文档内关键词检索（BM25F 排序） |
| `list_tables` / `get_table` | 列出与读取文档内表格 |
| `get_page_content` | 按页码读取同页内容 |
| `get_financial_statement` | 标准财务报表（income / balance_sheet / cash_flow / equity / comprehensive_income） |
| `query_xbrl_facts` | 按 concept 与期间查询 XBRL 事实，适合算跨期趋势 |
| `fetch_more` | 续读被截断的结果（框架自动挂载） |

工具返回统一信封：成功为 `{"ok": true, "value": ..., "truncation": ...}`，失败为
`{"ok": false, "error": "<code>", "message": ..., "hint": ...}`。参数校验、路径白名单、
结果截断与续读全部由 `finskit.tooling.ToolRegistry` 统一处理，`fins-tool`、MCP 与 Python API 行为一致。

`fins-tool` 与 `fins` 刻意分成两个可执行文件，分界是"谁在决策"：`fins --help` 里看不到只读工具，
`fins-tool --help` 里也看不到摄取命令，两类语义不会互相渗透。`fins-tool` 的退出码只表示调用
是否完成——工具本身的失败（含超时、找不到文档）通过 stdout 上的错误信封表达，进程仍退出 0。

限制项可用环境变量覆盖，例如 `FINSKIT_SEARCH_DOCUMENT_MAX_ITEMS=30`。

## 摄取命令

```bash
fins download --ticker AAPL --forms 10K 10Q --start 2023 --end 2025
fins download --ticker 600519 --forms FY H1 Q1        # A 股
fins download --ticker 0700 --forms FY H1             # 港股
fins download --ticker AAPL --rebuild                 # 仅用本地文件重建 meta/manifest
fins process  --ticker AAPL --overwrite
fins upload_filing --ticker 0300 --files a.pdf --fiscal-year 2025 --fiscal-period FY
fins upload_material --ticker AAPL --forms MATERIAL_OTHER --material-name deck --files deck.pdf
```

命令幂等：已下载、已处理的文档会被跳过。`Ctrl-C` 是协作式取消——在当前阶段边界停止，
不会撕裂已落盘的结果。

## 作为 Claude Code skill 使用

仓库根目录本身就是一个 skill 目录：`SKILL.md` 承载模型侧的调用纪律（两阶段工作流、工具
优先级、证据与引用格式），工具则由 `fins-tool` 提供，不需要额外配置 MCP。

```bash
git clone <repo> ~/.claude/skills/fins       # 或把已有仓库软链过去
python3 -m pip install -e ~/.claude/skills/fins
export SEC_USER_AGENT="Your Name your@email.com"   # 仅美股下载需要
```

重启 Claude Code 后 skill 即可用。`examples/mcp.json` 是给 MCP 客户端的接入示例，
与 skill 路径互不依赖：SKILL.md 只写 `fins-tool` 一条路径，避免给模型两条等价通道。

## 包结构

```text
finskit/
├── cli.py            数据摄取命令行（直接调 runtime，无宿主依赖）
├── toolkit.py        只读工具装配入口，对外通用 Python API
├── tool_cli.py       只读工具命令行（fins-tool，只做转换，不定义工具）
├── mcp_server.py     MCP 协议适配（只做转换，不定义工具）
├── tool_exec.py      两个适配入口共用的执行语义（最小接口、超时信封）
├── gate.py           CN/HK PDF 下载的跨进程并发闸门（文件锁实现）
├── limits.py         工具返回上限配置
├── exec_context.py   单次工具调用的执行上下文
├── fins/             财报领域实现：仓储、下载器、pipeline、处理器、工具服务
├── processors/       文档处理器基座（Docling / Markdown / HTML）
├── tooling/          工具注册与执行框架（schema、校验、截断、fetch_more）
├── contracts/        取消令牌、环境变量名、直接操作命令与结果模型
└── runtime/          日志、文件锁、工作区路径、Docling 运行时

utils/                开发期批量脚本（不随包分发）
```

## 测试

```bash
pytest tests -q        # 全程离线：tmp_path 工作区 + httpx MockTransport
pyright
```

## 文档质量评分（开发用）

改动处理器后，用可喂性评分量化回归，别靠肉眼看快照。评分只读 `process --ci` 导出的
`tool_snapshot_*`，不重跑处理，也不联网。

```bash
# 1. 先带 --ci 处理，导出快照
fins process --ticker AAPL --ci --overwrite

# 2a. SEC 路线（110 分制，按 form 选 profile）
python -m finskit.fins.score_sec_ci --form 10-K --tickers AAPL,AMZN

# 2b. CN/HK Docling 路线（独立评分规则，不复用 SEC Item 覆盖率）
python -m finskit.fins.score_docling_ci --tickers 0700.HK,BABA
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
`finskit.fins.pipelines.cn_download_pdf_gate.CnDownloadPdfGateProtocol` 并注入。

## 来源

本包的财报领域实现与文档处理器提取自 dayu-agent（源 commit `2115c86`），
已完全去除对原项目的依赖，可独立安装运行。
