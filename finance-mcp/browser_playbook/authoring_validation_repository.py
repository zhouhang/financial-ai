from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

import psycopg2.extras

from auth import db as auth_db


def _row(value: Any) -> dict[str, Any]:
    return auth_db._normalize_record(dict(value)) if value else {}  # noqa: SLF001


def _result_draft_revision(value: Any) -> int:
    try:
        return int((value or {}).get("draft_revision") or 0)
    except (AttributeError, TypeError, ValueError):
        return 0


def save_validation(*, session_id: str, validation: dict[str, Any]) -> dict[str, Any]:
    validation_type = str(validation.get("validation_type") or "")
    status = str(validation.get("status") or "")
    if validation_type not in {"replay", "sample"} or status not in {"running", "success", "failed"}:
        raise ValueError("验证类型或状态无效")
    profile = str(validation.get("browser_profile_reference") or "").strip()
    if not profile:
        raise ValueError("验证 Profile 不能为空")
    result_summary = dict(validation.get("result_summary") or {})
    try:
        draft_revision = int(
            validation.get("draft_revision") or result_summary.get("draft_revision") or 0
        )
    except (TypeError, ValueError) as exc:
        raise ValueError("draft_revision 必须是正整数") from exc
    if draft_revision <= 0:
        raise ValueError("draft_revision 必须是正整数")
    result_summary["draft_revision"] = draft_revision
    with auth_db.get_conn() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                "SELECT * FROM browser_template_authoring_sessions WHERE id=%s FOR UPDATE",
                (session_id,),
            )
            session = cur.fetchone()
            if not session:
                raise ValueError("模板制作会话不存在")
            replay_profile = (
                str(session.get("browser_profile_reference") or "").strip() or session_id
            )
            if validation_type == "sample" and profile == replay_profile:
                raise ValueError("抽样验证 Profile 必须与重放 Profile 不同")
            cur.execute(
                "SELECT revision FROM browser_template_authoring_drafts "
                "WHERE session_id=%s ORDER BY revision DESC LIMIT 1",
                (session_id,),
            )
            draft = cur.fetchone()
            if not draft:
                raise ValueError("尚未生成 Playbook 草稿")
            latest_draft_revision = int(draft["revision"])
            cur.execute(
                """
                INSERT INTO browser_template_authoring_validations (
                    session_id, validation_type, browser_profile_reference, status,
                    result_summary, failed_step_id, error_message, completed_at
                ) VALUES (%s, %s, %s, %s, %s::jsonb, %s, %s, %s)
                RETURNING *
                """,
                (session_id, validation_type, profile, status,
                 json.dumps(result_summary, ensure_ascii=False),
                 str(validation.get("failed_step_id") or ""), str(validation.get("error_message") or ""),
                 datetime.now(timezone.utc) if status != "running" else None),
            )
            record = _row(cur.fetchone())
            if status == "running":
                session_status = "validating"
            elif validation_type == "replay":
                session_status = (
                    "ready_to_publish"
                    if status == "success"
                    and draft_revision == latest_draft_revision
                    and profile == replay_profile
                    else "draft_ready"
                )
            else:
                cur.execute(
                    "SELECT browser_profile_reference, status, result_summary "
                    "FROM browser_template_authoring_validations "
                    "WHERE session_id=%s AND validation_type = 'replay' "
                    "ORDER BY created_at DESC",
                    (session_id,),
                )
                latest_replay = next(
                    (
                        item
                        for item in cur.fetchall()
                        if str(item.get("browser_profile_reference") or "") == replay_profile
                        and _result_draft_revision(item.get("result_summary"))
                        == latest_draft_revision
                    ),
                    None,
                )
                session_status = (
                    "ready_to_publish"
                    if latest_replay and latest_replay.get("status") == "success"
                    else "draft_ready"
                )
            cur.execute(
                "UPDATE browser_template_authoring_sessions SET status=%s, updated_at=CURRENT_TIMESTAMP "
                "WHERE id=%s",
                (session_status, session_id),
            )
        conn.commit()
    return record


def list_validations(session_id: str) -> list[dict[str, Any]]:
    with auth_db.get_conn() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute("SELECT * FROM browser_template_authoring_validations WHERE session_id=%s ORDER BY created_at", (session_id,))
            return [_row(item) for item in cur.fetchall()]
