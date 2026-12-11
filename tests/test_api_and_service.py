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
from artifin_monitor.models import AssetClass, Market, MarketConfig, ProbeStatus, ProbeType, SymbolConfig
from artifin_monitor.probes import PROBE_REGISTRY, ProbeContext, get_probe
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
        assert r1["t1_provisional_at"] == "2026-12-10T07:12:00+00:00"
        assert r1["t2_final_at"] is None

        # Later provisional poll (even with +00:00 offset) does not overwrite earliest T1.
        r2 = store.record_timeliness_observation(
            Market.CN,
            "2026-12-10",
            finality="provisional",
            observed_at="2026-12-10T07:55:00+00:00",
        )
        assert r2["t1_provisional_at"] == "2026-12-10T07:12:00+00:00"

        # Earlier US observation across midnight UTC (-05:00 vs +00:00) wins chronologically.
        store.record_timeliness_observation(
            Market.US,
            "2026-12-10",
            finality="provisional",
            observed_at="2026-12-11T00:10:00+00:00",
        )
        us_early = store.record_timeliness_observation(
            Market.US,
            "2026-12-10",
            finality="provisional",
            observed_at="2026-12-10T16:20:00-05:00",
        )
        assert us_early["t1_provisional_at"] == "2026-12-10T21:20:00+00:00"

        # Final poll records T2 while keeping T1 intact.
        r3 = store.record_timeliness_observation(
            Market.CN,
            "2026-12-10",
            finality="final",
            observed_at="2026-12-10T15:52:00+08:00",
        )
        assert r3["t1_provisional_at"] == "2026-12-10T07:12:00+00:00"
        assert r3["t2_final_at"] == "2026-12-10T07:52:00+00:00"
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
                json={"ok": True, "data": ["2026-12-08", "2026-12-09", "2026-12-10"]},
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
        unprobed_slots = [s for s in snap.quote_slots if s.slot_id != "cn_intraday_am"]
        assert all(s.sample_count == 0 and s.status == ProbeStatus.OK for s in unprobed_slots)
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


