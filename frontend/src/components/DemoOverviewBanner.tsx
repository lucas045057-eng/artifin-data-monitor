import { useState } from "react";
import { testFeishuAlert } from "../api";
import {
  MARKET_LABEL,
  STATUS_LABEL,
  formatLatency,
  formatMinutesCompact,
  formatPct,
  formatSignedPct,
  summarizeIssues,
} from "../format";
import type { IssueTag } from "../format";
import type {
  DailyTimelinessPoint,
  DashboardSnapshot,
  Market,
  MarketFilter,
  ProbeStatus,
  TestFeishuResponse,
} from "../types";

export type ViewTab = "issues" | "quote" | "daily" | "alerts" | "platform" | "all";

interface DemoOverviewBannerProps {
  snapshot: DashboardSnapshot;
  selectedMarket: MarketFilter;
  activeTab: ViewTab;
  onSelectTab: (tab: ViewTab) => void;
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
  rawDetail: string;
  tags: IssueTag[];
  targetTab: Exclude<ViewTab, "issues" | "all">;
  targetSectionId: string;
}

const CATEGORY_LABEL: Record<IssueCategory, string> = {
  quote: "行情",
  call_auction: "竞价",
  daily: "日线",
  platform: "平台",
};

function statusRank(status: ProbeStatus): number {
  if (status === "failed") return 2;
  if (status === "degraded") return 1;
  return 0;
}

function worseStatus(a: ProbeStatus, b: ProbeStatus): ProbeStatus {
  return statusRank(b) > statusRank(a) ? b : a;
}

function scrollToSectionDelayed(id: string): void {
  window.setTimeout(() => {
    const el = document.getElementById(id);
    if (el) {
      el.scrollIntoView({ behavior: "smooth", block: "start" });
    }
  }, 40);
}

function latestTimelinessPerMarket(
  points: DailyTimelinessPoint[]
): DailyTimelinessPoint[] {
  const byMarket = new Map<Market, DailyTimelinessPoint[]>();
  for (const pt of points) {
    const arr = byMarket.get(pt.market) ?? [];
    arr.push(pt);
    byMarket.set(pt.market, arr);
  }
  const result: DailyTimelinessPoint[] = [];
  for (const mktPts of byMarket.values()) {
    const sorted = [...mktPts].sort((a, b) => a.trade_date.localeCompare(b.trade_date));
    const actionable = sorted.filter(
      (p) =>
        !(
          p.t2_final_minutes === null &&
          p.status === "ok" &&
          (p.note ?? "").includes("尚未收盘")
        )
    );
    const chosen = actionable[actionable.length - 1] ?? sorted[sorted.length - 1];
    if (chosen) {
      result.push(chosen);
    }
  }
  return result;
}

