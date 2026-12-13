import React from "react";
import { IntelligenceOverview } from "../types";

interface Props {
  intel: IntelligenceOverview | null;
  loading: boolean;
  onRefresh: () => void;
}

export const IntelligenceView: React.FC<Props> = ({ intel, loading, onRefresh }) => {
  if (loading && !intel) {
    return <div className="card">Loading market intelligence, VIX, breadth, and order-flow...</div>;
  }

  if (!intel) {
    return (
      <div className="card">
        <div className="card-title">Market Intelligence</div>
        <div className="kpi-label" style={{ marginBottom: 10 }}>
          Intelligence data not loaded yet.
        </div>
        <button className="btn btn-primary btn-sm" onClick={onRefresh}>
          Load Intelligence
        </button>
      </div>
    );
  }

  const { regime, india_vix, fii_dii, breadth_and_sectors, symbol_microstructure } = intel;

  return (
    <>
      <div className="card">
        <div className="card-title">
          <span>Market Regime Synthesis</span>
          <span className="badge badge-LIVE">Confidence {regime.confidence}%</span>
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
          <div className="kpi-value">{india_vix.vix ?? "--"} · {india_vix.regime.replace(/_/g, " ")}</div>
          <div style={{ fontSize: 12, marginTop: 6 }}>{india_vix.impact}</div>
          <div className="kpi-label" style={{ marginTop: 6 }}>
            Source: {india_vix.source} · Conf {india_vix.confidence}%
          </div>
        </div>

        <div className="card">
          <div className="card-title">
            <span>FII / DII Institutional Flow</span>
            <span className={`badge badge-${fii_dii.status}`}>{fii_dii.status}</span>
          </div>
          {fii_dii.status === "LIVE" ? (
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
          <span>Market Breadth & Sector Strength</span>
          <span className={`badge badge-${breadth_and_sectors.status}`}>{breadth_and_sectors.status}</span>
        </div>
        <div className="grid-4" style={{ marginBottom: 10 }}>
          <div className="kpi-box">
            <div className="kpi-label">Advances</div>
            <div className="kpi-value text-green">{breadth_and_sectors.advances}</div>
          </div>
          <div className="kpi-box">
            <div className="kpi-label">Declines</div>
            <div className="kpi-value text-red">{breadth_and_sectors.declines}</div>
          </div>
          <div className="kpi-box">
            <div className="kpi-label">A/D Ratio</div>
            <div className="kpi-value">{breadth_and_sectors.ad_ratio}</div>
          </div>
          <div className="kpi-box">
            <div className="kpi-label">Above EMA21</div>
            <div className="kpi-value">{breadth_and_sectors.pct_above_ema21}%</div>
          </div>
        </div>
        <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
          {breadth_and_sectors.sectors.map((sec) => (
            <div key={sec.sector} className="row kpi-box" style={{ fontSize: 12 }}>
              <span>
                <strong>{sec.sector}</strong> ({sec.constituents})
              </span>
              <span className={`tabular ${sec.avg_change_pct >= 0 ? "text-green" : "text-red"}`} style={{ fontWeight: 700 }}>
                {sec.avg_change_pct >= 0 ? "+" : ""}
                {sec.avg_change_pct}% · {sec.strength}
              </span>
            </div>
          ))}
        </div>
      </div>

      <div className="card">
        <div className="card-title">
          <span>Order-Flow, Volume Expansion & Breakout Confirmation</span>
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
                <span>Breakout: <strong>{m.breakout.state}</strong></span>
                <span>RVOL: <strong>{m.volume_analysis.rvol}x</strong> ({m.volume_analysis.confirmation})</span>
                <span>Order-Flow: <strong>{m.order_flow.pressure}</strong></span>
                <span>Catalysts: <strong>{m.catalysts.status}</strong></span>
              </div>
              <div style={{ fontSize: 11, color: "var(--muted)", marginTop: 4 }}>
                {m.evidence[0]} · Source: {m.source}
              </div>
            </div>
          ))}
        </div>
      </div>
    </>
  );
};
