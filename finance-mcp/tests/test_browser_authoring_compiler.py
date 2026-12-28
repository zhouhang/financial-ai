import json

import pytest

from browser_playbook.authoring_compiler import compile_playbook
from browser_playbook.authoring_integrity import json_payload_digest
from browser_playbook.selector_ranking import rank_selector_candidates


def _contract():
    return {
        "title": "订单采集", "platform": "demo", "business_object": "order",
        "fields": [
            {"name": "order_no", "type": "string", "semantic_name": "订单号"},
            {"name": "biz_date", "type": "date", "semantic_name": "业务日期"},
            {"name": "amount", "type": "decimal", "semantic_name": "金额"},
        ],
        "item_key_fields": ["order_no"], "date_field": "biz_date", "amount_field": "amount",
    }


def assert_no_none(value):
    if isinstance(value, dict):
        for item in value.values():
            assert item is not None
            assert_no_none(item)
    elif isinstance(value, list):
        for item in value:
            assert item is not None
            assert_no_none(item)


def test_selector_ranking_prefers_test_id_and_stable_id():
    ranked = rank_selector_candidates({"test_id": "search", "id": "search-btn", "selector": "button:nth-of-type(8)"})
    assert ranked[:2] == ['[data-testid="search"]', "#search-btn"]


def test_selector_ranking_rejects_timestamp_ids_and_uses_name():
    ranked = rank_selector_candidates({
        "id": "auto-id-1784261699001", "tag": "input", "name": "email",
    })
    assert ranked[0] == 'input[name="email"]'


def test_selector_ranking_prefers_role_scoped_text_over_bare_container_text():
    ranked = rank_selector_candidates({
        "tag": "div", "role": "treeitem", "text": "收件箱",
    })

    assert ranked[:2] == [
        'div[role="treeitem"]:has-text("收件箱")',
        'div:has-text("收件箱")',
    ]


def test_compile_successful_trace_to_valid_playbook():
    contract = _contract()
    traces = [
        {"outcome": "success", "action": "navigate", "action_input": {"url": "https://demo.example/orders"}},
        {"outcome": "failed", "action": "click", "action_input": {"selector": ".wrong"}},
        {"outcome": "success", "action": "click", "action_input": {"selector": ".search"}, "selector_evidence": {"test_id": "search"}},
        {"outcome": "success", "action": "paginate_capture_json", "action_input": {"capture_url_contains": "/api/orders", "results_path": "data.rows", "field_map": {"order_no": "orderNo", "biz_date": "date", "amount": "amount"}, "max_pages": 20}},
    ]
    body, summary = compile_playbook(
        session={"natural_language_goal": "采集订单"},
        traces=traces,
        result_contract=contract,
    )
    assert body["steps"][1]["selector"] == '[data-testid="search"]'
    assert [step["action"] for step in body["steps"]] == ["navigate", "click", "paginate_capture_json"]
    assert summary["compiled_step_count"] == 3
    assert summary["result_contract_digest"] == json_payload_digest(contract)


def test_compile_rejects_bare_container_text_selector_in_canonical_steps():
    contract = {
        "output_mode": "file",
        "replay_steps": [
            {"action": "navigate", "url": "https://mail.example"},
            {"action": "click", "selector": 'div:has-text("收件箱"):visible'},
            {"action": "download", "selector": "#download"},
        ],
    }
    traces = [{
        "outcome": "success",
        "action": "download",
        "action_input": {"selector": "#download"},
    }]

    with pytest.raises(ValueError, match="祖先容器"):
        compile_playbook(session={}, traces=traces, result_contract=contract)


def test_compile_rejects_unexecuted_canonical_click():
    contract = {
        "output_mode": "file",
        "replay_steps": [
            {"action": "navigate", "url": "https://mail.example"},
            {"action": "click", "selector": "#unexecuted-attachment"},
            {"action": "download", "selector": "#download"},
        ],
    }
    traces = [{
        "outcome": "success", "action": "download",
        "action_input": {"selector": "#download"},
    }]

    with pytest.raises(ValueError, match="真实成功轨迹"):
        compile_playbook(session={}, traces=traces, result_contract=contract)


