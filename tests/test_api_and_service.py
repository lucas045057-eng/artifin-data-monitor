from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from artifin_monitor.alerts.feishu import FeishuNotifier
from artifin_monitor.api import create_app
from artifin_monitor.clients.artifin import ArtifinClient
from artifin_monitor.clients.reference import TencentRefClient
from artifin_monitor.config import AppSettings
from artifin_monitor.models import Market, ProbeStatus, ProbeType
from artifin_monitor.probes import PROBE_REGISTRY
from artifin_monitor.scheduler import MonitorScheduler
from artifin_monitor.service import MonitorService
from artifin_monitor.storage.sqlite_store import MonitorStore

_REPO_ROOT = Path(__file__).resolve().parents[1]
_CONFIG_PATH = str(_REPO_ROOT / "config" / "monitors.yaml")


def _tencent_mock_transport() -> httpx.MockTransport:
    def _line(code: str, name: str, price: float, open_p: float, ts: str) -> str:
        fields = [""] * 45
        fields[0] = "1"
        fields[1] = name
        fields[3] = f"{price:.2f}"
        fields[4] = f"{open_p * 0.995:.2f}"
        fields[5] = f"{open_p:.2f}"
        fields[30] = ts
        fields[33] = f"{price * 1.01:.2f}"
        fields[34] = f"{price * 0.99:.2f}"
        fields[39] = "21.5"
        return f'v_{code}="{"~".join(fields)}";'

    sample_body = "\n".join(
        [
            _line("sh600519", "贵州茅台", 1525.0, 1520.0, "20261210103000"),
            _line("sz000001", "平安银行", 11.40, 11.35, "20261210103000"),
            _line("sz300750", "宁德时代", 268.0, 266.0, "20261210103000"),
            _line("sh510300", "沪深300ETF", 4.02, 4.00, "20261210103000"),
            _line("sh000300", "沪深300", 3960.0, 3950.0, "20261210103000"),
            _line("hk00700", "腾讯控股", 412.0, 410.0, "2026/12/10 10:30:00"),
            _line("hk09988", "阿里巴巴-W", 96.5, 96.0, "2026/12/10 10:30:00"),
            _line("hk03690", "美团-W", 162.0, 160.0, "2026/12/10 10:30:00"),
            _line("usAAPL", "苹果", 244.5, 243.0, "2026-12-09 16:00:01"),
            _line("usNVDA", "英伟达", 138.5, 137.0, "2026-12-09 16:00:01"),
            _line("usTSLA", "特斯拉", 388.0, 385.0, "2026-12-09 16:00:01"),
        ]
    )

    def handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=sample_body.encode("gb18030"))

    return httpx.MockTransport(handler)


