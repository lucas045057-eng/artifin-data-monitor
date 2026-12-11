from __future__ import annotations

from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class Market(str, Enum):
    CN = "CN"
    HK = "HK"
    US = "US"


class ProbeType(str, Enum):
    QUOTE = "quote"
    CALL_AUCTION = "call_auction"
    DAILY_COMPLETENESS = "daily_completeness"
    DAILY_TIMELINESS = "daily_timeliness"
    PLATFORM_STATUS = "platform_status"


class ProbeStatus(str, Enum):
    OK = "ok"
    DEGRADED = "degraded"
    FAILED = "failed"


class AlertSeverity(str, Enum):
    P1 = "p1"
    P2 = "p2"
    RECOVERY = "recovery"


class AssetClass(str, Enum):
    EQUITY_PROFITABLE = "equity_profitable"
    EQUITY_LOSS_POSSIBLE = "equity_loss_possible"
    ETF = "etf"
    INDEX = "index"


class SymbolConfig(BaseModel):
    symbol: str
    name: str
    asset_class: AssetClass = AssetClass.EQUITY_PROFITABLE
    tencent_code: str | None = None
    eastmoney_secid: str | None = None


class TimeSlotConfig(BaseModel):
    id: str
    label: str
    window: str


class MarketConfig(BaseModel):
    name: str
    timezone: str
    close_time: str
    daily_sla_minutes: int = 90
    call_auction_enabled: bool = False
    time_slots: list[TimeSlotConfig] = Field(default_factory=list)
    symbols: list[SymbolConfig] = Field(default_factory=list)


class ThresholdConfig(BaseModel):
    quote_timeout_seconds: float = 8.0
    quote_latency_warn_ms: int = 1500
    quote_stale_seconds: int = 180
    price_diff_pct_limit: float = 0.15
    open_diff_pct_limit: float = 0.10
    call_auction_diff_pct_limit: float = 0.10
    daily_lookback_days: int = 30
    daily_completeness_warn_pct: float = 98.0
    pe_completeness_warn_pct: float = 95.0
    alert_cooldown_minutes: int = 30
    consecutive_failures_to_alert: int = 1


class MonitorConfig(BaseModel):
    thresholds: ThresholdConfig = Field(default_factory=ThresholdConfig)
    markets: dict[Market, MarketConfig] = Field(default_factory=dict)


# Boundary models matching data.artifin.ai OpenAPI schemas


class QuoteSnapshotRaw(BaseModel):
    model_config = ConfigDict(extra="ignore")

    symbol: str
    name: str | None = None
    market: str | None = None
    price: float | None = None
    open: float | None = None
    high: float | None = None
    low: float | None = None
    prev_close: float | None = None
    change_pct: float | None = None
    as_of: str | None = None
    trade_date: str | None = None
    quote_type: str | None = None
    finality: str | None = None
    market_session: str | None = None
    market_status: str | None = None
    security_status: str | None = None
    delay_minutes: float | None = None
    freshness_status: str | None = None
    fallback_reason: str | None = None
    pe: float | None = None
    pe_ttm: float | None = None
    pb: float | None = None


class CallAuctionRowRaw(BaseModel):
    model_config = ConfigDict(extra="ignore")

    trade_date: str
    symbol: str
    exchange: str | None = None
    name: str | None = None
    auction_session: str | None = None
    source_event_time: str | None = None
    observed_at: str | None = None
    indicative_price: float | None = None
    matched_volume: float | None = None
    unmatched_volume: float | None = None


class DailyBarRaw(BaseModel):
    model_config = ConfigDict(extra="ignore")

    trade_date: str
    open: float | None = None
    high: float | None = None
    low: float | None = None
    close: float | None = None
    pre_close: float | None = None
    volume: float | None = None
    amount: float | None = None
    pe: float | None = None
    pe_ttm: float | None = None
    pb: float | None = None
    is_suspended: bool | None = None
    finality: str | None = None
    ingested_at: str | None = None
    as_of: str | None = None
    quality_flag: str | None = None
    missing_fields: list[str] = Field(default_factory=list)
    quality_reasons: list[str] = Field(default_factory=list)


class ReferenceQuotePeer(BaseModel):
    source: str
    price: float | None = None
    prev_close: float | None = None
    open: float | None = None
    as_of: str | None = None


class ReferenceQuote(BaseModel):
    source: str
    symbol: str
    market: Market
    name: str | None = None
    price: float | None = None
    prev_close: float | None = None
    open: float | None = None
    high: float | None = None
    low: float | None = None
    pe: float | None = None
    as_of: str | None = None
    fetched_at: str
    peers: list[ReferenceQuotePeer] = Field(default_factory=list)


# Domain evaluation & dashboard API contract (shared with H5 frontend)


