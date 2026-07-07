"""Tests for semantic metrics validation."""

from tools.data_sources import _validate_semantic_metrics


CANON = {"revenue", "cogs", "refund", "fee", "settlement_amount", "order_count"}
COLS = ["tax_sale_amount", "order_type", "biz_date"]


def test_accepts_valid_binding():
    """Valid metric binding with all required fields should be accepted."""
    ok, rejected = _validate_semantic_metrics(
        [
            {
                "metric_code": "cogs",
                "field": "tax_sale_amount",
                "agg": "SUM",
                "row_filter": "order_type = '供货'",
                "date_field": "biz_date",
                "status": "manual_confirmed",
            }
        ],
        COLS,
    )
    assert len(ok) == 1 and rejected == []


def test_rejects_non_canonical():
    """Non-canonical metric_code should be rejected."""
    ok, rejected = _validate_semantic_metrics(
        [
            {
                "metric_code": "gross_profit",
                "field": "tax_sale_amount",
                "agg": "SUM",
                "date_field": "biz_date",
            }
        ],
        COLS,
    )
    assert ok == [] and any("canonical" in r for r in rejected)


def test_rejects_unknown_column_in_filter():
    """row_filter referencing non-existent column should be rejected."""
    ok, rejected = _validate_semantic_metrics(
        [
            {
                "metric_code": "cogs",
                "field": "tax_sale_amount",
                "agg": "SUM",
                "row_filter": "ghost = '1'",
                "date_field": "biz_date",
            }
        ],
        COLS,
    )
    assert ok == [] and rejected


def test_rejects_illegal_filter_syntax():
    """Illegal row_filter syntax should be rejected."""
    ok, rejected = _validate_semantic_metrics(
        [
            {
                "metric_code": "cogs",
                "field": "tax_sale_amount",
                "agg": "SUM",
                "row_filter": "1=1; DROP TABLE x",
                "date_field": "biz_date",
            }
        ],
        COLS,
    )
    assert ok == [] and rejected


def test_rejects_missing_date_field():
    """Missing date_field should be rejected."""
    ok, rejected = _validate_semantic_metrics(
        [
            {
                "metric_code": "cogs",
                "field": "tax_sale_amount",
                "agg": "SUM",
            }
        ],
        COLS,
    )
    assert ok == [] and any("date_field" in r for r in rejected)


def test_rejects_unknown_date_field():
    """Unknown date_field should be rejected."""
    ok, rejected = _validate_semantic_metrics(
        [
            {
                "metric_code": "cogs",
                "field": "tax_sale_amount",
                "agg": "SUM",
                "date_field": "unknown_date_col",
            }
        ],
        COLS,
    )
    assert ok == [] and any("date_field" in r for r in rejected)


def test_accepts_count_without_field():
    """COUNT agg should not require field."""
    ok, rejected = _validate_semantic_metrics(
        [
            {
                "metric_code": "order_count",
                "agg": "COUNT",
                "date_field": "biz_date",
            }
        ],
        COLS,
    )
    assert len(ok) == 1 and rejected == []


def test_rejects_unknown_field():
    """Unknown field should be rejected (except for COUNT)."""
    ok, rejected = _validate_semantic_metrics(
        [
            {
                "metric_code": "cogs",
                "field": "unknown_field",
                "agg": "SUM",
                "date_field": "biz_date",
            }
        ],
        COLS,
    )
    assert ok == [] and any("field" in r for r in rejected)


def test_accepts_multiple_valid_bindings():
    """Multiple valid bindings should all be accepted."""
    ok, rejected = _validate_semantic_metrics(
        [
            {
                "metric_code": "cogs",
                "field": "tax_sale_amount",
                "agg": "SUM",
                "date_field": "biz_date",
            },
            {
                "metric_code": "order_count",
                "agg": "COUNT",
                "date_field": "biz_date",
            },
        ],
        COLS,
    )
    assert len(ok) == 2 and rejected == []


def test_mixed_valid_and_invalid():
    """Mix of valid and invalid bindings should separate correctly."""
    ok, rejected = _validate_semantic_metrics(
        [
            {
                "metric_code": "cogs",
                "field": "tax_sale_amount",
                "agg": "SUM",
                "date_field": "biz_date",
            },
            {
                "metric_code": "invalid_code",
                "field": "tax_sale_amount",
                "agg": "SUM",
                "date_field": "biz_date",
            },
        ],
        COLS,
    )
    assert len(ok) == 1 and len(rejected) == 1


def test_accepts_count_distinct():
    """COUNT_DISTINCT agg should work with field."""
    ok, rejected = _validate_semantic_metrics(
        [
            {
                "metric_code": "order_count",
                "field": "tax_sale_amount",
                "agg": "COUNT_DISTINCT",
                "date_field": "biz_date",
            }
        ],
        COLS,
    )
    assert len(ok) == 1 and rejected == []


