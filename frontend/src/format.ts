import type {
  AlertSeverity,
  AssetClass,
  DayCellStatus,
  Market,
  MarketFilter,
  ProbeStatus,
  ProbeType,
} from "./types";

export const MARKET_TABS: readonly { value: MarketFilter; label: string }[] = [
  { value: "ALL", label: "全部" },
  { value: "CN", label: "A股" },
  { value: "HK", label: "港股" },
  { value: "US", label: "美股" },
];

export const MARKET_LABEL: Record<Market, string> = {
  CN: "A股",
  HK: "港股",
  US: "美股",
};

export const STATUS_LABEL: Record<ProbeStatus, string> = {
  ok: "正常",
  degraded: "降级",
  failed: "异常",
};

export const DAY_CELL_LABEL: Record<DayCellStatus, string> = {
  ok: "完整",
  degraded: "降级",
  failed: "缺失",
  suspended: "停牌",
};

export const SEVERITY_LABEL: Record<AlertSeverity, string> = {
  p1: "P1 严重",
  p2: "P2 降级",
  recovery: "已恢复",
};

export const PROBE_TYPE_LABEL: Record<ProbeType, string> = {
  quote: "实时行情",
  call_auction: "集合竞价",
  daily_completeness: "日线完整度",
  daily_timeliness: "收盘时效",
  platform_status: "平台数据集",
};

export function quoteTypeLabel(quoteType: string | null): string {
  if (!quoteType) return "未知";
  const normalized = quoteType.toLowerCase();
  if (normalized === "realtime") return "实时";
  if (normalized === "delayed") return "延时";
  if (normalized === "eod") return "收盘 EOD";
  return quoteType;
}

export function quoteTypeTone(quoteType: string | null): "ok" | "degraded" | "neutral" {
  if (!quoteType) return "neutral";
  const normalized = quoteType.toLowerCase();
  if (normalized === "realtime") return "ok";
  if (normalized === "delayed" || normalized === "eod") return "degraded";
  return "neutral";
}

export function finalityLabel(finality: string | null): string {
  if (!finality) return "--";
  const normalized = finality.toLowerCase();
  if (normalized === "final") return "终态 Final";
  if (normalized === "provisional") return "暂定 Provisional";
  return finality;
}

export function formatPrice(
  value: number | null,
  assetClass?: AssetClass
): string {
  if (value === null || !Number.isFinite(value)) return "--";
  const digits = assetClass === "etf" ? 3 : 2;
  return value.toLocaleString("zh-CN", {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
}

export function formatPct(value: number | null, digits = 1): string {
  if (value === null || !Number.isFinite(value)) return "--";
  return `${value.toFixed(digits)}%`;
}

export function formatSignedPct(value: number | null, digits = 2): string {
  if (value === null || !Number.isFinite(value)) return "--";
  const sign = value > 0 ? "+" : "";
  return `${sign}${value.toFixed(digits)}%`;
}

export function formatLatency(ms: number | null): string {
  if (ms === null || !Number.isFinite(ms)) return "--";
  return `${Math.round(ms).toLocaleString("zh-CN")} ms`;
}

export function formatMinutes(minutes: number | null): string {
  if (minutes === null || !Number.isFinite(minutes)) return "--";
  const rounded = Number.isInteger(minutes) ? minutes.toString() : minutes.toFixed(1);
  return `${rounded} 分钟`;
}

export function formatMinutesCompact(minutes: number | null): string {
  if (minutes === null || !Number.isFinite(minutes)) return "--";
  const rounded = Number.isInteger(minutes) ? minutes.toString() : minutes.toFixed(1);
  return `${rounded}m`;
}

export function formatVolume(volume: number | null): string {
  if (volume === null || !Number.isFinite(volume)) return "--";
  const abs = Math.abs(volume);
  if (abs >= 1e8) return `${(volume / 1e8).toFixed(2)}亿`;
  if (abs >= 1e4) return `${(volume / 1e4).toFixed(1)}万`;
  return Math.round(volume).toLocaleString("zh-CN");
}

export function formatInteger(value: number | null): string {
  if (value === null || !Number.isFinite(value)) return "--";
  return Math.round(value).toLocaleString("zh-CN");
}

export function formatTimestamp(value: string | null): string {
  if (!value) return "--";
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) {
    return value;
  }
  const month = String(parsed.getMonth() + 1).padStart(2, "0");
  const day = String(parsed.getDate()).padStart(2, "0");
  const hours = String(parsed.getHours()).padStart(2, "0");
  const mins = String(parsed.getMinutes()).padStart(2, "0");
  const secs = String(parsed.getSeconds()).padStart(2, "0");
  return `${month}-${day} ${hours}:${mins}:${secs}`;
}

export function formatTimeOnly(value: string | null): string {
  if (!value) return "--";
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) {
    const match = /(\d{2}:\d{2}(?::\d{2})?)/.exec(value);
    return match?.[1] ?? value;
  }
  const hours = String(parsed.getHours()).padStart(2, "0");
  const mins = String(parsed.getMinutes()).padStart(2, "0");
  const secs = String(parsed.getSeconds()).padStart(2, "0");
  return `${hours}:${mins}:${secs}`;
}

export function formatDateShort(dateStr: string): string {
  if (dateStr.length >= 10 && dateStr[4] === "-" && dateStr[7] === "-") {
    return dateStr.slice(5, 10);
  }
  return dateStr;
}

export function formatLocalUtcOffset(date = new Date()): string {
  const offsetMinutes = -date.getTimezoneOffset();
  const sign = offsetMinutes >= 0 ? "+" : "-";
  const absMins = Math.abs(offsetMinutes);
  const hours = Math.floor(absMins / 60);
  const mins = absMins % 60;
  return mins === 0
    ? `UTC${sign}${hours}`
    : `UTC${sign}${hours}:${String(mins).padStart(2, "0")}`;
}

export function diffSeverity(diffPct: number | null, limitPct: number): "ok" | "degraded" | "failed" {
  if (diffPct === null || !Number.isFinite(diffPct)) return "ok";
  const abs = Math.abs(diffPct);
  if (abs > limitPct * 2) return "failed";
  if (abs > limitPct) return "degraded";
  return "ok";
}
