from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import httpx

from artifin_monitor.alerts.feishu import build_feishu_card
from artifin_monitor.clients.artifin import ArtifinClient
from artifin_monitor.clients.reference import TencentRefClient
from artifin_monitor.evaluators.daily import (
    evaluate_daily_completeness,
    evaluate_daily_timeliness,
)
from artifin_monitor.evaluators.quote import determine_time_slot, escalate_status
from artifin_monitor.models import (
    AlertRecord,
    AlertSeverity,
    AssetClass,
    CallAuctionCheckItem,
    DailyBarRaw,
    DailySymbolCompleteness,
    DailyTimelinessPoint,
    Market,
    MonitorConfig,
    PlatformDatasetStatus,
    ProbeRunRecord,
    ProbeStatus,
    ProbeType,
    QuoteCheckItem,
    ReferenceQuote,
)

_FALLBACK_PRICES: dict[str, tuple[float, float, float]] = {
    "600519.SH": (1528.00, 1521.00, 22.4),
    "000001.SZ": (11.42, 11.35, 5.1),
    "300750.SZ": (268.50, 265.20, 24.8),
    "510300.SH": (4.02, 3.99, 0.0),
    "000300.SH": (3965.40, 3948.10, 0.0),
    "00700.HK": (412.60, 409.00, 21.5),
    "09988.HK": (96.85, 95.40, 18.2),
    "03690.HK": (162.40, 160.10, 28.6),
    "AAPL": (244.80, 243.10, 36.2),
    "NVDA": (138.90, 137.40, 52.4),
    "TSLA": (389.20, 384.50, 94.0),
}

_SIMULATED_DELAYED_SYMBOL = "09988.HK"
_SIMULATED_MISSING_PE_SYMBOL = "600519.SH"
_SIMULATED_SUSPENDED_SYMBOL = "300750.SZ"


def _recent_weekdays(end_day: date, count: int) -> list[str]:
    result: list[str] = []
    cursor = end_day
    while len(result) < count:
        if cursor.weekday() < 5:
            result.append(cursor.strftime("%Y-%m-%d"))
        cursor -= timedelta(days=1)
    return sorted(result)


def _anchor_price(symbol: str, ref_quotes: dict[str, ReferenceQuote]) -> tuple[float, float, float, float]:
    ref = ref_quotes.get(symbol)
    fb_price, fb_open, fb_pe = _FALLBACK_PRICES.get(symbol, (100.0, 99.5, 18.0))
    price = ref.price if (ref and ref.price and ref.price > 0) else fb_price
    open_p = ref.open if (ref and ref.open and ref.open > 0) else (
        ref.prev_close if (ref and ref.prev_close and ref.prev_close > 0) else fb_open
    )
    prev_close = ref.prev_close if (ref and ref.prev_close and ref.prev_close > 0) else round(open_p * 0.996, 3)
    pe = ref.pe if (ref and ref.pe is not None) else fb_pe
    return price, open_p, prev_close, pe


