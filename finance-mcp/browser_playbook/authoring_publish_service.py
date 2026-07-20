from __future__ import annotations

import json
import logging
import re
from collections.abc import Iterator
from typing import Any
from urllib.parse import parse_qsl, urlparse

import psycopg2.extras

from auth import db as auth_db
from browser_playbook.authoring_integrity import json_payload_digest
from browser_playbook.authoring_validation_policy import (
    evaluate_validation_readiness,
    required_sample_count,
)

logger = logging.getLogger(__name__)

UNSAFE_PERSISTENCE_ERROR = "内容包含禁止持久化的凭证信息"
_SENSITIVE_KEY_SUBSTRINGS = (
    "password",
    "passwd",
    "pwd",
    "secret",
    "token",
    "cookie",
    "authorization",
    "apikey",
    "accesskey",
    "username",
    "loginusername",
    "loginpassword",
    "credential",
    "verification",
    "otp",
)
_SENSITIVE_SELECTOR_TOKENS = {
    "password",
    "passwd",
    "pwd",
    "secret",
    "token",
    "cookie",
    "authorization",
    "username",
    "credential",
    "verification",
    "otp",
    "passcode",
}
_SENSITIVE_SELECTOR_COMPOUNDS = {
    "apikey",
    "accesskey",
    "loginusername",
    "loginpassword",
    "onetimecode",
}
_LOGIN_REFERENCES = {
    "usernamevaluefrom": "params.login_username",
    "passwordvaluefrom": "params.login_password",
}
_CREDENTIAL_FIELD_NAMES = {
    "username",
    "password",
    "passwd",
    "pwd",
    "secret",
    "token",
    "cookie",
    "authorization",
    "apikey",
    "accesskey",
    "verification",
    "verificationcode",
    "otp",
}
_EXPLICIT_CREDENTIAL_TEXT_PATTERNS = (
    re.compile(
        r"(?i)(?:(?<![A-Za-z0-9_])(?:login[_ -]?username|login[_ -]?password|"
        r"username|account|email|password|passwd|pwd)(?![A-Za-z0-9_])|"
        r"登录用户名|登录密码|用户名|账号|邮箱|密码)"
        r"\s*(?:\bis\b|[是为]|[:：=])\s*"
        r"(?!\[REDACTED\]|\[已脱敏\])[^\s,，。;；]+"
    ),
    re.compile(
        r"(?:登录用户名|登录密码|用户名|账号|邮箱|密码)"
        r"(?:(?=[!-~]*[0-9@])[!-~]+|"
        r"[A-Za-z][A-Za-z0-9._%+@-]*)"
        r"(?=$|[\s,，。;；!?！？])",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?:^|[\n,，。;；!?！？])\s*"
        r"(?:登录用户名|用户名|用户账号|登录名|登录账号|账号|帐号)"
        r"(?!(?:字段|输入框|设置|页面|规则|策略|说明))"
        r"(?=[^\s,，。;；!?！？]*[\u3400-\u9fff])"
        r"[\u3400-\u9fffA-Za-z0-9._%+@#$^&*()~=-]{1,64}"
        r"(?=$|[\s,，。;；!?！？])",
    ),
    re.compile(
        r"(?:^|[\n,，。;；!?！？])\s*(?:登录密码|密码|口令)"
        r"(?!(?:字段|输入框|设置|页面|规则|策略|说明))"
        r"(?=[^\s,，。;；!?！？]*[\u3400-\u9fff])"
        r"[\u3400-\u9fffA-Za-z0-9._%+@#$^&*()~=-]{2,128}"
        r"(?=$|[\s,，。;；!?！？])",
    ),
)
_SENSITIVE_URL_QUERY_KEYS = {
    "sid", "session", "session_id", "token", "access_token", "refresh_token",
    "mail_id", "message_id", "username", "email", "account", "password",
}
_UPGRADE_ERROR = {
    "code": "TASK_UPGRADE_FAILED",
    "message": "task upgrade failed",
}
_UPGRADE_PARTIAL_ERROR = {
    "code": "TASK_UPGRADE_PARTIAL_FAILED",
    "message": "task upgrade partially failed",
}


class _TemplateKeyChanged(RuntimeError):
    def __init__(self, template_key: str) -> None:
        super().__init__("template key changed while waiting for publish lock")
        self.template_key = template_key


