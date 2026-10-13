"""人工运维用的数据摄取命令行（不随 skill 暴露给模型，不随包分发）。

模型侧的渠道与源仓库 dayu-agent 一致，只有 `fins` 命令里的财报工具（含下载 job 工具）。
本脚本保留源仓库面向人的直接操作命令，供运维与开发期 CI 使用：下载、上传、预处理、
重建 meta，以及 `process --ci` 导出评分快照。与 `utils/` 下其它脚本一样直接按路径运行：

```bash
python utils/admin.py download --ticker AAPL
python utils/admin.py process  --ticker AAPL --ci
python utils/admin.py upload_filing --ticker 0300 --files a.pdf --fiscal-year 2025 --fiscal-period FY
```
"""

from __future__ import annotations

import argparse
import asyncio
import signal
import sys
from pathlib import Path
from types import FrameType
from typing import AsyncIterator, Sequence, cast

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from dayu.contracts.fins import (
    DownloadCommandPayload,
    DownloadProgressPayload,
    DownloadResultData,
    FinsCommand,
    FinsCommandName,
    FinsCommandPayload,
    FinsEvent,
    FinsEventType,
    FinsProgressPayload,
    FinsResult,
    FinsResultData,
    ProcessCommandPayload,
    ProcessFilingCommandPayload,
    ProcessMaterialCommandPayload,
    ProcessResultData,
    ProcessSingleResultData,
    UploadFilingCommandPayload,
    UploadFilingResultData,
    UploadFilingsFromCommandPayload,
    UploadFilingsFromResultData,
    UploadMaterialCommandPayload,
    UploadMaterialResultData,
)
from dayu.fins.cli_formatters import format_cli_result
from dayu.fins.cli_support import (
    _coerce_document_ids_input as coerce_document_ids_input,
    _prepare_cli_args as prepare_cli_args,
)
from dayu.fins.service_runtime import DefaultFinsRuntime
from dayu.services.fins_download_lane_gate import FileLockCnDownloadPdfGate
from dayu.log import Log, set_level_from_flags
from dayu.workspace_paths import DEFAULT_WORKSPACE_DIR, resolve_default_workspace

MODULE = "FINS.ADMIN_CLI"

_STREAMING_COMMANDS = frozenset(
    {
        FinsCommandName.DOWNLOAD,
        FinsCommandName.PROCESS,
        FinsCommandName.UPLOAD_FILING,
        FinsCommandName.UPLOAD_MATERIAL,
    }
)
_DOWNLOAD_SUCCESS_STATUSES: frozenset[str] = frozenset({"ok", "downloaded", "skipped", "cancelled"})
_UPLOAD_SUCCESS_STATUSES: frozenset[str] = frozenset({"ok", "uploaded", "deleted", "skipped"})
_PROCESS_SUCCESS_STATUSES: frozenset[str] = frozenset({"ok", "cancelled"})
_PROCESS_SINGLE_SUCCESS_STATUSES: frozenset[str] = frozenset({"processed", "skipped"})
_FAILURE_STATUS = "failed"


class _CancellationFlag:
    """进程级取消标志。

    CLI 把 SIGINT / SIGTERM 翻译成协作式取消：pipeline 在阶段边界检查该标志后
    主动停机，从而保证已完成阶段的落盘结果保持一致，而不是被硬中断撕裂。
    """

    def __init__(self) -> None:
        """初始化未取消状态。

        Returns:
            无。

        Raises:
            无。
        """

        self._cancelled = False

    def cancel(self) -> None:
        """标记为已取消。

        Returns:
            无。

        Raises:
            无。
        """

        self._cancelled = True

    def is_cancelled(self) -> bool:
        """返回当前是否已取消。

        Returns:
            已收到取消信号时返回 True。

        Raises:
            无。
        """

        return self._cancelled


def _add_common_args(parser: argparse.ArgumentParser) -> None:
    """追加所有子命令共用的参数。

    Args:
        parser: 子命令解析器。

    Returns:
        无。

    Raises:
        无。
    """

    parser.add_argument(
        "--base",
        default=resolve_default_workspace(),
        help=f"工作区根目录；默认取环境变量 MONETA_WORKSPACE，未设置时为 {DEFAULT_WORKSPACE_DIR}",
    )
    parser.add_argument("--verbose", action="store_true", help="输出详细日志")
    parser.add_argument("--debug", action="store_true", help="输出调试日志")
    parser.add_argument("--info", action="store_true", help="输出信息级日志")
    parser.add_argument("--quiet", action="store_true", help="只输出错误日志")
    parser.add_argument("--log-level", dest="log_level", default=None, help="显式日志级别")


