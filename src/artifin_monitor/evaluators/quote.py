from __future__ import annotations

import math
import re
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from artifin_monitor.clients.artifin import FetchResult
from artifin_monitor.models import (
    CallAuctionCheckItem,
    CallAuctionRowRaw,
    Market,
    MarketConfig,
    ProbeStatus,
    QuoteCheckItem,
    QuoteSnapshotRaw,
    ReferenceQuote,
    SymbolConfig,
    ThresholdConfig,
)

_WINDOW_RE = re.compile(r"(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})")

_MARKET_TZ: dict[Market, str] = {
    Market.CN: "Asia/Shanghai",
    Market.HK: "Asia/Shanghai",
    Market.US: "America/New_York",
}

_STATUS_RANK: dict[ProbeStatus, int] = {
    ProbeStatus.OK: 0,
    ProbeStatus.DEGRADED: 1,
    ProbeStatus.FAILED: 2,
}

_SUSPENDED_SECURITY_STATUSES = frozenset({"suspended", "halted", "paused", "trading_halt"})
_STALE_FRESHNESS_STATUSES = frozenset({"stale", "expired", "degraded"})


def _is_finite_num(value: float | None) -> bool:
    return value is not None and math.isfinite(value)


def escalate_status(current: ProbeStatus, candidate: ProbeStatus) -> ProbeStatus:
    return candidate if _STATUS_RANK[candidate] > _STATUS_RANK[current] else current


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _parse_iso_timestamp(raw: str | None, default_tz: str) -> datetime | None:
    if not raw or not raw.strip():
        return None
    cleaned = raw.strip().replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(cleaned)
    except ValueError:
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M:%S", "%Y%m%d%H%M%S"):
            try:
                parsed = datetime.strptime(cleaned, fmt)
                break
            except ValueError:
                continue
        else:
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=ZoneInfo(default_tz))
    return parsed.astimezone(timezone.utc)


def determine_time_slot(
    market_cfg: MarketConfig,
    now_utc: datetime,
    open_trade_dates: set[str] | list[str] | None = None,
) -> tuple[str, bool]:
    """Return (slot_id, is_active_session) for a market at a given UTC timestamp."""
    local_dt = _ensure_utc(now_utc).astimezone(ZoneInfo(market_cfg.timezone))
    if local_dt.weekday() >= 5:
        return ("off_hours", False)
    if open_trade_dates is not None and local_dt.strftime("%Y-%m-%d") not in open_trade_dates:
        return ("off_hours", False)

    current_minutes = local_dt.hour * 60 + local_dt.minute
    for slot in market_cfg.time_slots:
        match = _WINDOW_RE.search(slot.window)
        if not match:
            continue
        start_min = int(match.group(1)) * 60 + int(match.group(2))
        end_min = int(match.group(3)) * 60 + int(match.group(4))
        is_close = slot.id.endswith("_close")
        in_window = (
            start_min <= current_minutes <= end_min
            if is_close
            else start_min <= current_minutes < end_min
        )
        if in_window:
            return (slot.id, not is_close)
    return ("off_hours", False)


def _pct_diff(actual: float, reference: float) -> float:
    return round((actual - reference) / reference * 100.0, 4)


