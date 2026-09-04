---
name: fins
description: 分析一家公司的财报。用于回答涉及财报数据的问题（营收、利润、增速、分部拆分、风险因素、管理层讨论等），覆盖美股 SEC filings、A 股与港股定期报告。当用户提到某公司/股票代码并要求分析、总结、比较财务数据，或询问财报里的具体数字与原文时使用。
---

# 财报分析

这套能力分成两个阶段，**阶段职责不可混用**：

- **阶段一 · 数据就绪**：确定性批处理，用 Bash 跑 `fins` 命令完成，不由你逐步决策。
- **阶段二 · 分析**：用财报只读工具多轮探索已就绪的数据，由你按需决策。

## 命令入口

两个命令，分界就是"谁在决策"，不要混用：

| 命令 | 用途 | 决策者 |
|---|---|---|
| `fins` | 下载 / 上传 / 预处理 | 不经你决策的确定性批处理 |
| `fins-tool` | 财报只读工具 | 你，按每次返回决定下一步 |

工作区默认是 `~/fins-workspace`，两个命令一致，与当前工作目录无关，因此**不需要任何配置**；
要换工作区就设环境变量 `FINSKIT_WORKSPACE`，或单次调用加 `--base <WORKSPACE>`。下文命令均省略 `--base`。

已下载、已预处理的文档会留在工作区里跨会话复用：重复 `download` 按远端指纹跳过，重复 `process`
按处理器版本跳过，都是秒级返回。所以先跑一次 `list_documents` 确认有没有，比直接重下便宜得多。

只读工具的统一调用形式（参数是一个 JSON 对象）：

```bash
fins-tool <工具名> --json '{"参数名": "值"}'
```

工具结果是一行统一信封 JSON，打印到 stdout。**退出码为 0 只代表这次调用完成，不代表工具成功**：
成功与否一律看信封里有没有 `error` 字段。非零退出码只出现在命令行用法错误或工具集装配失败。

## 阶段一 · 数据就绪

先确认工作区里有没有该公司的数据：

```bash
fins-tool list_documents --json '{"ticker": "<TICKER>"}'
```

- 正常返回文档列表 → 直接进入阶段二。
- 返回 `error="not_found"` → 该公司尚未导入，按下面两步准备数据，然后重试 `list_documents`：

```bash
fins download --ticker <TICKER>
fins process  --ticker <TICKER>
```

要点：

- `download` 会按 ticker 自动路由市场：美股走 SEC EDGAR，A 股走巨潮，港股走披露易。
- 常用可选参数：`--forms 10K 10Q`（美股）/ `--forms FY H1 Q1`（A 股、港股）、`--start 2023 --end 2025`。
  不传 forms / 日期时使用各表单的默认回溯窗口。
- **`--start` / `--end` 过滤的是公告披露日期，不是财年**（三个市场一致）。年报通常在次年披露，
  所以要拿 FY2025 的年报，窗口必须覆盖 2026 年而不是 2025 年。按财年取数时把窗口往后放一年，
  或者干脆不传日期用默认窗口，再用 `list_documents` 返回的 `fiscal_year` 确认拿到了哪几年。
- 美股下载需要环境变量 `SEC_USER_AGENT`（SEC 要求真实联系信息，形如 `Your Name your@email.com`）。
- 这两条命令是幂等的：已下载、已处理的文档会被跳过。
- **不要用只读工具去拼下载逻辑**，也不要因为拿不到数据就改用联网搜索替代财报原文。

## 阶段二 · 分析工作流

### 调用路径

- 路径 A（按结构定位）：`list_documents` → `get_document_sections` → `read_section`
- 路径 B（按关键词定位）：`list_documents` → `search_document` → `read_section`
- 路径 C（取表格）：`list_documents` → `list_tables` / `get_document_sections` / `search_document` → `get_table`
- 路径 D（补上下文）：任意工具返回 `page_range` 时，用 `get_page_content` 查看同页其他内容

每一步都是一次 `fins-tool` 调用，把上一步返回里的 `document_id` / `ref` 原样带进下一步：

```bash
fins-tool search_document --json '{"document_id": "<DOC>", "query": "revenue by segment"}'
fins-tool read_section    --json '{"document_id": "<DOC>", "ref": "<REF>"}'
```

### 决策规则

- `ticker` 直接传最自然的股票代码写法即可；不要手工穷举变体，不要传公司名字。
- 必须先用 `list_documents` 拿到 `document_id`，不要凭印象构造。
- 优先用 `list_documents` 返回的 `recommended_documents`（已按文档类型与时间确定性排序）；
  只有推荐槽位不足时才回头看完整 `documents` 列表。
