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
    "result_contract",
    "result_confirmed_at",
    "published_template_version",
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
        f"{field} = %s::jsonb"
        if field in {"extracted_business_spec", "result_contract"}
        else f"{field} = %s"
        for field in patch
    )
    values = [
        json.dumps(value, ensure_ascii=False)
        if field in {"extracted_business_spec", "result_contract"}
        else value
        for field, value in patch.items()
    ]
    with auth_db.get_conn() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                f"""
                UPDATE browser_template_authoring_sessions
                SET {assignments}
                WHERE id = %s AND status NOT IN ('published', 'cancelled')
                RETURNING *
                """,  # noqa: S608 - field names are allowlisted by the tool boundary.
                (*values, session_id),
            )
            session = cur.fetchone()
            if not session:
                cur.execute(
                    "SELECT * FROM browser_template_authoring_sessions WHERE id = %s",
                    (session_id,),
                )
                session = cur.fetchone()
        conn.commit()
    return safe_session(_row(session))


def transition_session(
    session_id: str,
    patch: dict[str, Any],
    *,
    expected_statuses: list[str] | tuple[str, ...] | set[str],
    expected_draft_revision: int | None = None,
) -> dict[str, Any]:
    if not patch:
        raise ValueError("状态转换 patch 不能为空")
    unsupported = sorted(set(patch) - UPDATABLE_SESSION_FIELDS)
    if unsupported:
        raise ValueError(f"不允许更新字段: {', '.join(unsupported)}")
    statuses = sorted({str(item).strip() for item in expected_statuses if str(item).strip()})
    if not statuses:
        raise ValueError("expected_statuses 不能为空")
    if expected_draft_revision is not None and int(expected_draft_revision) <= 0:
        raise ValueError("expected_draft_revision 必须是正整数")

    assignments = ", ".join(
        f"{field} = %s::jsonb"
        if field in {"extracted_business_spec", "result_contract"}
        else f"{field} = %s"
        for field in patch
    )
    values = [
        json.dumps(value, ensure_ascii=False)
        if field in {"extracted_business_spec", "result_contract"}
        else value
        for field, value in patch.items()
    ]
    status_placeholders = ", ".join(["%s"] * len(statuses))
    draft_condition = ""
    transition_values: list[Any] = [*values, session_id, *statuses]
    if expected_draft_revision is not None:
        draft_condition = (
            " AND (SELECT revision FROM browser_template_authoring_drafts "
            "WHERE session_id = browser_template_authoring_sessions.id "
            "ORDER BY revision DESC LIMIT 1) = %s"
        )
        transition_values.append(int(expected_draft_revision))

    with auth_db.get_conn() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                f"""
                UPDATE browser_template_authoring_sessions
                SET {assignments}
                WHERE id = %s AND status IN ({status_placeholders}){draft_condition}
                RETURNING *
                """,  # noqa: S608 - fields and placeholder count come from validated values.
                tuple(transition_values),
            )
            session = cur.fetchone()
            if not session:
                cur.execute(
                    "SELECT * FROM browser_template_authoring_sessions WHERE id = %s",
                    (session_id,),
                )
                current = cur.fetchone()
                if not current:
                    raise ValueError("模板制作会话不存在")
                raise ValueError("模板制作会话状态已变化，请刷新后重试")
        conn.commit()
    return safe_session(_row(session))


def cancel_session(session_id: str) -> dict[str, Any]:
    with auth_db.get_conn() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                """
                UPDATE browser_template_authoring_sessions
                SET status = 'cancelled', control_actor = 'none', current_error = ''
                WHERE id = %s AND status NOT IN ('published', 'cancelled')
                RETURNING *
                """,
                (session_id,),
            )
            session = cur.fetchone()
            if not session:
                cur.execute(
                    "SELECT * FROM browser_template_authoring_sessions WHERE id = %s",
                    (session_id,),
                )
                session = cur.fetchone()
        conn.commit()
    return safe_session(_row(session))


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


