"""``processors/base.py`` 表格列名修复测试。

覆盖点：
- 无重复列名时原样返回。
- 整行表头来自跨列合并单元格（列名全同）时改用位置列名，并回吐分组标签。
- 仅部分列名重复时按出现次序加后缀，保留原列名语义。
"""

from __future__ import annotations

import pytest

from dayu.engine.processors.base import uniquify_table_columns


@pytest.mark.unit
def test_unique_columns_pass_through() -> None:
    """验证列名本就唯一时不做改动。

    Args:
        无。

    Returns:
        无。

    Raises:
        AssertionError: 断言失败时抛出。
    """

    columns, band_label = uniquify_table_columns(["项目", "2025 年", "2024 年"])
    assert columns == ["项目", "2025 年", "2024 年"]
    assert band_label is None


@pytest.mark.unit
def test_merged_header_band_uses_positional_columns() -> None:
    """验证整行同名表头改用位置列名并回吐分组标签。

    合并单元格会让每一列拿到同一个标签，这不是列名而是分组标签。用 "分地区_2"
    这类伪列名会让调用方误以为第二列真叫这个名字，比承认列名未知更糟。

    Args:
        无。

    Returns:
        无。

    Raises:
        AssertionError: 断言失败时抛出。
    """

    columns, band_label = uniquify_table_columns(["分地区"] * 6)
    assert columns == ["col_1", "col_2", "col_3", "col_4", "col_5", "col_6"]
    assert band_label == "分地区"


@pytest.mark.unit
def test_partial_duplicates_get_ordered_suffixes() -> None:
    """验证部分列名重复时加后缀去重且保留原语义。

    Args:
        无。

    Returns:
        无。

    Raises:
        AssertionError: 断言失败时抛出。
    """

    columns, band_label = uniquify_table_columns(["金额", "占比", "金额", "占比", "同比"])
    assert columns == ["金额", "占比", "金额_2", "占比_2", "同比"]
    assert band_label is None


@pytest.mark.unit
def test_blank_merged_header_reports_no_band_label() -> None:
    """验证空白合并表头不会把空串当成分组标签。

    Args:
        无。

    Returns:
        无。

    Raises:
        AssertionError: 断言失败时抛出。
    """

    columns, band_label = uniquify_table_columns(["", "", ""])
    assert columns == ["col_1", "col_2", "col_3"]
    assert band_label is None


@pytest.mark.unit
def test_empty_columns_return_empty() -> None:
    """验证空列名列表原样返回。

    Args:
        无。

    Returns:
        无。

    Raises:
        AssertionError: 断言失败时抛出。
    """

    assert uniquify_table_columns([]) == ([], None)