- 财务数据获取优先级，从高到低：
  1. `get_financial_statement`（标准财务报表，结构化程度最高）
  2. `query_xbrl_facts`（跨期时间序列，适合算趋势）
  3. `get_table`（正文表格）
  4. `read_section`（正文文字，最后手段）
- 调用财务报表工具前先检查文档的 `has_financial_data`。

### 硬约束

- 同一主题最多 3 次 `search_document`；达到上限后改为精读定位到的章节。
- 禁止猜测或自造 `document_id`、`ref`、`table_ref`。
- `ref` 与 `table_ref` 都是 **document-local**：只在产生它们的那个 `document_id` 内有效。
  一旦换了 `document_id`，先前拿到的所有 `ref` / `table_ref` 立即作废，禁止跨文档复用。
- 工具返回是扁平 JSON：有 `error` 字段即失败，读 `error` / `message` / `hint` 决定下一步；
  无 `error` 即成功。有 `hint` 时直接按 `hint` 行动，不要机械重试同一调用。
- 结果被截断时，返回里会带 `truncation.next_action="fetch_more"`；
  需要继续读就用同一条返回里的 `truncation.fetch_more_args` 调用 `fetch_more`，
  不要复用更早返回里的旧 cursor。`next_action` 缺失或为 null 时不要调用 `fetch_more`。
- 最小读取原则：先定位、再精读；信息足够回答问题时立即停止调用工具。

## 输出纪律

### 事实与分析

- 只有被证据直接支持的内容才写成确定性陈述；证据不足、缺失或冲突时不得编造，明确说明未获证实。
- 主观判断、归因、解读要让读者能与事实区分开。
- 前瞻性内容（指引、预期、目标）不得写成当前事实；引用公司披露时说明这是公司披露或管理层预期。

### 数字与会计

- 金额按披露原单位呈现并注明单位，不自行换算。
- 单位或口径未明确时，不得自行补单位、不得猜币种，也不要把它写进主结论或汇总表。
- **派生指标（同比增速、利润率、占比等）**：优先直接引用原文已披露指标；
  若需自行计算，必须确保分子、分母与计算关系都能由当前证据直接支持，并把用到的原始数字一并给出。
- 分部拆分同时给出金额与占比；口径变化要并列说明这是口径差异而非同口径可比结果。
- 事件日期只用工具结果里的绝对日期，不要复用原文里的"今天/当天"这类相对词。

### 证据与出处

回答末尾必须有"证据与出处"章节，每条证据单独一行、无序列表，只写来源与定位信息，不夹带结论。
统一格式为 `来源 | 类型/标识 | 日期 | 定位`：

- SEC filings：`SEC EDGAR | Form XX | Filed YYYY-MM-DD | Accession XXXXXXXXXX-XX-XXXXXX | 章节标题路径`
- SEC 标准财务报表：`SEC EDGAR | Form XX | Filed YYYY-MM-DD | Accession ... | Financial Statement:{statement_type} | Period:{period_label} | Rows:{row_labels}`
- SEC XBRL facts：`SEC EDGAR | Form XX | Filed YYYY-MM-DD | Accession ... | XBRL Facts | Concepts:{concepts} | Period:{period_label}`
- 港股 / A 股财报公告：`主体 | 报告类型 | 报告期，公告日期 | 章节标题路径`
- 字段客观缺失时保留到可定位的层级（如只到 Item/Heading），不得伪造不存在的章节标题；
  公告日期缺失时写"报告期，公告日期未披露"。

## 工具清单

只读工具，全部通过 `fins-tool <工具名> --json '{...}'` 调用：

| 工具 | 用途 |
|---|---|
| `list_documents` | 列出该公司已导入的文档，返回 `document_id` 与 `recommended_documents` |
| `get_document_sections` | 列出文档章节树，返回可定位的 `ref` |
| `read_section` | 按 `ref` 精读某一章节正文 |
| `search_document` | 在文档内做关键词检索，返回命中片段与 `ref` |
| `list_tables` | 列出文档内表格，返回 `table_ref` |
| `get_table` | 按 `table_ref` 读取表格数据 |
| `get_page_content` | 按页码读取同页内容 |
| `get_financial_statement` | 读取标准财务报表（income / balance_sheet / cash_flow / equity / comprehensive_income） |
| `query_xbrl_facts` | 按 concept 与期间查询 XBRL 事实，适合跨期比较 |
| `fetch_more` | 续读上一条被截断的结果 |

`fins-tool --list` 打印全部工具的完整 JSON Schema（参数名、类型、必填项）。参数拿不准时查它，不要猜。

数据摄取命令（Bash）：`fins download` / `fins process` / `fins upload_filing` / `fins upload_material`。
