from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel

from artifin_monitor.models import AlertSeverity, ProbeStatus

AlertPhase = Literal["ok", "firing"]
AlertAction = Literal["none", "fire", "escalate", "renotify", "resolve"]


class AlertState(BaseModel):
    alert_key: str
    phase: AlertPhase = "ok"
    severity: AlertSeverity | None = None
    consecutive_failures: int = 0
    last_alerted_at: str | None = None
    last_status: ProbeStatus = ProbeStatus.OK
    updated_at: str | None = None


class AlertDecision(BaseModel):
    should_notify: bool
    action: AlertAction
    severity: AlertSeverity | None = None
    alert_status: Literal["firing", "resolved"] | None = None
    reason: str
    next_state: AlertState


_STATUS_TO_SEVERITY: dict[ProbeStatus, AlertSeverity | None] = {
    ProbeStatus.OK: None,
    ProbeStatus.DEGRADED: AlertSeverity.P2,
    ProbeStatus.FAILED: AlertSeverity.P1,
}


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _minutes_since(iso_ts: str | None, now_utc: datetime) -> float | None:
    if not iso_ts:
        return None
    try:
        parsed = datetime.fromisoformat(iso_ts.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return (now_utc - parsed.astimezone(timezone.utc)).total_seconds() / 60.0


class AlertStateMachine:
    """Pure alert transition engine with consecutive failure threshold, escalation, and cooldown."""

    def __init__(
        self,
        *,
        cooldown_minutes: int = 30,
        consecutive_failures_to_alert: int = 1,
    ) -> None:
        self.cooldown_minutes = max(0, cooldown_minutes)
        self.consecutive_failures_to_alert = max(1, consecutive_failures_to_alert)

    def evaluate(
        self,
        current: AlertState | None,
        *,
        alert_key: str,
        status: ProbeStatus,
        now_utc: datetime,
    ) -> AlertDecision:
        utc_now = _ensure_utc(now_utc)
        now_iso = utc_now.isoformat()
        state = current or AlertState(alert_key=alert_key)
        target_severity = _STATUS_TO_SEVERITY[status]

        if status == ProbeStatus.OK:
            next_ok = AlertState(
                alert_key=alert_key,
                phase="ok",
                severity=None,
                consecutive_failures=0,
                last_alerted_at=now_iso if state.phase == "firing" else state.last_alerted_at,
                last_status=ProbeStatus.OK,
                updated_at=now_iso,
            )
            if state.phase == "firing":
                return AlertDecision(
                    should_notify=True,
                    action="resolve",
                    severity=AlertSeverity.RECOVERY,
                    alert_status="resolved",
                    reason="probe recovered to OK",
                    next_state=next_ok,
                )
            return AlertDecision(
                should_notify=False,
                action="none",
                severity=None,
                alert_status=None,
                reason="healthy",
                next_state=next_ok,
            )

        assert target_severity is not None
        next_failures = state.consecutive_failures + 1

        if state.phase == "ok":
            if next_failures < self.consecutive_failures_to_alert:
                return AlertDecision(
                    should_notify=False,
                    action="none",
                    severity=None,
                    alert_status=None,
                    reason=(
                        f"consecutive failure {next_failures}/{self.consecutive_failures_to_alert}, "
                        "waiting for threshold"
                    ),
                    next_state=AlertState(
                        alert_key=alert_key,
                        phase="ok",
                        severity=None,
                        consecutive_failures=next_failures,
                        last_alerted_at=state.last_alerted_at,
                        last_status=status,
                        updated_at=now_iso,
                    ),
                )
            return AlertDecision(
                should_notify=True,
                action="fire",
                severity=target_severity,
                alert_status="firing",
                reason=f"new {target_severity.value.upper()} alert fired",
                next_state=AlertState(
                    alert_key=alert_key,
                    phase="firing",
                    severity=target_severity,
                    consecutive_failures=next_failures,
                    last_alerted_at=now_iso,
                    last_status=status,
                    updated_at=now_iso,
                ),
            )

        if state.severity == AlertSeverity.P2 and target_severity == AlertSeverity.P1:
            return AlertDecision(
                should_notify=True,
                action="escalate",
                severity=AlertSeverity.P1,
                alert_status="firing",
                reason="escalated from P2 to P1",
                next_state=AlertState(
                    alert_key=alert_key,
                    phase="firing",
                    severity=AlertSeverity.P1,
                    consecutive_failures=next_failures,
                    last_alerted_at=now_iso,
                    last_status=status,
                    updated_at=now_iso,
                ),
            )

        elapsed = _minutes_since(state.last_alerted_at, utc_now)
        if elapsed is None or elapsed >= self.cooldown_minutes:
            return AlertDecision(
                should_notify=True,
                action="renotify",
                severity=target_severity,
                alert_status="firing",
                reason=f"cooldown elapsed ({self.cooldown_minutes}m), re-notifying",
                next_state=AlertState(
                    alert_key=alert_key,
                    phase="firing",
                    severity=target_severity,
                    consecutive_failures=next_failures,
                    last_alerted_at=now_iso,
                    last_status=status,
                    updated_at=now_iso,
                ),
            )

        preserved_severity = AlertSeverity.P1 if state.severity == AlertSeverity.P1 else target_severity
        return AlertDecision(
            should_notify=False,
            action="none",
            severity=preserved_severity,
            alert_status="firing",
            reason=f"suppressed within {self.cooldown_minutes}m cooldown ({elapsed:.1f}m elapsed)",
            next_state=AlertState(
                alert_key=alert_key,
                phase="firing",
                severity=preserved_severity,
                consecutive_failures=next_failures,
                last_alerted_at=state.last_alerted_at,
                last_status=status,
                updated_at=now_iso,
            ),
        )
