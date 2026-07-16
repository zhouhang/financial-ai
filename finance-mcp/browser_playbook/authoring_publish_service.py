from __future__ import annotations

import json
import os
import re
from typing import Any

import psycopg2.extras

from auth import db as auth_db


def _template_key(playbook_id: str) -> str:
    value = re.sub(r"[^a-z0-9_-]+", "-", str(playbook_id or "").lower()).strip("-")
    if not value:
        raise ValueError("Playbook 缺少可用的 playbook_id")
    return value[:128]


def publish_session(*, session_id: str, created_by: str | None) -> dict[str, Any]:
    required_samples = max(0, int(os.getenv("BROWSER_TEMPLATE_REQUIRED_SAMPLE_COUNT", "2") or "2"))
    with auth_db.get_conn() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute("SELECT * FROM browser_template_authoring_sessions WHERE id=%s FOR UPDATE", (session_id,))
            session = cur.fetchone()
            if not session:
                raise ValueError("模板制作会话不存在")
            cur.execute("SELECT * FROM browser_template_authoring_drafts WHERE session_id=%s ORDER BY revision DESC LIMIT 1", (session_id,))
            draft = cur.fetchone()
            if not draft:
                raise ValueError("尚未生成 Playbook 草稿")
            cur.execute("SELECT validation_type, browser_profile_reference, status, result_summary FROM browser_template_authoring_validations WHERE session_id=%s", (session_id,))
            validations = list(cur.fetchall())
            replay_ok = any(
                row["validation_type"] == "replay" and row["status"] == "success"
                for row in validations
            )
            sample_profiles = {
                row["browser_profile_reference"]
                for row in validations
                if row["validation_type"] == "sample" and row["status"] == "success"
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
        normalized["upgrade_batch"] = upgrade_tasks(
            template_key=key, from_version=parent_version, to_version=version,
            initiated_by=created_by,
        )
    return normalized
