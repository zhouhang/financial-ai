from __future__ import annotations

import argparse
import copy
import hashlib
import json
from collections import defaultdict
from pathlib import Path
from typing import Any

import psycopg2.extras

from auth import db as auth_db


TOP_LEVEL_INSTANCE_KEYS = {"id", "playbook_id", "title", "description"}


def normalize_playbook(body: dict[str, Any]) -> dict[str, Any]:
    normalized = copy.deepcopy(body)
    for key in TOP_LEVEL_INSTANCE_KEYS:
        normalized.pop(key, None)
    return normalized


def fingerprint(body: dict[str, Any]) -> str:
    payload = json.dumps(
        normalize_playbook(body), ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def load_active_playbooks(company_id: str) -> list[dict[str, Any]]:
    with auth_db.get_conn() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                """
                SELECT p.playbook_id, p.version, p.title, p.playbook_body,
                       p.playbook_body->'target'->>'platform' AS platform,
                       p.playbook_body->'target'->>'business_object' AS business_object,
                       COUNT(sj.id) FILTER (WHERE sj.job_status = 'success') AS success_count,
                       MAX(sj.completed_at) FILTER (WHERE sj.job_status = 'success') AS latest_success
                FROM playbooks p
                LEFT JOIN shop_runtime_bindings b
                  ON b.company_id = p.company_id AND b.playbook_id = p.playbook_id
                LEFT JOIN sync_jobs sj
                  ON sj.company_id = b.company_id AND sj.data_source_id = b.data_source_id
                WHERE p.company_id = %s AND p.status = 'active'
                GROUP BY p.playbook_id, p.version, p.title, p.playbook_body
                ORDER BY p.title
                """,
                (company_id,),
            )
            rows = []
            for raw in cur.fetchall():
                row = auth_db._normalize_record(dict(raw))  # noqa: SLF001
                row["success_count"] = int(row.get("success_count") or 0)
                row["fingerprint"] = fingerprint(dict(row.get("playbook_body") or {}))
                rows.append(row)
            return rows


def build_inventory(rows: list[dict[str, Any]]) -> dict[str, Any]:
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        groups[str(row["fingerprint"])].append(row)

    variants = []
    for digest, members in groups.items():
        members.sort(
            key=lambda item: (
                int(item.get("success_count") or 0),
                str(item.get("latest_success") or ""),
            ),
            reverse=True,
        )
        representative = members[0]
        variants.append(
            {
                "fingerprint": digest,
                "count": len(members),
                "platform": representative.get("platform") or "",
                "business_object": representative.get("business_object") or "",
                "titles": [str(item.get("title") or "") for item in members],
                "playbook_ids": [str(item.get("playbook_id") or "") for item in members],
                "representative_playbook_id": representative.get("playbook_id") or "",
                "representative_success_count": representative.get("success_count") or 0,
                "latest_success": representative.get("latest_success") or "",
                "normalized_body": normalize_playbook(
                    dict(representative.get("playbook_body") or {})
                ),
            }
        )
    variants.sort(
        key=lambda item: (
            str(item["platform"]),
            str(item["business_object"]),
            -int(item["count"]),
        )
    )
    return {
        "active_playbook_count": len(rows),
        "variant_count": len(variants),
        "variants": variants,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="生成浏览器 Playbook 只读归类报告")
    parser.add_argument("--company-id", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    report = build_inventory(load_active_playbooks(args.company_id))
    args.output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2, default=str) + "\n",
        encoding="utf-8",
    )
    print(
        f"active_playbooks={report['active_playbook_count']} "
        f"variants={report['variant_count']} output={args.output}"
    )


if __name__ == "__main__":
    main()
