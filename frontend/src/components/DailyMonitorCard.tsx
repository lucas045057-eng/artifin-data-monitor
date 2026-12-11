import { useState } from "react";
import {
  DAY_CELL_LABEL,
  MARKET_LABEL,
  STATUS_LABEL,
  finalityLabel,
  formatDateShort,
  formatMinutes,
  formatMinutesCompact,
  formatPct,
  formatTimeOnly,
  summarizeIssues,
} from "../format";
import type {
  DailyDayCell,
  DailySymbolCompleteness,
  DailyTimelinessPoint,
  Market,
  MarketFilter,
  ProbeStatus,
} from "../types";

interface DailyMonitorCardProps {
  completeness: DailySymbolCompleteness[];
  timeliness: DailyTimelinessPoint[];
  selectedMarket: MarketFilter;
}

function defaultSelectedDay(days: DailyDayCell[]): string | null {
  for (let i = days.length - 1; i >= 0; i -= 1) {
    const cell = days[i];
    if (cell && cell.status !== "ok") return cell.trade_date;
  }
  const latest = days[days.length - 1];
  return latest ? latest.trade_date : null;
}

function terminalStatusColor(status: ProbeStatus): string {
  switch (status) {
    case "ok":
      return "var(--color-term-up)";
    case "degraded":
      return "var(--color-term-gold)";
    case "failed":
      return "var(--color-term-down)";
    default: {
      const _exhaustive: never = status;
      return _exhaustive;
    }
  }
}

interface TimelinessChartProps {
  points: DailyTimelinessPoint[];
  selectedKey: string | null;
  onSelectPoint: (key: string) => void;
}

