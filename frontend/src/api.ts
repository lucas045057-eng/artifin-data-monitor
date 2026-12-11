import type {
  AlertRecord,
  AlertSeverity,
  AlertStatus,
  AssetClass,
  CallAuctionCheckItem,
  DailyDayCell,
  DailySymbolCompleteness,
  DailyTimelinessPoint,
  DashboardSnapshot,
  DashboardSummary,
  DayCellStatus,
  FeishuCardButton,
  FeishuCardElement,
  FeishuCardField,
  FeishuCardPreviewModel,
  FeishuHeaderTone,
  Market,
  MarketFilter,
  PlatformDatasetStatus,
  ProbeRunRecord,
  ProbeRunResponse,
  ProbeStatus,
  ProbeType,
  QuoteCheckItem,
  TestFeishuResponse,
  TimeSlotSummary,
} from "./types";

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function readString(obj: Record<string, unknown>, key: string, fallback = ""): string {
  const val = obj[key];
  return typeof val === "string" ? val : fallback;
}

function readNullableString(obj: Record<string, unknown>, key: string): string | null {
  const val = obj[key];
  return typeof val === "string" ? val : null;
}

function readNumber(obj: Record<string, unknown>, key: string, fallback = 0): number {
  const val = obj[key];
  return typeof val === "number" && Number.isFinite(val) ? val : fallback;
}

function readNullableNumber(obj: Record<string, unknown>, key: string): number | null {
  const val = obj[key];
  return typeof val === "number" && Number.isFinite(val) ? val : null;
}

function readBoolean(obj: Record<string, unknown>, key: string, fallback = false): boolean {
  const val = obj[key];
  return typeof val === "boolean" ? val : fallback;
}

function readStringArray(obj: Record<string, unknown>, key: string): string[] {
  const val = obj[key];
  if (!Array.isArray(val)) return [];
  return val.filter((item): item is string => typeof item === "string");
}

function readRecord(obj: Record<string, unknown>, key: string): Record<string, unknown> {
  const val = obj[key];
  return isRecord(val) ? val : {};
}

function parseMarket(value: unknown): Market {
  if (value === "CN" || value === "HK" || value === "US") return value;
  return "CN";
}

function parseNullableMarket(value: unknown): Market | null {
  if (value === "CN" || value === "HK" || value === "US") return value;
  return null;
}

function parseProbeStatus(value: unknown): ProbeStatus {
  if (value === "ok" || value === "degraded" || value === "failed") return value;
  return "degraded";
}

function parseDayCellStatus(value: unknown): DayCellStatus {
  if (
    value === "ok" ||
    value === "degraded" ||
    value === "failed" ||
    value === "suspended"
  ) {
    return value;
  }
  return "degraded";
}

function parseProbeType(value: unknown): ProbeType {
  if (
    value === "quote" ||
    value === "call_auction" ||
    value === "daily_completeness" ||
    value === "daily_timeliness" ||
    value === "platform_status"
  ) {
    return value;
  }
  return "quote";
}

function parseAlertSeverity(value: unknown): AlertSeverity {
  if (value === "p1" || value === "p2" || value === "recovery") return value;
  return "p2";
}

function parseAlertStatus(value: unknown): AlertStatus {
  return value === "resolved" ? "resolved" : "firing";
}

function parseAssetClass(value: unknown): AssetClass {
  if (
    value === "equity_profitable" ||
    value === "equity_loss_possible" ||
    value === "etf" ||
    value === "index"
  ) {
    return value;
  }
  return "equity_profitable";
}

function parseArray<T>(raw: unknown, parser: (item: Record<string, unknown>) => T): T[] {
  if (!Array.isArray(raw)) return [];
  const items: T[] = [];
  for (const entry of raw) {
    if (isRecord(entry)) {
      items.push(parser(entry));
    }
  }
  return items;
}