def append_trace(*, session_id: str, trace: dict[str, Any]) -> dict[str, Any]:
    with auth_db.get_conn() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                "SELECT id FROM browser_template_authoring_sessions WHERE id = %s FOR UPDATE",
                (session_id,),
            )
            if not cur.fetchone():
                raise ValueError("模板制作会话不存在")
            cur.execute(
                "SELECT COALESCE(MAX(sequence_no), 0) + 1 AS sequence_no "
                "FROM browser_template_authoring_traces WHERE session_id = %s",
                (session_id,),
            )
            sequence_no = int((cur.fetchone() or {}).get("sequence_no") or 1)
            cur.execute(
                """
                INSERT INTO browser_template_authoring_traces (
                    session_id, sequence_no, actor, action, action_input,
                    selector_evidence, before_state, after_state, outcome, exclusion_reason
                ) VALUES (%s, %s, %s, %s, %s::jsonb, %s::jsonb, %s::jsonb,
                          %s::jsonb, %s, %s)
                RETURNING *
                """,
                (
                    session_id,
                    sequence_no,
                    trace["actor"],
                    trace["action"],
                    json.dumps(trace.get("action_input") or {}, ensure_ascii=False),
                    json.dumps(trace.get("selector_evidence") or {}, ensure_ascii=False),
                    json.dumps(trace.get("before_state") or {}, ensure_ascii=False),
                    json.dumps(trace.get("after_state") or {}, ensure_ascii=False),
                    trace.get("outcome") or "success",
                    trace.get("exclusion_reason") or "",
                ),
            )
            record = _row(cur.fetchone())
        conn.commit()
    return record


def list_traces(session_id: str) -> list[dict[str, Any]]:
    with auth_db.get_conn() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                "SELECT * FROM browser_template_authoring_traces "
                "WHERE session_id = %s ORDER BY sequence_no",
                (session_id,),
            )
            return [_row(item) for item in cur.fetchall()]


def save_draft(
    *, session_id: str, playbook_body: dict[str, Any], generation_summary: dict[str, Any]
) -> dict[str, Any]:
    with auth_db.get_conn() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                "SELECT id FROM browser_template_authoring_sessions WHERE id = %s FOR UPDATE",
                (session_id,),
            )
            if not cur.fetchone():
                raise ValueError("模板制作会话不存在")
            cur.execute(
                "SELECT COALESCE(MAX(revision), 0) + 1 AS revision "
                "FROM browser_template_authoring_drafts WHERE session_id = %s",
                (session_id,),
            )
            revision = int((cur.fetchone() or {}).get("revision") or 1)
            cur.execute(
                """
                INSERT INTO browser_template_authoring_drafts (
                    session_id, revision, playbook_body, generation_summary
                ) VALUES (%s, %s, %s::jsonb, %s::jsonb)
                RETURNING *
                """,
                (
                    session_id,
                    revision,
                    json.dumps(playbook_body, ensure_ascii=False),
                    json.dumps(generation_summary, ensure_ascii=False),
                ),
            )
            draft = _row(cur.fetchone())
        conn.commit()
    return draft


def save_draft_and_transition(
    *,
    session_id: str,
    playbook_body: dict[str, Any],
    generation_summary: dict[str, Any],
    expected_status: str,
    next_status: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    with auth_db.get_conn() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                "SELECT * FROM browser_template_authoring_sessions WHERE id = %s FOR UPDATE",
                (session_id,),
            )
            session = cur.fetchone()
            if not session:
                raise ValueError("模板制作会话不存在")
            if str(session.get("status") or "") != str(expected_status):
                raise ValueError("模板制作会话状态已变化，请刷新后重试")
            cur.execute(
                "SELECT COALESCE(MAX(revision), 0) + 1 AS revision "
                "FROM browser_template_authoring_drafts WHERE session_id = %s",
                (session_id,),
            )
            revision = int((cur.fetchone() or {}).get("revision") or 1)
            cur.execute(
                """
                INSERT INTO browser_template_authoring_drafts (
                    session_id, revision, playbook_body, generation_summary
                ) VALUES (%s, %s, %s::jsonb, %s::jsonb)
                RETURNING *
                """,
                (
                    session_id,
                    revision,
                    json.dumps(playbook_body, ensure_ascii=False),
                    json.dumps(generation_summary, ensure_ascii=False),
                ),
            )
            draft = _row(cur.fetchone())
            cur.execute(
                "UPDATE browser_template_authoring_sessions "
                "SET status = %s, updated_at = CURRENT_TIMESTAMP WHERE id = %s RETURNING *",
                (next_status, session_id),
            )
            updated_session = _row(cur.fetchone())
        conn.commit()
    return draft, safe_session(updated_session)


def get_latest_draft(session_id: str) -> dict[str, Any]:
    with auth_db.get_conn() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                "SELECT * FROM browser_template_authoring_drafts "
                "WHERE session_id = %s ORDER BY revision DESC LIMIT 1",
                (session_id,),
            )
            return _row(cur.fetchone())
