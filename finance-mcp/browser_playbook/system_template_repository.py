from __future__ import annotations

import copy
import hashlib
import json
import logging
import uuid
from typing import Any

import psycopg2.extras

from auth import db as auth_db
from browser_playbook.credentials import browser_login_profile_ref


logger = logging.getLogger(__name__)


def _row(value: Any) -> dict[str, Any]:
    return auth_db._normalize_record(dict(value)) if value else {}  # noqa: SLF001


def list_published_templates() -> list[dict[str, Any]]:
    with auth_db.get_conn() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                """
                SELECT template_key, version, platform_code, business_type,
                       display_name, task_name_suffix, description, playbook_body,
                       credential_schema, recommended_policy, status, change_summary,
                       verified_at, verification_result, created_at, updated_at
                FROM browser_collection_system_templates
                WHERE status = 'published'
                ORDER BY platform_code, business_type, display_name, version DESC
                """
            )
            return [_row(item) for item in cur.fetchall()]


def get_template_version(
    *,
    template_key: str,
    version: int,
    published_only: bool = True,
) -> dict[str, Any]:
    with auth_db.get_conn() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            sql = """
                SELECT template_key, version, platform_code, business_type,
                       display_name, task_name_suffix, description, playbook_body,
                       credential_schema, recommended_policy, status, change_summary,
                       verified_at, verification_result, created_at, updated_at
                FROM browser_collection_system_templates
                WHERE template_key = %s AND version = %s
            """
            params: list[Any] = [template_key, version]
            if published_only:
                sql += " AND status = 'published'"
            cur.execute(sql + " LIMIT 1", tuple(params))
            return _row(cur.fetchone())


def get_task_config(*, company_id: str, data_source_id: str) -> dict[str, Any]:
    try:
        with auth_db.get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute(
                    """
                    SELECT *
                    FROM browser_collection_task_configs
                    WHERE company_id = %s AND data_source_id = %s
                    LIMIT 1
                    """,
                    (company_id, data_source_id),
                )
                return _row(cur.fetchone())
    except Exception as exc:
        logger.warning("读取浏览器系统模板任务配置失败: %s", exc)
        return {}


def get_task_handoff(*, company_id: str, data_source_id: str) -> dict[str, Any]:
    try:
        with auth_db.get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute(
                    """
                    SELECT handoff_channel_config_id, handoff_owner
                    FROM browser_collection_task_configs
                    WHERE company_id = %s AND data_source_id = %s
                    LIMIT 1
                    """,
                    (company_id, data_source_id),
                )
                record = _row(cur.fetchone())
    except Exception as exc:
        logger.warning("读取浏览器系统模板人工协作配置失败: %s", exc)
        return {}
    channel_id = str(record.get("handoff_channel_config_id") or "").strip()
    owner = record.get("handoff_owner") if isinstance(record.get("handoff_owner"), dict) else {}
    if not channel_id or not owner:
        return {}
    return {
        "handoff_channel_config_id": channel_id,
        "handoff_owner": dict(owner),
    }


def _source_code(title: str) -> str:
    digest = hashlib.sha1(f"{title}:{uuid.uuid4()}".encode()).hexdigest()[:10]
    return f"browser-collection-{digest}"


def _existing_creation(cur: Any, *, company_id: str, idempotency_key: str) -> dict[str, Any]:
    cur.execute(
        """
        SELECT btc.data_source_id AS source_id,
               btc.template_key, btc.template_version, btc.shop_name,
               sj.id AS verification_sync_job_id,
               sj.request_payload->>'biz_date' AS verification_biz_date
        FROM browser_collection_task_configs btc
        LEFT JOIN LATERAL (
            SELECT id, request_payload
            FROM sync_jobs
            WHERE company_id = btc.company_id
              AND data_source_id = btc.data_source_id
              AND is_verification IS TRUE
            ORDER BY created_at ASC
            LIMIT 1
        ) sj ON TRUE
        WHERE btc.company_id = %s AND btc.idempotency_key = %s
        LIMIT 1
        """,
        (company_id, idempotency_key),
    )
    return _row(cur.fetchone())