@pytest.mark.asyncio
async def test_artifin_client_meta_fallback_v1_routes_and_healthz_rejection() -> None:
    seen: list[tuple[str, dict[str, str]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.url.path, dict(request.url.params)))
        if request.url.path == "/healthz":
            return httpx.Response(200, text="<html>maintenance</html>")
        if request.url.raw_path.startswith(b"/internal/market/quote/BRK%2FB"):
            return httpx.Response(
                200,
                json={
                    "ok": True,
                    "data": {"symbol": "BRK/B", "price": 450.0, "open": 448.0, "quote_type": "realtime"},
                    "meta": {"fallback_used": True, "fallback_reason": "primary_feed_timeout"},
                },
            )
        if request.url.path == "/v1/cn/etf/510300.SH/daily":
            return httpx.Response(200, json={"items": [{"trade_date": "2026-12-09", "open": 4.0, "close": 4.02}]})
        if request.url.path == "/v1/cn/index/000300.SH/daily":
            return httpx.Response(200, json={"items": [{"trade_date": "2026-12-09", "open": 3950.0, "close": 3960.0}]})
        if request.url.path == "/v1/datasets/cn_stock_call_auction/rows":
            assert "Authorization" not in request.headers
            assert request.headers.get("X-API-Key") == "arti_ak_test"
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "trade_date": "2026-12-10",
                            "symbol": "600199",
                            "exchange": "SH",
                            "indicative_price": 7.29,
                            "matched_volume": 200000,
                        }
                    ]
                },
            )
        if request.url.path == "/data-status":
            return httpx.Response(
                200,
                json={
                    "summary": {"total": 1, "healthy": 0, "stale": 1},
                    "datasets": [
                        {
                            "dataset": "cn_stock_chip",
                            "pipeline": "daily_cn_stock",
                            "status": "stale",
                            "last_success_at": "2026-10-07T09:12:12+00:00",
                            "last_rows_written": 5561,
                            "staleness_hours": 1534.9,
                            "max_staleness_hours": 30,
                        }
                    ],
                },
            )
        return httpx.Response(404)

    async with ArtifinClient("https://data.artifin.ai", "arti_ak_test", transport=httpx.MockTransport(handler)) as client:
        hz = await client.healthz()
        assert hz.ok is False and hz.error_code == "INVALID_HEALTHZ"

        q = await client.get_quote("BRK/B", market="US")
        assert q.ok is True and q.data is not None
        assert q.data.fallback_reason == "primary_feed_timeout"

        etf_bars = await client.get_v1_stock_daily("CN", "510300.SH", "2026-12-01", "2026-12-09", asset_class=AssetClass.ETF)
        assert etf_bars.ok is True and len(etf_bars.data or []) == 1

        idx_bars = await client.get_v1_stock_daily("CN", "000300.SH", "2026-12-01", "2026-12-09", asset_class=AssetClass.INDEX)
        assert idx_bars.ok is True and len(idx_bars.data or []) == 1

        ca = await client.get_call_auction_rows(limit=50, include_total=False)
        assert ca.ok is True and ca.data is not None and ca.data[0].symbol == "600199.SH"

        ds = await client.get_data_status()
        assert ds.ok is True
        from artifin_monitor.probes.platform_probe import _parse_datasets
        parsed_ds = _parse_datasets(ds.data, None)
        assert len(parsed_ds) == 1
        assert parsed_ds[0].status == ProbeStatus.DEGRADED
        assert parsed_ds[0].rows_today == 5561
        assert parsed_ds[0].latest_trade_date == "2026-10-07"
        assert "1534.9h" in (parsed_ds[0].note or "")

    assert ("/v1/cn/etf/510300.SH/daily", {"start_date": "2026-12-01", "end_date": "2026-12-09", "limit": "500"}) in seen
    assert ("/v1/cn/index/000300.SH/daily", {"start": "2026-12-01", "end": "2026-12-09", "limit": "500"}) in seen
    assert ("/v1/datasets/cn_stock_call_auction/rows", {"limit": "50", "include_total": "false"}) in seen


