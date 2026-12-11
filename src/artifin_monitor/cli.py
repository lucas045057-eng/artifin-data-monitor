from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import datetime, timedelta, timezone
from typing import Any, Sequence

import uvicorn

from artifin_monitor.api import create_app
from artifin_monitor.clients.artifin import ArtifinClient
from artifin_monitor.clients.reference import (
    CompositeRefClient,
    EastmoneyRefClient,
    SinaRefClient,
    TencentRefClient,
)
from artifin_monitor.config import AppSettings, load_monitor_config
from artifin_monitor.models import DashboardSnapshot, Market, ProbeStatus, ProbeType
from artifin_monitor.service import MonitorService


def _parse_market_arg(raw: str) -> Market | None:
    cleaned = raw.strip().upper()
    if cleaned in {"", "ALL"}:
        return None
    return Market(cleaned)


def _parse_probe_arg(raw: str) -> ProbeType | None:
    cleaned = raw.strip().lower()
    if cleaned in {"", "all"}:
        return None
    return ProbeType(cleaned)


def _format_snapshot_report(snapshot: DashboardSnapshot) -> str:
    lines: list[str] = [
        f"Artifin Data Monitor | mode={snapshot.mode.upper()} | overall={snapshot.overall_status.value.upper()}",
        f"Reason : {snapshot.mode_reason}",
        (
            f"Healthz: {'OK' if snapshot.healthz_ok else 'FAIL'} "
            f"({snapshot.healthz_latency_ms:.1f}ms)"
            if snapshot.healthz_latency_ms is not None
            else f"Healthz: {'OK' if snapshot.healthz_ok else 'FAIL'}"
        ),
        (
            f"Summary: avail={snapshot.summary.availability_pct:.1f}% | "
            f"p95={snapshot.summary.p95_latency_ms:.1f}ms | "
            f"degraded={snapshot.summary.degraded_checks} | "
            f"failed={snapshot.summary.failed_checks} | "
            f"daily={snapshot.summary.daily_completeness_pct:.1f}% | "
            f"pe={snapshot.summary.pe_completeness_pct:.1f}% | "
            f"active_alerts={snapshot.summary.active_alerts}"
        ),
    ]

    if snapshot.quote_checks:
        lines.append("")
        lines.append("Quote Checks (Artifin vs Benchmark):")
        for item in snapshot.quote_checks:
            price_s = f"{item.price:.3f}" if item.price is not None else "N/A"
            ref_s = f"{item.ref_price:.3f}" if item.ref_price is not None else "N/A"
            diff_s = f"{item.price_diff_pct:.3f}%" if item.price_diff_pct is not None else "N/A"
            issue_s = f" | {'; '.join(item.issues)}" if item.issues else ""
            lines.append(
                f"  [{item.status.value.upper():8}] {item.market.value} {item.symbol:10} "
                f"price={price_s:>9} ref({item.ref_source or 'none'})={ref_s:>9} "
                f"diff={diff_s:>7} slot={item.time_slot}{issue_s}"
            )

    if snapshot.call_auction_checks:
        lines.append("")
        lines.append("CN Call Auction Checks:")
        for ca in snapshot.call_auction_checks:
            ind_s = f"{ca.indicative_price:.3f}" if ca.indicative_price is not None else "N/A"
            open_s = f"{ca.official_open:.3f}" if ca.official_open is not None else "N/A"
            lines.append(
                f"  [{ca.status.value.upper():8}] {ca.symbol:10} indicative={ind_s} open={open_s} "
                f"diff={ca.diff_vs_open_pct if ca.diff_vs_open_pct is not None else 'N/A'}%"
            )

    if snapshot.daily_completeness:
        lines.append("")
        lines.append("Daily K-Line Completeness:")
        for dc in snapshot.daily_completeness:
            issue_s = f" | {'; '.join(dc.issues)}" if dc.issues else ""
            lines.append(
                f"  [{dc.status.value.upper():8}] {dc.market.value} {dc.symbol:10} "
                f"days={dc.present_days}/{dc.expected_days} "
                f"close={dc.close_complete_pct:.1f}% pe={dc.pe_complete_pct:.1f}%{issue_s}"
            )

    return "\n".join(lines)


