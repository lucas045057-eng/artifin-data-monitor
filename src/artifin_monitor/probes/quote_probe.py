from __future__ import annotations

import asyncio
import time
import uuid
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import httpx

from artifin_monitor.clients.reference import CompositeRefClient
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
    MarketConfig,
    ProbeRunRecord,
    ProbeStatus,
    ProbeType,
    QuoteCheckItem,
    QuoteSnapshotRaw,
    SymbolConfig,
)
from artifin_monitor.probes.base import ProbeContext, register_probe


async def _ensure_ref_quotes(ctx: ProbeContext, markets: list[Market]) -> bool:
    missing_code_map: dict[str, tuple[str, Market]] = {}
    secid_overrides: dict[str, str] = {}
    expected_ref = False
    for market in markets:
        market_cfg = ctx.config.markets.get(market)
        if market_cfg is None:
            continue
        for sym in market_cfg.symbols:
            if sym.tencent_code or sym.eastmoney_secid:
                expected_ref = True
                if sym.symbol not in ctx.ref_quotes_cache:
                    code_key = sym.tencent_code or sym.symbol
                    missing_code_map[code_key] = (sym.symbol, market)
                    if sym.eastmoney_secid:
                        secid_overrides[sym.symbol] = sym.eastmoney_secid
    if not missing_code_map:
        return not expected_ref or any(
            sym.symbol in ctx.ref_quotes_cache
            for m in markets
            if (cfg := ctx.config.markets.get(m)) is not None
            for sym in cfg.symbols
            if sym.tencent_code or sym.eastmoney_secid
        )
    try:
        if isinstance(ctx.ref_client, CompositeRefClient):
            fetched = await ctx.ref_client.fetch_quotes(
                missing_code_map,
                secid_overrides=secid_overrides,
            )
        else:
            fetched = await ctx.ref_client.fetch_quotes(missing_code_map)
        ctx.ref_quotes_cache.update(fetched)
        return bool(ctx.ref_quotes_cache)
    except httpx.HTTPError:
        return False


