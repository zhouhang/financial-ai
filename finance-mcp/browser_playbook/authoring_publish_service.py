from __future__ import annotations

import json
import logging
import re
from typing import Any

import psycopg2.extras

from auth import db as auth_db
from browser_playbook.authoring_validation_policy import (
    evaluate_validation_readiness,
    required_sample_count,
)

logger = logging.getLogger(__name__)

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
    cur.execute(
        "SELECT * FROM browser_template_authoring_drafts "
        "WHERE session_id=%s ORDER BY revision DESC LIMIT 1",
        (session_id,),
    )
    draft = cur.fetchone()
    if not draft:
        raise ValueError("尚未生成 Playbook 草稿")
    return _template_key((draft.get("playbook_body") or {}).get("playbook_id"))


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
            conn.commit()
            return dict(published)

        threshold = required_sample_count()
        cur.execute(
            "SELECT * FROM browser_template_authoring_drafts "
            "WHERE session_id=%s ORDER BY revision DESC LIMIT 1",
            (session_id,),
        )
        draft = cur.fetchone()
        if not draft:
            raise ValueError("尚未生成 Playbook 草稿")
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

        body = draft["playbook_body"]
        contract = session["result_contract"] or {}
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
                json.dumps(draft["generation_summary"] or {}, ensure_ascii=False),
                created_by,
            ),
        )
        template = dict(cur.fetchone())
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
