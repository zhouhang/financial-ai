from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from typing import Any

import psycopg2.extras

from auth import db as auth_db


def record_execution_result(*, company_id: str, data_source_id: str, success: bool, fail_reason: str = "", evidence: dict[str, Any] | None = None) -> dict[str, Any]:
    threshold = max(2, int(os.getenv("BROWSER_TEMPLATE_PAGE_CHANGED_THRESHOLD", "3") or "3"))
    with auth_db.get_conn() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute("SELECT template_key, template_version FROM browser_collection_task_configs WHERE company_id=%s AND data_source_id=%s", (company_id, data_source_id))
            task = cur.fetchone()
            if not task:
                return {}
            key, version = task["template_key"], int(task["template_version"])
            page_changed = not success and str(fail_reason) == "PAGE_CHANGED"
            cur.execute(
                """
                INSERT INTO browser_template_health (template_key, template_version, total_runs, page_changed_failures, consecutive_page_changed, last_failure_summary, last_success_at, last_failure_at)
                VALUES (%s,%s,1,%s,%s,%s::jsonb,%s,%s)
                ON CONFLICT (template_key, template_version) DO UPDATE SET
                    total_runs=browser_template_health.total_runs+1,
                    page_changed_failures=browser_template_health.page_changed_failures+EXCLUDED.page_changed_failures,
                    consecutive_page_changed=CASE WHEN %s THEN browser_template_health.consecutive_page_changed+1 ELSE 0 END,
                    last_failure_summary=CASE WHEN %s THEN EXCLUDED.last_failure_summary ELSE browser_template_health.last_failure_summary END,
                    last_success_at=CASE WHEN %s THEN CURRENT_TIMESTAMP ELSE browser_template_health.last_success_at END,
                    last_failure_at=CASE WHEN %s THEN CURRENT_TIMESTAMP ELSE browser_template_health.last_failure_at END,
                    updated_at=CURRENT_TIMESTAMP
                RETURNING *
                """,
                (key, version, 1 if page_changed else 0, 1 if page_changed else 0,
                 json.dumps(evidence or {}, ensure_ascii=False), datetime.now(timezone.utc) if success else None,
                 datetime.now(timezone.utc) if not success else None,
                 page_changed, page_changed, success, not success),
            )
            health = dict(cur.fetchone())
            next_status = "suspected_invalid" if int(health["consecutive_page_changed"]) >= threshold else "healthy"
            cur.execute("UPDATE browser_template_health SET status=%s WHERE template_key=%s AND template_version=%s RETURNING *", (next_status, key, version))
            health = dict(cur.fetchone())
        conn.commit()
    return auth_db._normalize_record(health)  # noqa: SLF001


def _apply_task_version(cur: Any, task: dict[str, Any], template: dict[str, Any]) -> None:
    playbook_id = str((task["playbook_snapshot"] or {}).get("playbook_id") or "")
    body = template["playbook_body"]
    version = int(template["version"])
    template_snapshot = auth_db._normalize_record({  # noqa: SLF001
        key: template.get(key)
        for key in (
            "template_key", "version", "platform_code", "business_type",
            "display_name", "task_name_suffix", "description", "status",
            "change_summary", "verified_at",
        )
    })
    cur.execute("UPDATE playbooks SET status='deprecated' WHERE company_id=%s AND playbook_id=%s AND status='active'", (task["company_id"], playbook_id))
    cur.execute(
        """INSERT INTO playbooks (company_id, playbook_id, version, title, description, target, params_schema, playbook_body, status)
        VALUES (%s,%s,%s,%s,%s,%s::jsonb,%s::jsonb,%s::jsonb,'active')
        ON CONFLICT (company_id, playbook_id, version) DO UPDATE SET playbook_body=EXCLUDED.playbook_body,status='active'""",
        (task["company_id"], playbook_id, version, task["shop_name"] + template["task_name_suffix"], f"系统模板 {template['template_key']} v{version}",
         json.dumps(body.get("target") or {}, ensure_ascii=False), json.dumps(body.get("params_schema") or {}, ensure_ascii=False), json.dumps(body, ensure_ascii=False)),
    )
    cur.execute("UPDATE browser_collection_task_configs SET template_version=%s, template_snapshot=%s::jsonb, playbook_snapshot=%s::jsonb WHERE id=%s", (version, json.dumps(template_snapshot, ensure_ascii=False), json.dumps(body, ensure_ascii=False), task["id"]))


