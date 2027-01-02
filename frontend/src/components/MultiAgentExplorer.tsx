import React, { useEffect, useState } from "react";
import { apiFetch } from "../api";
import { formatTime } from "../market";

// One cycle asks the broker for up to six candle series, which it serves about one per second.
const AGENT_CYCLE_TIMEOUT_MS = 30000;

interface InstrumentItem {
  instrument_id: string;
  symbol: string;
  company_name: string;
  exchange: string;
  segment: string;
  sector: string;
  lot_size: number;
  tick_size: number;
  is_fo_eligible: boolean;
}

interface AgentReportItem {
  agent_id: string;
  agent_name: string;
  direction: string;
  confidence: number;
  data_status: string;
  supporting_evidence: string[];
  contradicting_evidence: string[];
  risk_observations: string[];
  status: string;
}

interface MultiAgentResponse {
  symbol: string;
  paper_only: boolean;
  risk_auditor_approved: boolean;
  disagreement_detected: boolean;
  conflicts: string[];
  unavailable_agents: string[];
  neutral_agents: string[];
  reports: AgentReportItem[];
}


interface AgentDashboardItem {
  agent_id: string;
  agent_name: string;
  enabled?: boolean;
  execution_mode?: string;
  strategy_scope: string;
  watchlist?: string[];
  status: string;
  last_heartbeat?: string | null;
  last_analysis_at?: string | null;
  cycles_run: number;
  signals_generated?: number;
  trades_taken?: number;
  current_strategy: string;
  current_market_regime: string;
  allocated_capital?: number;
  available_capital?: number;
  open_exposure?: number;
  risk_used?: number;
  last_rejection_reason?: string;
  equity?: number;
  latest_signals: Array<{ symbol: string; direction: string; confidence: number; status: string; data_status: string; evidence: string[] }>;
  decision_logs?: Array<{ ts?: string; symbol: string; action: string; reason: string }>;
  rejected_trades: Array<{ ts?: string; action: string; symbol: string; reason: string }>;
  active_positions_count: number;
  closed_trades: number;
  wins?: number;
  losses?: number;
  realized_pnl: number;
  unrealized_pnl: number;
  win_rate: number;
  profit_factor?: number;
  max_drawdown?: number;
  max_drawdown_pct?: number;
  open_trades?: Array<{ order_id: string; symbol: string; side: string; quantity: number; entry_price: number; stop_loss: number; target_price: number; allocated_risk: number; opened_at?: string }>;
  recent_closed_trades?: Array<{ order_id: string; symbol: string; side: string; quantity: number; entry_price: number; exit_price?: number | null; net_pnl: number; status?: string; closed_at?: string }>;
  circuit_breaker_failures: number;
  error_logs: Array<{ ts?: string; action: string }>;
}

interface AgentsDashboardResponse {
  generated_at: string;
  total_agents: number;
  online_agents: number;
  degraded_agents: number;
  total_cycles_run: number;
  current_regime: string;
  agents: AgentDashboardItem[];
}

interface BacktestResponse {
  symbol: string;
  data_status: string;
  backtest: {
    total_trades: number;
    win_rate_pct: number;
    profit_factor: number;
    expectancy_inr: number;
    total_net_pnl: number;
    max_drawdown_inr: number;
    sharpe_ratio: number;
    sortino_ratio: number;
    avg_r_multiple: number;
    avg_slippage_bps: number;
  };
  walk_forward: {
    folds: number;
    oos_total_trades: number;
    oos_win_rate_pct: number;
    oos_profit_factor: number;
    oos_net_pnl: number;
    strategy_stability: number;
  };
}