def test_compile_accepts_semantically_stabilized_canonical_click():
    contract = {
        "output_mode": "file",
        "replay_steps": [
            {"action": "navigate", "url": "https://mail.example"},
            {"action": "click", "selector": 'div[role="treeitem"]:has-text("收件箱")'},
            {"action": "download", "selector": "#download"},
        ],
    }
    traces = [
        {
            "outcome": "success", "action": "click",
            "action_input": {"selector": "#dynamic-inbox"},
            "selector_evidence": {"tag": "div", "role": "treeitem", "text": "收件箱"},
        },
        {
            "outcome": "success", "action": "download",
            "action_input": {"selector": "#download"},
        },
    ]

    body, _summary = compile_playbook(session={}, traces=traces, result_contract=contract)

    assert body["steps"][1]["selector"] == 'div[role="treeitem"]:has-text("收件箱")'


def test_compile_accepts_stable_frame_for_dynamic_mail_iframe():
    contract = {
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
    }
    traces = [
        {
            "outcome": "success",
            "action": "click",
            "action_input": {
                "selector": 'a:has-text("点击下载蓝票（PDF）")',
                "frame_selector": 'iframe[id="1785218115258_frameBody"]',
            },
            "selector_evidence": {"tag": "a", "text": "点击下载蓝票（PDF）"},
        },
        {
            "outcome": "success",
            "action": "save_current_document",
            "action_input": {},
        },
    ]

    body, _summary = compile_playbook(
        session={}, traces=traces, result_contract=contract,
    )

    assert body["steps"][1]["frame_selector"] == 'iframe[id$="_frameBody"]'


def test_compile_normalizes_common_column_type_aliases():
    contract = _contract()
    contract["fields"][2]["type"] = "number"
    body, _summary = compile_playbook(
        session={"natural_language_goal": "采集订单"},
        traces=[{
            "outcome": "success",
            "action": "paginate_capture_json",
            "action_input": {
                "capture_url_contains": "/orders",
                "results_path": "rows",
                "field_map": {
                    "order_no": "id",
                    "biz_date": "date",
                    "amount": "amount",
                },
            },
        }],
        result_contract=contract,
    )

    amount = next(
        column for column in body["output"]["columns"]
        if column["name"] == "amount"
    )
    assert amount["type"] == "decimal"


def test_compile_requires_collection_exit():
    try:
        compile_playbook(session={}, traces=[{"outcome": "success", "action": "navigate", "action_input": {"url": "https://demo.example"}}], result_contract=_contract())
    except ValueError as exc:
        assert "采集出口" in str(exc)
    else:
        raise AssertionError("expected compiler failure")


def test_compile_parameterizes_manual_login_without_secret_values():
    traces = [
        {"outcome": "success", "action": "navigate", "action_input": {"url": "https://demo.example/login"}},
        {"outcome": "success", "action": "fill", "action_input": {"sensitive": True, "credential_field": "username"}, "selector_evidence": {"id": "username"}},
        {"outcome": "success", "action": "fill", "action_input": {"sensitive": True, "credential_field": "password"}, "selector_evidence": {"id": "password"}},
        {"outcome": "success", "action": "click", "action_input": {}, "selector_evidence": {"test_id": "login"}},
        {"outcome": "success", "action": "paginate_capture_json", "action_input": {"capture_url_contains": "/orders", "results_path": "rows", "field_map": {"order_no": "id", "biz_date": "date", "amount": "amount"}}},
    ]
    body, _ = compile_playbook(session={}, traces=traces, result_contract=_contract())
    login = body["steps"][1]
    assert login["action"] == "login_if_needed"
    assert login["username_value_from"] == "params.login_username"
    assert login["password_value_from"] == "params.login_password"
    assert [step["action"] for step in body["steps"]] == [
        "navigate", "login_if_needed", "paginate_capture_json",
    ]
    assert "secret" not in str(body)


def test_compile_never_uses_credential_bearing_goal_as_template_title():
    username = "private-authoring-account"
    password = "private-authoring-password"
    contract = {
        "output_mode": "file",
        "platform": "mail",
        "business_object": "electronic_invoice_attachment",
        "replay_steps": [
            {"action": "navigate", "url": "https://mail.example"},
            {
                "action": "login_if_needed",
                "username_selector": "#username",
                "password_selector": "#password",
                "submit_selector": "#login",
                "post_login_wait_selector": "#inbox",
            },
            {"action": "download", "selector": "#download-attachment"},
        ],
    }
    body, _summary = compile_playbook(
        session={
            "natural_language_goal": (
                f"打开邮箱，用户名 {username}，密码 {password}，下载发票附件"
            ),
        },
        traces=[{
            "outcome": "success",
            "action": "download",
            "action_input": {"selector": "#download-attachment"},
        }],
        result_contract=contract,
    )

    serialized = json.dumps(body, ensure_ascii=False)
    assert username not in serialized
    assert password not in serialized
    assert body["title"] == "浏览器采集模板"