function parseTimeSlot(obj: Record<string, unknown>): TimeSlotSummary {
  return {
    slot_id: readString(obj, "slot_id"),
    label: readString(obj, "label"),
    market: parseMarket(obj["market"]),
    window: readString(obj, "window"),
    status: parseProbeStatus(obj["status"]),
    availability_pct: readNumber(obj, "availability_pct"),
    p95_latency_ms: readNumber(obj, "p95_latency_ms"),
    degraded_count: readNumber(obj, "degraded_count"),
    sample_count: readNumber(obj, "sample_count"),
    last_checked_at: readString(obj, "last_checked_at"),
  };
}

function parseQuoteCheck(obj: Record<string, unknown>): QuoteCheckItem {
  return {
    symbol: readString(obj, "symbol"),
    name: readString(obj, "name"),
    market: parseMarket(obj["market"]),
    asset_class: parseAssetClass(obj["asset_class"]),
    status: parseProbeStatus(obj["status"]),
    time_slot: readString(obj, "time_slot"),
    http_status: readNullableNumber(obj, "http_status"),
    latency_ms: readNullableNumber(obj, "latency_ms"),
    price: readNullableNumber(obj, "price"),
    open_price: readNullableNumber(obj, "open_price"),
    prev_close: readNullableNumber(obj, "prev_close"),
    ref_price: readNullableNumber(obj, "ref_price"),
    ref_open: readNullableNumber(obj, "ref_open"),
    ref_source: readNullableString(obj, "ref_source"),
    price_diff_pct: readNullableNumber(obj, "price_diff_pct"),
    open_diff_pct: readNullableNumber(obj, "open_diff_pct"),
    quote_type: readNullableString(obj, "quote_type"),
    finality: readNullableString(obj, "finality"),
    market_session: readNullableString(obj, "market_session"),
    fallback_reason: readNullableString(obj, "fallback_reason"),
    delay_minutes: readNullableNumber(obj, "delay_minutes"),
    as_of: readNullableString(obj, "as_of"),
    issues: readStringArray(obj, "issues"),
    checked_at: readString(obj, "checked_at"),
  };
}

function parseCallAuction(obj: Record<string, unknown>): CallAuctionCheckItem {
  return {
    symbol: readString(obj, "symbol"),
    name: readString(obj, "name"),
    trade_date: readString(obj, "trade_date"),
    auction_session: readNullableString(obj, "auction_session"),
    indicative_price: readNullableNumber(obj, "indicative_price"),
    matched_volume: readNullableNumber(obj, "matched_volume"),
    official_open: readNullableNumber(obj, "official_open"),
    ref_open: readNullableNumber(obj, "ref_open"),
    diff_vs_open_pct: readNullableNumber(obj, "diff_vs_open_pct"),
    diff_vs_ref_pct: readNullableNumber(obj, "diff_vs_ref_pct"),
    source_event_time: readNullableString(obj, "source_event_time"),
    observed_at: readNullableString(obj, "observed_at"),
    status: parseProbeStatus(obj["status"]),
    issues: readStringArray(obj, "issues"),
  };
}

function parseDayCell(obj: Record<string, unknown>): DailyDayCell {
  return {
    trade_date: readString(obj, "trade_date"),
    status: parseDayCellStatus(obj["status"]),
    finality: readNullableString(obj, "finality"),
    missing_fields: readStringArray(obj, "missing_fields"),
    issue_summary: readNullableString(obj, "issue_summary"),
  };
}

function parseDailyCompleteness(obj: Record<string, unknown>): DailySymbolCompleteness {
  return {
    symbol: readString(obj, "symbol"),
    name: readString(obj, "name"),
    market: parseMarket(obj["market"]),
    asset_class: parseAssetClass(obj["asset_class"]),
    expected_days: readNumber(obj, "expected_days"),
    present_days: readNumber(obj, "present_days"),
    missing_dates: readStringArray(obj, "missing_dates"),
    open_complete_pct: readNumber(obj, "open_complete_pct"),
    close_complete_pct: readNumber(obj, "close_complete_pct"),
    pe_complete_pct: readNumber(obj, "pe_complete_pct"),
    provisional_stale_dates: readStringArray(obj, "provisional_stale_dates"),
    status: parseProbeStatus(obj["status"]),
    issues: readStringArray(obj, "issues"),
    days: parseArray(obj["days"], parseDayCell),
  };
}