class QuoteCheckItem(BaseModel):
    symbol: str
    name: str
    market: Market
    asset_class: AssetClass
    status: ProbeStatus
    time_slot: str
    http_status: int | None = None
    latency_ms: float | None = None
    price: float | None = None
    open_price: float | None = None
    prev_close: float | None = None
    ref_price: float | None = None
    ref_open: float | None = None
    ref_source: str | None = None
    price_diff_pct: float | None = None
    open_diff_pct: float | None = None
    quote_type: str | None = None
    finality: str | None = None
    market_session: str | None = None
    fallback_reason: str | None = None
    delay_minutes: float | None = None
    as_of: str | None = None
    issues: list[str] = Field(default_factory=list)
    checked_at: str


class CallAuctionCheckItem(BaseModel):
    symbol: str
    name: str
    trade_date: str
    auction_session: str | None = None
    indicative_price: float | None = None
    matched_volume: float | None = None
    official_open: float | None = None
    ref_open: float | None = None
    diff_vs_open_pct: float | None = None
    diff_vs_ref_pct: float | None = None
    source_event_time: str | None = None
    observed_at: str | None = None
    status: ProbeStatus
    issues: list[str] = Field(default_factory=list)


class TimeSlotSummary(BaseModel):
    slot_id: str
    label: str
    market: Market
    window: str
    status: ProbeStatus
    availability_pct: float
    p95_latency_ms: float
    degraded_count: int
    sample_count: int
    last_checked_at: str


class DailyDayCell(BaseModel):
    trade_date: str
    status: Literal["ok", "degraded", "failed", "suspended"]
    finality: str | None = None
    missing_fields: list[str] = Field(default_factory=list)
    issue_summary: str | None = None


class DailySymbolCompleteness(BaseModel):
    symbol: str
    name: str
    market: Market
    asset_class: AssetClass
    expected_days: int
    present_days: int
    missing_dates: list[str] = Field(default_factory=list)
    open_complete_pct: float
    close_complete_pct: float
    pe_complete_pct: float
    provisional_stale_dates: list[str] = Field(default_factory=list)
    status: ProbeStatus
    issues: list[str] = Field(default_factory=list)
    days: list[DailyDayCell] = Field(default_factory=list)


class DailyTimelinessPoint(BaseModel):
    trade_date: str
    market: Market
    market_close_time: str
    t1_provisional_minutes: float | None = None
    t2_final_minutes: float | None = None
    ingested_at: str | None = None
    sla_minutes: int
    status: ProbeStatus
    note: str | None = None


class PlatformDatasetStatus(BaseModel):
    dataset: str
    status: ProbeStatus
    latest_trade_date: str | None = None
    last_sync_at: str | None = None
    quality_gate: str | None = None
    rows_today: int | None = None
    note: str | None = None


class ProbeRunRecord(BaseModel):
    run_id: str
    probe_type: ProbeType
    market: Market | None = None
    status: ProbeStatus
    latency_ms: float
    summary: str
    issues: list[str] = Field(default_factory=list)
    is_demo: bool = False
    checked_at: str
    payload: dict[str, Any] = Field(default_factory=dict)


class AlertRecord(BaseModel):
    id: str
    alert_key: str
    probe_type: ProbeType
    market: Market | None = None
    severity: AlertSeverity
    status: Literal["firing", "resolved"]
    title: str
    summary: str
    issues: list[str] = Field(default_factory=list)
    feishu_sent: bool = False
    feishu_error: str | None = None
    card_payload: dict[str, Any] = Field(default_factory=dict)
    created_at: str


class DashboardSummary(BaseModel):
    availability_pct: float
    p95_latency_ms: float
    degraded_checks: int
    failed_checks: int
    daily_completeness_pct: float
    pe_completeness_pct: float
    latest_t2_minutes: float | None = None
    active_alerts: int


class DashboardSnapshot(BaseModel):
    generated_at: str
    overall_status: ProbeStatus
    mode: Literal["live", "demo"]
    mode_reason: str
    healthz_ok: bool
    healthz_latency_ms: float | None = None
    healthz_checked_at: str | None = None
    feishu_configured: bool
    markets: list[Market]
    summary: DashboardSummary
    quote_slots: list[TimeSlotSummary] = Field(default_factory=list)
    quote_checks: list[QuoteCheckItem] = Field(default_factory=list)
    call_auction_checks: list[CallAuctionCheckItem] = Field(default_factory=list)
    daily_completeness: list[DailySymbolCompleteness] = Field(default_factory=list)
    daily_timeliness: list[DailyTimelinessPoint] = Field(default_factory=list)
    platform_datasets: list[PlatformDatasetStatus] = Field(default_factory=list)
    alerts: list[AlertRecord] = Field(default_factory=list)
    recent_runs: list[ProbeRunRecord] = Field(default_factory=list)