function TimelinessSvgChart({
  points,
  selectedKey,
  onSelectPoint,
}: TimelinessChartProps) {
  const ordered = [...points].sort((a, b) =>
    a.trade_date.localeCompare(b.trade_date)
  );
  if (ordered.length === 0) {
    return (
      <div className="terminal-empty-box">暂无收盘落库时效记录</div>
    );
  }

  const width = 640;
  const height = 216;
  const padTop = 24;
  const padRight = 22;
  const padBottom = 34;
  const padLeft = 44;
  const plotW = width - padLeft - padRight;
  const plotH = height - padTop - padBottom;

  const sla = ordered[ordered.length - 1]?.sla_minutes ?? 90;
  const dataMax = ordered.reduce((acc, pt) => {
    const t1 = pt.t1_provisional_minutes ?? 0;
    const t2 = pt.t2_final_minutes ?? 0;
    return Math.max(acc, t1, t2, pt.sla_minutes);
  }, sla);
  const yMax = Math.max(Math.ceil((dataMax * 1.2) / 15) * 15, 30);

  const xAt = (idx: number): number => {
    if (ordered.length === 1) return padLeft + plotW / 2;
    return padLeft + (idx / (ordered.length - 1)) * plotW;
  };
  const yAt = (minutes: number): number => {
    const clamped = Math.max(0, Math.min(minutes, yMax));
    return padTop + plotH - (clamped / yMax) * plotH;
  };

  const yTicks = [0, Math.round(yMax / 2), yMax];
  const slaY = yAt(sla);

  const t2Coords: {
    x: number;
    y: number;
    point: DailyTimelinessPoint;
    key: string;
  }[] = [];
  for (let i = 0; i < ordered.length; i += 1) {
    const pt = ordered[i];
    if (!pt || pt.t2_final_minutes === null) continue;
    t2Coords.push({
      x: xAt(i),
      y: yAt(pt.t2_final_minutes),
      point: pt,
      key: `${pt.market}-${pt.trade_date}`,
    });
  }

  const polylinePoints = t2Coords
    .map((c) => `${c.x.toFixed(1)},${c.y.toFixed(1)}`)
    .join(" ");
  const barWidth = Math.min(
    20,
    Math.max(8, plotW / Math.max(ordered.length * 2.4, 1))
  );
  const labelStride = ordered.length > 10 ? Math.ceil(ordered.length / 6) : 1;

  return (
    <div className="chart-wrap">
      <svg
        className="timeliness-svg"
        viewBox={`0 0 ${width} ${height}`}
        role="img"
        aria-label="收盘落库耗时 T1 与 T2 趋势图"
      >
        {yTicks.map((tick) => {
          const y = yAt(tick);
          return (
            <g key={tick}>
              <line
                x1={padLeft}
                y1={y}
                x2={width - padRight}
                y2={y}
                className="chart-grid-line"
              />
              <text
                x={padLeft - 8}
                y={y + 4}
                textAnchor="end"
                className="chart-axis-text"
              >
                {tick}m
              </text>
            </g>
          );
        })}

        <line
          x1={padLeft}
          y1={slaY}
          x2={width - padRight}
          y2={slaY}
          className="chart-sla-line"
        />
        <text
          x={width - padRight}
          y={slaY - 6}
          textAnchor="end"
          className="chart-sla-label"
        >
          SLA {sla}m
        </text>

        {ordered.map((pt, idx) => {
          const x = xAt(idx);
          const key = `${pt.market}-${pt.trade_date}`;
          const isSelected = selectedKey === key;
          const showLabel =
            idx % labelStride === 0 || idx === ordered.length - 1;
          return (
            <g key={key}>
              {pt.t1_provisional_minutes !== null && (
                <rect
                  x={x - barWidth / 2}
                  y={yAt(pt.t1_provisional_minutes)}
                  width={barWidth}
                  height={Math.max(2, yAt(0) - yAt(pt.t1_provisional_minutes))}
                  rx={2}
                  className={`chart-t1-bar ${isSelected ? "is-selected" : ""}`}
                />
              )}
              {showLabel && (
                <text
                  x={x}
                  y={height - 10}
                  textAnchor="middle"
                  className="chart-axis-text"
                >
                  {formatDateShort(pt.trade_date)}
                </text>
              )}
            </g>
          );
        })}

        {t2Coords.length > 1 && (
          <polyline
            points={polylinePoints}
            fill="none"
            className="chart-t2-line"
          />
        )}

        {ordered.map((pt, idx) => {
          const x = xAt(idx);
          const key = `${pt.market}-${pt.trade_date}`;
          const isSelected = selectedKey === key;
          const yVal =
            pt.t2_final_minutes ?? pt.t1_provisional_minutes ?? 0;
          const cy = yAt(yVal);
          return (
            <g
              key={`hit-${key}`}
              className="chart-hit-target"
              onClick={() => onSelectPoint(key)}
            >
              <rect
                x={x - 16}
                y={padTop}
                width={32}
                height={plotH}
                fill="transparent"
              />
              {pt.t2_final_minutes !== null && (
                <>
                  {isSelected && (
                    <circle
                      cx={x}
                      cy={cy}
                      r={9}
                      fill="none"
                      stroke={terminalStatusColor(pt.status)}
                      strokeWidth={1.8}
                      opacity={0.5}
                    />
                  )}
                  <circle
                    cx={x}
                    cy={cy}
                    r={isSelected ? 5.5 : 4.2}
                    fill={terminalStatusColor(pt.status)}
                    stroke="var(--color-term)"
                    strokeWidth={1.8}
                  />
                </>
              )}
            </g>
          );
        })}
      </svg>
    </div>
  );
}

function statusOrder(status: ProbeStatus): number {
  if (status === "failed") return 0;
  if (status === "degraded") return 1;
  return 2;
}

