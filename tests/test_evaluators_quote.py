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
    ReferenceQuotePeer,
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
    assert any("兜底回退" in msg for msg in item.issues)
    assert any("过旧" in msg for msg in item.issues)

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
    assert any("偏慢" in msg for msg in degraded.issues)
    assert any("最新价" in msg and "偏差" in msg for msg in degraded.issues)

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
    assert any("开盘价" in msg for msg in missing_open.issues)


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


def test_quote_benchmark_stale_skew_skips_false_price_alarm() -> None:
    now = datetime(2026, 12, 11, 3, 0, 25, tzinfo=timezone.utc)
    hk_sym = SymbolConfig(symbol="09988.HK", name="阿里巴巴-W", asset_class=AssetClass.EQUITY_PROFITABLE)
    fetch = FetchResult[QuoteSnapshotRaw](
        ok=True,
        status_code=200,
        latency_ms=190.0,
        data=QuoteSnapshotRaw(
            symbol="09988.HK",
            price=82.60,
            open=83.05,
            high=83.50,
            low=82.30,
            prev_close=83.00,
            quote_type="realtime",
            as_of="2026-12-11T03:00:23+00:00",
        ),
    )
    ref = ReferenceQuote(
        source="tencent",
        symbol="09988.HK",
        market=Market.HK,
        price=82.95,  # -0.422% away, but Tencent snapshot is 15 minutes behind Artifin
        open=83.05,
        as_of="2026-12-11T10:45:38+08:00",
        fetched_at=now.isoformat(),
    )
    item = evaluate_quote_sample(
        hk_sym,
        Market.HK,
        fetch,
        ref,
        ThresholdConfig(),
        time_slot="hk_intraday_am",
        is_active_session=True,
        now_utc=now,
    )
    assert item.status == ProbeStatus.OK
    assert item.issues == []


def test_quote_verified_current_delayed_snapshot_and_upstream_stale_freshness() -> None:
    now = datetime(2026, 12, 11, 3, 1, 40, tzinfo=timezone.utc)
    ok_item = evaluate_quote_sample(
        _symbol(),
        Market.CN,
        FetchResult[QuoteSnapshotRaw](
            ok=True,
            status_code=200,
            latency_ms=180.0,
            data=QuoteSnapshotRaw(
                symbol="600519.SH",
                price=1524.88,
                open=1538.68,
                high=1538.68,
                low=1510.60,
                quote_type="delayed",
                freshness_status="current",
                delay_minutes=0.0,
                as_of="2026-12-11T11:01:37+08:00",
            ),
        ),
        None,
        ThresholdConfig(),
        time_slot="cn_intraday_am",
        is_active_session=True,
        now_utc=now,
    )
    assert ok_item.status == ProbeStatus.OK
    assert ok_item.issues == []

    stale_item = evaluate_quote_sample(
        _symbol(),
        Market.CN,
        FetchResult[QuoteSnapshotRaw](
            ok=True,
            status_code=200,
            latency_ms=180.0,
            data=QuoteSnapshotRaw(
                symbol="600519.SH",
                price=1524.88,
                open=1538.68,
                quote_type="delayed",
                freshness_status="stale",
                delay_minutes=0.0,
                as_of="2026-12-11T11:01:37+08:00",
            ),
        ),
        None,
        ThresholdConfig(),
        time_slot="cn_intraday_am",
        is_active_session=True,
        now_utc=now,
    )
    assert stale_item.status == ProbeStatus.DEGRADED
    assert any("freshness_status=stale" in msg for msg in stale_item.issues)


