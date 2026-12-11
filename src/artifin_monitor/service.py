from __future__ import annotations

import asyncio
import os
import uuid
from datetime import datetime, timezone
from typing import Any, Literal
from zoneinfo import ZoneInfo

from artifin_monitor.alerts.feishu import (
    FeishuNotifier,
    FeishuSendResult,
    build_feishu_card,
    format_action_label,
    format_market_label,
    format_probe_label,
    format_status_label,
)
from artifin_monitor.alerts.state_machine import AlertState, AlertStateMachine
from artifin_monitor.clients.artifin import ArtifinClient
from artifin_monitor.clients.reference import CompositeRefClient, ReferenceQuoteClient
from artifin_monitor.config import AppSettings, load_monitor_config
from artifin_monitor.demo_data import build_demo_hybrid_bundle
from artifin_monitor.evaluators.quote import escalate_status
from artifin_monitor.models import (
    AlertRecord,
    AlertSeverity,
    CallAuctionCheckItem,
    DailySymbolCompleteness,
    DailyTimelinessPoint,
    DashboardSnapshot,
    DashboardSummary,
    Market,
    MonitorConfig,
    PlatformDatasetStatus,
    ProbeRunRecord,
    ProbeStatus,
    ProbeType,
    QuoteCheckItem,
    TimeSlotSummary,
)
from artifin_monitor.probes import ProbeContext, get_probe
from artifin_monitor.storage.sqlite_store import MonitorStore

_ALL_PROBES: tuple[ProbeType, ...] = (
    ProbeType.PLATFORM_STATUS,
    ProbeType.QUOTE,
    ProbeType.CALL_AUCTION,
    ProbeType.DAILY_COMPLETENESS,
    ProbeType.DAILY_TIMELINESS,
)