@pytest.mark.parametrize("field_name", ["passenger_email", "billing_account"])
def test_compile_rejects_redacted_business_fill_without_canonical_steps(field_name):
    traces = [
        {
            "outcome": "success",
            "action": "navigate",
            "action_input": {"url": "https://demo.example/orders"},
        },
        {
            "outcome": "success",
            "action": "fill",
            "action_input": {
                "selector": f'input[name="{field_name}"]',
                "sensitive": True,
            },
            "selector_evidence": {"tag": "input", "name": field_name},
        },
        {
            "outcome": "success",
            "action": "paginate_capture_json",
            "action_input": {
                "capture_url_contains": "/orders",
                "results_path": "rows",
                "field_map": {"order_no": "id", "biz_date": "date", "amount": "amount"},
            },
        },
    ]

    with pytest.raises(ValueError, match="脱敏表单字段无法从 trace 生成"):
        compile_playbook(session={}, traces=traces, result_contract=_contract())


def test_compile_keeps_explicit_business_fills_from_canonical_steps():
    traces = [
        {
            "outcome": "success",
            "action": "fill",
            "action_input": {"selector": 'input[name="passenger_email"]', "sensitive": True},
        },
        {
            "outcome": "success",
            "action": "paginate_capture_json",
            "action_input": {
                "capture_url_contains": "/orders",
                "results_path": "rows",
                "field_map": {"order_no": "id", "biz_date": "date", "amount": "amount"},
            },
        },
    ]
    contract = {
        **_contract(),
        "replay_steps": [
            {"action": "navigate", "url": "https://demo.example/orders"},
            {
                "action": "fill",
                "selector": 'input[name="passenger_email"]',
                "value": "fixture-passenger@example.invalid",
            },
            {
                "action": "fill",
                "selector": 'input[name="billing_account"]',
                "value": "fixture-billing-account",
            },
            {
                "action": "paginate_capture_json",
                "capture_url_contains": "/orders",
                "results_path": "rows",
                "field_map": {"order_no": "id", "biz_date": "date", "amount": "amount"},
            },
        ],
    }

    body, summary = compile_playbook(session={}, traces=traces, result_contract=contract)

    fills = [step for step in body["steps"] if step["action"] == "fill"]
    assert [(step["selector"], step["value"]) for step in fills] == [
        ('input[name="passenger_email"]', "fixture-passenger@example.invalid"),
        ('input[name="billing_account"]', "fixture-billing-account"),
    ]
    assert summary["source"] == "replay_steps"


def test_compile_download_only_trace_to_file_output_playbook():
    traces = [
        {"outcome": "success", "action": "navigate", "action_input": {"url": "https://mail.example/inbox"}},
        {
            "outcome": "success",
            "action": "click",
            "action_input": {"selector": 'a:has-text("电子发票")'},
        },
        {
            "outcome": "success",
            "action": "download",
            "action_input": {"selector": "#download-pdf"},
        },
    ]
    body, summary = compile_playbook(
        session={"natural_language_goal": "下载最新电子发票附件"},
        traces=traces,
        result_contract={
            "output_mode": "file",
            "title": "电子发票附件",
            "platform": "mail",
            "business_object": "electronic_invoice_attachment",
        },
    )

    assert [step["action"] for step in body["steps"]] == ["navigate", "click", "download"]
    assert body["output"]["item_key_fields"] == ["file_name"]
    assert {column["name"] for column in body["output"]["columns"]} == {
        "file_name", "biz_date", "file_size",
    }
    assert body["quality_gate"]["date_field"] == "biz_date"
    assert body["quality_gate"]["amount_field"] == "file_size"
    assert summary["output_mode"] == "file"