async def _cmd_check(args: argparse.Namespace) -> int:
    settings = AppSettings()
    market = _parse_market_arg(args.market)
    probe = _parse_probe_arg(args.probe)
    service = MonitorService(settings)
    try:
        await service.run_probes(probe_type=probe or "all", market=market)
        snapshot = service.get_dashboard_snapshot(market_filter=market)
    finally:
        await service.aclose()

    if args.json:
        print(json.dumps(snapshot.model_dump(), ensure_ascii=False, indent=2))
    else:
        print(_format_snapshot_report(snapshot))

    if args.strict and snapshot.overall_status != ProbeStatus.OK:
        return 1
    return 0


async def _cmd_probe_live(_args: argparse.Namespace) -> int:
    settings = AppSettings()
    config = load_monitor_config(settings.monitor_config_path)
    today = datetime.now(timezone.utc).date()
    end_date = today.strftime("%Y-%m-%d")
    start_date = (today - timedelta(days=14)).strftime("%Y-%m-%d")

    print(
        f"Probing live endpoints at {settings.arti_data_base_url} "
        f"(api_key={'SET' if settings.has_api_key else 'UNSET'})"
    )

    async with ArtifinClient(
        base_url=settings.arti_data_base_url,
        api_key=settings.arti_data_api_key,
        timeout=config.thresholds.quote_timeout_seconds,
    ) as client:
        checks: list[tuple[str, Any]] = [
            ("GET /healthz", await client.healthz()),
            ("GET /internal/market/quote/600519.SH", await client.get_quote("600519.SH", market="CN")),
            ("GET /internal/market/realtime/cn/quote/600519.SH", await client.get_realtime_cn_quote("600519.SH")),
            ("GET /v1/datasets/cn_stock_call_auction/rows", await client.get_call_auction_rows(limit=10, include_total=False)),
            ("GET /internal/market/daily-bars/600519.SH", await client.get_daily_bars("600519.SH", start_date, end_date)),
            ("GET /internal/market/trade-calendar", await client.get_trade_calendar("CN", start_date, end_date)),
            ("GET /data-status", await client.get_data_status()),
            ("GET /internal/market/data-quality", await client.get_data_quality(limit=10)),
        ]

    for label, res in checks:
        detail = ""
        if res.ok:
            if isinstance(res.data, list):
                detail = f"rows={len(res.data)}"
            elif hasattr(res.data, "model_dump"):
                dumped = res.data.model_dump(exclude_none=True)
                detail = f"fields={list(dumped.keys())[:8]}"
            elif isinstance(res.data, dict):
                detail = f"keys={list(res.data.keys())[:8]}"
        else:
            detail = f"{res.error_code}: {res.error_message}"
        print(
            f"  [{'OK  ' if res.ok else 'FAIL'}] {label:48} "
            f"http={str(res.status_code):>4} latency={res.latency_ms:>7.1f}ms | {detail}"
        )

    import time as _time

    timeout = config.thresholds.quote_timeout_seconds
    async with (
        TencentRefClient(timeout=min(timeout, 5.0)) as tc_client,
        EastmoneyRefClient(timeout=min(timeout, 3.0)) as em_client,
        SinaRefClient(timeout=min(timeout, 4.0)) as sn_client,
    ):
        t0 = _time.perf_counter()
        try:
            tc_quotes = await tc_client.fetch_for_markets(config.markets)
            tc_ms = (_time.perf_counter() - t0) * 1000.0
            print(f"\nTencent Finance Benchmark: {len(tc_quotes)} symbols fetched ({tc_ms:.1f}ms)")
            for sym, q in tc_quotes.items():
                print(
                    f"  [OK  ] {q.market.value} {sym:10} price={q.price} open={q.open} as_of={q.as_of}"
                )
        except Exception as exc:
            print(f"\nTencent Finance Benchmark: FAIL ({exc})")

        t1 = _time.perf_counter()
        try:
            em_quotes = await em_client.fetch_for_markets(config.markets)
            em_ms = (_time.perf_counter() - t1) * 1000.0
            print(f"\nEastmoney Push2 Benchmark: {len(em_quotes)} symbols fetched ({em_ms:.1f}ms)")
            for sym, q in em_quotes.items():
                print(
                    f"  [OK  ] {q.market.value} {sym:10} price={q.price} open={q.open} as_of={q.as_of}"
                )
        except Exception as exc:
            print(f"\nEastmoney Push2 Benchmark: FAIL ({exc})")

        t2 = _time.perf_counter()
        try:
            sn_quotes = await sn_client.fetch_for_markets(config.markets)
            sn_ms = (_time.perf_counter() - t2) * 1000.0
            print(f"\nSina Finance Benchmark: {len(sn_quotes)} symbols fetched ({sn_ms:.1f}ms)")
            for sym, q in sn_quotes.items():
                print(
                    f"  [OK  ] {q.market.value} {sym:10} price={q.price} open={q.open} as_of={q.as_of}"
                )
        except Exception as exc:
            print(f"\nSina Finance Benchmark: FAIL ({exc})")

    async with CompositeRefClient(timeout=min(timeout, 6.0)) as comp_client:
        try:
            merged_quotes = await comp_client.fetch_for_markets(config.markets)
            print(f"\nComposite Consensus Benchmark: {len(merged_quotes)} symbols merged")
            for sym, q in merged_quotes.items():
                print(
                    f"  [SYNC] {q.market.value} {sym:10} source={q.source:18} price={q.price} peers={len(q.peers)} as_of={q.as_of}"
                )
        except Exception as exc:
            print(f"\nComposite Consensus Benchmark: FAIL ({exc})")
    return 0


