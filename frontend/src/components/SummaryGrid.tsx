import { formatLatency, formatMinutes, formatPct } from "../format";
import type { DashboardSummary } from "../types";

interface SummaryGridProps {
  summary: DashboardSummary;
  feishuConfigured: boolean;
  slaMinutes?: number;
}

export function SummaryGrid({
  summary,
  feishuConfigured,
  slaMinutes = 90,
}: SummaryGridProps) {
  const availTone =
    summary.failed_checks > 0 || summary.availability_pct < 95
      ? "failed"
      : summary.degraded_checks > 0 || summary.availability_pct < 99
        ? "degraded"
        : "ok";

  const dailyTone =
    summary.daily_completeness_pct < 95
      ? "failed"
      : summary.daily_completeness_pct < 98 || summary.pe_completeness_pct < 95
        ? "degraded"
        : "ok";

  const t2Tone =
    summary.latest_t2_minutes === null
      ? "neutral"
      : summary.latest_t2_minutes > slaMinutes * 1.5
        ? "failed"
        : summary.latest_t2_minutes > slaMinutes
          ? "degraded"
          : "ok";

  const alertTone = summary.active_alerts > 0 ? "failed" : "ok";

  return (
    <section className="kpi-grid" aria-label="核心监测指标">
      <article className={`kpi-cell kpi-tone-${availTone}`}>
        <div className="kpi-label">行情可用率</div>
        <div className="kpi-value num">{formatPct(summary.availability_pct)}</div>
        <div className="kpi-sub num">
          <span>P95 {formatLatency(summary.p95_latency_ms)}</span>
          {(summary.degraded_checks > 0 || summary.failed_checks > 0) && (
            <span className="kpi-issue-inline">
              {summary.failed_checks > 0 ? `异常 ${summary.failed_checks}` : ""}
              {summary.failed_checks > 0 && summary.degraded_checks > 0 ? " / " : ""}
              {summary.degraded_checks > 0 ? `降级 ${summary.degraded_checks}` : ""}
            </span>
          )}
        </div>
      </article>

      <article className={`kpi-cell kpi-tone-${dailyTone}`}>
        <div className="kpi-label">日线 30 天完整率</div>
        <div className="kpi-value num">
          {formatPct(summary.daily_completeness_pct)}
        </div>
        <div className="kpi-sub num">
          <span>PE 完整率 {formatPct(summary.pe_completeness_pct)}</span>
        </div>
      </article>

      <article className={`kpi-cell kpi-tone-${t2Tone}`}>
        <div className="kpi-label">收盘落库耗时 T2</div>
        <div className="kpi-value num">
          {formatMinutes(summary.latest_t2_minutes)}
        </div>
        <div className="kpi-sub">
          <span>最新终态数据落库耗时</span>
        </div>
      </article>

      <article className={`kpi-cell kpi-tone-${alertTone}`}>
        <div className="kpi-label">活跃告警数</div>
        <div className="kpi-value num">{summary.active_alerts}</div>
        <div className="kpi-sub">
          <span>{feishuConfigured ? "飞书通知已配置" : "飞书通知未配置"}</span>
        </div>
      </article>
    </section>
  );
}
