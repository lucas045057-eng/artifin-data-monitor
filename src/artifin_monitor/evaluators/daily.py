from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal
from zoneinfo import ZoneInfo

from artifin_monitor.evaluators.quote import escalate_status
from artifin_monitor.models import (
    AssetClass,
    DailyBarRaw,
    DailyDayCell,
    DailySymbolCompleteness,
    DailyTimelinessPoint,
    Market,
    MarketConfig,
    ProbeStatus,
    SymbolConfig,
    ThresholdConfig,
)

_CLEAN_QUALITY_FLAGS = frozenset({"ok", "clean", "pass", "passed", "normal", "good"})
_SEVERE_QUALITY_FLAGS = frozenset({"error", "failed", "corrupt", "bad", "critical"})
_PE_FIELD_NAMES = frozenset({"pe", "pe_ttm"})


def _parse_dt(value: datetime | str | None, default_tz: ZoneInfo) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.replace(tzinfo=default_tz) if value.tzinfo is None else value
    cleaned = value.strip()
    if not cleaned:
        return None
    try:
        parsed = datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.replace(tzinfo=default_tz) if parsed.tzinfo is None else parsed


def evaluate_daily_completeness(
    symbol_cfg: SymbolConfig,
    market: Market,
    expected_trade_dates: list[str],
    bars: list[DailyBarRaw],
    thresholds: ThresholdConfig,
    *,
    today_trade_date: str,
) -> DailySymbolCompleteness:
    """Compare expected trading dates against DailyBarRaw rows for one symbol."""
    ordered_dates = sorted({d[:10] for d in expected_trade_dates})
    expected_days = len(ordered_dates)
    if expected_days == 0:
        return DailySymbolCompleteness(
            symbol=symbol_cfg.symbol,
            name=symbol_cfg.name,
            market=market,
            asset_class=symbol_cfg.asset_class,
            expected_days=0,
            present_days=0,
            open_complete_pct=100.0,
            close_complete_pct=100.0,
            pe_complete_pct=100.0,
            status=ProbeStatus.OK,
        )

    bars_by_date: dict[str, DailyBarRaw] = {bar.trade_date[:10]: bar for bar in bars}
    pe_required = symbol_cfg.asset_class == AssetClass.EQUITY_PROFITABLE

    present_days = 0
    active_days = 0
    open_ok = 0
    close_ok = 0
    pe_ok = 0

    missing_dates: list[str] = []
    provisional_stale_dates: list[str] = []
    ohlc_bad_dates: list[str] = []
    pe_missing_dates: list[str] = []
    quality_flagged_dates: list[str] = []
    days: list[DailyDayCell] = []

    for trade_date in ordered_dates:
        bar = bars_by_date.get(trade_date)
        if bar is None:
            missing_dates.append(trade_date)
            days.append(
                DailyDayCell(
                    trade_date=trade_date,
                    status="failed",
                    missing_fields=["row"],
                    issue_summary="missing daily bar",
                )
            )
            continue

        present_days += 1
        if bar.is_suspended is True:
            days.append(
                DailyDayCell(
                    trade_date=trade_date,
                    status="suspended",
                    finality=bar.finality,
                    missing_fields=[],
                    issue_summary="suspended",
                )
            )
            continue

        active_days += 1
        cell_missing: list[str] = []
        cell_issues: list[str] = []
        cell_status: Literal["ok", "degraded", "failed", "suspended"] = "ok"

        has_open = bar.open is not None and bar.open > 0
        has_high = bar.high is not None and bar.high > 0
        has_low = bar.low is not None and bar.low > 0
        has_close = bar.close is not None and bar.close > 0

        if has_open:
            open_ok += 1
        else:
            cell_missing.append("open")

        if not has_high:
            cell_missing.append("high")
        if not has_low:
            cell_missing.append("low")

        if has_close:
            close_ok += 1
        else:
            cell_missing.append("close")

        ohlc_incomplete = bool(cell_missing)
        if has_high and has_low and bar.low is not None and bar.high is not None and bar.low > bar.high:
            ohlc_incomplete = True
            cell_issues.append("low > high")

        if ohlc_incomplete:
            ohlc_bad_dates.append(trade_date)
            cell_status = "failed"
            if cell_missing:
                cell_issues.append(f"missing {', '.join(cell_missing)}")

        if not pe_required:
            pe_ok += 1
        else:
            has_valid_pe = (bar.pe is not None and bar.pe > 0) or (
                bar.pe_ttm is not None and bar.pe_ttm > 0
            )
            if has_valid_pe:
                pe_ok += 1
            else:
                cell_missing.append("pe")
                pe_missing_dates.append(trade_date)
                cell_issues.append("missing positive PE")
                if cell_status == "ok":
                    cell_status = "degraded"

        finality_norm = (bar.finality or "").strip().lower()
        if trade_date < today_trade_date and finality_norm == "provisional":
            provisional_stale_dates.append(trade_date)
            cell_issues.append("stale provisional finality")
            if cell_status == "ok":
                cell_status = "degraded"

        upstream_missing = [
            f
            for f in bar.missing_fields
            if (pe_required or f.lower() not in _PE_FIELD_NAMES) and f not in cell_missing
        ]
        if upstream_missing:
            cell_missing.extend(upstream_missing)
            quality_flagged_dates.append(trade_date)
            cell_issues.append(f"upstream missing: {', '.join(upstream_missing)}")
            if cell_status == "ok":
                cell_status = "degraded"

        q_flag = (bar.quality_flag or "").strip().lower()
        if q_flag and q_flag not in _CLEAN_QUALITY_FLAGS:
            if trade_date not in quality_flagged_dates:
                quality_flagged_dates.append(trade_date)
            cell_issues.append(f"quality_flag={bar.quality_flag}")
            if q_flag in _SEVERE_QUALITY_FLAGS:
                cell_status = "failed"
            elif cell_status == "ok":
                cell_status = "degraded"

        days.append(
            DailyDayCell(
                trade_date=trade_date,
                status=cell_status,
                finality=bar.finality,
                missing_fields=cell_missing,
                issue_summary="; ".join(cell_issues) if cell_issues else None,
            )
        )

    denominator = active_days + len(missing_dates)
    if denominator == 0:
        open_complete_pct = 100.0
        close_complete_pct = 100.0
        pe_complete_pct = 100.0
    else:
        open_complete_pct = round(open_ok / denominator * 100.0, 2)
        close_complete_pct = round(close_ok / denominator * 100.0, 2)
        pe_complete_pct = round(pe_ok / denominator * 100.0, 2)

    status = ProbeStatus.OK
    issues: list[str] = []

    if missing_dates:
        status = escalate_status(status, ProbeStatus.FAILED)
        issues.append(f"missing {len(missing_dates)} daily bar(s): {', '.join(missing_dates[:5])}")

    if ohlc_bad_dates:
        status = escalate_status(status, ProbeStatus.FAILED)
        issues.append(f"incomplete OHLC on {len(ohlc_bad_dates)} day(s): {', '.join(ohlc_bad_dates[:5])}")

    if open_complete_pct < thresholds.daily_completeness_warn_pct:
        status = escalate_status(status, ProbeStatus.FAILED)
        issues.append(
            f"open completeness {open_complete_pct:.1f}% < {thresholds.daily_completeness_warn_pct:.1f}%"
        )

    if close_complete_pct < thresholds.daily_completeness_warn_pct:
        status = escalate_status(status, ProbeStatus.FAILED)
        issues.append(
            f"close completeness {close_complete_pct:.1f}% < {thresholds.daily_completeness_warn_pct:.1f}%"
        )

    if pe_required and pe_missing_dates:
        pe_severity = (
            ProbeStatus.FAILED
            if pe_complete_pct < max(thresholds.pe_completeness_warn_pct - 15.0, 50.0)
            else ProbeStatus.DEGRADED
        )
        status = escalate_status(status, pe_severity)
        issues.append(
            f"PE missing on {len(pe_missing_dates)} day(s) ({pe_complete_pct:.1f}% complete): "
            f"{', '.join(pe_missing_dates[:5])}"
        )

    if provisional_stale_dates:
        status = escalate_status(status, ProbeStatus.DEGRADED)
        issues.append(
            f"stale provisional bars on {len(provisional_stale_dates)} historical day(s): "
            f"{', '.join(provisional_stale_dates[:5])}"
        )

    if quality_flagged_dates:
        has_severe = any(day.status == "failed" for day in days if day.trade_date in quality_flagged_dates)
        status = escalate_status(status, ProbeStatus.FAILED if has_severe else ProbeStatus.DEGRADED)
        issues.append(
            f"quality anomalies on {len(quality_flagged_dates)} day(s): {', '.join(quality_flagged_dates[:5])}"
        )

    return DailySymbolCompleteness(
        symbol=symbol_cfg.symbol,
        name=symbol_cfg.name,
        market=market,
        asset_class=symbol_cfg.asset_class,
        expected_days=expected_days,
        present_days=present_days,
        missing_dates=missing_dates,
        open_complete_pct=open_complete_pct,
        close_complete_pct=close_complete_pct,
        pe_complete_pct=pe_complete_pct,
        provisional_stale_dates=provisional_stale_dates,
        status=status,
        issues=issues,
        days=days,
    )


