from __future__ import annotations

import pytest

from finance_browser_agent import playwright_runner as pr


class FakeTableLocator:
    @property
    def first(self):
        return self

    def wait_for(self, *, state, timeout):
        assert state == "visible"
        assert timeout == 1000

    def evaluate(self, _script):
        assert "row => visible(row) && row !== headerRow" in _script
        return {
            "headers": ["业务日期", "订单号", "金额"],
            "rows": [
                ["2026-07-16", "O-1001", "88.00"],
                ["2026-07-17", "O-1002", "99.00"],
            ],
        }


class FakeScope:
    def locator(self, selector):
        assert selector == "#order-table:visible"
        return FakeTableLocator()


def test_parse_dom_table_maps_visible_headers_to_output_fields() -> None:
    rows = pr._parse_dom_table(
        FakeScope(),
        selector="#order-table:visible",
        field_map={
            "biz_date": "业务日期",
            "order_id": "订单号",
            "amount": "金额",
        },
        timeout_ms=1000,
    )

    assert rows == [
        {"biz_date": "2026-07-16", "order_id": "O-1001", "amount": "88.00"},
        {"biz_date": "2026-07-17", "order_id": "O-1002", "amount": "99.00"},
    ]


def test_parse_dom_table_rejects_unknown_header() -> None:
    with pytest.raises(pr.BrowserActionError, match="header not found"):
        pr._parse_dom_table(
            FakeScope(),
            selector="#order-table:visible",
            field_map={"missing": "不存在列"},
            timeout_ms=1000,
        )
