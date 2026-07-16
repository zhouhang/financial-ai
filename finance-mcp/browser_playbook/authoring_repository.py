from __future__ import annotations

import json
from typing import Any

import psycopg2.extras

from auth import db as auth_db
from browser_playbook.authoring_models import normalize_create_command, safe_session


UPDATABLE_SESSION_FIELDS = {
    "status",
    "browser_agent_id",
    "provider_session_id",
    "control_actor",
    "current_error",
    "extracted_business_spec",
}


def _row(value: Any) -> dict[str, Any]:
    return auth_db._normalize_record(dict(value)) if value else {}  # noqa: SLF001


def create_session(command: dict[str, Any]) -> dict[str, Any]:
    normalized = normalize_create_command(command)
    with auth_db.get_conn() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                """
                INSERT INTO browser_template_authoring_sessions (
                    mode, template_key, base_template_version,
                    natural_language_goal, browser_profile_reference, created_by
                ) VALUES (%s, %s, %s, %s, %s, %s)
                RETURNING *
                """,
                (
                    normalized["mode"],
                    normalized["template_key"],
                    normalized["base_template_version"],
                    normalized["natural_language_goal"],
                    normalized["browser_profile_reference"],
                    normalized["created_by"],
                ),
            )
            session = _row(cur.fetchone())
        conn.commit()
    return safe_session(session)


def get_session(session_id: str) -> dict[str, Any]:
    with auth_db.get_conn() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                """
                SELECT *
                FROM browser_template_authoring_sessions
                WHERE id = %s
                LIMIT 1
                """,
                (session_id,),
            )
            return safe_session(_row(cur.fetchone()))


def update_session(session_id: str, patch: dict[str, Any]) -> dict[str, Any]:
    if not patch:
        return get_session(session_id)
    unsupported = sorted(set(patch) - UPDATABLE_SESSION_FIELDS)
    if unsupported:
        raise ValueError(f"不允许更新字段: {', '.join(unsupported)}")

    assignments = ", ".join(
        f"{field} = %s::jsonb" if field == "extracted_business_spec" else f"{field} = %s"
        for field in patch
    )
    values = [
        json.dumps(value, ensure_ascii=False)
        if field == "extracted_business_spec"
        else value
        for field, value in patch.items()
    ]
    with auth_db.get_conn() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                f"""
                UPDATE browser_template_authoring_sessions
                SET {assignments}
                WHERE id = %s
                RETURNING *
                """,  # noqa: S608 - field names are allowlisted by the tool boundary.
                (*values, session_id),
            )
            session = _row(cur.fetchone())
        conn.commit()
    return safe_session(session)


def append_event(
    *,
    session_id: str,
    event_type: str,
    actor: str,
    summary: dict[str, Any],
) -> dict[str, Any]:
    with auth_db.get_conn() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                """
                SELECT id
                FROM browser_template_authoring_sessions
                WHERE id = %s
                FOR UPDATE
                """,
                (session_id,),
            )
            if not cur.fetchone():
                raise ValueError("模板制作会话不存在")
            cur.execute(
                """
                SELECT COALESCE(MAX(sequence_no), 0) + 1 AS sequence_no
                FROM browser_template_authoring_events
                WHERE session_id = %s
                """,
                (session_id,),
            )
            sequence_row = cur.fetchone() or {}
            sequence_no = int(sequence_row.get("sequence_no") or 1)
            cur.execute(
                """
                INSERT INTO browser_template_authoring_events (
                    session_id, sequence_no, event_type, actor, event_summary
                ) VALUES (%s, %s, %s, %s, %s::jsonb)
                RETURNING *
                """,
                (
                    session_id,
                    sequence_no,
                    event_type,
                    actor,
                    json.dumps(summary, ensure_ascii=False),
                ),
            )
            event = _row(cur.fetchone())
        conn.commit()
    return event or {
        "session_id": session_id,
        "sequence_no": sequence_no,
        "event_type": event_type,
        "actor": actor,
        "event_summary": summary,
    }


def list_events(
    session_id: str,
    *,
    after_sequence_no: int = 0,
    limit: int = 500,
) -> list[dict[str, Any]]:
    bounded_limit = min(max(int(limit or 500), 1), 2000)
    with auth_db.get_conn() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                """
                SELECT *
                FROM browser_template_authoring_events
                WHERE session_id = %s AND sequence_no > %s
                ORDER BY sequence_no
                LIMIT %s
                """,
                (session_id, max(int(after_sequence_no or 0), 0), bounded_limit),
            )
            return [_row(item) for item in cur.fetchall()]
