# fins —— 财报领域实现

`fins/fins` 是证券财报的领域包：仓储、下载器、pipeline、处理器与工具服务。
它不关心谁来调用——`fins` 命令、`FinsToolkit`、MCP server、运维命令行都是它的消费方。

本文档写的是这个领域包**内部怎么组织、有哪些必须守住的边界**。对外怎么用见仓库根
`README.md`；模型侧的调用纪律见 仓库根 `SKILL.md`。

## 1. 两条执行路径

### 1.1 模型工具路径（经过 LLM）

```text
装配层（fins.cli / fins.toolkit / fins.mcp_server）
-> 只读工具：FinsToolService -> 窄仓储（company / source / processed）+ 处理器路由
-> 下载 job 工具：IngestionJobManager（进程内存）-> FinsIngestionService -> pipeline
```

与源仓库 dayu-agent 一致，模型侧只注册下载 job 工具，不注册预处理 job 工具：只读工具通过
实时 Processor 读取源文档（A 股 / 港股 PDF 在下载时已转为 Docling JSON），不依赖 `process`
产物。预处理 job 工具的实现保留在 `tools/ingestion_tools.py`，但不注册。

job 状态与源仓库一致，只在 `IngestionJobManager` 所在进程的内存里：MCP server / Python 宿主这类常驻
进程直接暴露 job 工具；每次调用都是新进程的 `fins` 命令改用 `fins.toolkit.FinsToolkit.download()`，
在单个进程内启动 job 并轮询到终态。

`FinsToolService`（`tools/service.py`）是财报文档读取能力的唯一入口，统一收敛窄仓储、
处理器路由与工具返回语义，从而保证在线工具调用与离线快照导出用同一套真源。

读取契约：

- `Processor.read_section()` 的稳定返回真源是 `SectionContent`；处理器支持父子章节导航时，
  只能通过可选 `children` 字段附加直接子章节摘要，且子项结构必须对齐 `SectionSummary`。
- 财务报表处理器的所有返回路径都必须满足完整 `FinancialStatementResult` 契约；早退分支也要
  显式给出稳定必填字段，并用 `reason` 标识失败原因，而不是回退成未注解字典。
- `FinsToolService` 的实例级缓存属性必须在 `__init__` 中一次性声明，不能靠 `hasattr` 在业务
  路径里懒创建。
- `tools/service.py` 只承担 `FinsToolService` 及其直接服务逻辑；搜索数据模型、搜索引擎与通用
  helper 的真源分别在 `search_models.py`、`search_engine.py`、`service_helpers.py`，调用方直接
  从对应模块导入，不要把 `service.py` 当兼容超级入口。
- SEC processor 的标题恢复只能建立在同源正文信号上：annual-report-style `20-F` 需要先保留真实
  page heading 再过滤 front matter；`10-K` 的 ToC 短路探针不能因窗口过小放过长导点目录行。

### 1.2 运维操作路径（不经过 LLM，不随 skill 暴露）

```text
utils/admin.py
-> DefaultFinsRuntime.validate_command() / execute()
-> pipeline（SecPipeline / CnPipeline）
```

覆盖 `download`、`upload_filing`、`upload_filings_from`、`upload_material`、`process`、
`process_filing`、`process_material`。

上传链路的实现边界：

- `upload_filing` 的 `document_id` 由财年/财期规则稳定生成，不跟文件内容绑定。
- `upload_material` 的 `document_id` 由 `form_type + material_name + fiscal_year? + fiscal_period?`
  稳定生成；material 场景下 `document_id` 与 `internal_document_id` 恒等，显式传入也只能与这套
  规则一致。
- 未显式传 `action` 时按 source meta 自动解析 `create/update`；删除必须显式传 `delete`。
  相同原始上传文件指纹会在 Docling convert 前直接 `skip`；`overwrite` 只重置当前 `document_id`，
  不做 ticker 级清空。

两条路径共享底层仓储与处理器，但不是同一个执行单元：模型侧的下载只经 job 工具，运维路径的
同步命令不包装成模型工具，也不要让模型用只读工具去拼下载逻辑。

## 2. 运行时接口

`service_runtime.py` 的 `FinsRuntimeProtocol` 对外暴露：

