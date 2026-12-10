from __future__ import annotations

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
        msg = fetch_result.error_message or "upstream quote unavailable"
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
            issues=[f"{code}: {msg}"],
            checked_at=checked_at,
        )

    quote = fetch_result.data
    status = ProbeStatus.OK
    issues: list[str] = []

    if fetch_result.latency_ms > thresholds.quote_latency_warn_ms:
        status = escalate_status(status, ProbeStatus.DEGRADED)
        issues.append(
            f"high latency: {fetch_result.latency_ms:.0f}ms > {thresholds.quote_latency_warn_ms}ms"
        )

    if quote.price is None or quote.price <= 0:
        status = escalate_status(status, ProbeStatus.FAILED)
        issues.append("missing or non-positive price")

    if is_active_session:
        quote_type_norm = (quote.quote_type or "").strip().lower()
        if quote_type_norm in {"delayed", "eod"}:
            status = escalate_status(status, ProbeStatus.DEGRADED)
            issues.append(f"silent degradation: quote_type={quote.quote_type} during {time_slot}")

        if quote.fallback_reason and quote.fallback_reason.strip():
            status = escalate_status(status, ProbeStatus.DEGRADED)
            issues.append(f"fallback active: {quote.fallback_reason.strip()}")

        max_delay_minutes = thresholds.quote_stale_seconds / 60.0
        if quote.delay_minutes is not None and quote.delay_minutes > max_delay_minutes:
            status = escalate_status(status, ProbeStatus.DEGRADED)
            issues.append(f"quote delayed by {quote.delay_minutes:.1f}m")

        as_of_dt = _parse_iso_timestamp(quote.as_of, _MARKET_TZ[market])
        if as_of_dt is not None:
            age_seconds = (utc_now - as_of_dt).total_seconds()
            if age_seconds > thresholds.quote_stale_seconds:
                status = escalate_status(status, ProbeStatus.DEGRADED)
                issues.append(
                    f"stale quote: as_of is {int(age_seconds)}s old > {thresholds.quote_stale_seconds}s"
                )

        is_pre_open = time_slot.endswith(("_call_auction", "_pre_open", "_pre_market"))
        if not is_pre_open and (quote.open is None or quote.open <= 0):
            status = escalate_status(status, ProbeStatus.FAILED)
            issues.append(f"missing or non-positive open price during {time_slot}")

    price_diff_pct: float | None = None
    if quote.price is not None and quote.price > 0 and ref_price is not None and ref_price > 0:
        price_diff_pct = _pct_diff(quote.price, ref_price)
        abs_price_diff = abs(price_diff_pct)
        if abs_price_diff > thresholds.price_diff_pct_limit * 2:
            status = escalate_status(status, ProbeStatus.FAILED)
            issues.append(
                f"price diff vs {ref_source} {price_diff_pct:+.3f}% > {thresholds.price_diff_pct_limit * 2:.2f}%"
            )
        elif abs_price_diff > thresholds.price_diff_pct_limit:
            status = escalate_status(status, ProbeStatus.DEGRADED)
            issues.append(
                f"price diff vs {ref_source} {price_diff_pct:+.3f}% > {thresholds.price_diff_pct_limit:.2f}%"
            )

    open_diff_pct: float | None = None
    if quote.open is not None and quote.open > 0 and ref_open is not None and ref_open > 0:
        open_diff_pct = _pct_diff(quote.open, ref_open)
        abs_open_diff = abs(open_diff_pct)
        if abs_open_diff > thresholds.open_diff_pct_limit * 2:
            status = escalate_status(status, ProbeStatus.FAILED)
            issues.append(
                f"open diff vs {ref_source} {open_diff_pct:+.3f}% > {thresholds.open_diff_pct_limit * 2:.2f}%"
            )
        elif abs_open_diff > thresholds.open_diff_pct_limit:
            status = escalate_status(status, ProbeStatus.DEGRADED)
            issues.append(
                f"open diff vs {ref_source} {open_diff_pct:+.3f}% > {thresholds.open_diff_pct_limit:.2f}%"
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
            issues=[f"missing call auction row for {trade_date}"],
        )

    status = ProbeStatus.OK
    issues: list[str] = []
    indicative = row.indicative_price

    if indicative is None or indicative <= 0:
        status = escalate_status(status, ProbeStatus.FAILED)
        issues.append("missing or non-positive indicative_price")

    diff_vs_open_pct: float | None = None
    if indicative is not None and indicative > 0 and official_open is not None and official_open > 0:
        diff_vs_open_pct = _pct_diff(indicative, official_open)
        abs_open_diff = abs(diff_vs_open_pct)
        if abs_open_diff > thresholds.call_auction_diff_pct_limit * 2:
            status = escalate_status(status, ProbeStatus.FAILED)
            issues.append(
                f"indicative vs official open diff {diff_vs_open_pct:+.3f}% > "
                f"{thresholds.call_auction_diff_pct_limit * 2:.2f}%"
            )
        elif abs_open_diff > thresholds.call_auction_diff_pct_limit:
            status = escalate_status(status, ProbeStatus.DEGRADED)
            issues.append(
                f"indicative vs official open diff {diff_vs_open_pct:+.3f}% > "
                f"{thresholds.call_auction_diff_pct_limit:.2f}%"
            )

    diff_vs_ref_pct: float | None = None
    if indicative is not None and indicative > 0 and ref_open is not None and ref_open > 0:
        diff_vs_ref_pct = _pct_diff(indicative, ref_open)
        abs_ref_diff = abs(diff_vs_ref_pct)
        if abs_ref_diff > thresholds.call_auction_diff_pct_limit * 2:
            status = escalate_status(status, ProbeStatus.FAILED)
            issues.append(
                f"indicative vs ref open diff {diff_vs_ref_pct:+.3f}% > "
                f"{thresholds.call_auction_diff_pct_limit * 2:.2f}%"
            )
        elif abs_ref_diff > thresholds.call_auction_diff_pct_limit:
            status = escalate_status(status, ProbeStatus.DEGRADED)
            issues.append(
                f"indicative vs ref open diff {diff_vs_ref_pct:+.3f}% > "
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