async def _cmd_test_feishu(args: argparse.Namespace) -> int:
    settings = AppSettings()
    service = MonitorService(settings)
    try:
        await service.ensure_initial_data()
        result = await service.send_test_feishu(dry_run=args.dry_run)
    finally:
        await service.aclose()

    if args.dry_run or result.dry_run:
        print(json.dumps(result.model_dump(), ensure_ascii=False, indent=2))
        return 0

    if result.sent:
        print(f"Feishu test card delivered successfully (HTTP {result.status_code}).")
        return 0
    print(f"Feishu test card failed: {result.error}", file=sys.stderr)
    return 1


def _cmd_serve(args: argparse.Namespace) -> int:
    settings = AppSettings()
    if args.host:
        settings.host = args.host
    if args.port:
        settings.port = args.port
    if args.no_scheduler:
        settings.enable_scheduler = False

    app = create_app(settings)
    uvicorn.run(app, host=settings.host, port=settings.port)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="artifin-monitor",
        description="Data status dashboard, market probes, and Feishu alerting for data.artifin.ai",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    serve_p = sub.add_parser("serve", help="Start FastAPI H5 dashboard and background scheduler")
    serve_p.add_argument("--host", default=None)
    serve_p.add_argument("--port", type=int, default=None)
    serve_p.add_argument("--no-scheduler", action="store_true")

    check_p = sub.add_parser("check", help="Run probes once and print structured report")
    check_p.add_argument("--market", default="ALL", choices=["ALL", "CN", "HK", "US", "all", "cn", "hk", "us"])
    check_p.add_argument(
        "--probe",
        default="all",
        choices=["all", *(p.value for p in ProbeType)],
    )
    check_p.add_argument("--json", action="store_true", help="Output DashboardSnapshot JSON")
    check_p.add_argument(
        "--strict",
        action="store_true",
        help="Exit non-zero if overall status is degraded or failed",
    )

    sub.add_parser("probe-live", help="Diagnose live data.artifin.ai endpoints and dual external benchmarks")

    feishu_p = sub.add_parser("test-feishu", help="Send or preview a Feishu interactive alert card")
    feishu_p.add_argument("--dry-run", action="store_true", help="Print card payload without sending")

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "serve":
        return _cmd_serve(args)
    if args.command == "check":
        return asyncio.run(_cmd_check(args))
    if args.command == "probe-live":
        return asyncio.run(_cmd_probe_live(args))
    if args.command == "test-feishu":
        return asyncio.run(_cmd_test_feishu(args))
    parser.error(f"Unknown command: {args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
