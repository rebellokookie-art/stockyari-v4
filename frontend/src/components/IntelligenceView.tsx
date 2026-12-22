import React, { useState } from "react";
import { MultiAgentExplorer } from "./MultiAgentExplorer";
import { FiiDiiHistoryResponse, IntelligenceOverview, MarketNewsItem } from "../types";

interface Props {
  intel: IntelligenceOverview | null;
  fiiHistory: FiiDiiHistoryResponse | null;
  newsItems: MarketNewsItem[];
  loading: boolean;
  onRefresh: () => void;
  onCollectFiiDii?: () => void;
  onRefreshNews?: () => void;
}

export const IntelligenceView: React.FC<Props> = ({
  intel,
  fiiHistory,
  newsItems,
  loading,
  onRefresh,
  onCollectFiiDii,
  onRefreshNews,
}) => {
  const [fiiWindow, setFiiWindow] = useState<"7d" | "30d">("7d");
  const [newsSymbolFilter, setNewsSymbolFilter] = useState<string>("");



  if (!intel) {
    return (
      <>
        <MultiAgentExplorer />
        <div className="card">
          <div className="card-title">Market Intelligence</div>
          <div className="kpi-label" style={{ marginBottom: 10 }}>
            {loading ? "Loading market intelligence, VIX, breadth, and order-flow..." : "Intelligence overview unavailable right now."}
          </div>
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
            <button className="btn btn-primary btn-sm" onClick={onRefresh} disabled={loading}>
              {loading ? "Loading..." : "Retry Intelligence"}
            </button>
            <button className="btn btn-secondary btn-sm" onClick={onCollectFiiDii}>
              Collect NSE FII/DII
            </button>
            <button className="btn btn-secondary btn-sm" onClick={onRefreshNews}>
              Refresh News
            </button>
          </div>
        </div>
        {newsItems.length > 0 && (
          <div className="card">
            <div className="card-title">Live Market News ({newsItems.length})</div>
            {newsItems.slice(0, 8).map((n, idx) => (
              <div key={n.announcement_id || idx} className="kpi-box" style={{ marginBottom: 6 }}>
                <strong>{n.symbol}</strong> · {n.headline}
              </div>
            ))}
          </div>
        )}
      </>
    );
  }

  const { regime, india_vix, fii_dii, breadth_and_sectors, symbol_microstructure } = intel;
  const fiiSummary = fiiWindow === "7d" ? fiiHistory?.summary_7d : fiiHistory?.summary_30d;
  const fiiRows = (fiiHistory?.history || []).slice(0, fiiWindow === "7d" ? 7 : 30);
  const filteredNews = newsSymbolFilter.trim()
    ? newsItems.filter((n) => n.symbol.includes(newsSymbolFilter.trim().toUpperCase()))
    : newsItems;

  return (
    <>
      <MultiAgentExplorer />
      <div className="card">
        <div className="card-title">
          <span>Market Regime Synthesis</span>
          <span className={`badge ${regime.confidence > 0 ? "badge-LIVE" : "badge-UNAVAILABLE"}`}>Confidence {regime.confidence}%</span>
        </div>
        <div className="row" style={{ marginBottom: 8 }}>
          <div style={{ fontSize: 18, fontWeight: 800 }}>{regime.label.replace(/_/g, " ")}</div>
          <div className={`tabular ${regime.nifty_change_pct >= 0 ? "text-green" : "text-red"}`} style={{ fontWeight: 700 }}>
            NIFTY {regime.nifty_change_pct >= 0 ? "+" : ""}
            {regime.nifty_change_pct}%
          </div>
        </div>
        <div style={{ fontSize: 13, marginBottom: 8 }}>{regime.summary}</div>
        <div style={{ display: "flex", flexDirection: "column", gap: 4, fontSize: 12, color: "var(--muted)" }}>
          {regime.evidence.map((ev, i) => (
            <div key={i}>• {ev}</div>
          ))}
        </div>
      </div>

      <div className="grid-2">
        <div className="card">
          <div className="card-title">
            <span>India VIX & Volatility</span>
            <span className={`badge badge-${india_vix.status}`}>{india_vix.status}</span>
          </div>
          <div className="kpi-value">
            {india_vix.vix ?? "--"} · {india_vix.regime.replace(/_/g, " ")}
          </div>
          <div style={{ fontSize: 12, marginTop: 6 }}>{india_vix.impact}</div>
          <div className="kpi-label" style={{ marginTop: 6 }}>
            Source: {india_vix.source} · Conf {india_vix.confidence}%
          </div>
        </div>

        <div className="card">
          <div className="card-title">
            <span>FII / DII Institutional Flow</span>
            <div style={{ display: "flex", gap: 6, alignItems: "center" }}>
              <button
                className={`btn btn-sm ${fiiWindow === "7d" ? "btn-primary" : "btn-secondary"}`}
                onClick={() => setFiiWindow("7d")}
              >
                7D
              </button>
              <button
                className={`btn btn-sm ${fiiWindow === "30d" ? "btn-primary" : "btn-secondary"}`}
                onClick={() => setFiiWindow("30d")}
              >
                30D
              </button>
              {onCollectFiiDii && (
                <button className="btn btn-secondary btn-sm" onClick={onCollectFiiDii}>
                  Collect
                </button>
              )}
              <span className={`badge badge-${fii_dii.status}`}>{fii_dii.status}</span>
            </div>
          </div>
          {fiiSummary && fiiRows.length > 0 ? (
            <>
              <div className="grid-2" style={{ marginBottom: 6 }}>
                <div className="kpi-box">
                  <div className="kpi-label">{fiiWindow.toUpperCase()} FII Cash Net</div>
                  <div className={`kpi-value ${fiiSummary.fii_cash_net >= 0 ? "text-green" : "text-red"}`}>
                    ₹{fiiSummary.fii_cash_net.toFixed(1)} Cr
                  </div>
                </div>
                <div className="kpi-box">
                  <div className="kpi-label">{fiiWindow.toUpperCase()} DII Cash Net</div>
                  <div className={`kpi-value ${fiiSummary.dii_cash_net >= 0 ? "text-green" : "text-red"}`}>
                    ₹{fiiSummary.dii_cash_net.toFixed(1)} Cr
                  </div>
                </div>
              </div>
              <div style={{ display: "flex", flexDirection: "column", gap: 4, maxHeight: 140, overflowY: "auto" }}>
                {fiiRows.slice(0, 7).map((r) => (
                  <div key={r.date} className="row" style={{ fontSize: 11 }}>
                    <span className="tabular">{r.date}</span>
                    <span className={`tabular ${r.fii_cash_net >= 0 ? "text-green" : "text-red"}`}>
                      FII ₹{r.fii_cash_net >= 0 ? "+" : ""}{r.fii_cash_net}
                    </span>
                    <span className={`tabular ${r.dii_cash_net >= 0 ? "text-green" : "text-red"}`}>
                      DII ₹{r.dii_cash_net >= 0 ? "+" : ""}{r.dii_cash_net}
                    </span>
                  </div>
                ))}
              </div>
            </>
          ) : fii_dii.status === "LIVE" ? (
            <>
              <div className="grid-2" style={{ marginBottom: 6 }}>
                <div className="kpi-box">
                  <div className="kpi-label">FII Net</div>
                  <div className={`kpi-value ${(fii_dii.fii_net_cr || 0) >= 0 ? "text-green" : "text-red"}`}>
                    ₹{fii_dii.fii_net_cr} Cr
                  </div>
                </div>
                <div className="kpi-box">
                  <div className="kpi-label">DII Net</div>
                  <div className={`kpi-value ${(fii_dii.dii_net_cr || 0) >= 0 ? "text-green" : "text-red"}`}>
                    ₹{fii_dii.dii_net_cr} Cr
                  </div>
                </div>
              </div>
              <div style={{ fontSize: 12 }}>{fii_dii.summary}</div>
            </>
          ) : (
            <div style={{ fontSize: 12, color: "var(--muted)" }}>{fii_dii.summary}</div>
          )}
          <div className="kpi-label" style={{ marginTop: 6 }}>
            Source: {fii_dii.source} · Conf {fii_dii.confidence}%
          </div>
        </div>
      </div>

      <div className="card">
        <div className="card-title">
          <span>Market Breadth & Sector Heatmap</span>
          <span className={`badge badge-${breadth_and_sectors.status}`}>
            {breadth_and_sectors.market_regime || breadth_and_sectors.status}
          </span>
        </div>
        <div className="grid-4" style={{ marginBottom: 10 }}>
          <div className="kpi-box">
            <div className="kpi-label">Advances / Declines</div>
            <div className="kpi-value">
              <span className="text-green">{breadth_and_sectors.advances}</span> /{" "}
              <span className="text-red">{breadth_and_sectors.declines}</span>
            </div>
          </div>
          <div className="kpi-box">
            <div className="kpi-label">A/D Ratio</div>
            <div className="kpi-value">{breadth_and_sectors.ad_ratio}</div>
          </div>
          <div className="kpi-box">
            <div className="kpi-label">Above EMA20</div>
            <div className="kpi-value">{breadth_and_sectors.pct_above_ema20 ?? breadth_and_sectors.pct_above_ema21}%</div>
          </div>
          <div className="kpi-box">
            <div className="kpi-label">Above EMA50</div>
            <div className="kpi-value">{breadth_and_sectors.pct_above_ema50 ?? "--"}%</div>
          </div>
        </div>
        <div className="sector-heatmap">
          {breadth_and_sectors.sectors.map((sec) => (
            <div
              key={sec.sector}
              className={`sector-tile ${sec.avg_change_pct >= 0.15 ? "pos" : sec.avg_change_pct <= -0.15 ? "neg" : ""}`}
            >
              <strong style={{ fontSize: 11 }}>{sec.sector}</strong>
              <span
                className={`tabular ${sec.avg_change_pct >= 0 ? "text-green" : "text-red"}`}
                style={{ fontWeight: 700, fontSize: 13 }}
              >
                {sec.avg_change_pct >= 0 ? "+" : ""}
                {sec.avg_change_pct}%
              </span>
              <span className="kpi-label">{sec.strength}</span>
            </div>
          ))}
        </div>
      </div>

      <div className="card">
        <div className="card-title">
          <span>Order-Flow, Market Depth & Breakout Confirmation</span>
          <span className="kpi-label">Top {symbol_microstructure.length} Equities</span>
        </div>
        <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
          {symbol_microstructure.map((m) => (
            <div key={m.symbol} className="kpi-box">
              <div className="row">
                <span style={{ display: "flex", alignItems: "center", gap: 6 }}>
                  <strong>{m.symbol}</strong>
                  <span className="tabular">₹{m.ltp}</span>
                  <span className={`badge badge-${m.status}`}>{m.status}</span>
                </span>
                <span className="kpi-label">Conf {m.confidence}%</span>
              </div>
              <div style={{ fontSize: 12, marginTop: 4, display: "flex", gap: 10, flexWrap: "wrap" }}>
                <span>Breakout: <strong>{m.breakout?.state ?? "UNAVAILABLE"}</strong></span>
                <span>RVOL: <strong>{m.volume_analysis?.rvol ?? "--"}x</strong></span>
                <span>Flow: <strong>{m.order_flow?.pressure ?? "UNAVAILABLE"}</strong></span>
                {(m.order_flow as any)?.bid_ask_imbalance_ratio != null && (
                  <span>Bid/Ask: <strong>{(m.order_flow as any).bid_ask_imbalance_ratio}x</strong></span>
                )}
                {(m.order_flow as any)?.vwap_deviation_pct != null && (
                  <span>VWAP Dev: <strong>{(m.order_flow as any).vwap_deviation_pct}%</strong></span>
                )}
              </div>
              <div style={{ fontSize: 11, color: "var(--muted)", marginTop: 4 }}>
                {m.evidence[0]} · Source: {m.source}
              </div>
            </div>
          ))}
        </div>
      </div>

      <div className="card">
        <div className="card-title">
          <span>Corporate Announcements & News Catalysts</span>
          <div style={{ display: "flex", gap: 6, alignItems: "center" }}>
            <input
              className="input"
              style={{ width: 110, padding: "4px 8px", fontSize: 12 }}
              placeholder="Symbol..."
              value={newsSymbolFilter}
              onChange={(e) => setNewsSymbolFilter(e.target.value)}
            />
            {onRefreshNews && (
              <button className="btn btn-secondary btn-sm" onClick={onRefreshNews}>
                Refresh
              </button>
            )}
          </div>
        </div>
        {filteredNews.length === 0 ? (
          <div className="kpi-label">No corporate announcements ingested yet for this filter.</div>
        ) : (
          <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
            {filteredNews.slice(0, 12).map((n) => (
              <div key={n.announcement_id} className="kpi-box" style={{ fontSize: 12 }}>
                <div className="row">
                  <span>
                    <strong>{n.symbol}</strong> · {n.category}
                  </span>
                  <span className={`badge ${n.impact_level === "HIGH" ? "badge-LIVE" : "badge-DELAYED"}`}>
                    {n.impact_level}
                  </span>
                </div>
                <div style={{ marginTop: 3 }}>{n.headline}</div>
                <div className="kpi-label" style={{ marginTop: 2 }}>
                  {n.published_at} · {n.source}
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    </>
  );
};