def _normalized_parts(value: Any) -> tuple[str, ...]:
    expanded = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", str(value or ""))
    return tuple(re.findall(r"[a-z0-9]+", expanded.lower()))


def _compact(value: Any) -> str:
    return "".join(_normalized_parts(value))


def _is_sensitive_key(value: Any) -> bool:
    compact = _compact(value)
    return bool(compact) and any(marker in compact for marker in _SENSITIVE_KEY_SUBSTRINGS)


def _is_safe_schema_property(path: tuple[str, ...], key: str, value: Any) -> bool:
    if path[-2:] != ("paramsschema", "properties"):
        return False
    if key not in {"loginusername", "loginpassword"} or not isinstance(value, dict):
        return False
    field_names = {_compact(field) for field in value}
    return field_names <= {"type", "format"} and value.get("type") == "string"


def _is_safe_sensitive_metadata_key(
    *, key: Any, value: Any, path: tuple[str, ...]
) -> bool:
    parts = _normalized_parts(key)
    compact = "".join(parts)
    if parts and parts[-1] in {"selector", "selectors"}:
        return True
    if value is None and compact in {"usernamevalue", "passwordvalue", *_LOGIN_REFERENCES}:
        return True
    if compact in _LOGIN_REFERENCES:
        return value == _LOGIN_REFERENCES[compact]
    if compact == "credentialfield":
        return _compact(value) in _CREDENTIAL_FIELD_NAMES
    if compact == "riskverification":
        return path[-1:] == ("failuremapping",) and (
            value is None or value == "RISK_VERIFICATION"
        )
    return _is_safe_schema_property(path, compact, value)


def _contains_unsafe_key(value: Any, path: tuple[str, ...] = ()) -> bool:
    if isinstance(value, dict):
        for raw_key, item in value.items():
            key = _compact(raw_key)
            if _is_sensitive_key(raw_key) and not _is_safe_sensitive_metadata_key(
                key=raw_key,
                value=item,
                path=path,
            ):
                return True
            if _contains_unsafe_key(item, (*path, key)):
                return True
    elif isinstance(value, (list, tuple, set, frozenset)):
        return any(_contains_unsafe_key(item, path) for item in value)
    return False


def _iter_items(value: Any) -> Iterator[tuple[Any, Any]]:
    if isinstance(value, dict):
        for key, item in value.items():
            yield key, item
            yield from _iter_items(item)
    elif isinstance(value, (list, tuple, set, frozenset)):
        for item in value:
            yield from _iter_items(item)


def _iter_mappings(value: Any) -> Iterator[dict[str, Any]]:
    if isinstance(value, dict):
        yield value
        for item in value.values():
            yield from _iter_mappings(item)
    elif isinstance(value, (list, tuple, set, frozenset)):
        for item in value:
            yield from _iter_mappings(item)


def _iter_strings(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _iter_strings(item)
    elif isinstance(value, (list, tuple, set, frozenset)):
        for item in value:
            yield from _iter_strings(item)


def _selector_text_is_sensitive(value: Any) -> bool:
    for text in _iter_strings(value):
        parts = _normalized_parts(text)
        compact = "".join(parts)
        if set(parts) & _SENSITIVE_SELECTOR_TOKENS:
            return True
        if any(marker in compact for marker in _SENSITIVE_SELECTOR_COMPOUNDS):
            return True
    return False


def _contains_explicit_credential_text(value: Any) -> bool:
    return any(
        pattern.search(text)
        for text in _iter_strings(value)
        for pattern in _EXPLICIT_CREDENTIAL_TEXT_PATTERNS
    )


def _contains_sensitive_url(value: Any) -> bool:
    for text in _iter_strings(value):
        parsed = urlparse(text.strip())
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            continue
        query_keys = {
            key.lower()
            for key, _value in parse_qsl(parsed.query, keep_blank_values=True)
        }
        fragment_query = parsed.fragment.split("?", 1)[-1]
        fragment_keys = {
            key.lower()
            for key, _value in parse_qsl(fragment_query, keep_blank_values=True)
        }
        if (
            parsed.username is not None
            or parsed.password is not None
            or query_keys & _SENSITIVE_URL_QUERY_KEYS
            or fragment_keys & _SENSITIVE_URL_QUERY_KEYS
        ):
            return True
    return False


def _has_sensitive_selector(value: dict[str, Any]) -> bool:
    for raw_key, item in _iter_items(value):
        parts = _normalized_parts(raw_key)
        compact = "".join(parts)
        if parts and parts[-1] in {"selector", "selectors"}:
            if _is_sensitive_key(raw_key) or _selector_text_is_sensitive(item):
                return True
        elif compact == "selectorevidence" and _selector_text_is_sensitive(item):
            return True
    return False


def _literal_value_present(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, tuple, dict, set, frozenset)):
        return bool(value)
    return True