def _add_ticker_arg(parser: argparse.ArgumentParser, *, help_text: str) -> None:
    """追加 ticker 参数。

    Args:
        parser: 子命令解析器。
        help_text: 帮助文案。

    Returns:
        无。

    Raises:
        无。
    """

    parser.add_argument("--ticker", required=True, help=help_text)


def _add_company_meta_args(parser: argparse.ArgumentParser) -> None:
    """追加公司元数据相关参数。

    Args:
        parser: 子命令解析器。

    Returns:
        无。

    Raises:
        无。
    """

    parser.add_argument("--company-id", dest="company_id", default=None, help="可选公司 ID")
    parser.add_argument("--company-name", dest="company_name", default=None, help="公司名称")
    parser.add_argument("--infer", action="store_true", help="使用 FMP 推断跨市场 ticker alias 与公司名")


def _add_date_args(parser: argparse.ArgumentParser) -> None:
    """追加披露日期与报告日期参数。

    Args:
        parser: 子命令解析器。

    Returns:
        无。

    Raises:
        无。
    """

    parser.add_argument("--filing-date", dest="filing_date", default=None, help="可选披露日期")
    parser.add_argument("--report-date", dest="report_date", default=None, help="可选报告日期")


def build_parser() -> argparse.ArgumentParser:
    """构建 CLI 参数解析器。

    Args:
        无。

    Returns:
        已注册全部子命令的解析器。

    Raises:
        无。
    """

    parser = argparse.ArgumentParser(prog="python utils/admin.py", description="财报数据摄取运维命令行（下载 / 上传 / 预处理）")
    subparsers = parser.add_subparsers(dest="command", required=True)

    download = subparsers.add_parser("download", help="从 SEC / 巨潮 / 披露易下载 filings")
    _add_ticker_arg(download, help_text="股票代码；支持 CSV，如 BABA,9988,9988.HK，第一个值为 canonical ticker")
    download.add_argument("--forms", dest="form_type", nargs="+", default=None, help="可选 form 列表（如 10K 10Q FY H1）")
    download.add_argument("--start", dest="start_date", default=None, help="可选开始日期（YYYY / YYYY-MM / YYYY-MM-DD）")
    download.add_argument("--end", dest="end_date", default=None, help="可选结束日期（YYYY / YYYY-MM / YYYY-MM-DD）")
    download.add_argument("--overwrite", action="store_true", help="是否覆盖已存在结果")
    download.add_argument("--rebuild", action="store_true", help="基于本地已下载文件重建 meta/manifest，不重新下载")
    download.add_argument("--infer", action="store_true", help="使用 FMP 推断跨市场 ticker alias")
    _add_common_args(download)

    upload_filing = subparsers.add_parser("upload_filing", help="上传单份本地财报")
    _add_ticker_arg(upload_filing, help_text="股票代码；支持 CSV")
    upload_filing.add_argument("--action", default=None, choices=["create", "update", "delete"], help="上传动作；默认自动判定")
    upload_filing.add_argument("--files", nargs="+", default=None, help="上传文件列表")
    upload_filing.add_argument("--fiscal-year", dest="fiscal_year", type=int, required=True, help="财年")
    upload_filing.add_argument("--fiscal-period", dest="fiscal_period", required=True, help="财期（Q1/Q2/Q3/Q4/FY/H1）")
    upload_filing.add_argument("--amended", action="store_true", help="是否为修订版")
    _add_date_args(upload_filing)
    _add_company_meta_args(upload_filing)
    upload_filing.add_argument("--overwrite", action="store_true", help="是否覆盖已存在结果")
    _add_common_args(upload_filing)

    upload_from = subparsers.add_parser("upload_filings_from", help="扫描目录并生成批量上传脚本")
    _add_ticker_arg(upload_from, help_text="股票代码；支持 CSV")
    upload_from.add_argument("--from", dest="source_dir", required=True, help="待扫描文件目录")
    upload_from.add_argument("--action", default=None, choices=["create", "update"], help="生成脚本中的固定上传动作")
    upload_from.add_argument("--output", dest="output_script", default=None, help="输出脚本路径，默认写到工作区根目录")
    upload_from.add_argument("--recursive", action="store_true", help="是否递归扫描子目录")
    upload_from.add_argument("--amended", action="store_true", help="生成命令时附加 --amended")
    _add_date_args(upload_from)
    _add_company_meta_args(upload_from)
    upload_from.add_argument("--overwrite", action="store_true", help="生成命令时附加 --overwrite")
    upload_from.add_argument("--material-forms", dest="material_forms", default=None, help="强制覆盖 material 的 form_type")
    _add_common_args(upload_from)

    upload_material = subparsers.add_parser("upload_material", help="上传补充材料")
    _add_ticker_arg(upload_material, help_text="股票代码；支持 CSV")
    upload_material.add_argument("--action", default=None, choices=["create", "update", "delete"], help="上传动作；默认自动判定")
    upload_material.add_argument("--forms", dest="form_type", required=True, help="材料 form_type")
    upload_material.add_argument("--material-name", dest="material_name", required=True, help="材料名称")
    upload_material.add_argument("--files", nargs="+", default=None, help="上传文件列表")
    upload_material.add_argument("--document-id", dest="document_id", default=None, help="文档 ID；必须与稳定 ID 规则一致")
    upload_material.add_argument("--internal-document-id", dest="internal_document_id", default=None, help="内部文档 ID")
    upload_material.add_argument("--fiscal-year", dest="fiscal_year", type=int, default=None, help="可选财年")
    upload_material.add_argument("--fiscal-period", dest="fiscal_period", default=None, help="可选财期")
    _add_date_args(upload_material)
    _add_company_meta_args(upload_material)
    upload_material.add_argument("--overwrite", action="store_true", help="是否覆盖已存在结果")
    _add_common_args(upload_material)

    process = subparsers.add_parser("process", help="预处理该 ticker 下全部文档")
    _add_ticker_arg(process, help_text="股票代码")
    process.add_argument("--document-id", dest="document_ids", action="append", default=None, help="仅处理指定文档 ID；可重复传入")
    process.add_argument("--overwrite", action="store_true", help="是否覆盖已存在结果")
    process.add_argument("--ci", action="store_true", help="额外导出 search_document 与 query_xbrl_facts 快照")
    _add_common_args(process)

    for name, help_text in (("process_filing", "预处理单份 filing"), ("process_material", "预处理单份 material")):
        single = subparsers.add_parser(name, help=help_text)
        _add_ticker_arg(single, help_text="股票代码")
        single.add_argument("--document-id", dest="document_id", required=True, help="文档 ID")
        single.add_argument("--overwrite", action="store_true", help="是否覆盖已存在结果")
        single.add_argument("--ci", action="store_true", help="额外导出 CI 快照")
        _add_common_args(single)

    return parser


