"""`sec_xbrl_query` 期末列识别测试。

edgartools 新版本把财务报表期末列命名为 ``2025-09-27 (FY)``，旧版本为裸日期
``2025-09-27``；两种都必须识别，否则标准财务报表会返回空 periods / values。
"""

from __future__ import annotations

import pandas as pd
import pytest

from dayu.fins.processors.sec_xbrl_query import (
    _build_period_summary,
    _build_statement_rows,
    _extract_period_columns,
)


@pytest.mark.unit
def test_extract_period_columns_accepts_bare_and_suffixed_dates() -> None:
    """验证裸日期与带期间后缀的列都被识别，且原样返回列名。

    Args:
        无。

    Returns:
        无。

    Raises:
        AssertionError: 断言失败时抛出。
    """

    columns = ["concept", "label", "2025-09-27 (FY)", "2025-06-28 (Q3)", "2023-09-30", "level", "2025-09-27x"]

    assert _extract_period_columns(columns) == ["2025-09-27 (FY)", "2025-06-28 (Q3)", "2023-09-30"]


@pytest.mark.unit
@pytest.mark.parametrize(
    ("column", "expected"),
    [
        ("2025-09-27 (FY)", {"period_end": "2025-09-27", "fiscal_year": 2025, "fiscal_period": "FY"}),
        ("2025-06-28 (Q3)", {"period_end": "2025-06-28", "fiscal_year": 2025, "fiscal_period": "Q3"}),
        ("2023-09-30", {"period_end": "2023-09-30", "fiscal_year": 2023, "fiscal_period": "FY"}),
        ("unknown", {"period_end": "unknown", "fiscal_year": None, "fiscal_period": None}),
    ],
)
def test_build_period_summary_strips_suffix(column: str, expected: dict[str, object]) -> None:
    """验证期间摘要只保留日期，带后缀时用后缀作为 fiscal_period。

    Args:
        column: 期末列名。
        expected: 期望的期间摘要。

    Returns:
        无。

    Raises:
        AssertionError: 断言失败时抛出。
    """

    assert _build_period_summary(column) == expected


@pytest.mark.unit
def test_statement_rows_read_values_from_suffixed_columns() -> None:
    """验证带后缀的期末列能按原列名取到数值。

    Args:
        无。

    Returns:
        无。

    Raises:
        AssertionError: 断言失败时抛出。
    """

    df = pd.DataFrame(
        [{"concept": "us-gaap_Revenue", "label": "Net sales", "2025-09-27 (FY)": 416161.0, "2024-09-28 (FY)": 391035.0}]
    )

    rows = _build_statement_rows(df, _extract_period_columns(df.columns))

    assert rows == [{"concept": "us-gaap_Revenue", "label": "Net sales", "values": [416161.0, 391035.0]}]
