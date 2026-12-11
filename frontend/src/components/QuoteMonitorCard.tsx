import { useState } from "react";
import {
  MARKET_LABEL,
  STATUS_LABEL,
  diffSeverity,
  formatLatency,
  formatPct,
  formatPrice,
  formatSignedPct,
  formatTimeOnly,
  formatVolume,
  quoteTypeLabel,
  quoteTypeTone,
  refSourceLabel,
  summarizeIssues,
} from "../format";
import type {
  CallAuctionCheckItem,
  MarketFilter,
  ProbeStatus,
  QuoteCheckItem,
  TimeSlotSummary,
} from "../types";

interface QuoteMonitorCardProps {
  slots: TimeSlotSummary[];
  checks: QuoteCheckItem[];
  callAuctions: CallAuctionCheckItem[];
  selectedMarket: MarketFilter;
}

function statusOrder(status: ProbeStatus): number {
  if (status === "failed") return 0;
  if (status === "degraded") return 1;
  return 2;
}

export function QuoteMonitorCard({
  slots,
  checks,
  callAuctions,
  selectedMarket,
}: QuoteMonitorCardProps) {
  const [onlyIssues, setOnlyIssues] = useState(false);
  const [showAllSlots, setShowAllSlots] = useState(false);

  const issueCount = checks.filter((item) => item.status !== "ok").length;
  const sortedChecks = [...checks].sort(
    (a, b) => statusOrder(a.status) - statusOrder(b.status)
  );
  const visibleChecks = onlyIssues
    ? sortedChecks.filter((item) => item.status !== "ok")
    : sortedChecks;
  const showMarketBadge = selectedMarket === "ALL";

  const sortedSlots = [...slots].sort(
    (a, b) => statusOrder(a.status) - statusOrder(b.status)
  );
  const visibleSlots =
    showAllSlots || sortedSlots.length <= 6
      ? sortedSlots
      : sortedSlots.slice(0, 6);

  return (
    <section className="panel" aria-labelledby="quote-section-title">
      <div className="panel-header">
        <div>
          <h3 id="quote-section-title" className="panel-title">
            实时行情与时段健康
          </h3>
          <p className="panel-subtitle">
            全时段可用性、参考源比价偏差与集合竞价核对
          </p>
        </div>
        <div className="panel-header-right">
          {issueCount > 0 && (
            <button
              type="button"
              className={`filter-pill ${onlyIssues ? "is-active" : ""}`}
              aria-pressed={onlyIssues}
              onClick={() => setOnlyIssues((prev) => !prev)}
            >
              仅看异常 ({issueCount})
            </button>
          )}
        </div>
      </div>

      <div className="panel-body">
        <div id="section-auction" className="subsection">
          <div className="subsection-title">
            A股盘前集合竞价准确性
            <span className="count-badge mono num">{callAuctions.length}</span>
          </div>
          {callAuctions.length === 0 ? (
            <div className="empty-box">
              当前处于非集合竞价日或所选市场无竞价记录（每个交易日 09:25 CST 后自动采集）。
            </div>
          ) : (
            <>
              <div className="mobile-card-list">
                {callAuctions.map((row) => {
                  const openDiffTone = diffSeverity(row.diff_vs_open_pct, 0.1);
                  const refDiffTone = diffSeverity(row.diff_vs_ref_pct, 0.1);
                  return (
                    <article
                      key={`${row.trade_date}-${row.symbol}`}
                      className={`item-card item-border-${row.status}`}
                    >
                      <div className="item-head">
                        <div className="symbol-block">
                          <div className="symbol-line">
                            <span className={`status-dot dot-${row.status}`} />
                            <span className="symbol-name">{row.name}</span>
                          </div>
                          <div className="symbol-code mono num">
                            {row.symbol} · {row.trade_date}
                          </div>
                        </div>
                        <span className={`status-badge status-${row.status}`}>
                          {STATUS_LABEL[row.status]}
                        </span>
                      </div>

                      <div className="auction-metrics num">
                        <div>
                          <span className="metric-key">参考竞价</span>
                          <strong>{formatPrice(row.indicative_price)}</strong>
                        </div>
                        <div>
                          <span className="metric-key">正式开盘</span>
                          <strong>{formatPrice(row.official_open)}</strong>
                        </div>
                        <div>
                          <span className="metric-key">外部参考</span>
                          <strong>{formatPrice(row.ref_open)}</strong>
                        </div>
                      </div>

                      <div className="auction-sub-row num">
                        <span className={`diff-pill diff-${openDiffTone}`}>
                          vs 开盘 {formatSignedPct(row.diff_vs_open_pct)}
                        </span>
                        <span className={`diff-pill diff-${refDiffTone}`}>
                          vs 参考 {formatSignedPct(row.diff_vs_ref_pct)}
                        </span>
                        <span className="meta-time">
                          撮合量 {formatVolume(row.matched_volume)}
                        </span>
                        {row.source_event_time && (
                          <span className="meta-time mono">
                            时间 {formatTimeOnly(row.source_event_time)}
                          </span>
                        )}
                      </div>

                      {row.issues.length > 0 && (
                        <div className="issue-tag-pills">
                          {summarizeIssues(row.issues).tags.map((tag, idx) => (
                            <span
                              key={idx}
                              className={`issue-pill issue-pill-${tag.tone}`}
                            >
                              {tag.label}
                            </span>
                          ))}
                        </div>
                      )}
                    </article>
                  );
                })}
              </div>

              <div className="desktop-table-wrap">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>标的 / 交易日</th>
                      <th>状态</th>
                      <th className="col-num">集合竞价价</th>
                      <th className="col-num">正式开盘</th>
                      <th className="col-num">参考开盘</th>
                      <th className="col-num">偏差 (开盘 / 参考)</th>
                      <th className="col-num">撮合量</th>
                      <th className="col-num">源事件时间</th>
                      <th>异常说明</th>
                    </tr>
                  </thead>
                  <tbody>
                    {callAuctions.map((row) => {
                      const openDiffTone = diffSeverity(
                        row.diff_vs_open_pct,
                        0.1
                      );
                      const refDiffTone = diffSeverity(
                        row.diff_vs_ref_pct,
                        0.1
                      );
                      return (
                        <tr key={`${row.trade_date}-${row.symbol}`}>
                          <td>
                            <div className="symbol-name">{row.name}</div>
                            <div className="symbol-code mono num">
                              {row.symbol} · {row.trade_date}
                            </div>
                          </td>
                          <td>
                            <span className={`status-badge status-${row.status}`}>
                              {STATUS_LABEL[row.status]}
                            </span>
                          </td>
                          <td className="col-num num">
                            {formatPrice(row.indicative_price)}
                          </td>
                          <td className="col-num num">
                            {formatPrice(row.official_open)}
                          </td>
                          <td className="col-num num">
                            {formatPrice(row.ref_open)}
                          </td>
                          <td className="col-num num">
                            <div className="diff-stack">
                              <span className={`diff-pill diff-${openDiffTone}`}>
                                {formatSignedPct(row.diff_vs_open_pct)}
                              </span>
                              <span className={`diff-pill diff-${refDiffTone}`}>
                                {formatSignedPct(row.diff_vs_ref_pct)}
                              </span>
                            </div>
                          </td>
                          <td className="col-num num">
                            {formatVolume(row.matched_volume)}
                          </td>
                          <td className="col-num mono num">
                            {formatTimeOnly(row.source_event_time)}
                          </td>
                          <td>
                            {row.issues.length > 0 ? (
                              <div className={`inline-error-box inline-error-${row.status}`}>
                                {row.issues.join("；")}
                              </div>
                            ) : (
                              <span className="table-sub">正常</span>
                            )}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </>
          )}
        </div>

        <div className="subsection">
          <div className="subsection-title">
            行情准确性核对（异常标的置顶）
            <span className="count-badge mono num">{visibleChecks.length}</span>
          </div>

          {visibleChecks.length === 0 ? (
            <div className="empty-box">
              {onlyIssues ? "当前筛选市场无异常行情标的" : "暂无行情核对数据"}
            </div>
          ) : (
            <>
              <div className="mobile-card-list">
                {visibleChecks.map((item) => {
                  const priceDiffTone = diffSeverity(item.price_diff_pct, 0.15);
                  const openDiffTone = diffSeverity(item.open_diff_pct, 0.1);
                  const qtTone = quoteTypeTone(item.quote_type);
                  return (
                    <article
                      key={`${item.market}-${item.symbol}`}
                      className={`item-card item-border-${item.status}`}
                    >
                      <div className="item-head">
                        <div className="symbol-block">
                          <div className="symbol-line">
                            <span className={`status-dot dot-${item.status}`} />
                            <span className="symbol-name">{item.name}</span>
                            {showMarketBadge && (
                              <span className="market-chip">
                                {MARKET_LABEL[item.market]}
                              </span>
                            )}
                          </div>
                          <div className="symbol-code mono num">
                            {item.symbol}
                            {item.time_slot ? ` · ${item.time_slot}` : ""}
                          </div>
                        </div>
                        <div className="item-badges">
                          <span className={`tag tag-${qtTone}`}>
                            {quoteTypeLabel(item.quote_type)}
                          </span>
                          <span className="latency-chip mono num">
                            {formatLatency(item.latency_ms)}
                          </span>
                        </div>
                      </div>

                      <div className="price-compare-grid num">
                        <div className="compare-cell">
                          <span className="metric-key">
                            现价 vs {refSourceLabel(item.ref_source)}
                          </span>
                          <div className="compare-values">
                            <strong>
                              {formatPrice(item.price, item.asset_class)}
                            </strong>
                            <span className="muted-slash">/</span>
                            <span className="ref-val">
                              {formatPrice(item.ref_price, item.asset_class)}
                            </span>
                          </div>
                          <span className={`diff-pill diff-${priceDiffTone}`}>
                            偏差 {formatSignedPct(item.price_diff_pct)}
                          </span>
                        </div>

                        <div className="compare-cell">
                          <span className="metric-key">开盘 vs 参考开盘</span>
                          <div className="compare-values">
                            <strong>
                              {formatPrice(item.open_price, item.asset_class)}
                            </strong>
                            <span className="muted-slash">/</span>
                            <span className="ref-val">
                              {formatPrice(item.ref_open, item.asset_class)}
                            </span>
                          </div>
                          <span className={`diff-pill diff-${openDiffTone}`}>
                            偏差 {formatSignedPct(item.open_diff_pct)}
                          </span>
                        </div>
                      </div>

                      {(item.fallback_reason ||
                        item.as_of ||
                        item.issues.length > 0) && (
                        <div className="item-footer">
                          <div className="meta-chips">
                            {item.fallback_reason && (
                              <span className="tag tag-degraded">
                                回退: {item.fallback_reason}
                              </span>
                            )}
                            {item.delay_minutes !== null &&
                              item.delay_minutes > 0 && (
                                <span className="tag tag-degraded mono num">
                                  延迟 {item.delay_minutes.toFixed(0)}m
                                </span>
                              )}
                            {item.as_of && (
                              <span className="meta-time mono num">
                                行情时间 {formatTimeOnly(item.as_of)}
                              </span>
                            )}
                          </div>
                          {item.issues.length > 0 && (
                            <div className="issue-tag-pills">
                              {summarizeIssues(item.issues).tags.map(
                                (tag, idx) => (
                                  <span
                                    key={idx}
                                    className={`issue-pill issue-pill-${tag.tone}`}
                                  >
                                    {tag.label}
                                  </span>
                                )
                              )}
                            </div>
                          )}
                        </div>
                      )}
                    </article>
                  );
                })}
              </div>

              <div className="desktop-table-wrap">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>标的</th>
                      <th>状态 / 类型</th>
                      <th className="col-num">现价 / 参考价</th>
                      <th className="col-num">现价偏差</th>
                      <th className="col-num">开盘 / 参考开盘</th>
                      <th className="col-num">开盘偏差</th>
                      <th className="col-num">延迟</th>
                      <th>降级原因与异常</th>
                    </tr>
                  </thead>
                  <tbody>
                    {visibleChecks.map((item) => {
                      const priceDiffTone = diffSeverity(
                        item.price_diff_pct,
                        0.15
                      );
                      const openDiffTone = diffSeverity(
                        item.open_diff_pct,
                        0.1
                      );
                      const qtTone = quoteTypeTone(item.quote_type);
                      return (
                        <tr key={`${item.market}-${item.symbol}`}>
                          <td>
                            <div className="table-symbol">
                              <span
                                className={`status-dot dot-${item.status}`}
                              />
                              <div>
                                <div className="symbol-name-row">
                                  <span className="symbol-name">
                                    {item.name}
                                  </span>
                                  {showMarketBadge && (
                                    <span className="market-chip">
                                      {MARKET_LABEL[item.market]}
                                    </span>
                                  )}
                                </div>
                                <div className="symbol-code mono num">
                                  {item.symbol}
                                </div>
                              </div>
                            </div>
                          </td>
                          <td>
                            <div className="cell-stack">
                              <span
                                className={`status-badge status-${item.status}`}
                              >
                                {STATUS_LABEL[item.status]}
                              </span>
                              <span className={`tag tag-${qtTone}`}>
                                {quoteTypeLabel(item.quote_type)}
                              </span>
                            </div>
                          </td>
                          <td className="col-num num">
                            <div>
                              {formatPrice(item.price, item.asset_class)}
                            </div>
                            <div className="table-sub">
                              {formatPrice(item.ref_price, item.asset_class)}
                              {item.ref_source ? ` (${refSourceLabel(item.ref_source)})` : ""}
                            </div>
                          </td>
                          <td className="col-num num">
                            <span
                              className={`diff-pill diff-${priceDiffTone}`}
                            >
                              {formatSignedPct(item.price_diff_pct)}
                            </span>
                          </td>
                          <td className="col-num num">
                            <div>
                              {formatPrice(item.open_price, item.asset_class)}
                            </div>
                            <div className="table-sub">
                              {formatPrice(item.ref_open, item.asset_class)}
                            </div>
                          </td>
                          <td className="col-num num">
                            <span className={`diff-pill diff-${openDiffTone}`}>
                              {formatSignedPct(item.open_diff_pct)}
                            </span>
                          </td>
                          <td className="col-num num">
                            <div>{formatLatency(item.latency_ms)}</div>
                            {item.as_of && (
                              <div className="table-sub mono">
                                {formatTimeOnly(item.as_of)}
                              </div>
                            )}
                          </td>
                          <td>
                            {item.fallback_reason || item.issues.length > 0 ? (
                              <div className="issue-tag-row">
                                {item.fallback_reason && (
                                  <span className="tag tag-degraded">
                                    回退: {item.fallback_reason}
                                  </span>
                                )}
                                {item.issues.length > 0 && (
                                  <div className={`inline-error-box inline-error-${item.status}`}>
                                    {item.issues.join("；")}
                                  </div>
                                )}
                              </div>
                            ) : (
                              <span className="table-sub">正常</span>
                            )}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </>
          )}
        </div>

        {slots.length > 0 && (
          <div className="subsection">
            <div className="subsection-title-row">
              <div className="subsection-title">
                不同交易时段健康度
                <span className="count-badge mono num">{slots.length}</span>
              </div>
              {slots.length > 6 && (
                <button
                  type="button"
                  className="btn btn-ghost-sm"
                  onClick={() => setShowAllSlots((prev) => !prev)}
                >
                  {showAllSlots ? "收起时段" : `展开全部 ${slots.length} 个时段`}
                </button>
              )}
            </div>
            <div className="slot-grid">
              {visibleSlots.map((slot) => (
                <div
                  key={`${slot.market}-${slot.slot_id}`}
                  className={`slot-card slot-border-${slot.status}`}
                >
                  <div className="slot-top">
                    <div className="slot-name-group">
                      <span className={`status-dot dot-${slot.status}`} />
                      <span className="slot-label">{slot.label}</span>
                      {showMarketBadge && (
                        <span className="market-chip">
                          {MARKET_LABEL[slot.market]}
                        </span>
                      )}
                    </div>
                    <span className={`status-text text-${slot.status}`}>
                      {STATUS_LABEL[slot.status]}
                    </span>
                  </div>
                  <div className="slot-window mono num">{slot.window}</div>
                  <div className="slot-metrics num">
                    <div>
                      <span className="metric-key">可用率</span>
                      <strong className="metric-val">
                        {formatPct(slot.availability_pct)}
                      </strong>
                    </div>
                    <div>
                      <span className="metric-key">P95</span>
                      <strong className="metric-val">
                        {formatLatency(slot.p95_latency_ms)}
                      </strong>
                    </div>
                    <div>
                      <span className="metric-key">降级</span>
                      <strong
                        className={`metric-val ${slot.degraded_count > 0 ? "text-degraded" : ""}`}
                      >
                        {slot.degraded_count}
                      </strong>
                    </div>
                  </div>
                </div>
              ))}
            </div>
          </div>
        )}
      </div>
    </section>
  );
}