def _setup_log_level(args: argparse.Namespace) -> None:
    """按 CLI 参数设置日志级别。

    Args:
        args: 命令行参数对象。

    Returns:
        无。

    Raises:
        无。
    """

    set_level_from_flags(
        verbose=bool(args.verbose),
        debug=bool(args.debug),
        info=bool(args.info),
        quiet=bool(args.quiet),
        log_level=args.log_level,
    )


def build_command(args: argparse.Namespace) -> FinsCommand:
    """把命令行参数转换为强类型财报命令。

    Args:
        args: 已解析且已通过 `prepare_cli_args` 规范化的参数对象。

    Returns:
        统一财报命令对象。

    Raises:
        ValueError: 命令名不被支持时抛出。
    """

    command_name = FinsCommandName(str(args.command))
    prepare_cli_args(args)
    payload: FinsCommandPayload
    if command_name == FinsCommandName.DOWNLOAD:
        payload = DownloadCommandPayload(
            ticker=str(args.ticker),
            form_type=tuple(args.form_type or ()),
            start_date=args.start_date,
            end_date=args.end_date,
            overwrite=bool(args.overwrite),
            rebuild=bool(args.rebuild),
            infer=bool(args.infer),
            ticker_aliases=tuple(getattr(args, "ticker_aliases", ()) or ()),
        )
    elif command_name == FinsCommandName.UPLOAD_FILING:
        payload = UploadFilingCommandPayload(
            ticker=str(args.ticker),
            files=tuple(Path(file_path) for file_path in (args.files or ())),
            fiscal_year=int(args.fiscal_year),
            action=str(args.action) if args.action is not None else None,
            fiscal_period=str(args.fiscal_period),
            amended=bool(args.amended),
            filing_date=args.filing_date,
            report_date=args.report_date,
            company_id=args.company_id,
            company_name=args.company_name,
            infer=bool(args.infer),
            ticker_aliases=tuple(getattr(args, "ticker_aliases", ()) or ()),
            overwrite=bool(args.overwrite),
        )
    elif command_name == FinsCommandName.UPLOAD_FILINGS_FROM:
        payload = UploadFilingsFromCommandPayload(
            ticker=str(args.ticker),
            source_dir=Path(args.source_dir),
            action=str(args.action) if args.action is not None else None,
            output_script=Path(args.output_script) if args.output_script else None,
            recursive=bool(args.recursive),
            amended=bool(args.amended),
            filing_date=args.filing_date,
            report_date=args.report_date,
            company_id=args.company_id,
            company_name=args.company_name,
            infer=bool(args.infer),
            overwrite=bool(args.overwrite),
            material_forms=tuple(getattr(args, "material_forms", ()) or ()),
            verbose=bool(args.verbose),
            debug=bool(args.debug),
            info=bool(args.info),
            quiet=bool(args.quiet),
            log_level=args.log_level,
        )
    elif command_name == FinsCommandName.UPLOAD_MATERIAL:
        payload = UploadMaterialCommandPayload(
            ticker=str(args.ticker),
            files=tuple(Path(file_path) for file_path in (args.files or ())),
            action=str(args.action) if args.action is not None else None,
            form_type=str(args.form_type),
            material_name=str(args.material_name),
            document_id=args.document_id,
            internal_document_id=args.internal_document_id,
            fiscal_year=args.fiscal_year,
            fiscal_period=args.fiscal_period,
            filing_date=args.filing_date,
            report_date=args.report_date,
            company_id=args.company_id,
            company_name=args.company_name,
            infer=bool(args.infer),
            ticker_aliases=tuple(getattr(args, "ticker_aliases", ()) or ()),
            overwrite=bool(args.overwrite),
        )
    elif command_name == FinsCommandName.PROCESS:
        payload = ProcessCommandPayload(
            ticker=str(args.ticker),
            document_ids=tuple(coerce_document_ids_input(getattr(args, "document_ids", None)) or ()),
            overwrite=bool(args.overwrite),
            ci=bool(args.ci),
        )
    elif command_name == FinsCommandName.PROCESS_FILING:
        payload = ProcessFilingCommandPayload(
            ticker=str(args.ticker),
            document_id=str(args.document_id),
            overwrite=bool(args.overwrite),
            ci=bool(args.ci),
        )
    elif command_name == FinsCommandName.PROCESS_MATERIAL:
        payload = ProcessMaterialCommandPayload(
            ticker=str(args.ticker),
            document_id=str(args.document_id),
            overwrite=bool(args.overwrite),
            ci=bool(args.ci),
        )
    else:
        raise ValueError(f"不支持的财报命令: {command_name}")
    return FinsCommand(
        name=command_name,
        payload=payload,
        stream=command_name in _STREAMING_COMMANDS,
    )