def test_quote_pre_open_no_trade_yet_and_suspended_stock_no_false_alarm() -> None:
    now = datetime(2026, 12, 11, 1, 20, 0, tzinfo=timezone.utc)  # 09:20 CST
    pre_open_item = evaluate_quote_sample(
        _symbol(),
        Market.CN,
        FetchResult[QuoteSnapshotRaw](
            ok=True,
            status_code=200,
            latency_ms=140.0,
            data=QuoteSnapshotRaw(
                symbol="600519.SH",
                price=1520.0,
                open=1518.0,
                quote_type="eod",
                fallback_reason="CN live quote unavailable: NO_TRADE_YET",
                as_of="2026-12-10T15:00:00+08:00",
            ),
        ),
        ReferenceQuote(
            source="tencent",
            symbol="600519.SH",
            market=Market.CN,
            price=1528.0,
            open=1526.0,
            fetched_at=now.isoformat(),
        ),
        ThresholdConfig(),
        time_slot="cn_call_auction",
        is_active_session=True,
        now_utc=now,
    )
    assert pre_open_item.status == ProbeStatus.OK
    assert pre_open_item.issues == []

    suspended_item = evaluate_quote_sample(
        _symbol(),
        Market.CN,
        FetchResult[QuoteSnapshotRaw](
            ok=True,
            status_code=200,
            latency_ms=140.0,
            data=QuoteSnapshotRaw(
                symbol="600519.SH",
                price=1520.0,
                open=None,
                prev_close=1520.0,
                quote_type="eod",
                security_status="suspended",
                as_of="2026-12-10T15:00:00+08:00",
            ),
        ),
        None,
        ThresholdConfig(),
        time_slot="cn_intraday_am",
        is_active_session=True,
        now_utc=datetime(2026, 12, 11, 2, 30, 0, tzinfo=timezone.utc),
    )
    assert suspended_item.status == ProbeStatus.OK


def test_quote_physical_ohlc_invariants_and_extreme_jump() -> None:
    now = datetime(2026, 12, 11, 2, 30, 0, tzinfo=timezone.utc)
    bad_bounds = evaluate_quote_sample(
        _symbol(),
        Market.CN,
        FetchResult[QuoteSnapshotRaw](
            ok=True,
            status_code=200,
            latency_ms=120.0,
            data=QuoteSnapshotRaw(
                symbol="600519.SH",
                price=1600.0,  # outside [1510, 1530]
                open=1520.0,
                high=1530.0,
                low=1510.0,
                prev_close=1520.0,
                quote_type="realtime",
                as_of="2026-12-11T10:29:55+08:00",
            ),
        ),
        None,
        ThresholdConfig(),
        time_slot="cn_intraday_am",
        is_active_session=True,
        now_utc=now,
    )
    assert bad_bounds.status == ProbeStatus.FAILED
    assert any("最新价越界" in msg for msg in bad_bounds.issues)

    extreme_jump = evaluate_quote_sample(
        _symbol(),
        Market.CN,
        FetchResult[QuoteSnapshotRaw](
            ok=True,
            status_code=200,
            latency_ms=120.0,
            data=QuoteSnapshotRaw(
                symbol="600519.SH",
                price=2736.0,  # +80% unconfirmed jump vs prev_close 1520
                open=2736.0,
                high=2740.0,
                low=2700.0,
                prev_close=1520.0,
                quote_type="realtime",
                as_of="2026-12-11T10:29:55+08:00",
            ),
        ),
        None,
        ThresholdConfig(),
        time_slot="cn_intraday_am",
        is_active_session=True,
        now_utc=now,
    )
    assert extreme_jump.status == ProbeStatus.FAILED
    assert any("单日涨跌极端跳变" in msg for msg in extreme_jump.issues)


