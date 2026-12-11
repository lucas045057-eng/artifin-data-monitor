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

export function refSourceLabel(source: string | null): string {
  if (!source) return "参考价";
  const norm = source.toLowerCase();
  if (norm === "tencent+eastmoney+sina") return "三源(腾讯+东财+新浪)";
  if (norm === "tencent+eastmoney") return "双源(腾讯+东财)";
  if (norm === "eastmoney+tencent") return "双源(东财+腾讯)";
  if (norm === "tencent+sina") return "双源(腾讯+新浪)";
  if (norm === "eastmoney+sina") return "双源(东财+新浪)";
  if (norm === "eastmoney") return "东方财富";
  if (norm === "tencent") return "腾讯财经";
  if (norm === "sina") return "新浪财经";
  return source;
}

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

export interface IssueTag {
  label: string;
  tone: "failed" | "degraded";
}

function formatStaleDurationFromSeconds(seconds: number): string {
  const mins = Math.round(seconds / 60);
  if (mins >= 24 * 60) {
    return `${(mins / (24 * 60)).toFixed(1)} 天`;
  }
  if (mins >= 60) {
    return `${(mins / 60).toFixed(1)} 小时`;
  }
  return `${mins} 分钟`;
}

export function formatDurationHours(hours: number): string {
  if (!Number.isFinite(hours)) return "--";
  if (hours >= 48) {
    return `${(hours / 24).toFixed(1)} 天`;
  }
  return `${hours.toFixed(1)} 小时`;
}

