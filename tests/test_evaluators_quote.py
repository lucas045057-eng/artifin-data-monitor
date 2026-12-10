from __future__ import annotations

from datetime import datetime, timezone

from artifin_monitor.clients.artifin import FetchResult
from artifin_monitor.evaluators.quote import (
    determine_time_slot,
    evaluate_call_auction,
    evaluate_quote_sample,
)
from artifin_monitor.models import (
    AssetClass,
    CallAuctionRowRaw,
    Market,
    MarketConfig,
    ProbeStatus,
    QuoteSnapshotRaw,
    ReferenceQuote,
    SymbolConfig,
    ThresholdConfig,
    TimeSlotConfig,
)


def _cn_market_cfg() -> MarketConfig:
    return MarketConfig(
        name="A股",
        timezone="Asia/Shanghai",
        close_time="15:00",
        daily_sla_minutes=90,
        call_auction_enabled=True,
        time_slots=[
            TimeSlotConfig(id="cn_call_auction", label="集合竞价", window="09:15-09:25"),
            TimeSlotConfig(id="cn_open", label="开盘定格", window="09:25-09:35"),
            TimeSlotConfig(id="cn_intraday_am", label="上午盘中", window="09:35-11:30"),
            TimeSlotConfig(id="cn_intraday_pm", label="下午盘中", window="13:00-14:57"),
            TimeSlotConfig(id="cn_close", label="收盘核对", window="15:00-15:15"),
        ],
    )


def _us_market_cfg() -> MarketConfig:
    return MarketConfig(
        name="美股",
        timezone="America/New_York",
        close_time="16:00",
        daily_sla_minutes=120,
        time_slots=[
            TimeSlotConfig(id="us_pre_market", label="美股盘前", window="04:00-09:30 ET"),
            TimeSlotConfig(id="us_open", label="正式开盘", window="09:30-09:45 ET"),
            TimeSlotConfig(id="us_intraday", label="盘中交易", window="09:45-15:55 ET"),
            TimeSlotConfig(id="us_close", label="盘后核对", window="16:00-16:30 ET"),
        ],
    )


def _symbol() -> SymbolConfig:
    return SymbolConfig(
        symbol="600519.SH",
        name="贵州茅台",
        asset_class=AssetClass.EQUITY_PROFITABLE,
        tencent_code="sh600519",
    )


def test_determine_time_slot_cn_windows_and_weekend() -> None:
    cfg = _cn_market_cfg()
    # Thursday 2026-12-10 09:20 CST == 01:20 UTC
    assert determine_time_slot(cfg, datetime(2026, 12, 10, 1, 20, tzinfo=timezone.utc)) == (
        "cn_call_auction",
        True,
    )
    # 09:30 CST == 01:30 UTC
    assert determine_time_slot(cfg, datetime(2026, 12, 10, 1, 30, tzinfo=timezone.utc)) == (
        "cn_open",
        True,
    )
    # 10:30 CST == 02:30 UTC
    assert determine_time_slot(cfg, datetime(2026, 12, 10, 2, 30, tzinfo=timezone.utc)) == (
        "cn_intraday_am",
        True,
    )
    # Lunch break 12:15 CST == 04:15 UTC -> off_hours (no false active alarms)
    assert determine_time_slot(cfg, datetime(2026, 12, 10, 4, 15, tzinfo=timezone.utc)) == (
        "off_hours",
        False,
    )
    # Weekday holiday via trade calendar -> off_hours
    assert determine_time_slot(
        cfg,
        datetime(2026, 12, 10, 2, 30, tzinfo=timezone.utc),
        open_trade_dates={"2026-12-09"},
    ) == ("off_hours", False)
    # 15:05 CST == 07:05 UTC (post-close check slot is not an active trading session)
    assert determine_time_slot(cfg, datetime(2026, 12, 10, 7, 5, tzinfo=timezone.utc)) == (
        "cn_close",
        False,
    )
    # Saturday 2026-12-12 10:30 CST
    assert determine_time_slot(cfg, datetime(2026, 12, 12, 2, 30, tzinfo=timezone.utc)) == (
        "off_hours",
        False,
    )


def test_determine_time_slot_us_est_and_edt() -> None:
    cfg = _us_market_cfg()
    # Exact boundary 09:30 ET == 14:30 UTC must classify as us_open, not us_pre_market
    assert determine_time_slot(cfg, datetime(2026, 12, 10, 14, 30, tzinfo=timezone.utc)) == (
        "us_open",
        True,
    )
    # Winter EST (UTC-5): 2026-12-10 09:35 ET == 14:35 UTC
    assert determine_time_slot(cfg, datetime(2026, 12, 10, 14, 35, tzinfo=timezone.utc)) == (
        "us_open",
        True,
    )
    # Summer EDT (UTC-4): 2026-07-09 10:00 ET == 14:00 UTC
    assert determine_time_slot(cfg, datetime(2026, 7, 9, 14, 0, tzinfo=timezone.utc)) == (
        "us_intraday",
        True,
    )


