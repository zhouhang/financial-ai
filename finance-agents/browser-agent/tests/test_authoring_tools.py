from __future__ import annotations

import json

import pytest

from finance_browser_agent.authoring.tools import (
    BrowserActionToolServer,
    _sdk_input_schema,
    _sdk_tool_result,
)


class FakeSession:
    def __init__(self):
        self.calls = []

    def observe_page(self):
        self.calls.append(("observe_page", {}))
        return {
            "url": "https://fixture.test", "dom": "<html></html>",
            "screenshot_base64": "must-not-reach-model",
            "interactive_elements": [], "frames": [],
        }

    def execute_action(self, action, **kwargs):
        self.calls.append((action, kwargs))
        return {"success": True, "action": action}

    def state_summary(self):
        return {"url": "https://fixture.test", "title": "Fixture", "page_fingerprint": "abc"}

    def selector_evidence(self, selector, **_kwargs):
        if "password" in selector:
            return {"selector": selector, "tag": "input", "name": "password", "type": "password"}
        if "email" in selector:
            return {"selector": selector, "tag": "input", "name": "email", "type": "text"}
        return {"selector": selector, "tag": "button"}


def test_sdk_tool_result_marks_domain_failure_as_error() -> None:
    response = _sdk_tool_result({"success": False, "error": "replay selector mismatch"})

    assert response["is_error"] is True
    assert json.loads(response["content"][0]["text"]) == {
        "success": False,
        "error": "replay selector mismatch",
    }


def test_sdk_tool_result_keeps_successful_result_non_error() -> None:
    response = _sdk_tool_result({"success": True, "summary": "done"})

    assert response["is_error"] is False


def test_sdk_input_schema_keeps_optional_fields_optional() -> None:
    schema = _sdk_input_schema(
        required={"selector": "string"},
        optional={"frame_selector": "string", "timeout_ms": "integer"},
    )

    assert schema["required"] == ["selector"]
    assert schema["properties"]["frame_selector"] == {"type": "string"}
    assert schema["additionalProperties"] is False


async def test_basic_tools_delegate_only_supported_action_fields() -> None:
    session = FakeSession()
    server = BrowserActionToolServer(session=session)

    observed = await server.observe_page()
    clicked = await server.click(selector="#orders-menu", timeout_ms=1200)
    filled = await server.fill(selector="#shop-name", value="测试店铺")
    pressed = await server.press(selector="#shop-name", key="Enter")
    waited = await server.wait_for(selector="#order-table")
    downloaded = await server.download(
        selector="#download-invoice",
        frame_selector='iframe[id="1784260980613_frameBody"]',
        timeout_ms=5000,
    )

    assert observed["url"] == "https://fixture.test"
    assert "dom" not in observed
    assert "screenshot_base64" not in observed
    assert clicked["success"] and filled["success"] and pressed["success"] and waited["success"]
    assert downloaded["success"]
    assert session.calls[1] == ("click", {"selector": "#orders-menu", "timeout_ms": 1200})
    assert session.calls[5] == (
        "download",
        {
            "selector": "#download-invoice",
            "frame_selector": 'iframe[id="1784260980613_frameBody"]',
            "timeout_ms": 5000,
            "download_timeout_ms": 600000,
        },
    )
    assert set(server.allowed_tool_names()) == {
        f"mcp__browser_authoring__{name}" for name in server.TOOL_NAMES
    }


async def test_request_human_takeover_notifies_coordinator() -> None:
    reasons = []

    async def record_takeover(reason):
        reasons.append(reason)

    server = BrowserActionToolServer(
        session=FakeSession(),
        on_human_takeover=record_takeover,
    )

    response = await server.request_human_takeover(
        reason="登录需要短信验证码",
    )

    assert response == {
        "success": True,
        "status": "human_control",
        "reason": "登录需要短信验证码",
    }
    assert reasons == ["登录需要短信验证码"]
    assert "mcp__browser_authoring__request_human_takeover" in (
        server.allowed_tool_names()
    )


async def test_human_takeover_hard_stops_later_agent_browser_actions() -> None:
    session = FakeSession()
    human_control = False

    async def request_takeover(_reason):
        nonlocal human_control
        human_control = True

    server = BrowserActionToolServer(
        session=session,
        on_human_takeover=request_takeover,
        human_control_provider=lambda: human_control,
    )

    await server.request_human_takeover(reason="页面出现滑块验证")
    observed = await server.observe_page()
    clicked = await server.click(selector="#continue")

    expected = {
        "success": False,
        "error": "human takeover active",
        "status": "human_control",
    }
    assert observed == expected
    assert clicked == expected
    assert session.calls == []


async def test_visible_slider_after_navigation_triggers_immediate_hard_stop() -> None:
    human_control = False
    takeover_reasons = []

    class SliderAfterNavigateSession(FakeSession):
        challenge_type = ""

        def execute_action(self, action, **kwargs):
            result = super().execute_action(action, **kwargs)
            if action == "navigate":
                self.challenge_type = "SLIDER_CAPTCHA"
            return result

        def detect_challenge(self):
            return self.challenge_type

    async def request_takeover(reason):
        nonlocal human_control
        human_control = True
        takeover_reasons.append(reason)

    session = SliderAfterNavigateSession()
    server = BrowserActionToolServer(
        session=session,
        on_human_takeover=request_takeover,
        human_control_provider=lambda: human_control,
    )

    navigated = await server.navigate(url="https://fixture.test/login")
    clicked = await server.click(selector="#retry-login")

    assert navigated == {
        "success": False,
        "error": "security challenge requires human takeover",
        "status": "human_control",
        "challenge_type": "SLIDER_CAPTCHA",
    }
    assert takeover_reasons == ["SLIDER_CAPTCHA"]
    assert clicked["status"] == "human_control"
    assert [call[0] for call in session.calls] == ["navigate"]