def test_quote_dual_source_consensus_suppresses_single_outlier_and_confirms_real_diff() -> None:
    now = datetime(2026, 12, 11, 3, 22, 20, tzinfo=timezone.utc)
    cn_fetch = FetchResult[QuoteSnapshotRaw](
        ok=True,
        status_code=200,
        latency_ms=150.0,
        data=QuoteSnapshotRaw(
            symbol="600519.SH",
            price=1530.50,
            open=1538.68,
            high=1538.68,
            low=1510.60,
            prev_close=1525.52,
            quote_type="delayed",
            freshness_status="current",
            delay_minutes=0.0,
            as_of="2026-12-11T11:22:18+08:00",
        ),
    )

    # 1. Single external outlier (Tencent off by +0.8%, Eastmoney matches within 0.01%) -> 2-of-3 OK!
    outlier_suppressed_ref = ReferenceQuote(
        source="tencent+eastmoney",
        symbol="600519.SH",
        market=Market.CN,
        price=1542.80,
        open=1538.68,
        as_of="2026-12-11T11:22:16+08:00",
        fetched_at=now.isoformat(),
        peers=[
            ReferenceQuotePeer(
                source="tencent",
                price=1542.80,
                open=1538.68,
                as_of="2026-12-11T11:22:15+08:00",
            ),
            ReferenceQuotePeer(
                source="eastmoney",
                price=1530.47,
                open=1538.68,
                as_of="2026-12-11T11:22:16+08:00",
            ),
        ],
    )
    ok_res = evaluate_quote_sample(
        _symbol(),
        Market.CN,
        cn_fetch,
        outlier_suppressed_ref,
        ThresholdConfig(),
        time_slot="cn_intraday_am",
        is_active_session=True,
        now_utc=now,
    )
    assert ok_res.status == ProbeStatus.OK
    assert ok_res.issues == []
    assert ok_res.ref_price == 1530.47

    # 2. Both Tencent & Eastmoney disagree beyond 0.30% -> confirmed dual-source FAILED!
    both_disagree_ref = ReferenceQuote(
        source="tencent+eastmoney",
        symbol="600519.SH",
        market=Market.CN,
        price=1540.00,
        open=1538.68,
        as_of="2026-12-11T11:22:16+08:00",
        fetched_at=now.isoformat(),
        peers=[
            ReferenceQuotePeer(
                source="tencent",
                price=1540.00,
                open=1538.68,
                as_of="2026-12-11T11:22:15+08:00",
            ),
            ReferenceQuotePeer(
                source="eastmoney",
                price=1539.50,
                open=1538.68,
                as_of="2026-12-11T11:22:16+08:00",
            ),
        ],
    )
    fail_res = evaluate_quote_sample(
        _symbol(),
        Market.CN,
        cn_fetch,
        both_disagree_ref,
        ThresholdConfig(),
        time_slot="cn_intraday_am",
        is_active_session=True,
        now_utc=now,
    )
    assert fail_res.status == ProbeStatus.FAILED
    assert any("双源基准" in msg for msg in fail_res.issues)

    # 3. HK with timely Eastmoney (+0.40% diff) and stale 15m Tencent -> real-time HK check triggers FAILED!
    hk_sym = SymbolConfig(symbol="00700.HK", name="腾讯控股", asset_class=AssetClass.EQUITY_PROFITABLE)
    hk_fetch = FetchResult[QuoteSnapshotRaw](
        ok=True,
        status_code=200,
        latency_ms=160.0,
        data=QuoteSnapshotRaw(
            symbol="00700.HK",
            price=343.57,  # +0.40% higher than timely Eastmoney 342.20
            open=345.80,
            high=346.60,
            low=339.20,
            prev_close=349.40,
            quote_type="realtime",
            as_of="2026-12-11T11:22:18+08:00",
        ),
    )
    hk_ref = ReferenceQuote(
        source="eastmoney",
        symbol="00700.HK",
        market=Market.HK,
        price=342.20,
        open=345.80,
        as_of="2026-12-11T11:22:16+08:00",
        fetched_at=now.isoformat(),
        peers=[
            ReferenceQuotePeer(
                source="eastmoney",
                price=342.20,
                open=345.80,
                as_of="2026-12-11T11:22:16+08:00",
            ),
            ReferenceQuotePeer(
                source="tencent",
                price=343.50,  # would accidentally match, but Tencent is 15m stale!
                open=345.80,
                as_of="2026-12-11T11:07:10+08:00",
            ),
        ],
    )
    hk_res = evaluate_quote_sample(
        hk_sym,
        Market.HK,
        hk_fetch,
        hk_ref,
        ThresholdConfig(),
        time_slot="hk_intraday_am",
        is_active_session=True,
        now_utc=now,
    )
    assert hk_res.status == ProbeStatus.FAILED
    assert hk_res.ref_price == 342.20
    assert any("eastmoney" in msg for msg in hk_res.issues)


def test_call_auction_early_cutoff_annotation() -> None:
    sym = SymbolConfig(symbol="000001.SZ", name="平安银行", asset_class=AssetClass.EQUITY_PROFITABLE)
    row = CallAuctionRowRaw(
        trade_date="2026-12-11",
        symbol="000001.SZ",
        auction_session="opening",
        indicative_price=12.06,
        matched_volume=681600.0,
        source_event_time="2026-12-11T01:24:57Z",  # 09:24:57 CST
        observed_at="2026-12-11T01:25:01.160341Z",
    )
    res = evaluate_call_auction(
        sym,
        "2026-12-11",
        row,
        official_open=12.10,
        ref_open=12.10,
        thresholds=ThresholdConfig(call_auction_diff_pct_limit=0.10),
    )
    assert res.status == ProbeStatus.FAILED
    assert any("早于 09:25:00 撮合定格" in msg for msg in res.issues)
