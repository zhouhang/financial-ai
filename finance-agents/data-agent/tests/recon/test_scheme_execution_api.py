from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from graphs.recon import auto_run_api


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(auto_run_api.router)
    return TestClient(app)


def test_scheme_manifest_endpoint(monkeypatch) -> None:
    async def fake_manifest(auth_token: str) -> dict:
        assert auth_token == "token"
        return {
            "success": True,
            "schemes": [{"scheme_code": "scheme_bokuan_pdd", "scheme_name": "博宽拼多多订单账单对账"}],
        }

    monkeypatch.setattr(auto_run_api, "list_scheme_manifest", fake_manifest)

    response = _client().get("/recon/schemes/manifest", headers={"authorization": "Bearer token"})

    assert response.status_code == 200
    assert response.json()["schemes"][0]["scheme_code"] == "scheme_bokuan_pdd"


def test_scheme_manifest_endpoint_returns_400_for_service_failure(monkeypatch) -> None:
    async def fake_manifest(auth_token: str) -> dict:
        assert auth_token == "token"
        return {"success": False, "error": "读取对账方案失败"}

    monkeypatch.setattr(auto_run_api, "list_scheme_manifest", fake_manifest)

    response = _client().get("/recon/schemes/manifest", headers={"authorization": "Bearer token"})

    assert response.status_code == 400
    assert response.json()["detail"] == "读取对账方案失败"


def test_scheme_readiness_endpoint(monkeypatch) -> None:
    async def fake_readiness(auth_token: str, scheme_code: str, date_range: dict) -> dict:
        assert auth_token == "token"
        assert scheme_code == "scheme_bokuan_pdd"
        assert date_range == {"start": "2026-06-10", "end_exclusive": "2026-06-11"}
        return {"success": True, "ready": True, "sides": []}

    monkeypatch.setattr(auto_run_api, "check_scheme_readiness", fake_readiness)

    response = _client().post(
        "/recon/schemes/scheme_bokuan_pdd/readiness",
        headers={"authorization": "Bearer token"},
        json={"date_range": {"start": "2026-06-10", "end_exclusive": "2026-06-11"}},
    )

    assert response.status_code == 200
    assert response.json()["ready"] is True


def test_scheme_run_endpoint(monkeypatch) -> None:
    async def fake_execute_scheme_range(
        *,
        auth_token: str,
        scheme_code: str,
        date_range: dict,
        trigger_mode: str,
        run_context: dict,
    ) -> dict:
        assert auth_token == "token"
        assert scheme_code == "scheme_bokuan_pdd"
        assert date_range == {"start": "2026-06-10", "end_exclusive": "2026-06-12"}
        assert trigger_mode == "enterprise_ai"
        assert run_context == {"request_id": "req-1"}
        return {
            "success": True,
            "status": "completed",
            "scheme_code": scheme_code,
            "runs": [{"biz_date": "2026-06-10", "run": {"id": "run-1"}}],
        }

    monkeypatch.setattr(auto_run_api, "execute_scheme_range", fake_execute_scheme_range)

    response = _client().post(
        "/recon/schemes/scheme_bokuan_pdd/run",
        headers={"authorization": "Bearer token"},
        json={
            "date_range": {"start": "2026-06-10", "end_exclusive": "2026-06-12"},
            "run_context": {"request_id": "req-1"},
        },
    )

    assert response.status_code == 200
    assert response.json()["status"] == "completed"
    assert response.json()["runs"][0]["run"]["id"] == "run-1"


def test_scheme_readiness_endpoint_returns_400_for_invalid_date_range(monkeypatch) -> None:
    async def fake_readiness(auth_token: str, scheme_code: str, date_range: dict) -> dict:
        raise ValueError("end_exclusive 必须晚于 start")

    monkeypatch.setattr(auto_run_api, "check_scheme_readiness", fake_readiness)

    response = _client().post(
        "/recon/schemes/scheme_bokuan_pdd/readiness",
        headers={"authorization": "Bearer token"},
        json={"date_range": {"start": "2026-06-11", "end_exclusive": "2026-06-10"}},
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "end_exclusive 必须晚于 start"


def test_scheme_readiness_endpoint_returns_400_for_service_failure(monkeypatch) -> None:
    async def fake_readiness(auth_token: str, scheme_code: str, date_range: dict) -> dict:
        assert auth_token == "token"
        assert scheme_code == "scheme_bokuan_pdd"
        return {"success": False, "error": "绑定查询失败"}

    monkeypatch.setattr(auto_run_api, "check_scheme_readiness", fake_readiness)

    response = _client().post(
        "/recon/schemes/scheme_bokuan_pdd/readiness",
        headers={"authorization": "Bearer token"},
        json={"date_range": {"start": "2026-06-10", "end_exclusive": "2026-06-11"}},
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "绑定查询失败"


def test_scheme_manifest_endpoint_requires_auth_token() -> None:
    response = _client().get("/recon/schemes/manifest")

    assert response.status_code == 401


def test_scheme_readiness_endpoint_requires_auth_token() -> None:
    response = _client().post(
        "/recon/schemes/scheme_bokuan_pdd/readiness",
        json={"date_range": {"start": "2026-06-10", "end_exclusive": "2026-06-11"}},
    )

    assert response.status_code == 401