async def test_failed_action_on_slider_returns_handoff_instead_of_retryable_error() -> None:
    takeover_reasons = []

    class SliderOnFailureSession(FakeSession):
        challenge_type = ""

        def execute_action(self, action, **kwargs):
            self.calls.append((action, kwargs))
            self.challenge_type = "SLIDER_CAPTCHA"
            raise RuntimeError("selector unavailable behind slider")

        def detect_challenge(self):
            return self.challenge_type

    async def request_takeover(reason):
        takeover_reasons.append(reason)

    server = BrowserActionToolServer(
        session=SliderOnFailureSession(),
        on_human_takeover=request_takeover,
    )

    result = await server.fill(selector="#username", value="safe-fixture-user")

    assert result["status"] == "human_control"
    assert result["challenge_type"] == "SLIDER_CAPTCHA"
    assert takeover_reasons == ["SLIDER_CAPTCHA"]


async def test_trace_state_strips_session_query_and_fragment() -> None:
    traces = []

    class SessionUrlState(FakeSession):
        def state_summary(self):
            return {
                "url": "https://mail.example/inbox?sid=session-secret#token=fragment-secret",
                "title": "Inbox",
                "page_fingerprint": "abc",
            }

    async def record_trace(trace):
        traces.append(trace)

    server = BrowserActionToolServer(
        session=SessionUrlState(),
        on_trace=record_trace,
    )

    await server.click(selector="#inbox")

    assert traces[0]["before_state"]["url"] == "https://mail.example/inbox"
    assert traces[0]["after_state"]["url"] == "https://mail.example/inbox"
    assert "session-secret" not in json.dumps(traces, ensure_ascii=False)
    assert "fragment-secret" not in json.dumps(traces, ensure_ascii=False)


async def test_observe_page_structurally_scrubs_nested_form_values() -> None:
    secret = "nested-observation-secret"

    class LeakyObservationSession(FakeSession):
        def observe_page(self):
            return {
                "url": "https://fixture.test",
                "title": "Fixture",
                "visible_text": "登录",
                "interactive_elements": [{
                    "tag": "input",
                    "selector": "#account",
                    "name": "account",
                    "text": secret,
                    "value": secret,
                    "attributes": {"value": secret},
                }],
                "frames": [{
                    "frame_selector": "iframe#login",
                    "url": "https://fixture.test/login",
                    "name": "login",
                    "visible_text": "登录",
                    "interactive_elements": [{
                        "tag": "textarea",
                        "selector": "#notes",
                        "text": secret,
                        "value": secret,
                    }],
                }],
            }

    observed = await BrowserActionToolServer(
        session=LeakyObservationSession(),
    ).observe_page()

    serialized = json.dumps(observed, ensure_ascii=False)
    assert secret not in serialized
    assert "attributes" not in observed["interactive_elements"][0]
    assert "value" not in observed["frames"][0]["interactive_elements"][0]


async def test_observe_page_redacts_known_secrets_from_reflected_page_content() -> None:
    secret = "known-account-secret"

    class ReflectedSecretSession(FakeSession):
        def observe_page(self):
            return {
                "url": f"https://fixture.test/account/{secret}",
                "title": f"Welcome {secret}",
                "visible_text": f"Signed in as {secret}",
                "interactive_elements": [{"tag": "button", "text": secret}],
                "frames": [{
                    "frame_selector": "iframe#account",
                    "url": f"https://fixture.test/frame/{secret}",
                    "name": secret,
                    "visible_text": secret,
                    "interactive_elements": [{"tag": "a", "text": secret}],
                }],
            }

    server = BrowserActionToolServer(
        session=ReflectedSecretSession(),
        redact_output=lambda value: json.loads(
            json.dumps(value, ensure_ascii=False).replace(secret, "[REDACTED]")
        ),
    )

    observed = await server.observe_page()

    assert secret not in json.dumps(observed, ensure_ascii=False)
    assert "[REDACTED]" in json.dumps(observed, ensure_ascii=False)


async def test_finish_exploration_requires_summary() -> None:
    server = BrowserActionToolServer(session=FakeSession())

    assert (await server.finish_exploration(summary=""))["success"] is False
    response = await server.finish_exploration(summary="订单表格已显示")

    assert response["success"] is False
    assert "preview_collection_result" in response["error"]


async def test_preview_collection_result_accepts_download_only_contract() -> None:
    results = []

    async def record_result(result):
        results.append(result)

    server = BrowserActionToolServer(session=FakeSession(), on_result=record_result)
    await server.download(selector='a:has-text("下载PDF")')

    response = await server.preview_collection_result(
        result_contract_json='{"output_mode":"file","title":"电子发票附件","replay_steps":[{"action":"navigate","url":"https://mail.example"},{"action":"login_if_needed","username_selector":"input[name=\\"email\\"]","password_selector":"input[name=\\"password\\"]","submit_selector":"button:has-text(\\"登录\\")","post_login_wait_selector":"#inbox"},{"action":"download","selector":"a:has-text(\\"下载PDF\\")"}]}',
        summary="已下载最新电子发票附件",
    )

    assert response["success"] is True
    assert results[0]["result_contract"]["output_mode"] == "file"


