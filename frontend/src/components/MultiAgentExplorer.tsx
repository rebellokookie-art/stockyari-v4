import React, { useState } from "react";
import { apiFetch } from "../api";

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

export const MultiAgentExplorer: React.FC = () => {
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
