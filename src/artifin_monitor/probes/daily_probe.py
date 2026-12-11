from __future__ import annotations

import asyncio
import time
import uuid
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from artifin_monitor.evaluators.daily import (
    evaluate_daily_completeness,
    evaluate_daily_timeliness,
)
from artifin_monitor.evaluators.quote import escalate_status
from artifin_monitor.models import (
    AssetClass,
    DailyBarRaw,
    DailySymbolCompleteness,
    DailyTimelinessPoint,
    Market,
    MarketConfig,
    ProbeRunRecord,
    ProbeStatus,
    ProbeType,
    SymbolConfig,
)
from artifin_monitor.probes.base import ProbeContext, register_probe


def _fallback_weekdays(end_day: date, count: int) -> list[str]:
    result: list[str] = []
    cursor = end_day
    while len(result) < count:
        if cursor.weekday() < 5:
            result.append(cursor.strftime("%Y-%m-%d"))
        cursor -= timedelta(days=1)
    return sorted(result)


def _is_past_close_plus_sla(market_cfg: MarketConfig, now_utc: datetime) -> bool:
    tz = ZoneInfo(market_cfg.timezone)
    local_now = now_utc.astimezone(tz)
    hour_str, minute_str = market_cfg.close_time.split(":")
    close_dt = local_now.replace(hour=int(hour_str), minute=int(minute_str), second=0, microsecond=0)
    return local_now >= close_dt + timedelta(minutes=market_cfg.daily_sla_minutes)


async def _resolve_expected_dates(
    ctx: ProbeContext,
    market: Market,
    market_cfg: MarketConfig,
    count: int,
    *,
    include_today_if_open: bool = False,
) -> tuple[list[str], str, bool]:
    tz = ZoneInfo(market_cfg.timezone)
    local_today = ctx.now_utc.astimezone(tz).date()
    today_str = local_today.strftime("%Y-%m-%d")

    start_str = (local_today - timedelta(days=max(count * 2 + 10, 45))).strftime("%Y-%m-%d")
    cal_res = await ctx.artifin_client.get_trade_calendar(market.value, start_str, today_str)
    used_fallback_calendar = not (cal_res.ok and cal_res.data)
    open_dates = cal_res.data if not used_fallback_calendar else _fallback_weekdays(local_today, count + 2)

    if not include_today_if_open and not _is_past_close_plus_sla(market_cfg, ctx.now_utc):
        open_dates = [d for d in open_dates if d < today_str]

    return (open_dates or [])[-count:], today_str, used_fallback_calendar


async def _fetch_bars_with_fallback(
    ctx: ProbeContext,
    market: Market,
    symbol: str,
    start_date: str,
    end_date: str,
    *,
    asset_class: AssetClass = AssetClass.EQUITY_PROFITABLE,
) -> tuple[bool, list[DailyBarRaw], str | None]:
    primary = await ctx.artifin_client.get_daily_bars(symbol, start_date, end_date)
    if primary.ok and primary.data is not None:
        return True, primary.data, None
    fallback = await ctx.artifin_client.get_v1_stock_daily(
        market.value,
        symbol,
        start_date,
        end_date,
        asset_class=asset_class,
        limit=500,
    )
    if fallback.ok and fallback.data is not None:
        return True, fallback.data, None
    err = primary.error_message or fallback.error_message or "daily bars unavailable"
    return False, [], err


