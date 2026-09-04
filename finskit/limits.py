"""财报工具限制配置。

本模块是财报读取工具各项返回上限的唯一真源。装配层（`finskit.toolkit`）在注册工具时
把该配置下传给各工具工厂，工具再据此设置截断规格。

限制值可以从环境变量覆盖，环境变量名统一为 `FINSKIT_` 前缀加大写字段名，
例如 `FINSKIT_SEARCH_DOCUMENT_MAX_ITEMS=30`。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, fields

_ENV_PREFIX = "FINSKIT_"


@dataclass(frozen=True)
class FinsToolLimits:
    """财报工具限制配置。

    Args:
        processor_cache_max_entries: Processor 缓存最大条目数。
        list_documents_max_items: ``list_documents`` 返回最大文档条目数。
        get_document_sections_max_items: ``get_document_sections`` 返回最大章节条目数。
        search_document_max_items: ``search_document`` 返回最大命中条目数。
        list_tables_max_items: ``list_tables`` 返回最大表格条目数。
        read_section_max_chars: ``read_section`` 文本最大字符数。
        get_page_content_max_chars: ``get_page_content`` 文本最大字符数。
        get_table_max_items: ``get_table`` 列表数据最大条目数。
        get_financial_statement_max_items: ``get_financial_statement`` 列表数据最大条目数。
        query_xbrl_facts_max_items: ``query_xbrl_facts`` 列表数据最大条目数。

    Returns:
        无。

    Raises:
        无。
    """

    processor_cache_max_entries: int = 128
    list_documents_max_items: int = 300
    get_document_sections_max_items: int = 1200
    search_document_max_items: int = 20
    list_tables_max_items: int = 50
    read_section_max_chars: int = 80000
    get_page_content_max_chars: int = 80000
    get_table_max_items: int = 800
    get_financial_statement_max_items: int = 1200
    query_xbrl_facts_max_items: int = 1200


def build_fins_tool_limits_from_env() -> FinsToolLimits:
    """从环境变量构建财报工具限制配置。

    未设置的字段保持 dataclass 默认值；已设置但不是正整数的字段直接报错，
    避免把非法配置静默降级成默认值。

    Args:
        无。

    Returns:
        构建完成的限制配置。

    Raises:
        ValueError: 环境变量存在但不是正整数时抛出。
    """

    overrides: dict[str, int] = {}
    for field in fields(FinsToolLimits):
        env_name = f"{_ENV_PREFIX}{field.name.upper()}"
        raw = os.environ.get(env_name)
        if raw is None:
            continue
        try:
            value = int(raw.strip())
        except ValueError as exc:
            raise ValueError(f"环境变量 {env_name} 必须是整数，当前值: {raw!r}") from exc
        if value <= 0:
            raise ValueError(f"环境变量 {env_name} 必须是正整数，当前值: {value}")
        overrides[field.name] = value
    return FinsToolLimits(**overrides)


__all__ = [
    "FinsToolLimits",
    "build_fins_tool_limits_from_env",
]