def test_rejects_invalid_agg():
    """Invalid agg value should be rejected."""
    ok, rejected = _validate_semantic_metrics(
        [
            {
                "metric_code": "cogs",
                "field": "tax_sale_amount",
                "agg": "AVG",
                "date_field": "biz_date",
            }
        ],
        COLS,
    )
    assert ok == [] and any("agg" in r for r in rejected)


def test_accepts_in_filter():
    """row_filter with IN syntax should be accepted."""
    ok, rejected = _validate_semantic_metrics(
        [
            {
                "metric_code": "cogs",
                "field": "tax_sale_amount",
                "agg": "SUM",
                "row_filter": "order_type IN ('type1','type2')",
                "date_field": "biz_date",
            }
        ],
        COLS,
    )
    assert len(ok) == 1 and rejected == []


def test_accepts_and_combined_filters():
    """Multiple row_filter conditions with AND should be accepted."""
    ok, rejected = _validate_semantic_metrics(
        [
            {
                "metric_code": "cogs",
                "field": "tax_sale_amount",
                "agg": "SUM",
                "row_filter": "order_type = '供货' AND tax_sale_amount = '100'",
                "date_field": "biz_date",
            }
        ],
        COLS,
    )
    assert len(ok) == 1 and rejected == []


def test_accepts_empty_filter():
    """Empty row_filter should be accepted."""
    ok, rejected = _validate_semantic_metrics(
        [
            {
                "metric_code": "cogs",
                "field": "tax_sale_amount",
                "agg": "SUM",
                "date_field": "biz_date",
                "row_filter": "",
            }
        ],
        COLS,
    )
    assert len(ok) == 1 and rejected == []


def test_accepts_none_filter():
    """None row_filter should be accepted."""
    ok, rejected = _validate_semantic_metrics(
        [
            {
                "metric_code": "cogs",
                "field": "tax_sale_amount",
                "agg": "SUM",
                "date_field": "biz_date",
                "row_filter": None,
            }
        ],
        COLS,
    )
    assert len(ok) == 1 and rejected == []


def test_with_empty_column_list():
    """Should reject unknown fields and date_field with empty column list."""
    ok, rejected = _validate_semantic_metrics(
        [
            {
                "metric_code": "cogs",
                "field": "tax_sale_amount",
                "agg": "SUM",
                "date_field": "biz_date",
            }
        ],
        [],
    )
    assert ok == [] and rejected


def test_with_none_column_list():
    """Should allow validation with None columns (skip existence checks)."""
    ok, rejected = _validate_semantic_metrics(
        [
            {
                "metric_code": "cogs",
                "field": "tax_sale_amount",
                "agg": "SUM",
                "date_field": "biz_date",
            }
        ],
        None,
    )
    # With None columns, we should skip existence checks but validate syntax
    # Since date_field and field check cannot happen, they should pass
    assert len(ok) == 1 and rejected == []


def test_non_list_metrics_int_never_throws():
    """A non-list metrics payload (e.g. int) must not raise; it should be rejected cleanly."""
    ok, rejected = _validate_semantic_metrics(42, ["a"])
    assert ok == []
    assert len(rejected) == 1
    assert "metrics 必须是列表" in rejected[0]


def test_non_list_metrics_str_never_throws():
    """A non-list metrics payload (e.g. str) must not raise; it should be rejected cleanly."""
    ok, rejected = _validate_semantic_metrics("junk", ["a"])
    assert ok == []
    assert len(rejected) == 1
    assert "metrics 必须是列表" in rejected[0]


def test_none_metrics_still_returns_empty_ok():
    """metrics=None is a valid 'no metrics' case, distinct from a malformed non-list payload."""
    ok, rejected = _validate_semantic_metrics(None, ["a"])
    assert ok == [] and rejected == []


def test_null_agg_defaults_to_sum():
    """Explicit agg: null should default to SUM, matching the TS side's fallback semantics."""
    ok, rejected = _validate_semantic_metrics(
        [
            {
                "metric_code": "revenue",
                "field": "amount",
                "agg": None,
                "date_field": "biz_date",
            }
        ],
        ["amount", "biz_date"],
    )
    assert rejected == []
    assert len(ok) == 1
    assert ok[0]["agg"] is None  # binding stored as-is; only the validation check normalizes agg


def test_empty_string_agg_rejected():
    """显式 agg: "" 必须被拒绝（TS ?? 只对 null/undefined 缺省，"" 是非法 agg）。"""
    ok, rejected = _validate_semantic_metrics(
        [
            {
                "metric_code": "revenue",
                "field": "amount",
                "agg": "",
                "date_field": "biz_date",
            }
        ],
        ["amount", "biz_date"],
    )
    assert ok == []
    assert any("不支持的 agg" in r for r in rejected)