export function DailyMonitorCard({
  completeness,
  timeliness,
  selectedMarket,
}: DailyMonitorCardProps) {
  const [selectedDayBySymbol, setSelectedDayBySymbol] = useState<
    Record<string, string>
  >({});
  const [chartMarketOverride, setChartMarketOverride] = useState<Market | null>(
    null
  );
  const [selectedPointKey, setSelectedPointKey] = useState<string | null>(null);

  const showMarketBadge = selectedMarket === "ALL";
  const sortedCompleteness = [...completeness].sort(
    (a, b) => statusOrder(a.status) - statusOrder(b.status)
  );

  const availableChartMarkets: Market[] = [];
  const latestByMarket = new Map<Market, DailyTimelinessPoint>();
  for (const pt of timeliness) {
    if (!availableChartMarkets.includes(pt.market)) {
      availableChartMarkets.push(pt.market);
    }
    const prev = latestByMarket.get(pt.market);
    if (!prev || pt.trade_date >= prev.trade_date) {
      latestByMarket.set(pt.market, pt);
    }
  }

  const defaultAllMarket: Market | null =
    availableChartMarkets.find((m) => latestByMarket.get(m)?.status === "failed") ??
    availableChartMarkets.find((m) => latestByMarket.get(m)?.status === "degraded") ??
    availableChartMarkets.find(
      (m) => latestByMarket.get(m)?.t2_final_minutes !== null
    ) ??
    availableChartMarkets[0] ??
    null;

  const activeChartMarket: Market | null =
    selectedMarket !== "ALL"
      ? selectedMarket
      : chartMarketOverride && availableChartMarkets.includes(chartMarketOverride)
        ? chartMarketOverride
        : defaultAllMarket;

  const chartPoints = activeChartMarket
    ? timeliness.filter((pt) => pt.market === activeChartMarket)
    : timeliness;

  const sortedRecent = [...chartPoints].sort((a, b) =>
    b.trade_date.localeCompare(a.trade_date)
  );
  const activePoint =
    chartPoints.find(
      (pt) => `${pt.market}-${pt.trade_date}` === selectedPointKey
    ) ??
    sortedRecent[0] ??
    null;

  return (
    <section className="panel" aria-labelledby="daily-section-title">
      <div className="panel-header">
        <div>
          <h3 id="daily-section-title" className="panel-title">
            日线 30 天完整度与收盘时效
          </h3>
          <p className="panel-subtitle">
            点击任意日期色块查看字段缺口、终态状态与异常摘要
          </p>
        </div>
        <div className="legend-row" aria-label="日线图例">
          <span className="legend-item">
            <span className="legend-swatch cell-ok" />
            完整
          </span>
          <span className="legend-item">
            <span className="legend-swatch cell-degraded" />
            降级
          </span>
          <span className="legend-item">
            <span className="legend-swatch cell-failed" />
            缺失
          </span>
          <span className="legend-item">
            <span className="legend-swatch cell-suspended" />
            停牌
          </span>
        </div>
      </div>

      <div className="panel-body">
        <div className="subsection">
          <div className="subsection-title">
            标的日线完整度热力图
            <span className="count-badge mono num">{completeness.length}</span>
          </div>

          {sortedCompleteness.length === 0 ? (
            <div className="empty-box">暂无日线完整度检查数据</div>
          ) : (
            <div className="heatmap-symbol-list">
              {sortedCompleteness.map((sym) => {
                const symKey = `${sym.market}-${sym.symbol}`;
                const activeDate =
                  selectedDayBySymbol[symKey] ?? defaultSelectedDay(sym.days);
                const activeCell =
                  sym.days.find((d) => d.trade_date === activeDate) ?? null;

                return (
                  <article
                    key={symKey}
                    className={`heatmap-card item-border-${sym.status}`}
                  >
                    <div className="heatmap-card-head">
                      <div className="symbol-block">
                        <div className="symbol-line">
                          <span className={`status-dot dot-${sym.status}`} />
                          <span className="symbol-name">{sym.name}</span>
                          <span className="symbol-code mono num">
                            {sym.symbol}
                          </span>
                          {showMarketBadge && (
                            <span className="market-chip">
                              {MARKET_LABEL[sym.market]}
                            </span>
                          )}
                        </div>
                      </div>
                      <div className="heatmap-head-right num">
                        <span className={`status-badge status-${sym.status}`}>
                          {STATUS_LABEL[sym.status]}
                        </span>
                        <span className="days-ratio mono">
                          {sym.present_days}/{sym.expected_days} 天
                        </span>
                      </div>
                    </div>

                    {sym.issues.length > 0 && (
                      <div className="issue-tag-pills">
                        {summarizeIssues(sym.issues).tags.map((tag, idx) => (
                          <span
                            key={idx}
                            className={`issue-pill issue-pill-${tag.tone}`}
                          >
                            {tag.label}
                          </span>
                        ))}
                      </div>
                    )}

                    <div className="field-stats-row num">
                      <span className="stat-chip">
                        开盘 <strong>{formatPct(sym.open_complete_pct)}</strong>
                      </span>
                      <span className="stat-chip">
                        收盘 <strong>{formatPct(sym.close_complete_pct)}</strong>
                      </span>
                      <span
                        className={`stat-chip ${sym.pe_complete_pct < 95 ? "stat-chip-warn" : ""}`}
                      >
                        PE <strong>{formatPct(sym.pe_complete_pct)}</strong>
                      </span>
                      <span
                        className={`stat-chip ${sym.missing_dates.length > 0 ? "stat-chip-danger" : ""}`}
                      >
                        缺失 <strong>{sym.missing_dates.length}</strong> 天
                      </span>
                      <span
                        className={`stat-chip ${sym.provisional_stale_dates.length > 0 ? "stat-chip-warn" : ""}`}
                      >
                        滞留暂定{" "}
                        <strong>{sym.provisional_stale_dates.length}</strong>
                      </span>
                    </div>

                    {sym.days.length > 0 && (
                      <div className="heatmap-range mono num">
                        <span>{sym.days[0]?.trade_date}</span>
                        <span>点击色块查看当日明细</span>
                        <span>{sym.days[sym.days.length - 1]?.trade_date}</span>
                      </div>
                    )}

                    <div
                      className="heatmap-grid"
                      role="group"
                      aria-label={`${sym.name} 30天日线状态`}
                    >
                      {sym.days.map((cell) => {
                        const isSelected =
                          activeCell?.trade_date === cell.trade_date;
                        return (
                          <button
                            key={cell.trade_date}
                            type="button"
                            className={`heatmap-cell cell-${cell.status} ${isSelected ? "is-selected" : ""}`}
                            aria-pressed={isSelected}
                            aria-label={`${cell.trade_date} ${DAY_CELL_LABEL[cell.status]}`}
                            onClick={() =>
                              setSelectedDayBySymbol((prev) => ({
                                ...prev,
                                [symKey]: cell.trade_date,
                              }))
                            }
                          >
                            <span className="cell-day-num mono num">
                              {cell.trade_date.slice(8, 10)}
                            </span>
                          </button>
                        );
                      })}
                    </div>

                    {activeCell && (
                      <div className="day-inspector">
                        <div className="day-inspector-top num">
                          <span className="inspector-date mono">
                            {activeCell.trade_date}
                          </span>
                          <span
                            className={`day-status-pill day-pill-${activeCell.status}`}
                          >
                            {DAY_CELL_LABEL[activeCell.status]}
                          </span>
                          <span className="inspector-finality">
                            状态: {finalityLabel(activeCell.finality)}
                          </span>
                        </div>
                        <div className="day-inspector-detail">
                          {activeCell.missing_fields.length > 0 ? (
                            <div className="issue-tag-row">
                              <span className="metric-key">缺失字段:</span>
                              {activeCell.missing_fields.map((field) => (
                                <span key={field} className="issue-chip mono num">
                                  {field}
                                </span>
                              ))}
                            </div>
                          ) : (
                            <span className="inspector-ok-note">
                              OHLCV / 估值字段齐全
                            </span>
                          )}
                          {activeCell.issue_summary && (
                            <div className="inspector-summary">
                              {activeCell.issue_summary}
                            </div>
                          )}
                        </div>
                      </div>
                    )}
                  </article>
                );
              })}
            </div>
          )}
        </div>

        <div id="section-daily-time" className="timeliness-terminal" aria-label="收盘落库时效遥测">
          <div className="timeliness-terminal-head">
            <div className="timeliness-terminal-title-group">
              <div className="terminal-eyebrow mono">
                POST-CLOSE TELEMETRY
                {activeChartMarket ? ` · ${MARKET_LABEL[activeChartMarket]}` : ""}
              </div>
              <div className="terminal-title">收盘落库时效趋势</div>
              <div className="chart-legend">
                <span className="terminal-legend-item">
                  <span className="legend-swatch swatch-t1" />
                  T1 暂定
                </span>
                <span className="terminal-legend-item">
                  <span className="legend-swatch swatch-t2" />
                  T2 终态
                </span>
                <span className="terminal-legend-item">
                  <span className="legend-line swatch-sla" />
                  SLA 阈值
                </span>
              </div>
            </div>

            {selectedMarket === "ALL" && availableChartMarkets.length > 1 && (
              <div
                className="terminal-tabs"
                role="group"
                aria-label="时效市场切换"
              >
                {availableChartMarkets.map((mkt) => (
                  <button
                    key={mkt}
                    type="button"
                    className={`terminal-tab ${activeChartMarket === mkt ? "is-active" : ""}`}
                    aria-pressed={activeChartMarket === mkt}
                    onClick={() => {
                      setChartMarketOverride(mkt);
                      setSelectedPointKey(null);
                    }}
                  >
                    {MARKET_LABEL[mkt]}
                  </button>
                ))}
              </div>
            )}
          </div>

          <div className="timeliness-terminal-body">
            <TimelinessSvgChart
              points={chartPoints}
              selectedKey={
                activePoint
                  ? `${activePoint.market}-${activePoint.trade_date}`
                  : null
              }
              onSelectPoint={(key) => setSelectedPointKey(key)}
            />

            {activePoint && (
              <div className="terminal-inspector num">
                <div className="day-inspector-top">
                  <span className="terminal-inspector-date mono">
                    {activePoint.trade_date} ({MARKET_LABEL[activePoint.market]}{" "}
                    收盘 {activePoint.market_close_time})
                  </span>
                  <span
                    className={`terminal-status-badge terminal-status-${activePoint.status}`}
                  >
                    {STATUS_LABEL[activePoint.status]}
                  </span>
                </div>
                <div className="terminal-inspector-metrics mono">
                  <span className="terminal-metric-t1">
                    T1 暂定: {formatMinutes(activePoint.t1_provisional_minutes)}
                  </span>
                  <span className="terminal-metric-t2">
                    T2 终态: {formatMinutes(activePoint.t2_final_minutes)}
                  </span>
                  <span>SLA: {activePoint.sla_minutes} 分钟</span>
                  {activePoint.ingested_at && (
                    <span>落库: {formatTimeOnly(activePoint.ingested_at)}</span>
                  )}
                </div>
                {activePoint.note && (
                  <div className="terminal-inspector-summary">
                    {activePoint.note}
                  </div>
                )}
              </div>
            )}

            {sortedRecent.length > 0 && (
              <div className="timeliness-list">
                {sortedRecent.slice(0, 7).map((pt) => {
                  const key = `${pt.market}-${pt.trade_date}`;
                  const isSelected =
                    activePoint?.market === pt.market &&
                    activePoint?.trade_date === pt.trade_date;
                  return (
                    <button
                      key={key}
                      type="button"
                      className={`timeliness-row ${isSelected ? "is-selected" : ""}`}
                      onClick={() => setSelectedPointKey(key)}
                    >
                      <div className="timeliness-row-left num">
                        <span
                          className={`status-dot terminal-dot-${pt.status}`}
                        />
                        <span className="timeliness-date mono">
                          {pt.trade_date}
                        </span>
                        {showMarketBadge && (
                          <span className="terminal-market-chip">
                            {MARKET_LABEL[pt.market]}
                          </span>
                        )}
                      </div>
                      <div className="timeliness-row-right mono num">
                        <span className="t-metric t-metric-t1">
                          T1 {formatMinutesCompact(pt.t1_provisional_minutes)}
                        </span>
                        <span
                          className={`t-metric t-metric-strong terminal-text-${pt.status}`}
                        >
                          T2 {formatMinutesCompact(pt.t2_final_minutes)}
                        </span>
                        <span className="t-sla">SLA {pt.sla_minutes}m</span>
                      </div>
                    </button>
                  );
                })}
              </div>
            )}
          </div>
        </div>
      </div>
    </section>
  );
}