async def build_demo_hybrid_bundle(
    *,
    config: MonitorConfig,
    artifin_client: ArtifinClient,
    ref_client: TencentRefClient,
    dashboard_url: str,
    now_utc: datetime,
    selected_markets: list[Market] | None = None,
    probe_types: list[ProbeType] | None = None,
) -> tuple[list[ProbeRunRecord], list[AlertRecord]]:
    """Run live /healthz + Tencent benchmark and anchor deterministic demo probes to them."""
    markets_to_run = selected_markets if selected_markets is not None else list(config.markets.keys())
    target_probes = set(probe_types) if probe_types is not None else set(ProbeType)
    checked_at = now_utc.astimezone(timezone.utc).isoformat()

    healthz_res = await artifin_client.healthz()
    try:
        ref_quotes = await ref_client.fetch_for_markets(config.markets, markets_to_run)
    except httpx.HTTPError:
        ref_quotes = {}

    runs: list[ProbeRunRecord] = []

    if ProbeType.PLATFORM_STATUS in target_probes:
        today_cn = now_utc.astimezone(ZoneInfo("Asia/Shanghai")).strftime("%Y-%m-%d")
        today_us = (now_utc.astimezone(ZoneInfo("America/New_York")) - timedelta(days=1)).strftime("%Y-%m-%d")
        datasets = [
            PlatformDatasetStatus(
                dataset="cn_stock_daily",
                status=ProbeStatus.OK,
                latest_trade_date=today_cn,
                last_sync_at=checked_at,
                quality_gate="passed",
                rows_today=5380,
                note="Finalized EOD bars verified",
            ),
            PlatformDatasetStatus(
                dataset="cn_stock_call_auction",
                status=ProbeStatus.OK,
                latest_trade_date=today_cn,
                last_sync_at=checked_at,
                quality_gate="passed",
                rows_today=5312,
                note="09:25 indicative auction snapshot complete",
            ),
            PlatformDatasetStatus(
                dataset="hk_stock_daily",
                status=ProbeStatus.DEGRADED,
                latest_trade_date=today_cn,
                last_sync_at=checked_at,
                quality_gate="warning",
                rows_today=2614,
                note="Demo: HK realtime quote fallback triggered on 09988.HK",
            ),
            PlatformDatasetStatus(
                dataset="us_stock_daily",
                status=ProbeStatus.OK,
                latest_trade_date=today_us,
                last_sync_at=checked_at,
                quality_gate="passed",
                rows_today=6120,
                note="Previous US session finalized within SLA",
            ),
            PlatformDatasetStatus(
                dataset="market_realtime_quote",
                status=ProbeStatus.OK,
                latest_trade_date=today_cn,
                last_sync_at=checked_at,
                quality_gate="passed",
                rows_today=14114,
                note="Live /healthz verified; quote values anchored to Tencent Finance",
            ),
        ]
        plat_status = ProbeStatus.OK if healthz_res.ok else ProbeStatus.FAILED
        plat_issues = (
            []
            if healthz_res.ok
            else [f"/healthz failed: {healthz_res.error_code} ({healthz_res.error_message})"]
        )
        runs.append(
            ProbeRunRecord(
                run_id=f"demo-plat-{uuid.uuid4().hex[:8]}",
                probe_type=ProbeType.PLATFORM_STATUS,
                market=None,
                status=plat_status,
                latency_ms=healthz_res.latency_ms,
                summary=(
                    f"platform healthz={'OK' if healthz_res.ok else 'FAIL'} "
                    f"({healthz_res.latency_ms:.0f}ms), {len(datasets)} datasets (demo+live)"
                ),
                issues=plat_issues,
                is_demo=True,
                checked_at=checked_at,
                payload={
                    "healthz": {
                        "ok": healthz_res.ok,
                        "status_code": healthz_res.status_code,
                        "latency_ms": healthz_res.latency_ms,
                        "checked_at": checked_at,
                        "error": healthz_res.error_message,
                    },
                    "datasets": [ds.model_dump() for ds in datasets],
                },
            )
        )

    for mkt in markets_to_run:
        market_cfg = config.markets.get(mkt)
        if market_cfg is None:
            continue
        tz = ZoneInfo(market_cfg.timezone)
        local_today = now_utc.astimezone(tz).date()
        today_str = local_today.strftime("%Y-%m-%d")

        if ProbeType.QUOTE in target_probes:
            slot_id, is_active = determine_time_slot(market_cfg, now_utc)
            fallback_slot = next(
                (s.id for s in market_cfg.time_slots if "intraday" in s.id),
                market_cfg.time_slots[0].id if market_cfg.time_slots else "intraday",
            )
            effective_slot = slot_id if slot_id != "off_hours" else fallback_slot
            quote_items: list[QuoteCheckItem] = []
            for idx, sym in enumerate(market_cfg.symbols):
                price, open_p, prev_close, _ = _anchor_price(sym.symbol, ref_quotes)
                ref = ref_quotes.get(sym.symbol)
                simulated_delayed = sym.symbol == _SIMULATED_DELAYED_SYMBOL

                if simulated_delayed:
                    sim_price = round(price * 0.9981, 3)
                    price_diff = round((sim_price - price) / price * 100.0, 4)
                    q_item = QuoteCheckItem(
                        symbol=sym.symbol,
                        name=sym.name,
                        market=mkt,
                        asset_class=sym.asset_class,
                        status=ProbeStatus.DEGRADED,
                        time_slot=effective_slot,
                        http_status=200,
                        latency_ms=412.5,
                        price=sim_price,
                        open_price=open_p,
                        prev_close=prev_close,
                        ref_price=ref.price if ref else price,
                        ref_open=ref.open if ref else open_p,
                        ref_source=ref.source if ref else "tencent_fallback",
                        price_diff_pct=price_diff,
                        open_diff_pct=0.0,
                        quote_type="delayed",
                        finality="provisional",
                        market_session="intraday",
                        fallback_reason="upstream_realtime_timeout_fallback",
                        delay_minutes=15.0,
                        as_of=(now_utc - timedelta(minutes=15)).astimezone(tz).isoformat(),
                        issues=[
                            f"silent degradation: quote_type=delayed during {effective_slot}",
                            "fallback active: upstream_realtime_timeout_fallback",
                            f"price diff vs tencent {price_diff:+.3f}% (|{abs(price_diff):.3f}%| > {config.thresholds.price_diff_pct_limit:.2f}%)",
                        ],
                        checked_at=checked_at,
                    )
                else:
                    drift = 1.0 + (0.0001 * ((idx % 3) - 1))
                    sim_price = round(price * drift, 3)
                    price_diff = round((sim_price - price) / price * 100.0, 4) if price > 0 else 0.0
                    q_item = QuoteCheckItem(
                        symbol=sym.symbol,
                        name=sym.name,
                        market=mkt,
                        asset_class=sym.asset_class,
                        status=ProbeStatus.OK,
                        time_slot=effective_slot,
                        http_status=200,
                        latency_ms=round(115.0 + idx * 24.5, 1),
                        price=sim_price,
                        open_price=open_p,
                        prev_close=prev_close,
                        ref_price=ref.price if ref else price,
                        ref_open=ref.open if ref else open_p,
                        ref_source=ref.source if ref else "tencent_fallback",
                        price_diff_pct=price_diff,
                        open_diff_pct=0.01,
                        quote_type="realtime",
                        finality="provisional",
                        market_session="intraday" if is_active else "closed",
                        fallback_reason=None,
                        delay_minutes=0.0,
                        as_of=ref.as_of if (ref and ref.as_of) else now_utc.astimezone(tz).isoformat(),
                        issues=[],
                        checked_at=checked_at,
                    )
                quote_items.append(q_item)

            q_status = ProbeStatus.OK
            q_issues: list[str] = []
            for qi in quote_items:
                q_status = escalate_status(q_status, qi.status)
                q_issues.extend(f"{qi.symbol}: {msg}" for msg in qi.issues)

            ok_cnt = sum(1 for qi in quote_items if qi.status == ProbeStatus.OK)
            p95_lat = max((qi.latency_ms or 0.0) for qi in quote_items) if quote_items else 0.0
            runs.append(
                ProbeRunRecord(
                    run_id=f"demo-quote-{mkt.value.lower()}-{uuid.uuid4().hex[:6]}",
                    probe_type=ProbeType.QUOTE,
                    market=mkt,
                    status=q_status,
                    latency_ms=round(p95_lat, 1),
                    summary=f"{mkt.value} quote probe ({effective_slot}): {ok_cnt}/{len(quote_items)} OK (demo+live ref)",
                    issues=q_issues,
                    is_demo=True,
                    checked_at=checked_at,
                    payload={
                        "slot_id": effective_slot,
                        "is_active_session": is_active,
                        "items": [qi.model_dump() for qi in quote_items],
                    },
                )
            )

        if ProbeType.CALL_AUCTION in target_probes and market_cfg.call_auction_enabled:
            ca_items: list[CallAuctionCheckItem] = []
            for idx, sym in enumerate(market_cfg.symbols):
                if sym.asset_class not in {AssetClass.EQUITY_PROFITABLE, AssetClass.EQUITY_LOSS_POSSIBLE}:
                    continue
                _, open_p, _, _ = _anchor_price(sym.symbol, ref_quotes)
                indicative = round(open_p * (1.0 + 0.0002 * (idx - 1)), 3)
                diff_pct = round(abs(indicative - open_p) / open_p * 100.0, 4) if open_p > 0 else 0.0
                ca_items.append(
                    CallAuctionCheckItem(
                        symbol=sym.symbol,
                        name=sym.name,
                        trade_date=today_str,
                        auction_session="open_call_auction",
                        indicative_price=indicative,
                        matched_volume=float(185000 + idx * 62000),
                        official_open=open_p,
                        ref_open=open_p,
                        diff_vs_open_pct=diff_pct,
                        diff_vs_ref_pct=diff_pct,
                        source_event_time=f"{today_str}T09:25:00+08:00",
                        observed_at=f"{today_str}T09:25:03+08:00",
                        status=ProbeStatus.OK,
                        issues=[],
                    )
                )
            runs.append(
                ProbeRunRecord(
                    run_id=f"demo-ca-{mkt.value.lower()}-{uuid.uuid4().hex[:6]}",
                    probe_type=ProbeType.CALL_AUCTION,
                    market=mkt,
                    status=ProbeStatus.OK,
                    latency_ms=148.0,
                    summary=f"{mkt.value} call auction ({today_str}): {len(ca_items)}/{len(ca_items)} OK (demo+live ref)",
                    issues=[],
                    is_demo=True,
                    checked_at=checked_at,
                    payload={"trade_date": today_str, "items": [c.model_dump() for c in ca_items]},
                )
            )

        if ProbeType.DAILY_COMPLETENESS in target_probes:
            lookback = config.thresholds.daily_lookback_days
            trade_dates = _recent_weekdays(local_today - timedelta(days=1), lookback)
            comp_items: list[DailySymbolCompleteness] = []
            for sym_idx, sym in enumerate(market_cfg.symbols):
                base_price, _, _, base_pe = _anchor_price(sym.symbol, ref_quotes)
                bars: list[DailyBarRaw] = []
                for day_idx, td in enumerate(trade_dates):
                    is_suspended = (
                        sym.symbol == _SIMULATED_SUSPENDED_SYMBOL and day_idx == len(trade_dates) - 8
                    )
                    missing_pe = (
                        sym.symbol == _SIMULATED_MISSING_PE_SYMBOL and day_idx == len(trade_dates) - 3
                    )
                    factor = 0.96 + 0.04 * (day_idx / max(len(trade_dates) - 1, 1))
                    close_val = round(base_price * factor, 3)
                    open_val = round(close_val * (0.997 + 0.002 * ((day_idx + sym_idx) % 3)), 3)
                    high_val = round(max(open_val, close_val) * 1.012, 3)
                    low_val = round(min(open_val, close_val) * 0.988, 3)

                    pe_val: float | None
                    if sym.asset_class in {AssetClass.ETF, AssetClass.INDEX}:
                        pe_val = None
                    elif missing_pe:
                        pe_val = None
                    elif sym.asset_class == AssetClass.EQUITY_LOSS_POSSIBLE and day_idx % 5 == 0:
                        pe_val = -12.4
                    else:
                        pe_val = round(max(base_pe, 8.5) * factor, 2)

                    bars.append(
                        DailyBarRaw(
                            trade_date=td,
                            open=None if is_suspended else open_val,
                            high=None if is_suspended else high_val,
                            low=None if is_suspended else low_val,
                            close=None if is_suspended else close_val,
                            pre_close=round(close_val * 0.995, 3),
                            volume=0.0 if is_suspended else float(1200000 + day_idx * 45000),
                            amount=0.0 if is_suspended else round(close_val * 1200000, 2),
                            pe=None if is_suspended else pe_val,
                            pe_ttm=None if is_suspended else pe_val,
                            is_suspended=is_suspended,
                            finality="final",
                            ingested_at=f"{td}T16:10:00+08:00" if mkt != Market.US else f"{td}T17:15:00-05:00",
                            quality_flag="ok",
                        )
                    )

                comp = evaluate_daily_completeness(
                    sym,
                    mkt,
                    trade_dates,
                    bars,
                    config.thresholds,
                    today_trade_date=today_str,
                )
                comp_items.append(comp)

            dc_status = ProbeStatus.OK
            dc_issues: list[str] = []
            for ci in comp_items:
                dc_status = escalate_status(dc_status, ci.status)
                dc_issues.extend(f"{ci.symbol}: {msg}" for msg in ci.issues)

            avg_close = round(sum(c.close_complete_pct for c in comp_items) / len(comp_items), 1)
            avg_pe = round(sum(c.pe_complete_pct for c in comp_items) / len(comp_items), 1)
            runs.append(
                ProbeRunRecord(
                    run_id=f"demo-daily-{mkt.value.lower()}-{uuid.uuid4().hex[:6]}",
                    probe_type=ProbeType.DAILY_COMPLETENESS,
                    market=mkt,
                    status=dc_status,
                    latency_ms=264.0,
                    summary=f"{mkt.value} daily completeness ({lookback}d): OHLC {avg_close:.1f}%, PE {avg_pe:.1f}% (demo)",
                    issues=dc_issues,
                    is_demo=True,
                    checked_at=checked_at,
                    payload={"items": [ci.model_dump() for ci in comp_items]},
                )
            )

        if ProbeType.DAILY_TIMELINESS in target_probes:
            dates_14 = _recent_weekdays(local_today - timedelta(days=1), 14)
            hour_str, minute_str = market_cfg.close_time.split(":")
            points: list[DailyTimelinessPoint] = []
            for day_idx, td in enumerate(dates_14):
                close_local = datetime.strptime(td, "%Y-%m-%d").replace(
                    hour=int(hour_str),
                    minute=int(minute_str),
                    tzinfo=tz,
                )
                t1_offset = 10 + (day_idx * 3) % 9
                t2_offset = 36 + (day_idx * 7) % 34
                if mkt == Market.US:
                    t2_offset += 14
                t1_dt = close_local + timedelta(minutes=t1_offset)
                t2_dt = close_local + timedelta(minutes=t2_offset)
                points.append(
                    evaluate_daily_timeliness(
                        mkt,
                        td,
                        market_cfg,
                        t1_provisional_at=t1_dt,
                        t2_final_at=t2_dt,
                        ingested_at=t2_dt,
                        now_utc=now_utc,
                    )
                )

            dt_status = ProbeStatus.OK
            dt_issues: list[str] = []
            for pt in points:
                dt_status = escalate_status(dt_status, pt.status)
                if pt.status != ProbeStatus.OK:
                    dt_issues.append(f"{pt.trade_date}: {pt.note}")
            latest_t2 = points[-1].t2_final_minutes if points else None
            runs.append(
                ProbeRunRecord(
                    run_id=f"demo-time-{mkt.value.lower()}-{uuid.uuid4().hex[:6]}",
                    probe_type=ProbeType.DAILY_TIMELINESS,
                    market=mkt,
                    status=dt_status,
                    latency_ms=132.0,
                    summary=f"{mkt.value} daily timeliness (SLA {market_cfg.daily_sla_minutes}m): latest T2={latest_t2:.1f}m (demo)",
                    issues=dt_issues,
                    is_demo=True,
                    checked_at=checked_at,
                    payload={"points": [pt.model_dump() for pt in points]},
                )
            )

    demo_alerts = _build_demo_alerts(now_utc=now_utc, dashboard_url=dashboard_url)
    return runs, demo_alerts


