import { useCallback, useEffect, useRef, useState } from "react";
import { fetchDashboard, runProbes } from "./api";
import { AlertHistoryCard } from "./components/AlertHistoryCard";
import { DailyMonitorCard } from "./components/DailyMonitorCard";
import { FeishuCardModal } from "./components/FeishuCardModal";
import { HeaderBar } from "./components/HeaderBar";
import { PlatformStatusCard } from "./components/PlatformStatusCard";
import { QuoteMonitorCard } from "./components/QuoteMonitorCard";
import { SummaryGrid } from "./components/SummaryGrid";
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
      meta.setAttribute("content", theme === "dark" ? "#0b1120" : "#f4f6f9");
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
    setIsProbing(true);
    setProbeNotice(null);
    try {
      const res = await runProbes(selectedMarket);
      setLoadState({
        kind: "ready",
        snapshot: res.snapshot,
        refreshing: false,
        refreshError: null,
      });
      setProbeNotice(
        `已完成 ${res.runs.length} 项探针复测 (${res.mode === "live" ? "Live" : "Demo"})`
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
        demoBannerDismissed={demoBannerDismissed}
        onDismissDemoBanner={() => setDemoBannerDismissed(true)}
        probeNotice={probeNotice}
      />

      <main className="main-container">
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
            <SummaryGrid
              summary={loadState.snapshot.summary}
              feishuConfigured={loadState.snapshot.feishu_configured}
            />

            <QuoteMonitorCard
              slots={loadState.snapshot.quote_slots}
              checks={loadState.snapshot.quote_checks}
              callAuctions={loadState.snapshot.call_auction_checks}
              selectedMarket={selectedMarket}
            />

            <DailyMonitorCard
              completeness={loadState.snapshot.daily_completeness}
              timeliness={loadState.snapshot.daily_timeliness}
              selectedMarket={selectedMarket}
            />

            <div className="bottom-grid">
              <PlatformStatusCard
                healthzOk={loadState.snapshot.healthz_ok}
                healthzLatencyMs={loadState.snapshot.healthz_latency_ms}
                healthzCheckedAt={loadState.snapshot.healthz_checked_at}
                feishuConfigured={loadState.snapshot.feishu_configured}
                datasets={loadState.snapshot.platform_datasets}
              />

              <AlertHistoryCard
                alerts={loadState.snapshot.alerts}
                feishuConfigured={loadState.snapshot.feishu_configured}
                onPreviewCard={(title, payload) =>
                  setModalPreview({ title, payload })
                }
              />
            </div>
          </div>
        )}
      </main>

      <footer className="app-footer num">
        <span>ARTI DATA 数据质量监测</span>
        <span>data.artifin.ai</span>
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
