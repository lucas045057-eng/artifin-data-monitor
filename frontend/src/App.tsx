import { useCallback, useEffect, useRef, useState } from "react";
import { fetchDashboard, runProbes } from "./api";
import { AlertHistoryCard } from "./components/AlertHistoryCard";
import { DailyMonitorCard } from "./components/DailyMonitorCard";
import { DemoOverviewBanner } from "./components/DemoOverviewBanner";
import { FeishuCardModal } from "./components/FeishuCardModal";
import { HeaderBar } from "./components/HeaderBar";
import { PlatformStatusCard } from "./components/PlatformStatusCard";
import { QuoteMonitorCard } from "./components/QuoteMonitorCard";
import {
  STATUS_LABEL,
  formatLatency,
  formatLocalUtcOffset,
  formatTimeOnly,
} from "./format";
import type { DashboardLoadState, MarketFilter, ThemeMode } from "./types";

const THEME_STORAGE_KEY = "arti-monitor-theme";

function readInitialTheme(): ThemeMode {
  try {
    const saved = localStorage.getItem(THEME_STORAGE_KEY);
    return saved === "dark" ? "dark" : "light";
  } catch {
    return "light";
  }
}

interface ModalPreviewState {
  title: string;
  payload: Record<string, unknown>;
}

export function App() {
  const [selectedMarket, setSelectedMarket] = useState<MarketFilter>("ALL");
  const [theme, setTheme] = useState<ThemeMode>(readInitialTheme);
  const [loadState, setLoadState] = useState<DashboardLoadState>({
    kind: "loading",
  });
  const [isProbing, setIsProbing] = useState(false);
  const [probeNotice, setProbeNotice] = useState<string | null>(null);
  const [demoBannerDismissed, setDemoBannerDismissed] = useState(false);
  const [modalPreview, setModalPreview] = useState<ModalPreviewState | null>(
    null
  );
  const noticeTimerRef = useRef<number | null>(null);
  const selectedMarketRef = useRef<MarketFilter>(selectedMarket);

  useEffect(() => {
    selectedMarketRef.current = selectedMarket;
  }, [selectedMarket]);

  useEffect(() => {
    return () => {
      if (noticeTimerRef.current !== null) {
        window.clearTimeout(noticeTimerRef.current);
      }
    };
  }, []);

  useEffect(() => {
    document.documentElement.setAttribute("data-theme", theme);
    const meta = document.querySelector('meta[name="theme-color"]');
    if (meta) {
      meta.setAttribute("content", theme === "dark" ? "#1d1b18" : "#f9f7f2");
    }
    try {
      localStorage.setItem(THEME_STORAGE_KEY, theme);
    } catch {
      return;
    }
  }, [theme]);

  const loadSnapshot = useCallback(
    async (market: MarketFilter, signal?: AbortSignal) => {
      setLoadState((prev) =>
        prev.kind === "ready"
          ? { ...prev, refreshing: true, refreshError: null }
          : { kind: "loading" }
      );
      try {
        const snapshot = await fetchDashboard(market, signal);
        setLoadState({
          kind: "ready",
          snapshot,
          refreshing: false,
          refreshError: null,
        });
      } catch (err: unknown) {
        if (err instanceof DOMException && err.name === "AbortError") return;
        const message =
          err instanceof Error ? err.message : "加载看板数据失败";
        setLoadState((prev) =>
          prev.kind === "ready"
            ? { ...prev, refreshing: false, refreshError: message }
            : { kind: "error", message }
        );
      }
    },
    []
  );

  useEffect(() => {
    const controller = new AbortController();
    void loadSnapshot(selectedMarket, controller.signal);
    return () => controller.abort();
  }, [selectedMarket, loadSnapshot]);

  async function handleRunProbes() {
    if (isProbing) return;
    const requestedMarket = selectedMarket;
    setIsProbing(true);
    setProbeNotice(null);
    try {
      const res = await runProbes(requestedMarket);
      if (selectedMarketRef.current === requestedMarket) {
        setLoadState({
          kind: "ready",
          snapshot: res.snapshot,
          refreshing: false,
          refreshError: null,
        });
      } else {
        void loadSnapshot(selectedMarketRef.current);
      }
      setProbeNotice(
        `已完成 ${res.runs.length} 项探针复测 (${res.mode === "live" ? "LIVE" : "DEMO"})`
      );
      if (noticeTimerRef.current !== null) {
        window.clearTimeout(noticeTimerRef.current);
      }
      noticeTimerRef.current = window.setTimeout(() => {
        setProbeNotice(null);
        noticeTimerRef.current = null;
      }, 4500);
    } catch (err: unknown) {
      const message =
        err instanceof Error ? err.message : "立即复测失败";
      setProbeNotice(`复测失败: ${message}`);
    } finally {
      setIsProbing(false);
    }
  }

  const snapshot = loadState.kind === "ready" ? loadState.snapshot : null;
  const overallStatus = snapshot?.overall_status ?? "ok";
  const isDemo = snapshot?.mode === "demo";
  const showDemoBanner = Boolean(isDemo && snapshot && !demoBannerDismissed);

  return (
    <div className="app-root">
      <HeaderBar
        snapshot={snapshot}
        selectedMarket={selectedMarket}
        onSelectMarket={setSelectedMarket}
        onRunProbes={handleRunProbes}
        isProbing={isProbing}
        theme={theme}
        onToggleTheme={() =>
          setTheme((prev) => (prev === "light" ? "dark" : "light"))
        }
      />

      <main className="main-container">
        <section className="editorial-hero" aria-label="数据状态概览">
          <h1 className="page-title">数据状态总览</h1>
          <p className="page-subtitle">
            覆盖行情接口稳定性、盘前竞价核对、过去 30 天日线完整性与收盘更新实时性。
          </p>

          <div className="hero-callout">
            <div className="hero-callout-head">
              <strong className="hero-callout-title">
                三地市场，一套质量口径
              </strong>
              {snapshot && (
                <div className="hero-callout-badges">
                  <span
                    className={`status-badge status-${overallStatus}`}
                    aria-label={`全局状态 ${STATUS_LABEL[overallStatus]}`}
                  >
                    <span className={`status-dot dot-${overallStatus}`} />
                    {STATUS_LABEL[overallStatus]}
                  </span>
                  <span
                    className={`mode-badge mono ${isDemo ? "mode-demo" : "mode-live"}`}
                  >
                    {isDemo ? "DEMO" : "LIVE"}
                  </span>
                </div>
              )}
            </div>

            <div className="hero-callout-meta num">
              <span
                className={`pulse-dot dot-${snapshot ? overallStatus : "suspended"}`}
                aria-hidden="true"
              />
              {snapshot ? (
                <span>
                  数据更新于 {formatTimeOnly(snapshot.generated_at)} ({formatLocalUtcOffset()})
                  {" · "}
                  <span
                    className={`mono ${snapshot.healthz_ok ? "text-ok" : "text-failed"}`}
                  >
                    /healthz {snapshot.healthz_ok ? "OK" : "ERR"}
                    {snapshot.healthz_latency_ms !== null
                      ? ` ${formatLatency(snapshot.healthz_latency_ms)}`
                      : ""}
                  </span>
                </span>
              ) : (
                <span>正在同步监测快照...</span>
              )}
            </div>
          </div>

          {showDemoBanner && snapshot && (
            <div className="demo-banner" role="status">
              <div className="demo-banner-body">
                <div className="demo-banner-title">
                  <span className="status-dot dot-degraded" />
                  <span>当前处于演示模式 (DEMO)</span>
                  <span className="demo-healthz-chip mono num">
                    /healthz {snapshot.healthz_ok ? "OK" : "ERR"}
                    {snapshot.healthz_latency_ms !== null
                      ? ` ${formatLatency(snapshot.healthz_latency_ms)}`
                      : ""}
                  </span>
                </div>
                <p className="demo-banner-desc">
                  {snapshot.mode_reason ||
                    "未配置 ARTI_DATA_API_KEY，行情与日线指标为演示数据，/healthz 仍为真实实时探测。"}
                </p>
              </div>
              <button
                type="button"
                className="banner-dismiss"
                onClick={() => setDemoBannerDismissed(true)}
                aria-label="收起演示模式说明"
              >
                ×
              </button>
            </div>
          )}

          {probeNotice && (
            <div className="probe-notice" role="status">
              {probeNotice}
            </div>
          )}
        </section>

        {loadState.kind === "ready" && loadState.refreshError && (
          <div className="error-strip" role="alert">
            <span>刷新失败：{loadState.refreshError}</span>
            <button
              type="button"
              className="btn btn-ghost-sm"
              onClick={() => void loadSnapshot(selectedMarket)}
            >
              重试
            </button>
          </div>
        )}

        {loadState.kind === "loading" && (
          <div className="loading-skeleton" aria-busy="true">
            <div className="kpi-grid">
              <div className="skeleton-box skeleton-kpi" />
              <div className="skeleton-box skeleton-kpi" />
              <div className="skeleton-box skeleton-kpi" />
              <div className="skeleton-box skeleton-kpi" />
            </div>
            <div className="skeleton-box skeleton-panel" />
            <div className="skeleton-box skeleton-panel" />
          </div>
        )}

        {loadState.kind === "error" && (
          <section className="panel error-panel" role="alert">
            <h2 className="panel-title">无法获取监测数据</h2>
            <p className="panel-subtitle">{loadState.message}</p>
            <button
              type="button"
              className="btn btn-primary"
              onClick={() => void loadSnapshot(selectedMarket)}
            >
              重新加载
            </button>
          </section>
        )}

        {loadState.kind === "ready" && (
          <div
            className={`dashboard-stack ${loadState.refreshing ? "is-refreshing" : ""}`}
          >
            <DemoOverviewBanner
              snapshot={loadState.snapshot}
              selectedMarket={selectedMarket}
              onPreviewCard={(title, payload) =>
                setModalPreview({ title, payload })
              }
            />

            <div id="section-quote" className="editorial-section">
              <div className="section-heading">
                <h2 className="section-heading-title">
                  01 · 行情接口观测（稳定性 · 盘前竞价 · 分时段）
                </h2>
                <p className="section-heading-desc">
                  对照外部腾讯财经核对盘前竞价与盘中最新价偏差，识别静默降级与超时。
                </p>
              </div>
              <QuoteMonitorCard
                slots={loadState.snapshot.quote_slots}
                checks={loadState.snapshot.quote_checks}
                callAuctions={loadState.snapshot.call_auction_checks}
                selectedMarket={selectedMarket}
              />
            </div>

            <div id="section-daily-comp" className="editorial-section">
              <div className="section-heading">
                <h2 className="section-heading-title">
                  02 · 日线行情监测（30 天完整性 · 收盘更新时间）
                </h2>
                <p className="section-heading-desc">
                  核查近 30 个交易日开盘/收盘/PE 缺失，以及收盘后 T1/T2 落库耗时。
                </p>
              </div>
              <DailyMonitorCard
                completeness={loadState.snapshot.daily_completeness}
                timeliness={loadState.snapshot.daily_timeliness}
                selectedMarket={selectedMarket}
              />
            </div>

            <div id="section-alerts" className="editorial-section">
              <div className="section-heading">
                <h2 className="section-heading-title">
                  03 · 飞书异常告警与推送记录
                </h2>
                <p className="section-heading-desc">
                  后台按交易时段自动触发巡检并推送飞书交互卡片，支持本地预览与一键验证。
                </p>
              </div>
              <AlertHistoryCard
                alerts={loadState.snapshot.alerts}
                activeAlerts={loadState.snapshot.summary.active_alerts}
                feishuConfigured={loadState.snapshot.feishu_configured}
                onPreviewCard={(title, payload) =>
                  setModalPreview({ title, payload })
                }
              />
            </div>

            <div id="section-platform" className="editorial-section">
              <div className="section-heading">
                <h2 className="section-heading-title">
                  04 · 平台健康与底层数据集状态
                </h2>
                <p className="section-heading-desc">
                  实时 /healthz 探针与后台 40+ 数据表同步状态（默认优先展示异常表）。
                </p>
              </div>
              <PlatformStatusCard
                healthzOk={loadState.snapshot.healthz_ok}
                healthzLatencyMs={loadState.snapshot.healthz_latency_ms}
                healthzCheckedAt={loadState.snapshot.healthz_checked_at}
                feishuConfigured={loadState.snapshot.feishu_configured}
                datasets={loadState.snapshot.platform_datasets}
              />
            </div>
          </div>
        )}
      </main>

      <footer className="app-footer num">
        <span>ARTi DATA 数据质量监测</span>
        <span className="mono">data.artifin.ai</span>
      </footer>

      <FeishuCardModal
        open={modalPreview !== null}
        title={modalPreview?.title ?? ""}
        payload={modalPreview?.payload ?? {}}
        onClose={() => setModalPreview(null)}
      />
    </div>
  );
}