async def test_preview_collection_result_accepts_saved_current_document() -> None:
    results = []

    async def record_result(result):
        results.append(result)

    session = FakeSession()
    server = BrowserActionToolServer(session=session, on_result=record_result)
    await server.playbook_action(
        action="navigate_to_href",
        input_json=json.dumps({"selector": 'a:has-text("下载PDF")'}),
    )
    saved = await server.save_current_document(timeout_ms=15_000)

    response = await server.preview_collection_result(
        result_contract_json='{"output_mode":"file","replay_steps":[{"action":"navigate","url":"https://mail.example"},{"action":"navigate_to_href","selector":"a:has-text(\\"下载PDF\\")"},{"action":"save_current_document"}]}',
        summary="已保存当前 PDF",
    )

    assert saved["success"] is True
    assert session.calls[-1] == ("save_current_document", {"timeout_ms": 15_000})
    assert response["success"] is True
    assert results[0]["result_contract"]["replay_steps"][-1]["action"] == "save_current_document"


async def test_preview_collection_result_accepts_canonical_replay_steps() -> None:
    results = []

    async def record_result(result):
        results.append(result)

    server = BrowserActionToolServer(session=FakeSession(), on_result=record_result)
    await server.download(selector='a:has-text("下载PDF")')
    response = await server.preview_collection_result(
        result_contract_json='{"output_mode":"file","replay_steps":[{"action":"navigate","url":"https://mail.example"},{"action":"login_if_needed","username_selector":"input[name=\\"email\\"]","password_selector":"input[name=\\"password\\"]","submit_selector":"button:has-text(\\"登录\\")","post_login_wait_selector":"#inbox"},{"action":"download","selector":"a:has-text(\\"下载PDF\\")"}]}',
        summary="已下载",
    )

    assert response["success"] is True
    assert results[0]["result_contract"]["replay_steps"][2]["action"] == "download"


async def test_preview_collection_result_rejects_bare_container_text_selector() -> None:
    server = BrowserActionToolServer(session=FakeSession())
    await server.download(selector='a:has-text("下载PDF")')

    response = await server.preview_collection_result(
        result_contract_json=json.dumps({
            "output_mode": "file",
            "replay_steps": [
                {"action": "navigate", "url": "https://mail.example"},
                {"action": "click", "selector": 'div:has-text("收件箱"):visible'},
                {"action": "download", "selector": 'a:has-text("下载PDF")'},
            ],
        }),
        summary="已下载",
    )

    assert response["success"] is False
    assert "祖先节点" in response["error"]


async def test_preview_collection_result_rejects_unexecuted_click() -> None:
    server = BrowserActionToolServer(session=FakeSession())
    await server.download(selector="#download")

    response = await server.preview_collection_result(
        result_contract_json=json.dumps({
            "output_mode": "file",
            "replay_steps": [
                {"action": "navigate", "url": "https://mail.example"},
                {"action": "click", "selector": "#unexecuted-attachment"},
                {"action": "download", "selector": "#download"},
            ],
        }),
        summary="已下载",
    )

    assert response["success"] is False
    assert "真实成功动作" in response["error"]


async def test_preview_collection_result_accepts_semantically_stabilized_click() -> None:
    class EvidenceSession(FakeSession):
        def selector_evidence(self, selector, **_kwargs):
            if selector == "#dynamic-inbox":
                return {"tag": "div", "role": "treeitem", "text": "收件箱"}
            return super().selector_evidence(selector, **_kwargs)

    server = BrowserActionToolServer(session=EvidenceSession())
    await server.click(selector="#dynamic-inbox")
    await server.download(selector="#download")

    response = await server.preview_collection_result(
        result_contract_json=json.dumps({
            "output_mode": "file",
            "replay_steps": [
                {"action": "navigate", "url": "https://mail.example"},
                {"action": "click", "selector": 'div[role="treeitem"]:has-text("收件箱")'},
                {"action": "download", "selector": "#download"},
            ],
        }),
        summary="已下载",
    )

    assert response["success"] is True


async def test_correction_round_reuses_prior_successful_actions() -> None:
    class EvidenceSession(FakeSession):
        def selector_evidence(self, selector, **_kwargs):
            if selector == "#invoice-message":
                return {
                    "tag": "div",
                    "role": "link",
                    "text": "朴朴超市-电子发票通知邮件",
                }
            return super().selector_evidence(selector, **_kwargs)

    successful_actions: list[dict] = []
    first_round = BrowserActionToolServer(
        session=EvidenceSession(),
        successful_actions=successful_actions,
    )
    await first_round.click(selector="#invoice-message")
    await first_round.save_current_document()

    correction_round = BrowserActionToolServer(
        session=EvidenceSession(),
        successful_actions=successful_actions,
    )
    response = await correction_round.preview_collection_result(
        result_contract_json=json.dumps({
            "output_mode": "file",
            "replay_steps": [
                {"action": "navigate", "url": "https://mail.163.com/"},
                {
                    "action": "click",
                    "selector": (
                        'div[role="link"]:has-text("电子发票通知邮件")'
                    ),
                },
                {"action": "save_current_document"},
            ],
        }),
        summary="已保存电子发票",
    )

    assert response["success"] is True
    assert correction_round._successful_actions is successful_actions


