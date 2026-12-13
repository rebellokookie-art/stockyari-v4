import React from "react";
import { X } from "lucide-react";
import { TradeDetail } from "../types";

interface Props {
  detail: TradeDetail | null;
  loading: boolean;
  onClose: () => void;
}

export const TradeDetailModal: React.FC<Props> = ({ detail, loading, onClose }) => {
  if (!loading && !detail) return null;

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal-panel" onClick={(e) => e.stopPropagation()}>
        <div className="row" style={{ marginBottom: 12 }}>
          <div>
            <div style={{ fontWeight: 800, fontSize: 17 }}>
              {detail ? `${detail.symbol} · ${detail.side} (${detail.asset_type})` : "Loading Trade Explanation..."}
            </div>
            {detail && (
              <div className="kpi-label">
                {detail.strategy_name} · Order {detail.order_id} · {detail.status}
              </div>
            )}
          </div>
          <button className="btn btn-secondary btn-sm" onClick={onClose} aria-label="Close">
            <X size={16} />
          </button>
        </div>

        {loading && <div className="kpi-label">Loading trade intelligence and audit timeline...</div>}

        {detail && (
          <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
            <div className="grid-4">
              <div className="kpi-box">
                <div className="kpi-label">Entry / Current</div>
                <div className="kpi-value" style={{ fontSize: 14 }}>
                  ₹{detail.entry_price} → ₹{detail.current_price}
                </div>
              </div>
              <div className="kpi-box">
                <div className="kpi-label">Stop-Loss (Orig)</div>
                <div className="kpi-value text-red" style={{ fontSize: 14 }}>
                  ₹{detail.stop_loss} (₹{detail.original_stop_loss})
                </div>
              </div>
              <div className="kpi-box">
                <div className="kpi-label">Target 1 / Target 2</div>
                <div className="kpi-value text-green" style={{ fontSize: 14 }}>
                  ₹{detail.target_1} / ₹{detail.target_2 ?? "--"}
                </div>
              </div>
              <div className="kpi-box">
                <div className="kpi-label">R:R / Qty (Risk)</div>
                <div className="kpi-value" style={{ fontSize: 14 }}>
                  1:{detail.risk_reward_ratio} · {detail.position_size} (₹{detail.allocated_risk})
                </div>
              </div>
            </div>

            <div className="grid-2">
              <div className="kpi-box">
                <div className="kpi-label">Unrealised P&L</div>
                <div className={`kpi-value ${detail.unrealized_pnl >= 0 ? "text-green" : "text-red"}`}>
                  ₹{detail.unrealized_pnl.toFixed(2)}
                </div>
              </div>
              <div className="kpi-box">
                <div className="kpi-label">Realised P&L (Net)</div>
                <div className={`kpi-value ${detail.realized_pnl >= 0 ? "text-green" : "text-red"}`}>
                  ₹{detail.realized_pnl.toFixed(2)}
                </div>
              </div>
            </div>

            <div className="kpi-box">
              <div className="kpi-label" style={{ marginBottom: 4 }}>Why Bot Entered</div>
              <div style={{ fontSize: 13 }}>{detail.why_entered}</div>
            </div>

            <div className="kpi-box">
              <div className="kpi-label" style={{ marginBottom: 4 }}>Why Stop-Loss & Targets Selected</div>
              <div style={{ fontSize: 13 }}>{detail.why_sl_and_targets}</div>
            </div>

            <div className="grid-2">
              <div className="kpi-box">
                <div className="kpi-label" style={{ marginBottom: 4 }}>Volume & Order-Flow Evidence</div>
                <div style={{ fontSize: 12 }}>{detail.volume_and_order_flow.volume}</div>
                <div style={{ fontSize: 12, color: "var(--muted)", marginTop: 4 }}>{detail.volume_and_order_flow.order_flow}</div>
              </div>
              <div className="kpi-box">
                <div className="kpi-label" style={{ marginBottom: 4 }}>Market Conditions & FII/DII</div>
                <div style={{ fontSize: 12 }}>
                  Regime: <strong>{detail.market_conditions?.regime || "--"}</strong>
                  {detail.market_conditions?.vix ? ` · VIX ${detail.market_conditions.vix}` : ""}
                </div>
                <div style={{ fontSize: 12, color: "var(--muted)", marginTop: 4 }}>{detail.fii_dii_context}</div>
              </div>
            </div>

            {Object.keys(detail.technical_indicators || {}).length > 0 && (
              <div className="kpi-box">
                <div className="kpi-label" style={{ marginBottom: 4 }}>Technical Indicators at Entry</div>
                <div style={{ display: "flex", gap: 12, flexWrap: "wrap", fontSize: 12 }} className="tabular">
                  {Object.entries(detail.technical_indicators).map(([k, v]) => (
                    <span key={k}>
                      <strong>{k}:</strong> {String(v)}
                    </span>
                  ))}
                </div>
              </div>
            )}

            <div className="kpi-box">
              <div className="kpi-label" style={{ marginBottom: 4 }}>Invalidation Conditions</div>
              <ul style={{ margin: 0, paddingLeft: 18, fontSize: 12 }}>
                {detail.invalidation_conditions.map((cond, i) => (
                  <li key={i}>{cond}</li>
                ))}
              </ul>
            </div>

            <div>
              <div className="card-title" style={{ marginBottom: 6 }}>
                <span>Visual Trade Timeline</span>
                <span className={`badge badge-${detail.data_status}`}>{detail.data_status}</span>
              </div>
              <div className="timeline">
                {detail.timeline.map((step, i) => (
                  <div key={i} className="timeline-step">
                    <div className={`timeline-dot ${step.status}`} />
                    <div style={{ flex: 1 }}>
                      <div className="row">
                        <strong style={{ fontSize: 12 }}>{step.stage}</strong>
                        <span className="kpi-label">{step.timestamp ? new Date(step.timestamp).toLocaleTimeString("en-IN") : "Pending"}</span>
                      </div>
                      <div style={{ fontSize: 12, color: "var(--muted)" }}>{step.detail}</div>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          </div>
        )}
      </div>
    </div>
  );
};