@pytest.mark.asyncio
async def test_daily_timeliness_probe_skips_preclose_and_historical_checked_at(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/internal/market/trade-calendar":
            return httpx.Response(200, json={"ok": True, "data": ["2026-12-08", "2026-12-09", "2026-12-10"]})
        if request.url.path.startswith("/internal/market/daily-bars/"):
            return httpx.Response(
                200,
                json={
                    "ok": True,
                    "data": [
                        {"trade_date": "2026-12-08", "open": 100.0, "close": 101.0, "finality": "final"},
                        {"trade_date": "2026-12-09", "open": 101.0, "close": 102.0, "finality": "final", "ingested_at": "2026-12-09T15:35:00+08:00"},
                        {"trade_date": "2026-12-10", "open": 102.0, "close": 102.5, "finality": "provisional", "as_of": "2026-12-10T10:30:00+08:00"},
                    ],
                },
            )
        return httpx.Response(404)

    cfg = AppSettings(monitor_config_path=_CONFIG_PATH, sqlite_db_path=str(tmp_path / "t.db"), enable_scheduler=False)
    from artifin_monitor.config import load_monitor_config
    mon_cfg = load_monitor_config(_CONFIG_PATH)
    mon_cfg.markets = {
        Market.CN: MarketConfig(
            name="A股",
            timezone="Asia/Shanghai",
            close_time="15:00",
            daily_sla_minutes=90,
            symbols=[SymbolConfig(symbol="600519.SH", name="贵州茅台", asset_class=AssetClass.EQUITY_PROFITABLE)],
        )
    }
    store = MonitorStore(cfg.sqlite_db_path)
    async with ArtifinClient("https://data.artifin.ai", "k", transport=httpx.MockTransport(handler)) as client:
        ctx = ProbeContext(
            artifin_client=client,
            ref_client=TencentRefClient(transport=_tencent_mock_transport()),
            config=mon_cfg,
            has_api_key=True,
            now_utc=datetime(2026, 12, 10, 2, 30, tzinfo=timezone.utc),  # 10:30 CST pre-close
            store=store,
        )
        runs = await get_probe(ProbeType.DAILY_TIMELINESS).run(ctx, market=Market.CN)
    assert len(runs) == 1
    assert runs[0].status == ProbeStatus.OK
    assert store.get_timeliness_observation(Market.CN, "2026-12-10") is None
    store.close()


@pytest.mark.asyncio
async def test_demo_to_live_isolation_and_feishu_retry_safety(tmp_path: Path) -> None:
    db_path = str(tmp_path / "transition.db")
    demo_settings = AppSettings(
        arti_data_base_url="https://data.artifin.ai",
        arti_data_api_key="",
        monitor_config_path=_CONFIG_PATH,
        sqlite_db_path=db_path,
        enable_scheduler=False,
    )
    demo_svc = MonitorService(
        demo_settings,
        artifin_client=ArtifinClient("https://data.artifin.ai", transport=httpx.MockTransport(lambda _r: httpx.Response(200, json={"status": "ok"}))),
        ref_client=TencentRefClient(transport=_tencent_mock_transport()),
    )
    await demo_svc.ensure_initial_data()
    assert demo_svc.get_dashboard_snapshot().mode == "demo"
    await demo_svc.aclose()

    feishu_status = {"code": 502}
    feishu_sent: list[dict[str, object]] = []
    quote_ok = {"healthy": False}

    def live_artifin(request: httpx.Request) -> httpx.Response:
        p = request.url.path
        if p == "/healthz":
            return httpx.Response(200, json={"status": "ok"})
        if p in {"/data-status", "/internal/market/data-quality"}:
            return httpx.Response(200, json={"ok": True, "data": []})
        if p.startswith("/internal/market/quote/"):
            sym = p.rsplit("/", 1)[-1]
            if not quote_ok["healthy"] and sym == "600519.SH":
                return httpx.Response(503, json={"detail": "down"})
            prices = {
                "600519.SH": (1525.0, 1520.0),
                "000001.SZ": (11.40, 11.35),
                "300750.SZ": (268.0, 266.0),
                "510300.SH": (4.02, 4.00),
                "000300.SH": (3960.0, 3950.0),
                "00700.HK": (412.0, 410.0),
                "09988.HK": (96.5, 96.0),
                "03690.HK": (162.0, 160.0),
                "AAPL": (244.5, 243.0),
                "NVDA": (138.5, 137.0),
                "TSLA": (388.0, 385.0),
            }
            pr, op = prices.get(sym, (100.0, 100.0))
            return httpx.Response(200, json={"ok": True, "data": {"symbol": sym, "price": pr, "open": op, "quote_type": "realtime", "as_of": "2026-12-10T10:29:50+08:00"}})
        if p == "/v1/datasets/cn_stock_call_auction/rows":
            return httpx.Response(
                200,
                json={
                    "items": [
                        {"trade_date": "2026-12-10", "symbol": "600519", "exchange": "SH", "indicative_price": 1520.0},
                        {"trade_date": "2026-12-10", "symbol": "000001", "exchange": "SZ", "indicative_price": 11.35},
                        {"trade_date": "2026-12-10", "symbol": "300750", "exchange": "SZ", "indicative_price": 266.0},
                    ]
                },
            )
        if p == "/internal/market/trade-calendar":
            return httpx.Response(200, json={"ok": True, "data": ["2026-12-08", "2026-12-09", "2026-12-10"]})
        if p.startswith("/internal/market/daily-bars/"):
            return httpx.Response(200, json={"ok": True, "data": [{"trade_date": "2026-12-08", "open": 100.0, "close": 101.0, "pe": 20.0, "finality": "final", "ingested_at": "2026-12-08T15:30:00+08:00"}, {"trade_date": "2026-12-09", "open": 101.0, "close": 102.0, "pe": 20.0, "finality": "final", "ingested_at": "2026-12-09T15:30:00+08:00"}]})
        return httpx.Response(404)

    def feishu_handler(request: httpx.Request) -> httpx.Response:
        if feishu_status["code"] != 200:
            return httpx.Response(feishu_status["code"], text="upstream error")
        feishu_sent.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(200, json={"code": 0})

    live_settings = AppSettings(
        arti_data_base_url="https://data.artifin.ai",
        arti_data_api_key="arti_ak_live",
        feishu_webhook_url="https://open.feishu.cn/open-apis/bot/v2/hook/test",
        monitor_config_path=_CONFIG_PATH,
        sqlite_db_path=db_path,
        enable_scheduler=False,
    )
    live_svc = MonitorService(
        live_settings,
        artifin_client=ArtifinClient("https://data.artifin.ai", "arti_ak_live", transport=httpx.MockTransport(live_artifin)),
        ref_client=TencentRefClient(transport=_tencent_mock_transport()),
        notifier=FeishuNotifier(webhook_url=live_settings.feishu_webhook_url, transport=httpx.MockTransport(feishu_handler)),
    )
    try:
        # Transition clears demo data without firing fake [RECOVERY] on HK.
        await live_svc.ensure_initial_data()
        assert live_svc.get_dashboard_snapshot().mode == "live"
        assert feishu_sent == []  # 502 suppressed delivery

        # Feishu recovers -> P1 retries immediately on next run (was not swallowed).
        feishu_status["code"] = 200
        now = datetime(2026, 12, 10, 2, 30, tzinfo=timezone.utc)
        await live_svc.run_probes(probe_type=ProbeType.QUOTE, market=Market.CN, now_utc=now)
        assert len(feishu_sent) == 1
        assert feishu_sent[0]["card"]["header"]["template"] == "red"

        # Now quote recovers while Feishu fails 502 -> RECOVERY must retry when Feishu comes back.
        quote_ok["healthy"] = True
        feishu_status["code"] = 502
        await live_svc.run_probes(probe_type=ProbeType.QUOTE, market=Market.CN, now_utc=now)
        assert len(feishu_sent) == 1

        feishu_status["code"] = 200
        await live_svc.run_probes(probe_type=ProbeType.QUOTE, market=Market.CN, now_utc=now)
        assert len(feishu_sent) == 2
        assert feishu_sent[1]["card"]["header"]["template"] == "green"
    finally:
        await live_svc.aclose()


def test_api_csrf_admin_token_and_sign_redaction(tmp_path: Path) -> None:
    settings = AppSettings(
        arti_data_base_url="https://data.artifin.ai",
        arti_data_api_key="",
        feishu_webhook_url="https://open.feishu.cn/open-apis/bot/v2/hook/test",
        feishu_webhook_secret="top-secret-hmac",
        admin_api_token="admin-secret-token",
        monitor_config_path=_CONFIG_PATH,
        sqlite_db_path=str(tmp_path / "sec.db"),
        enable_scheduler=False,
    )
    service = MonitorService(
        settings,
        artifin_client=ArtifinClient("https://data.artifin.ai", transport=httpx.MockTransport(lambda _r: httpx.Response(200, json={"status": "ok"}))),
        ref_client=TencentRefClient(transport=_tencent_mock_transport()),
        notifier=FeishuNotifier(
            webhook_url=settings.feishu_webhook_url,
            secret=settings.feishu_webhook_secret,
            transport=httpx.MockTransport(lambda _r: httpx.Response(200, json={"code": 0})),
        ),
    )
    app = create_app(settings, service=service)
    with TestClient(app) as client:
        # Empty simple POST without Content-Type: application/json -> 415 CSRF rejection
        assert client.post("/api/alerts/test-feishu").status_code == 415
        # Missing admin token -> 401
        assert client.post("/api/alerts/test-feishu", json={"dry_run": True}).status_code == 401
        # Valid token + JSON -> 200 and sign/timestamp stripped from response
        ok_res = client.post(
            "/api/alerts/test-feishu",
            json={"dry_run": True},
            headers={"X-Admin-Token": "admin-secret-token"},
        )
        assert ok_res.status_code == 200
        payload = ok_res.json()["card_payload"]
        assert "sign" not in payload and "timestamp" not in payload
    service.store.close()


def test_lazy_serverless_startup_mode(tmp_path: Path) -> None:
    settings = AppSettings(
        arti_data_base_url="https://data.artifin.ai",
        arti_data_api_key="",
        monitor_config_path=_CONFIG_PATH,
        sqlite_db_path=str(tmp_path / "lazy.db"),
        enable_scheduler=False,
    )
    service = MonitorService(
        settings,
        artifin_client=ArtifinClient(
            "https://data.artifin.ai",
            transport=httpx.MockTransport(lambda _r: httpx.Response(200, json={"status": "ok"})),
        ),
        ref_client=TencentRefClient(transport=_tencent_mock_transport()),
    )
    app = create_app(settings, service=service, init_on_startup=False)
    with TestClient(app) as client:
        # /healthz responds without seeding probe runs first
        hz = client.get("/healthz")
        assert hz.status_code == 200
        assert hz.json()["status"] == "ok"
        assert not service.store.has_any_runs()

        # First dashboard call lazily initializes probe data
        dash = client.get("/api/dashboard")
        assert dash.status_code == 200
        assert service.store.has_any_runs()
        assert len(dash.json()["quote_checks"]) == 11
    service.store.close()


@pytest.mark.asyncio
async def test_global_healthz_outage_suppresses_cascading_alert_storm(tmp_path: Path) -> None:
    feishu_sent: list[dict[str, object]] = []

    def outage_artifin(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"detail": "platform down"})

    def feishu_handler(request: httpx.Request) -> httpx.Response:
        feishu_sent.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(200, json={"code": 0})

    settings = AppSettings(
        arti_data_base_url="https://data.artifin.ai",
        arti_data_api_key="arti_ak_live",
        feishu_webhook_url="https://open.feishu.cn/open-apis/bot/v2/hook/test",
        monitor_config_path=_CONFIG_PATH,
        sqlite_db_path=str(tmp_path / "storm.db"),
        enable_scheduler=False,
    )
    svc = MonitorService(
        settings,
        artifin_client=ArtifinClient("https://data.artifin.ai", "arti_ak_live", transport=httpx.MockTransport(outage_artifin)),
        ref_client=TencentRefClient(transport=_tencent_mock_transport()),
        notifier=FeishuNotifier(webhook_url=settings.feishu_webhook_url, transport=httpx.MockTransport(feishu_handler)),
    )
    try:
        now = datetime(2026, 12, 10, 2, 30, tzinfo=timezone.utc)
        runs = await svc.run_probes(now_utc=now)
        assert len(runs) > 1
        # Only 1 root platform_status P1 alert should fire during global /healthz outage
        assert len(feishu_sent) == 1
        assert "平台状态" in feishu_sent[0]["card"]["header"]["title"]["content"]
    finally:
        await svc.aclose()


