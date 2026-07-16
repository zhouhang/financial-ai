import pytest

from browser_playbook.authoring_models import normalize_create_command, safe_session


def test_create_command_requires_goal() -> None:
    with pytest.raises(ValueError, match="自然语言目标不能为空"):
        normalize_create_command({"natural_language_goal": "  "})


def test_regenerate_requires_template_version_identity() -> None:
    with pytest.raises(ValueError, match="重新生成模板时必须提供"):
        normalize_create_command(
            {"mode": "regenerate", "natural_language_goal": "修复订单采集"}
        )


def test_create_command_normalizes_fields() -> None:
    command = normalize_create_command(
        {
            "natural_language_goal": " 采集订单 ",
            "mode": "CREATE",
            "browser_profile_reference": " profile-1 ",
        }
    )
    assert command["natural_language_goal"] == "采集订单"
    assert command["mode"] == "create"
    assert command["browser_profile_reference"] == "profile-1"


def test_safe_session_never_returns_secret_fields() -> None:
    result = safe_session(
        {
            "id": "s1",
            "natural_language_goal": "采集订单",
            "password": "secret",
            "cookie": "session=secret",
        }
    )
    assert result["id"] == "s1"
    assert "password" not in result
    assert "cookie" not in result