async def test_preview_collection_result_accepts_stable_frame_for_dynamic_mail_iframe() -> None:
    class MailSession(FakeSession):
        def selector_evidence(self, selector, **_kwargs):
            if selector == 'a:has-text("点击下载蓝票（PDF）")':
                return {"tag": "a", "text": "点击下载蓝票（PDF）"}
            return super().selector_evidence(selector, **_kwargs)

    server = BrowserActionToolServer(session=MailSession())
    await server.click(
        selector='a:has-text("点击下载蓝票（PDF）")',
        frame_selector='iframe[id="1785218115258_frameBody"]',
    )
    await server.save_current_document()

    response = await server.preview_collection_result(
        result_contract_json=json.dumps({
            "output_mode": "file",
            "replay_steps": [
                {"action": "navigate", "url": "https://mail.163.com/"},
                {
                    "action": "click",
                    "selector": 'a:has-text("点击下载蓝票（PDF）")',
                    "frame_selector": 'iframe[id$="_frameBody"]',
                },
                {"action": "save_current_document"},
            ],
        }),
        summary="已保存电子发票",
    )

    assert response["success"] is True


async def test_preview_collection_result_restores_executed_entry_navigation() -> None:
    server = BrowserActionToolServer(session=FakeSession())
    await server.navigate(url="https://mail.example/")
    await server.download(selector="#download")

    response = await server.preview_collection_result(
        result_contract_json=json.dumps({
            "output_mode": "file",
            "replay_steps": [
                {"action": "download", "selector": "#download"},
            ],
        }),
        summary="已下载",
    )

    assert response["success"] is True
    assert response["result_contract"]["replay_steps"][0] == {
        "action": "navigate",
        "url": "https://mail.example/",
    }


@pytest.mark.parametrize(
    "fields",
    [
        ["biz_date", "amount"],
        [{"field_name": "biz_date"}, {"name": "amount"}],
    ],
)
async def test_preview_collection_result_rejects_malformed_fields(fields) -> None:
    server = BrowserActionToolServer(session=FakeSession())
    response = await server.preview_collection_result(
        result_contract_json=json.dumps({
            "output_mode": "records",
            "fields": fields,
            "date_field": "biz_date",
            "amount_field": "amount",
            "replay_steps": [
                {"action": "navigate", "url": "https://orders.example"},
                {"action": "parse_table", "selector": "#orders"},
            ],
        }),
        summary="已采集订单",
    )

    assert response["success"] is False
    assert "non-empty name" in response["error"]


@pytest.mark.parametrize(
    ("date_field", "amount_field"),
    [("", "amount"), ("created_at", "total")],
)
async def test_preview_collection_result_rejects_unknown_quality_fields(
    date_field, amount_field,
) -> None:
    server = BrowserActionToolServer(session=FakeSession())
    response = await server.preview_collection_result(
        result_contract_json=json.dumps({
            "output_mode": "records",
            "fields": [{"name": "biz_date"}, {"name": "amount"}],
            "date_field": date_field,
            "amount_field": amount_field,
            "replay_steps": [
                {"action": "navigate", "url": "https://orders.example"},
                {"action": "parse_table", "selector": "#orders"},
            ],
        }),
        summary="已采集订单",
    )

    assert response["success"] is False
    assert "reference declared result fields" in response["error"]


async def test_preview_collection_result_accepts_declared_record_fields() -> None:
    server = BrowserActionToolServer(session=FakeSession())
    contract = {
        "output_mode": "records",
        "fields": [{"name": "biz_date"}, {"name": "amount"}],
        "date_field": "biz_date",
        "amount_field": "amount",
        "replay_steps": [
            {"action": "navigate", "url": "https://orders.example"},
            {
                "action": "parse_table",
                "selector": "#orders",
                "field_map": {"biz_date": "业务日期", "amount": "金额"},
            },
        ],
    }

    rejected = await server.preview_collection_result(
        result_contract_json=json.dumps(contract), summary="已采集订单",
    )
    assert rejected["success"] is False
    assert "same selector" in rejected["error"]

    await server.playbook_action(
        action="parse_table",
        input_json=json.dumps({
            "selector": "#different-orders",
            "field_map": {"biz_date": "业务日期", "amount": "金额"},
        }),
    )
    rejected = await server.preview_collection_result(
        result_contract_json=json.dumps(contract), summary="已采集订单",
    )
    assert rejected["success"] is False
    assert "same selector" in rejected["error"]

    await server.playbook_action(
        action="parse_table",
        input_json=json.dumps({
            "selector": "#orders",
            "field_map": {"biz_date": "业务日期", "amount": "金额"},
        }),
    )
    response = await server.preview_collection_result(
        result_contract_json=json.dumps(contract), summary="已采集订单",
    )

    assert response["success"] is True