export function DemoOverviewBanner({
  snapshot,
  selectedMarket,
  activeTab,
  onSelectTab,
  onPreviewCard,
}: DemoOverviewBannerProps) {
  const [categoryFilter, setCategoryFilter] = useState<"all" | IssueCategory>(
    "all"
  );
  const [expanded, setExpanded] = useState(false);
  const [openRawIds, setOpenRawIds] = useState<Record<string, boolean>>({});
  const [feishuState, setFeishuState] = useState<
    | { kind: "idle" }
    | { kind: "sending" }
    | { kind: "done"; response: TestFeishuResponse }
    | { kind: "error"; message: string }
  >({ kind: "idle" });

  // 1. 01 行情接口 · 稳定性与分时段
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
  const quoteSummary = firstBadQuote
    ? `${quoteFailCnt} 异常 · ${quoteDegCnt} 降级`
    : `${snapshot.quote_checks.length} 只实时正常`;
  const quoteSubMetric = `P95 ${formatLatency(snapshot.summary.p95_latency_ms)}`;

  // 2. 02 盘前竞价 · 价格准确性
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
      ? "休市"
      : `${auctionOkCnt}/${snapshot.call_auction_checks.length} 正常`;
  const auctionVerdict =
    snapshot.call_auction_checks.length === 0
      ? "09:25 竞价自动比对"
      : firstBadAuction
        ? summarizeIssues(firstBadAuction.issues).primary || "竞价数据异常"
        : firstOkAuction && firstOkAuction.diff_vs_open_pct !== null
          ? `偏差 ${formatSignedPct(firstOkAuction.diff_vs_open_pct)}`
          : "开盘偏差正常";

  // 3. 03 日线完整 · 近 30 天 OHLC / PE
  let dailyCompStatus: ProbeStatus = "ok";
  let badCompCnt = 0;
  for (const dc of snapshot.daily_completeness) {
    dailyCompStatus = worseStatus(dailyCompStatus, dc.status);
    if (dc.status !== "ok") badCompCnt += 1;
  }
  const dailyCompMetric = `PE ${formatPct(snapshot.summary.pe_completeness_pct)}`;
  const dailyCompVerdict =
    badCompCnt > 0
      ? `收盘 ${formatPct(snapshot.summary.daily_completeness_pct)} · ${badCompCnt} 只异常`
      : `收盘 ${formatPct(snapshot.summary.daily_completeness_pct)} · 全完整`;

  // 4. 04 收盘时效 · 更新耗时 T1 / T2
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
      ? `T2 ${formatMinutesCompact(primaryTimePoint.t2_final_minutes)}`
      : "待收盘"
    : "--";
  const dailyTimeVerdict = badTimePoint
    ? `${MARKET_LABEL[badTimePoint.market]} 超 ${badTimePoint.sla_minutes}m SLA`
    : primaryTimePoint
      ? `${MARKET_LABEL[primaryTimePoint.market]} ${primaryTimePoint.note ?? "在 SLA 内"}`
      : "暂无时效样本";

  // Unified real-time error board sorted P1 -> P2
  const issues: DiagnosticIssue[] = [];
  if (!snapshot.healthz_ok) {
    issues.push({
      id: "healthz-down",
      severity: "failed",
      category: "platform",
      categoryLabel: CATEGORY_LABEL.platform,
      marketLabel: "全市场",
      target: "GET /healthz",
      rawDetail: "平台存活探针响应异常，服务不可用",
      tags: [{ label: "平台探测失败", tone: "failed" }],
      targetTab: "platform",
      targetSectionId: "section-platform",
    });
  }

  for (const q of snapshot.quote_checks) {
    if (q.status === "ok") continue;
    const rawDetail =
      q.issues.join("；") ||
      (q.fallback_reason ? `已触发兜底回退：${q.fallback_reason}` : "行情异常");
    const { tags } = summarizeIssues(
      q.issues.length > 0 ? q.issues : [rawDetail]
    );
    issues.push({
      id: `q-${q.market}-${q.symbol}`,
      severity: q.status,
      category: "quote",
      categoryLabel: CATEGORY_LABEL.quote,
      marketLabel: MARKET_LABEL[q.market],
      target: `${q.name} ${q.symbol}`,
      rawDetail,
      tags,
      targetTab: "quote",
      targetSectionId: "section-quote",
    });
  }

  for (const ca of snapshot.call_auction_checks) {
    if (ca.status === "ok") continue;
    const rawDetail = ca.issues.join("；") || "集合竞价数据异常";
    const { tags } = summarizeIssues(
      ca.issues.length > 0 ? ca.issues : [rawDetail]
    );
    issues.push({
      id: `ca-${ca.trade_date}-${ca.symbol}`,
      severity: ca.status,
      category: "call_auction",
      categoryLabel: CATEGORY_LABEL.call_auction,
      marketLabel: "A股",
      target: `${ca.name} ${ca.symbol}`,
      rawDetail,
      tags,
      targetTab: "quote",
      targetSectionId: "section-auction",
    });
  }

  for (const dc of snapshot.daily_completeness) {
    if (dc.status === "ok") continue;
    const rawDetail = dc.issues.join("；") || "日线字段缺失";
    const { tags } = summarizeIssues(
      dc.issues.length > 0 ? dc.issues : [rawDetail]
    );
    issues.push({
      id: `dc-${dc.market}-${dc.symbol}`,
      severity: dc.status,
      category: "daily",
      categoryLabel: CATEGORY_LABEL.daily,
      marketLabel: MARKET_LABEL[dc.market],
      target: `${dc.name} ${dc.symbol}`,
      rawDetail,
      tags,
      targetTab: "daily",
      targetSectionId: "section-daily-comp",
    });
  }

  for (const pt of latestPoints) {
    if (pt.status === "ok") continue;
    const rawDetail = pt.note || "终版日线落库超时";
    const { tags } = summarizeIssues([rawDetail]);
    issues.push({
      id: `dt-${pt.market}-${pt.trade_date}`,
      severity: pt.status,
      category: "daily",
      categoryLabel: "时效",
      marketLabel: MARKET_LABEL[pt.market],
      target: `${MARKET_LABEL[pt.market]}日线 (${pt.trade_date.slice(5)})`,
      rawDetail,
      tags,
      targetTab: "daily",
      targetSectionId: "section-daily-time",
    });
  }

  let abnormalDatasetCnt = 0;
  for (const ds of snapshot.platform_datasets) {
    if (ds.status === "ok") continue;
    abnormalDatasetCnt += 1;
    if (selectedMarket !== "ALL") continue;
    const rawDetail =
      ds.note ||
      (ds.quality_gate ? `质量门禁：${ds.quality_gate}` : "数据集同步异常");
    const { tags } = summarizeIssues([rawDetail]);
    issues.push({
      id: `ds-${ds.dataset}`,
      severity: ds.status,
      category: "platform",
      categoryLabel: CATEGORY_LABEL.platform,
      marketLabel: "平台",
      target: ds.dataset,
      rawDetail,
      tags,
      targetTab: "platform",
      targetSectionId: "section-platform",
    });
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
    subMetric?: string;
    verdict: string;
    tab: Exclude<ViewTab, "issues" | "all">;
    targetId: string;
    selected: boolean;
  }[] = [
    {
      id: "quote",
      step: "01 行情接口",
      title: "稳定性与分时段",
      status: quoteCardStatus,
      metric: formatPct(snapshot.summary.availability_pct),
      subMetric: quoteSubMetric,
      verdict: quoteSummary,
      tab: "quote",
      targetId: "section-quote",
      selected: activeTab === "quote",
    },
    {
      id: "auction",
      step: "02 盘前竞价",
      title: "开盘价准确性",
      status: auctionStatus,
      metric: auctionMetric,
      verdict: auctionVerdict,
      tab: "quote",
      targetId: "section-auction",
      selected: activeTab === "quote",
    },
    {
      id: "daily-comp",
      step: "03 日线完整",
      title: "30天 OHLC / PE",
      status: dailyCompStatus,
      metric: dailyCompMetric,
      verdict: dailyCompVerdict,
      tab: "daily",
      targetId: "section-daily-comp",
      selected: activeTab === "daily",
    },
    {
      id: "daily-time",
      step: "04 收盘时效",
      title: "日线更新耗时",
      status: dailyTimeStatus,
      metric: dailyTimeMetric,
      verdict: dailyTimeVerdict,
      tab: "daily",
      targetId: "section-daily-time",
      selected: activeTab === "daily",
    },
  ];

  const viewTabs: {
    id: ViewTab;
    label: string;
    badge?: string | number;
    badgeTone?: "failed" | "degraded" | "neutral";
  }[] = [
    {
      id: "issues",
      label: "报错",
      badge: issues.length,
      badgeTone:
        failedTotal > 0 ? "failed" : degradedTotal > 0 ? "degraded" : "neutral",
    },
    { id: "quote", label: "行情/竞价" },
    { id: "daily", label: "日线30天" },
    {
      id: "alerts",
      label: "飞书",
      badge: snapshot.alerts.length,
      badgeTone: "neutral",
    },
    {
      id: "platform",
      label: "平台",
      badge: abnormalDatasetCnt > 0 ? abnormalDatasetCnt : undefined,
      badgeTone: abnormalDatasetCnt > 0 ? "degraded" : "neutral",
    },
  ];

  return (
    <section className="demo-first-screen" aria-label="Demo 核心体检与视图切换">
      <div className="demo-req-grid">
        {demoCards.map((card) => (
          <button
            key={card.id}
            type="button"
            className={`demo-req-card demo-req-tone-${card.status} ${
              card.selected ? "is-selected" : ""
            }`}
            onClick={() => {
              onSelectTab(card.tab);
              scrollToSectionDelayed(card.targetId);
            }}
          >
            <div className="demo-req-top">
              <span className="demo-req-step mono">{card.step}</span>
              <span className={`status-badge status-${card.status}`}>
                <span className={`status-dot dot-${card.status}`} />
                {STATUS_LABEL[card.status]}
              </span>
            </div>
            <div className="demo-req-title">{card.title}</div>
            <div className="demo-req-metric-row num">
              <strong className="demo-req-metric">{card.metric}</strong>
              {card.subMetric && (
                <span className="demo-req-submetric">{card.subMetric}</span>
              )}
            </div>
            <div className="demo-req-verdict">{card.verdict}</div>
          </button>
        ))}
      </div>

      <nav className="view-tab-bar" aria-label="看板模块切换">
        <div className="view-tab-scroll">
          {viewTabs.map((tab) => {
            const active = activeTab === tab.id;
            return (
              <button
                key={tab.id}
                type="button"
                className={`view-tab ${active ? "is-active" : ""}`}
                aria-pressed={active}
                onClick={() => onSelectTab(tab.id)}
              >
                <span>{tab.label}</span>
                {tab.badge !== undefined && (
                  <span
                    className={`view-tab-badge num badge-tone-${tab.badgeTone ?? "neutral"}`}
                  >
                    {tab.badge}
                  </span>
                )}
              </button>
            );
          })}
          <button
            type="button"
            className={`view-tab view-tab-all ${activeTab === "all" ? "is-active" : ""}`}
            aria-pressed={activeTab === "all"}
            onClick={() => onSelectTab("all")}
          >
            全部展开
          </button>
        </div>
      </nav>

      {(activeTab === "issues" || activeTab === "all") && (
        <section
          className={`issue-board ${
            issues.length > 0 ? "issue-board-has-err" : "issue-board-clean"
          }`}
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
                    ? `共 ${issues.length} 项异常`
                    : "核心监测全部正常"}
                </h2>
                {issues.length > 0 && (
                  <div className="issue-board-counts num">
                    {failedTotal > 0 && (
                      <span className="status-badge status-failed">
                        P1 {failedTotal}
                      </span>
                    )}
                    {degradedTotal > 0 && (
                      <span className="status-badge status-degraded">
                        P2 {degradedTotal}
                      </span>
                    )}
                  </div>
                )}
                <span
                  className={`tag ${snapshot.feishu_configured ? "tag-ok" : "tag-neutral"}`}
                >
                  {snapshot.feishu_configured
                    ? "云端自动推飞书"
                    : "飞书未配置"}
                </span>
              </div>
            </div>

            <div className="issue-board-actions">
              <button
                type="button"
                className="btn btn-secondary btn-compact"
                disabled={feishuState.kind === "sending"}
                onClick={handleQuickTestFeishu}
              >
                {feishuState.kind === "sending" ? "发送中..." : "测试飞书"}
              </button>
              <button
                type="button"
                className="btn btn-ghost-sm btn-compact"
                onClick={() => onSelectTab("alerts")}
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
                  全部 {issues.length}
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
                      {CATEGORY_LABEL[cat]} {countByCat[cat]}
                    </button>
                  ) : null
                )}
              </div>

              <div className="issue-list">
                {visibleIssues.map((item) => {
                  const isRawOpen = Boolean(openRawIds[item.id]);
                  return (
                    <div
                      key={item.id}
                      className={`issue-row issue-row-${item.severity}`}
                    >
                      <div className="issue-row-main">
                        <div className="issue-row-top">
                          <div className="issue-row-badges">
                            <span
                              className={`status-badge status-${item.severity}`}
                            >
                              {item.severity === "failed" ? "P1" : "P2"}
                            </span>
                            <span className="market-chip">
                              {item.marketLabel}
                            </span>
                            <strong className="issue-row-target mono">
                              {item.target}
                            </strong>
                          </div>
                          <div className="issue-row-btns">
                            <button
                              type="button"
                              className="issue-raw-toggle"
                              aria-expanded={isRawOpen}
                              onClick={() =>
                                setOpenRawIds((prev) => ({
                                  ...prev,
                                  [item.id]: !prev[item.id],
                                }))
                              }
                            >
                              {isRawOpen ? "收起" : "原文"}
                            </button>
                            <button
                              type="button"
                              className="issue-detail-link"
                              onClick={() => {
                                onSelectTab(item.targetTab);
                                scrollToSectionDelayed(item.targetSectionId);
                              }}
                            >
                              详情 →
                            </button>
                          </div>
                        </div>

                        <div className="issue-tag-pills">
                          {item.tags.map((tag, idx) => (
                            <span
                              key={idx}
                              className={`issue-pill issue-pill-${tag.tone}`}
                            >
                              {tag.label}
                            </span>
                          ))}
                        </div>

                        {isRawOpen && (
                          <div className="issue-raw-detail">
                            {item.rawDetail}
                          </div>
                        )}
                      </div>
                    </div>
                  );
                })}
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
      )}
    </section>
  );
}
