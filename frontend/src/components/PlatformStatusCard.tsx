import { useState } from "react";
import { fetchRuntimeConfig } from "../api";
import {
  STATUS_LABEL,
  formatInteger,
  formatLatency,
  formatTimestamp,
} from "../format";
import type { PlatformDatasetStatus, ProbeStatus } from "../types";

interface PlatformStatusCardProps {
  healthzOk: boolean;
  healthzLatencyMs: number | null;
  healthzCheckedAt: string | null;
  feishuConfigured: boolean;
  datasets: PlatformDatasetStatus[];
}

function statusOrder(status: ProbeStatus): number {
  if (status === "failed") return 0;
  if (status === "degraded") return 1;
  return 2;
}

export function PlatformStatusCard({
  healthzOk,
  healthzLatencyMs,
  healthzCheckedAt,
  feishuConfigured,
  datasets,
}: PlatformStatusCardProps) {
  const [configOpen, setConfigOpen] = useState(false);
  const [configLoading, setConfigLoading] = useState(false);
  const [configError, setConfigError] = useState<string | null>(null);
  const [runtimeConfig, setRuntimeConfig] = useState<Record<
    string,
    unknown
  > | null>(null);
  const [showAllDatasets, setShowAllDatasets] = useState(false);

  const sortedDatasets = [...datasets].sort(
    (a, b) => statusOrder(a.status) - statusOrder(b.status)
  );
  const abnormalDatasets = sortedDatasets.filter((d) => d.status !== "ok");
  const visibleDatasets =
    showAllDatasets || abnormalDatasets.length === 0
      ? sortedDatasets
      : abnormalDatasets;

  async function handleToggleConfig() {
    const nextOpen = !configOpen;
    setConfigOpen(nextOpen);
    if (!nextOpen || runtimeConfig !== null || configLoading) return;

    setConfigLoading(true);
    setConfigError(null);
    try {
      const data = await fetchRuntimeConfig();
      setRuntimeConfig(data);
    } catch (err: unknown) {
      setConfigError(
        err instanceof Error ? err.message : "加载运行配置失败"
      );
    } finally {
      setConfigLoading(false);
    }
  }

  return (
    <section className="panel" aria-labelledby="platform-section-title">
      <div className="panel-header">
        <div>
          <h3 id="platform-section-title" className="panel-title">
            平台健康与数据集同步
          </h3>
          <p className="panel-subtitle">
            实时 /healthz 探针状态与核心数据表质量门禁
          </p>
        </div>
        <div className="panel-header-right">
          {abnormalDatasets.length > 0 && datasets.length > abnormalDatasets.length && (
            <button
              type="button"
              className={`filter-pill ${!showAllDatasets ? "is-active" : ""}`}
              onClick={() => setShowAllDatasets((prev) => !prev)}
            >
              {showAllDatasets
                ? `仅看异常 (${abnormalDatasets.length})`
                : `展开全部 (${datasets.length})`}
            </button>
          )}
          <button
            type="button"
            className="filter-pill"
            aria-expanded={configOpen}
            onClick={handleToggleConfig}
          >
            {configOpen ? "收起运行配置" : "运行配置"}
          </button>
        </div>
      </div>

      <div className="panel-body">
        <div className="healthz-strip">
          <div className="healthz-main">
            <span
              className={`status-badge mono ${healthzOk ? "status-ok" : "status-failed"}`}
            >
              <span
                className={`status-dot ${healthzOk ? "dot-ok" : "dot-failed"}`}
              />
              GET /healthz {healthzOk ? "正常" : "异常"}
            </span>
            <span className="healthz-metric num">
              耗时 <strong>{formatLatency(healthzLatencyMs)}</strong>
            </span>
            <span className="healthz-metric mono num">
              探测 {formatTimestamp(healthzCheckedAt)}
            </span>
          </div>
          <span
            className={`tag ${feishuConfigured ? "tag-ok" : "tag-neutral"}`}
          >
            {feishuConfigured ? "飞书 Webhook 已接入" : "飞书 Webhook 未配置"}
          </span>
        </div>

        {configOpen && (
          <div className="config-drawer">
            {configLoading && (
              <div className="config-status mono">正在获取 /api/config ...</div>
            )}
            {configError && (
              <div className="config-status text-failed">{configError}</div>
            )}
            {runtimeConfig && (
              <pre className="json-pre mono num">
                {JSON.stringify(runtimeConfig, null, 2)}
              </pre>
            )}
          </div>
        )}

        {visibleDatasets.length === 0 ? (
          <div className="empty-box">暂无平台数据集同步状态</div>
        ) : (
          <>
            <div className="mobile-card-list">
              {visibleDatasets.map((ds) => (
                <article
                  key={ds.dataset}
                  className={`item-card item-border-${ds.status}`}
                >
                  <div className="item-head">
                    <div className="symbol-block">
                      <div className="symbol-line">
                        <span className={`status-dot dot-${ds.status}`} />
                        <span className="dataset-name mono num">
                          {ds.dataset}
                        </span>
                      </div>
                    </div>
                    <span className={`status-badge status-${ds.status}`}>
                      {STATUS_LABEL[ds.status]}
                    </span>
                  </div>

                  <div className="dataset-grid num">
                    <div>
                      <span className="metric-key">最新交易日</span>
                      <strong className="mono">
                        {ds.latest_trade_date ?? "--"}
                      </strong>
                    </div>
                    <div>
                      <span className="metric-key">今日行数</span>
                      <strong>{formatInteger(ds.rows_today)}</strong>
                    </div>
                    <div>
                      <span className="metric-key">质量门禁</span>
                      <strong className="mono">{ds.quality_gate ?? "--"}</strong>
                    </div>
                    <div>
                      <span className="metric-key">同步时间</span>
                      <strong className="mono">
                        {formatTimestamp(ds.last_sync_at)}
                      </strong>
                    </div>
                  </div>

                  {ds.note && <p className="dataset-note">{ds.note}</p>}
                </article>
              ))}
            </div>

            <div className="desktop-table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>数据集</th>
                    <th>状态</th>
                    <th className="col-num">最新交易日</th>
                    <th>质量门禁</th>
                    <th className="col-num">今日行数</th>
                    <th className="col-num">最近同步</th>
                    <th>备注</th>
                  </tr>
                </thead>
                <tbody>
                  {visibleDatasets.map((ds) => (
                    <tr key={ds.dataset}>
                      <td className="dataset-name mono num">{ds.dataset}</td>
                      <td>
                        <span className={`status-badge status-${ds.status}`}>
                          {STATUS_LABEL[ds.status]}
                        </span>
                      </td>
                      <td className="col-num mono num">
                        {ds.latest_trade_date ?? "--"}
                      </td>
                      <td>
                        <span className="tag tag-neutral mono">
                          {ds.quality_gate ?? "--"}
                        </span>
                      </td>
                      <td className="col-num num">
                        {formatInteger(ds.rows_today)}
                      </td>
                      <td className="col-num mono num">
                        {formatTimestamp(ds.last_sync_at)}
                      </td>
                      <td className="table-note">{ds.note ?? "--"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </>
        )}
      </div>
    </section>
  );
}