async def test_preview_collection_result_preserves_ordinal_goal_semantics() -> None:
    results = []

    async def record_result(result):
        results.append(result)

    server = BrowserActionToolServer(
        session=FakeSession(),
        on_result=record_result,
        goal_provider=lambda: "打开收件箱第五封邮件，下载附件",
    )
    brand_specific = {
        "output_mode": "file",
        "replay_steps": [
            {"action": "navigate", "url": "https://mail.example"},
            {"action": "click", "selector": "div:has-text('某品牌发票'):visible"},
            {"action": "download", "selector": "a:has-text('下载附件')"},
        ],
    }

    rejected = await server.preview_collection_result(
        result_contract_json=json.dumps(brand_specific),
        summary="已下载第五封邮件附件",
    )
    assert rejected["success"] is False
    assert ">> nth=4" in rejected["error"]
    assert results == []

    positional = {
        **brand_specific,
        "replay_steps": [
            {"action": "navigate", "url": "https://mail.example"},
            {
                "action": "click",
                "selector": "div[role='listitem']:visible >> nth=4",
                "ordinal_target": True,
            },
            {"action": "download", "selector": "a:has-text('下载附件')"},
        ],
    }
    await server.click(selector="div[role='listitem']:visible >> nth=4")
    await server.download(selector="a:has-text('下载附件')")
    accepted = await server.preview_collection_result(
        result_contract_json=json.dumps(positional),
        summary="已下载第五封邮件附件",
    )
    assert accepted["success"] is True
    assert len(results) == 1


async def test_preview_rejects_self_declared_sidebar_ordinal_not_consumed_by_download() -> None:
    server = BrowserActionToolServer(
        session=FakeSession(),
        goal_provider=lambda: "打开收件箱第五封邮件，下载附件",
    )
    await server.click(selector="nav a:visible >> nth=4")
    await server.click(selector="div:has-text('某品牌发票'):visible")
    await server.download(selector="a:has-text('下载附件')")

    response = await server.preview_collection_result(
        result_contract_json=json.dumps({
            "output_mode": "file",
            "replay_steps": [
                {"action": "navigate", "url": "https://mail.example"},
                {
                    "action": "click",
                    "selector": "nav a:visible >> nth=4",
                    "ordinal_target": True,
                },
                {"action": "click", "selector": "div:has-text('某品牌发票'):visible"},
                {"action": "download", "selector": "a:has-text('下载附件')"},
            ],
        }),
        summary="已下载第五封邮件附件",
    )

    assert response["success"] is False
    assert "再次选择" in response["error"]


async def test_preview_collection_result_rejects_nth_on_unrelated_step() -> None:
    server = BrowserActionToolServer(
        session=FakeSession(),
        goal_provider=lambda: "打开收件箱第五封邮件，下载附件",
    )
    contract = {
        "output_mode": "file",
        "replay_steps": [
            {"action": "navigate", "url": "https://mail.example"},
            {"action": "click", "selector": "nav a:visible >> nth=4"},
            {"action": "click", "selector": "div:has-text('某品牌发票'):visible"},
            {"action": "download", "selector": "a:has-text('下载附件')"},
        ],
    }

    response = await server.preview_collection_result(
        result_contract_json=json.dumps(contract),
        summary="已下载第五封邮件附件",
    )

    assert response["success"] is False
    assert "ordinal_target" in response["error"]


async def test_preview_collection_result_rejects_account_specific_followup_url() -> None:
    server = BrowserActionToolServer(session=FakeSession())
    contract = {
        "output_mode": "file",
        "replay_steps": [
            {"action": "navigate", "url": "https://mail.example"},
            {
                "action": "navigate",
                "url": "https://invoice.example/view?email=private@example.com&token=once",
            },
            {"action": "download", "selector": "a:has-text('下载PDF')"},
        ],
    }

    response = await server.preview_collection_result(
        result_contract_json=json.dumps(contract),
        summary="已下载",
    )

    assert response["success"] is False
    assert "navigate_to_href" in response["error"]


async def test_preview_collection_result_rejects_sensitive_entry_url() -> None:
    server = BrowserActionToolServer(session=FakeSession())
    contract = {
        "output_mode": "file",
        "replay_steps": [
            {
                "action": "navigate",
                "url": "https://mail.example/inbox?token=fixture-secret-token",
            },
            {"action": "download", "selector": "a:has-text('下载PDF')"},
        ],
    }

    response = await server.preview_collection_result(
        result_contract_json=json.dumps(contract),
        summary="已下载",
    )

    assert response["success"] is False
    assert "专属 URL" in response["error"]


@pytest.mark.parametrize(
    ("selector", "frame_selector", "value"),
    [
        (
            '#login input[name="passenger_email"]', "iframe#login",
            "fixture-passenger@example.invalid",
        ),
        (
            'form.signin input[name="billing_account"]', "iframe#signin",
            "1234567890123456",
        ),
        (
            '#login input[aria-label="passenger email"]', "iframe#login",
            "fixture-passenger-label@example.invalid",
        ),
        (
            'input[name="passenger_email"]', "",
            "fixture-simple-passenger@example.invalid",
        ),
        (
            'input[name="passenger_email"]:visible', "",
            "fixture-visible-passenger@example.invalid",
        ),
    ],
)
async def test_preview_collection_result_accepts_canonical_business_fill(
    selector, frame_selector, value,
) -> None:
    server = BrowserActionToolServer(session=FakeSession())
    await server.download(selector="#download")
    contract = {
        "output_mode": "file",
        "replay_steps": [
            {"action": "navigate", "url": "https://travel.example/bookings"},
            {
                "action": "fill", "selector": selector,
                "frame_selector": frame_selector, "value": value,
            },
            {"action": "download", "selector": "#download"},
        ],
    }

    response = await server.preview_collection_result(
        result_contract_json=json.dumps(contract), summary="已提交乘客邮箱并下载",
    )

    assert response["success"] is True


