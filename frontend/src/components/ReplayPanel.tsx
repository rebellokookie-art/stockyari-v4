import React, { useEffect, useRef, useState } from "react";
import { apiFetch } from "../api";
import { formatTime } from "../market";

interface ReplayAgent {
  agent_id: string;
  agent_name: string;
  status: string;
  execution_mode?: string;
  cycles_run: number;
  signals_generated: number;
  active_positions_count: number;
  closed_trades: number;
  wins?: number;
  losses?: number;
  win_rate: number;
  profit_factor?: number;
  max_drawdown?: number;
  max_drawdown_pct?: number;
  allocated_capital: number;
  available_capital: number;
  realized_pnl: number;
  unrealized_pnl: number;
  last_rejection_reason?: string;
}

interface ReplayStatus {
  mode: string;
  is_live: boolean;
  data_label: string;
  isolated_ledger?: string;
  source?: string;
  interval?: string;
  loaded: boolean;
  running: boolean;
  speed: number;
  bars_total?: number;
  bars_replayed?: number;
  progress_pct?: number;
  current_bar_ts?: string | null;
  error?: string | null;
  portfolio?: {
    starting_capital: number;
    equity: number;
    available_cash: number;
    realized_pnl: number;
    unrealized_pnl: number;
    total_charges: number;
    return_pct: number;
  };
  quotes?: Record<string, { ltp: number; change_pct: number | null; exchange_timestamp: string; source: string; status: string }>;
  open_trades?: Array<{ order_id: string; symbol: string; side: string; quantity: number; entry_price: number; stop_loss: number; target_price: number }>;
  closed_trades?: Array<{ order_id: string; symbol: string; side: string; quantity: number; entry_price: number; exit_price: number | null; net_pnl: number; status: string }>;
  agents?: ReplayAgent[];
}