@pytest.mark.asyncio
async def test_artifin_client_boundary_parsing_and_fallbacks() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/healthz":
            return httpx.Response(200, json={"status": "ok"})
        if path == "/internal/market/quote/600519.SH":
            return httpx.Response(
                200,
                json={
                    "ok": True,
                    "data": {
                        "symbol": "600519.SH",
                        "price": 1525.0,
                        "open": 1520.0,
                        "quote_type": "realtime",
                    },
                },
            )
        if path == "/internal/market/quote/BAD.SH":
            return httpx.Response(
                200,
                json={
                    "ok": False,
                    "error": {
                        "code": "CURRENT_PRICE_UNAVAILABLE",
                        "message": "provider returned null",
                    },
                },
            )
        if path == "/v1/datasets/cn_stock_call_auction/rows":
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "trade_date": "2026-12-10",
                            "symbol": "600519.SH",
                            "indicative_price": 1520.0,
                            "matched_volume": 200000,
                        }
                    ]
                },
            )
        if path == "/internal/market/trade-calendar":
            return httpx.Response(
                200,
                json={
                    "ok": True,
                    "data": [
                        {"trade_date": "2026-12-08", "is_open": True},
                        {"trade_date": "2026-12-09", "is_open": False},
                        {"cal_date": "2026-12-10", "is_open": 1},
                    ],
                },
            )
        if path == "/data-status":
            return httpx.Response(404, json={"detail": "Not Found"})
        if path == "/internal/market/data-status":
            return httpx.Response(
                200,
                json={"ok": True, "data": {"datasets": [{"dataset": "cn_stock_daily", "status": "ok"}]}},
            )
        return httpx.Response(404, json={"detail": "unknown"})

    async with ArtifinClient(
        base_url="https://data.artifin.ai",
        api_key="arti_ak_test",
        transport=httpx.MockTransport(handler),
    ) as client:
        hz = await client.healthz()
        assert hz.ok is True

        q_ok = await client.get_quote("600519.SH", market="CN")
        assert q_ok.ok is True and q_ok.data is not None and q_ok.data.price == 1525.0

        q_bad = await client.get_quote("BAD.SH", market="CN")
        assert q_bad.ok is False and q_bad.error_code == "CURRENT_PRICE_UNAVAILABLE"

        ca = await client.get_call_auction_rows("2026-12-10", "2026-12-10")
        assert ca.ok is True and ca.data is not None and len(ca.data) == 1

        cal = await client.get_trade_calendar("CN", "2026-12-08", "2026-12-10")
        assert cal.ok is True and cal.data == ["2026-12-08", "2026-12-10"]

        ds = await client.get_data_status()
        assert ds.ok is True and ds.data is not None and "datasets" in ds.data


def test_sqlite_store_timeliness_tracker_preserves_earliest(tmp_path: Path) -> None:
    store = MonitorStore(tmp_path / "nested" / "monitor.db")
    try:
        r1 = store.record_timeliness_observation(
            Market.CN,
            "2026-12-10",
            finality="provisional",
            observed_at="2026-12-10T15:12:00+08:00",
        )
        assert r1["t1_provisional_at"] == "2026-12-10T15:12:00+08:00"
        assert r1["t2_final_at"] is None

        # Later provisional poll does not overwrite earliest T1.
        r2 = store.record_timeliness_observation(
            Market.CN,
            "2026-12-10",
            finality="provisional",
            observed_at="2026-12-10T15:25:00+08:00",
        )
        assert r2["t1_provisional_at"] == "2026-12-10T15:12:00+08:00"

        # Final poll records T2 while keeping T1 intact.
        r3 = store.record_timeliness_observation(
            Market.CN,
            "2026-12-10",
            finality="final",
            observed_at="2026-12-10T15:52:00+08:00",
        )
        assert r3["t1_provisional_at"] == "2026-12-10T15:12:00+08:00"
        assert r3["t2_final_at"] == "2026-12-10T15:52:00+08:00"
    finally:
        store.close()


