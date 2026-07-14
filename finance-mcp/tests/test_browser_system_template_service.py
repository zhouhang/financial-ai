from browser_playbook.system_template_service import (
    build_task_name,
    instantiate_template,
    normalize_policy_override,
    safe_template_configuration,
)


TEMPLATE = {
    "template_key": "pdd.order",
    "version": 1,
    "platform_code": "pdd",
    "business_type": "order",
    "display_name": "拼多多订单",
    "task_name_suffix": "拼多多订单",
    "description": "按业务日期采集订单",
    "playbook_body": {
        "schema_version": "1.0",
        "params_schema": {
            "required": ["biz_date", "shop_name"],
            "properties": {
                "biz_date": {"type": "date", "format": "YYYY-MM-DD"},
                "shop_name": {"type": "string"},
            },
        },
        "steps": [],
    },
    "credential_schema": {
        "fields": [
            {"key": "username", "label": "登录账号", "type": "text", "required": True},
            {"key": "password", "label": "密码", "type": "password", "required": True},
        ]
    },
    "recommended_policy": {
        "mode": "browser_playbook",
        "date_param": "biz_date",
        "lookback_days": 15,
        "force_recollect": True,
        "schedule_policy": {
            "enabled": True,
            "schedule_type": "daily",
            "schedule_expr": "11:00",
            "ready_after": "11:00",
            "window_minutes": 120,
            "retry_until": "19:00",
            "priority": 50,
        },
    },
    "status": "published",
}


def test_build_task_name() -> None:
    assert build_task_name(" 万游 ", TEMPLATE) == "万游拼多多订单"


def test_safe_configuration_hides_playbook() -> None:
    result = safe_template_configuration(TEMPLATE)

    assert result["template_key"] == "pdd.order"
    assert result["credential_schema"] == TEMPLATE["credential_schema"]
    assert "playbook_body" not in result


def test_policy_override_is_normalized() -> None:
    result = normalize_policy_override(
        TEMPLATE,
        {
            "enabled": True,
            "lookback_days": 7,
            "force_recollect": False,
            "ready_after": "10:30",
            "window_minutes": 60,
            "retry_until": "18:30",
            "priority": 40,
        },
    )

    assert result["lookback_days"] == 7
    assert result["force_recollect"] is False
    assert result["schedule_policy"]["schedule_expr"] == "10:30"
    assert result["schedule_policy"]["priority"] == 40


def test_instantiation_keeps_credentials_out_of_snapshots() -> None:
    result = instantiate_template(
        template=TEMPLATE,
        shop_name="万游",
        policy_override={},
        handoff={
            "channel_config_id": "channel-1",
            "owner": {"identifier": "user-1", "display_name": "张三"},
        },
    )

    assert result["runtime_params"] == {"shop_name": "万游"}
    assert result["title"] == "万游拼多多订单"
    assert "credential_username" not in result
    assert "credential_password" not in result
    assert "playbook_body" not in result["template_snapshot"]