def test_compile_saved_current_document_to_file_output_playbook():
    contract = {
        "output_mode": "file",
        "title": "电子发票附件",
        "replay_steps": [
            {"action": "navigate", "url": "https://mail.example"},
            {
                "action": "navigate_to_href",
                "selector": 'a:has-text("下载PDF")',
            },
            {"action": "save_current_document"},
        ],
    }
    body, summary = compile_playbook(
        session={"natural_language_goal": "下载电子发票附件"},
        traces=[
            {
                "outcome": "success",
                "action": "navigate_to_href",
                "action_input": {"selector": 'a:has-text("下载PDF")'},
            },
            {
                "outcome": "success",
                "action": "save_current_document",
                "action_input": {"timeout_ms": 15_000},
            },
        ],
        result_contract=contract,
    )

    assert [step["action"] for step in body["steps"]] == [
        "navigate",
        "navigate_to_href",
        "save_current_document",
    ]
    assert summary["output_mode"] == "file"


def test_compile_omits_optional_none_fields():
    body, _ = compile_playbook(
        session={},
        traces=[{
            "outcome": "success",
            "action": "download",
            "action_input": {"selector": 'a:has-text("下载")'},
        }],
        result_contract={
            "output_mode": "file",
            "replay_steps": [
                {"action": "navigate", "url": "https://mail.example"},
                {"action": "download", "selector": 'a:has-text("下载")'},
            ],
        },
    )

    assert_no_none(body)


def test_compile_prefers_canonical_replay_steps_over_superseded_traces():
    traces = [
        {"outcome": "success", "action": "navigate", "action_input": {"url": "https://mail.example"}},
        {"outcome": "success", "action": "click", "action_input": {"selector": "#old-fifth-mail"}},
        {"outcome": "success", "action": "download", "action_input": {"selector": "#old-download"}},
        {
            "outcome": "success",
            "action": "press",
            "action_input": {
                "selector": 'input[aria-label="支持邮件全文搜索"]',
                "key": "Enter",
            },
        },
        {
            "outcome": "success",
            "action": "click",
            "action_input": {"selector": 'div[role="link"]:has-text("发票")'},
        },
        {
            "outcome": "success",
            "action": "navigate_to_href",
            "action_input": {
                "frame_selector": 'iframe[id$="_frameBody"]',
                "selector": 'a:has-text("下载发票")',
            },
        },
        {
            "outcome": "success",
            "action": "click",
            "action_input": {"selector": 'button:has-text("继续前往")'},
        },
        {
            "outcome": "success",
            "action": "download",
            "action_input": {"selector": 'a:has-text("下载PDF文件")'},
        },
    ]
    replay_steps = [
        {"action": "navigate", "url": "https://mail.example"},
        {
            "action": "login_if_needed",
            "frame_selector": 'iframe[id^="x-URS-iframe"]',
            "username_selector": 'input[name="email"]',
            "password_selector": 'input[name="password"]',
            "submit_selector": "#dologin",
        },
        {"action": "fill", "selector": 'input[aria-label="支持邮件全文搜索"]', "value": "发票"},
        {"action": "press", "selector": 'input[aria-label="支持邮件全文搜索"]', "key": "Enter"},
        {"action": "click", "selector": 'div[role="link"]:has-text("发票")'},
        {
            "action": "navigate_to_href",
            "frame_selector": 'iframe[id$="_frameBody"]',
            "selector": 'a:has-text("下载发票")',
        },
        {"action": "click_if_present", "selector": 'button:has-text("继续前往")'},
        {"action": "download", "selector": 'a:has-text("下载PDF文件")'},
    ]
    body, summary = compile_playbook(
        session={"natural_language_goal": "下载最新电子发票"},
        traces=traces,
        result_contract={
            "output_mode": "file", "title": "最新电子发票", "replay_steps": replay_steps,
        },
    )

    assert [step["action"] for step in body["steps"]] == [step["action"] for step in replay_steps]
    assert body["steps"][1]["frame_selector"] == 'iframe[id^="x-URS-iframe"]'
    assert body["steps"][1]["username_value_from"] == "params.login_username"
    assert body["steps"][3]["key"] == "Enter"
    assert "#old-fifth-mail" not in str(body)
    assert summary["source"] == "replay_steps"
    assert {"login_username", "login_password"}.issubset(body["params_schema"]["required"])