def _contains_literal_input(value: dict[str, Any]) -> bool:
    for raw_key, item in _iter_items(value):
        parts = _normalized_parts(raw_key)
        compact = "".join(parts)
        is_literal_field = compact in {"value", "text", "usernamevalue", "passwordvalue"}
        if not is_literal_field and parts and parts[-1] in {"value", "text"}:
            is_literal_field = not ({"selector", "from", "contains"} & set(parts))
        if is_literal_field and _literal_value_present(item):
            return True
    return False


def _login_references_are_safe(value: dict[str, Any]) -> bool:
    for raw_key, item in _iter_items(value):
        compact = _compact(raw_key)
        if compact.endswith("valuefrom") and compact not in _LOGIN_REFERENCES:
            return False
        if compact in _LOGIN_REFERENCES and item != _LOGIN_REFERENCES[compact]:
            return False
    return True


def _direct_values(value: dict[str, Any], field_name: str) -> list[Any]:
    return [item for key, item in value.items() if _compact(key) == field_name]


def _nested_values(value: dict[str, Any], field_name: str) -> list[Any]:
    return [item for key, item in _iter_items(value) if _compact(key) == field_name]


def _has_credential_context(value: dict[str, Any], actions: list[str]) -> bool:
    if any(
        action in {"login", "loginifneeded"}
        or any(marker in action for marker in _SENSITIVE_KEY_SUBSTRINGS)
        for action in actions
    ):
        return True
    if _nested_values(value, "credentialfield"):
        return True
    if any(
        item is True or str(item).strip().lower() in {"1", "true", "yes"}
        for item in _nested_values(value, "sensitive")
    ):
        return True
    return _has_sensitive_selector(value)


def _contains_unsafe_action_structure(value: Any) -> bool:
    for mapping in _iter_mappings(value):
        actions = [_compact(item) for item in _direct_values(mapping, "action")]
        parts_by_key = [_normalized_parts(key) for key in mapping]
        is_action_scope = bool(actions) or any(
            parts and parts[-1] in {"selector", "selectors"} for parts in parts_by_key
        ) or any(
            _compact(key) in {"credentialfield", "selectorevidence", "sensitive"}
            for key in mapping
        )
        if is_action_scope:
            login_action = any(action in {"login", "loginifneeded"} for action in actions)
            if login_action and not _login_references_are_safe(mapping):
                return True
            if _has_credential_context(mapping, actions) and _contains_literal_input(mapping):
                return True
    return False


def validate_persisted_authoring_payload(value: Any) -> None:
    if _contains_unsafe_key(value):
        logger.warning("拒绝持久化浏览器模板制作内容 reason=sensitive_key")
        raise ValueError(UNSAFE_PERSISTENCE_ERROR)
    if _contains_unsafe_action_structure(value):
        logger.warning("拒绝持久化浏览器模板制作内容 reason=sensitive_action_literal")
        raise ValueError(UNSAFE_PERSISTENCE_ERROR)
    if _contains_explicit_credential_text(value):
        logger.warning("拒绝持久化浏览器模板制作内容 reason=credential_assignment_text")
        raise ValueError(UNSAFE_PERSISTENCE_ERROR)
    if _contains_sensitive_url(value):
        logger.warning("拒绝持久化浏览器模板制作内容 reason=sensitive_url")
        raise ValueError(UNSAFE_PERSISTENCE_ERROR)


def _validate_template_authoring_payload(template: dict[str, Any]) -> None:
    validate_persisted_authoring_payload(
        {
            "playbook_body": template.get("playbook_body") or {},
            "result_contract": template.get("result_contract") or {},
            "generation_summary": template.get("generation_summary") or {},
        }
    )