export const ReplayPanel: React.FC = () => {
  const [status, setStatus] = useState<ReplayStatus | null>(null);
  const [busy, setBusy] = useState(false);
  const [autoPlay, setAutoPlay] = useState(false);
  const [speed, setSpeed] = useState(2);
  const [err, setErr] = useState("");
  const timerRef = useRef<number | null>(null);

  const fetchStatus = async () => {
    try {
      const s = await apiFetch<ReplayStatus>("/api/replay/status");
      setStatus(s);
      setSpeed(s.speed || 2);
      setErr("");
    } catch (e: unknown) {
      setErr(e instanceof Error ? e.message : "Could not reach replay endpoint");
    }
  };

  useEffect(() => {
    fetchStatus();
  }, []);

  const stepBars = async (bars = 1) => {
    setBusy(true);
    setErr("");
    try {
      const s = await apiFetch<ReplayStatus>("/api/replay/step", {
        method: "POST",
        body: JSON.stringify({ bars }),
      });
      setStatus(s);
      if (s.bars_total && s.bars_replayed && s.bars_replayed >= s.bars_total) {
        setAutoPlay(false);
      }
    } catch (e: unknown) {
      setAutoPlay(false);
      setErr(e instanceof Error ? e.message : "Replay step failed");
    } finally {
      setBusy(false);
    }
  };

  useEffect(() => {
    if (!autoPlay) {
      if (timerRef.current !== null) {
        window.clearInterval(timerRef.current);
        timerRef.current = null;
      }
      return;
    }
    const intervalMs = Math.max(250, Math.round(1000 / Math.max(0.25, speed)));
    timerRef.current = window.setInterval(() => {
      stepBars(1);
    }, intervalMs);
    return () => {
      if (timerRef.current !== null) {
        window.clearInterval(timerRef.current);
        timerRef.current = null;
      }
    };
  }, [autoPlay, speed]);

  const resetReplay = async () => {
    setAutoPlay(false);
    setBusy(true);
    setErr("");
    try {
      const s = await apiFetch<ReplayStatus>("/api/replay/reset", {
        method: "POST",
        body: JSON.stringify({ warmup_bars: 20 }),
      });
      setStatus(s);
    } catch (e: unknown) {
      setErr(e instanceof Error ? e.message : "Replay reset failed");
    } finally {
      setBusy(false);
    }
  };

  const runAll = async () => {
    setAutoPlay(false);
    setBusy(true);
    setErr("");
    try {
      const s = await apiFetch<ReplayStatus>("/api/replay/run", {
        method: "POST",
        body: JSON.stringify({ max_bars: 120 }),
      });
      setStatus(s);
    } catch (e: unknown) {
      setErr(e instanceof Error ? e.message : "Replay run failed");
    } finally {
      setBusy(false);
    }
  };

  const updateSpeed = async (next: number) => {
    setSpeed(next);
    try {
      const s = await apiFetch<ReplayStatus>("/api/replay/speed", {
        method: "POST",
        body: JSON.stringify({ speed: next }),
      });
      setStatus(s);
    } catch {
      // Keep local speed preference
    }
  };

  return (
    <div className="card" style={{ borderColor: "rgba(245, 158, 11, 0.55)" }}>
      <div className="card-title">
        <span>Historical Market Replay (Isolated Ledger)</span>
        <span className="badge badge-DELAYED">REPLAY MODE · NOT LIVE</span>
      </div>
      <div style={{ background: "rgba(245, 158, 11, 0.10)", border: "1px solid rgba(245, 158, 11, 0.35)", borderRadius: 6, padding: 8, marginBottom: 10, fontSize: 12 }}>
        <strong>HISTORICAL REPLAY:</strong> Plays genuine recorded NSE OHLCV candles chronologically through all 10 agents inside a separate replay database (<code>{status?.isolated_ledger || "stockyari_replay_ledger.db"}</code>). Live paper trades are never touched.
      </div>

      <div className="row" style={{ gap: 6, flexWrap: "wrap", marginBottom: 10 }}>
        <button className="btn btn-primary btn-sm" onClick={() => setAutoPlay((p) => !p)} disabled={!status?.loaded}>
          {autoPlay ? "Pause Replay" : "Auto-Play"}
        </button>
        <button className="btn btn-secondary btn-sm" onClick={() => stepBars(1)} disabled={busy || !status?.loaded}>
          Step +1 Bar
        </button>
        <button className="btn btn-secondary btn-sm" onClick={() => stepBars(5)} disabled={busy || !status?.loaded}>
          Step +5
        </button>
        <button className="btn btn-secondary btn-sm" onClick={runAll} disabled={busy || !status?.loaded}>
          Run All
        </button>
        <button className="btn btn-secondary btn-sm" onClick={resetReplay} disabled={busy}>
          Reset
        </button>
        <label style={{ display: "flex", alignItems: "center", gap: 4, fontSize: 11, marginLeft: "auto" }}>
          Speed:
          <select className="input" style={{ width: 72, padding: "2px 4px" }} value={speed} onChange={(e) => updateSpeed(Number(e.target.value))}>
            <option value={0.5}>0.5x</option>
            <option value={1}>1x</option>
            <option value={2}>2x</option>
            <option value={4}>4x</option>
          </select>
        </label>
      </div>

      {err && <div className="text-red" style={{ fontSize: 12, marginBottom: 8 }}>{err}</div>}
      {status?.error && <div className="text-amber" style={{ fontSize: 12, marginBottom: 8 }}>{status.error}</div>}

      {status?.loaded && (
        <>
          <div className="kpi-grid" style={{ gridTemplateColumns: "repeat(auto-fit, minmax(115px, 1fr))", gap: 8, marginBottom: 10 }}>
            <div className="kpi-box">
              <div className="kpi-label">Progress</div>
              <div className="kpi-val tabular">{status.bars_replayed}/{status.bars_total} ({status.progress_pct}%)</div>
            </div>
            <div className="kpi-box">
              <div className="kpi-label">Replay Bar Time</div>
              <div className="kpi-val" style={{ fontSize: 12 }}>{status.current_bar_ts ? formatTime(status.current_bar_ts) : "--"}</div>
            </div>
            <div className="kpi-box">
              <div className="kpi-label">Replay Equity</div>
              <div className="kpi-val tabular">₹{(status.portfolio?.equity ?? 0).toLocaleString("en-IN")}</div>
            </div>
            <div className="kpi-box">
              <div className="kpi-label">Realized / MTM</div>
              <div className="kpi-val tabular" style={{ fontSize: 13 }}>
                ₹{(status.portfolio?.realized_pnl ?? 0).toFixed(0)} / ₹{(status.portfolio?.unrealized_pnl ?? 0).toFixed(0)}
              </div>
            </div>
          </div>

          {status.quotes && (
            <div style={{ display: "flex", gap: 6, flexWrap: "wrap", marginBottom: 10 }}>
              {Object.entries(status.quotes).map(([sym, q]) => (
                <div key={sym} className="kpi-box" style={{ padding: "4px 8px", fontSize: 11 }}>
                  <strong>{sym}</strong>: ₹{q.ltp.toLocaleString("en-IN")} <span style={{ color: "var(--muted)" }}>({q.change_pct ?? 0}%)</span>
                </div>
              ))}
            </div>
          )}

          {status.agents && (
            <div className="table-wrap" style={{ marginBottom: 8 }}>
              <table>
                <thead>
                  <tr>
                    <th>Agent</th>
                    <th>Status</th>
                    <th>Cyc/Sig</th>
                    <th>Open/Cls</th>
                    <th>W/L (Win%)</th>
                    <th>Realized / DD</th>
                  </tr>
                </thead>
                <tbody>
                  {status.agents.map((a) => (
                    <tr key={a.agent_id}>
                      <td style={{ fontSize: 11, fontWeight: 600 }}>{a.agent_name}</td>
                      <td><span className="badge badge-CACHED">{a.status}</span></td>
                      <td className="tabular" style={{ fontSize: 11 }}>{a.cycles_run}/{a.signals_generated}</td>
                      <td className="tabular" style={{ fontSize: 11 }}>{a.active_positions_count}/{a.closed_trades}</td>
                      <td className="tabular" style={{ fontSize: 11 }}>{a.wins ?? 0}/{a.losses ?? 0} ({a.win_rate}%)</td>
                      <td className={`tabular ${(a.realized_pnl ?? 0) >= 0 ? "text-green" : "text-red"}`} style={{ fontSize: 11 }}>
                        ₹{a.realized_pnl.toFixed(0)} / DD ₹{(a.max_drawdown ?? 0).toFixed(0)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </>
      )}
    </div>
  );
};
