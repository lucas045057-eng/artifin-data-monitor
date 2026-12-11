import {
  MARKET_TABS,
  STATUS_LABEL,
  diffSeverity,
  formatLatency,
  formatPrice,
  formatSignedPct,
} from "../format";
import type { DashboardSnapshot, MarketFilter, ThemeMode } from "../types";

interface HeaderBarProps {
  snapshot: DashboardSnapshot | null;
  selectedMarket: MarketFilter;
  onSelectMarket: (market: MarketFilter) => void;
  onRunProbes: () => void;
  isProbing: boolean;
  theme: ThemeMode;
  onToggleTheme: () => void;
}

export function HeaderBar({
  snapshot,
  selectedMarket,
  onSelectMarket,
  onRunProbes,
  isProbing,
  theme,
  onToggleTheme,
}: HeaderBarProps) {
  const overallStatus = snapshot?.overall_status ?? "ok";
  const tickerItems = snapshot?.quote_checks ?? [];

  return (
    <div className="site-chrome">
      <div className="ticker" role="region" aria-label="实时探测行情带">
        <div className="ticker-inner">
          <div className="ticker-eyebrow">
            <span
              className={`ticker-live-dot ticker-dot-${overallStatus}`}
              aria-hidden="true"
            />
            <span>实时探测</span>
          </div>

          <div className="ticker-track num">
            {snapshot ? (
              <>
                <span className="ticker-item">
                  <span className="ticker-label">/healthz</span>
                  <span
                    className={
                      snapshot.healthz_ok ? "ticker-up" : "ticker-down"
                    }
                  >
                    {snapshot.healthz_ok ? "OK" : "ERR"}
                  </span>
                  {snapshot.healthz_latency_ms !== null && (
                    <span className="ticker-gold">
                      {formatLatency(snapshot.healthz_latency_ms)}
                    </span>
                  )}
                </span>

                {tickerItems.map((item) => {
                  const diffTone = diffSeverity(item.price_diff_pct, 0.15);
                  const deltaClass =
                    item.status === "failed" || diffTone === "failed"
                      ? "ticker-down"
                      : item.status === "degraded" || diffTone === "degraded"
                        ? "ticker-gold"
                        : "ticker-up";
                  return (
                    <span
                      key={`${item.market}-${item.symbol}`}
                      className="ticker-item"
                    >
                      <span className="ticker-label">{item.name}</span>
                      <strong className="ticker-price">
                        {formatPrice(item.price, item.asset_class)}
                      </strong>
                      <span className={deltaClass}>
                        {item.price_diff_pct !== null
                          ? formatSignedPct(item.price_diff_pct)
                          : STATUS_LABEL[item.status]}
                      </span>
                    </span>
                  );
                })}
              </>
            ) : (
              <span className="ticker-item">
                <span className="ticker-label">正在同步探针数据...</span>
              </span>
            )}
          </div>
        </div>
      </div>

      <header className="header-shell">
        <div className="header-inner">
          <div className="header-brand-row">
            <div className="brand-identity" aria-label="ARTi DATA">
              <svg
                className="brand-mark"
                viewBox="0 0 24 24"
                fill="none"
                aria-hidden="true"
              >
                <rect
                  width="24"
                  height="24"
                  rx="6"
                  className="brand-mark-bg"
                />
                <path
                  d="M11.6 5.6L15.1 18.2H12.9L12.1 15.2H9L8.2 18.2H6L9.5 5.6H11.6ZM10.55 8.7L9.5 13.2H11.6L10.55 8.7Z"
                  className="brand-mark-fg"
                />
                <path
                  d="M17.3 5.2L18 7.1L19.9 7.8L18 8.5L17.3 10.4L16.6 8.5L14.7 7.8L16.6 7.1Z"
                  className="brand-mark-spark"
                />
              </svg>
              <span className="brand-wordmark">ARTi</span>
              <span className="brand-divider" aria-hidden="true" />
              <span className="brand-sub">DATA</span>
              {snapshot && (
                <span
                  className={`status-dot dot-${overallStatus} mobile-header-dot`}
                  title={`整体状态：${STATUS_LABEL[overallStatus]}`}
                />
              )}
            </div>

            <nav
              className="market-tabs market-tabs-desktop"
              aria-label="市场筛选"
            >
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

            <div className="header-actions">
              <button
                type="button"
                className="btn btn-icon"
                onClick={onToggleTheme}
                aria-label={
                  theme === "light" ? "切换到深色主题" : "切换到浅色主题"
                }
                title={theme === "light" ? "深色模式" : "浅色模式"}
              >
                {theme === "light" ? (
                  <svg
                    className="icon-md"
                    viewBox="0 0 20 20"
                    fill="none"
                    aria-hidden="true"
                  >
                    <path
                      d="M15.8 12.6A6.5 6.5 0 0 1 7.4 4.2a6.5 6.5 0 1 0 8.4 8.4Z"
                      stroke="currentColor"
                      strokeWidth="1.6"
                      strokeLinecap="round"
                      strokeLinejoin="round"
                    />
                  </svg>
                ) : (
                  <svg
                    className="icon-md"
                    viewBox="0 0 20 20"
                    fill="none"
                    aria-hidden="true"
                  >
                    <circle
                      cx="10"
                      cy="10"
                      r="3.5"
                      stroke="currentColor"
                      strokeWidth="1.6"
                    />
                    <path
                      d="M10 2.5v1.8M10 15.7v1.8M2.5 10h1.8M15.7 10h1.8M4.7 4.7l1.3 1.3M14 14l1.3 1.3M15.3 4.7 14 6M6 14l-1.3 1.3"
                      stroke="currentColor"
                      strokeWidth="1.6"
                      strokeLinecap="round"
                    />
                  </svg>
                )}
              </button>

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
            </div>
          </div>

          <nav className="market-tabs market-tabs-mobile" aria-label="市场筛选">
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
    </div>
  );
}