def upgrade_tasks(*, template_key: str, from_version: int, to_version: int, initiated_by: str | None, operation: str = "upgrade", source_batch_id: str | None = None) -> dict[str, Any]:
    with auth_db.get_conn() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute("SELECT * FROM browser_collection_system_templates WHERE template_key=%s AND version=%s", (template_key, to_version))
            template = cur.fetchone()
            if not template:
                raise ValueError("目标模板版本不存在")
            cur.execute("SELECT * FROM browser_collection_task_configs WHERE template_key=%s AND template_version=%s FOR UPDATE", (template_key, from_version))
            tasks = list(cur.fetchall())
            cur.execute("INSERT INTO browser_template_lifecycle_batches (operation,template_key,from_version,to_version,total_count,initiated_by,source_batch_id) VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING id", (operation, template_key, from_version, to_version, len(tasks), initiated_by, source_batch_id))
            batch_id = str(cur.fetchone()["id"])
            success_count = 0
            for task in tasks:
                before = {"template_version": int(task["template_version"]), "template_snapshot": task["template_snapshot"], "playbook_snapshot": task["playbook_snapshot"]}
                try:
                    _apply_task_version(cur, task, template)
                    after = {"template_version": to_version, "template_snapshot": {"template_key": template_key, "version": to_version}, "playbook_snapshot": template["playbook_body"]}
                    cur.execute("INSERT INTO browser_template_lifecycle_batch_items (batch_id,company_id,data_source_id,status,before_snapshot,after_snapshot) VALUES (%s,%s,%s,'success',%s::jsonb,%s::jsonb)", (batch_id, task["company_id"], task["data_source_id"], json.dumps(before, ensure_ascii=False), json.dumps(after, ensure_ascii=False)))
                    success_count += 1
                except Exception as exc:
                    cur.execute("INSERT INTO browser_template_lifecycle_batch_items (batch_id,company_id,data_source_id,status,before_snapshot,error_message) VALUES (%s,%s,%s,'failed',%s::jsonb,%s)", (batch_id, task["company_id"], task["data_source_id"], json.dumps(before, ensure_ascii=False), str(exc)))
            failures = len(tasks) - success_count
            status = "completed" if failures == 0 else "partial_failed"
            cur.execute("UPDATE browser_template_lifecycle_batches SET status=%s,success_count=%s,failure_count=%s,completed_at=CURRENT_TIMESTAMP WHERE id=%s RETURNING *", (status, success_count, failures, batch_id))
            batch = dict(cur.fetchone())
        conn.commit()
    return auth_db._normalize_record(batch)  # noqa: SLF001


def rollback_batch(*, batch_id: str, initiated_by: str | None) -> dict[str, Any]:
    with auth_db.get_conn() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute("SELECT * FROM browser_template_lifecycle_batches WHERE id=%s", (batch_id,))
            source = cur.fetchone()
            if not source or source["operation"] != "upgrade":
                raise ValueError("升级批次不存在")
    return upgrade_tasks(template_key=source["template_key"], from_version=int(source["to_version"]), to_version=int(source["from_version"]), initiated_by=initiated_by, operation="rollback", source_batch_id=batch_id)


def get_template_lifecycle(template_key: str) -> dict[str, Any]:
    with auth_db.get_conn() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute("SELECT * FROM browser_template_health WHERE template_key=%s ORDER BY template_version DESC", (template_key,))
            health = [auth_db._normalize_record(dict(item)) for item in cur.fetchall()]  # noqa: SLF001
            cur.execute("SELECT * FROM browser_template_lifecycle_batches WHERE template_key=%s ORDER BY created_at DESC LIMIT 50", (template_key,))
            batches = [auth_db._normalize_record(dict(item)) for item in cur.fetchall()]  # noqa: SLF001
    return {"health": health, "batches": batches}