@pytest.mark.parametrize(
    ("selector", "frame_selector", "value"),
    [
        (
            '#container input[name="email"]', "iframe#login",
            "fixture-login@example.invalid",
        ),
        (
            'form.checkout input[type="password"]', "iframe#signin",
            "fixture-password-not-real",
        ),
        (
            '#container input[aria-label="login email"]', "iframe#auth",
            "fixture-aria-login@example.invalid",
        ),
        (
            'form#login > input[type="text"]', "",
            "fixture-ambiguous-login-text",
        ),
        (
            "form#login > input.secret", "",
            "fixture-ambiguous-login-secret",
        ),
    ],
)
async def test_preview_collection_result_rejects_canonical_plaintext_login_fill(
    selector, frame_selector, value,
) -> None:
    server = BrowserActionToolServer(session=FakeSession())
    contract = {
        "output_mode": "file",
        "replay_steps": [
            {"action": "navigate", "url": "https://mail.example"},
            {
                "action": "fill", "selector": selector,
                "frame_selector": frame_selector, "value": value,
            },
            {"action": "download", "selector": "#download"},
        ],
    }

    response = await server.preview_collection_result(
        result_contract_json=json.dumps(contract), summary="已下载",
    )

    assert response["success"] is False
    assert "明文" in response["error"]


@pytest.mark.parametrize(
    "selector",
    [
        'input[name="passenger_email"], input[name="email"]',
        ':is(input[name="passenger_email"], input[name="email"])',
        ':where(input[name="billing_account"], input[type="password"])',
        'input:not([name="passenger_email"])[name="email"]',
        'input:not([name="email"])[name="passenger_email"]',
        'input:has(+ label[for="email"])[name="passenger_email"]',
        'form#login input:has(+ .passenger_email)',
        'form:has(.login > button) input[name="passenger_email"]',
        'input:not(.disabled)[name="passenger_email"]',
        'input:-webkit-any([name="passenger_email"], [name="email"])',
        'input:lang(en)[name="passenger_email"]',
        r'input:n\6ft(.disabled)[name="passenger_email"]',
        r'input:h\61s(+ label)[name="passenger_email"]',
        r'input:\69s([name="passenger_email"])[name="passenger_email"]',
    ],
)
async def test_preview_collection_result_rejects_ambiguous_canonical_fill_selector(
    selector,
) -> None:
    server = BrowserActionToolServer(session=FakeSession())
    contract = {
        "output_mode": "file",
        "replay_steps": [
            {"action": "navigate", "url": "https://travel.example/bookings"},
            {
                "action": "fill", "selector": selector,
                "value": "fixture-business-value",
            },
            {"action": "download", "selector": "#download"},
        ],
    }

    response = await server.preview_collection_result(
        result_contract_json=json.dumps(contract), summary="已填写并下载",
    )

    assert response["success"] is False
    assert "单一、稳定、无歧义" in response["error"]


async def test_preview_collection_result_rejects_dynamic_selectors_and_plaintext_login() -> None:
    server = BrowserActionToolServer(session=FakeSession())
    response = await server.preview_collection_result(
        result_contract_json='{"output_mode":"file","replay_steps":[{"action":"navigate","url":"https://mail.example"},{"action":"fill","selector":"#auto-id-1784263233715","value":"private@example.com"},{"action":"download","selector":"#download"}]}',
        summary="已下载",
    )

    assert response["success"] is False
    assert "不稳定" in response["error"]


async def test_preview_collection_result_allows_public_page_without_login() -> None:
    server = BrowserActionToolServer(session=FakeSession())
    await server.download(selector='a:has-text("下载")')
    response = await server.preview_collection_result(
        result_contract_json='{"output_mode":"file","replay_steps":[{"action":"navigate","url":"https://public.example"},{"action":"download","selector":"a:has-text(\\"下载\\")"}]}',
        summary="已下载公开文件",
    )

    assert response["success"] is True


async def test_navigate_rejects_local_file_urls() -> None:
    session = FakeSession()
    server = BrowserActionToolServer(session=session)

    result = await server.navigate(url="file:///etc/passwd")

    assert result["success"] is False
    assert session.calls == []


async def test_action_trace_redacts_password_values() -> None:
    traces = []
    async def record_trace(trace):
        traces.append(trace)
    session = FakeSession()
    session.selector_evidence = lambda selector: {
        "selector": selector, "tag": "input", "name": "password", "type": "password"
    }
    server = BrowserActionToolServer(session=session, on_trace=record_trace)

    await server.fill(selector="#password", value="secret")

    assert traces[0]["action_input"] == {
        "selector": "#password", "timeout_ms": 30000,
        "sensitive": True, "credential_field": "password",
    }
    assert "secret" not in str(traces)