def evaluate_quote_sample(
    symbol_cfg: SymbolConfig,
    market: Market,
    fetch_result: FetchResult[QuoteSnapshotRaw],
    ref_quote: ReferenceQuote | None,
    thresholds: ThresholdConfig,
    *,
    time_slot: str,
    is_active_session: bool,
    now_utc: datetime,
) -> QuoteCheckItem:
    """Evaluate one upstream quote fetch against freshness, degradation, and reference rules."""
    utc_now = _ensure_utc(now_utc)
    checked_at = utc_now.isoformat()

    ref_price = ref_quote.price if ref_quote else None
    ref_open = ref_quote.open if ref_quote else None
    ref_source = ref_quote.source if ref_quote else None

    if not fetch_result.ok or fetch_result.data is None:
        code = fetch_result.error_code or "QUOTE_FETCH_FAILED"
        msg = fetch_result.error_message or "上游行情不可用"
        return QuoteCheckItem(
            symbol=symbol_cfg.symbol,
            name=symbol_cfg.name,
            market=market,
            asset_class=symbol_cfg.asset_class,
            status=ProbeStatus.FAILED,
            time_slot=time_slot,
            http_status=fetch_result.status_code,
            latency_ms=fetch_result.latency_ms,
            ref_price=ref_price,
            ref_open=ref_open,
            ref_source=ref_source,
            issues=[f"{code}：{msg}"],
            checked_at=checked_at,
        )

    quote = fetch_result.data
    status = ProbeStatus.OK
    issues: list[str] = []

    if fetch_result.latency_ms > thresholds.quote_latency_warn_ms:
        status = escalate_status(status, ProbeStatus.DEGRADED)
        issues.append(
            f"请求延迟偏慢：{fetch_result.latency_ms:.0f}ms > {thresholds.quote_latency_warn_ms}ms"
        )

    price_valid = _is_finite_num(quote.price) and quote.price is not None and quote.price > 0
    if not price_valid:
        status = escalate_status(status, ProbeStatus.FAILED)
        issues.append("最新价缺失、非数值或非正数")

    for field_name, val in (("开盘价", quote.open), ("最高价", quote.high), ("最低价", quote.low)):
        if val is not None and not math.isfinite(val):
            status = escalate_status(status, ProbeStatus.FAILED)
            issues.append(f"{field_name}非有限数值 (NaN/Inf)")

    has_hl = (
        _is_finite_num(quote.high)
        and _is_finite_num(quote.low)
        and quote.high is not None
        and quote.low is not None
        and quote.high > 0
        and quote.low > 0
    )
    if has_hl and quote.low is not None and quote.high is not None:
        if quote.low > quote.high:
            status = escalate_status(status, ProbeStatus.FAILED)
            issues.append("高低价倒挂：low > high")
        else:
            if price_valid and quote.price is not None and (
                quote.price > quote.high * 1.0001 or quote.price < quote.low * 0.9999
            ):
                status = escalate_status(status, ProbeStatus.FAILED)
                issues.append("最新价越界：不在当日 [low, high] 区间")
            if (
                _is_finite_num(quote.open)
                and quote.open is not None
                and quote.open > 0
                and (quote.open > quote.high * 1.0001 or quote.open < quote.low * 0.9999)
            ):
                status = escalate_status(status, ProbeStatus.FAILED)
                issues.append("开盘价越界：不在当日 [low, high] 区间")

    is_pre_open = time_slot.endswith(("_call_auction", "_pre_open", "_pre_market"))
    fallback_norm = (quote.fallback_reason or "").strip()
    is_pre_open_no_trade = is_pre_open and "no_trade_yet" in fallback_norm.lower()
    security_status_norm = (quote.security_status or "").strip().lower()
    is_suspended = security_status_norm in _SUSPENDED_SECURITY_STATUSES or (
        is_active_session
        and not is_pre_open
        and (quote.open is None or not math.isfinite(quote.open) or quote.open <= 0)
        and ref_quote is not None
        and ref_quote.open is None
        and price_valid
        and quote.price is not None
        and quote.prev_close is not None
        and math.isfinite(quote.prev_close)
        and abs(quote.price - quote.prev_close) < 1e-6
    )

    as_of_dt = _parse_iso_timestamp(quote.as_of, _MARKET_TZ[market])
    ref_as_of_dt = _parse_iso_timestamp(ref_quote.as_of, _MARKET_TZ[market]) if ref_quote else None
    ref_behind_seconds = (
        (as_of_dt - ref_as_of_dt).total_seconds()
        if (as_of_dt is not None and ref_as_of_dt is not None)
        else None
    )

    if is_active_session and not is_pre_open_no_trade and not is_suspended:
        quote_type_norm = (quote.quote_type or "").strip().lower()
        freshness_norm = (quote.freshness_status or "").strip().lower()

        if freshness_norm in _STALE_FRESHNESS_STATUSES:
            status = escalate_status(status, ProbeStatus.DEGRADED)
            issues.append(f"上游标记数据陈旧：freshness_status={quote.freshness_status}")

        age_seconds = (utc_now - as_of_dt).total_seconds() if as_of_dt is not None else None
        verified_current_delayed = (
            quote_type_norm == "delayed"
            and freshness_norm == "current"
            and quote.delay_minutes == 0
            and not fallback_norm
            and age_seconds is not None
            and age_seconds <= thresholds.quote_stale_seconds
        )
        if quote_type_norm == "eod" or (quote_type_norm == "delayed" and not verified_current_delayed):
            status = escalate_status(status, ProbeStatus.DEGRADED)
            issues.append(f"静默降级：在 {time_slot} 时段返回 quote_type={quote.quote_type}")

        if fallback_norm:
            status = escalate_status(status, ProbeStatus.DEGRADED)
            issues.append(f"已触发兜底回退：{fallback_norm}")

        max_delay_minutes = thresholds.quote_stale_seconds / 60.0
        if (
            quote.delay_minutes is not None
            and math.isfinite(quote.delay_minutes)
            and quote.delay_minutes > max_delay_minutes
        ):
            status = escalate_status(status, ProbeStatus.DEGRADED)
            issues.append(f"行情延迟 {quote.delay_minutes:.1f} 分钟")

        if age_seconds is not None and age_seconds > thresholds.quote_stale_seconds:
            status = escalate_status(status, ProbeStatus.DEGRADED)
            issues.append(
                f"行情时间戳过旧：as_of 已滞后 {int(age_seconds)} 秒 > {thresholds.quote_stale_seconds} 秒"
            )

        if not is_pre_open and (
            quote.open is None or not math.isfinite(quote.open) or quote.open <= 0
        ):
            status = escalate_status(status, ProbeStatus.FAILED)
            issues.append(f"在 {time_slot} 交易时段开盘价缺失或非正数")

        if (
            not is_pre_open
            and ref_behind_seconds is not None
            and ref_behind_seconds < -thresholds.quote_stale_seconds
        ):
            status = escalate_status(status, ProbeStatus.DEGRADED)
            issues.append(f"相对外部基准滞后 {int(-ref_behind_seconds)} 秒")

    if (
        price_valid
        and quote.price is not None
        and _is_finite_num(quote.prev_close)
        and quote.prev_close is not None
        and quote.prev_close > 0
    ):
        move_pct = abs((quote.price - quote.prev_close) / quote.prev_close) * 100.0
        if move_pct > 50.0:
            ref_confirms_extreme = bool(
                ref_quote
                and _is_finite_num(ref_quote.price)
                and _is_finite_num(ref_quote.prev_close)
                and ref_quote.price is not None
                and ref_quote.prev_close is not None
                and ref_quote.prev_close > 0
                and abs((ref_quote.price - ref_quote.prev_close) / ref_quote.prev_close) * 100.0 > 30.0
            )
            if not ref_confirms_extreme:
                status = escalate_status(status, ProbeStatus.FAILED)
                issues.append(f"单日涨跌极端跳变 {move_pct:.1f}%（疑似单位错乱或未复权异常）")

    benchmark_is_stale = ref_behind_seconds is not None and ref_behind_seconds > 120.0
    price_diff_pct: float | None = None
    if (
        price_valid
        and quote.price is not None
        and ref_price is not None
        and math.isfinite(ref_price)
        and ref_price > 0
    ):
        price_diff_pct = _pct_diff(quote.price, ref_price)
        if not is_pre_open_no_trade and not benchmark_is_stale:
            abs_price_diff = abs(price_diff_pct)
            if abs_price_diff > thresholds.price_diff_pct_limit * 2:
                status = escalate_status(status, ProbeStatus.FAILED)
                issues.append(
                    f"与 {ref_source} 最新价偏差 {price_diff_pct:+.3f}% > {thresholds.price_diff_pct_limit * 2:.2f}%"
                )
            elif abs_price_diff > thresholds.price_diff_pct_limit:
                status = escalate_status(status, ProbeStatus.DEGRADED)
                issues.append(
                    f"与 {ref_source} 最新价偏差 {price_diff_pct:+.3f}% > {thresholds.price_diff_pct_limit:.2f}%"
                )

    open_diff_pct: float | None = None
    if (
        _is_finite_num(quote.open)
        and quote.open is not None
        and quote.open > 0
        and ref_open is not None
        and math.isfinite(ref_open)
        and ref_open > 0
    ):
        open_diff_pct = _pct_diff(quote.open, ref_open)
        if not is_pre_open_no_trade:
            abs_open_diff = abs(open_diff_pct)
            if abs_open_diff > thresholds.open_diff_pct_limit * 2:
                status = escalate_status(status, ProbeStatus.FAILED)
                issues.append(
                    f"与 {ref_source} 开盘价偏差 {open_diff_pct:+.3f}% > {thresholds.open_diff_pct_limit * 2:.2f}%"
                )
            elif abs_open_diff > thresholds.open_diff_pct_limit:
                status = escalate_status(status, ProbeStatus.DEGRADED)
                issues.append(
                    f"与 {ref_source} 开盘价偏差 {open_diff_pct:+.3f}% > {thresholds.open_diff_pct_limit:.2f}%"
                )

    return QuoteCheckItem(
        symbol=symbol_cfg.symbol,
        name=symbol_cfg.name,
        market=market,
        asset_class=symbol_cfg.asset_class,
        status=status,
        time_slot=time_slot,
        http_status=fetch_result.status_code,
        latency_ms=fetch_result.latency_ms,
        price=quote.price,
        open_price=quote.open,
        prev_close=quote.prev_close,
        ref_price=ref_price,
        ref_open=ref_open,
        ref_source=ref_source,
        price_diff_pct=price_diff_pct,
        open_diff_pct=open_diff_pct,
        quote_type=quote.quote_type,
        finality=quote.finality,
        market_session=quote.market_session,
        fallback_reason=quote.fallback_reason,
        delay_minutes=quote.delay_minutes,
        as_of=quote.as_of,
        issues=issues,
        checked_at=checked_at,
    )


