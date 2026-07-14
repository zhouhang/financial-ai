from __future__ import annotations

from contextlib import nullcontext

import pytest

from tools import data_sources


def _install(monkeypatch, *, is_verification: bool):
    job = {
        "id": "job-1",
        "company_id": "company-1",
        "data_source_id": "source-1",
        "resource_key": "orders@1",
        "job_status": "running",
        "is_verification": is_verification,
        "request_payload": {
            "dataset_id": "dataset-1",
            "dataset_code": "orders",
            "biz_date": "2026-07-12",
        },
    }
    calls = {"records": 0, "files": 0}
    monkeypatch.setattr(data_sources, "_require_scheduler_user", lambda _token: {})
    monkeypatch.setattr(
        data_sources.auth_db,
        "browser_sync_job_transition_lock",
        lambda _sync_job_id: nullcontext(),
    )
    monkeypatch.setattr(
        data_sources.auth_db, "get_unified_sync_job_by_id", lambda _sync_job_id: job
    )
    monkeypatch.setattr(
        data_sources.auth_db, "guard_browser_sync_job_worker_active", lambda **_kwargs: job
    )
    monkeypatch.setattr(
        data_sources.auth_db,
        "get_shop_runtime_binding_for_source",
        lambda **_kwargs: {"shop_id": "shop-1", "playbook_id": "orders"},
    )
    monkeypatch.setattr(
        data_sources.auth_db,
        "upsert_browser_collection_records",
        lambda **_kwargs: calls.__setitem__("records", calls["records"] + 1)
        or {"record_count": 1},
    )
    monkeypatch.setattr(
        data_sources.auth_db,
        "insert_browser_capture_files",
        lambda **_kwargs: calls.__setitem__("files", calls["files"] + 1)
        or {"inserted_count": 1},
    )
    monkeypatch.setattr(
        data_sources.auth_db,
        "mark_browser_sync_job_success",
        lambda **_kwargs: {**job, "job_status": "success"},
    )
    monkeypatch.setattr(
        data_sources.auth_db,
        "update_unified_data_source_dataset_health",
        lambda **_kwargs: None,
    )
    monkeypatch.setattr(
        data_sources.auth_db,
        "cancel_open_handoff_sessions_for_sync_job",
        lambda **_kwargs: None,
    )
    monkeypatch.setattr(
        data_sources,
        "_auto_finalize_browser_verification_job",
        lambda **_kwargs: {"success": True} if is_verification else {},
    )
    monkeypatch.setattr(
        data_sources.auth_db,
        "update_unified_data_source_dataset_schema_columns",
        lambda **_kwargs: None,
    )
    monkeypatch.setattr(
        data_sources.auth_db,
        "has_recent_nonempty_browser_collection",
        lambda **_kwargs: False,
    )
    return calls


@pytest.mark.asyncio
async def test_verification_completion_skips_records_and_files(monkeypatch) -> None:
    calls = _install(monkeypatch, is_verification=True)

    result = await data_sources._handle_browser_sync_job_complete(
        {
            "worker_token": "system",
            "sync_job_id": "job-1",
            "records": [{"id": "O1"}],
            "capture_files": [{"storage_path": "orders.xlsx"}],
            "summary": {"record_count": 1},
        }
    )

    assert calls == {"records": 0, "files": 0}
    assert result["summary"]["verification_only"] is True
    assert result["summary"]["observed_record_count"] == 1
    assert result["auto_finalize"]["success"] is True


@pytest.mark.asyncio
async def test_normal_completion_still_publishes_records_and_files(monkeypatch) -> None:
    calls = _install(monkeypatch, is_verification=False)

    await data_sources._handle_browser_sync_job_complete(
        {
            "worker_token": "system",
            "sync_job_id": "job-1",
            "records": [{"id": "O1"}],
            "capture_files": [{"storage_path": "orders.xlsx"}],
            "summary": {"record_count": 1},
        }
    )

    assert calls == {"records": 1, "files": 1}
