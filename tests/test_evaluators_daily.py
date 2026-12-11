from __future__ import annotations

from datetime import datetime, timezone

from artifin_monitor.evaluators.daily import (
    evaluate_daily_completeness,
    evaluate_daily_timeliness,
)
from artifin_monitor.models import (
    AssetClass,
    DailyBarRaw,
    Market,
    MarketConfig,
    ProbeStatus,
    SymbolConfig,
    ThresholdConfig,
)

_DATES = ["2026-12-03", "2026-12-04", "2026-12-07", "2026-12-08", "2026-12-09"]


def _bar(
    trade_date: str,
    *,
    open_p: float | None = 100.0,
    close_p: float | None = 102.0,
    pe: float | None = 20.0,
    is_suspended: bool = False,
    finality: str = "final",
    quality_flag: str | None = "ok",
    missing_fields: list[str] | None = None,
) -> DailyBarRaw:
    return DailyBarRaw(
        trade_date=trade_date,
        open=open_p,
        high=105.0 if open_p else None,
        low=99.0 if open_p else None,
        close=close_p,
        pe=pe,
        is_suspended=is_suspended,
        finality=finality,
        quality_flag=quality_flag,
        missing_fields=missing_fields or [],
    )


def test_daily_completeness_healthy_and_suspended_day() -> None:
    sym = SymbolConfig(symbol="300750.SZ", name="宁德时代", asset_class=AssetClass.EQUITY_PROFITABLE)
    bars = [
        _bar("2026-12-03"),
        _bar("2026-12-04", open_p=None, close_p=None, pe=None, is_suspended=True),
        _bar("2026-12-07"),
        _bar("2026-12-08"),
        _bar("2026-12-09"),
    ]
    res = evaluate_daily_completeness(
        sym,
        Market.CN,
        _DATES,
        bars,
        ThresholdConfig(),
        today_trade_date="2026-12-10",
    )
    assert res.status == ProbeStatus.OK
    assert res.present_days == 5
    assert res.open_complete_pct == 100.0
    assert res.close_complete_pct == 100.0
    assert res.pe_complete_pct == 100.0
    assert [d.trade_date for d in res.days] == _DATES
    assert res.days[1].status == "suspended"


def test_daily_completeness_asset_class_pe_exemptions() -> None:
    etf = SymbolConfig(symbol="510300.SH", name="沪深300ETF", asset_class=AssetClass.ETF)
    idx = SymbolConfig(symbol="000300.SH", name="沪深300", asset_class=AssetClass.INDEX)
    loss_eq = SymbolConfig(symbol="03690.HK", name="美团-W", asset_class=AssetClass.EQUITY_LOSS_POSSIBLE)

    bars_no_pe = [_bar(d, pe=None) for d in _DATES]
    bars_neg_pe = [_bar(d, pe=-15.5) for d in _DATES]

    for sym, bars in [(etf, bars_no_pe), (idx, bars_no_pe), (loss_eq, bars_no_pe), (loss_eq, bars_neg_pe)]:
        res = evaluate_daily_completeness(
            sym,
            Market.CN,
            _DATES,
            bars,
            ThresholdConfig(),
            today_trade_date="2026-12-10",
        )
        assert res.status == ProbeStatus.OK
        assert res.pe_complete_pct == 100.0

    # EQUITY_LOSS_POSSIBLE still checks OHLC strictly.
    bad_ohlc = [_bar(d, pe=None, open_p=None if d == "2026-12-08" else 100.0) for d in _DATES]
    failed_loss = evaluate_daily_completeness(
        loss_eq,
        Market.HK,
        _DATES,
        bad_ohlc,
        ThresholdConfig(),
        today_trade_date="2026-12-10",
    )
    assert failed_loss.status == ProbeStatus.FAILED
    assert failed_loss.open_complete_pct == 80.0


def test_daily_completeness_flags_missing_pe_stale_provisional_and_quality() -> None:
    sym = SymbolConfig(symbol="600519.SH", name="贵州茅台", asset_class=AssetClass.EQUITY_PROFITABLE)
    bars = [
        _bar("2026-12-03"),
        _bar("2026-12-04", pe=None),
        _bar("2026-12-07", finality="provisional"),
        _bar("2026-12-08", quality_flag="warning", missing_fields=["turnover"]),
        _bar("2026-12-09", finality="provisional"),  # same as today_trade_date -> NOT stale
    ]
    res = evaluate_daily_completeness(
        sym,
        Market.CN,
        _DATES,
        bars,
        ThresholdConfig(),
        today_trade_date="2026-12-09",
    )
    assert res.status == ProbeStatus.DEGRADED
    assert res.pe_complete_pct == 80.0
    assert res.provisional_stale_dates == ["2026-12-07"]
    assert res.days[1].status == "degraded"
    assert "pe" in res.days[1].missing_fields
    assert res.days[2].status == "degraded"
    assert res.days[3].status == "degraded"
    assert "turnover" in res.days[3].missing_fields
    assert res.days[4].status == "ok"