def _template_key(playbook_id: str) -> str:
    value = re.sub(r"[^a-z0-9_-]+", "-", str(playbook_id or "").lower()).strip("-")
    if not value:
        raise ValueError("Playbook 缺少可用的 playbook_id")
    return value[:128]


def _verification(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, dict) else {}


def _upgrade_batch_summary(batch: dict[str, Any]) -> dict[str, Any]:
    allowed = (
        "id",
        "status",
        "operation",
        "from_version",
        "to_version",
        "total_count",
        "success_count",
        "failure_count",
    )
    return {key: batch[key] for key in allowed if key in batch}


def _decorate_upgrade_result(template: dict[str, Any]) -> dict[str, Any]:
    normalized = auth_db._normalize_record(dict(template))  # noqa: SLF001
    verification = _verification(normalized.get("verification_result"))
    normalized["upgrade_status"] = verification.get("upgrade_status") or "not_required"
    if verification.get("upgrade_batch"):
        normalized["upgrade_batch"] = verification["upgrade_batch"]
    if verification.get("upgrade_error"):
        normalized["upgrade_error"] = verification["upgrade_error"]
    return normalized


def _update_upgrade_verification(
    conn,
    *,
    template: dict[str, Any],
    verification: dict[str, Any],
) -> dict[str, Any]:
    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute(
            "UPDATE browser_collection_system_templates SET verification_result=%s::jsonb "
            "WHERE template_key=%s AND version=%s RETURNING *",
            (
                json.dumps(verification, ensure_ascii=False),
                template["template_key"],
                int(template["version"]),
            ),
        )
        updated = cur.fetchone()
        if not updated:
            raise ValueError("已发布模板记录不存在")
    conn.commit()
    return dict(updated)


def _complete_upgrade_locked(conn, *, template: dict[str, Any], created_by: str | None) -> dict[str, Any]:
    _validate_template_authoring_payload(template)
    verification = _verification(template.get("verification_result"))
    parent_version = template.get("parent_version")
    if not parent_version:
        if verification.get("upgrade_status") != "not_required":
            verification["upgrade_status"] = "not_required"
            verification.pop("upgrade_error", None)
            verification.pop("upgrade_batch", None)
            template = _update_upgrade_verification(
                conn,
                template=template,
                verification=verification,
            )
        return _decorate_upgrade_result(template)
    if verification.get("upgrade_status") == "completed":
        return _decorate_upgrade_result(template)

    from browser_playbook.template_lifecycle_service import upgrade_tasks

    try:
        batch = upgrade_tasks(
            template_key=str(template["template_key"]),
            from_version=int(parent_version),
            to_version=int(template["version"]),
            initiated_by=created_by,
        )
    except Exception:
        logger.exception(
            "browser template task upgrade failed template_key=%s version=%s",
            template["template_key"],
            template["version"],
        )
        verification["upgrade_status"] = "failed"
        verification["upgrade_error"] = dict(_UPGRADE_ERROR)
        verification.pop("upgrade_batch", None)
    else:
        batch_data = dict(batch or {})
        verification["upgrade_batch"] = _upgrade_batch_summary(batch_data)
        try:
            failure_count = int(batch_data.get("failure_count"))
        except (TypeError, ValueError):
            failure_count = -1
        if batch_data.get("status") == "completed" and failure_count == 0:
            verification["upgrade_status"] = "completed"
            verification.pop("upgrade_error", None)
        else:
            verification["upgrade_status"] = "failed"
            verification["upgrade_error"] = dict(_UPGRADE_PARTIAL_ERROR)
    template = _update_upgrade_verification(
        conn,
        template=template,
        verification=verification,
    )
    return _decorate_upgrade_result(template)


def _resolve_template_key(cur, session_id: str) -> str:
    cur.execute("SELECT * FROM browser_template_authoring_sessions WHERE id=%s", (session_id,))
    session = cur.fetchone()
    if not session:
        raise ValueError("模板制作会话不存在")
    if session.get("status") == "published":
        key = str(session.get("template_key") or "")
        if not key:
            raise ValueError("已发布模板缺少 template_key")
        return key
    if session.get("status") != "ready_to_publish":
        raise ValueError("模板尚未达到可发布状态")
    cur.execute(
        "SELECT * FROM browser_template_authoring_drafts "
        "WHERE session_id=%s ORDER BY revision DESC LIMIT 1",
        (session_id,),
    )
    draft = cur.fetchone()
    if not draft:
        raise ValueError("尚未生成 Playbook 草稿")
    body = draft.get("playbook_body") or {}
    validate_persisted_authoring_payload({"playbook_body": body})
    return _template_key(body.get("playbook_id"))


