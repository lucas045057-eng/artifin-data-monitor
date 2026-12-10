from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from artifin_monitor.alerts.state_machine import AlertState
from artifin_monitor.models import (
    AlertRecord,
    AlertSeverity,
    Market,
    ProbeRunRecord,
    ProbeStatus,
    ProbeType,
)

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS probe_runs (
    run_id TEXT PRIMARY KEY,
    probe_type TEXT NOT NULL,
    market TEXT,
    status TEXT NOT NULL,
    latency_ms REAL NOT NULL,
    summary TEXT NOT NULL,
    issues_json TEXT NOT NULL,
    is_demo INTEGER NOT NULL DEFAULT 0,
    checked_at TEXT NOT NULL,
    payload_json TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_probe_runs_lookup
    ON probe_runs (probe_type, market, checked_at DESC);

CREATE INDEX IF NOT EXISTS idx_probe_runs_checked_at
    ON probe_runs (checked_at DESC);

CREATE TABLE IF NOT EXISTS alert_states (
    alert_key TEXT PRIMARY KEY,
    phase TEXT NOT NULL,
    severity TEXT,
    consecutive_failures INTEGER NOT NULL DEFAULT 0,
    last_alerted_at TEXT,
    last_status TEXT NOT NULL,
    is_demo INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS alert_history (
    id TEXT PRIMARY KEY,
    alert_key TEXT NOT NULL,
    probe_type TEXT NOT NULL,
    market TEXT,
    severity TEXT NOT NULL,
    status TEXT NOT NULL,
    title TEXT NOT NULL,
    summary TEXT NOT NULL,
    issues_json TEXT NOT NULL,
    feishu_sent INTEGER NOT NULL DEFAULT 0,
    feishu_error TEXT,
    card_payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_alert_history_created
    ON alert_history (created_at DESC);

CREATE TABLE IF NOT EXISTS timeliness_tracker (
    market TEXT NOT NULL,
    trade_date TEXT NOT NULL,
    t1_provisional_at TEXT,
    t2_final_at TEXT,
    ingested_at TEXT,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (market, trade_date)
);
"""


def _parse_utc(raw: str | None) -> datetime | None:
    if not raw or not raw.strip():
        return None
    cleaned = raw.strip().replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(cleaned)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _earliest_ts(existing: str | None, candidate: str | None) -> str | None:
    existing_dt = _parse_utc(existing)
    candidate_dt = _parse_utc(candidate)
    if existing_dt is not None and candidate_dt is not None:
        earlier = existing_dt if existing_dt <= candidate_dt else candidate_dt
        return earlier.isoformat()
    if existing_dt is not None:
        return existing_dt.isoformat()
    if candidate_dt is not None:
        return candidate_dt.isoformat()
    if existing and candidate:
        return existing if existing <= candidate else candidate
    return existing or candidate


class MonitorStore:
    """Single-owner SQLite WAL persistence store for probes, alerts, and timeliness tracking."""

    def __init__(self, db_path: str | Path) -> None:
        self._db_path = str(db_path)
        self._lock = threading.Lock()
        if self._db_path != ":memory:":
            Path(self._db_path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self._db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            if self._db_path != ":memory:":
                self._conn.execute("PRAGMA journal_mode=WAL;")
                self._conn.execute("PRAGMA synchronous=NORMAL;")
            self._conn.execute("PRAGMA busy_timeout=5000;")
            self._conn.executescript(_SCHEMA_SQL)
            cols = {
                row["name"]
                for row in self._conn.execute("PRAGMA table_info(alert_states)").fetchall()
            }
            if "is_demo" not in cols:
                self._conn.execute(
                    "ALTER TABLE alert_states ADD COLUMN is_demo INTEGER NOT NULL DEFAULT 0"
                )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def has_any_runs(self, *, is_demo: bool | None = None) -> bool:
        with self._lock:
            if is_demo is None:
                row = self._conn.execute("SELECT 1 FROM probe_runs LIMIT 1").fetchone()
            else:
                row = self._conn.execute(
                    "SELECT 1 FROM probe_runs WHERE is_demo = ? LIMIT 1",
                    (1 if is_demo else 0,),
                ).fetchone()
            return row is not None

    def clear_demo_state(self) -> None:
        with self._lock:
            has_live_runs = (
                self._conn.execute("SELECT 1 FROM probe_runs WHERE is_demo = 0 LIMIT 1").fetchone()
                is not None
            )
            self._conn.execute("DELETE FROM probe_runs WHERE is_demo = 1")
            self._conn.execute("DELETE FROM alert_history WHERE id LIKE 'demo-%'")
            if not has_live_runs:
                self._conn.execute("DELETE FROM alert_states")
            else:
                self._conn.execute("DELETE FROM alert_states WHERE is_demo = 1")
            self._conn.commit()

    def prune_old_runs(self, keep_days: int = 60) -> None:
        cutoff = (datetime.now(timezone.utc) - timedelta(days=max(1, keep_days))).isoformat()
        with self._lock:
            self._conn.execute("DELETE FROM probe_runs WHERE checked_at < ?", (cutoff,))
            self._conn.execute("DELETE FROM alert_history WHERE created_at < ?", (cutoff,))
            self._conn.commit()

    def save_probe_run(self, record: ProbeRunRecord) -> None:
        self.save_probe_runs([record])

    def save_probe_runs(self, records: list[ProbeRunRecord]) -> None:
        if not records:
            return
        rows = [
            (
                r.run_id,
                r.probe_type.value,
                r.market.value if r.market else None,
                r.status.value,
                r.latency_ms,
                r.summary,
                json.dumps(r.issues, ensure_ascii=False),
                1 if r.is_demo else 0,
                r.checked_at,
                json.dumps(r.payload, ensure_ascii=False),
            )
            for r in records
        ]
        with self._lock:
            self._conn.executemany(
                """
                INSERT INTO probe_runs (
                    run_id, probe_type, market, status, latency_ms,
                    summary, issues_json, is_demo, checked_at, payload_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(run_id) DO UPDATE SET
                    status=excluded.status,
                    latency_ms=excluded.latency_ms,
                    summary=excluded.summary,
                    issues_json=excluded.issues_json,
                    is_demo=excluded.is_demo,
                    checked_at=excluded.checked_at,
                    payload_json=excluded.payload_json
                """,
                rows,
            )
            self._conn.commit()

    @staticmethod
    def _row_to_probe_run(row: sqlite3.Row) -> ProbeRunRecord:
        return ProbeRunRecord(
            run_id=row["run_id"],
            probe_type=ProbeType(row["probe_type"]),
            market=Market(row["market"]) if row["market"] else None,
            status=ProbeStatus(row["status"]),
            latency_ms=float(row["latency_ms"]),
            summary=row["summary"],
            issues=json.loads(row["issues_json"]),
            is_demo=bool(row["is_demo"]),
            checked_at=row["checked_at"],
            payload=json.loads(row["payload_json"]),
        )

    def get_latest_probe_runs(
        self,
        *,
        is_demo: bool | None = None,
    ) -> dict[tuple[ProbeType, Market | None], ProbeRunRecord]:
        where_clause = ""
        outer_filter = ""
        params: list[Any] = []
        if is_demo is not None:
            flag = 1 if is_demo else 0
            where_clause = "WHERE is_demo = ?"
            outer_filter = "WHERE r.is_demo = ?"
            params = [flag, flag]
        with self._lock:
            rows = self._conn.execute(
                f"""
                SELECT r.*
                FROM probe_runs r
                INNER JOIN (
                    SELECT probe_type, COALESCE(market, '') AS mkt_key, MAX(checked_at) AS max_ts
                    FROM probe_runs
                    {where_clause}
                    GROUP BY probe_type, COALESCE(market, '')
                ) latest
                ON r.probe_type = latest.probe_type
                   AND COALESCE(r.market, '') = latest.mkt_key
                   AND r.checked_at = latest.max_ts
                {outer_filter}
                ORDER BY r.checked_at DESC
                """,
                params,
            ).fetchall()
        result: dict[tuple[ProbeType, Market | None], ProbeRunRecord] = {}
        for row in rows:
            rec = self._row_to_probe_run(row)
            key = (rec.probe_type, rec.market)
            if key not in result:
                result[key] = rec
        return result

    def list_recent_probe_runs(
        self,
        *,
        limit: int = 50,
        probe_type: ProbeType | None = None,
        market: Market | None = None,
        is_demo: bool | None = None,
    ) -> list[ProbeRunRecord]:
        clauses: list[str] = []
        params: list[Any] = []
        if probe_type is not None:
            clauses.append("probe_type = ?")
            params.append(probe_type.value)
        if market is not None:
            clauses.append("market = ?")
            params.append(market.value)
        if is_demo is not None:
            clauses.append("is_demo = ?")
            params.append(1 if is_demo else 0)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(limit)
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM probe_runs {where} ORDER BY checked_at DESC LIMIT ?",
                params,
            ).fetchall()
        return [self._row_to_probe_run(r) for r in rows]

    def get_alert_state(self, alert_key: str) -> AlertState | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM alert_states WHERE alert_key = ?",
                (alert_key,),
            ).fetchone()
        if row is None:
            return None
        return AlertState(
            alert_key=row["alert_key"],
            phase=row["phase"],
            severity=AlertSeverity(row["severity"]) if row["severity"] else None,
            consecutive_failures=int(row["consecutive_failures"]),
            last_alerted_at=row["last_alerted_at"],
            last_status=ProbeStatus(row["last_status"]),
            updated_at=row["updated_at"],
        )

    def upsert_alert_state(self, state: AlertState, *, is_demo: bool = False) -> None:
        updated = state.updated_at or datetime.now(timezone.utc).isoformat()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO alert_states (
                    alert_key, phase, severity, consecutive_failures,
                    last_alerted_at, last_status, is_demo, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(alert_key) DO UPDATE SET
                    phase=excluded.phase,
                    severity=excluded.severity,
                    consecutive_failures=excluded.consecutive_failures,
                    last_alerted_at=excluded.last_alerted_at,
                    last_status=excluded.last_status,
                    is_demo=excluded.is_demo,
                    updated_at=excluded.updated_at
                """,
                (
                    state.alert_key,
                    state.phase,
                    state.severity.value if state.severity else None,
                    state.consecutive_failures,
                    state.last_alerted_at,
                    state.last_status.value,
                    1 if is_demo else 0,
                    updated,
                ),
            )
            self._conn.commit()

    def count_active_alerts(self, market: Market | None = None) -> int:
        with self._lock:
            if market is None:
                row = self._conn.execute(
                    "SELECT COUNT(*) AS cnt FROM alert_states WHERE phase = 'firing'"
                ).fetchone()
            else:
                row = self._conn.execute(
                    "SELECT COUNT(*) AS cnt FROM alert_states WHERE phase = 'firing' AND (alert_key LIKE ? OR alert_key LIKE '%:ALL')",
                    (f"%:{market.value}",),
                ).fetchone()
        return int(row["cnt"]) if row else 0

    def save_alert_record(self, record: AlertRecord) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO alert_history (
                    id, alert_key, probe_type, market, severity, status,
                    title, summary, issues_json, feishu_sent, feishu_error,
                    card_payload_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    feishu_sent=excluded.feishu_sent,
                    feishu_error=excluded.feishu_error,
                    card_payload_json=excluded.card_payload_json
                """,
                (
                    record.id,
                    record.alert_key,
                    record.probe_type.value,
                    record.market.value if record.market else None,
                    record.severity.value,
                    record.status,
                    record.title,
                    record.summary,
                    json.dumps(record.issues, ensure_ascii=False),
                    1 if record.feishu_sent else 0,
                    record.feishu_error,
                    json.dumps(record.card_payload, ensure_ascii=False),
                    record.created_at,
                ),
            )
            self._conn.commit()

    def list_alerts(
        self,
        *,
        limit: int = 50,
        market: Market | None = None,
    ) -> list[AlertRecord]:
        if market is not None:
            query = "SELECT * FROM alert_history WHERE market = ? OR market IS NULL ORDER BY created_at DESC LIMIT ?"
            params: list[Any] = [market.value, limit]
        else:
            query = "SELECT * FROM alert_history ORDER BY created_at DESC LIMIT ?"
            params = [limit]
        with self._lock:
            rows = self._conn.execute(query, params).fetchall()
        return [
            AlertRecord(
                id=row["id"],
                alert_key=row["alert_key"],
                probe_type=ProbeType(row["probe_type"]),
                market=Market(row["market"]) if row["market"] else None,
                severity=AlertSeverity(row["severity"]),
                status=row["status"],
                title=row["title"],
                summary=row["summary"],
                issues=json.loads(row["issues_json"]),
                feishu_sent=bool(row["feishu_sent"]),
                feishu_error=row["feishu_error"],
                card_payload=json.loads(row["card_payload_json"]),
                created_at=row["created_at"],
            )
            for row in rows
        ]

    def get_timeliness_observation(
        self,
        market: Market,
        trade_date: str,
    ) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM timeliness_tracker WHERE market = ? AND trade_date = ?",
                (market.value, trade_date[:10]),
            ).fetchone()
        return dict(row) if row is not None else None

    def record_timeliness_observation(
        self,
        market: Market,
        trade_date: str,
        *,
        finality: str | None,
        observed_at: str,
        ingested_at: str | None = None,
    ) -> dict[str, Any]:
        date_key = trade_date[:10]
        finality_norm = (finality or "final").strip().lower()
        updated_at = datetime.now(timezone.utc).isoformat()

        with self._lock:
            existing = self._conn.execute(
                "SELECT * FROM timeliness_tracker WHERE market = ? AND trade_date = ?",
                (market.value, date_key),
            ).fetchone()

            cur_t1 = existing["t1_provisional_at"] if existing else None
            cur_t2 = existing["t2_final_at"] if existing else None
            cur_ingested = existing["ingested_at"] if existing else None

            if finality_norm == "provisional":
                next_t1 = _earliest_ts(cur_t1, observed_at)
                next_t2 = cur_t2
            else:
                next_t1 = cur_t1
                next_t2 = _earliest_ts(cur_t2, observed_at)

            next_ingested = _earliest_ts(cur_ingested, ingested_at)

            self._conn.execute(
                """
                INSERT INTO timeliness_tracker (
                    market, trade_date, t1_provisional_at, t2_final_at, ingested_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(market, trade_date) DO UPDATE SET
                    t1_provisional_at=excluded.t1_provisional_at,
                    t2_final_at=excluded.t2_final_at,
                    ingested_at=excluded.ingested_at,
                    updated_at=excluded.updated_at
                """,
                (market.value, date_key, next_t1, next_t2, next_ingested, updated_at),
            )
            self._conn.commit()
            return {
                "market": market.value,
                "trade_date": date_key,
                "t1_provisional_at": next_t1,
                "t2_final_at": next_t2,
                "ingested_at": next_ingested,
                "updated_at": updated_at,
            }