def test_daily_completeness_missing_bar_fails() -> None:
    sym = SymbolConfig(symbol="600519.SH", name="贵州茅台", asset_class=AssetClass.EQUITY_PROFITABLE)
    bars = [_bar(d) for d in _DATES[:-1]]
    res = evaluate_daily_completeness(
        sym,
        Market.CN,
        _DATES,
        bars,
        ThresholdConfig(),
        today_trade_date="2026-12-10",
    )
    assert res.status == ProbeStatus.FAILED
    assert res.missing_dates == ["2026-12-09"]
    assert res.days[-1].status == "failed"


def test_daily_timeliness_sla_evaluation() -> None:
    cn_cfg = MarketConfig(name="A股", timezone="Asia/Shanghai", close_time="15:00", daily_sla_minutes=90)

    ok_pt = evaluate_daily_timeliness(
        Market.CN,
        "2026-12-09",
        cn_cfg,
        t1_provisional_at="2026-12-09T15:12:00+08:00",
        t2_final_at="2026-12-09T16:05:00+08:00",
    )
    assert ok_pt.status == ProbeStatus.OK
    assert ok_pt.t1_provisional_minutes == 12.0
    assert ok_pt.t2_final_minutes == 65.0

    late_pt = evaluate_daily_timeliness(
        Market.CN,
        "2026-12-09",
        cn_cfg,
        t1_provisional_at="2026-12-09T15:15:00+08:00",
        t2_final_at="2026-12-09T16:45:00+08:00",  # 105m > 90m SLA, <= 135m
    )
    assert late_pt.status == ProbeStatus.DEGRADED
    assert late_pt.t2_final_minutes == 105.0

    failed_pt = evaluate_daily_timeliness(
        Market.CN,
        "2026-12-09",
        cn_cfg,
        t2_final_at="2026-12-09T17:30:00+08:00",  # 150m > 135m
    )
    assert failed_pt.status == ProbeStatus.FAILED

    # Missing final past 1.5x SLA relative to now_utc (18:00 CST == 10:00 UTC)
    overdue_pt = evaluate_daily_timeliness(
        Market.CN,
        "2026-12-09",
        cn_cfg,
        t1_provisional_at="2026-12-09T15:10:00+08:00",
        t2_final_at=None,
        now_utc=datetime(2026, 12, 9, 10, 0, tzinfo=timezone.utc),
    )
    assert overdue_pt.status == ProbeStatus.FAILED


def test_daily_completeness_invariants_duplicates_future_and_frozen_streak() -> None:
    sym = SymbolConfig(symbol="600519.SH", name="贵州茅台", asset_class=AssetClass.EQUITY_PROFITABLE)
    bars = [
        DailyBarRaw(trade_date="2026-12-03", open=100.0, high=100.0, low=100.0, close=100.0, volume=0.0, pe=20.0, finality="final"),
        DailyBarRaw(trade_date="2026-12-04", open=100.0, high=100.0, low=100.0, close=100.0, volume=0.0, pe=20.0, finality="final"),
        DailyBarRaw(trade_date="2026-12-07", open=100.0, high=100.0, low=100.0, close=100.0, volume=0.0, pe=20.0, finality="final"),
        DailyBarRaw(trade_date="2026-12-07", open=100.0, high=100.0, low=100.0, close=100.0, volume=0.0, pe=20.0, finality="final"),
        DailyBarRaw(trade_date="2026-12-08", open=100.0, high=105.0, low=99.0, close=110.0, volume=-10.0, pe=20.0, finality="final"),
        _bar("2026-12-09"),
        _bar("2026-12-12"),  # future trade date vs today_trade_date=2026-12-10
    ]
    res = evaluate_daily_completeness(
        sym,
        Market.CN,
        _DATES,
        bars,
        ThresholdConfig(),
        today_trade_date="2026-12-10",
    )
    assert res.status == ProbeStatus.FAILED
    assert any("重复交易日" in msg for msg in res.issues)
    assert any("未来交易日" in msg for msg in res.issues)
    assert any("零成交且价格冻结" in msg for msg in res.issues)
    assert res.days[3].trade_date == "2026-12-08"
    assert res.days[3].status == "failed"
    assert res.days[3].issue_summary is not None and "超出 [low, high]" in res.days[3].issue_summary
    assert "成交量或成交额为负" in res.days[3].issue_summary


def test_daily_timeliness_flags_ingested_before_close() -> None:
    cn_cfg = MarketConfig(name="A股", timezone="Asia/Shanghai", close_time="15:00", daily_sla_minutes=90)
    early_pt = evaluate_daily_timeliness(
        Market.CN,
        "2026-12-09",
        cn_cfg,
        t2_final_at="2026-12-09T14:40:00+08:00",
    )
    assert early_pt.status == ProbeStatus.DEGRADED
    assert early_pt.t2_final_minutes == -20.0
    assert early_pt.note is not None and "早于收盘时间" in early_pt.note
