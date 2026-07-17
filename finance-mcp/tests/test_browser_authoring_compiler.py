from browser_playbook.authoring_compiler import compile_playbook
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


def test_selector_ranking_prefers_test_id_and_stable_id():
    ranked = rank_selector_candidates({"test_id": "search", "id": "search-btn", "selector": "button:nth-of-type(8)"})
    assert ranked[:2] == ['[data-testid="search"]', "#search-btn"]


def test_compile_successful_trace_to_valid_playbook():
    traces = [
        {"outcome": "success", "action": "navigate", "action_input": {"url": "https://demo.example/orders"}},
        {"outcome": "failed", "action": "click", "action_input": {"selector": ".wrong"}},
        {"outcome": "success", "action": "click", "action_input": {"selector": ".search"}, "selector_evidence": {"test_id": "search"}},
        {"outcome": "success", "action": "paginate_capture_json", "action_input": {"capture_url_contains": "/api/orders", "results_path": "data.rows", "field_map": {"order_no": "orderNo", "biz_date": "date", "amount": "amount"}, "max_pages": 20}},
    ]
    body, summary = compile_playbook(session={"natural_language_goal": "采集订单"}, traces=traces, result_contract=_contract())
    assert body["steps"][1]["selector"] == '[data-testid="search"]'
    assert [step["action"] for step in body["steps"]] == ["navigate", "click", "paginate_capture_json"]
    assert summary["compiled_step_count"] == 3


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
