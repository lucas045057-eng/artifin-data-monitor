import { MARKET_TABS, STATUS_LABEL, formatLatency, formatTimeOnly } from "../format";
import type { DashboardSnapshot, MarketFilter, ThemeMode } from "../types";

interface HeaderBarProps {
  snapshot: DashboardSnapshot | null;
  selectedMarket: MarketFilter;
  onSelectMarket: (market: MarketFilter) => void;
  onRunProbes: () => void;
  isProbing: boolean;
  theme: ThemeMode;
  onToggleTheme: () => void;
  demoBannerDismissed: boolean;
  onDismissDemoBanner: () => void;
  probeNotice: string | null;
}

export function HeaderBar({
  snapshot,
  selectedMarket,
  onSelectMarket,
  onRunProbes,
  isProbing,
  theme,
  onToggleTheme,
  demoBannerDismissed,
  onDismissDemoBanner,
  probeNotice,
}: HeaderBarProps) {
  const overallStatus = snapshot?.overall_status ?? "ok";
  const isDemo = snapshot?.mode === "demo";

  const showDemoBanner = Boolean(isDemo && snapshot && !demoBannerDismissed);

  return (
    <>
      <header className="header-shell">
        <div className="header-inner">
        <div className="header-top">
          <div className="brand-block">
            <div className="brand-title-row">
              <h1 className="brand-title">ARTI DATA 状态看板</h1>
              {snapshot && (
                <span
                  className={`status-pill status-${overallStatus}`}
                  aria-label={`全局状态 ${STATUS_LABEL[overallStatus]}`}
                >
                  <span className={`status-dot dot-${overallStatus}`} />
                  {STATUS_LABEL[overallStatus]}
                </span>
              )}
              {snapshot && (
                <span
                  className={`mode-badge ${isDemo ? "mode-demo" : "mode-live"}`}
                >
                  {isDemo ? "Demo 演示" : "Live 实时"}
                </span>
              )}
            </div>
            <div className="brand-meta num">
              {snapshot ? (
                <>
                  <span>更新 {formatTimeOnly(snapshot.generated_at)}</span>
                  <span className="meta-sep">·</span>
                  <span
                    className={
                      snapshot.healthz_ok ? "text-ok" : "text-failed"
                    }
                  >
                    /healthz {snapshot.healthz_ok ? "OK" : "ERR"}
                    {snapshot.healthz_latency_ms !== null
                      ? ` ${formatLatency(snapshot.healthz_latency_ms)}`
                      : ""}
                  </span>
                </>
              ) : (
                <span>正在同步监测快照...</span>
              )}
            </div>
          </div>

          <div className="header-actions">
            <button
              type="button"
              className="btn btn-primary"
              onClick={onRunProbes}
              disabled={isProbing}
            >
              <svg
                className={`icon-sm ${isProbing ? "spin" : ""}`}
                viewBox="0 0 20 20"
                fill="none"
                aria-hidden="true"
              >
                <path
                  d="M16.5 10a6.5 6.5 0 1 1-1.9-4.6M16.5 3.5v3h-3"
                  stroke="currentColor"
                  strokeWidth="1.8"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                />
              </svg>
              <span>{isProbing ? "复测中..." : "立即复测"}</span>
            </button>

            <button
              type="button"
              className="btn btn-icon"
              onClick={onToggleTheme}
              aria-label={theme === "light" ? "切换到深色主题" : "切换到浅色主题"}
              title={theme === "light" ? "深色模式" : "浅色模式"}
            >
              {theme === "light" ? (
                <svg className="icon-md" viewBox="0 0 20 20" fill="none" aria-hidden="true">
                  <path
                    d="M15.8 12.6A6.5 6.5 0 0 1 7.4 4.2a6.5 6.5 0 1 0 8.4 8.4Z"
                    stroke="currentColor"
                    strokeWidth="1.7"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                  />
                </svg>
              ) : (
                <svg className="icon-md" viewBox="0 0 20 20" fill="none" aria-hidden="true">
                  <circle cx="10" cy="10" r="3.5" stroke="currentColor" strokeWidth="1.7" />
                  <path
                    d="M10 2.5v1.8M10 15.7v1.8M2.5 10h1.8M15.7 10h1.8M4.7 4.7l1.3 1.3M14 14l1.3 1.3M15.3 4.7 14 6M6 14l-1.3 1.3"
                    stroke="currentColor"
                    strokeWidth="1.7"
                    strokeLinecap="round"
                  />
                </svg>
              )}
            </button>
          </div>
        </div>

        <nav className="market-tabs" aria-label="市场筛选">
          {MARKET_TABS.map((tab) => {
            const active = selectedMarket === tab.value;
            return (
              <button
                key={tab.value}
                type="button"
                className={`market-tab ${active ? "is-active" : ""}`}
                aria-pressed={active}
                onClick={() => onSelectMarket(tab.value)}
              >
                {tab.label}
              </button>
            );
          })}
        </nav>
      </div>
    </header>
    {(showDemoBanner || probeNotice) && (
      <div className="notice-strip">
        {showDemoBanner && snapshot && (
          <div className="demo-banner" role="status">
            <div className="demo-banner-body">
              <div className="demo-banner-title">
                <span className="status-dot dot-degraded" />
                <span>当前处于演示模式 (Demo)</span>
                <span className="demo-healthz-chip num">
                  实时 /healthz:{" "}
                  {snapshot.healthz_ok ? "正常" : "异常"}{" "}
                  {snapshot.healthz_latency_ms !== null
                    ? formatLatency(snapshot.healthz_latency_ms)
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
              onClick={onDismissDemoBanner}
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
      </div>
    )}
    </>
  );
}