- `validate_command(command)` —— 同步受理校验，参数非法在执行前就报错
- `execute(command, cancel_checker=...)` —— 同步命令返回 `FinsResult`，流式命令返回事件流
- `get_tool_service()` —— 分析路径的只读工具服务
- `build_ingestion_service_factory()` / `get_ingestion_manager_key()` —— 长事务 job 装配
- `list_source_filings(ticker)` / `get_company_name(ticker)` / `get_company_meta_summary(ticker)`

跨层契约边界：

- `FinsCommand` / `FinsResult` / `FinsEvent` 只承担 envelope 角色，内部载荷必须是按命令与事件
  类型拆开的强类型 dataclass，不得退化回 `Dict[str, Any]` 公共 god-bag。
- `FinsEvent` 在 `type=RESULT` 分支必须复用与 `FinsResult` 相同的结果 dataclass 校验。
- `DownloadFilingResultItem.status` 的真源是 `DownloadFilingResultStatus` 枚举，消费侧不得再用
  裸字符串拼 `downloaded/skipped/failed` 分支。
- `FinsRuntime.execute()` 与流式桥接必须先按 `command.name` / 事件来源把联合类型显式收窄，再进入
  namespace builder、pipeline 调用与 progress/result builder。
- `ProcessCommandPayload.document_ids` 的过滤语义必须一路传到 `process_stream(...)`，允许去空、
  去重、稳定排序，但不能静默丢失。
- pipeline 对外事件的 `event_type` 必须使用各自的 `StrEnum` 真源（`DownloadEventType`、
  `ProcessEventType`、`UploadFilingEventType`、`UploadMaterialEventType`），内部 helper 可以先产出
  更窄的字面量事件，但必须在 pipeline 边界显式映射。

取消是协作式的：`cancel_checker` 沿 `CLI -> Runtime -> Pipeline` 透传，pipeline 在长事务阶段边界
主动停机，而不是等整个操作跑完。

## 3. 存储

所有财报文档存取必须且只能通过 `fins/storage` 下的仓储协议与实现完成，禁止绕开仓储
直接拼工作区路径。

```text
workspace_root/
├── portfolio/{ticker}/{filings,materials,processed}/
└── .dayu/            # 由 dayu.workspace_paths 统一定义
    ├── repo_batches/    # 批处理暂存
    ├── repo_backups/    # 回滚备份
    ├── batch_locks/     # ticker 级跨进程锁
    ├── download_locks/  # CN/HK PDF 下载闸门
    └── sec_cache/ sec_throttle/
```

窄仓储分工：company meta、source document、processed document、document blob、filing maintenance。
它们共享同一个底层 `FsStorageCore`（`_fs_repository_factory.build_fs_repository_set`），避免各建
各的批处理状态。

## 4. SEC 链路

`SecPipeline` 按职责拆成独立子模块，`sec_pipeline.py` 只保留类定义与版本常量：

- `sec_form_utils.py` — 表单解析、日期计算、`DEFAULT_FORMS_US` / `LOOKBACK_YEARS_BY_FORM` / `SUPPORTED_FORMS`
- `sec_filing_collection.py` — `FilingRecord`、submissions 解析、6-K 远端候选分类
- `sec_download_workflow.py` / `sec_download_filing_workflow.py` — 下载主流程与单 filing 编排
- `sec_download_persistence.py` / `sec_download_source_upsert.py` — 落盘、rejected artifact、source meta upsert
- `sec_download_state.py` — 拒绝注册表、HTTP 缓存、重建快照比较
- `sec_6k_rules.py` / `sec_6k_primary_document_repair.py` — 6-K 分类规则与主文件 reconcile
- `sec_fiscal_fields.py` — fiscal year / period 推断
- `sec_sc13_filtering.py` — SC13 方向过滤与去重
- `sec_company_meta.py` / `sec_safe_meta_access.py` — alias 规范化与安全 meta 读取
- `sec_process_workflow.py` / `sec_upload_workflow.py` / `sec_rebuild_workflow.py` — 处理、上传、重建

