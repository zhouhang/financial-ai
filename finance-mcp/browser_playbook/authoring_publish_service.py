from __future__ import annotations

import json
import logging
import os
import re
from typing import Any

import psycopg2.extras

from auth import db as auth_db

logger = logging.getLogger(__name__)


def _required_sample_count() -> int:
    raw = os.getenv("BROWSER_TEMPLATE_REQUIRED_SAMPLE_COUNT")
    if raw is None:
        return 0
    value = raw.strip()
    if not re.fullmatch(r"\d+", value):
        raise ValueError("BROWSER_TEMPLATE_REQUIRED_SAMPLE_COUNT 必须是非负整数")
    return int(value)


def _validation_draft_revision(row: dict[str, Any]) -> int:
    try:
        return int((row.get("result_summary") or {}).get("draft_revision") or 0)
    except (TypeError, ValueError):
        return 0


def _latest_validation_results(
    validations: list[dict[str, Any]], *, draft_revision: int
) -> dict[tuple[str, str], dict[str, Any]]:
    latest: dict[tuple[str, str], dict[str, Any]] = {}
    for row in validations:
        if _validation_draft_revision(row) != draft_revision:
            continue
        key = (
            str(row.get("validation_type") or ""),
            str(row.get("browser_profile_reference") or ""),
        )
        latest.setdefault(key, row)
    return latest


def _template_key(playbook_id: str) -> str:
    value = re.sub(r"[^a-z0-9_-]+", "-", str(playbook_id or "").lower()).strip("-")
    if not value:
        raise ValueError("Playbook 缺少可用的 playbook_id")
    return value[:128]


def publish_session(*, session_id: str, created_by: str | None) -> dict[str, Any]:
    parent_version: int | None = None
    with auth_db.get_conn() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute("SELECT * FROM browser_template_authoring_sessions WHERE id=%s FOR UPDATE", (session_id,))
            session = cur.fetchone()
            if not session:
                raise ValueError("模板制作会话不存在")
            if session.get("status") == "published":
                template_key = str(session.get("template_key") or "")
                published_version = int(session.get("published_template_version") or 0)
                cur.execute(
                    "SELECT * FROM browser_collection_system_templates "
                    "WHERE authoring_session_id=%s AND template_key=%s AND version=%s LIMIT 1",
                    (session_id, template_key, published_version),
                )
                published = cur.fetchone()
                if not published:
                    raise ValueError("已发布模板记录不存在")
                return auth_db._normalize_record(dict(published))  # noqa: SLF001
            required_samples = _required_sample_count()
            cur.execute("SELECT * FROM browser_template_authoring_drafts WHERE session_id=%s ORDER BY revision DESC LIMIT 1", (session_id,))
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
            validations = list(cur.fetchall())
            latest_validations = _latest_validation_results(
                validations,
                draft_revision=draft_revision,
            )
            replay_profile = str(session.get("browser_profile_reference") or "").strip() or session_id
            replay = latest_validations.get(("replay", replay_profile))
            replay_ok = bool(replay and replay.get("status") == "success")
            sample_profiles = {
                profile
                for (validation_type, profile), row in latest_validations.items()
                if validation_type == "sample"
                and profile
                and profile != replay_profile
                and row.get("status") == "success"
            }
            if not replay_ok:
                raise ValueError("本账号重放尚未通过")
            if len(sample_profiles) < required_samples:
                raise ValueError(f"至少需要 {required_samples} 个抽样 Profile 验证通过")
            body = draft["playbook_body"]
            contract = session["result_contract"] or {}
            key = _template_key(body.get("playbook_id"))
            cur.execute(
                "SELECT COALESCE(MAX(version),0)+1 AS next_version "
                "FROM browser_collection_system_templates WHERE template_key=%s",
                (key,),
            )
            version = int(cur.fetchone()["next_version"])
            parent_version = version - 1 if version > 1 else None
            cur.execute("UPDATE browser_collection_system_templates SET status='deprecated' WHERE template_key=%s AND status='published'", (key,))
            has_login = any(step.get("action") in {"login", "login_if_needed"} for step in body.get("steps") or [])
            credential_schema = {"required": ["username", "password"] if has_login else [], "properties": {"username": {"type": "string"}, "password": {"type": "string", "secret": True}} if has_login else {}}
            policy = {"lookback_days": 1, "force_recollect": False, "schedule_policy": {"enabled": False, "schedule_type": "daily", "ready_after": "09:00", "retry_until": "18:30", "window_minutes": 180, "priority": 50}}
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
                (key, version, body["target"]["platform"], body["target"]["business_object"], body["title"],
                 str(contract.get("task_name_suffix") or f"-{body['title']}"), str(contract.get("description") or body["title"]),
                 json.dumps(body, ensure_ascii=False), json.dumps(credential_schema, ensure_ascii=False), json.dumps(policy, ensure_ascii=False),
                 str(contract.get("change_summary") or "由浏览器模板制作 Agent 生成"),
                 json.dumps({"replay": True, "sample_profiles": sorted(sample_profiles)}, ensure_ascii=False),
                 parent_version, session_id, json.dumps(contract, ensure_ascii=False),
                 json.dumps(draft["generation_summary"] or {}, ensure_ascii=False), created_by),
            )
            template = dict(cur.fetchone())
            cur.execute("UPDATE browser_template_authoring_sessions SET status='published', template_key=%s, published_template_version=%s WHERE id=%s", (key, version, session_id))
        conn.commit()
    normalized = auth_db._normalize_record(template)  # noqa: SLF001
    if parent_version:
        from browser_playbook.template_lifecycle_service import upgrade_tasks
        try:
            normalized["upgrade_batch"] = upgrade_tasks(
                template_key=key, from_version=parent_version, to_version=version,
                initiated_by=created_by,
            )
        except Exception:
            logger.exception(
                "browser template task upgrade failed template_key=%s version=%s",
                key,
                version,
            )
            normalized["upgrade_status"] = "failed"
            normalized["upgrade_error"] = "task upgrade failed"
    return normalized