async def _get_open_dates_for_today(
    ctx: ProbeContext,
    market: Market,
    market_cfg: MarketConfig,
) -> set[str] | None:
    if market in ctx.trade_calendar_cache:
        return ctx.trade_calendar_cache[market]
    local_today = ctx.now_utc.astimezone(ZoneInfo(market_cfg.timezone)).strftime("%Y-%m-%d")
    cal_res = await ctx.artifin_client.get_trade_calendar(market.value, local_today, local_today)
    if cal_res.ok and cal_res.data is not None:
        dates = set(cal_res.data)
        ctx.trade_calendar_cache[market] = dates
        return dates
    return None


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
        ref_ok = await _ensure_ref_quotes(ctx, selected)
        records: list[ProbeRunRecord] = []
        checked_at = ctx.now_utc.astimezone(timezone.utc).isoformat()

        for mkt in selected:
            market_cfg = ctx.config.markets.get(mkt)
            if market_cfg is None:
                continue

            open_dates = await _get_open_dates_for_today(ctx, mkt, market_cfg)
            slot_id, is_active = determine_time_slot(
                market_cfg,
                ctx.now_utc,
                open_trade_dates=open_dates,
            )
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
            slot_label = next(
                (slot.label for slot in market_cfg.time_slots if slot.id == slot_id),
                "非交易时段" if slot_id == "off_hours" else slot_id,
            )
            market_name = market_cfg.name or mkt.value
            ref_suffix = (
                "（外部基准源暂不可达，已降级单源基础校验）"
                if any(s.tencent_code for s in market_cfg.symbols)
                and not ref_ok
                and not any(s.symbol in ctx.ref_quotes_cache for s in market_cfg.symbols)
                else ""
            )
            summary = (
                f"{market_name}实时行情探测（{slot_label}）：{ok_count}/{len(items)} 正常，"
                f"P95 延迟 {_p95(latencies):.0f}ms{ref_suffix}"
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
            local_now = ctx.now_utc.astimezone(ZoneInfo(market_cfg.timezone))
            local_today = local_now.strftime("%Y-%m-%d")
            open_dates = await _get_open_dates_for_today(ctx, mkt, market_cfg)
            if (open_dates is not None and local_today not in open_dates) or (
                open_dates is None and local_now.weekday() >= 5
            ):
                records.append(
                    ProbeRunRecord(
                        run_id=uuid.uuid4().hex[:12],
                        probe_type=self.probe_type,
                        market=mkt,
                        status=ProbeStatus.OK,
                        latency_ms=0.0,
                        summary=f"{market_cfg.name or mkt.value}集合竞价（{local_today}）：休市未开盘",
                        issues=[],
                        is_demo=False,
                        checked_at=checked_at,
                        payload={"trade_date": local_today, "items": []},
                    )
                )
                continue

            if (local_now.hour * 60 + local_now.minute) < (9 * 60 + 20):
                records.append(
                    ProbeRunRecord(
                        run_id=uuid.uuid4().hex[:12],
                        probe_type=self.probe_type,
                        market=mkt,
                        status=ProbeStatus.OK,
                        latency_ms=0.0,
                        summary=f"{market_cfg.name or mkt.value}集合竞价（{local_today}）：尚未进入 09:20 集合竞价校验窗口",
                        issues=[],
                        is_demo=False,
                        checked_at=checked_at,
                        payload={"trade_date": local_today, "items": []},
                    )
                )
                continue

            start = time.perf_counter()
            equity_symbols = [
                sym
                for sym in market_cfg.symbols
                if sym.asset_class in {AssetClass.EQUITY_PROFITABLE, AssetClass.EQUITY_LOSS_POSSIBLE}
            ]

            per_sym_results = await asyncio.gather(
                *(
                    ctx.artifin_client.get_call_auction_rows(
                        symbol=sym.symbol,
                        start_date=local_today,
                        end_date=local_today,
                        limit=20,
                        include_total=False,
                    )
                    for sym in equity_symbols
                )
            )
            all_rows: list[CallAuctionRowRaw] = []
            any_sym_ok = False
            all_422 = bool(per_sym_results) and all(
                not res.ok and res.status_code == 422 for res in per_sym_results
            )
            for res in per_sym_results:
                if res.ok:
                    any_sym_ok = True
                    if res.data:
                        all_rows.extend(res.data)

            bulk_res = None
            if all_422 or not any_sym_ok:
                bulk_res = await ctx.artifin_client.get_call_auction_rows(
                    limit=1000,
                    include_total=False,
                )
                if bulk_res.ok and bulk_res.data:
                    all_rows.extend(bulk_res.data)

            rows_ok = any_sym_ok or bool(bulk_res and bulk_res.ok)
            first_err_res = bulk_res if bulk_res is not None and not bulk_res.ok else next(
                (res for res in per_sym_results if not res.ok),
                per_sym_results[0] if per_sym_results else None,
            )

            rows_by_symbol: dict[str, CallAuctionRowRaw] = {}
            if all_rows:
                for row in all_rows:
                    if row.trade_date[:10] != local_today:
                        continue
                    existing = rows_by_symbol.get(row.symbol)
                    if existing is None:
                        rows_by_symbol[row.symbol] = row
                        continue
                    cur_is_open = (existing.auction_session or "").lower() == "opening"
                    new_is_open = (row.auction_session or "").lower() == "opening"
                    if new_is_open and not cur_is_open:
                        rows_by_symbol[row.symbol] = row
                    elif new_is_open == cur_is_open and (
                        row.source_event_time or "",
                        row.observed_at or "",
                    ) >= (
                        existing.source_event_time or "",
                        existing.observed_at or "",
                    ):
                        rows_by_symbol[row.symbol] = row

            matched_configured = [sym for sym in equity_symbols if sym.symbol in rows_by_symbol]
            if matched_configured:
                target_symbols = equity_symbols
            elif rows_ok and rows_by_symbol:
                target_symbols = []
                for sym_code in list(rows_by_symbol.keys())[:3]:
                    row = rows_by_symbol[sym_code]
                    prefix = "sh" if sym_code.endswith(".SH") else ("sz" if sym_code.endswith(".SZ") else None)
                    t_code = f"{prefix}{sym_code.split('.')[0]}" if prefix else None
                    target_symbols.append(
                        SymbolConfig(
                            symbol=sym_code,
                            name=row.name or sym_code,
                            asset_class=AssetClass.EQUITY_PROFITABLE,
                            tencent_code=t_code,
                            eastmoney_secid=(
                                f"{'1' if sym_code.endswith('.SH') else '0'}.{sym_code.split('.')[0]}"
                                if prefix
                                else None
                            ),
                        )
                    )
                missing_ref_map: dict[str, tuple[str, Market]] = {}
                missing_secids: dict[str, str] = {}
                for s in target_symbols:
                    if s.tencent_code and s.symbol not in ctx.ref_quotes_cache:
                        missing_ref_map[s.tencent_code] = (s.symbol, mkt)
                        if s.eastmoney_secid:
                            missing_secids[s.symbol] = s.eastmoney_secid
                if missing_ref_map:
                    try:
                        if isinstance(ctx.ref_client, CompositeRefClient):
                            ctx.ref_quotes_cache.update(
                                await ctx.ref_client.fetch_quotes(
                                    missing_ref_map,
                                    secid_overrides=missing_secids,
                                )
                            )
                        else:
                            ctx.ref_quotes_cache.update(await ctx.ref_client.fetch_quotes(missing_ref_map))
                    except httpx.HTTPError:
                        pass
            else:
                target_symbols = equity_symbols

            can_verify_open = (local_now.hour * 60 + local_now.minute) >= (9 * 60 + 25)
            quote_results = (
                await asyncio.gather(
                    *(
                        ctx.artifin_client.get_quote(sym.symbol, market=mkt.value, realtime=True)
                        for sym in target_symbols
                    )
                )
                if can_verify_open
                else []
            )
            official_opens: dict[str, float | None] = {}
            for sym, q_res in zip(target_symbols, quote_results):
                data: QuoteSnapshotRaw | None = q_res.data
                is_today_quote = (
                    data is not None
                    and (not data.trade_date or data.trade_date[:10] == local_today)
                )
                official_opens[sym.symbol] = (
                    data.open if (q_res.ok and is_today_quote and data is not None) else None
                )

            items: list[CallAuctionCheckItem] = []
            for sym in target_symbols:
                ref_quote = ctx.ref_quotes_cache.get(sym.symbol)
                item = evaluate_call_auction(
                    sym,
                    local_today,
                    rows_by_symbol.get(sym.symbol),
                    official_opens.get(sym.symbol),
                    ref_quote.open if (can_verify_open and ref_quote) else None,
                    ctx.config.thresholds,
                )
                items.append(item)

            elapsed_ms = round((time.perf_counter() - start) * 1000.0, 2)
            overall = ProbeStatus.OK
            issues: list[str] = []
            if not rows_ok and first_err_res is not None:
                overall = ProbeStatus.FAILED
                issues.append(
                    f"集合竞价接口请求失败：{first_err_res.error_code}（{first_err_res.error_message}）"
                )
            for item in items:
                overall = escalate_status(overall, item.status)
                for issue in item.issues:
                    issues.append(f"{item.symbol}: {issue}")

            ok_count = sum(1 for item in items if item.status == ProbeStatus.OK)
            latencies_ca = [res.latency_ms for res in per_sym_results if res.ok and res.latency_ms]
            ca_latency = (
                _p95(latencies_ca)
                if latencies_ca
                else (bulk_res.latency_ms if bulk_res and bulk_res.latency_ms else elapsed_ms)
            )
            records.append(
                ProbeRunRecord(
                    run_id=uuid.uuid4().hex[:12],
                    probe_type=self.probe_type,
                    market=mkt,
                    status=overall,
                    latency_ms=ca_latency,
                    summary=f"{market_cfg.name or mkt.value}集合竞价（{local_today}）：{ok_count}/{len(items)} 正常",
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