def test_evaluate_quote_sample_healthy() -> None:
    now = datetime(2026, 12, 10, 2, 30, 0, tzinfo=timezone.utc)
    fetch = FetchResult[QuoteSnapshotRaw](
        ok=True,
        status_code=200,
        latency_ms=180.0,
        data=QuoteSnapshotRaw(
            symbol="600519.SH",
            price=1520.5,
            open=1515.0,
            prev_close=1510.0,
            quote_type="realtime",
            as_of="2026-12-10T10:29:40+08:00",
        ),
    )
    ref = ReferenceQuote(
        source="tencent",
        symbol="600519.SH",
        market=Market.CN,
        price=1520.0,
        open=1515.0,
        fetched_at=now.isoformat(),
    )
    item = evaluate_quote_sample(
        _symbol(),
        Market.CN,
        fetch,
        ref,
        ThresholdConfig(),
        time_slot="cn_intraday",
        is_active_session=True,
        now_utc=now,
    )
    assert item.status == ProbeStatus.OK
    assert item.issues == []
    assert item.price_diff_pct is not None and item.price_diff_pct < 0.05


def test_evaluate_quote_sample_catches_http_failure_and_unavailable_code() -> None:
    now = datetime(2026, 12, 10, 2, 30, 0, tzinfo=timezone.utc)
    fetch = FetchResult[QuoteSnapshotRaw](
        ok=False,
        status_code=503,
        latency_ms=420.0,
        error_code="CURRENT_PRICE_UNAVAILABLE",
        error_message="realtime provider down",
    )
    ref = ReferenceQuote(
        source="tencent",
        symbol="600519.SH",
        market=Market.CN,
        price=1520.0,
        fetched_at=now.isoformat(),
    )
    item = evaluate_quote_sample(
        _symbol(),
        Market.CN,
        fetch,
        ref,
        ThresholdConfig(),
        time_slot="cn_intraday",
        is_active_session=True,
        now_utc=now,
    )
    assert item.status == ProbeStatus.FAILED
    assert item.ref_price == 1520.0
    assert any("CURRENT_PRICE_UNAVAILABLE" in msg for msg in item.issues)


def test_evaluate_quote_sample_catches_silent_degradation_and_stale_as_of() -> None:
    now = datetime(2026, 12, 10, 2, 30, 0, tzinfo=timezone.utc)
    fetch = FetchResult[QuoteSnapshotRaw](
        ok=True,
        status_code=200,
        latency_ms=220.0,
        data=QuoteSnapshotRaw(
            symbol="600519.SH",
            price=1520.0,
            open=1515.0,
            quote_type="delayed",
            fallback_reason="eastmoney_timeout",
            as_of="2026-12-10T10:15:00+08:00",  # 15 minutes old
        ),
    )
    item = evaluate_quote_sample(
        _symbol(),
        Market.CN,
        fetch,
        None,
        ThresholdConfig(),
        time_slot="cn_intraday",
        is_active_session=True,
        now_utc=now,
    )
    assert item.status == ProbeStatus.DEGRADED
    assert any("quote_type=delayed" in msg for msg in item.issues)
    assert any("fallback active" in msg for msg in item.issues)
    assert any("stale quote" in msg for msg in item.issues)

    # Outside active session, eod quote should not trigger silent degradation false alarm.
    off_item = evaluate_quote_sample(
        _symbol(),
        Market.CN,
        FetchResult[QuoteSnapshotRaw](
            ok=True,
            status_code=200,
            latency_ms=120.0,
            data=QuoteSnapshotRaw(
                symbol="600519.SH",
                price=1520.0,
                open=1515.0,
                quote_type="eod",
                as_of="2026-12-10T15:00:00+08:00",
            ),
        ),
        None,
        ThresholdConfig(),
        time_slot="off_hours",
        is_active_session=False,
        now_utc=now,
    )
    assert off_item.status == ProbeStatus.OK