@register_probe
class DailyCompletenessProbe:
    probe_type = ProbeType.DAILY_COMPLETENESS

    async def run(
        self,
        ctx: ProbeContext,
        market: Market | None = None,
    ) -> list[ProbeRunRecord]:
        selected = [market] if market else list(ctx.config.markets.keys())
        checked_at = ctx.now_utc.astimezone(timezone.utc).isoformat()
        lookback = ctx.config.thresholds.daily_lookback_days
        records: list[ProbeRunRecord] = []

        for mkt in selected:
            market_cfg = ctx.config.markets.get(mkt)
            if market_cfg is None:
                continue
            start = time.perf_counter()
            expected_dates, today_str, used_fallback_calendar = await _resolve_expected_dates(
                ctx,
                mkt,
                market_cfg,
                lookback,
                include_today_if_open=False,
            )
            if not expected_dates:
                continue

            range_start, range_end = expected_dates[0], expected_dates[-1]

            async def _check_symbol(sym: SymbolConfig) -> tuple[DailySymbolCompleteness, str | None]:
                ok, bars, err = await _fetch_bars_with_fallback(
                    ctx,
                    mkt,
                    sym.symbol,
                    range_start,
                    range_end,
                    asset_class=sym.asset_class,
                )
                evaluated = evaluate_daily_completeness(
                    sym,
                    mkt,
                    expected_dates,
                    bars if ok else [],
                    ctx.config.thresholds,
                    today_trade_date=today_str,
                )
                return evaluated, None if ok else f"{sym.symbol}: 日线获取失败（{err}）"

            results = list(await asyncio.gather(*(_check_symbol(sym) for sym in market_cfg.symbols)))
            elapsed_ms = round((time.perf_counter() - start) * 1000.0, 2)

            items: list[DailySymbolCompleteness] = []
            overall = ProbeStatus.OK
            issues: list[str] = []
            for comp, fetch_err in results:
                items.append(comp)
                overall = escalate_status(overall, comp.status)
                if fetch_err:
                    issues.append(fetch_err)
                for issue in comp.issues:
                    issues.append(f"{comp.symbol}: {issue}")

            avg_close = round(sum(i.close_complete_pct for i in items) / len(items), 1) if items else 100.0
            avg_pe = round(sum(i.pe_complete_pct for i in items) / len(items), 1) if items else 100.0
            cal_suffix = "（交易日历接口异常，已降级按工作日推算）" if used_fallback_calendar else ""
            records.append(
                ProbeRunRecord(
                    run_id=uuid.uuid4().hex[:12],
                    probe_type=self.probe_type,
                    market=mkt,
                    status=overall,
                    latency_ms=elapsed_ms,
                    summary=(
                        f"{market_cfg.name or mkt.value}日线完整性（近 {len(expected_dates)} 个交易日）："
                        f"OHLC {avg_close:.1f}%，PE {avg_pe:.1f}%{cal_suffix}"
                    ),
                    issues=issues,
                    is_demo=False,
                    checked_at=checked_at,
                    payload={"items": [item.model_dump() for item in items]},
                )
            )
        return records