def test_fastapi_demo_hybrid_endpoints_and_config_sanitization(tmp_path: Path) -> None:
    settings = AppSettings(
        arti_data_base_url="https://data.artifin.ai",
        arti_data_api_key="",
        feishu_webhook_url="",
        feishu_webhook_secret="super-secret-do-not-expose",
        monitor_config_path=_CONFIG_PATH,
        sqlite_db_path=str(tmp_path / "demo.db"),
        enable_scheduler=False,
    )
    artifin = ArtifinClient(
        base_url="https://data.artifin.ai",
        transport=httpx.MockTransport(lambda _req: httpx.Response(200, json={"status": "ok"})),
    )
    ref = TencentRefClient(transport=_tencent_mock_transport())
    service = MonitorService(settings, artifin_client=artifin, ref_client=ref)
    app = create_app(settings, service=service)

    with TestClient(app) as client:
        hz = client.get("/healthz")
        assert hz.status_code == 200
        assert hz.json()["status"] == "ok"
        assert hz.json()["mode"] == "demo"

        dash_all = client.get("/api/dashboard")
        assert dash_all.status_code == 200
        body = dash_all.json()
        assert body["mode"] == "demo"
        assert body["healthz_ok"] is True
        assert len(body["quote_checks"]) == 11
        assert len(body["call_auction_checks"]) == 3
        assert len(body["daily_completeness"]) == 11
        assert len(body["daily_timeliness"]) == 42  # 14 days * 3 markets
        assert len(body["alerts"]) == 2
        assert any(q["quote_type"] == "delayed" and q["status"] == "degraded" for q in body["quote_checks"])

        # Market filtering narrows results and recomputes DashboardSummary.
        dash_hk = client.get("/api/dashboard?market=HK")
        assert dash_hk.status_code == 200
        hk_body = dash_hk.json()
        assert {q["market"] for q in hk_body["quote_checks"]} == {"HK"}
        assert len(hk_body["quote_checks"]) == 3
        assert hk_body["call_auction_checks"] == []

        bad_mkt = client.get("/api/dashboard?market=INVALID")
        assert bad_mkt.status_code == 400

        run_res = client.post("/api/probes/run", json={"probe_type": "quote", "market": "CN"})
        assert run_res.status_code == 200
        assert run_res.json()["ok"] is True
        assert run_res.json()["mode"] == "demo"
        assert run_res.json()["runs_count"] == 1

        alerts_res = client.get("/api/alerts?limit=10")
        assert alerts_res.status_code == 200
        assert len(alerts_res.json()["items"]) == 2

        feishu_res = client.post("/api/alerts/test-feishu", json={"dry_run": False})
        assert feishu_res.status_code == 200
        assert feishu_res.json()["ok"] is True
        assert feishu_res.json()["dry_run"] is True
        assert feishu_res.json()["error"] is None
        assert feishu_res.json()["card_payload"]["msg_type"] == "interactive"

        cfg_res = client.get("/api/config")
        assert cfg_res.status_code == 200
        cfg_text = json.dumps(cfg_res.json())
        assert "super-secret-do-not-expose" not in cfg_text
        assert "arti_data_api_key" not in cfg_res.json()
        assert "feishu_webhook_secret" not in cfg_res.json()

    service.store.close()


