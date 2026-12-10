from __future__ import annotations

import asyncio
import time
import uuid
from datetime import timezone
from zoneinfo import ZoneInfo

import httpx

from artifin_monitor.evaluators.quote import (
    determine_time_slot,
    escalate_status,
    evaluate_call_auction,
    evaluate_quote_sample,
)
from artifin_monitor.models import (
    AssetClass,
    CallAuctionCheckItem,
    CallAuctionRowRaw,
    Market,
    ProbeRunRecord,
    ProbeStatus,
    ProbeType,
    QuoteCheckItem,
    QuoteSnapshotRaw,
    SymbolConfig,
)
from artifin_monitor.probes.base import ProbeContext, register_probe


async def _ensure_ref_quotes(ctx: ProbeContext, markets: list[Market]) -> None:
    missing_code_map: dict[str, tuple[str, Market]] = {}
    for market in markets:
        market_cfg = ctx.config.markets.get(market)
        if market_cfg is None:
            continue
        for sym in market_cfg.symbols:
            if sym.tencent_code and sym.symbol not in ctx.ref_quotes_cache:
                missing_code_map[sym.tencent_code] = (sym.symbol, market)
    if not missing_code_map:
        return
    try:
        fetched = await ctx.ref_client.fetch_quotes(missing_code_map)
        ctx.ref_quotes_cache.update(fetched)
    except httpx.HTTPError:
        return