@register_probe
class DailyTimelinessProbe:
    probe_type = ProbeType.DAILY_TIMELINESS

    async def run(
        self,
        ctx: ProbeContext,
        market: Market | None = None,
    ) -> list[ProbeRunRecord]:
        selected = [market] if market else list(ctx.config.markets.keys())
        checked_at = ctx.now_utc.astimezone(timezone.utc).isoformat()
        records: list[ProbeRunRecord] = []

        for mkt in selected:
            market_cfg = ctx.config.markets.get(mkt)
            if market_cfg is None or not market_cfg.symbols:
                continue
            start = time.perf_counter()
            expected_dates, today_str, used_fallback_calendar = await _resolve_expected_dates(
                ctx,
                mkt,
                market_cfg,
                14,
                include_today_if_open=True,
            )
            if not expected_dates:
                continue

            tz = ZoneInfo(market_cfg.timezone)
            hour_str, minute_str = market_cfg.close_time.split(":")
            today_close_utc = datetime.strptime(today_str, "%Y-%m-%d").replace(
                hour=int(hour_str),
                minute=int(minute_str),
                tzinfo=tz,
            ).astimezone(timezone.utc)

            anchor = market_cfg.symbols[0]
            ok, bars, err = await _fetch_bars_with_fallback(
                ctx,
                mkt,
                anchor.symbol,
                expected_dates[0],
                expected_dates[-1],
                asset_class=anchor.asset_class,
            )
            bars_by_date = {b.trade_date[:10]: b for b in bars} if ok else {}

            points: list[DailyTimelinessPoint] = []
            for trade_date in expected_dates:
                bar = bars_by_date.get(trade_date)
                t1_at: str | None = None
                t2_at: str | None = None
                ingested_at: str | None = bar.ingested_at if bar else None
                finality_norm = (bar.finality or "final").strip().lower() if bar is not None else "final"
                is_today = trade_date == today_str
                is_pre_close_today = is_today and ctx.now_utc < today_close_utc

                if bar is not None and not is_pre_close_today:
                    if bar.ingested_at:
                        observed_ts: str | None = bar.ingested_at
                    elif is_today:
                        existing_obs = (
                            ctx.store.get_timeliness_observation(mkt, trade_date)
                            if ctx.store is not None
                            else None
                        )
                        # Only fall back to observation wall-clock when watching provisional->final transition;
                        # never fabricate T2 from cold-start checked_at or bar.as_of when final bar lacks ingested_at.
                        observed_ts = (
                            checked_at
                            if (finality_norm == "provisional" or existing_obs is not None)
                            else None
                        )
                    else:
                        # Historical bars must not fabricate today's checked_at or market close as_of.
                        observed_ts = None

                    if observed_ts is not None:
                        if ctx.store is not None:
                            tracked = ctx.store.record_timeliness_observation(
                                mkt,
                                trade_date,
                                finality=finality_norm,
                                observed_at=observed_ts,
                                ingested_at=bar.ingested_at,
                            )
                            t1_at = tracked.get("t1_provisional_at")
                            t2_at = tracked.get("t2_final_at")
                            ingested_at = tracked.get("ingested_at") or ingested_at
                        else:
                            if finality_norm == "provisional":
                                t1_at = observed_ts
                            else:
                                t2_at = observed_ts
                    elif ctx.store is not None:
                        tracked = ctx.store.get_timeliness_observation(mkt, trade_date)
                        if tracked is not None:
                            t1_at = tracked.get("t1_provisional_at")
                            t2_at = tracked.get("t2_final_at")
                            ingested_at = tracked.get("ingested_at") or ingested_at
                elif bar is None and ctx.store is not None:
                    tracked = ctx.store.get_timeliness_observation(mkt, trade_date)
                    if tracked is not None:
                        t1_at = tracked.get("t1_provisional_at")
                        t2_at = tracked.get("t2_final_at")
                        ingested_at = tracked.get("ingested_at")

                bar_final_present = bool(
                    bar is not None and not is_pre_close_today and finality_norm != "provisional"
                )
                point = evaluate_daily_timeliness(
                    mkt,
                    trade_date,
                    market_cfg,
                    t1_provisional_at=t1_at,
                    t2_final_at=t2_at,
                    ingested_at=ingested_at,
                    now_utc=ctx.now_utc,
                    bar_final_present=bar_final_present,
                )
                points.append(point)

            elapsed_ms = round((time.perf_counter() - start) * 1000.0, 2)
            overall = ProbeStatus.OK
            issues: list[str] = []
            if not ok:
                overall = ProbeStatus.FAILED
                issues.append(f"{anchor.symbol} 日线获取失败：{err}")

            def _is_pre_close(pt: DailyTimelinessPoint) -> bool:
                return pt.t2_final_minutes is None and pt.status == ProbeStatus.OK and pt.note == "尚未收盘"

            non_pre_close = [pt for pt in points if not _is_pre_close(pt)]
            actionable_point = non_pre_close[-1] if non_pre_close else (points[-1] if points else None)
            if actionable_point is not None:
                overall = escalate_status(overall, actionable_point.status)
                if actionable_point.status != ProbeStatus.OK:
                    issues.append(
                        f"{actionable_point.trade_date}: {actionable_point.note or actionable_point.status.value}"
                    )

            latest_t2 = actionable_point.t2_final_minutes if actionable_point is not None else None
            if latest_t2 is not None:
                t2_label = f"{latest_t2:.1f} 分钟"
            elif actionable_point is not None and _is_pre_close(actionable_point):
                t2_label = "尚未收盘"
            else:
                t2_label = "待落地"
            date_tag = f"{actionable_point.trade_date} " if actionable_point is not None else ""
            cal_suffix = "（交易日历接口异常，已降级按工作日推算）" if used_fallback_calendar else ""
            records.append(
                ProbeRunRecord(
                    run_id=uuid.uuid4().hex[:12],
                    probe_type=self.probe_type,
                    market=mkt,
                    status=overall,
                    latency_ms=elapsed_ms,
                    summary=f"{market_cfg.name or mkt.value}日线时效（SLA {market_cfg.daily_sla_minutes} 分钟）：{date_tag}T2 {t2_label}{cal_suffix}",
                    issues=issues,
                    is_demo=False,
                    checked_at=checked_at,
                    payload={"points": [pt.model_dump() for pt in points]},
                )
            )
        return records
