from __future__ import annotations

from pathlib import Path

from finance_browser_agent import playwright_runner as pr


class _Page:
    def __init__(self) -> None:
        self.url = "https://example.test"
        self.clicked: list[str] = []

    def locator(self, selector: str):
        page = self

        class _Locator:
            @property
            def first(self):
                return self

            def is_visible(self, timeout: int = 0) -> bool:
                return True

            def click(self, timeout: int = 0) -> None:
                page.clicked.append(selector)

        return _Locator()


def test_action_selector_renders_shop_parameter(tmp_path: Path, monkeypatch) -> None:
    page = _Page()
    monkeypatch.setattr(
        pr,
        "_click_like_human",
        lambda _page, selector, **_kwargs: page.clicked.append(selector),
    )

    pr._execute_action(
        page,
        {
            "id": "select_shop",
            "action": "click_if_present",
            "selector": "text={{params.shop_name}}",
        },
        params={"shop_name": "万游"},
        extracted={},
        capture_files=[],
        download_dir=tmp_path,
    )

    assert page.clicked == ["text=万游"]
