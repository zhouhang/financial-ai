"""Local database E2E verification for browser-template authoring and lifecycle."""
from __future__ import annotations

import json
import os
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

import psycopg2.extras


ROOT = Path(__file__).resolve().parents[1]
BROWSER_AGENT_ROOT = ROOT.parent / "finance-agents" / "browser-agent"
for path in (ROOT, BROWSER_AGENT_ROOT):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from auth import db as auth_db
from browser_playbook import authoring_repository as repository
from browser_playbook.authoring_compiler import compile_playbook
from browser_playbook.authoring_publish_service import publish_session
from browser_playbook.authoring_validation_repository import save_validation
from browser_playbook.template_lifecycle_service import get_template_lifecycle, rollback_batch
from finance_browser_agent.playwright_runner import run_playbook_with_playwright


def _create_draft(*, created_by: str, suffix: str, mode: str = "create", template_key: str = "", base_version: int | None = None) -> tuple[str, dict]:
    session = repository.create_session({
        "mode": mode,
        "template_key": template_key,
        "base_template_version": base_version,
        "natural_language_goal": "采集本地订单表格",
        "browser_profile_reference": f"product-e2e-{suffix}",
        "created_by": created_by,
    })
    session_id = session["id"]
    traces = [
        {"actor": "agent", "action": "navigate", "action_input": {"url": "http://127.0.0.1:18080/index.html"}, "outcome": "success"},
        {"actor": "agent", "action": "click", "action_input": {"selector": "#orders-menu"}, "selector_evidence": {"id": "orders-menu", "tag": "button"}, "outcome": "success"},
        {"actor": "agent", "action": "fill", "action_input": {"selector": "#shop-name", "value": "万游"}, "selector_evidence": {"id": "shop-name", "tag": "input"}, "outcome": "success"},
        {"actor": "agent", "action": "paginate_capture_json", "action_input": {
            "capture_url_contains": "orders.json", "results_path": "data.results", "total_path": "data.total",
            "trigger_selector": "#search-orders", "field_map": {"biz_date": "biz_date", "order_id": "order_id", "amount": "amount"}, "max_pages": 1,
        }, "outcome": "success"},
    ]
    for trace in traces:
        repository.append_trace(session_id=session_id, trace=trace)
    contract = {
        "fields": [{"name": "biz_date", "type": "date"}, {"name": "order_id", "type": "string"}, {"name": "amount", "type": "decimal"}],
        "item_key_fields": ["order_id"], "date_field": "biz_date", "amount_field": "amount",
        "platform": "local-fixture", "business_object": "orders", "playbook_id": f"browser-template-product-e2e-{suffix}",
        "title": "浏览器模板产品端到端验证", "change_summary": f"E2E {suffix}",
    }
    repository.update_session(session_id, {"result_contract": contract, "result_confirmed_at": datetime.now(timezone.utc), "status": "compiling"})
    body, summary = compile_playbook(session=repository.get_session(session_id), traces=repository.list_traces(session_id), result_contract=contract)
    repository.save_draft(session_id=session_id, playbook_body=body, generation_summary=summary)
    repository.update_session(session_id, {"status": "draft_ready"})
    return session_id, body


def _validate(session_id: str, body: dict, suffix: str) -> None:
    os.environ["BROWSER_AGENT_HEADLESS"] = "1"
    draft_revision = int(repository.get_latest_draft(session_id)["revision"])
    replay_profile = str(repository.get_session(session_id)["browser_profile_reference"])
    for validation_type, profile in (("replay", replay_profile), ("sample", f"{suffix}-sample-a"), ("sample", f"{suffix}-sample-b")):
        result = run_playbook_with_playwright({
            "job_id": f"product-e2e-{profile}", "shop_id": profile,
            "playbook_id": body["playbook_id"], "playbook_version": "draft",
            "playbook_body": body, "params": {"biz_date": "2026-07-16"}, "runtime_profile_ref": profile,
        })
        if result.get("status") != "success" or len(result.get("records") or []) != 1:
            raise AssertionError(f"validation failed: {result}")
        repository.update_session(session_id, {"status": "validating"})
        save_validation(session_id=session_id, validation={
            "validation_type": validation_type, "browser_profile_reference": profile, "status": "success",
            "draft_revision": draft_revision,
            "result_summary": {"record_count": 1, "quality_summary": result.get("quality_summary") or {}},
        })