def _p95(values: list[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = max(0, min(len(ordered) - 1, int(round(0.95 * (len(ordered) - 1)))))
    return round(ordered[idx], 2)


class MonitorService:
    """Orchestrates probes, SQLite persistence, alerting, and dashboard snapshots."""

    def __init__(
        self,
        settings: AppSettings,
        *,
        config: MonitorConfig | None = None,
        store: MonitorStore | None = None,
        artifin_client: ArtifinClient | None = None,
        ref_client: ReferenceQuoteClient | None = None,
        notifier: FeishuNotifier | None = None,
    ) -> None:
        self.settings = settings
        self.config = config or load_monitor_config(settings.monitor_config_path)

        self._owns_store = store is None
        self.store = store or MonitorStore(settings.sqlite_db_path)

        self._owns_artifin = artifin_client is None
        self.artifin_client = artifin_client or ArtifinClient(
            base_url=settings.arti_data_base_url,
            api_key=settings.arti_data_api_key,
            timeout=self.config.thresholds.quote_timeout_seconds,
        )

        self._owns_ref = ref_client is None
        self.ref_client: ReferenceQuoteClient = ref_client or CompositeRefClient(
            timeout=min(self.config.thresholds.quote_timeout_seconds, 6.0),
        )

        self.notifier = notifier or FeishuNotifier(
            webhook_url=settings.feishu_webhook_url,
            secret=settings.feishu_webhook_secret,
            timeout=self.config.thresholds.quote_timeout_seconds,
        )

        cooldown_overridden = (
            "alert_cooldown_minutes" in settings.model_fields_set
            or "ALERT_COOLDOWN_MINUTES" in os.environ
        )
        failures_overridden = (
            "consecutive_failures_to_alert" in settings.model_fields_set
            or "CONSECUTIVE_FAILURES_TO_ALERT" in os.environ
        )
        cooldown_minutes = (
            settings.alert_cooldown_minutes
            if cooldown_overridden
            else self.config.thresholds.alert_cooldown_minutes
        )
        consecutive_failures = (
            settings.consecutive_failures_to_alert
            if failures_overridden
            else self.config.thresholds.consecutive_failures_to_alert
        )
        self.state_machine = AlertStateMachine(
            cooldown_minutes=cooldown_minutes,
            consecutive_failures_to_alert=consecutive_failures,
        )
        self._run_lock = asyncio.Lock()

    async def aclose(self) -> None:
        if self._owns_artifin:
            await self.artifin_client.aclose()
        if self._owns_ref:
            await self.ref_client.aclose()
        if self._owns_store:
            self.store.close()

    async def ensure_initial_data(self, *, notify: bool = True) -> None:
        self.store.prune_old_runs(keep_days=60)
        if self.settings.has_api_key:
            self.store.clear_demo_state()
            if not self.store.has_any_runs(is_demo=False):
                await self.run_probes(notify=notify)
            return
        if not self.store.has_any_runs():
            await self.run_probes(notify=notify)

    async def run_probes(
        self,
        *,
        probe_type: ProbeType | Literal["all"] | None = None,
        market: Market | None = None,
        now_utc: datetime | None = None,
        notify: bool = True,
    ) -> list[ProbeRunRecord]:
        async with self._run_lock:
            utc_now = now_utc or datetime.now(timezone.utc)
            if utc_now.tzinfo is None:
                utc_now = utc_now.replace(tzinfo=timezone.utc)
            else:
                utc_now = utc_now.astimezone(timezone.utc)

            target_probes = (
                list(_ALL_PROBES)
                if (probe_type is None or probe_type == "all")
                else [probe_type]
            )

            if not self.settings.has_api_key:
                selected_markets = [market] if market is not None else None
                runs, demo_alerts = await build_demo_hybrid_bundle(
                    config=self.config,
                    artifin_client=self.artifin_client,
                    ref_client=self.ref_client,
                    dashboard_url=self.settings.dashboard_public_url,
                    now_utc=utc_now,
                    selected_markets=selected_markets,
                    probe_types=target_probes,
                )
                self.store.save_probe_runs(runs)
                for alert in demo_alerts:
                    self.store.save_alert_record(alert)
                    if alert.status == "firing" and self.store.get_alert_state(alert.alert_key) is None:
                        self.store.upsert_alert_state(
                            AlertState(
                                alert_key=alert.alert_key,
                                phase="firing",
                                severity=alert.severity,
                                consecutive_failures=1,
                                last_alerted_at=alert.created_at,
                                last_status=ProbeStatus.DEGRADED,
                                updated_at=alert.created_at,
                            ),
                            is_demo=True,
                        )
                return runs

            self.store.clear_demo_state()
            ctx = ProbeContext(
                artifin_client=self.artifin_client,
                ref_client=self.ref_client,
                config=self.config,
                has_api_key=True,
                now_utc=utc_now,
                store=self.store,
            )

            all_runs: list[ProbeRunRecord] = []
            for pt in target_probes:
                probe = get_probe(pt)
                run_records = await probe.run(ctx, market=market)
                all_runs.extend(run_records)

            self.store.save_probe_runs(all_runs)
            global_outage = any(
                run.probe_type == ProbeType.PLATFORM_STATUS
                and not bool(run.payload.get("healthz", {}).get("ok", True))
                for run in all_runs
            )
            for run in all_runs:
                if global_outage and run.probe_type != ProbeType.PLATFORM_STATUS:
                    continue
                await self._evaluate_and_dispatch_alert(run, utc_now, notify=notify)
            return all_runs

    async def _evaluate_and_dispatch_alert(
        self,
        run: ProbeRunRecord,
        now_utc: datetime,
        *,
        notify: bool = True,
    ) -> None:
        market_label = run.market.value if run.market else "ALL"
        alert_key = f"{run.probe_type.value}:{market_label}"
        current = self.store.get_alert_state(alert_key)
        decision = self.state_machine.evaluate(
            current,
            alert_key=alert_key,
            status=run.status,
            now_utc=now_utc,
        )
        if not decision.should_notify or decision.severity is None or decision.alert_status is None:
            self.store.upsert_alert_state(decision.next_state, is_demo=run.is_demo)
            return

        market_cn = format_market_label(run.market, short=True)
        probe_cn = format_probe_label(run.probe_type)
        status_cn = format_status_label(run.status)

        if decision.severity == AlertSeverity.RECOVERY:
            title = f"{market_cn}{probe_cn}已恢复正常"
        else:
            title = f"{market_cn}{probe_cn}{status_cn}"

        card = build_feishu_card(
            title=title,
            severity=decision.severity,
            summary=run.summary,
            issues=run.issues,
            metrics={
                "当前状态": status_cn,
                "探测耗时": f"{run.latency_ms:.0f}ms",
                "触发动作": format_action_label(decision.action),
            },
            dashboard_url=self.settings.dashboard_public_url,
            market=run.market,
            probe_type=run.probe_type,
            occurred_at=run.checked_at,
            is_demo=run.is_demo,
        )
        if notify:
            send_res = await self.notifier.send_card(card)
            feishu_sent = send_res.sent
            feishu_error = send_res.error
            if send_res.sent or not self.notifier.is_configured:
                self.store.upsert_alert_state(decision.next_state, is_demo=run.is_demo)
            else:
                retry_state = AlertState(
                    alert_key=alert_key,
                    phase=current.phase if current else "ok",
                    severity=current.severity if current else None,
                    consecutive_failures=decision.next_state.consecutive_failures,
                    last_alerted_at=current.last_alerted_at if current else None,
                    last_status=decision.next_state.last_status,
                    updated_at=decision.next_state.updated_at,
                )
                self.store.upsert_alert_state(retry_state, is_demo=run.is_demo)
        else:
            feishu_sent = False
            feishu_error = None
            self.store.upsert_alert_state(decision.next_state, is_demo=run.is_demo)

        self.store.save_alert_record(
            AlertRecord(
                id=uuid.uuid4().hex[:12],
                alert_key=alert_key,
                probe_type=run.probe_type,
                market=run.market,
                severity=decision.severity,
                status=decision.alert_status,
                title=title,
                summary=run.summary,
                issues=run.issues,
                feishu_sent=feishu_sent,
                feishu_error=feishu_error,
                card_payload=card,
                created_at=run.checked_at,
            )
        )

    def _build_quote_slots(
        self,
        selected_markets: list[Market],
        latest_runs: dict[tuple[ProbeType, Market | None], ProbeRunRecord],
    ) -> list[TimeSlotSummary]:
        summaries: list[TimeSlotSummary] = []
        demo_filter: bool | None = False if self.settings.has_api_key else None
        for mkt in selected_markets:
            market_cfg = self.config.markets.get(mkt)
            if market_cfg is None:
                continue

            tz = ZoneInfo(market_cfg.timezone)
            recent = self.store.list_recent_probe_runs(
                limit=80,
                probe_type=ProbeType.QUOTE,
                market=mkt,
                is_demo=demo_filter,
            )
            latest_date: str | None = None
            if recent:
                try:
                    latest_date = datetime.fromisoformat(
                        recent[0].checked_at.replace("Z", "+00:00")
                    ).astimezone(tz).strftime("%Y-%m-%d")
                except ValueError:
                    latest_date = recent[0].checked_at[:10]

            by_slot: dict[str, list[QuoteCheckItem]] = {}
            latest_items_by_slot: dict[str, list[QuoteCheckItem]] = {}
            latest_ts_by_slot: dict[str, str] = {}
            for run in recent:
                if latest_date is not None:
                    try:
                        run_date = datetime.fromisoformat(
                            run.checked_at.replace("Z", "+00:00")
                        ).astimezone(tz).strftime("%Y-%m-%d")
                    except ValueError:
                        run_date = run.checked_at[:10]
                    if run_date != latest_date:
                        continue

                slot_id = str(run.payload.get("slot_id") or "")
                raw_items = run.payload.get("items") or []
                parsed_items = [QuoteCheckItem.model_validate(item) for item in raw_items]
                if not parsed_items:
                    continue
                target_slot = slot_id or parsed_items[0].time_slot
                by_slot.setdefault(target_slot, []).extend(parsed_items)
                if target_slot not in latest_ts_by_slot:
                    latest_ts_by_slot[target_slot] = run.checked_at
                    latest_items_by_slot[target_slot] = parsed_items

            fallback_run = latest_runs.get((ProbeType.QUOTE, mkt))
            fallback_ts = fallback_run.checked_at if fallback_run else datetime.now(timezone.utc).isoformat()

            for slot_cfg in market_cfg.time_slots:
                slot_items = by_slot.get(slot_cfg.id) or []
                checked_ts = latest_ts_by_slot.get(slot_cfg.id, fallback_ts)
                if not slot_items:
                    summaries.append(
                        TimeSlotSummary(
                            slot_id=slot_cfg.id,
                            label=slot_cfg.label,
                            market=mkt,
                            window=slot_cfg.window,
                            status=ProbeStatus.OK,
                            availability_pct=100.0,
                            p95_latency_ms=0.0,
                            degraded_count=0,
                            sample_count=0,
                            last_checked_at=checked_ts,
                        )
                    )
                    continue

                avail = sum(1 for item in slot_items if item.status != ProbeStatus.FAILED)
                degraded = sum(1 for item in slot_items if item.status == ProbeStatus.DEGRADED)
                latencies = [item.latency_ms for item in slot_items if item.latency_ms is not None]

                latest_items = latest_items_by_slot.get(slot_cfg.id, slot_items)
                slot_status = ProbeStatus.OK
                for item in latest_items:
                    slot_status = escalate_status(slot_status, item.status)

                summaries.append(
                    TimeSlotSummary(
                        slot_id=slot_cfg.id,
                        label=slot_cfg.label,
                        market=mkt,
                        window=slot_cfg.window,
                        status=slot_status,
                        availability_pct=round(avail / len(slot_items) * 100.0, 1),
                        p95_latency_ms=_p95(latencies),
                        degraded_count=degraded,
                        sample_count=len(slot_items),
                        last_checked_at=checked_ts,
                    )
                )
        return summaries

    def get_dashboard_snapshot(self, market_filter: Market | None = None) -> DashboardSnapshot:
        now_iso = datetime.now(timezone.utc).isoformat()
        latest = self.store.get_latest_probe_runs(
            is_demo=False if self.settings.has_api_key else None
        )
        configured_markets = list(self.config.markets.keys())
        selected_markets = [market_filter] if market_filter is not None else configured_markets

        platform_run = latest.get((ProbeType.PLATFORM_STATUS, None))
        healthz_info: dict[str, Any] = (
            platform_run.payload.get("healthz", {}) if platform_run else {}
        )
        healthz_ok = bool(healthz_info.get("ok", False))
        healthz_latency = healthz_info.get("latency_ms")
        healthz_checked_at = healthz_info.get("checked_at") or (
            platform_run.checked_at if platform_run else None
        )
        platform_datasets = (
            [PlatformDatasetStatus.model_validate(d) for d in (platform_run.payload.get("datasets") or [])]
            if platform_run
            else []
        )

        quote_checks: list[QuoteCheckItem] = []
        call_auction_checks: list[CallAuctionCheckItem] = []
        daily_completeness: list[DailySymbolCompleteness] = []
        daily_timeliness: list[DailyTimelinessPoint] = []

        for mkt in selected_markets:
            q_run = latest.get((ProbeType.QUOTE, mkt))
            if q_run:
                quote_checks.extend(
                    QuoteCheckItem.model_validate(i) for i in (q_run.payload.get("items") or [])
                )

            ca_run = latest.get((ProbeType.CALL_AUCTION, mkt))
            if ca_run:
                call_auction_checks.extend(
                    CallAuctionCheckItem.model_validate(i) for i in (ca_run.payload.get("items") or [])
                )

            dc_run = latest.get((ProbeType.DAILY_COMPLETENESS, mkt))
            if dc_run:
                daily_completeness.extend(
                    DailySymbolCompleteness.model_validate(i) for i in (dc_run.payload.get("items") or [])
                )

            dt_run = latest.get((ProbeType.DAILY_TIMELINESS, mkt))
            if dt_run:
                daily_timeliness.extend(
                    DailyTimelinessPoint.model_validate(p) for p in (dt_run.payload.get("points") or [])
                )

        quote_slots = self._build_quote_slots(selected_markets, latest)
        alerts = self.store.list_alerts(limit=30, market=market_filter)
        recent_runs = self.store.list_recent_probe_runs(limit=30, market=market_filter)

        if quote_checks:
            avail_count = sum(1 for q in quote_checks if q.status != ProbeStatus.FAILED)
            availability_pct = round(avail_count / len(quote_checks) * 100.0, 1)
            quote_latencies = [q.latency_ms for q in quote_checks if q.latency_ms is not None]
            p95_latency = _p95(quote_latencies)
        else:
            availability_pct = 100.0 if healthz_ok else 0.0
            p95_latency = float(healthz_latency or 0.0)

        latest_timeliness_per_market: list[DailyTimelinessPoint] = []
        for mkt in selected_markets:
            mkt_pts = [p for p in daily_timeliness if p.market == mkt]
            if mkt_pts:
                actionable = [
                    p
                    for p in mkt_pts
                    if not (
                        p.t2_final_minutes is None
                        and p.status == ProbeStatus.OK
                        and "尚未收盘" in (p.note or "")
                    )
                ]
                latest_timeliness_per_market.append(actionable[-1] if actionable else mkt_pts[-1])

        statuses_for_counts: list[ProbeStatus] = (
            [q.status for q in quote_checks]
            + [c.status for c in call_auction_checks]
            + [d.status for d in daily_completeness]
            + [t.status for t in latest_timeliness_per_market]
        )
        degraded_checks = sum(1 for st in statuses_for_counts if st == ProbeStatus.DEGRADED)
        failed_checks = sum(1 for st in statuses_for_counts if st == ProbeStatus.FAILED)
        if platform_run is not None and not healthz_ok:
            failed_checks += 1

        daily_comp_pct = (
            round(
                sum(d.close_complete_pct for d in daily_completeness) / len(daily_completeness),
                1,
            )
            if daily_completeness
            else 100.0
        )
        pe_comp_pct = (
            round(
                sum(d.pe_complete_pct for d in daily_completeness) / len(daily_completeness),
                1,
            )
            if daily_completeness
            else 100.0
        )

        t2_candidates = [
            p.t2_final_minutes
            for p in sorted(latest_timeliness_per_market, key=lambda x: x.trade_date, reverse=True)
            if p.t2_final_minutes is not None
        ]
        latest_t2_minutes = t2_candidates[0] if t2_candidates else None
        active_alerts = self.store.count_active_alerts(market=market_filter)

        overall_status = ProbeStatus.OK
        if platform_run is not None and not healthz_ok:
            overall_status = ProbeStatus.FAILED
        for st in statuses_for_counts:
            overall_status = escalate_status(overall_status, st)
        if market_filter is None:
            for ds in platform_datasets:
                overall_status = escalate_status(overall_status, ds.status)

        any_demo = any(r.is_demo for r in latest.values()) if latest else not self.settings.has_api_key
        mode: Literal["live", "demo"] = "live" if self.settings.has_api_key else "demo"
        mode_reason = (
            "Live mode: ARTI_DATA_API_KEY configured; probing data.artifin.ai and Tencent + Eastmoney + Sina multi-source benchmark."
            if mode == "live"
            else (
                "Demo+Live hybrid: ARTI_DATA_API_KEY not set; live /healthz and Tencent + Eastmoney + Sina benchmark anchor simulated probes."
                if any_demo
                else "Demo mode active."
            )
        )

        return DashboardSnapshot(
            generated_at=now_iso,
            overall_status=overall_status,
            mode=mode,
            mode_reason=mode_reason,
            healthz_ok=healthz_ok,
            healthz_latency_ms=float(healthz_latency) if healthz_latency is not None else None,
            healthz_checked_at=healthz_checked_at,
            feishu_configured=self.notifier.is_configured,
            markets=configured_markets,
            summary=DashboardSummary(
                availability_pct=availability_pct,
                p95_latency_ms=p95_latency,
                degraded_checks=degraded_checks,
                failed_checks=failed_checks,
                daily_completeness_pct=daily_comp_pct,
                pe_completeness_pct=pe_comp_pct,
                latest_t2_minutes=latest_t2_minutes,
                active_alerts=active_alerts,
            ),
            quote_slots=quote_slots,
            quote_checks=quote_checks,
            call_auction_checks=call_auction_checks,
            daily_completeness=daily_completeness,
            daily_timeliness=daily_timeliness,
            platform_datasets=platform_datasets,
            alerts=alerts,
            recent_runs=recent_runs,
        )

    async def send_test_feishu(self, *, dry_run: bool = False) -> FeishuSendResult:
        snapshot = self.get_dashboard_snapshot()
        mode_cn = "实时模式" if snapshot.mode == "live" else "演示模式"
        status_cn = format_status_label(snapshot.overall_status)
        card = build_feishu_card(
            title="Artifin 数据监控飞书告警测试",
            severity=AlertSeverity.P2 if snapshot.overall_status == ProbeStatus.DEGRADED else (
                AlertSeverity.P1 if snapshot.overall_status == ProbeStatus.FAILED else AlertSeverity.RECOVERY
            ),
            summary=(
                f"来自 Artifin 数据状态监控的连通性测试（{mode_cn}），"
                f"当前整体状态：{status_cn}。"
            ),
            issues=[
                f"健康检查 /healthz：{'正常' if snapshot.healthz_ok else '异常'}（耗时 {snapshot.healthz_latency_ms or 0:.0f}ms）",
                f"实时行情可用率：{snapshot.summary.availability_pct:.1f}%（P95 延迟 {snapshot.summary.p95_latency_ms:.0f}ms）",
                f"日线数据完整性：OHLC {snapshot.summary.daily_completeness_pct:.1f}%，PE {snapshot.summary.pe_completeness_pct:.1f}%",
            ],
            metrics={
                "运行模式": mode_cn,
                "活跃告警": f"{snapshot.summary.active_alerts} 条",
                "降级项": f"{snapshot.summary.degraded_checks} 项",
                "异常项": f"{snapshot.summary.failed_checks} 项",
            },
            dashboard_url=self.settings.dashboard_public_url,
            is_demo=snapshot.mode == "demo",
        )
        return await self.notifier.send_card(card, dry_run=dry_run)

    def get_sanitized_config(self) -> dict[str, Any]:
        return {
            "arti_data_base_url": self.settings.arti_data_base_url,
            "has_api_key": self.settings.has_api_key,
            "feishu_configured": self.notifier.is_configured,
            "feishu_secret_configured": bool(self.settings.feishu_webhook_secret.strip()),
            "dashboard_public_url": self.settings.dashboard_public_url,
            "enable_scheduler": self.settings.enable_scheduler,
            "alert_cooldown_minutes": self.state_machine.cooldown_minutes,
            "consecutive_failures_to_alert": self.state_machine.consecutive_failures_to_alert,
            "admin_token_configured": bool(self.settings.admin_api_token.strip()),
            "thresholds": self.config.thresholds.model_dump(),
            "markets": {
                mkt.value: cfg.model_dump() for mkt, cfg in self.config.markets.items()
            },
        }