def create_template_task_atomic(command: dict[str, Any]) -> dict[str, Any]:
    """Create the complete template-backed task in one PostgreSQL transaction."""
    company_id = str(command["company_id"])
    idempotency_key = str(command["idempotency_key"]).strip()
    if not idempotency_key:
        raise ValueError("idempotency_key 不能为空")

    with auth_db.get_conn() as conn:
        try:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                existing = _existing_creation(
                    cur, company_id=company_id, idempotency_key=idempotency_key
                )
                if existing:
                    return {**existing, "reused": True}

                cur.execute(
                    """
                    SELECT data_source_id
                    FROM browser_collection_task_configs
                    WHERE company_id = %s AND shop_key = %s AND template_key = %s
                    LIMIT 1
                    """,
                    (company_id, command["shop_key"], command["template_key"]),
                )
                duplicate = cur.fetchone()
                if duplicate:
                    raise ValueError("该店铺已存在相同系统模板的浏览器采集任务")

                source_code = _source_code(str(command["title"]))
                playbook_id = source_code
                version = "1"
                resource_key = f"{playbook_id}@{version}"
                playbook_snapshot = copy.deepcopy(command["playbook_snapshot"])
                playbook_snapshot["playbook_id"] = playbook_id
                playbook_snapshot["title"] = command["title"]

                cur.execute(
                    """
                    SELECT id
                    FROM company_channel_configs
                    WHERE id = %s AND company_id = %s AND is_enabled IS TRUE
                    LIMIT 1
                    """,
                    (command["handoff_channel_config_id"], company_id),
                )
                if not cur.fetchone():
                    raise ValueError("所选人工协作通道不存在或不可用")
                source_meta = {
                    "registration_title": command["title"],
                    "managed_by": "browser_collection_registration",
                    "browser_template_source_type": "system_template",
                    "browser_template_key": command["template_key"],
                    "browser_template_version": command["template_version"],
                }
                cur.execute(
                    """
                    INSERT INTO data_sources (
                        company_id, code, name, source_kind, domain_type, provider_code,
                        execution_mode, description, status, is_enabled, health_status, meta
                    ) VALUES (
                        %s, %s, %s, 'browser_playbook', 'ecommerce', 'browser_playbook',
                        'deterministic', %s, 'active', TRUE, 'unknown', %s::jsonb
                    ) RETURNING *
                    """,
                    (
                        company_id,
                        source_code,
                        command["title"],
                        f"{command['title']} 浏览器采集",
                        json.dumps(source_meta, ensure_ascii=False),
                    ),
                )
                source = _row(cur.fetchone())
                source_id = str(source["id"])

                dataset_meta = {
                    "source_type": "browser_collection_records",
                    "managed_by": "browser_collection_registration",
                    "registration_kind": "browser_playbook",
                    "playbook_id": playbook_id,
                    "playbook_version": version,
                }
                extract_config = {
                    "source_type": "browser_collection_records",
                    "storage": "browser_collection_records",
                    "registration_kind": "browser_playbook",
                    "playbook_id": playbook_id,
                    "playbook_version": version,
                }
                cur.execute(
                    """
                    INSERT INTO data_source_datasets (
                        company_id, data_source_id, dataset_code, dataset_name,
                        resource_key, dataset_kind, origin_type,
                        extract_config, schema_summary, sync_strategy,
                        status, is_enabled, health_status, meta,
                        schema_name, object_name, object_type, publish_status,
                        business_domain, business_object_type, grain, search_text
                    ) VALUES (
                        %s, %s, %s, %s,
                        %s, 'table', 'manual',
                        %s::jsonb, %s::jsonb, %s::jsonb,
                        'active', TRUE, 'unknown', %s::jsonb,
                        '', %s, 'table', 'published',
                        'browser_collection', 'browser_collection_records', 'row', %s
                    ) RETURNING *
                    """,
                    (
                        company_id,
                        source_id,
                        playbook_id,
                        command["title"],
                        resource_key,
                        json.dumps(extract_config, ensure_ascii=False),
                        json.dumps(
                            {
                                "source_type": "browser_collection_records",
                                "storage": "browser_collection_records",
                            },
                            ensure_ascii=False,
                        ),
                        json.dumps(command["policy_snapshot"], ensure_ascii=False),
                        json.dumps(dataset_meta, ensure_ascii=False),
                        playbook_id,
                        str(command["title"]).lower(),
                    ),
                )
                dataset = _row(cur.fetchone())

                cur.execute(
                    """
                    INSERT INTO playbooks (
                        company_id, playbook_id, version, title, description,
                        target, params_schema, playbook_body, status
                    ) VALUES (
                        %s, %s, %s, %s, %s,
                        %s::jsonb, %s::jsonb, %s::jsonb, 'draft'
                    ) RETURNING *
                    """,
                    (
                        company_id,
                        playbook_id,
                        version,
                        command["title"],
                        f"系统模板 {command['template_key']} v{command['template_version']}",
                        json.dumps(playbook_snapshot.get("target") or {}, ensure_ascii=False),
                        json.dumps(playbook_snapshot.get("params_schema") or {}, ensure_ascii=False),
                        json.dumps(playbook_snapshot, ensure_ascii=False),
                    ),
                )
                playbook = _row(cur.fetchone())

                credential_ref = auth_db._seal_json_payload(  # noqa: SLF001
                    {
                        "username": command["credential_username"],
                        "password": command["credential_password"],
                    }
                )
                profile_ref = browser_login_profile_ref(
                    playbook_body=playbook_snapshot,
                    username=command["credential_username"],
                )
                cur.execute(
                    """
                    INSERT INTO shop_runtime_bindings (
                        company_id, data_source_id, shop_id, playbook_id, agent_id,
                        egress_group, credential_ref, profile_status, playbook_status,
                        runtime_profile_ref
                    ) VALUES (
                        %s, %s, %s, %s, %s,
                        '', %s, 'verifying', 'ok', %s
                    ) RETURNING *
                    """,
                    (
                        company_id,
                        source_id,
                        source_code,
                        playbook_id,
                        command["agent_id"],
                        credential_ref,
                        profile_ref,
                    ),
                )
                binding = _row(cur.fetchone())

                cur.execute(
                    """
                    INSERT INTO browser_collection_task_configs (
                        company_id, data_source_id, shop_name, shop_key,
                        template_key, template_version, template_snapshot,
                        playbook_snapshot, policy_snapshot, handoff_channel_config_id,
                        handoff_owner, idempotency_key, created_by
                    ) VALUES (
                        %s, %s, %s, %s,
                        %s, %s, %s::jsonb,
                        %s::jsonb, %s::jsonb, %s,
                        %s::jsonb, %s, %s
                    ) RETURNING *
                    """,
                    (
                        company_id,
                        source_id,
                        command["shop_name"],
                        command["shop_key"],
                        command["template_key"],
                        command["template_version"],
                        json.dumps(command["template_snapshot"], ensure_ascii=False),
                        json.dumps(playbook_snapshot, ensure_ascii=False),
                        json.dumps(command["policy_snapshot"], ensure_ascii=False),
                        command["handoff_channel_config_id"],
                        json.dumps(command["handoff_owner"], ensure_ascii=False),
                        idempotency_key,
                        command.get("created_by"),
                    ),
                )
                task_config = _row(cur.fetchone())

                verification_date = command["verification_biz_date"]
                params = {
                    "biz_date": verification_date,
                    "shop_name": command["shop_name"],
                    "playbook_id": playbook_id,
                    "playbook_version": version,
                    "handoff_channel_config_id": command["handoff_channel_config_id"],
                    "handoff_owner": command["handoff_owner"],
                }
                payload = {
                    "dataset_id": str(dataset["id"]),
                    "dataset_code": playbook_id,
                    "biz_date": verification_date,
                    "verification": True,
                    "playbook_id": playbook_id,
                    "playbook_version": version,
                    "collection_driver": "browser_playbook_remote",
                    "params": params,
                }
                cur.execute(
                    """
                    INSERT INTO sync_jobs (
                        company_id, data_source_id, trigger_mode, resource_key,
                        idempotency_key, request_payload, is_verification
                    ) VALUES (
                        %s, %s, 'manual', %s, %s, %s::jsonb, TRUE
                    ) RETURNING *
                    """,
                    (
                        company_id,
                        source_id,
                        resource_key,
                        f"{idempotency_key}:verification",
                        json.dumps(payload, ensure_ascii=False),
                    ),
                )
                job = _row(cur.fetchone())

            conn.commit()
            return {
                "success": True,
                "status": "verification_pending",
                "source_id": source_id,
                "source": source,
                "dataset": dataset,
                "playbook": playbook,
                "binding": binding,
                "task_config": task_config,
                "verification_sync_job_id": str(job["id"]),
                "verification_biz_date": verification_date,
                "reused": False,
            }
        except Exception:
            conn.rollback()
            raise