function parseDailyTimeliness(obj: Record<string, unknown>): DailyTimelinessPoint {
  return {
    trade_date: readString(obj, "trade_date"),
    market: parseMarket(obj["market"]),
    market_close_time: readString(obj, "market_close_time"),
    t1_provisional_minutes: readNullableNumber(obj, "t1_provisional_minutes"),
    t2_final_minutes: readNullableNumber(obj, "t2_final_minutes"),
    ingested_at: readNullableString(obj, "ingested_at"),
    sla_minutes: readNumber(obj, "sla_minutes", 90),
    status: parseProbeStatus(obj["status"]),
    note: readNullableString(obj, "note"),
  };
}

function parsePlatformDataset(obj: Record<string, unknown>): PlatformDatasetStatus {
  return {
    dataset: readString(obj, "dataset"),
    status: parseProbeStatus(obj["status"]),
    latest_trade_date: readNullableString(obj, "latest_trade_date"),
    last_sync_at: readNullableString(obj, "last_sync_at"),
    quality_gate: readNullableString(obj, "quality_gate"),
    rows_today: readNullableNumber(obj, "rows_today"),
    note: readNullableString(obj, "note"),
  };
}

function parseProbeRun(obj: Record<string, unknown>): ProbeRunRecord {
  return {
    run_id: readString(obj, "run_id"),
    probe_type: parseProbeType(obj["probe_type"]),
    market: parseNullableMarket(obj["market"]),
    status: parseProbeStatus(obj["status"]),
    latency_ms: readNumber(obj, "latency_ms"),
    summary: readString(obj, "summary"),
    issues: readStringArray(obj, "issues"),
    is_demo: readBoolean(obj, "is_demo"),
    checked_at: readString(obj, "checked_at"),
    payload: readRecord(obj, "payload"),
  };
}

function parseAlert(obj: Record<string, unknown>): AlertRecord {
  return {
    id: readString(obj, "id"),
    alert_key: readString(obj, "alert_key"),
    probe_type: parseProbeType(obj["probe_type"]),
    market: parseNullableMarket(obj["market"]),
    severity: parseAlertSeverity(obj["severity"]),
    status: parseAlertStatus(obj["status"]),
    title: readString(obj, "title"),
    summary: readString(obj, "summary"),
    issues: readStringArray(obj, "issues"),
    feishu_sent: readBoolean(obj, "feishu_sent"),
    feishu_error: readNullableString(obj, "feishu_error"),
    card_payload: readRecord(obj, "card_payload"),
    created_at: readString(obj, "created_at"),
  };
}

function parseSummary(raw: unknown): DashboardSummary {
  const obj = isRecord(raw) ? raw : {};
  return {
    availability_pct: readNumber(obj, "availability_pct"),
    p95_latency_ms: readNumber(obj, "p95_latency_ms"),
    degraded_checks: readNumber(obj, "degraded_checks"),
    failed_checks: readNumber(obj, "failed_checks"),
    daily_completeness_pct: readNumber(obj, "daily_completeness_pct"),
    pe_completeness_pct: readNumber(obj, "pe_completeness_pct"),
    latest_t2_minutes: readNullableNumber(obj, "latest_t2_minutes"),
    active_alerts: readNumber(obj, "active_alerts"),
  };
}

export function parseDashboardSnapshot(raw: unknown): DashboardSnapshot {
  if (!isRecord(raw)) {
    throw new Error("看板响应格式无效");
  }
  const marketsRaw = raw["markets"];
  const markets: Market[] = Array.isArray(marketsRaw)
    ? marketsRaw.filter(
        (m): m is Market => m === "CN" || m === "HK" || m === "US"
      )
    : ["CN", "HK", "US"];

  return {
    generated_at: readString(raw, "generated_at"),
    overall_status: parseProbeStatus(raw["overall_status"]),
    mode: raw["mode"] === "live" ? "live" : "demo",
    mode_reason: readString(raw, "mode_reason"),
    healthz_ok: readBoolean(raw, "healthz_ok"),
    healthz_latency_ms: readNullableNumber(raw, "healthz_latency_ms"),
    healthz_checked_at: readNullableString(raw, "healthz_checked_at"),
    feishu_configured: readBoolean(raw, "feishu_configured"),
    markets,
    summary: parseSummary(raw["summary"]),
    quote_slots: parseArray(raw["quote_slots"], parseTimeSlot),
    quote_checks: parseArray(raw["quote_checks"], parseQuoteCheck),
    call_auction_checks: parseArray(raw["call_auction_checks"], parseCallAuction),
    daily_completeness: parseArray(raw["daily_completeness"], parseDailyCompleteness),
    daily_timeliness: parseArray(raw["daily_timeliness"], parseDailyTimeliness),
    platform_datasets: parseArray(raw["platform_datasets"], parsePlatformDataset),
    alerts: parseArray(raw["alerts"], parseAlert),
    recent_runs: parseArray(raw["recent_runs"], parseProbeRun),
  };
}