def _p95(values: list[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = max(0, min(len(ordered) - 1, int(round(0.95 * (len(ordered) - 1)))))
    return round(ordered[idx], 2)


@register_probe
class QuoteProbe:
    probe_type = ProbeType.QUOTE

    async def run(
        self,
        ctx: ProbeContext,
        market: Market | None = None,
    ) -> list[ProbeRunRecord]:
        selected = [market] if market else list(ctx.config.markets.keys())
        await _ensure_ref_quotes(ctx, selected)
        records: list[ProbeRunRecord] = []
        checked_at = ctx.now_utc.astimezone(timezone.utc).isoformat()

        for mkt in selected:
            market_cfg = ctx.config.markets.get(mkt)
            if market_cfg is None:
                continue

            slot_id, is_active = determine_time_slot(market_cfg, ctx.now_utc)
            start = time.perf_counter()

            async def _fetch_one(sym: SymbolConfig) -> QuoteCheckItem:
                result = await ctx.artifin_client.get_quote(
                    sym.symbol,
                    market=mkt.value,
                    realtime=True,
                )
                if mkt == Market.CN and not result.ok and result.status_code in {404, 405}:
                    result = await ctx.artifin_client.get_realtime_cn_quote(sym.symbol)
                return evaluate_quote_sample(
                    sym,
                    mkt,
                    result,
                    ctx.ref_quotes_cache.get(sym.symbol),
                    ctx.config.thresholds,
                    time_slot=slot_id,
                    is_active_session=is_active,
                    now_utc=ctx.now_utc,
                )

            items = list(await asyncio.gather(*(_fetch_one(sym) for sym in market_cfg.symbols)))
            elapsed_ms = round((time.perf_counter() - start) * 1000.0, 2)

            overall = ProbeStatus.OK
            issues: list[str] = []
            latencies: list[float] = []
            for item in items:
                overall = escalate_status(overall, item.status)
                if item.latency_ms is not None:
                    latencies.append(item.latency_ms)
                for issue in item.issues:
                    issues.append(f"{item.symbol}: {issue}")

            ok_count = sum(1 for item in items if item.status == ProbeStatus.OK)
            summary = (
                f"{mkt.value} quote probe ({slot_id}): {ok_count}/{len(items)} OK, "
                f"p95={_p95(latencies):.0f}ms"
            )
            records.append(
                ProbeRunRecord(
                    run_id=uuid.uuid4().hex[:12],
                    probe_type=self.probe_type,
                    market=mkt,
                    status=overall,
                    latency_ms=_p95(latencies) if latencies else elapsed_ms,
                    summary=summary,
                    issues=issues,
                    is_demo=False,
                    checked_at=checked_at,
                    payload={
                        "slot_id": slot_id,
                        "is_active_session": is_active,
                        "items": [item.model_dump() for item in items],
                    },
                )
            )
        return records


@register_probe
class CallAuctionProbe:
    probe_type = ProbeType.CALL_AUCTION

    async def run(
        self,
        ctx: ProbeContext,
        market: Market | None = None,
    ) -> list[ProbeRunRecord]:
        selected = [market] if market else list(ctx.config.markets.keys())
        enabled_markets = [
            mkt
            for mkt in selected
            if (cfg := ctx.config.markets.get(mkt)) is not None and cfg.call_auction_enabled
        ]
        if not enabled_markets:
            return []

        await _ensure_ref_quotes(ctx, enabled_markets)
        checked_at = ctx.now_utc.astimezone(timezone.utc).isoformat()
        records: list[ProbeRunRecord] = []

        for mkt in enabled_markets:
            market_cfg = ctx.config.markets[mkt]
            local_today = ctx.now_utc.astimezone(ZoneInfo(market_cfg.timezone)).strftime("%Y-%m-%d")
            start = time.perf_counter()
            rows_res = await ctx.artifin_client.get_call_auction_rows(
                start_date=local_today,
                end_date=local_today,
                limit=500,
            )

            equity_symbols = [
                sym
                for sym in market_cfg.symbols
                if sym.asset_class in {AssetClass.EQUITY_PROFITABLE, AssetClass.EQUITY_LOSS_POSSIBLE}
            ]

            quote_results = await asyncio.gather(
                *(
                    ctx.artifin_client.get_quote(sym.symbol, market=mkt.value, realtime=True)
                    for sym in equity_symbols
                )
            )
            official_opens: dict[str, float | None] = {}
            for sym, q_res in zip(equity_symbols, quote_results, strict=True):
                data: QuoteSnapshotRaw | None = q_res.data
                official_opens[sym.symbol] = data.open if (q_res.ok and data is not None) else None

            rows_by_symbol: dict[str, CallAuctionRowRaw] = {}
            if rows_res.ok and rows_res.data:
                for row in rows_res.data:
                    existing = rows_by_symbol.get(row.symbol)
                    if existing is None or (row.observed_at or row.source_event_time or "") >= (
                        existing.observed_at or existing.source_event_time or ""
                    ):
                        rows_by_symbol[row.symbol] = row

            items: list[CallAuctionCheckItem] = []
            for sym in equity_symbols:
                ref_quote = ctx.ref_quotes_cache.get(sym.symbol)
                item = evaluate_call_auction(
                    sym,
                    local_today,
                    rows_by_symbol.get(sym.symbol),
                    official_opens.get(sym.symbol),
                    ref_quote.open if ref_quote else None,
                    ctx.config.thresholds,
                )
                items.append(item)

            elapsed_ms = round((time.perf_counter() - start) * 1000.0, 2)
            overall = ProbeStatus.OK
            issues: list[str] = []
            if not rows_res.ok:
                overall = ProbeStatus.FAILED
                issues.append(
                    f"call_auction fetch failed: {rows_res.error_code} ({rows_res.error_message})"
                )
            for item in items:
                overall = escalate_status(overall, item.status)
                for issue in item.issues:
                    issues.append(f"{item.symbol}: {issue}")

            ok_count = sum(1 for item in items if item.status == ProbeStatus.OK)
            records.append(
                ProbeRunRecord(
                    run_id=uuid.uuid4().hex[:12],
                    probe_type=self.probe_type,
                    market=mkt,
                    status=overall,
                    latency_ms=rows_res.latency_ms or elapsed_ms,
                    summary=f"{mkt.value} call auction ({local_today}): {ok_count}/{len(items)} OK",
                    issues=issues,
                    is_demo=False,
                    checked_at=checked_at,
                    payload={
                        "trade_date": local_today,
                        "items": [item.model_dump() for item in items],
                    },
                )
            )
        return records