@pytest.mark.asyncio
async def test_live_mode_all_probes_and_feishu_alert_dispatch(tmp_path: Path) -> None:
    assert set(PROBE_REGISTRY.keys()) == set(ProbeType)

    degrade_symbol = {"active": True}
    feishu_calls: list[dict[str, object]] = []

    def artifin_handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        assert request.headers.get("X-API-Key") == "arti_ak_live_key"
        if path == "/healthz":
            return httpx.Response(200, json={"status": "ok"})
        if path == "/data-status":
            return httpx.Response(
                200,
                json={"ok": True, "data": {"datasets": [{"dataset": "cn_stock_daily", "status": "ok"}]}},
            )
        if path == "/internal/market/data-quality":
            return httpx.Response(
                200,
                json={"ok": True, "data": {"items": [{"dataset": "cn_stock_daily", "quality_gate": "passed"}]}},
            )
        if path.startswith("/internal/market/quote/"):
            symbol = path.rsplit("/", 1)[-1]
            cn_prices = {
                "600519.SH": (1525.0, 1520.0),
                "000001.SZ": (11.40, 11.35),
                "300750.SZ": (268.0, 266.0),
                "510300.SH": (4.02, 4.00),
                "000300.SH": (3960.0, 3950.0),
            }
            price_val, open_val = cn_prices.get(symbol, (100.0, 100.0))
            if symbol == "600519.SH" and degrade_symbol["active"]:
                return httpx.Response(
                    200,
                    json={
                        "ok": True,
                        "data": {
                            "symbol": symbol,
                            "price": price_val,
                            "open": open_val,
                            "quote_type": "delayed",
                            "fallback_reason": "live_source_timeout",
                            "as_of": "2026-12-10T10:29:50+08:00",
                        },
                    },
                )
            return httpx.Response(
                200,
                json={
                    "ok": True,
                    "data": {
                        "symbol": symbol,
                        "price": price_val,
                        "open": open_val,
                        "quote_type": "realtime",
                        "as_of": "2026-12-10T10:29:50+08:00",
                    },
                },
            )
        if path == "/v1/datasets/cn_stock_call_auction/rows":
            return httpx.Response(
                200,
                json={
                    "items": [
                        {"trade_date": "2026-12-10", "symbol": "600519.SH", "indicative_price": 1520.0},
                        {"trade_date": "2026-12-10", "symbol": "000001.SZ", "indicative_price": 11.35},
                        {"trade_date": "2026-12-10", "symbol": "300750.SZ", "indicative_price": 266.0},
                    ]
                },
            )
        if path == "/internal/market/trade-calendar":
            return httpx.Response(
                200,
                json={"ok": True, "data": ["2026-12-08", "2026-12-09"]},
            )
        if path.startswith("/internal/market/daily-bars/"):
            return httpx.Response(
                200,
                json={
                    "ok": True,
                    "data": [
                        {
                            "trade_date": "2026-12-08",
                            "open": 100.0,
                            "high": 102.0,
                            "low": 99.0,
                            "close": 101.0,
                            "pe": 20.0,
                            "finality": "final",
                            "ingested_at": "2026-12-08T15:40:00+08:00",
                        },
                        {
                            "trade_date": "2026-12-09",
                            "open": 101.0,
                            "high": 103.0,
                            "low": 100.0,
                            "close": 102.0,
                            "pe": 20.2,
                            "finality": "final",
                            "ingested_at": "2026-12-09T15:45:00+08:00",
                        },
                    ],
                },
            )
        return httpx.Response(404, json={"detail": f"unhandled {path}"})

    def feishu_handler(request: httpx.Request) -> httpx.Response:
        feishu_calls.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(200, json={"code": 0})

    settings = AppSettings(
        arti_data_base_url="https://data.artifin.ai",
        arti_data_api_key="arti_ak_live_key",
        feishu_webhook_url="https://open.feishu.cn/open-apis/bot/v2/hook/live-test",
        monitor_config_path=_CONFIG_PATH,
        sqlite_db_path=str(tmp_path / "live.db"),
        enable_scheduler=False,
    )
    service = MonitorService(
        settings,
        artifin_client=ArtifinClient(
            base_url=settings.arti_data_base_url,
            api_key=settings.arti_data_api_key,
            transport=httpx.MockTransport(artifin_handler),
        ),
        ref_client=TencentRefClient(transport=_tencent_mock_transport()),
        notifier=FeishuNotifier(
            webhook_url=settings.feishu_webhook_url,
            transport=httpx.MockTransport(feishu_handler),
        ),
    )

    try:
        # 10:30 CST == 02:30 UTC (active CN session)
        now = datetime(2026, 12, 10, 2, 30, 0, tzinfo=timezone.utc)
        runs = await service.run_probes(market=Market.CN, now_utc=now)
        assert {r.probe_type for r in runs} == set(ProbeType)
        assert all(not r.is_demo for r in runs)

        snap = service.get_dashboard_snapshot(market_filter=Market.CN)
        assert snap.mode == "live"
        assert snap.healthz_ok is True
        assert any(q.symbol == "600519.SH" and q.status == ProbeStatus.DEGRADED for q in snap.quote_checks)
        assert len(feishu_calls) >= 1

        # Verify scheduler registers expected CN/HK/US jobs.
        scheduler = MonitorScheduler(service)
        job_ids = {j["id"] for j in scheduler.list_jobs()}
        assert {"platform_status_5m", "cn_call_auction", "cn_quote_session", "hk_quote_session", "us_quote_session"} <= job_ids

        # Recover 600519.SH quote and ensure RECOVERY card dispatches.
        degrade_symbol["active"] = False
        prev_calls = len(feishu_calls)
        await service.run_probes(probe_type=ProbeType.QUOTE, market=Market.CN, now_utc=now)
        assert len(feishu_calls) == prev_calls + 1
        assert feishu_calls[-1]["card"]["header"]["template"] == "green"
    finally:
        await service.aclose()