def _format_progress_line(command_name: FinsCommandName, payload: FinsProgressPayload) -> str:
    """把流式进度事件格式化为单行文本。

    Args:
        command_name: 命令名。
        payload: 进度事件负载。

    Returns:
        可读单行文本。

    Raises:
        无。
    """

    extra_parts: list[str] = []
    action = getattr(payload, "action", None)
    if action:
        extra_parts.append(f"action={action}")
    name = getattr(payload, "name", None)
    if name:
        extra_parts.append(f"name={name}")
    if isinstance(payload, DownloadProgressPayload) and payload.form_type:
        extra_parts.append(f"form_type={payload.form_type}")
    file_count = getattr(payload, "file_count", None)
    if file_count is not None:
        extra_parts.append(f"file_count={file_count}")
    message = (
        getattr(payload, "message", None)
        or getattr(payload, "reason", None)
        or getattr(payload, "error", None)
        or ""
    )
    line = f"[{command_name.value}] {payload.event_type.value} ticker={payload.ticker}"
    if payload.document_id:
        line += f" document_id={payload.document_id}"
    if extra_parts:
        line += f" {' '.join(extra_parts)}"
    if message:
        line += f" message={message}"
    return line


async def _consume_stream(
    result_stream: AsyncIterator[FinsEvent],
    command_name: FinsCommandName,
) -> FinsResultData:
    """消费流式事件并返回最终结果。

    Args:
        result_stream: 流式事件迭代器。
        command_name: 命令名。

    Returns:
        最终强类型结果。

    Raises:
        RuntimeError: 事件流结束仍未产出最终结果时抛出。
    """

    final_result: FinsResultData | None = None
    async for event in result_stream:
        if event.type == FinsEventType.PROGRESS:
            Log.info(_format_progress_line(command_name, cast(FinsProgressPayload, event.payload)), module=MODULE)
            continue
        if event.type == FinsEventType.RESULT:
            final_result = cast(FinsResultData, event.payload)
    if final_result is None:
        raise RuntimeError(f"{command_name.value} 流式执行未返回最终结果")
    return final_result