def test_compile_rejects_collection_exit_with_unverified_parameters():
    with pytest.raises(ValueError, match="真实成功轨迹参数不一致"):
        compile_playbook(
            session={},
            traces=[{
                "outcome": "success",
                "action": "parse_table",
                "action_input": {
                    "selector": "#different-orders",
                    "field_map": {
                        "order_no": "订单号",
                        "biz_date": "业务日期",
                        "amount": "金额",
                    },
                },
            }],
            result_contract={
                **_contract(),
                "replay_steps": [
                    {"action": "navigate", "url": "https://demo.example/orders"},
                    {
                        "action": "parse_table",
                        "selector": "#orders",
                        "field_map": {
                            "order_no": "订单号",
                            "biz_date": "业务日期",
                            "amount": "金额",
                        },
                    },
                ],
            },
        )


@pytest.mark.parametrize(
    "private_url",
    [
        "https://mail.example/read?sid=private",
        "https://invoice.example/view?email=private@example.com&token=once",
    ],
)
def test_compile_rejects_account_specific_replay_url(private_url):
    try:
        compile_playbook(
            session={}, traces=[],
            result_contract={
                "output_mode": "file",
                "replay_steps": [
                    {"action": "navigate", "url": "https://mail.example"},
                    {"action": "navigate", "url": private_url},
                    {"action": "download", "selector": 'a:has-text("下载")'},
                ],
            },
        )
    except ValueError as exc:
        assert "专属 URL" in str(exc)
    else:
        raise AssertionError("expected compiler failure")


def test_compile_requires_positional_selector_for_ordinal_goal():
    contract = {
        "output_mode": "file",
        "replay_steps": [
            {"action": "navigate", "url": "https://mail.example"},
            {"action": "click", "selector": "div:has-text('某品牌发票'):visible"},
            {"action": "download", "selector": "a:has-text('下载附件')"},
        ],
    }

    with pytest.raises(ValueError, match=">> nth=4"):
        compile_playbook(
            session={"natural_language_goal": "打开第五封邮件并下载附件"},
            traces=[],
            result_contract=contract,
        )

    contract["replay_steps"][1]["selector"] = (
        "div[role='listitem']:visible >> nth=4"
    )
    contract["replay_steps"][1]["ordinal_target"] = True
    traces = [
        {
            "action": "click",
            "action_input": {
                "selector": "div[role='listitem']:visible >> nth=4",
            },
            "outcome": "success",
        },
        {
            "action": "download",
            "action_input": {"selector": "a:has-text('下载附件')"},
            "outcome": "success",
        },
    ]
    body, _summary = compile_playbook(
        session={"natural_language_goal": "打开第五封邮件并下载附件"},
        traces=traces,
        result_contract=contract,
    )
    assert body["steps"][1]["selector"].endswith(">> nth=4")
    assert "ordinal_target" not in body["steps"][1]


def test_compile_rejects_nth_on_unrelated_step_for_ordinal_goal():
    contract = {
        "output_mode": "file",
        "replay_steps": [
            {"action": "navigate", "url": "https://mail.example"},
            {"action": "click", "selector": "nav a:visible >> nth=4"},
            {"action": "click", "selector": "div:has-text('某品牌发票'):visible"},
            {"action": "download", "selector": "a:has-text('下载附件')"},
        ],
    }

    with pytest.raises(ValueError, match="ordinal_target"):
        compile_playbook(
            session={"natural_language_goal": "打开第五封邮件并下载附件"},
            traces=[],
            result_contract=contract,
        )


def test_compile_rejects_self_declared_sidebar_ordinal_before_later_selection():
    contract = {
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
    }
    traces = [
        {"action": step["action"], "action_input": {
            "selector": step.get("selector", ""),
        }, "outcome": "success"}
        for step in contract["replay_steps"][1:]
    ]

    with pytest.raises(ValueError, match="再次选择"):
        compile_playbook(
            session={"natural_language_goal": "打开第五封邮件并下载附件"},
            traces=traces,
            result_contract=contract,
        )


def test_compile_rejects_sensitive_entry_url():
    with pytest.raises(ValueError, match="专属 URL"):
        compile_playbook(
            session={},
            traces=[],
            result_contract={
                "output_mode": "file",
                "replay_steps": [
                    {
                        "action": "navigate",
                        "url": "https://mail.example/inbox?token=fixture-secret-token",
                    },
                    {"action": "download", "selector": 'a:has-text("下载")'},
                ],
            },
        )
