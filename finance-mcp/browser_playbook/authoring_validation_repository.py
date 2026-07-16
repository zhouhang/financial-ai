from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

import psycopg2.extras

from auth import db as auth_db


def _row(value: Any) -> dict[str, Any]:
    return auth_db._normalize_record(dict(value)) if value else {}  # noqa: SLF001


def save_validation(*, session_id: str, validation: dict[str, Any]) -> dict[str, Any]:
    validation_type = str(validation.get("validation_type") or "")
    status = str(validation.get("status") or "")
    if validation_type not in {"replay", "sample"} or status not in {"running", "success", "failed"}:
        raise ValueError("验证类型或状态无效")
    profile = str(validation.get("browser_profile_reference") or "").strip()
    if not profile:
        raise ValueError("验证 Profile 不能为空")
    with auth_db.get_conn() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                """
                INSERT INTO browser_template_authoring_validations (
                    session_id, validation_type, browser_profile_reference, status,
                    result_summary, failed_step_id, error_message, completed_at
                ) VALUES (%s, %s, %s, %s, %s::jsonb, %s, %s, %s)
                RETURNING *
                """,
                (session_id, validation_type, profile, status,
                 json.dumps(validation.get("result_summary") or {}, ensure_ascii=False),
                 str(validation.get("failed_step_id") or ""), str(validation.get("error_message") or ""),
                 datetime.now(timezone.utc) if status != "running" else None),
            )
            record = _row(cur.fetchone())
        conn.commit()
    return record


def list_validations(session_id: str) -> list[dict[str, Any]]:
    with auth_db.get_conn() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute("SELECT * FROM browser_template_authoring_validations WHERE session_id=%s ORDER BY created_at", (session_id,))
            return [_row(item) for item in cur.fetchall()]