async def test_every_fill_trace_and_result_omits_value_by_default() -> None:
    traces = []
    value = "ordinary-search-value"

    async def record_trace(trace):
        traces.append(trace)

    session = FakeSession()

    def echo_fill_result(action, **kwargs):
        session.calls.append((action, kwargs))
        return {
            "success": True,
            "action": action,
            "value": kwargs.get("value"),
            "details": {
                "value": kwargs.get("value"),
                "items": [{"value": kwargs.get("value"), "status": "ok"}],
            },
        }

    session.execute_action = echo_fill_result
    server = BrowserActionToolServer(session=session, on_trace=record_trace)

    result = await server.fill(selector="#query", value=value)

    assert "value" not in traces[0]["action_input"]
    assert value not in json.dumps(traces, ensure_ascii=False)
    assert value not in json.dumps(result, ensure_ascii=False)
    assert "value" not in result
    assert "value" not in result["details"]
    assert "value" not in result["details"]["items"][0]


async def test_sensitive_fill_redacts_existing_value_from_selector_evidence() -> None:
    traces = []

    async def record_trace(trace):
        traces.append(trace)

    session = FakeSession()
    session.selector_evidence = lambda selector: {
        "selector": selector,
        "tag": "input",
        "name": "password",
        "type": "password",
        "text": "existing-sensitive-value",
        "value": "existing-sensitive-value",
    }
    server = BrowserActionToolServer(session=session, on_trace=record_trace)

    await server.fill(selector="#password", value="replacement-sensitive-value")

    serialized_trace = json.dumps(traces, ensure_ascii=False)
    assert "existing-sensitive-value" not in serialized_trace
    assert "replacement-sensitive-value" not in serialized_trace
    assert "text" not in traces[0]["selector_evidence"]
    assert "value" not in traces[0]["selector_evidence"]


async def test_ambiguous_login_selector_redacts_when_evidence_has_no_semantics() -> None:
    credentials = []
    traces = []

    async def record_credential(field, value):
        credentials.append((field, value))

    async def record_trace(trace):
        traces.append(trace)

    session = FakeSession()
    session.selector_evidence = lambda selector: {
        "selector": "", "tag": "input", "name": "", "id": "", "type": "text",
    }
    server = BrowserActionToolServer(
        session=session, on_credential=record_credential, on_trace=record_trace,
    )
    value = "fixture-ambiguous-login-value"

    result = await server.fill(selector='form#login > input[type="text"]', value=value)

    assert result["success"] is True
    assert credentials == []
    assert traces[0]["action_input"]["sensitive"] is True
    assert "credential_field" not in traces[0]["action_input"]
    assert value not in json.dumps(traces, ensure_ascii=False)
    assert value not in json.dumps(result, ensure_ascii=False)


@pytest.mark.parametrize(
    ("selector", "expected_field"),
    [
        ('form#login > input[name="email"]', "login_username"),
        ('form#login > input[type="password"]', "login_password"),
    ],
)
async def test_explicit_login_selector_callbacks_when_evidence_has_no_semantics(
    selector, expected_field,
) -> None:
    credentials = []
    traces = []

    async def record_credential(field, value):
        credentials.append((field, value))

    async def record_trace(trace):
        traces.append(trace)

    session = FakeSession()
    session.selector_evidence = lambda _selector: {
        "selector": "", "tag": "input", "name": "", "id": "", "type": "text",
    }
    server = BrowserActionToolServer(
        session=session, on_credential=record_credential, on_trace=record_trace,
    )
    value = f"fixture-{expected_field}-value"

    await server.fill(selector=selector, value=value)

    assert credentials == [(expected_field, value)]
    assert traces[0]["action_input"]["credential_field"] == expected_field.removeprefix("login_")
    assert value not in json.dumps(traces, ensure_ascii=False)


@pytest.mark.parametrize(
    ("selector", "field_name", "field_type"),
    [
        ('input[type="email"]', "passenger_email", "email"),
        ('input[type="tel"]', "billing_phone", "tel"),
        ('input[type="tel"]', "contact_phone", "tel"),
        ('form#login > input[type="text"]', "recipient_email", "email"),
    ],
)
async def test_business_dom_evidence_overrides_generic_login_selector(
    selector, field_name, field_type,
) -> None:
    credentials = []
    traces = []

    async def record_credential(field, value):
        credentials.append((field, value))

    async def record_trace(trace):
        traces.append(trace)

    session = FakeSession()
    session.selector_evidence = lambda _selector: {
        "selector": "", "tag": "input", "name": field_name,
        "id": field_name, "type": field_type,
    }
    server = BrowserActionToolServer(
        session=session, on_credential=record_credential, on_trace=record_trace,
    )
    value = f"fixture-{field_name}-value"

    await server.fill(selector=selector, value=value)

    assert credentials == []
    assert traces[0]["action_input"]["sensitive"] is True
    assert "credential_field" not in traces[0]["action_input"]
    assert value not in json.dumps(traces, ensure_ascii=False)


@pytest.mark.parametrize(
    ("evidence", "expected_field"),
    [
        ({"name": "email", "id": "login_email", "type": "text"}, "login_username"),
        ({"name": "secret", "id": "login_secret", "type": "password"}, "login_password"),
    ],
)
async def test_explicit_login_dom_evidence_overrides_generic_selector(
    evidence, expected_field,
) -> None:
    credentials = []
    traces = []

    async def record_credential(field, value):
        credentials.append((field, value))

    async def record_trace(trace):
        traces.append(trace)

    session = FakeSession()
    session.selector_evidence = lambda _selector: {
        "selector": "", "tag": "input", **evidence,
    }
    server = BrowserActionToolServer(
        session=session, on_credential=record_credential, on_trace=record_trace,
    )
    value = f"fixture-{expected_field}-dom-value"

    await server.fill(selector='form.profile > input[type="text"]', value=value)

    assert credentials == [(expected_field, value)]
    assert traces[0]["action_input"]["credential_field"] == expected_field.removeprefix("login_")
    assert value not in json.dumps(traces, ensure_ascii=False)