def evaluate_daily_timeliness(
    market: Market,
    trade_date: str,
    market_cfg: MarketConfig,
    *,
    t1_provisional_at: datetime | str | None = None,
    t2_final_at: datetime | str | None = None,
    ingested_at: datetime | str | None = None,
    now_utc: datetime | None = None,
    bar_final_present: bool = False,
) -> DailyTimelinessPoint:
    """Compute T1 provisional and T2 final landing delays relative to market close time."""
    tz = ZoneInfo(market_cfg.timezone)
    hour_str, minute_str = market_cfg.close_time.split(":")
    close_dt = datetime.strptime(trade_date[:10], "%Y-%m-%d").replace(
        hour=int(hour_str),
        minute=int(minute_str),
        tzinfo=tz,
    )
    close_utc = close_dt.astimezone(timezone.utc)

    t1_dt = _parse_dt(t1_provisional_at, tz)
    t2_dt = _parse_dt(t2_final_at, tz)
    ingested_dt = _parse_dt(ingested_at, tz)

    t1_minutes = (
        round((t1_dt.astimezone(timezone.utc) - close_utc).total_seconds() / 60.0, 1)
        if t1_dt is not None
        else None
    )
    t2_minutes = (
        round((t2_dt.astimezone(timezone.utc) - close_utc).total_seconds() / 60.0, 1)
        if t2_dt is not None
        else None
    )

    sla = market_cfg.daily_sla_minutes
    ingested_iso = ingested_dt.isoformat() if ingested_dt is not None else None

    if t2_minutes is not None:
        if t2_minutes <= sla:
            status = ProbeStatus.OK
            note = f"final landed in {t2_minutes:.1f}m (SLA {sla}m)"
        elif t2_minutes <= sla * 1.5:
            status = ProbeStatus.DEGRADED
            note = f"final exceeded SLA: {t2_minutes:.1f}m > {sla}m"
        else:
            status = ProbeStatus.FAILED
            note = f"final severely late: {t2_minutes:.1f}m > {sla * 1.5:.0f}m"
    elif bar_final_present:
        status = ProbeStatus.OK
        note = "final landed (ingested_at unavailable)"
    elif now_utc is not None:
        utc_now = now_utc.replace(tzinfo=timezone.utc) if now_utc.tzinfo is None else now_utc.astimezone(timezone.utc)
        elapsed_min = round((utc_now - close_utc).total_seconds() / 60.0, 1)
        if elapsed_min < 0:
            status = ProbeStatus.OK
            note = "before market close"
        elif elapsed_min <= sla:
            status = ProbeStatus.OK
            note = (
                f"provisional landed ({t1_minutes:.1f}m), final within {sla}m SLA"
                if t1_minutes is not None
                else f"within {sla}m post-close SLA window"
            )
        elif elapsed_min <= sla * 1.5:
            status = ProbeStatus.DEGRADED
            note = f"final overdue: {elapsed_min:.1f}m since close > {sla}m SLA"
        else:
            status = ProbeStatus.FAILED
            note = f"final missing beyond SLA: {elapsed_min:.1f}m since close"
    elif t1_minutes is not None:
        status = ProbeStatus.DEGRADED if t1_minutes > sla else ProbeStatus.OK
        note = f"provisional landed ({t1_minutes:.1f}m), awaiting final"
    else:
        status = ProbeStatus.FAILED
        note = "daily bar not landed"

    return DailyTimelinessPoint(
        trade_date=trade_date[:10],
        market=market,
        market_close_time=market_cfg.close_time,
        t1_provisional_minutes=t1_minutes,
        t2_final_minutes=t2_minutes,
        ingested_at=ingested_iso,
        sla_minutes=sla,
        status=status,
        note=note,
    )