function parseProbeRunResponse(raw: unknown): ProbeRunResponse {
  if (!isRecord(raw)) {
    throw new Error("复测接口响应格式无效");
  }
  return {
    ok: readBoolean(raw, "ok", true),
    mode: raw["mode"] === "live" ? "live" : "demo",
    runs: parseArray(raw["runs"], parseProbeRun),
    snapshot: parseDashboardSnapshot(raw["snapshot"]),
  };
}

function parseTestFeishuResponse(raw: unknown): TestFeishuResponse {
  if (!isRecord(raw)) {
    throw new Error("飞书测试接口响应格式无效");
  }
  return {
    ok: readBoolean(raw, "ok"),
    sent: readBoolean(raw, "sent"),
    dry_run: readBoolean(raw, "dry_run"),
    error: readNullableString(raw, "error"),
    card_payload: readRecord(raw, "card_payload"),
  };
}

async function requestJson(
  url: string,
  init?: RequestInit
): Promise<unknown> {
  let response: Response;
  try {
    response = await fetch(url, {
      ...init,
      headers: {
        Accept: "application/json",
        ...(init?.body ? { "Content-Type": "application/json" } : {}),
        ...init?.headers,
      },
    });
  } catch (err: unknown) {
    if (err instanceof DOMException && err.name === "AbortError") {
      throw err;
    }
    throw new Error("无法连接监测服务，请确认后端已启动");
  }

  let data: unknown;
  try {
    data = await response.json();
  } catch {
    throw new Error(`服务返回非 JSON 响应 (HTTP ${response.status})`);
  }

  if (!response.ok) {
    const detail =
      isRecord(data) && typeof data["detail"] === "string"
        ? data["detail"]
        : `HTTP ${response.status}`;
    throw new Error(`请求失败: ${detail}`);
  }
  return data;
}

export async function fetchDashboard(
  market: MarketFilter,
  signal?: AbortSignal
): Promise<DashboardSnapshot> {
  const params = new URLSearchParams({ market });
  const raw = await requestJson(`/api/dashboard?${params.toString()}`, {
    signal,
  });
  return parseDashboardSnapshot(raw);
}

export async function runProbes(market: MarketFilter): Promise<ProbeRunResponse> {
  const raw = await requestJson("/api/probes/run", {
    method: "POST",
    body: JSON.stringify({ probe_type: "all", market, notify: false }),
  });
  return parseProbeRunResponse(raw);
}

export async function testFeishuAlert(
  dryRun = false
): Promise<TestFeishuResponse> {
  const raw = await requestJson("/api/alerts/test-feishu", {
    method: "POST",
    body: JSON.stringify({ dry_run: dryRun }),
  });
  return parseTestFeishuResponse(raw);
}

export async function fetchRuntimeConfig(
  signal?: AbortSignal
): Promise<Record<string, unknown>> {
  const raw = await requestJson("/api/config", { signal });
  return isRecord(raw) ? raw : {};
}

function mapFeishuHeaderTone(template: string): FeishuHeaderTone {
  const normalized = template.toLowerCase();
  if (normalized === "red" || normalized === "carmine") return "red";
  if (normalized === "orange" || normalized === "yellow") return "orange";
  if (normalized === "green" || normalized === "turquoise") return "green";
  if (normalized === "grey" || normalized === "gray") return "grey";
  return "blue";
}