def _is_failure(result: FinsResultData) -> bool:
    """判断结果是否应以非零退出码上报。

    Args:
        result: 命令最终结果。

    Returns:
        结果状态为失败时返回 True。

    Raises:
        ValueError: 出现未显式归类的 status 时抛出，避免静默当成功。
    """

    match result:
        case UploadFilingsFromResultData():
            return False
        case DownloadResultData():
            return _classify_status(result.status, _DOWNLOAD_SUCCESS_STATUSES)
        case UploadFilingResultData() | UploadMaterialResultData():
            return _classify_status(result.status, _UPLOAD_SUCCESS_STATUSES)
        case ProcessResultData():
            return _classify_status(result.status, _PROCESS_SUCCESS_STATUSES)
        case ProcessSingleResultData():
            return _classify_status(result.status, _PROCESS_SINGLE_SUCCESS_STATUSES)


def _classify_status(status: str, success_set: frozenset[str]) -> bool:
    """按成功白名单判定单条状态。

    Args:
        status: 结果状态值。
        success_set: 该结果类型的成功状态白名单。

    Returns:
        命中失败状态时返回 True，命中成功白名单时返回 False。

    Raises:
        ValueError: 状态既不在白名单也不是失败状态时抛出。
    """

    if status == _FAILURE_STATUS:
        return True
    if status in success_set:
        return False
    raise ValueError(f"未显式归类的结果状态: {status!r}，已知成功集合={sorted(success_set)}")


def _install_signal_handlers(flag: _CancellationFlag) -> None:
    """把中断信号接到协作式取消标志上。

    Args:
        flag: 进程级取消标志。

    Returns:
        无。

    Raises:
        无。
    """

    def _handle(signum: int, frame: FrameType | None) -> None:
        """信号回调：标记取消并提示用户。

        Args:
            signum: 信号编号。
            frame: 当前栈帧。

        Returns:
            无。

        Raises:
            无。
        """

        del frame
        Log.warn(f"收到信号 {signum}，将在当前阶段边界停止", module=MODULE)
        flag.cancel()

    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, _handle)


def main(argv: Sequence[str] | None = None) -> int:
    """CLI 主入口。

    Args:
        argv: 可选参数序列；为 None 时使用 `sys.argv[1:]`。

    Returns:
        进程退出码，0 表示成功。

    Raises:
        无。
    """

    args = build_parser().parse_args(argv)
    _setup_log_level(args)
    flag = _CancellationFlag()
    _install_signal_handlers(flag)
    try:
        runtime = DefaultFinsRuntime.create(
            workspace_root=Path(args.base).expanduser().resolve(),
            cn_download_pdf_gate=FileLockCnDownloadPdfGate(Path(args.base).expanduser().resolve()),
        )
        command = build_command(args)
        runtime.validate_command(command)
        execution = runtime.execute(command, cancel_checker=flag.is_cancelled)
        if command.stream:
            if isinstance(execution, FinsResult):
                raise RuntimeError("流式命令收到同步结果，预期异步事件流")
            result = asyncio.run(_consume_stream(execution, command.name))
        else:
            if not isinstance(execution, FinsResult):
                raise RuntimeError("同步命令返回类型异常，预期 FinsResult")
            result = execution.data
    except Exception as exc:
        Log.error(f"财报命令执行失败: {exc}", module=MODULE)
        return 1
    print(format_cli_result(command.name, result))
    try:
        failed = _is_failure(result)
    except ValueError as exc:
        Log.error(f"结果状态未显式归类: {exc}", module=MODULE)
        return 1
    if failed:
        Log.warn(f"命令以非成功状态结束: command={command.name.value}", module=MODULE)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())


__all__ = [
    "build_command",
    "build_parser",
    "main",
]