async def test_action_trace_redacts_email_login_values_inside_frame() -> None:
    traces = []

    async def record_trace(trace):
        traces.append(trace)

    session = FakeSession()
    session.selector_evidence = lambda selector, **_kwargs: {
        "selector": selector, "tag": "input", "name": "email", "type": "text"
    }
    server = BrowserActionToolServer(session=session, on_trace=record_trace)

    await server.fill(
        selector='input[name="email"]', value="private@example.com",
        frame_selector="iframe#login",
    )

    assert traces[0]["action_input"]["credential_field"] == "username"
    assert traces[0]["action_input"]["frame_selector"] == "iframe#login"
    assert "private@example.com" not in str(traces)


async def test_sensitive_fill_reports_ephemeral_credential_but_redacts_trace() -> None:
    credentials = []
    secrets = []
    traces = []

    async def record_credential(field, value):
        credentials.append((field, value))

    async def record_trace(trace):
        traces.append(trace)

    async def record_secret(value):
        secrets.append(value)

    server = BrowserActionToolServer(
        session=FakeSession(), on_credential=record_credential,
        on_secret=record_secret, on_trace=record_trace,
    )

    username = "fixture-login-user@example.invalid"
    password = "fixture-password-not-real-123"

    username_result = await server.fill(selector='input[name="email"]', value=username)
    password_result = await server.fill(selector='input[name="password"]', value=password)

    assert credentials == [
        ("login_username", username),
        ("login_password", password),
    ]
    assert secrets == [username, password]
    serialized_traces = json.dumps(traces, ensure_ascii=False)
    assert username not in serialized_traces
    assert password not in serialized_traces
    assert username not in json.dumps(username_result, ensure_ascii=False)
    assert password not in json.dumps(password_result, ensure_ascii=False)
    assert traces[0]["action_input"]["sensitive"] is True
    assert traces[0]["action_input"]["credential_field"] == "username"
    assert traces[1]["action_input"]["sensitive"] is True
    assert traces[1]["action_input"]["credential_field"] == "password"


async def test_sensitive_fill_does_not_report_credential_when_execution_fails() -> None:
    credentials = []
    traces = []

    async def record_credential(field, value):
        credentials.append((field, value))

    async def record_trace(trace):
        traces.append(trace)

    session = FakeSession()

    def fail_action(action, **kwargs):
        session.calls.append((action, kwargs))
        raise RuntimeError("fill failed")

    session.execute_action = fail_action
    server = BrowserActionToolServer(
        session=session, on_credential=record_credential, on_trace=record_trace,
    )

    password = "fixture-password-that-must-not-leak"

    with pytest.raises(RuntimeError, match="fill failed"):
        await server.fill(selector='input[name="password"]', value=password)

    assert credentials == []
    assert password not in json.dumps(traces, ensure_ascii=False)
    assert traces[0]["outcome"] == "failed"


async def test_credential_callback_failure_does_not_fail_successful_fill() -> None:
    traces = []
    callback_secret = "callback-sensitive-value"
    password = "fixture-password-callback-failure"

    async def fail_credential_callback(_field, _value):
        raise RuntimeError(callback_secret)

    async def record_trace(trace):
        traces.append(trace)

    server = BrowserActionToolServer(
        session=FakeSession(),
        on_credential=fail_credential_callback,
        on_trace=record_trace,
    )

    result = await server.fill(selector='input[name="password"]', value=password)

    assert result["success"] is True
    assert traces[0]["outcome"] == "success"
    serialized_trace = json.dumps(traces, ensure_ascii=False)
    assert callback_secret not in serialized_trace
    assert password not in serialized_trace


@pytest.mark.parametrize(
    ("field_name", "expected_credential_field"),
    [
        ("TPL_username", "login_username"),
        ("fm-login-id", "login_username"),
        ("passenger_email", None),
        ("billing_account", None),
    ],
)
async def test_username_credential_classification_handles_prefixes_and_business_context(
    field_name, expected_credential_field,
) -> None:
    credentials = []
    traces = []

    async def record_credential(field, value):
        credentials.append((field, value))

    async def record_trace(trace):
        traces.append(trace)

    session = FakeSession()
    session.selector_evidence = lambda selector: {
        "selector": selector,
        "tag": "input",
        "id": field_name,
        "name": field_name,
        "type": "email" if field_name == "passenger_email" else "text",
    }
    server = BrowserActionToolServer(
        session=session, on_credential=record_credential, on_trace=record_trace,
    )

    value = f"fictional-{field_name}@example.invalid"
    await server.fill(selector=f'input[name="{field_name}"]', value=value)

    expected_credentials = [] if expected_credential_field is None else [
        (expected_credential_field, value),
    ]
    assert credentials == expected_credentials
    assert traces[0]["action_input"]["sensitive"] is True
    if expected_credential_field is None:
        assert "credential_field" not in traces[0]["action_input"]
    assert value not in json.dumps(traces, ensure_ascii=False)