def main() -> None:
    suffix = uuid.uuid4().hex[:8]
    created_sessions: list[str] = []
    template_key = ""
    task_id = data_source_id = company_id = playbook_id = ""
    with auth_db.get_conn() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute("SELECT id FROM users WHERE role='super_admin' ORDER BY created_at DESC LIMIT 1")
            created_by = str(cur.fetchone()["id"])
            cur.execute("SELECT ds.id AS data_source_id, ds.company_id FROM data_sources ds LEFT JOIN browser_collection_task_configs btc ON btc.data_source_id=ds.id WHERE btc.id IS NULL LIMIT 1")
            source = cur.fetchone()
            data_source_id, company_id = str(source["data_source_id"]), str(source["company_id"])
    try:
        session1, body1 = _create_draft(created_by=created_by, suffix=suffix)
        created_sessions.append(session1)
        _validate(session1, body1, f"{suffix}-v1")
        template1 = publish_session(session_id=session1, created_by=created_by)
        template_key, playbook_id = template1["template_key"], body1["playbook_id"]
        with auth_db.get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("INSERT INTO playbooks (company_id,playbook_id,version,title,description,target,params_schema,playbook_body,status) VALUES (%s,%s,'1','E2E','E2E',%s::jsonb,%s::jsonb,%s::jsonb,'active') RETURNING id", (company_id, playbook_id, json.dumps(body1["target"]), json.dumps(body1["params_schema"]), json.dumps(body1)))
                cur.execute("INSERT INTO browser_collection_task_configs (company_id,data_source_id,shop_name,shop_key,template_key,template_version,template_snapshot,playbook_snapshot,policy_snapshot,handoff_owner,idempotency_key,created_by) VALUES (%s,%s,'E2E店铺',%s,%s,1,%s::jsonb,%s::jsonb,'{}'::jsonb,'{}'::jsonb,%s,%s) RETURNING id", (company_id, data_source_id, f"e2e-{suffix}", template_key, json.dumps({"template_key": template_key, "version": 1}), json.dumps(body1), f"e2e-{suffix}", created_by))
                task_id = str(cur.fetchone()[0])
            conn.commit()
        session2, body2 = _create_draft(created_by=created_by, suffix=suffix, mode="regenerate", template_key=template_key, base_version=1)
        created_sessions.append(session2)
        _validate(session2, body2, f"{suffix}-v2")
        template2 = publish_session(session_id=session2, created_by=created_by)
        batch = template2.get("upgrade_batch") or {}
        with auth_db.get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute("SELECT template_version FROM browser_collection_task_configs WHERE id=%s", (task_id,))
                current_version = int(cur.fetchone()["template_version"])
                if current_version != 2:
                    cur.execute("SELECT status,error_message FROM browser_template_lifecycle_batch_items WHERE batch_id=%s", (batch["id"],))
                    raise AssertionError(f"upgrade failed: batch={batch}, items={list(cur.fetchall())}")
        rollback = rollback_batch(batch_id=batch["id"], initiated_by=created_by)
        with auth_db.get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT template_version FROM browser_collection_task_configs WHERE id=%s", (task_id,))
                assert int(cur.fetchone()[0]) == 1
        lifecycle = get_template_lifecycle(template_key)
        assert len(lifecycle["batches"]) >= 2
        print(json.dumps({"status": "PASS", "template_key": template_key, "versions": [1, 2], "upgrade_batch": batch["id"], "rollback_batch": rollback["id"]}, ensure_ascii=False))
    finally:
        with auth_db.get_conn() as conn:
            with conn.cursor() as cur:
                if task_id:
                    cur.execute("DELETE FROM browser_collection_task_configs WHERE id=%s", (task_id,))
                if playbook_id:
                    cur.execute("DELETE FROM playbooks WHERE company_id=%s AND playbook_id=%s", (company_id, playbook_id))
                if template_key:
                    cur.execute("DELETE FROM browser_template_lifecycle_batches WHERE template_key=%s", (template_key,))
                    cur.execute("DELETE FROM browser_template_health WHERE template_key=%s", (template_key,))
                    cur.execute("DELETE FROM browser_collection_system_templates WHERE template_key=%s", (template_key,))
                for session_id in created_sessions:
                    cur.execute("DELETE FROM browser_template_authoring_sessions WHERE id=%s", (session_id,))
            conn.commit()


if __name__ == "__main__":
    main()
