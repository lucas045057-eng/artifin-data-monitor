export type Market = "CN" | "HK" | "US";
export type MarketFilter = "ALL" | Market;

export type ProbeType =
  | "quote"
  | "call_auction"
  | "daily_completeness"
  | "daily_timeliness"
  | "platform_status";

export type ProbeStatus = "ok" | "degraded" | "failed";
export type DayCellStatus = ProbeStatus | "suspended";
export type AlertSeverity = "p1" | "p2" | "recovery";
export type AlertStatus = "firing" | "resolved";
export type AssetClass =
  | "equity_profitable"
  | "equity_loss_possible"
  | "etf"
  | "index";

export type ThemeMode = "light" | "dark";

export interface QuoteCheckItem {
  symbol: string;
  name: string;
  market: Market;
  asset_class: AssetClass;
  status: ProbeStatus;
  time_slot: string;
  http_status: number | null;
  latency_ms: number | null;
  price: number | null;
  open_price: number | null;
  prev_close: number | null;
  ref_price: number | null;
  ref_open: number | null;
  ref_source: string | null;
  price_diff_pct: number | null;
  open_diff_pct: number | null;
  quote_type: string | null;
  finality: string | null;
  market_session: string | null;
  fallback_reason: string | null;
  delay_minutes: number | null;
  as_of: string | null;
  issues: string[];
  checked_at: string;
}

export interface CallAuctionCheckItem {
  symbol: string;
  name: string;
  trade_date: string;
  auction_session: string | null;
  indicative_price: number | null;
  matched_volume: number | null;
  official_open: number | null;
  ref_open: number | null;
  diff_vs_open_pct: number | null;
  diff_vs_ref_pct: number | null;
  source_event_time: string | null;
  observed_at: string | null;
  status: ProbeStatus;
  issues: string[];
}

export interface TimeSlotSummary {
  slot_id: string;
  label: string;
  market: Market;
  window: string;
  status: ProbeStatus;
  availability_pct: number;
  p95_latency_ms: number;
  degraded_count: number;
  sample_count: number;
  last_checked_at: string;
}

export interface DailyDayCell {
  trade_date: string;
  status: DayCellStatus;
  finality: string | null;
  missing_fields: string[];
  issue_summary: string | null;
}

export interface DailySymbolCompleteness {
  symbol: string;
  name: string;
  market: Market;
  asset_class: AssetClass;
  expected_days: number;
  present_days: number;
  missing_dates: string[];
  open_complete_pct: number;
  close_complete_pct: number;
  pe_complete_pct: number;
  provisional_stale_dates: string[];
  status: ProbeStatus;
  issues: string[];
  days: DailyDayCell[];
}

export interface DailyTimelinessPoint {
  trade_date: string;
  market: Market;
  market_close_time: string;
  t1_provisional_minutes: number | null;
  t2_final_minutes: number | null;
  ingested_at: string | null;
  sla_minutes: number;
  status: ProbeStatus;
  note: string | null;
}

export interface PlatformDatasetStatus {
  dataset: string;
  status: ProbeStatus;
  latest_trade_date: string | null;
  last_sync_at: string | null;
  quality_gate: string | null;
  rows_today: number | null;
  note: string | null;
}

export interface ProbeRunRecord {
  run_id: string;
  probe_type: ProbeType;
  market: Market | null;
  status: ProbeStatus;
  latency_ms: number;
  summary: string;
  issues: string[];
  is_demo: boolean;
  checked_at: string;
  payload: Record<string, unknown>;
}

export interface AlertRecord {
  id: string;
  alert_key: string;
  probe_type: ProbeType;
  market: Market | null;
  severity: AlertSeverity;
  status: AlertStatus;
  title: string;
  summary: string;
  issues: string[];
  feishu_sent: boolean;
  feishu_error: string | null;
  card_payload: Record<string, unknown>;
  created_at: string;
}

export interface DashboardSummary {
  availability_pct: number;
  p95_latency_ms: number;
  degraded_checks: number;
  failed_checks: number;
  daily_completeness_pct: number;
  pe_completeness_pct: number;
  latest_t2_minutes: number | null;
  active_alerts: number;
}

export interface DashboardSnapshot {
  generated_at: string;
  overall_status: ProbeStatus;
  mode: "live" | "demo";
  mode_reason: string;
  healthz_ok: boolean;
  healthz_latency_ms: number | null;
  healthz_checked_at: string | null;
  feishu_configured: boolean;
  markets: Market[];
  summary: DashboardSummary;
  quote_slots: TimeSlotSummary[];
  quote_checks: QuoteCheckItem[];
  call_auction_checks: CallAuctionCheckItem[];
  daily_completeness: DailySymbolCompleteness[];
  daily_timeliness: DailyTimelinessPoint[];
  platform_datasets: PlatformDatasetStatus[];
  alerts: AlertRecord[];
  recent_runs: ProbeRunRecord[];
}

export interface ProbeRunResponse {
  ok: boolean;
  mode: "live" | "demo";
  runs: ProbeRunRecord[];
  snapshot: DashboardSnapshot;
}

export interface TestFeishuResponse {
  ok: boolean;
  sent: boolean;
  dry_run: boolean;
  error: string | null;
  card_payload: Record<string, unknown>;
}

export type DashboardLoadState =
  | { kind: "loading" }
  | {
      kind: "ready";
      snapshot: DashboardSnapshot;
      refreshing: boolean;
      refreshError: string | null;
    }
  | { kind: "error"; message: string };

export type FeishuHeaderTone =
  | "red"
  | "orange"
  | "green"
  | "blue"
  | "grey";

export interface FeishuCardField {
  isShort: boolean;
  content: string;
}

export interface FeishuCardButton {
  label: string;
  url: string | null;
  style: "primary" | "danger" | "default";
}

export type FeishuCardElement =
  | { kind: "markdown"; content: string }
  | { kind: "div"; content: string | null; fields: FeishuCardField[] }
  | { kind: "hr" }
  | { kind: "note"; items: string[] }
  | { kind: "actions"; buttons: FeishuCardButton[] };

export interface FeishuCardPreviewModel {
  title: string;
  subtitle: string | null;
  tone: FeishuHeaderTone;
  elements: FeishuCardElement[];
}
