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

    bars_by_date: dict[str, DailyBarRaw] = {}
    duplicate_dates: list[str] = []
    future_dates: list[str] = []
    for bar in bars:
        td = bar.trade_date[:10]
        if td > today_trade_date and td not in future_dates:
            future_dates.append(td)
        if td in bars_by_date and td not in duplicate_dates:
            duplicate_dates.append(td)
        bars_by_date[td] = bar

    pe_required = symbol_cfg.asset_class == AssetClass.EQUITY_PROFITABLE

    present_days = 0
    active_days = 0
    open_ok = 0
    close_ok = 0
    pe_ok = 0
    frozen_streak = 0
    max_frozen_streak = 0

    missing_dates: list[str] = []
    provisional_stale_dates: list[str] = []
    ohlc_bad_dates: list[str] = []
    pe_missing_dates: list[str] = []
    quality_flagged_dates: list[str] = []
    quality_flag_values: list[str] = []
    days: list[DailyDayCell] = []

    for trade_date in ordered_dates:
        bar = bars_by_date.get(trade_date)
        if bar is None:
            frozen_streak = 0
            missing_dates.append(trade_date)
            days.append(
                DailyDayCell(
                    trade_date=trade_date,
                    status="failed",
                    missing_fields=["row"],
                    issue_summary="缺失当日日线记录",
                )
            )
            continue

        present_days += 1
        if bar.is_suspended is True:
            frozen_streak = 0
            days.append(
                DailyDayCell(
                    trade_date=trade_date,
                    status="suspended",
                    finality=bar.finality,
                    missing_fields=[],
                    issue_summary="停牌",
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
        ohlc_invariant_bad = False
        if has_high and has_low and bar.low is not None and bar.high is not None:
            if bar.low > bar.high:
                ohlc_invariant_bad = True
                cell_issues.append("最低价高于最高价")
            else:
                if has_open and bar.open is not None and (
                    bar.open > bar.high * 1.0001 or bar.open < bar.low * 0.9999
                ):
                    ohlc_invariant_bad = True
                    cell_issues.append("开盘价超出 [low, high] 区间")
                if has_close and bar.close is not None and (
                    bar.close > bar.high * 1.0001 or bar.close < bar.low * 0.9999
                ):
                    ohlc_invariant_bad = True
                    cell_issues.append("收盘价超出 [low, high] 区间")

        if (bar.volume is not None and bar.volume < 0) or (
            bar.amount is not None and bar.amount < 0
        ):
            ohlc_invariant_bad = True
            cell_issues.append("成交量或成交额为负")

        if ohlc_incomplete or ohlc_invariant_bad:
            ohlc_bad_dates.append(trade_date)
            cell_status = "failed"
            if cell_missing:
                cell_issues.append(f"缺失字段：{', '.join(cell_missing)}")

        is_frozen_day = bool(
            has_open
            and has_high
            and has_low
            and has_close
            and bar.open == bar.high == bar.low == bar.close
            and bar.volume == 0
        )
        if is_frozen_day:
            frozen_streak += 1
            if frozen_streak > max_frozen_streak:
                max_frozen_streak = frozen_streak
        else:
            frozen_streak = 0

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
                cell_issues.append("缺失有效正值 PE")
                if cell_status == "ok":
                    cell_status = "degraded"

        finality_norm = (bar.finality or "").strip().lower()
        if trade_date < today_trade_date and finality_norm == "provisional":
            provisional_stale_dates.append(trade_date)
            cell_issues.append("历史日线仍为暂定版 (provisional)")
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
            cell_issues.append(f"上游标记缺失：{', '.join(upstream_missing)}")
            if cell_status == "ok":
                cell_status = "degraded"

        q_flag = (bar.quality_flag or "").strip().lower()
        if q_flag and q_flag not in _CLEAN_QUALITY_FLAGS:
            if trade_date not in quality_flagged_dates:
                quality_flagged_dates.append(trade_date)
            raw_flag = (bar.quality_flag or "").strip()
            if raw_flag and raw_flag not in quality_flag_values:
                quality_flag_values.append(raw_flag)
            cell_issues.append(f"质量标记异常：{bar.quality_flag}")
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
        issues.append(f"缺失 {len(missing_dates)} 个交易日日线：{', '.join(missing_dates[:5])}")

    if ohlc_bad_dates:
        status = escalate_status(status, ProbeStatus.FAILED)
        issues.append(f"有 {len(ohlc_bad_dates)} 个交易日 OHLC 不完整：{', '.join(ohlc_bad_dates[:5])}")

    if open_complete_pct < thresholds.daily_completeness_warn_pct:
        status = escalate_status(status, ProbeStatus.FAILED)
        issues.append(
            f"开盘价完整率 {open_complete_pct:.1f}% < 阈值 {thresholds.daily_completeness_warn_pct:.1f}%"
        )

    if close_complete_pct < thresholds.daily_completeness_warn_pct:
        status = escalate_status(status, ProbeStatus.FAILED)
        issues.append(
            f"收盘价完整率 {close_complete_pct:.1f}% < 阈值 {thresholds.daily_completeness_warn_pct:.1f}%"
        )

    if pe_required and pe_missing_dates:
        pe_severity = (
            ProbeStatus.FAILED
            if pe_complete_pct < max(thresholds.pe_completeness_warn_pct - 15.0, 50.0)
            else ProbeStatus.DEGRADED
        )
        status = escalate_status(status, pe_severity)
        issues.append(
            f"有 {len(pe_missing_dates)} 个交易日缺失 PE（完整率 {pe_complete_pct:.1f}%）："
            f"{', '.join(pe_missing_dates[:5])}"
        )

    if provisional_stale_dates:
        status = escalate_status(status, ProbeStatus.DEGRADED)
        issues.append(
            f"有 {len(provisional_stale_dates)} 个历史交易日仍为暂定版："
            f"{', '.join(provisional_stale_dates[:5])}"
        )

    if quality_flagged_dates:
        has_severe = any(day.status == "failed" for day in days if day.trade_date in quality_flagged_dates)
        status = escalate_status(status, ProbeStatus.FAILED if has_severe else ProbeStatus.DEGRADED)
        flag_suffix = (
            f"（上游返回 quality_flag={'/'.join(quality_flag_values[:3])}）"
            if quality_flag_values
            else ""
        )
        issues.append(
            f"有 {len(quality_flagged_dates)} 个交易日存在质量标记异常{flag_suffix}：{', '.join(quality_flagged_dates[:5])}"
        )

    if duplicate_dates:
        status = escalate_status(status, ProbeStatus.DEGRADED)
        issues.append(f"存在重复交易日记录：{', '.join(sorted(duplicate_dates)[:5])}")

    if future_dates:
        status = escalate_status(status, ProbeStatus.FAILED)
        issues.append(f"存在未来交易日脏数据：{', '.join(sorted(future_dates)[:5])}")

    if max_frozen_streak >= 3:
        status = escalate_status(status, ProbeStatus.DEGRADED)
        issues.append(
            f"连续 {max_frozen_streak} 个交易日零成交且价格冻结（疑似停牌漏标或数据卡死）"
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
        if t2_minutes < 0:
            status = ProbeStatus.DEGRADED
            note = f"终版写入时间早于收盘时间（{t2_minutes:.1f} 分钟，疑似时区或提前标终版异常）"
        elif t2_minutes <= sla:
            status = ProbeStatus.OK
            note = f"终版于收盘后 {t2_minutes:.1f} 分钟落地（SLA {sla} 分钟）"
        elif t2_minutes <= sla * 1.5:
            status = ProbeStatus.DEGRADED
            note = f"终版落地超时：{t2_minutes:.1f} 分钟 > SLA {sla} 分钟"
        else:
            status = ProbeStatus.FAILED
            if t2_minutes >= 720.0:
                note = (
                    f"终版严重超时：{t2_minutes:.1f} 分钟 > {sla * 1.5:.0f} 分钟"
                    "（>12h，疑似次日回补覆盖 ingested_at）"
                )
            else:
                note = f"终版严重超时：{t2_minutes:.1f} 分钟 > {sla * 1.5:.0f} 分钟"
    elif bar_final_present:
        status = ProbeStatus.OK
        note = "终版已落地（上游未返回 ingested_at 时间戳）"
    elif now_utc is not None:
        utc_now = now_utc.replace(tzinfo=timezone.utc) if now_utc.tzinfo is None else now_utc.astimezone(timezone.utc)
        elapsed_min = round((utc_now - close_utc).total_seconds() / 60.0, 1)
        if elapsed_min < 0:
            status = ProbeStatus.OK
            note = "尚未收盘"
        elif elapsed_min <= sla:
            status = ProbeStatus.OK
            note = (
                f"暂定版已落地（{t1_minutes:.1f} 分钟），终版处于 {sla} 分钟 SLA 窗口内"
                if t1_minutes is not None
                else f"处于收盘后 {sla} 分钟 SLA 窗口内"
            )
        elif elapsed_min <= sla * 1.5:
            status = ProbeStatus.DEGRADED
            note = f"终版超时未落地：距收盘已 {elapsed_min:.1f} 分钟 > SLA {sla} 分钟"
        else:
            status = ProbeStatus.FAILED
            note = f"终版严重缺失：距收盘已 {elapsed_min:.1f} 分钟"
    elif t1_minutes is not None:
        status = ProbeStatus.DEGRADED if t1_minutes > sla else ProbeStatus.OK
        note = f"暂定版已落地（{t1_minutes:.1f} 分钟），等待终版更新"
    else:
        status = ProbeStatus.FAILED
        note = "当日日线尚未落地"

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