def test_cold_dashboard_view_and_ui_refresh_never_spam_feishu(tmp_path: Path) -> None:
    def failing_artifin(request: httpx.Request) -> httpx.Response:
        p = request.url.path
        if p == "/healthz":
            return httpx.Response(200, json={"status": "ok"})
        if p in {"/data-status", "/internal/market/data-quality"}:
            return httpx.Response(200, json={"ok": True, "data": []})
        if p.startswith("/internal/market/quote/"):
            return httpx.Response(
                503,
                json={"error": {"code": "CURRENT_PRICE_UNAVAILABLE", "message": "down"}},
            )
        if p == "/v1/datasets/cn_stock_call_auction/rows":
            return httpx.Response(200, json={"items": []})
        if p == "/internal/market/trade-calendar":
            return httpx.Response(200, json={"ok": True, "data": ["2026-12-09", "2026-12-10"]})
        if p.startswith("/internal/market/daily-bars/"):
            return httpx.Response(
                200,
                json={
                    "ok": True,
                    "data": [
                        {
                            "trade_date": "2026-12-09",
                            "open": 100.0,
                            "high": 102.0,
                            "low": 99.0,
                            "close": 101.0,
                            "pe": 20.0,
                            "finality": "final",
                            "ingested_at": "2026-12-09T15:30:00+08:00",
                        }
                    ],
                },
            )
        return httpx.Response(404)

    def _build_cold_client(db_name: str, feishu_calls: list[dict[str, object]]) -> tuple[TestClient, MonitorService]:
        settings = AppSettings(
            arti_data_base_url="https://data.artifin.ai",
            arti_data_api_key="arti_ak_live",
            feishu_webhook_url="https://open.feishu.cn/open-apis/bot/v2/hook/test",
            monitor_config_path=_CONFIG_PATH,
            sqlite_db_path=str(tmp_path / db_name),
            enable_scheduler=False,
        )
        svc = MonitorService(
            settings,
            artifin_client=ArtifinClient(
                "https://data.artifin.ai",
                "arti_ak_live",
                transport=httpx.MockTransport(failing_artifin),
            ),
            ref_client=TencentRefClient(transport=_tencent_mock_transport()),
            notifier=FeishuNotifier(
                webhook_url=settings.feishu_webhook_url,
                transport=httpx.MockTransport(
                    lambda req: (
                        feishu_calls.append(json.loads(req.content.decode("utf-8"))),
                        httpx.Response(200, json={"code": 0}),
                    )[1]
                ),
            ),
        )
        return TestClient(create_app(settings, service=svc, init_on_startup=False)), svc

    # 1. Cold GET /api/dashboard and UI refresh (notify=false) dispatch 0 Feishu cards, while keeping alert history
    calls_ui: list[dict[str, object]] = []
    client_ui, svc_ui = _build_cold_client("cold_ui.db", calls_ui)
    with client_ui as client:
        dash = client.get("/api/dashboard")
        assert dash.status_code == 200
        dash_body = dash.json()
        assert len(calls_ui) == 0
        assert len(dash_body["alerts"]) >= 1
        assert all(a["feishu_sent"] is False for a in dash_body["alerts"])
        assert all(a["card_payload"] for a in dash_body["alerts"])

        ui_refresh = client.post(
            "/api/probes/run",
            json={"probe_type": "quote", "market": "CN", "notify": False},
        )
        assert ui_refresh.status_code == 200
        assert len(calls_ui) == 0
    svc_ui.store.close()

    # 2. Explicit test-feishu on a fresh cold container sends ONLY the 1 test card (zero hydration spam)
    calls_test: list[dict[str, object]] = []
    client_test, svc_test = _build_cold_client("cold_test.db", calls_test)
    with client_test as client:
        test_res = client.post("/api/alerts/test-feishu", json={"dry_run": False})
        assert test_res.status_code == 200
        assert test_res.json()["sent"] is True
        assert len(calls_test) == 1
    svc_test.store.close()

    # 3. Scheduled cron POST /api/probes/run with notify=true still dispatches Feishu alerts
    calls_cron: list[dict[str, object]] = []
    client_cron, svc_cron = _build_cold_client("cold_cron.db", calls_cron)
    with client_cron as client:
        cron_res = client.post(
            "/api/probes/run",
            json={"probe_type": "quote", "market": "CN", "notify": True},
        )
        assert cron_res.status_code == 200
        assert len(calls_cron) == 1
    svc_cron.store.close()
