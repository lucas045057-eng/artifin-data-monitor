import { useState } from "react";
import { testFeishuAlert } from "../api";
import {
  MARKET_LABEL,
  STATUS_LABEL,
  formatLatency,
  formatMinutes,
  formatPct,
  formatSignedPct,
} from "../format";
import type {
  DailyTimelinessPoint,
  DashboardSnapshot,
  Market,
  MarketFilter,
  ProbeStatus,
  TestFeishuResponse,
} from "../types";

interface DemoOverviewBannerProps {
  snapshot: DashboardSnapshot;
  selectedMarket: MarketFilter;
  onPreviewCard: (title: string, payload: Record<string, unknown>) => void;
}

type IssueCategory = "quote" | "call_auction" | "daily" | "platform";

interface DiagnosticIssue {
  id: string;
  severity: "failed" | "degraded";
  category: IssueCategory;
  categoryLabel: string;
  marketLabel: string;
  target: string;
  detail: string;
  targetSectionId: string;
}

const CATEGORY_LABEL: Record<IssueCategory, string> = {
  quote: "实时行情",
  call_auction: "集合竞价",
  daily: "日线数据",
  platform: "平台数据集",
};

function statusRank(status: ProbeStatus): number {
  if (status === "failed") return 2;
  if (status === "degraded") return 1;
  return 0;
}

function worseStatus(a: ProbeStatus, b: ProbeStatus): ProbeStatus {
  return statusRank(b) > statusRank(a) ? b : a;
}

function scrollToSection(id: string): void {
  const el = document.getElementById(id);
  if (el) {
    el.scrollIntoView({ behavior: "smooth", block: "start" });
  }
}

function latestTimelinessPerMarket(
  points: DailyTimelinessPoint[]
): DailyTimelinessPoint[] {
  const byMarket = new Map<Market, DailyTimelinessPoint>();
  for (const pt of points) {
    const prev = byMarket.get(pt.market);
    if (!prev || pt.trade_date >= prev.trade_date) {
      byMarket.set(pt.market, pt);
    }
  }
  return Array.from(byMarket.values());
}

