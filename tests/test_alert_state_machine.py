from __future__ import annotations

from datetime import datetime, timedelta, timezone

from artifin_monitor.alerts.state_machine import AlertStateMachine
from artifin_monitor.models import AlertSeverity, ProbeStatus


def test_alert_state_machine_fire_cooldown_escalate_and_recover() -> None:
    sm = AlertStateMachine(cooldown_minutes=30, consecutive_failures_to_alert=1)
    t0 = datetime(2026, 12, 10, 1, 0, tzinfo=timezone.utc)

    # Healthy initial run -> no notification
    d0 = sm.evaluate(None, alert_key="quote:CN", status=ProbeStatus.OK, now_utc=t0)
    assert not d0.should_notify
    assert d0.next_state.phase == "ok"

    # OK -> DEGRADED fires P2
    d1 = sm.evaluate(d0.next_state, alert_key="quote:CN", status=ProbeStatus.DEGRADED, now_utc=t0 + timedelta(minutes=5))
    assert d1.should_notify
    assert d1.action == "fire"
    assert d1.severity == AlertSeverity.P2
    assert d1.alert_status == "firing"
    assert d1.next_state.phase == "firing"

    # Repeated DEGRADED inside 30m cooldown -> suppressed
    d2 = sm.evaluate(d1.next_state, alert_key="quote:CN", status=ProbeStatus.DEGRADED, now_utc=t0 + timedelta(minutes=15))
    assert not d2.should_notify
    assert d2.action == "none"
    assert d2.next_state.consecutive_failures == 2

    # Escalation P2 -> P1 bypasses cooldown immediately
    d3 = sm.evaluate(d2.next_state, alert_key="quote:CN", status=ProbeStatus.FAILED, now_utc=t0 + timedelta(minutes=20))
    assert d3.should_notify
    assert d3.action == "escalate"
    assert d3.severity == AlertSeverity.P1
    assert d3.next_state.severity == AlertSeverity.P1

    # Repeated P1 inside cooldown -> suppressed
    d4 = sm.evaluate(d3.next_state, alert_key="quote:CN", status=ProbeStatus.FAILED, now_utc=t0 + timedelta(minutes=40))
    assert not d4.should_notify

    # Repeated P1 after 30m cooldown elapsed -> re-notifies
    d5 = sm.evaluate(d4.next_state, alert_key="quote:CN", status=ProbeStatus.FAILED, now_utc=t0 + timedelta(minutes=51))
    assert d5.should_notify
    assert d5.action == "renotify"
    assert d5.severity == AlertSeverity.P1

    # Recovery firing -> OK sends RECOVERY once
    d6 = sm.evaluate(d5.next_state, alert_key="quote:CN", status=ProbeStatus.OK, now_utc=t0 + timedelta(minutes=55))
    assert d6.should_notify
    assert d6.action == "resolve"
    assert d6.severity == AlertSeverity.RECOVERY
    assert d6.alert_status == "resolved"
    assert d6.next_state.phase == "ok"
    assert d6.next_state.consecutive_failures == 0

    # Subsequent OK stays silent
    d7 = sm.evaluate(d6.next_state, alert_key="quote:CN", status=ProbeStatus.OK, now_utc=t0 + timedelta(minutes=60))
    assert not d7.should_notify


def test_alert_state_machine_consecutive_failures_threshold() -> None:
    sm = AlertStateMachine(cooldown_minutes=30, consecutive_failures_to_alert=2)
    t0 = datetime(2026, 12, 10, 1, 0, tzinfo=timezone.utc)

    first = sm.evaluate(None, alert_key="quote:US", status=ProbeStatus.FAILED, now_utc=t0)
    assert not first.should_notify
    assert first.next_state.phase == "ok"
    assert first.next_state.consecutive_failures == 1

    # A healthy check resets the streak
    reset = sm.evaluate(first.next_state, alert_key="quote:US", status=ProbeStatus.OK, now_utc=t0 + timedelta(minutes=1))
    assert not reset.should_notify
    assert reset.next_state.consecutive_failures == 0

    # Two consecutive failures now trigger P1
    f1 = sm.evaluate(reset.next_state, alert_key="quote:US", status=ProbeStatus.FAILED, now_utc=t0 + timedelta(minutes=2))
    assert not f1.should_notify
    f2 = sm.evaluate(f1.next_state, alert_key="quote:US", status=ProbeStatus.FAILED, now_utc=t0 + timedelta(minutes=3))
    assert f2.should_notify
    assert f2.action == "fire"
    assert f2.severity == AlertSeverity.P1


def test_alert_state_machine_p1_to_p2_to_p1_flapping_respects_cooldown() -> None:
    sm = AlertStateMachine(cooldown_minutes=30, consecutive_failures_to_alert=1)
    t0 = datetime(2026, 12, 10, 1, 0, tzinfo=timezone.utc)

    d1 = sm.evaluate(None, alert_key="quote:CN", status=ProbeStatus.FAILED, now_utc=t0)
    assert d1.should_notify and d1.severity == AlertSeverity.P1

    # Brief improvement to DEGRADED inside cooldown stays suppressed and retains P1 severity
    d2 = sm.evaluate(d1.next_state, alert_key="quote:CN", status=ProbeStatus.DEGRADED, now_utc=t0 + timedelta(minutes=5))
    assert not d2.should_notify
    assert d2.next_state.severity == AlertSeverity.P1

    # Returning to FAILED inside cooldown must NOT bypass cooldown via fake P2->P1 escalation
    d3 = sm.evaluate(d2.next_state, alert_key="quote:CN", status=ProbeStatus.FAILED, now_utc=t0 + timedelta(minutes=10))
    assert not d3.should_notify
    assert d3.action == "none"