未显式传 `start_date` 时，`LOOKBACK_YEARS_BY_FORM` 是默认窗口真源：`10-K`/`20-F` 回溯 5 年，
`10-Q` 与季报型 `6-K` 回溯 2 年，`DEF 14A` 回溯 3 年，`8-K` 与 SC13 系列回溯 1 年。

### active / rejected 边界

- active filings 由 source 仓储维护，进入正常 `filings` 集合并参与 `process` 主链。
- rejected artifacts 由 filing maintenance 仓储维护，落到 `portfolio/{ticker}/filings/.rejections/`，
  保留原始文件 + `meta.json` 作为证据，不进入 manifest，也不进入 `process` 主链。当前只承载 policy
  reject，例如 6-K 预筛选 miss 与 SC 13D/G 方向不匹配。
- `_download_rejections.json` 只是轻量 skip index（"当前规则下可跳过重复下载"），不承担诊断样本保存。

### 6-K 的两段真源

`_classify_6k_text()` 决定"这份 filing 要不要留"；下载落盘后再用当前 `BsSixKFormProcessor` 评估同
filing 的全部 HTML 候选，把最能稳定提取核心报表的文件写回 `primary_document`，决定"留下后谁是最终
primary"。远端候选集合不只看 `primary_document + EX-99.x`，`index-headers` 中 `TYPE=6-K` 的 HTML
cover 也要下载并参与重排，并继续从 cover 补链同归档目录下的相对 HTML 附件。

## 5. CN / HK 链路

- `downloaders/cninfo_downloader.py` / `downloaders/hkexnews_downloader.py` — 只做 discovery 与 PDF
  下载，不写工作区、不依赖 pipeline / storage / Docling；都实现 `CnReportDiscoveryClientProtocol`，
  并支持注入 `httpx.Client` 以便测试。
- `pipelines/cn_download_workflow.py` — ticker 级 form/window 解析、company meta 写入、overwrite 清理、
  候选调度与 summary 聚合。
- `pipelines/cn_download_filing_workflow.py` — 单 filing 的 fast skip、PDF SHA skip、中断恢复、
  Docling 转换与 commit 阶段机。
- `pipelines/cn_download_pdf_gate.py` — 只定义窄 gate 协议与空实现；真实并发闸门由装配层注入
  （本包默认注入 `dayu.services.fins_download_lane_gate.FileLockCnDownloadPdfGate`）。
- `pipelines/cn_download_rebuild.py` — `download --rebuild` 的本地重建，只消费已完成的 PDF + Docling JSON。
- `pipelines/cn_download_source_upsert.py` — 完成态判定：必须同时满足 PDF 落盘、`_docling.json` 落盘、
  `ingest_complete=True`、`primary_document` 指向 `_docling.json`。

写入顺序固定：先经 source 仓储创建/更新 meta → 经 blob 仓储写 PDF / Docling JSON → 再经 source 仓储
提交 `file_entries`、`primary_document` 与完成态 meta。不得绕开 source 仓储直接刷 manifest。

`company_id` 用 `ticker_to_company_id()` 生成的稳定主体 ID，`CNINFO:{orgId}` / `HKEX:{stockId}` 写入
`provider_company_id` 作为审计字段。

discovery 只保留中文/繁中财报：摘要、英文版、港股公告、"关于财报正本的公告/提示性公告/自愿性披露公告"
这类非正本材料会在 downloader 层排除，避免披露更晚的公告覆盖年报正本。CNINFO 没有稳定的独立 Q2/Q4
分类，直接请求时返回空候选并记 skipped，不会用 H1/FY 冒充。未显式传 `start_date` 时，年报保留最近 5 个
fiscal_year，半年报/季报保留 end 年与上一 fiscal_year。

## 6. fiscal 字段的硬边界

source / download / rebuild / list 四条链路都不得仅凭 `report_date` 或 `filing_date` 编造 fiscal 事实：

- `6-K` 与 `6-K/A` 在没有同源 fiscal 证据时不得猜 `fiscal_year` / `fiscal_period`。
- `10-Q` 不得在 `list_documents()` 阶段仅凭 `report_date` 推断季度。
- 只保留表单内生、不依赖日期猜测的低风险回退，例如 `10-K` / `20-F -> FY`。
- `download --rebuild` 走同一套真源，并会清理历史遗留在 source meta / manifest 中的猜测值。
