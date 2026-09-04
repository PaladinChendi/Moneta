"""处理器层包。

该包提供面向财报文档读取的处理器协议与通用实现骨架：
- `Source` 是所有处理器读取原始字节的唯一来源协议。
- `ProcessorRegistry` 负责按文件特征路由到具体处理器。
- `build_engine_processor_registry()` 构建默认处理器集合（Docling / Markdown / HTML 兜底）。
"""

from .base import DocumentProcessor, PageAwareProcessor
from .processor_registry import ProcessorRegistry
from .registry import build_engine_processor_registry
from .search_utils import SEARCH_PER_SECTION_LIMIT, SEARCH_SNIPPET_MAX_CHARS
from .source import Source
from .table_utils import parse_html_table_dataframe
from .text_utils import PREVIEW_MAX_CHARS, infer_suffix_from_uri, normalize_whitespace

__all__ = [
    "DocumentProcessor",
    "PREVIEW_MAX_CHARS",
    "PageAwareProcessor",
    "ProcessorRegistry",
    "SEARCH_PER_SECTION_LIMIT",
    "SEARCH_SNIPPET_MAX_CHARS",
    "Source",
    "build_engine_processor_registry",
    "infer_suffix_from_uri",
    "normalize_whitespace",
    "parse_html_table_dataframe",
]