def test_evaluate_quote_sample_latency_missing_open_and_diff_thresholds() -> None:
    now = datetime(2026, 12, 10, 2, 30, 0, tzinfo=timezone.utc)
    thresholds = ThresholdConfig(
        quote_latency_warn_ms=1000,
        price_diff_pct_limit=0.15,
        open_diff_pct_limit=0.10,
    )
    ref = ReferenceQuote(
        source="tencent",
        symbol="600519.SH",
        market=Market.CN,
        price=1000.0,
        open=1000.0,
        fetched_at=now.isoformat(),
    )

    # High latency + moderate price diff (0.20% > 0.15%, <= 0.30%) -> DEGRADED
    degraded = evaluate_quote_sample(
        _symbol(),
        Market.CN,
        FetchResult[QuoteSnapshotRaw](
            ok=True,
            status_code=200,
            latency_ms=1450.0,
            data=QuoteSnapshotRaw(
                symbol="600519.SH",
                price=1002.0,
                open=1000.5,
                quote_type="realtime",
                as_of="2026-12-10T10:29:50+08:00",
            ),
        ),
        ref,
        thresholds,
        time_slot="cn_intraday",
        is_active_session=True,
        now_utc=now,
    )
    assert degraded.status == ProbeStatus.DEGRADED
    assert any("high latency" in msg for msg in degraded.issues)
    assert any("price diff" in msg for msg in degraded.issues)

    # Price diff > 2x limit (0.50% > 0.30%) -> FAILED
    severe_diff = evaluate_quote_sample(
        _symbol(),
        Market.CN,
        FetchResult[QuoteSnapshotRaw](
            ok=True,
            status_code=200,
            latency_ms=150.0,
            data=QuoteSnapshotRaw(
                symbol="600519.SH",
                price=1005.0,
                open=1000.0,
                quote_type="realtime",
                as_of="2026-12-10T10:29:50+08:00",
            ),
        ),
        ref,
        thresholds,
        time_slot="cn_intraday",
        is_active_session=True,
        now_utc=now,
    )
    assert severe_diff.status == ProbeStatus.FAILED

    # Negative price diff (-0.20% below reference) preserves sign and marks DEGRADED
    neg_diff = evaluate_quote_sample(
        _symbol(),
        Market.CN,
        FetchResult[QuoteSnapshotRaw](
            ok=True,
            status_code=200,
            latency_ms=150.0,
            data=QuoteSnapshotRaw(
                symbol="600519.SH",
                price=998.0,
                open=1000.0,
                quote_type="realtime",
                as_of="2026-12-10T10:29:50+08:00",
            ),
        ),
        ref,
        thresholds,
        time_slot="cn_intraday_am",
        is_active_session=True,
        now_utc=now,
    )
    assert neg_diff.status == ProbeStatus.DEGRADED
    assert neg_diff.price_diff_pct == -0.2
    assert any("-0.200%" in msg for msg in neg_diff.issues)

    # Missing open during active regular session -> FAILED
    missing_open = evaluate_quote_sample(
        _symbol(),
        Market.CN,
        FetchResult[QuoteSnapshotRaw](
            ok=True,
            status_code=200,
            latency_ms=120.0,
            data=QuoteSnapshotRaw(
                symbol="600519.SH",
                price=1000.0,
                open=0.0,
                quote_type="realtime",
                as_of="2026-12-10T10:29:50+08:00",
            ),
        ),
        ref,
        thresholds,
        time_slot="cn_open",
        is_active_session=True,
        now_utc=now,
    )
    assert missing_open.status == ProbeStatus.FAILED
    assert any("open price" in msg for msg in missing_open.issues)


def test_evaluate_call_auction_rules() -> None:
    thresholds = ThresholdConfig(call_auction_diff_pct_limit=0.10)
    sym = _symbol()

    missing = evaluate_call_auction(sym, "2026-12-10", None, 1500.0, 1500.0, thresholds)
    assert missing.status == ProbeStatus.FAILED

    ok_row = CallAuctionRowRaw(
        trade_date="2026-12-10",
        symbol="600519.SH",
        indicative_price=1500.5,
        matched_volume=120000.0,
    )
    ok_res = evaluate_call_auction(sym, "2026-12-10", ok_row, 1500.0, 1500.0, thresholds)
    assert ok_res.status == ProbeStatus.OK
    assert ok_res.diff_vs_open_pct is not None and ok_res.diff_vs_open_pct < 0.05

    degraded_row = CallAuctionRowRaw(
        trade_date="2026-12-10",
        symbol="600519.SH",
        indicative_price=1502.2,  # 0.147% > 0.10%, <= 0.20%
    )
    deg_res = evaluate_call_auction(sym, "2026-12-10", degraded_row, 1500.0, 1500.0, thresholds)
    assert deg_res.status == ProbeStatus.DEGRADED

    failed_row = CallAuctionRowRaw(
        trade_date="2026-12-10",
        symbol="600519.SH",
        indicative_price=1505.0,  # 0.333% > 0.20%
    )
    fail_res = evaluate_call_auction(sym, "2026-12-10", failed_row, 1500.0, 1500.0, thresholds)
    assert fail_res.status == ProbeStatus.FAILED