def _build_demo_alerts(*, now_utc: datetime, dashboard_url: str) -> list[AlertRecord]:
    alert1_ts = (now_utc - timedelta(minutes=12)).astimezone(timezone.utc).isoformat()
    alert2_ts = (now_utc - timedelta(hours=3, minutes=18)).astimezone(timezone.utc).isoformat()

    card_p2 = build_feishu_card(
        title="HK Quote Silent Degradation Detected (09988.HK)",
        severity=AlertSeverity.P2,
        summary="09988.HK fell back to 15m delayed quote during active session.",
        issues=[
            "09988.HK: quote_type=delayed during hk_intraday",
            "09988.HK: fallback_reason=upstream_realtime_timeout_fallback",
            "09988.HK: price diff vs tencent 0.190% > 0.15%",
        ],
        metrics={"Affected": "1/3 HK symbols", "Delay": "15.0 min", "Benchmark": "Tencent Finance"},
        dashboard_url=dashboard_url,
        market=Market.HK,
        probe_type=ProbeType.QUOTE,
        occurred_at=alert1_ts,
        is_demo=True,
    )

    card_recovery = build_feishu_card(
        title="CN Daily K-Line Finalization Recovered Within SLA",
        severity=AlertSeverity.RECOVERY,
        summary="All 5 CN benchmark symbols finalized within 90m post-close SLA.",
        issues=["Latest T2 finalization landed 48.0m after 15:00 CST close."],
        metrics={"T1 Provisional": "12.0m", "T2 Final": "48.0m", "SLA": "90m"},
        dashboard_url=dashboard_url,
        market=Market.CN,
        probe_type=ProbeType.DAILY_TIMELINESS,
        occurred_at=alert2_ts,
        is_demo=True,
    )

    return [
        AlertRecord(
            id="demo-alert-hk-quote-p2",
            alert_key="quote:HK",
            probe_type=ProbeType.QUOTE,
            market=Market.HK,
            severity=AlertSeverity.P2,
            status="firing",
            title="HK Quote Silent Degradation Detected (09988.HK)",
            summary="09988.HK fell back to 15m delayed quote during active session.",
            issues=[
                "09988.HK: quote_type=delayed during hk_intraday",
                "09988.HK: fallback_reason=upstream_realtime_timeout_fallback",
            ],
            feishu_sent=False,
            feishu_error="Demo preview (FEISHU_WEBHOOK_URL not configured)",
            card_payload=card_p2,
            created_at=alert1_ts,
        ),
        AlertRecord(
            id="demo-alert-cn-timeliness-recovery",
            alert_key="daily_timeliness:CN",
            probe_type=ProbeType.DAILY_TIMELINESS,
            market=Market.CN,
            severity=AlertSeverity.RECOVERY,
            status="resolved",
            title="CN Daily K-Line Finalization Recovered Within SLA",
            summary="All 5 CN benchmark symbols finalized within 90m post-close SLA.",
            issues=["Latest T2 finalization landed 48.0m after 15:00 CST close."],
            feishu_sent=False,
            feishu_error="Demo preview (FEISHU_WEBHOOK_URL not configured)",
            card_payload=card_recovery,
            created_at=alert2_ts,
        ),
    ]
