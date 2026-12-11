from __future__ import annotations

import asyncio
import hmac
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import Body, Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from artifin_monitor.alerts.feishu import FeishuSendResult
from artifin_monitor.config import AppSettings
from artifin_monitor.models import DashboardSnapshot, Market, ProbeType
from artifin_monitor.scheduler import MonitorScheduler
from artifin_monitor.service import MonitorService


class RunProbesRequest(BaseModel):
    probe_type: str = "all"
    market: str = "ALL"
    notify: bool = True


class TestFeishuRequest(BaseModel):
    dry_run: bool = False


class TestFeishuApiResponse(BaseModel):
    ok: bool
    sent: bool
    dry_run: bool = False
    status_code: int | None = None
    error: str | None = None
    card_payload: dict[str, Any]


def _parse_market_param(value: str) -> Market | None:
    cleaned = value.strip().upper()
    if not cleaned or cleaned == "ALL":
        return None
    try:
        return Market(cleaned)
    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid market {value!r}. Expected ALL, CN, HK, or US.",
        ) from exc


def _parse_probe_param(value: str) -> ProbeType | None:
    cleaned = value.strip().lower()
    if not cleaned or cleaned == "all":
        return None
    try:
        return ProbeType(cleaned)
    except ValueError as exc:
        valid = ", ".join(["all", *(p.value for p in ProbeType)])
        raise HTTPException(
            status_code=400,
            detail=f"Invalid probe_type {value!r}. Expected one of: {valid}.",
        ) from exc


def create_app(
    settings: AppSettings | None = None,
    *,
    service: MonitorService | None = None,
    init_on_startup: bool = True,
) -> FastAPI:
    app_settings = settings or AppSettings()
    owns_service = service is None

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        svc = service or getattr(app.state, "service", None) or MonitorService(app_settings)
        app.state.service = svc
        if init_on_startup:
            await svc.ensure_initial_data()

        scheduler: MonitorScheduler | None = None
        if app_settings.enable_scheduler:
            scheduler = MonitorScheduler(svc)
            scheduler.start()
        app.state.scheduler = scheduler

        try:
            yield
        finally:
            if scheduler is not None:
                scheduler.shutdown()
            if owns_service:
                await svc.aclose()

    app = FastAPI(
        title="Artifin Data Monitor",
        version="0.1.0",
        lifespan=lifespan,
    )

    def _svc() -> MonitorService:
        svc = getattr(app.state, "service", None)
        if svc is None:
            svc = service or MonitorService(app_settings)
            app.state.service = svc
        return svc

    async def _ensure_initialized(svc: MonitorService) -> None:
        is_demo_filter = False if svc.settings.has_api_key else None
        has_runs = await asyncio.to_thread(svc.store.has_any_runs, is_demo=is_demo_filter)
        if not has_runs:
            await svc.ensure_initial_data(notify=False)

    def _verify_mutation_request(request: Request) -> None:
        content_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
        if content_type != "application/json":
            raise HTTPException(
                status_code=415,
                detail="Content-Type must be application/json",
            )
        expected_token = app_settings.admin_api_token.strip()
        if not expected_token:
            return
        supplied = request.headers.get("x-admin-token", "").strip()
        if not supplied:
            auth_header = request.headers.get("authorization", "").strip()
            if auth_header.lower().startswith("bearer "):
                supplied = auth_header[7:].strip()
        if not supplied or not hmac.compare_digest(supplied, expected_token):
            raise HTTPException(status_code=401, detail="Invalid or missing admin token")

    @app.get("/healthz")
    async def healthz() -> dict[str, Any]:
        svc = _svc()
        return {
            "status": "ok",
            "mode": "live" if svc.settings.has_api_key else "demo",
            "has_api_key": svc.settings.has_api_key,
            "feishu_configured": svc.notifier.is_configured,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }

    @app.get("/api/dashboard", response_model=DashboardSnapshot)
    async def get_dashboard(market: str = Query(default="ALL")) -> DashboardSnapshot:
        mkt = _parse_market_param(market)
        svc = _svc()
        await _ensure_initialized(svc)
        return await asyncio.to_thread(svc.get_dashboard_snapshot, mkt)

    @app.post("/api/probes/run")
    async def run_probes(
        request: RunProbesRequest | None = Body(default=None),
        _: None = Depends(_verify_mutation_request),
    ) -> dict[str, Any]:
        req = request or RunProbesRequest()
        mkt = _parse_market_param(req.market)
        probe = _parse_probe_param(req.probe_type)
        svc = _svc()
        runs = await svc.run_probes(
            probe_type=probe or "all",
            market=mkt,
            notify=req.notify,
        )
        snapshot = await asyncio.to_thread(svc.get_dashboard_snapshot, mkt)
        return {
            "ok": True,
            "mode": snapshot.mode,
            "runs_count": len(runs),
            "runs": [r.model_dump() for r in runs],
            "snapshot": snapshot.model_dump(),
        }

    @app.get("/api/alerts")
    async def get_alerts(
        limit: int = Query(default=50, ge=1, le=200),
        market: str = Query(default="ALL"),
    ) -> dict[str, Any]:
        mkt = _parse_market_param(market)
        svc = _svc()
        items, active_count = await asyncio.to_thread(
            lambda: (
                svc.store.list_alerts(limit=limit, market=mkt),
                svc.store.count_active_alerts(market=mkt),
            )
        )
        return {
            "items": [item.model_dump() for item in items],
            "active_count": active_count,
        }

    @app.post("/api/alerts/test-feishu", response_model=TestFeishuApiResponse)
    async def test_feishu(
        request: TestFeishuRequest | None = Body(default=None),
        _: None = Depends(_verify_mutation_request),
    ) -> TestFeishuApiResponse:
        req = request or TestFeishuRequest()
        svc = _svc()
        await _ensure_initialized(svc)
        result: FeishuSendResult = await svc.send_test_feishu(dry_run=req.dry_run)
        is_expected_dry_run = result.dry_run and (
            result.error is None or "dry-run" in result.error.lower()
        )
        sanitized_payload = {
            k: v for k, v in result.payload.items() if k not in {"sign", "timestamp"}
        }
        return TestFeishuApiResponse(
            ok=result.error is None or is_expected_dry_run,
            sent=result.sent,
            dry_run=result.dry_run,
            status_code=result.status_code,
            error=None if is_expected_dry_run else result.error,
            card_payload=sanitized_payload,
        )

    @app.get("/api/config")
    async def get_config() -> dict[str, Any]:
        return _svc().get_sanitized_config()

    static_dir = Path(__file__).resolve().parent / "static"
    index_file = static_dir / "index.html"
    if index_file.is_file():
        assets_dir = static_dir / "assets"
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")

        static_root = static_dir.resolve()

        @app.get("/{full_path:path}", include_in_schema=False)
        async def serve_spa(full_path: str) -> FileResponse:
            if full_path == "api" or full_path.startswith("api/") or full_path == "healthz":
                raise HTTPException(status_code=404, detail="Not found")
            if full_path:
                candidate = (static_root / full_path).resolve()
                if candidate.is_file() and static_root in candidate.parents:
                    return FileResponse(candidate)
            return FileResponse(index_file)

    return app