function extractTextContent(node: unknown): string {
  if (typeof node === "string") return node;
  if (!isRecord(node)) return "";
  if (typeof node["content"] === "string") return node["content"];
  if (isRecord(node["text"]) && typeof node["text"]["content"] === "string") {
    return node["text"]["content"];
  }
  return "";
}

function parseFeishuElement(raw: unknown): FeishuCardElement | null {
  if (!isRecord(raw)) return null;
  const tag = readString(raw, "tag");

  if (tag === "hr") {
    return { kind: "hr" };
  }

  if (tag === "markdown") {
    const content = readString(raw, "content");
    return content ? { kind: "markdown", content } : null;
  }

  if (tag === "div") {
    const textContent = extractTextContent(raw["text"]);
    const fieldsRaw = raw["fields"];
    const fields: FeishuCardField[] = [];
    if (Array.isArray(fieldsRaw)) {
      for (const field of fieldsRaw) {
        if (!isRecord(field)) continue;
        const content = extractTextContent(field["text"]);
        if (content) {
          fields.push({
            isShort: readBoolean(field, "is_short", true),
            content,
          });
        }
      }
    }
    if (!textContent && fields.length === 0) return null;
    return {
      kind: "div",
      content: textContent || null,
      fields,
    };
  }

  if (tag === "note") {
    const itemsRaw = raw["elements"];
    const items: string[] = [];
    if (Array.isArray(itemsRaw)) {
      for (const item of itemsRaw) {
        const text = extractTextContent(item);
        if (text) items.push(text);
      }
    }
    return items.length > 0 ? { kind: "note", items } : null;
  }

  if (tag === "action") {
    const actionsRaw = raw["actions"];
    const buttons: FeishuCardButton[] = [];
    if (Array.isArray(actionsRaw)) {
      for (const action of actionsRaw) {
        if (!isRecord(action)) continue;
        const label = extractTextContent(action["text"]);
        if (!label) continue;
        const multiUrl = isRecord(action["multi_url"]) ? action["multi_url"] : null;
        const url =
          readNullableString(action, "url") ??
          (multiUrl ? readNullableString(multiUrl, "url") : null);
        const typeRaw = readString(action, "type");
        const style: FeishuCardButton["style"] =
          typeRaw === "primary"
            ? "primary"
            : typeRaw === "danger"
              ? "danger"
              : "default";
        buttons.push({ label, url, style });
      }
    }
    return buttons.length > 0 ? { kind: "actions", buttons } : null;
  }

  if (tag === "column_set" && Array.isArray(raw["columns"])) {
    const fields: FeishuCardField[] = [];
    for (const col of raw["columns"]) {
      if (!isRecord(col) || !Array.isArray(col["elements"])) continue;
      const lines = col["elements"]
        .map((el) => extractTextContent(el))
        .filter((s) => s.length > 0);
      if (lines.length > 0) {
        fields.push({ isShort: true, content: lines.join("\n") });
      }
    }
    if (fields.length > 0) {
      return { kind: "div", content: null, fields };
    }
  }

  return null;
}

export function parseFeishuCard(
  payload: Record<string, unknown>,
  fallbackTitle: string
): FeishuCardPreviewModel {
  const card = isRecord(payload["card"]) ? payload["card"] : payload;
  const header = isRecord(card["header"]) ? card["header"] : null;
  const title =
    (header ? extractTextContent(header["title"]) : "") || fallbackTitle;
  const subtitle = header ? extractTextContent(header["subtitle"]) || null : null;
  const template = header ? readString(header, "template", "blue") : "blue";
  const body = isRecord(card["body"]) ? card["body"] : null;
  const rawElements = Array.isArray(card["elements"])
    ? card["elements"]
    : body && Array.isArray(body["elements"])
      ? body["elements"]
      : [];

  const elements: FeishuCardElement[] = [];
  for (const item of rawElements) {
    const parsed = parseFeishuElement(item);
    if (parsed) elements.push(parsed);
  }

  return {
    title,
    subtitle,
    tone: mapFeishuHeaderTone(template),
    elements,
  };
}