def evaluate_call_auction(
    symbol_cfg: SymbolConfig,
    trade_date: str,
    row: CallAuctionRowRaw | None,
    official_open: float | None,
    ref_open: float | None,
    thresholds: ThresholdConfig,
) -> CallAuctionCheckItem:
    """Validate CN call auction indicative price against official and reference open prices."""
    if row is None:
        return CallAuctionCheckItem(
            symbol=symbol_cfg.symbol,
            name=symbol_cfg.name,
            trade_date=trade_date,
            official_open=official_open,
            ref_open=ref_open,
            status=ProbeStatus.FAILED,
            issues=[f"缺失 {trade_date} 集合竞价数据"],
        )

    status = ProbeStatus.OK
    issues: list[str] = []
    indicative = row.indicative_price

    if indicative is None or indicative <= 0:
        status = escalate_status(status, ProbeStatus.FAILED)
        issues.append("缺失有效集合竞价参考价 (indicative_price)")

    diff_vs_open_pct: float | None = None
    if indicative is not None and indicative > 0 and official_open is not None and official_open > 0:
        diff_vs_open_pct = _pct_diff(indicative, official_open)
        abs_open_diff = abs(diff_vs_open_pct)
        if abs_open_diff > thresholds.call_auction_diff_pct_limit * 2:
            status = escalate_status(status, ProbeStatus.FAILED)
            issues.append(
                f"竞价参考价与正式开盘价偏差 {diff_vs_open_pct:+.3f}% > "
                f"{thresholds.call_auction_diff_pct_limit * 2:.2f}%"
            )
        elif abs_open_diff > thresholds.call_auction_diff_pct_limit:
            status = escalate_status(status, ProbeStatus.DEGRADED)
            issues.append(
                f"竞价参考价与正式开盘价偏差 {diff_vs_open_pct:+.3f}% > "
                f"{thresholds.call_auction_diff_pct_limit:.2f}%"
            )

    diff_vs_ref_pct: float | None = None
    if indicative is not None and indicative > 0 and ref_open is not None and ref_open > 0:
        diff_vs_ref_pct = _pct_diff(indicative, ref_open)
        abs_ref_diff = abs(diff_vs_ref_pct)
        if abs_ref_diff > thresholds.call_auction_diff_pct_limit * 2:
            status = escalate_status(status, ProbeStatus.FAILED)
            issues.append(
                f"竞价参考价与基准开盘价偏差 {diff_vs_ref_pct:+.3f}% > "
                f"{thresholds.call_auction_diff_pct_limit * 2:.2f}%"
            )
        elif abs_ref_diff > thresholds.call_auction_diff_pct_limit:
            status = escalate_status(status, ProbeStatus.DEGRADED)
            issues.append(
                f"竞价参考价与基准开盘价偏差 {diff_vs_ref_pct:+.3f}% > "
                f"{thresholds.call_auction_diff_pct_limit:.2f}%"
            )

    return CallAuctionCheckItem(
        symbol=symbol_cfg.symbol,
        name=symbol_cfg.name,
        trade_date=row.trade_date[:10] if row.trade_date else trade_date,
        auction_session=row.auction_session,
        indicative_price=indicative,
        matched_volume=row.matched_volume,
        official_open=official_open,
        ref_open=ref_open,
        diff_vs_open_pct=diff_vs_open_pct,
        diff_vs_ref_pct=diff_vs_ref_pct,
        source_event_time=row.source_event_time,
        observed_at=row.observed_at,
        status=status,
        issues=issues,
    )