export const MultiAgentExplorer: React.FC<{ showRoster?: boolean }> = ({ showRoster = false }) => {
  const [query, setQuery] = useState("RELIANCE");
  const [exchange, setExchange] = useState("");
  const [foOnly, setFoOnly] = useState(false);
  const [instruments, setInstruments] = useState<InstrumentItem[]>([]);
  const [counts, setCounts] = useState<{ active_total: number; by_exchange_segment: Record<string, number> } | null>(null);
  const [selectedSymbol, setSelectedSymbol] = useState("RELIANCE");
  const [agentPacket, setAgentPacket] = useState<MultiAgentResponse | null>(null);
  const [backtestRes, setBacktestRes] = useState<BacktestResponse | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [dashboard, setDashboard] = useState<AgentsDashboardResponse | null>(null);
  const [expandedAgent, setExpandedAgent] = useState<string | null>(null);

  const loadDashboard = async () => {
    try {
      const data = await apiFetch<AgentsDashboardResponse>("/api/agents/dashboard");
      setDashboard(data);
    } catch {
      // handled by parent connection banner
    }
  };

  const runSingleAgentCycle = async (agentId: string) => {
    setBusy(true);
    setErr("");
    try {
      await apiFetch(`/api/agents/${encodeURIComponent(agentId)}/run-cycle`, { method: "POST" }, AGENT_CYCLE_TIMEOUT_MS);
      await loadDashboard();
    } catch (e: unknown) {
      setErr(e instanceof Error ? e.message : "Agent cycle failed");
    } finally {
      setBusy(false);
    }
  };

  const runAllAgentCycles = async () => {
    setBusy(true);
    setErr("");
    try {
      const res = await apiFetch<{ dashboard: AgentsDashboardResponse }>(
        "/api/agents/run-all-cycles",
        { method: "POST" },
        AGENT_CYCLE_TIMEOUT_MS * (dashboard?.total_agents || 10)
      );
      if (res.dashboard) setDashboard(res.dashboard);
    } catch (e: unknown) {
      setErr(e instanceof Error ? e.message : "All-agent cycle failed");
    } finally {
      setBusy(false);
    }
  };

  useEffect(() => {
    if (showRoster) {
      loadDashboard();
    }
  }, [showRoster]);


  const runSearch = async () => {
    setBusy(true);
    setErr("");
    try {
      const params = new URLSearchParams({ q: query, limit: "20" });
      if (exchange) params.set("exchange", exchange);
      if (foOnly) params.set("fo_only", "true");
      const [res, cnt] = await Promise.all([
        apiFetch<{ instruments: InstrumentItem[] }>(`/api/instruments/search?${params.toString()}`),
        apiFetch<{ active_total: number; by_exchange_segment: Record<string, number> }>("/api/instruments/counts"),
      ]);
      setInstruments(res.instruments || []);
      setCounts(cnt);
    } catch (e: unknown) {
      setErr(e instanceof Error ? e.message : "Search failed");
    } finally {
      setBusy(false);
    }
  };

  const evaluateAgents = async (sym: string) => {
    setSelectedSymbol(sym);
    setBusy(true);
    setErr("");
    try {
      const data = await apiFetch<MultiAgentResponse>(`/api/agents/evaluate/${encodeURIComponent(sym)}`);
      setAgentPacket(data);
    } catch (e: unknown) {
      setErr(e instanceof Error ? e.message : "Agent evaluation failed");
    } finally {
      setBusy(false);
    }
  };

  const runBacktest = async (sym: string) => {
    setBusy(true);
    setErr("");
    try {
      const data = await apiFetch<BacktestResponse>("/api/backtest/run", {
        method: "POST",
        body: JSON.stringify({ symbol: sym, interval: "15m", days: 30, walk_forward_folds: 3 }),
      });
      setBacktestRes(data);
    } catch (e: unknown) {
      setErr(e instanceof Error ? e.message : "Backtest failed");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="card">
      <div className="card-title">
        <span>NSE/BSE Universe Search & 10-Agent Desk</span>
        {counts && <span className="badge badge-LIVE">{counts.active_total} Instruments</span>}
      </div>

      <div className="row" style={{ gap: 8, flexWrap: "wrap", marginBottom: 10 }}>
        <input
          className="input"
          style={{ flex: "1 1 160px" }}
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="Search NSE/BSE symbol or company..."
        />
        <select className="input" style={{ width: 95 }} value={exchange} onChange={(e) => setExchange(e.target.value)}>
          <option value="">All Exch</option>
          <option value="NSE">NSE</option>
          <option value="BSE">BSE</option>
          <option value="NFO">NFO</option>
        </select>
        <label style={{ display: "flex", alignItems: "center", gap: 4, fontSize: 12 }}>
          <input type="checkbox" checked={foOnly} onChange={(e) => setFoOnly(e.target.checked)} />
          F&O Only
        </label>
        <button className="btn btn-primary btn-sm" onClick={runSearch} disabled={busy}>
          Search
        </button>
        <button className="btn btn-secondary btn-sm" onClick={() => evaluateAgents(selectedSymbol)} disabled={busy}>
          Run 10 Agents ({selectedSymbol})
        </button>
        <button className="btn btn-secondary btn-sm" onClick={() => runBacktest(selectedSymbol)} disabled={busy}>
          Walk-Forward Test
        </button>
      </div>

      {err && <div className="text-red" style={{ fontSize: 12, marginBottom: 8 }}>{err}</div>}

      {instruments.length > 0 && (
        <div className="table-wrap" style={{ marginBottom: 12 }}>
          <table>
            <thead>
              <tr>
                <th>Symbol</th>
                <th>Company</th>
                <th>Exch/Seg</th>
                <th>Sector</th>
                <th>F&O / Lot</th>
                <th>Action</th>
              </tr>
            </thead>
            <tbody>
              {instruments.slice(0, 10).map((it) => (
                <tr key={it.instrument_id}>
                  <td style={{ fontWeight: 700 }}>{it.symbol}</td>
                  <td style={{ fontSize: 11 }}>{it.company_name}</td>
                  <td style={{ fontSize: 11 }}>{it.exchange}:{it.segment}</td>
                  <td style={{ fontSize: 11 }}>{it.sector}</td>
                  <td style={{ fontSize: 11 }}>{it.is_fo_eligible ? `Yes (${it.lot_size})` : "Cash Only"}</td>
                  <td>
                    <button className="btn btn-secondary btn-sm" onClick={() => evaluateAgents(it.symbol)}>
                      Analyze
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {agentPacket && (
        <div style={{ marginTop: 8 }}>
          <div className="row" style={{ marginBottom: 6 }}>
            <strong>10-Agent Evaluation: {agentPacket.symbol}</strong>
            <span className={`badge ${agentPacket.risk_auditor_approved ? "badge-LIVE" : "badge-SAMPLE"}`}>
              Risk Auditor: {agentPacket.risk_auditor_approved ? "APPROVED" : "BLOCKED"}
            </span>
          </div>
          {agentPacket.disagreement_detected && (
            <div style={{ background: "rgba(245, 158, 11, 0.12)", border: "1px solid rgba(245, 158, 11, 0.4)", borderRadius: 6, padding: 8, marginBottom: 8, fontSize: 12 }}>
              <strong>Disagreement Preserved:</strong> {agentPacket.conflicts.join(" | ")}
            </div>
          )}
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Specialist Agent</th>
                  <th>Direction</th>
                  <th>Conf</th>
                  <th>Data</th>
                  <th>Key Evidence / Risk</th>
                </tr>
              </thead>
              <tbody>
                {agentPacket.reports.map((r) => (
                  <tr key={r.agent_id}>
                    <td style={{ fontWeight: 600, fontSize: 12 }}>{r.agent_name}</td>
                    <td>
                      <span className={`badge ${r.direction === "BULLISH" ? "badge-LIVE" : r.direction === "BEARISH" ? "badge-SAMPLE" : ""}`}>
                        {r.direction}
                      </span>
                    </td>
                    <td className="tabular">{Math.round(r.confidence * 100)}%</td>
                    <td style={{ fontSize: 11 }}>{r.data_status}</td>
                    <td style={{ fontSize: 11 }}>
                      {r.supporting_evidence[0] || r.risk_observations[0] || r.contradicting_evidence[0] || "--"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}


      {showRoster && dashboard && (
        <div style={{ marginTop: 12, paddingTop: 10, borderTop: "1px solid var(--border)" }}>
          <div className="row" style={{ marginBottom: 8, gap: 8, flexWrap: "wrap" }}>
            <strong>10 Independent AI Trading Agents ({dashboard.online_agents}/{dashboard.total_agents} Online)</strong>
            <div className="row" style={{ gap: 6 }}>
              <button className="btn btn-primary btn-sm" onClick={runAllAgentCycles} disabled={busy}>Run All 10 Cycles</button>
              <button className="btn btn-secondary btn-sm" onClick={loadDashboard} disabled={busy}>Refresh</button>
            </div>
          </div>
          <div className="grid-2">
            {dashboard.agents.map((ag) => {
              const isOpen = expandedAgent === ag.agent_id;
              return (
                <div key={ag.agent_id} className="kpi-box" style={{ cursor: "pointer" }} onClick={() => setExpandedAgent(isOpen ? null : ag.agent_id)}>
                  <div className="row">
                    <strong style={{ fontSize: 13 }}>{ag.agent_name}</strong>
                    <div style={{ display: "flex", gap: 4, alignItems: "center" }}>
                      {ag.execution_mode === "ANALYSIS_ONLY" && (
                        <span className="badge badge-CACHED">ANALYSIS ONLY</span>
                      )}
                      <span className={`badge ${ag.status === "ONLINE" ? "badge-LIVE" : ag.status === "ANALYSIS_ONLY" ? "badge-DELAYED" : ag.status === "DEGRADED" ? "badge-SAMPLE" : "badge-CACHED"}`}>
                        {ag.status}
                      </span>
                    </div>
                  </div>
                  <div style={{ fontSize: 11, color: "var(--muted)", marginTop: 4 }}>{ag.current_strategy}</div>
                  <div className="row tabular" style={{ fontSize: 11, marginTop: 6 }}>
                    <span>Regime: <strong>{ag.current_market_regime}</strong></span>
                    <span>Cycles: <strong>{ag.cycles_run}</strong></span>
                    <span>Signals: <strong>{ag.signals_generated ?? ag.latest_signals.length}</strong></span>
                    <span>Win: <strong>{ag.win_rate}%</strong></span>
                  </div>
                  <div className="row tabular" style={{ fontSize: 11, marginTop: 4 }}>
                    <span>Avail: <strong>₹{(ag.available_capital ?? 10000).toLocaleString("en-IN")}</strong></span>
                    <span>Risk: <strong>₹{(ag.risk_used ?? 0).toFixed(0)}</strong></span>
                    <span>Open/Tot: <strong>{ag.active_positions_count}/{ag.trades_taken ?? (ag.active_positions_count + ag.closed_trades)}</strong></span>
                  </div>
                  <div className="row tabular" style={{ fontSize: 11, marginTop: 4 }}>
                    <span>W/L: <strong>{ag.wins ?? 0}/{ag.losses ?? 0}</strong></span>
                    <span>PF: <strong>{ag.profit_factor != null ? ag.profit_factor.toFixed(2) : "—"}</strong></span>
                    <span className="text-red">DD: <strong>₹{(ag.max_drawdown ?? 0).toFixed(0)} ({(ag.max_drawdown_pct ?? 0).toFixed(1)}%)</strong></span>
                  </div>
                  <div className="row tabular" style={{ fontSize: 11, marginTop: 4 }}>
                    <span>Closed: {ag.closed_trades}</span>
                    <span className={ag.realized_pnl >= 0 ? "text-green" : "text-red"}>Realized: ₹{ag.realized_pnl.toFixed(0)}</span>
                    <span className={ag.unrealized_pnl >= 0 ? "text-green" : "text-red"}>MTM: ₹{ag.unrealized_pnl.toFixed(0)}</span>
                    <button
                      className="btn btn-secondary btn-sm"
                      style={{ padding: "2px 6px", fontSize: 10 }}
                      disabled={busy}
                      onClick={(e) => { e.stopPropagation(); runSingleAgentCycle(ag.agent_id); }}
                    >
                      Run Cycle
                    </button>
                  </div>
                  {ag.last_rejection_reason && (
                    <div style={{ fontSize: 10, color: "var(--amber)", marginTop: 4, whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>
                      Note: {ag.last_rejection_reason}
                    </div>
                  )}
                  {isOpen && (
                    <div style={{ marginTop: 8, paddingTop: 6, borderTop: "1px solid var(--border)", fontSize: 11 }}>
                      <div>Mode: <strong>{ag.execution_mode || "AUTONOMOUS_PAPER"}</strong> · Enabled: <strong>{String(ag.enabled ?? true)}</strong></div>
                      <div>Last scanned: {(ag.watchlist || []).join(", ") || "--"}</div>
                      <div>Last Heartbeat: {formatTime(ag.last_heartbeat) || "--"}</div>
                      <div>Last Analysis: {formatTime(ag.last_analysis_at) || "Awaiting cycle"}</div>
                      <div className="tabular" style={{ marginTop: 4 }}>
                        Allocated: <strong>₹{(ag.allocated_capital ?? 10000).toLocaleString("en-IN")}</strong> · Equity: <strong>₹{(ag.equity ?? ag.allocated_capital ?? 10000).toLocaleString("en-IN")}</strong> · Max DD: <strong className="text-red">₹{(ag.max_drawdown ?? 0).toFixed(2)} ({(ag.max_drawdown_pct ?? 0).toFixed(2)}%)</strong>
                      </div>
                      {ag.open_trades && ag.open_trades.length > 0 && (
                        <div style={{ marginTop: 6 }}>
                          <strong>Open Positions ({ag.open_trades.length}):</strong>
                          {ag.open_trades.map((tr) => (
                            <div key={tr.order_id} className="tabular">
                              • {tr.symbol} {tr.side} ×{tr.quantity} @ ₹{tr.entry_price} (SL ₹{tr.stop_loss} / T ₹{tr.target_price})
                            </div>
                          ))}
                        </div>
                      )}
                      {ag.recent_closed_trades && ag.recent_closed_trades.length > 0 && (
                        <div style={{ marginTop: 6 }}>
                          <strong>Recent Closed ({ag.recent_closed_trades.length}):</strong>
                          {ag.recent_closed_trades.map((tr) => (
                            <div key={tr.order_id} className="tabular">
                              • {tr.symbol} {tr.side} ×{tr.quantity} @ ₹{tr.entry_price} → ₹{tr.exit_price ?? "--"}{" "}
                              <span className={tr.net_pnl >= 0 ? "text-green" : "text-red"}>
                                ({tr.net_pnl >= 0 ? "+" : ""}₹{tr.net_pnl.toFixed(2)})
                              </span>
                            </div>
                          ))}
                        </div>
                      )}
                      {ag.decision_logs && ag.decision_logs.length > 0 && (
                        <div style={{ marginTop: 4 }}>
                          <strong>Decision Log:</strong>
                          {ag.decision_logs.slice(0, 3).map((dl, i) => (
                            <div key={i}>• [{dl.action}] {dl.symbol}: {dl.reason}</div>
                          ))}
                        </div>
                      )}
                      {ag.latest_signals.length > 0 && (
                        <div style={{ marginTop: 4 }}>
                          <strong>Latest Signals:</strong>
                          {ag.latest_signals.map((sig, i) => (
                            <div key={i}>• {sig.symbol}: {sig.direction} ({Math.round(sig.confidence * 100)}%) — {sig.evidence[0] || sig.status}</div>
                          ))}
                        </div>
                      )}
                      {ag.rejected_trades.length > 0 && (
                        <div style={{ marginTop: 4, color: "var(--amber)" }}>
                          <strong>Rejections:</strong>
                          {ag.rejected_trades.slice(0, 3).map((rej, i) => (
                            <div key={i}>• {rej.symbol || rej.action}: {rej.reason}</div>
                          ))}
                        </div>
                      )}
                      {ag.error_logs.length > 0 && (
                        <div style={{ marginTop: 4, color: "var(--red)" }}>
                          <strong>Errors:</strong> {ag.error_logs.map((e) => e.action).join(", ")}
                        </div>
                      )}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        </div>
      )}

      {backtestRes && (
        <div style={{ marginTop: 12, paddingTop: 10, borderTop: "1px solid var(--border)" }}>
          <div className="row" style={{ marginBottom: 6 }}>
            <strong>Backtest & Walk-Forward ({backtestRes.symbol})</strong>
            <span className="badge">{backtestRes.data_status}</span>
          </div>
          <div className="kpi-grid" style={{ gridTemplateColumns: "repeat(auto-fit, minmax(110px, 1fr))", gap: 8 }}>
            <div className="kpi-box"><div className="kpi-label">Trades</div><div className="kpi-val">{backtestRes.backtest.total_trades}</div></div>
            <div className="kpi-box"><div className="kpi-label">Win Rate</div><div className="kpi-val">{backtestRes.backtest.win_rate_pct}%</div></div>
            <div className="kpi-box"><div className="kpi-label">Profit Factor</div><div className="kpi-val">{backtestRes.backtest.profit_factor}</div></div>
            <div className="kpi-box"><div className="kpi-label">Sharpe / Sortino</div><div className="kpi-val">{backtestRes.backtest.sharpe_ratio} / {backtestRes.backtest.sortino_ratio}</div></div>
            <div className="kpi-box"><div className="kpi-label">Max DD</div><div className="kpi-val">₹{backtestRes.backtest.max_drawdown_inr}</div></div>
            <div className="kpi-box"><div className="kpi-label">OOS Stability</div><div className="kpi-val">{Math.round(backtestRes.walk_forward.strategy_stability * 100)}%</div></div>
          </div>
        </div>
      )}
    </div>
  );
};