export function summarizeIssues(issues: string[]): {
  tags: IssueTag[];
  primary: string;
} {
  const tags: IssueTag[] = [];
  const seen = new Set<string>();
  const hasAsOfStale = issues.some((msg) => msg.includes("行情时间戳过旧"));

  const pushTag = (label: string, tone: "failed" | "degraded") => {
    if (seen.has(label)) return;
    seen.add(label);
    tags.push({ label, tone });
  };

  for (const raw of issues) {
    const msg = raw.trim();
    if (!msg) continue;

    if (msg.includes("quote_type=eod")) {
      pushTag("回退收盘价(EOD)", "degraded");
      continue;
    }
    if (msg.includes("quote_type=delayed")) {
      pushTag("静默降级(延时)", "degraded");
      continue;
    }
    if (msg.startsWith("已触发兜底回退")) {
      if (msg.includes("NO_TRADE_YET")) {
        pushTag("兜底: 尚未成交", "degraded");
      } else {
        const reason = msg.split("：")[1]?.trim() ?? "";
        const shortReason =
          reason.length > 16 ? `${reason.slice(0, 15)}…` : reason;
        pushTag(shortReason ? `兜底: ${shortReason}` : "已触发兜底回退", "degraded");
      }
      continue;
    }
    const priceDiffMatch = /最新价偏差\s*([+-]?[\d.]+%)(?:\s*>\s*([\d.]+)%)?/.exec(msg);
    if (priceDiffMatch) {
      const pctStr = priceDiffMatch[1] ?? "";
      const limitStr = priceDiffMatch[2];
      const absVal = Math.abs(Number.parseFloat(pctStr));
      const limitVal = limitStr ? Number.parseFloat(limitStr) : 0.15;
      const tone: "failed" | "degraded" =
        limitVal >= 0.25 || absVal > 0.3 ? "failed" : "degraded";
      pushTag(`现价偏差 ${pctStr}`, tone);
      continue;
    }
    const openDiffMatch = /开盘价偏差\s*([+-]?[\d.]+%)(?:\s*>\s*([\d.]+)%)?/.exec(msg);
    if (openDiffMatch) {
      const pctStr = openDiffMatch[1] ?? "";
      const limitStr = openDiffMatch[2];
      const absVal = Math.abs(Number.parseFloat(pctStr));
      const limitVal = limitStr ? Number.parseFloat(limitStr) : 0.1;
      const tone: "failed" | "degraded" =
        limitVal >= 0.18 || absVal > 0.2 ? "failed" : "degraded";
      pushTag(`开盘偏差 ${pctStr}`, tone);
      continue;
    }
    const staleSecMatch = /行情时间戳过旧：as_of 已滞后\s*(\d+)\s*秒/.exec(msg);
    if (staleSecMatch) {
      const sec = Number.parseInt(staleSecMatch[1] ?? "0", 10);
      pushTag(`数据滞后 ${formatStaleDurationFromSeconds(sec)}`, "degraded");
      continue;
    }
    if (msg.startsWith("行情延迟")) {
      if (hasAsOfStale) continue;
      pushTag(msg, "degraded");
      continue;
    }
    const latencyMatch = /请求延迟偏慢：(\d+)ms/.exec(msg);
    if (latencyMatch) {
      pushTag(`响应慢 ${latencyMatch[1]}ms`, "degraded");
      continue;
    }
    if (msg.includes("开盘价缺失或非正数")) {
      pushTag("开盘价缺失", "failed");
      continue;
    }
    if (msg.includes("最新价缺失或非正数")) {
      pushTag("最新价缺失", "failed");
      continue;
    }
    if (/缺失.*集合竞价数据/.test(msg)) {
      pushTag("缺失当日竞价", "failed");
      continue;
    }
    const auctionOpenMatch = /竞价参考价与正式开盘价偏差\s*([+-]?[\d.]+%)(?:\s*>\s*([\d.]+)%)?/.exec(msg);
    if (auctionOpenMatch) {
      const pctStr = auctionOpenMatch[1] ?? "";
      const limitStr = auctionOpenMatch[2];
      const absVal = Math.abs(Number.parseFloat(pctStr));
      const limitVal = limitStr ? Number.parseFloat(limitStr) : 0.1;
      const tone: "failed" | "degraded" =
        limitVal >= 0.18 || absVal > 0.2 ? "failed" : "degraded";
      pushTag(`竞价偏差 ${pctStr}`, tone);
      if (msg.includes("早于 09:25:00 撮合定格")) {
        pushTag("09:24提前截断", "degraded");
      }
      continue;
    }
    const auctionRefMatch = /竞价参考价与基准开盘价偏差\s*([+-]?[\d.]+%)/.exec(msg);
    if (auctionRefMatch) {
      const pctStr = auctionRefMatch[1] ?? "";
      const absVal = Math.abs(Number.parseFloat(pctStr));
      pushTag(`vs基准 ${pctStr}`, absVal > 0.2 ? "failed" : "degraded");
      continue;
    }
    const peMissingMatch = /有\s*(\d+)\s*个交易日缺失\s*PE（完整率\s*([\d.]+)%）/.exec(msg);
    if (peMissingMatch) {
      const days = peMissingMatch[1] ?? "";
      const pctNum = Number.parseFloat(peMissingMatch[2] ?? "0");
      pushTag(
        `缺PE ${days}天 (${peMissingMatch[2]}%)`,
        pctNum < 80 ? "failed" : "degraded"
      );
      continue;
    }
    const barMissingMatch = /缺失\s*(\d+)\s*个交易日日线/.exec(msg);
    if (barMissingMatch) {
      pushTag(`缺日线 ${barMissingMatch[1]}天`, "failed");
      continue;
    }
    const ohlcBadMatch = /有\s*(\d+)\s*个交易日\s*OHLC\s*不完整/.exec(msg);
    if (ohlcBadMatch) {
      pushTag(`OHLC残缺 ${ohlcBadMatch[1]}天`, "failed");
      continue;
    }
    const qualityFlagMatch = /有\s*(\d+)\s*个交易日存在质量标记异常(?:（上游返回\s*quality_flag=([^）]+)）)?/.exec(msg);
    if (qualityFlagMatch) {
      const days = qualityFlagMatch[1] ?? "";
      const rawFlag = qualityFlagMatch[2]?.trim();
      pushTag(
        rawFlag ? `上游标记 ${rawFlag} · ${days}天` : `质量异常 ${days}天`,
        "degraded"
      );
      continue;
    }
    const t2SevereMatch = /终版严重超时：([\d.]+)\s*分钟/.exec(msg);
    if (t2SevereMatch) {
      pushTag(`T2严重超时 ${t2SevereMatch[1]}m`, "failed");
      if (msg.includes("疑似次日回补覆盖")) {
        pushTag("疑似回补", "degraded");
      }
      continue;
    }
    const t2WarnMatch = /终版落地超时：([\d.]+)\s*分钟/.exec(msg);
    if (t2WarnMatch) {
      pushTag(`T2超时 ${t2WarnMatch[1]}m`, "degraded");
      continue;
    }
    const dsStaleMatch = /数据陈旧\s*([\d.]+)h/.exec(msg);
    if (dsStaleMatch) {
      const hrs = Number.parseFloat(dsStaleMatch[1] ?? "0");
      pushTag(`陈旧 ${formatDurationHours(hrs)}`, "degraded");
      continue;
    }
    if (msg.includes("高低价倒挂")) {
      pushTag("高低价倒挂", "failed");
      continue;
    }
    if (msg.includes("最新价越界")) {
      pushTag("最新价越界", "failed");
      continue;
    }
    if (msg.includes("开盘价越界")) {
      pushTag("开盘价越界", "failed");
      continue;
    }
    const jumpMatch = /单日涨跌极端跳变\s*([\d.]+%)/.exec(msg);
    if (jumpMatch) {
      pushTag(`极端跳变 ${jumpMatch[1]}`, "failed");
      continue;
    }
    if (msg.includes("上游标记数据陈旧")) {
      pushTag("上游标记陈旧", "degraded");
      continue;
    }
    const lagRefMatch = /相对外部基准滞后\s*(\d+)\s*秒/.exec(msg);
    if (lagRefMatch) {
      const sec = Number.parseInt(lagRefMatch[1] ?? "0", 10);
      pushTag(`较基准滞后 ${formatStaleDurationFromSeconds(sec)}`, "degraded");
      continue;
    }
    if (msg.startsWith("存在重复交易日记录")) {
      pushTag("重复交易日", "degraded");
      continue;
    }
    if (msg.startsWith("存在未来交易日脏数据")) {
      pushTag("未来交易日", "failed");
      continue;
    }
    const frozenMatch = /连续\s*(\d+)\s*个交易日零成交且价格冻结/.exec(msg);
    if (frozenMatch) {
      pushTag(`连续${frozenMatch[1]}天价格冻结`, "degraded");
      continue;
    }
    if (msg.includes("终版写入时间早于收盘时间")) {
      pushTag("写入早于收盘", "degraded");
      continue;
    }
    if (msg.includes("成交量或成交额为负")) {
      pushTag("负成交量/额", "failed");
      continue;
    }

    const fallback = msg.length > 24 ? `${msg.slice(0, 23)}…` : msg;
    const looksSevere =
      msg.includes("失败") || msg.includes("缺失") || msg.includes("异常");
    pushTag(fallback, looksSevere ? "failed" : "degraded");
  }

  return {
    tags,
    primary: tags
      .slice(0, 2)
      .map((t) => t.label)
      .join(" · "),
  };
}
