from __future__ import annotations

import asyncio
import uuid
from datetime import timezone
from typing import Any

from artifin_monitor.evaluators.quote import escalate_status
from artifin_monitor.models import (
    Market,
    PlatformDatasetStatus,
    ProbeRunRecord,
    ProbeStatus,
    ProbeType,
)
from artifin_monitor.probes.base import ProbeContext, register_probe


def _normalize_dataset_status(raw: Any) -> ProbeStatus:
    val = str(raw or "").strip().lower()
    if val in {"ok", "healthy", "pass", "passed", "fresh", "ready", "success", "active"}:
        return ProbeStatus.OK
    if val in {"warn", "warning", "degraded", "delayed", "stale", "partial", "provisional"}:
        return ProbeStatus.DEGRADED
    if val in {"fail", "failed", "error", "down", "critical", "missing", "blocked"}:
        return ProbeStatus.FAILED
    return ProbeStatus.OK


def _parse_datasets(
    status_payload: dict[str, Any] | None,
    quality_payload: dict[str, Any] | None,
) -> list[PlatformDatasetStatus]:
    by_name: dict[str, PlatformDatasetStatus] = {}

    def _ingest_entries(payload: dict[str, Any] | None, *, is_quality: bool = False) -> None:
        if not payload:
            return
        candidates: list[Any] = []
        for key in ("datasets", "items", "tables", "entries", "rows", "data"):
            val = payload.get(key)
            if isinstance(val, list):
                candidates.extend(val)
            elif isinstance(val, dict):
                for ds_name, ds_val in val.items():
                    if isinstance(ds_val, dict):
                        entry = dict(ds_val)
                        entry.setdefault("dataset", ds_name)
                        candidates.append(entry)
        for entry in candidates:
            if not isinstance(entry, dict):
                continue
            name = str(
                entry.get("dataset")
                or entry.get("name")
                or entry.get("table")
                or entry.get("dataset_id")
                or ""
            ).strip()
            if not name:
                continue
            st = _normalize_dataset_status(
                entry.get("status") or entry.get("health") or entry.get("quality_gate")
            )
            last_sync = (
                entry.get("last_sync_at")
                or entry.get("last_success_at")
                or entry.get("updated_at")
                or entry.get("ingested_at")
            )
            latest_date = (
                entry.get("latest_trade_date")
                or entry.get("max_trade_date")
                or entry.get("trade_date")
                or (str(last_sync)[:10] if last_sync else None)
            )
            q_gate = entry.get("quality_gate") or entry.get("gate_status") or (entry.get("status") if is_quality else None)
            rows_today = (
                entry.get("rows_today")
                if isinstance(entry.get("rows_today"), int)
                else (
                    entry.get("row_count")
                    if isinstance(entry.get("row_count"), int)
                    else (entry.get("last_rows_written") if isinstance(entry.get("last_rows_written"), int) else None)
                )
            )
            note = entry.get("note") or entry.get("message") or entry.get("summary")
            if not note:
                if entry.get("staleness_hours") is not None and st != ProbeStatus.OK:
                    note = (
                        f"数据陈旧 {entry['staleness_hours']}h / "
                        f"阈值 {entry.get('max_staleness_hours')}h ({entry.get('pipeline', '')})"
                    )
                elif entry.get("pipeline"):
                    note = str(entry.get("pipeline"))

            existing = by_name.get(name)
            if existing is None:
                by_name[name] = PlatformDatasetStatus(
                    dataset=name,
                    status=st,
                    latest_trade_date=str(latest_date)[:10] if latest_date else None,
                    last_sync_at=str(last_sync) if last_sync else None,
                    quality_gate=str(q_gate) if q_gate else None,
                    rows_today=rows_today,
                    note=str(note) if note else None,
                )
            else:
                by_name[name] = PlatformDatasetStatus(
                    dataset=name,
                    status=escalate_status(existing.status, st),
                    latest_trade_date=existing.latest_trade_date or (str(latest_date)[:10] if latest_date else None),
                    last_sync_at=existing.last_sync_at or (str(last_sync) if last_sync else None),
                    quality_gate=str(q_gate) if q_gate else existing.quality_gate,
                    rows_today=existing.rows_today if existing.rows_today is not None else rows_today,
                    note=existing.note or (str(note) if note else None),
                )

    _ingest_entries(status_payload, is_quality=False)
    _ingest_entries(quality_payload, is_quality=True)
    return list(by_name.values())


@register_probe
class PlatformStatusProbe:
    probe_type = ProbeType.PLATFORM_STATUS

    async def run(
        self,
        ctx: ProbeContext,
        market: Market | None = None,
    ) -> list[ProbeRunRecord]:
        checked_at = ctx.now_utc.astimezone(timezone.utc).isoformat()
        healthz_res = await ctx.artifin_client.healthz()

        overall = ProbeStatus.OK if healthz_res.ok else ProbeStatus.FAILED
        issues: list[str] = []
        if not healthz_res.ok:
            issues.append(
                f"健康检查 /healthz 失败：{healthz_res.error_code}（{healthz_res.error_message}）"
            )

        datasets: list[PlatformDatasetStatus] = []
        if ctx.has_api_key:
            status_res, quality_res = await asyncio.gather(
                ctx.artifin_client.get_data_status(),
                ctx.artifin_client.get_data_quality(limit=50),
            )
            if not status_res.ok:
                overall = escalate_status(overall, ProbeStatus.DEGRADED)
                issues.append(f"接口 /data-status 获取失败：{status_res.error_code}")
            if not quality_res.ok and (not status_res.ok or quality_res.error_code != "TIMEOUT"):
                overall = escalate_status(overall, ProbeStatus.DEGRADED)
                issues.append(f"接口 /internal/market/data-quality 获取失败：{quality_res.error_code}")

            datasets = _parse_datasets(
                status_res.data if status_res.ok else None,
                quality_res.data if quality_res.ok else None,
            )
            for ds in datasets:
                overall = escalate_status(overall, ds.status)
                if ds.status != ProbeStatus.OK:
                    status_text = "异常" if ds.status == ProbeStatus.FAILED else "降级"
                    issues.append(f"数据集 {ds.dataset}：{ds.note or status_text}")

        summary = (
            f"平台健康检查 {'正常' if healthz_res.ok else '异常'} "
            f"（{healthz_res.latency_ms:.0f}ms），共检查 {len(datasets)} 个数据集"
        )
        return [
            ProbeRunRecord(
                run_id=uuid.uuid4().hex[:12],
                probe_type=self.probe_type,
                market=None,
                status=overall,
                latency_ms=healthz_res.latency_ms,
                summary=summary,
                issues=issues,
                is_demo=False,
                checked_at=checked_at,
                payload={
                    "healthz": {
                        "ok": healthz_res.ok,
                        "status_code": healthz_res.status_code,
                        "latency_ms": healthz_res.latency_ms,
                        "checked_at": checked_at,
                        "error": healthz_res.error_message,
                    },
                    "datasets": [ds.model_dump() for ds in datasets],
                },
            )
        ]