export function DemoOverviewBanner({
  snapshot,
  selectedMarket,
  onPreviewCard,
}: DemoOverviewBannerProps) {
  const [categoryFilter, setCategoryFilter] = useState<"all" | IssueCategory>(
    "all"
  );
  const [expanded, setExpanded] = useState(false);
  const [feishuState, setFeishuState] = useState<
    | { kind: "idle" }
    | { kind: "sending" }
    | { kind: "done"; response: TestFeishuResponse }
    | { kind: "error"; message: string }
  >({ kind: "idle" });

  // 1. 行情接口 · 稳定性与分时段
  let quoteCardStatus: ProbeStatus = snapshot.healthz_ok ? "ok" : "failed";
  let quoteFailCnt = 0;
  let quoteDegCnt = 0;
  for (const q of snapshot.quote_checks) {
    quoteCardStatus = worseStatus(quoteCardStatus, q.status);
    if (q.status === "failed") quoteFailCnt += 1;
    else if (q.status === "degraded") quoteDegCnt += 1;
  }
  const firstBadQuote =
    snapshot.quote_checks.find((q) => q.status === "failed") ??
    snapshot.quote_checks.find((q) => q.status === "degraded") ??
    null;
  const quoteMetric = `可用率 ${formatPct(snapshot.summary.availability_pct)} · P95 ${formatLatency(snapshot.summary.p95_latency_ms)}`;
  const quoteVerdict = firstBadQuote
    ? `${quoteFailCnt} 异常 · ${quoteDegCnt} 降级，如 ${firstBadQuote.symbol}：${firstBadQuote.issues[0] ?? "行情降级"}`
    : `全部 ${snapshot.quote_checks.length} 只标的实时正常`;

  // 2. 盘前集合竞价 · 价格准确性
  let auctionStatus: ProbeStatus = "ok";
  let auctionOkCnt = 0;
  for (const ca of snapshot.call_auction_checks) {
    auctionStatus = worseStatus(auctionStatus, ca.status);
    if (ca.status === "ok") auctionOkCnt += 1;
  }
  const firstBadAuction =
    snapshot.call_auction_checks.find((ca) => ca.status === "failed") ??
    snapshot.call_auction_checks.find((ca) => ca.status === "degraded") ??
    null;
  const firstOkAuction = snapshot.call_auction_checks[0] ?? null;
  const auctionMetric =
    snapshot.call_auction_checks.length === 0
      ? selectedMarket === "CN" || selectedMarket === "ALL"
        ? "休市 / 暂无当日样本"
        : "仅 A股启用"
      : `${auctionOkCnt}/${snapshot.call_auction_checks.length} 核对正常`;
  const auctionVerdict =
    snapshot.call_auction_checks.length === 0
      ? "开盘竞价窗口（09:25 CST）后自动抓取并比对开盘价"
      : firstBadAuction
        ? `${firstBadAuction.symbol}：${firstBadAuction.issues[0] ?? "竞价数据异常"}`
        : firstOkAuction && firstOkAuction.diff_vs_open_pct !== null
          ? `与正式开盘偏差 ${formatSignedPct(firstOkAuction.diff_vs_open_pct)}，均在阈值内`
          : "参考竞价与开盘价误差均在阈值内";

  // 3. 日线行情 · 近30天完整性 (OHLC/PE)
  let dailyCompStatus: ProbeStatus = "ok";
  const badCompSymbols: string[] = [];
  for (const dc of snapshot.daily_completeness) {
    dailyCompStatus = worseStatus(dailyCompStatus, dc.status);
    if (dc.status !== "ok") badCompSymbols.push(dc.symbol);
  }
  const firstBadComp =
    snapshot.daily_completeness.find((d) => d.status === "failed") ??
    snapshot.daily_completeness.find((d) => d.status === "degraded") ??
    null;
  const dailyCompMetric = `收盘 ${formatPct(snapshot.summary.daily_completeness_pct)} · PE ${formatPct(snapshot.summary.pe_completeness_pct)}`;
  const dailyCompVerdict = firstBadComp
    ? `${badCompSymbols.slice(0, 3).join("、")}${badCompSymbols.length > 3 ? ` 等 ${badCompSymbols.length} 只` : ""} 存在 ${firstBadComp.issues[0] ?? "完整性异常"}`
    : `全部 ${snapshot.daily_completeness.length} 只标的近 30 日字段完整`;

  // 4. 日线行情 · 收盘更新实时性 (T1/T2)
  const latestPoints = latestTimelinessPerMarket(snapshot.daily_timeliness);
  let dailyTimeStatus: ProbeStatus = "ok";
  for (const pt of latestPoints) {
    dailyTimeStatus = worseStatus(dailyTimeStatus, pt.status);
  }
  const badTimePoint =
    latestPoints.find((p) => p.status === "failed") ??
    latestPoints.find((p) => p.status === "degraded") ??
    null;
  const primaryTimePoint =
    badTimePoint ??
    latestPoints.find((p) => p.t2_final_minutes !== null) ??
    latestPoints[0] ??
    null;
  const dailyTimeMetric = primaryTimePoint
    ? primaryTimePoint.t2_final_minutes !== null
      ? `${MARKET_LABEL[primaryTimePoint.market]} T2 ${formatMinutes(primaryTimePoint.t2_final_minutes)} / SLA ${primaryTimePoint.sla_minutes}m`
      : `${MARKET_LABEL[primaryTimePoint.market]} ${primaryTimePoint.note ?? "等待收盘"}`
    : "暂无时效样本";
  const dailyTimeVerdict = badTimePoint
    ? `${MARKET_LABEL[badTimePoint.market]} ${badTimePoint.trade_date}：${badTimePoint.note ?? "超出 SLA 时限"}`
    : primaryTimePoint?.note ?? "各市场终态日线均在收盘 SLA 内落地";

  // Unified real-time error board sorted P1 (failed) -> P2 (degraded)
  const issues: DiagnosticIssue[] = [];
  if (!snapshot.healthz_ok) {
    issues.push({
      id: "healthz-down",
      severity: "failed",
      category: "platform",
      categoryLabel: CATEGORY_LABEL.platform,
      marketLabel: "全市场",
      target: "GET /healthz",
      detail: "平台存活探针响应异常，服务不可用",
      targetSectionId: "section-platform",
    });
  }

  for (const q of snapshot.quote_checks) {
    if (q.status === "ok") continue;
    issues.push({
      id: `q-${q.market}-${q.symbol}`,
      severity: q.status,
      category: "quote",
      categoryLabel: CATEGORY_LABEL.quote,
      marketLabel: MARKET_LABEL[q.market],
      target: `${q.name} (${q.symbol})`,
      detail:
        q.issues.join("；") ||
        (q.fallback_reason ? `兜底回退：${q.fallback_reason}` : "行情异常"),
      targetSectionId: "section-quote",
    });
  }

  for (const ca of snapshot.call_auction_checks) {
    if (ca.status === "ok") continue;
    issues.push({
      id: `ca-${ca.trade_date}-${ca.symbol}`,
      severity: ca.status,
      category: "call_auction",
      categoryLabel: CATEGORY_LABEL.call_auction,
      marketLabel: "A股",
      target: `${ca.name} (${ca.symbol})`,
      detail: ca.issues.join("；") || "集合竞价数据异常",
      targetSectionId: "section-auction",
    });
  }

  for (const dc of snapshot.daily_completeness) {
    if (dc.status === "ok") continue;
    issues.push({
      id: `dc-${dc.market}-${dc.symbol}`,
      severity: dc.status,
      category: "daily",
      categoryLabel: CATEGORY_LABEL.daily,
      marketLabel: MARKET_LABEL[dc.market],
      target: `${dc.name} (${dc.symbol})`,
      detail: dc.issues.join("；") || "日线字段缺失",
      targetSectionId: "section-daily-comp",
    });
  }

  for (const pt of latestPoints) {
    if (pt.status === "ok") continue;
    issues.push({
      id: `dt-${pt.market}-${pt.trade_date}`,
      severity: pt.status,
      category: "daily",
      categoryLabel: "收盘时效",
      marketLabel: MARKET_LABEL[pt.market],
      target: `${MARKET_LABEL[pt.market]}日线 (${pt.trade_date})`,
      detail: pt.note || "终版日线落库超时",
      targetSectionId: "section-daily-time",
    });
  }

  if (selectedMarket === "ALL") {
    for (const ds of snapshot.platform_datasets) {
      if (ds.status === "ok") continue;
      issues.push({
        id: `ds-${ds.dataset}`,
        severity: ds.status,
        category: "platform",
        categoryLabel: CATEGORY_LABEL.platform,
        marketLabel: "平台",
        target: ds.dataset,
        detail:
          ds.note ||
          (ds.quality_gate ? `质量门禁：${ds.quality_gate}` : "数据集同步异常"),
        targetSectionId: "section-platform",
      });
    }
  }

  issues.sort((a, b) => statusRank(b.severity) - statusRank(a.severity));

  const failedTotal = issues.filter((i) => i.severity === "failed").length;
  const degradedTotal = issues.filter((i) => i.severity === "degraded").length;
  const countByCat: Record<IssueCategory, number> = {
    quote: issues.filter((i) => i.category === "quote").length,
    call_auction: issues.filter((i) => i.category === "call_auction").length,
    daily: issues.filter((i) => i.category === "daily").length,
    platform: issues.filter((i) => i.category === "platform").length,
  };

  const filteredIssues =
    categoryFilter === "all"
      ? issues
      : issues.filter((i) => i.category === categoryFilter);
  const visibleIssues = expanded
    ? filteredIssues
    : filteredIssues.slice(0, 6);

  async function handleQuickTestFeishu() {
    if (feishuState.kind === "sending") return;
    setFeishuState({ kind: "sending" });
    try {
      const res = await testFeishuAlert(false);
      setFeishuState({ kind: "done", response: res });
      if (res.dry_run && Object.keys(res.card_payload).length > 0) {
        onPreviewCard("飞书测试告警卡片（Dry-Run 预览）", res.card_payload);
      }
    } catch (err: unknown) {
      setFeishuState({
        kind: "error",
        message: err instanceof Error ? err.message : "发送飞书测试卡片失败",
      });
    }
  }

  const demoCards: {
    id: string;
    step: string;
    title: string;
    status: ProbeStatus;
    metric: string;
    verdict: string;
    targetId: string;
  }[] = [
    {
      id: "quote",
      step: "01 行情接口稳定性",
      title: "实时行情与分时段",
      status: quoteCardStatus,
      metric: quoteMetric,
      verdict: quoteVerdict,
      targetId: "section-quote",
    },
    {
      id: "auction",
      step: "02 开盘盘前竞价",
      title: "集合竞价价格准确性",
      status: auctionStatus,
      metric: auctionMetric,
      verdict: auctionVerdict,
      targetId: "section-auction",
    },
    {
      id: "daily-comp",
      step: "03 日线完整性",
      title: "近 30 天 OHLC / PE",
      status: dailyCompStatus,
      metric: dailyCompMetric,
      verdict: dailyCompVerdict,
      targetId: "section-daily-comp",
    },
    {
      id: "daily-time",
      step: "04 日线实时性",
      title: "收盘后更新耗时 T1/T2",
      status: dailyTimeStatus,
      metric: dailyTimeMetric,
      verdict: dailyTimeVerdict,
      targetId: "section-daily-time",
    },
  ];

  return (
    <section className="demo-first-screen" aria-label="Demo 核心监控与当前报错诊断">
      <div className="demo-req-grid">
        {demoCards.map((card) => (
          <button
            key={card.id}
            type="button"
            className={`demo-req-card demo-req-tone-${card.status}`}
            onClick={() => scrollToSection(card.targetId)}
          >
            <div className="demo-req-top">
              <span className="demo-req-step mono">{card.step}</span>
              <span className={`status-badge status-${card.status}`}>
                <span className={`status-dot dot-${card.status}`} />
                {STATUS_LABEL[card.status]}
              </span>
            </div>
            <div className="demo-req-title">{card.title}</div>
            <div className="demo-req-metric num">{card.metric}</div>
            <div className="demo-req-verdict">{card.verdict}</div>
            <div className="demo-req-jump">查看明细 ↓</div>
          </button>
        ))}
      </div>

      <section
        className={`issue-board ${issues.length > 0 ? "issue-board-has-err" : "issue-board-clean"}`}
        aria-label="当前报错诊断台"
      >
        <div className="issue-board-head">
          <div className="issue-board-title-wrap">
            <div className="issue-board-title-row">
              <span
                className={`status-dot ${
                  failedTotal > 0
                    ? "dot-failed"
                    : degradedTotal > 0
                      ? "dot-degraded"
                      : "dot-ok"
                }`}
              />
              <h2 className="issue-board-title">
                {issues.length > 0
                  ? `当前检测到 ${issues.length} 项异常`
                  : "当前核心数据状态全部正常"}
              </h2>
              {issues.length > 0 && (
                <div className="issue-board-counts num">
                  {failedTotal > 0 && (
                    <span className="status-badge status-failed">
                      P1 严重 {failedTotal}
                    </span>
                  )}
                  {degradedTotal > 0 && (
                    <span className="status-badge status-degraded">
                      P2 降级 {degradedTotal}
                    </span>
                  )}
                </div>
              )}
              <span
                className={`tag ${snapshot.feishu_configured ? "tag-ok" : "tag-neutral"}`}
              >
                {snapshot.feishu_configured
                  ? "云端定时巡检 · 飞书自动推送已接入"
                  : "飞书 Webhook 未配置"}
              </span>
            </div>
            <p className="issue-board-sub">
              {issues.length > 0
                ? "按 P1 严重异常 → P2 静默降级置顶排列，点击右侧可直达对应明细与飞书推送卡片。"
                : "行情可用性、竞价偏差、30 天日线完整度与收盘 SLA 均无异常，后台仍按交易时段自动巡检。"}
            </p>
          </div>

          <div className="issue-board-actions">
            <button
              type="button"
              className="btn btn-secondary"
              disabled={feishuState.kind === "sending"}
              onClick={handleQuickTestFeishu}
            >
              {feishuState.kind === "sending"
                ? "发送飞书中..."
                : "测试飞书告警"}
            </button>
            <button
              type="button"
              className="btn btn-ghost-sm"
              onClick={() => scrollToSection("section-alerts")}
            >
              告警记录 ({snapshot.alerts.length})
            </button>
          </div>
        </div>

        {feishuState.kind === "error" && (
          <div className="test-result-banner result-failed" role="alert">
            <div className="test-result-text">{feishuState.message}</div>
          </div>
        )}

        {feishuState.kind === "done" && (
          <div
            className={`test-result-banner ${
              feishuState.response.sent
                ? "result-ok"
                : feishuState.response.error
                  ? "result-failed"
                  : "result-degraded"
            }`}
            role="status"
          >
            <div className="test-result-text">
              {feishuState.response.sent
                ? "中文告警测试卡片已成功推送到飞书群。"
                : feishuState.response.error
                  ? `飞书发送失败：${feishuState.response.error}`
                  : "已完成 Dry-Run 卡片生成。"}
            </div>
            <button
              type="button"
              className="btn btn-ghost-sm"
              onClick={() =>
                onPreviewCard(
                  "飞书测试告警卡片",
                  feishuState.response.card_payload
                )
              }
            >
              预览卡片
            </button>
          </div>
        )}

        {issues.length > 0 && (
          <>
            <div className="issue-filter-row" role="group" aria-label="报错分类筛选">
              <button
                type="button"
                className={`filter-pill ${categoryFilter === "all" ? "is-active" : ""}`}
                onClick={() => {
                  setCategoryFilter("all");
                  setExpanded(false);
                }}
              >
                全部报错 ({issues.length})
              </button>
              {(Object.keys(CATEGORY_LABEL) as IssueCategory[]).map((cat) =>
                countByCat[cat] > 0 ? (
                  <button
                    key={cat}
                    type="button"
                    className={`filter-pill ${categoryFilter === cat ? "is-active" : ""}`}
                    onClick={() => {
                      setCategoryFilter(cat);
                      setExpanded(false);
                    }}
                  >
                    {CATEGORY_LABEL[cat]} ({countByCat[cat]})
                  </button>
                ) : null
              )}
            </div>

            <div className="issue-list">
              {visibleIssues.map((item) => (
                <div
                  key={item.id}
                  className={`issue-row issue-row-${item.severity}`}
                >
                  <div className="issue-row-main">
                    <div className="issue-row-badges">
                      <span className={`status-badge status-${item.severity}`}>
                        {item.severity === "failed" ? "P1 严重" : "P2 降级"}
                      </span>
                      <span className="tag tag-neutral">
                        {item.categoryLabel}
                      </span>
                      <span className="market-chip">{item.marketLabel}</span>
                      <strong className="issue-row-target mono">
                        {item.target}
                      </strong>
                    </div>
                    <div className="issue-row-detail">{item.detail}</div>
                  </div>
                  <button
                    type="button"
                    className="btn btn-ghost-sm issue-row-jump"
                    onClick={() => scrollToSection(item.targetSectionId)}
                  >
                    定位详情
                  </button>
                </div>
              ))}
            </div>

            {filteredIssues.length > 6 && (
              <div className="issue-board-footer">
                <button
                  type="button"
                  className="btn btn-ghost-sm"
                  onClick={() => setExpanded((prev) => !prev)}
                >
                  {expanded
                    ? "收起报错列表"
                    : `展开全部 ${filteredIssues.length} 条报错`}
                </button>
              </div>
            )}
          </>
        )}
      </section>
    </section>
  );
}