def _recover_previous_published_locked(
    conn,
    *,
    template_key: str,
    created_by: str | None,
) -> None:
    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute(
            "SELECT * FROM browser_collection_system_templates "
            "WHERE template_key=%s AND status='published' "
            "ORDER BY version DESC LIMIT 1",
            (template_key,),
        )
        previous = cur.fetchone()
    if not previous:
        return
    recovered = _complete_upgrade_locked(
        conn,
        template=dict(previous),
        created_by=created_by,
    )
    if recovered.get("upgrade_status") not in {"completed", "not_required"}:
        raise ValueError("前一模板版本任务升级尚未完成")


def _publish_or_load_locked(
    conn,
    *,
    session_id: str,
    created_by: str | None,
    expected_template_key: str,
) -> dict[str, Any]:
    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute(
            "SELECT * FROM browser_template_authoring_sessions WHERE id=%s",
            (session_id,),
        )
        current_session = cur.fetchone()
        if not current_session:
            raise ValueError("模板制作会话不存在")
        if current_session.get("status") == "published":
            template_key = str(current_session.get("template_key") or "")
            if template_key != expected_template_key:
                raise _TemplateKeyChanged(template_key)
            published_version = int(current_session.get("published_template_version") or 0)
            cur.execute(
                "SELECT * FROM browser_collection_system_templates "
                "WHERE authoring_session_id=%s AND template_key=%s AND version=%s LIMIT 1",
                (session_id, template_key, published_version),
            )
            published = cur.fetchone()
            if not published:
                raise ValueError("已发布模板记录不存在")
            _validate_template_authoring_payload(dict(published))
            conn.commit()
            return dict(published)
    _recover_previous_published_locked(
        conn,
        template_key=expected_template_key,
        created_by=created_by,
    )
    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute(
            "SELECT * FROM browser_template_authoring_sessions WHERE id=%s FOR UPDATE",
            (session_id,),
        )
        session = cur.fetchone()
        if not session:
            raise ValueError("模板制作会话不存在")
        if session.get("status") == "published":
            template_key = str(session.get("template_key") or "")
            if template_key != expected_template_key:
                raise _TemplateKeyChanged(template_key)
            published_version = int(session.get("published_template_version") or 0)
            cur.execute(
                "SELECT * FROM browser_collection_system_templates "
                "WHERE authoring_session_id=%s AND template_key=%s AND version=%s LIMIT 1",
                (session_id, template_key, published_version),
            )
            published = cur.fetchone()
            if not published:
                raise ValueError("已发布模板记录不存在")
            _validate_template_authoring_payload(dict(published))
            conn.commit()
            return dict(published)
        if session.get("status") != "ready_to_publish":
            raise ValueError("模板尚未达到可发布状态")

        threshold = required_sample_count()
        cur.execute(
            "SELECT * FROM browser_template_authoring_drafts "
            "WHERE session_id=%s ORDER BY revision DESC LIMIT 1",
            (session_id,),
        )
        draft = cur.fetchone()
        if not draft:
            raise ValueError("尚未生成 Playbook 草稿")
        body = draft["playbook_body"]
        contract = session["result_contract"] or {}
        generation_summary = draft["generation_summary"] or {}
        validate_persisted_authoring_payload(
            {
                "playbook_body": body,
                "result_contract": contract,
                "generation_summary": generation_summary,
            }
        )
        if generation_summary.get("result_contract_digest") != json_payload_digest(contract):
            raise ValueError("结果契约已变更，请重新生成并验证模板")
        draft_revision = int(draft["revision"])
        cur.execute(
            "SELECT validation_type, browser_profile_reference, status, result_summary, created_at "
            "FROM browser_template_authoring_validations "
            "WHERE session_id=%s ORDER BY created_at DESC",
            (session_id,),
        )
        replay_profile = str(session.get("browser_profile_reference") or "").strip() or session_id
        readiness = evaluate_validation_readiness(
            cur.fetchall(),
            draft_revision=draft_revision,
            replay_profile=replay_profile,
            required_samples=threshold,
        )
        if not readiness.replay_ok:
            raise ValueError("本账号重放尚未通过")
        if not readiness.ready:
            raise ValueError(f"至少需要 {threshold} 个抽样 Profile 验证通过")

        key = _template_key(body.get("playbook_id"))
        if key != expected_template_key:
            raise _TemplateKeyChanged(key)
        cur.execute(
            "SELECT COALESCE(MAX(version),0)+1 AS next_version "
            "FROM browser_collection_system_templates WHERE template_key=%s",
            (key,),
        )
        version = int(cur.fetchone()["next_version"])
        parent_version = version - 1 if version > 1 else None
        cur.execute(
            "UPDATE browser_collection_system_templates SET status='deprecated' "
            "WHERE template_key=%s AND status='published'",
            (key,),
        )
        has_login = any(
            step.get("action") in {"login", "login_if_needed"}
            for step in body.get("steps") or []
        )
        credential_schema = (
            {
                "required": ["username", "password"],
                "properties": {
                    "username": {"type": "string"},
                    "password": {"type": "string", "secret": True},
                },
            }
            if has_login
            else {}
        )
        policy = {
            "lookback_days": 1,
            "force_recollect": False,
            "schedule_policy": {
                "enabled": False,
                "schedule_type": "daily",
                "ready_after": "09:00",
                "retry_until": "18:30",
                "window_minutes": 180,
                "priority": 50,
            },
        }
        verification = {
            "replay": True,
            "sample_profiles": list(readiness.sample_profiles),
            "upgrade_status": "pending" if parent_version else "not_required",
        }
        cur.execute(
            """
            INSERT INTO browser_collection_system_templates (
                template_key, version, platform_code, business_type, display_name,
                task_name_suffix, description, playbook_body, credential_schema,
                recommended_policy, status, change_summary, verified_at,
                verification_result, parent_version, authoring_session_id,
                result_contract, generation_summary, created_by
            ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s::jsonb,%s::jsonb,'published',%s,CURRENT_TIMESTAMP,%s::jsonb,%s,%s,%s::jsonb,%s::jsonb,%s)
            RETURNING *
            """,
            (
                key,
                version,
                body["target"]["platform"],
                body["target"]["business_object"],
                body["title"],
                str(contract.get("task_name_suffix") or f"-{body['title']}"),
                str(contract.get("description") or body["title"]),
                json.dumps(body, ensure_ascii=False),
                json.dumps(credential_schema, ensure_ascii=False),
                json.dumps(policy, ensure_ascii=False),
                str(contract.get("change_summary") or "由浏览器模板制作 Agent 生成"),
                json.dumps(verification, ensure_ascii=False),
                parent_version,
                session_id,
                json.dumps(contract, ensure_ascii=False),
                json.dumps(generation_summary, ensure_ascii=False),
                created_by,
            ),
        )
        template = dict(cur.fetchone())
        _validate_template_authoring_payload(template)
        cur.execute(
            "UPDATE browser_template_authoring_sessions SET status='published', "
            "template_key=%s, published_template_version=%s WHERE id=%s",
            (key, version, session_id),
        )
    conn.commit()
    return template


def publish_session(*, session_id: str, created_by: str | None) -> dict[str, Any]:
    with auth_db.get_conn() as conn:
        for _attempt in range(3):
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                template_key = _resolve_template_key(cur, session_id)
            conn.commit()
            locked = False
            retry = False
            try:
                with conn.cursor() as cur:
                    cur.execute("SELECT pg_advisory_lock(hashtext(%s))", (template_key,))
                    locked = True
                try:
                    template = _publish_or_load_locked(
                        conn,
                        session_id=session_id,
                        created_by=created_by,
                        expected_template_key=template_key,
                    )
                except _TemplateKeyChanged:
                    retry = True
                else:
                    return _complete_upgrade_locked(
                        conn,
                        template=template,
                        created_by=created_by,
                    )
            finally:
                if locked:
                    try:
                        conn.rollback()
                    except Exception:
                        pass
                    with conn.cursor() as cur:
                        cur.execute("SELECT pg_advisory_unlock(hashtext(%s))", (template_key,))
                    conn.commit()
            if not retry:
                break
        raise RuntimeError("template key changed repeatedly during publish")
