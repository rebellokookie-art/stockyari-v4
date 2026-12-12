import React, { useEffect, useState } from "react";
import {
  Activity,
  BarChart3,
  Brain,
  Briefcase,
  RefreshCw,
  ShieldAlert,
  Sliders,
} from "lucide-react";
import { apiFetch, getApiConfig, saveApiConfig } from "./api";
import {
  AutonomyStatus,
  Candle,
  DataLabel,
  HealthStatus,
  OptionChainRow,
  PortfolioSummary,
  QuoteItem,
  ScannerSetup,
  SupervisorSnapshot,
  TradeRecord,
} from "./types";

type TabId = "radar" | "options" | "trades" | "brain" | "control";

function PriceChart({ candles, symbol }: { candles: Candle[]; symbol: string }) {
  if (!candles.length) return <div className="kpi-label">No candle data available.</div>;
  const closes = candles.map((c) => c.close);
  const min = Math.min(...closes);
  const max = Math.max(...closes);
  const range = max - min || 1;
  const w = 340;
  const h = 110;
  const points = closes
    .map((c, idx) => {
      const x = (idx / Math.max(1, closes.length - 1)) * w;
      const y = h - ((c - min) / range) * (h - 16) - 8;
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    })
    .join(" ");
  const isUp = closes[closes.length - 1] >= closes[0];
  return (
    <div>
      <div className="row" style={{ marginBottom: 6 }}>
        <span style={{ fontWeight: 700 }}>{symbol} (15m)</span>
        <span className={isUp ? "text-green" : "text-red"} style={{ fontWeight: 700 }}>
          ₹{closes[closes.length - 1].toFixed(2)}
        </span>
      </div>
      <svg viewBox={`0 0 ${w} ${h}`} style={{ width: "100%", height: 110, background: "#0e1420", borderRadius: 10 }}>
        <polyline
          fill="none"
          stroke={isUp ? "#10b981" : "#ef4444"}
          strokeWidth="2.5"
          points={points}
        />
      </svg>
    </div>
  );
}

export default function App() {
  const [tab, setTab] = useState<TabId>("radar");
  const [toast, setToast] = useState<string>("");
  const [health, setHealth] = useState<HealthStatus | null>(null);
  const [quotes, setQuotes] = useState<Record<string, QuoteItem>>({});
  const [chartSym, setChartSym] = useState<string>("NIFTY");
  const [candles, setCandles] = useState<Candle[]>([]);
  const [chartDataStatus, setChartDataStatus] = useState<DataLabel>("DEMO_SAMPLE");
  const [indicators, setIndicators] = useState<Record<string, number>>({});
  const [setups, setSetups] = useState<ScannerSetup[]>([]);

  const [optSymbol, setOptSymbol] = useState<"NIFTY" | "BANKNIFTY">("NIFTY");
  const [optChain, setOptChain] = useState<OptionChainRow[]>([]);
  const [optDataStatus, setOptDataStatus] = useState<DataLabel>("DEMO_SAMPLE");
  const [optAnalytics, setOptAnalytics] = useState<Record<string, number>>({});
  const [optGreeks, setOptGreeks] = useState<Record<string, number>>({});
  const [optPayoff, setOptPayoff] = useState<Record<string, number>>({});

  const [trades, setTrades] = useState<TradeRecord[]>([]);
  const [summary, setSummary] = useState<PortfolioSummary | null>(null);
  const [autonomy, setAutonomy] = useState<AutonomyStatus | null>(null);
  const [brain, setBrain] = useState<any>(null);
  const [journal, setJournal] = useState<any[]>([]);
  const [logs, setLogs] = useState<any[]>([]);
  const [brokerStatus, setBrokerStatus] = useState<any>(null);
  const [supervisor, setSupervisor] = useState<SupervisorSnapshot | null>(null);
  const [telegramLogs, setTelegramLogs] = useState<any[]>([]);
  const [wsConnected, setWsConnected] = useState<boolean>(false);

  // Forms
  const [jSymbol, setJSymbol] = useState("RELIANCE");
  const [jTag, setJTag] = useState("DISCIPLINED");
  const [jNotes, setJNotes] = useState("");
  const [totp, setTotp] = useState("");
  const [kotakMobile, setKotakMobile] = useState("");
  const [kotakUcc, setKotakUcc] = useState("");
  const [kotakMpin, setKotakMpin] = useState("");
  const [kotakKey, setKotakKey] = useState("");
  const [upstoxToken, setUpstoxToken] = useState("");
  const [cfgUrl, setCfgUrl] = useState(getApiConfig().apiUrl);
  const [cfgKey, setCfgKey] = useState(getApiConfig().apiKey);

  const notify = (msg: string) => {
    setToast(msg);
    setTimeout(() => setToast(""), 5000);
  };

  async function refreshAll() {
    try {
      const [h, q, s, p, t, a, sup] = await Promise.all([
        apiFetch<HealthStatus>("/api/health"),
        apiFetch<{ quotes: Record<string, QuoteItem> }>("/api/market/quotes"),
        apiFetch<{ setups: ScannerSetup[] }>("/api/scanner/run"),
        apiFetch<PortfolioSummary>("/api/portfolio/summary"),
        apiFetch<{ trades: TradeRecord[] }>("/api/trades"),
        apiFetch<AutonomyStatus>("/api/autonomy/status"),
        apiFetch<SupervisorSnapshot>("/api/supervisor/status"),
      ]);
      setHealth(h);
      setQuotes(q.quotes);
      setSetups(s.setups);
      setSummary(p);
      setTrades(t.trades);
      setAutonomy(a);
      setSupervisor(sup);
    } catch (e: any) {
      notify(`Sync error: ${e.message}`);
    }
  }

  async function loadChart(sym: string) {
    try {
      const res = await apiFetch<{ candles: Candle[]; data_status?: DataLabel; indicators: Record<string, number> }>(
        `/api/market/history/${sym}`
      );
      setCandles(res.candles);
      if (res.data_status) setChartDataStatus(res.data_status);
      setIndicators(res.indicators);
    } catch {
      // ignore
    }
  }

  async function loadOptions(sym: "NIFTY" | "BANKNIFTY") {
    try {
      const res = await apiFetch<any>(`/api/market/option-chain/${sym}`);
      setOptChain(res.chain || []);
      if (res.data_status) setOptDataStatus(res.data_status);
      setOptAnalytics(res.analytics || {});
      setOptGreeks(res.atm_ce_greeks || {});
      setOptPayoff(res.sample_spread_payoff || {});
    } catch (e: any) {
      notify(`Options load error: ${e.message}`);
    }
  }

  async function loadBrainAndControl() {
    try {
      const [b, j, l, bs, tlogs] = await Promise.all([
        apiFetch<any>("/api/ai/brain"),
        apiFetch<{ entries: any[] }>("/api/journal"),
        apiFetch<{ logs: any[] }>("/api/logs"),
        apiFetch<any>("/api/broker/status"),
        apiFetch<{ logs: any[] }>("/api/alerts/telegram/logs"),
      ]);
      setBrain(b);
      setJournal(j.entries || []);
      setLogs(l.logs || []);
      setBrokerStatus(bs);
      setTelegramLogs(tlogs.logs || []);
    } catch {
      // ignore
    }
  }

  useEffect(() => {
    refreshAll();
    loadChart(chartSym);
    loadOptions(optSymbol);
    loadBrainAndControl();
    const timer = setInterval(() => {
      refreshAll();
    }, 15000);

    let ws: WebSocket | null = null;
    let reconnectTimer: ReturnType<typeof setTimeout> | null = null;
    let disposed = false;

    const connectWs = () => {
      if (disposed) return;
      const { apiUrl, apiKey } = getApiConfig();
      const base = apiUrl || window.location.origin;
      if (!base || base === "null") return;
      const wsBase = base.replace(/^http:/i, "ws:").replace(/^https:/i, "wss:");
      try {
        ws = new WebSocket(`${wsBase}/ws/quotes`);
        ws.onopen = () => {
          ws?.send(JSON.stringify({ type: "auth", api_key: apiKey }));
          setWsConnected(true);
        };
        ws.onmessage = (ev) => {
          try {
            const payload = JSON.parse(ev.data);
            if (payload?.quotes) {
              setQuotes((prev) => ({ ...prev, ...payload.quotes }));
            }
            if (payload?.data_status || payload?.provider) {
              setHealth((prev) =>
                prev
                  ? {
                      ...prev,
                      data_mode: payload.data_status || prev.data_mode,
                      data_provider: payload.provider || prev.data_provider,
                    }
                  : prev
              );
            }
          } catch {
            // ignore malformed ws frame
          }
        };
        ws.onerror = () => setWsConnected(false);
        ws.onclose = () => {
          setWsConnected(false);
          if (!disposed) {
            reconnectTimer = setTimeout(connectWs, 5000);
          }
        };
      } catch {
        setWsConnected(false);
      }
    };

    connectWs();
    return () => {
      disposed = true;
      clearInterval(timer);
      if (reconnectTimer) clearTimeout(reconnectTimer);
      if (ws) ws.close();
    };
  }, []);

  useEffect(() => {
    loadChart(chartSym);
  }, [chartSym]);

  useEffect(() => {
    loadOptions(optSymbol);
  }, [optSymbol]);


  async function executeBullCallSpread() {
    const atm = optChain.find((r) => r.is_atm) || optChain[Math.floor(optChain.length / 2)];
    if (!atm) {
      notify("Option chain not loaded yet.");
      return;
    }
    const step = optSymbol === "NIFTY" ? 50 : 100;
    const nextStrike = optChain.find((r) => r.strike === atm.strike + step);
    try {
      const res = await apiFetch<any>("/api/paper/execute-spread", {
        method: "POST",
        body: JSON.stringify({
          symbol: optSymbol,
          strategy_name: "OPTIONS_BULL_CALL_SPREAD",
          long_strike: atm.strike,
          short_strike: atm.strike + step,
          long_premium: atm.ce_ltp,
          short_premium: nextStrike ? nextStrike.ce_ltp : Math.max(10, atm.ce_ltp * 0.6),
          lots: 1,
          option_type: "CE",
        }),
      });
      notify(`Spread Paper Fill: ${res.order.symbol} ${atm.strike}/${atm.strike + step} CE`);
      refreshAll();
    } catch (e: any) {
      notify(`Risk Gate Blocked: ${e.message}`);
    }
  }

  async function proposeTrade(setup: ScannerSetup, assetType: "EQUITY_INTRADAY" | "EQUITY_SWING") {
    try {
      const res = await apiFetch<any>("/api/paper/execute", {
        method: "POST",
        body: JSON.stringify({
          symbol: setup.symbol,
          asset_type: assetType,
          side: setup.bias === "BULLISH" ? "BUY" : "SELL",
          strategy_name: setup.suggested_strategy,
          entry_price: setup.ltp,
          stop_loss: setup.stop_loss,
          target_price: setup.target_price,
          proposed_risk: 1000,
          reasoning: `Scanner ${setup.bias} | RSI ${setup.rsi_14} | EMA9 ${setup.ema_9} vs EMA21 ${setup.ema_21}`,
        }),
      });
      notify(`Paper Fill: ${res.order.symbol} Qty ${res.order.quantity}`);
      refreshAll();
    } catch (e: any) {
      notify(`Risk Gate Blocked: ${e.message}`);
    }
  }

  async function closeTrade(orderId: string) {
    try {
      await apiFetch(`/api/paper/close/${orderId}`, {
        method: "POST",
        body: JSON.stringify({ reason: "MANUAL_EXIT" }),
      });
      notify(`Closed paper trade ${orderId}`);
      refreshAll();
    } catch (e: any) {
      notify(e.message);
    }
  }

  async function emergencySquareOff() {
    try {
      const res = await apiFetch<{ count: number }>("/api/paper/square-off", { method: "POST" });
      notify(`Squared off ${res.count} intraday/options positions (Swing preserved).`);
      refreshAll();
    } catch (e: any) {
      notify(e.message);
    }
  }

  async function toggleControl(key: keyof AutonomyStatus, val: boolean) {
    try {
      const updated = await apiFetch<AutonomyStatus>("/api/autonomy/control", {
        method: "POST",
        body: JSON.stringify({ [key]: val }),
      });
      setAutonomy(updated);
      notify(`Updated ${key}`);
    } catch (e: any) {
      notify(e.message);
    }
  }

  async function handleKotakLogin(e: React.FormEvent) {
    e.preventDefault();
    try {
      await apiFetch("/api/broker/kotak/login", {
        method: "POST",
        body: JSON.stringify({
          totp,
          mobile_number: kotakMobile,
          ucc: kotakUcc,
          mpin: kotakMpin,
          consumer_key: kotakKey,
        }),
      });
      setTotp("");
      notify("Kotak Neo Live Market Data Session Active!");
      refreshAll();
      loadBrainAndControl();
    } catch (err: any) {
      notify(`Kotak Login Error: ${err.message}`);
    }
  }

  async function handleUpstoxSave(e: React.FormEvent) {
    e.preventDefault();
    try {
      await apiFetch("/api/broker/upstox/token", {
        method: "POST",
        body: JSON.stringify({ access_token: upstoxToken }),
      });
      setUpstoxToken("");
      notify("Upstox backup token saved!");
      loadBrainAndControl();
    } catch (err: any) {
      notify(err.message);
    }
  }

  async function handleJournalSubmit(e: React.FormEvent) {
    e.preventDefault();
    try {
      await apiFetch("/api/journal", {
        method: "POST",
        body: JSON.stringify({ symbol: jSymbol, mistake_tag: jTag, notes: jNotes }),
      });
      setJNotes("");
      notify("Journal entry saved");
      loadBrainAndControl();
    } catch (err: any) {
      notify(err.message);
    }
  }

  const dataMode = health?.data_mode || "DEMO_SAMPLE";
  const openTrades = trades.filter((t) => t.status === "OPEN");
  const closedTrades = trades.filter((t) => t.status !== "OPEN");
  const riskPct = summary ? Math.min(100, (summary.daily_risk_used / summary.daily_risk_budget) * 100) : 0;

  return (
    <>
      <header className="topbar">
        <div>
          <div className="brand">STOCKYARI V4</div>
          <div style={{ fontSize: 11, color: "var(--muted)" }}>
            {health?.data_provider || "Connecting..."} · {wsConnected ? "WS Live" : "Polling"}
          </div>
        </div>
        <div className="badges">
          <span className="badge badge-paper">PAPER_ONLY</span>
          <span className={`badge badge-${dataMode}`}>{dataMode}</span>
          <button className="btn btn-secondary btn-sm" onClick={refreshAll} aria-label="Refresh">
            <RefreshCw size={14} />
          </button>
        </div>
      </header>

      <main className="container">
        {toast && <div className="toast">{toast}</div>}

        {tab === "radar" && (
          <>
            <div className="grid-2">
              {["NIFTY", "BANKNIFTY"].map((idx) => {
                const q = quotes[idx];
                return (
                  <div className="card" key={idx} onClick={() => setChartSym(idx)} style={{ cursor: "pointer" }}>
                    <div className="row">
                      <span className="kpi-label">{idx}</span>
                      <span className={`badge badge-${q?.status || "DEMO_SAMPLE"}`}>{q?.status || "DEMO_SAMPLE"}</span>
                    </div>
                    <div className="kpi-value">₹{q ? q.ltp.toLocaleString("en-IN") : "--"}</div>
                  </div>
                );
              })}
            </div>

            <div className="card">
              <div className="card-title">
                <span style={{ display: "flex", alignItems: "center", gap: 6 }}>Technical Chart <span className={`badge badge-${chartDataStatus}`}>{chartDataStatus}</span></span>
                <select
                  value={chartSym}
                  onChange={(e) => setChartSym(e.target.value)}
                  style={{ width: "auto", minHeight: 32, padding: "4px 8px", fontSize: 12 }}
                >
                  {Object.keys(quotes).map((s) => (
                    <option key={s} value={s}>{s}</option>
                  ))}
                </select>
              </div>
              <PriceChart candles={candles} symbol={chartSym} />
              <div className="grid-2" style={{ marginTop: 10 }}>
                <div className="kpi-box">
                  <div className="kpi-label">EMA 9 / EMA 21</div>
                  <div style={{ fontWeight: 700 }}>{indicators.ema_9 ?? "--"} / {indicators.ema_21 ?? "--"}</div>
                </div>
                <div className="kpi-box">
                  <div className="kpi-label">RSI (14) / ATR (14)</div>
                  <div style={{ fontWeight: 700 }}>{indicators.rsi_14 ?? "--"} / {indicators.atr_14 ?? "--"}</div>
                </div>
              </div>
            </div>

            <div className="card">
              <div className="card-title">
                <span>AI Quantitative Scanner</span>
                <span>{setups.length} Setups</span>
              </div>
              <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
                {setups.map((s) => (
                  <div key={s.symbol} className="kpi-box">
                    <div className="row">
                      <span style={{ display: "flex", alignItems: "center", gap: 6 }}><strong>{s.symbol} · ₹{s.ltp}</strong><span className={`badge badge-${s.data_status}`}>{s.data_status}</span></span>
                      <span className={s.bias === "BULLISH" ? "text-green" : "text-red"} style={{ fontWeight: 700 }}>
                        {s.bias} (RSI {s.rsi_14})
                      </span>
                    </div>
                    <div style={{ fontSize: 12, color: "var(--muted)", margin: "4px 0 8px" }}>
                      {s.suggested_strategy} · Score {s.quality_score ?? '--'} · R:R 1:{s.risk_reward ?? '--'} · SL ₹{s.stop_loss} · Target ₹{s.target_price}
                    </div>
                    <div className="row">
                      <button className="btn btn-primary btn-sm" style={{ flex: 1 }} onClick={() => proposeTrade(s, "EQUITY_INTRADAY")}>
                        Paper Intraday
                      </button>
                      <button className="btn btn-secondary btn-sm" style={{ flex: 1 }} onClick={() => proposeTrade(s, "EQUITY_SWING")}>
                        Paper Swing
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          </>
        )}

        {tab === "options" && (
          <>
            <div className="card">
              <div className="card-title">
                <span style={{ display: "flex", alignItems: "center", gap: 6 }}>Options Intelligence <span className={`badge badge-${optDataStatus}`}>{optDataStatus}</span></span>
                <div style={{ display: "flex", gap: 6 }}>
                  {(["NIFTY", "BANKNIFTY"] as const).map((sym) => (
                    <button
                      key={sym}
                      className={`btn btn-sm ${optSymbol === sym ? "btn-primary" : "btn-secondary"}`}
                      onClick={() => setOptSymbol(sym)}
                    >
                      {sym}
                    </button>
                  ))}
                </div>
              </div>
              <div className="grid-2">
                <div className="kpi-box">
                  <div className="kpi-label">PCR (OI / Vol)</div>
                  <div className="kpi-value">{optAnalytics.pcr_oi ?? "--"} / {optAnalytics.pcr_vol ?? "--"}</div>
                </div>
                <div className="kpi-box">
                  <div className="kpi-label">Max Pain</div>
                  <div className="kpi-value">{optAnalytics.max_pain ?? "--"}</div>
                </div>
                <div className="kpi-box">
                  <div className="kpi-label">Call Wall / Put Wall</div>
                  <div style={{ fontWeight: 700 }}>{optAnalytics.call_wall ?? "--"} / {optAnalytics.put_wall ?? "--"}</div>
                </div>
                <div className="kpi-box">
                  <div className="kpi-label">ATM CE Delta / Theta</div>
                  <div style={{ fontWeight: 700 }}>{optGreeks.delta ?? "--"} / {optGreeks.theta ?? "--"}</div>
                </div>
              </div>
            </div>

            <div className="card">
              <div className="card-title">
                <span>Defined-Risk Bull Call Spread Payoff</span>
                <button
                  className="btn btn-primary btn-sm"
                  disabled={!autonomy?.options_execution_verified}
                  onClick={executeBullCallSpread}
                >
                  {autonomy?.options_execution_verified ? "Paper Bull Call Spread" : "Options Gate Locked"}
                </button>
              </div>
              <div className="kpi-label" style={{ marginBottom: 10 }}>
                Options analytics are available, but paper execution is disabled until per-leg pricing,
                mark-to-market, and safe exit handling are implemented. No live orders are sent.
              </div>
              <div className="grid-2">
                <div className="kpi-box">
                  <div className="kpi-label">Max Loss (Risk)</div>
                  <div className="kpi-value text-red">₹{optPayoff.max_loss ?? "--"}</div>
                </div>
                <div className="kpi-box">
                  <div className="kpi-label">Max Profit / Breakeven</div>
                  <div className="kpi-value text-green">₹{optPayoff.max_profit ?? "--"} ({optPayoff.breakeven ?? "--"})</div>
                </div>
              </div>
            </div>

            <div className="card">
              <div className="card-title">Option Chain ({optSymbol})</div>
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>CE OI</th>
                      <th>CE LTP</th>
                      <th>Strike</th>
                      <th>PE LTP</th>
                      <th>PE OI</th>
                    </tr>
                  </thead>
                  <tbody>
                    {optChain.map((row) => (
                      <tr key={row.strike} style={row.is_atm ? { background: "rgba(16,185,129,0.12)" } : undefined}>
                        <td>{(row.ce_oi / 100000).toFixed(1)}L</td>
                        <td>₹{row.ce_ltp}</td>
                        <td style={{ fontWeight: 700 }}>{row.strike}</td>
                        <td>₹{row.pe_ltp}</td>
                        <td>{(row.pe_oi / 100000).toFixed(1)}L</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          </>
        )}

        {tab === "trades" && !summary && (
          <div className="card">
            <div className="card-title">Paper Portfolio & Risk Ledger</div>
            <div className="kpi-label" style={{ marginBottom: 10 }}>
              Backend not connected yet. Configure your API Base URL and X-Stockyari-API-Key in Control.
            </div>
            <button className="btn btn-primary btn-sm" onClick={() => setTab("control")}>
              Open Control Settings
            </button>
          </div>
        )}

        {tab === "trades" && summary && (
          <>
            <div className="card">
              <div className="card-title">
                <span>Daily Risk Budget (Intraday + Options)</span>
                <span className={summary.daily_loss_locked ? "text-red" : "text-green"}>
                  ₹{summary.daily_risk_used.toFixed(0)} / ₹{summary.daily_risk_budget.toFixed(0)}
                </span>
              </div>
              <div className="risk-bar-bg">
                <div
                  className="risk-bar-fill"
                  style={{
                    width: `${riskPct}%`,
                    background: summary.daily_loss_locked ? "var(--red)" : summary.daily_risk_used >= 2400 ? "var(--amber)" : "var(--green)",
                  }}
                />
              </div>
              <div className="row" style={{ marginTop: 8, fontSize: 12, color: "var(--muted)" }}>
                <span>Warning: ₹2,400 · Lock: ₹3,000</span>
                <span>Swing Open: ₹{summary.swing_open_risk.toFixed(0)}</span>
              </div>
              <button className="btn btn-danger" style={{ width: "100%", marginTop: 12 }} onClick={emergencySquareOff}>
                <ShieldAlert size={16} /> 1-Tap Emergency Square-Off (Intraday/Options)
              </button>
            </div>

            <div className="grid-2">
              <div className="card">
                <div className="kpi-label">Equity ({summary.capital_source || "SIMULATED"})</div>
                <div className="kpi-value">₹{summary.current_equity.toLocaleString("en-IN")}</div>
                <div style={{ fontSize: 11, color: "var(--muted)" }}>
                  Avail ₹{(summary.available_capital ?? summary.current_equity).toLocaleString("en-IN")} · Used ₹{(summary.capital_used ?? 0).toLocaleString("en-IN")}
                </div>
              </div>
              <div className="card">
                <div className="kpi-label">Net P&L (Realized / Live)</div>
                <div className={`kpi-value ${summary.realized_net_pnl >= 0 ? "text-green" : "text-red"}`}>
                  ₹{summary.realized_net_pnl.toFixed(2)}
                </div>
                <div style={{ fontSize: 11, color: "var(--muted)" }}>
                  Unrealised: ₹{summary.unrealized_pnl.toFixed(2)}
                </div>
              </div>
            </div>

            <div className="card">
              <div className="card-title">Open Paper Positions ({openTrades.length})</div>
              {openTrades.length === 0 ? (
                <div className="kpi-label">No open paper positions.</div>
              ) : (
                <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                  {openTrades.map((t) => (
                    <div key={t.order_id} className="kpi-box">
                      <div className="row">
                        <span style={{ display: "flex", alignItems: "center", gap: 6 }}><strong>{t.symbol} ({t.side} · {t.asset_type})</strong>{t.data_status && <span className={`badge badge-${t.data_status}`}>{t.data_status}</span>}</span>
                        <span>Qty {t.quantity}</span>
                      </div>
                      <div style={{ fontSize: 12, color: "var(--muted)", margin: "4px 0 8px" }}>
                        {(() => {
                          const st = supervisor?.open_trades.find((x) => x.order_id === t.order_id);
                          return (
                            <>
                              Entry ₹{t.entry_price} · LTP ₹{st?.current_price ?? t.entry_price} · SL ₹{t.stop_loss} · Tgt ₹{t.target_price}
                              <br />
                              {st ? `${st.agent_name} (${st.timeframe}) · MTM ₹${st.unrealised_pnl.toFixed(2)} · Progress ${st.target_progress_pct}%` : t.strategy_name}
                            </>
                          );
                        })()}
                      </div>
                      <button className="btn btn-amber btn-sm" style={{ width: "100%" }} onClick={() => closeTrade(t.order_id)}>
                        Close Paper Position
                      </button>
                    </div>
                  ))}
                </div>
              )}
            </div>

            <div className="card">
              <div className="card-title">Closed History ({closedTrades.length})</div>
              {closedTrades.length === 0 ? (
                <div className="kpi-label">No closed trades yet.</div>
              ) : (
                closedTrades.map((t) => (
                  <div key={t.order_id} className="kpi-box" style={{ marginBottom: 8 }}>
                    <div className="row">
                      <strong>{t.symbol} ({t.status})</strong>
                      <span className={t.net_pnl >= 0 ? "text-green" : "text-red"} style={{ fontWeight: 700 }}>
                        ₹{t.net_pnl.toFixed(2)}
                      </span>
                    </div>
                    <div style={{ fontSize: 11, color: "var(--muted)" }}>
                      Gross ₹{t.gross_pnl.toFixed(2)} · Charges ₹{t.charges.toFixed(2)}
                    </div>
                  </div>
                ))
              )}
            </div>
          </>
        )}

        {tab === "brain" && (
          <>
            <div className="grid-2">
              <div className="card">
                <div className="kpi-label">Win Rate</div>
                <div className="kpi-value">{brain?.win_rate ?? 0}%</div>
              </div>
              <div className="card">
                <div className="kpi-label">Profit Factor</div>
                <div className="kpi-value">{brain?.profit_factor ?? 0}</div>
              </div>
            </div>

            <div className="card">
              <div className="card-title">Lessons Learned</div>
              {(brain?.lessons || []).map((l: any) => (
                <div key={l.id} className="kpi-box" style={{ marginBottom: 8 }}>
                  <strong>[{l.category}]</strong> {l.rule}
                </div>
              ))}
            </div>

            <div className="card">
              <div className="card-title">Trading Journal</div>
              <form onSubmit={handleJournalSubmit} style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                <div className="grid-2">
                  <input className="input" value={jSymbol} onChange={(e) => setJSymbol(e.target.value)} placeholder="Symbol" />
                  <select value={jTag} onChange={(e) => setJTag(e.target.value)}>
                    <option value="DISCIPLINED">DISCIPLINED</option>
                    <option value="FOMO_ENTRY">FOMO_ENTRY</option>
                    <option value="EARLY_EXIT">EARLY_EXIT</option>
                    <option value="COUNTER_TREND">COUNTER_TREND</option>
                  </select>
                </div>
                <textarea rows={2} value={jNotes} onChange={(e) => setJNotes(e.target.value)} placeholder="Trade review notes..." />
                <button type="submit" className="btn btn-primary">Save Journal Entry</button>
              </form>
              <div style={{ marginTop: 10 }}>
                {journal.map((j) => (
                  <div key={j.id} className="kpi-box" style={{ marginBottom: 6 }}>
                    <strong>{j.symbol} · {j.mistake_tag}</strong>
                    <div style={{ fontSize: 12, color: "var(--muted)" }}>{j.notes}</div>
                  </div>
                ))}
              </div>
            </div>

            <div className="card">
              <div className="card-title">Audit Logs ({logs.length})</div>
              <div style={{ maxHeight: 180, overflowY: "auto", fontSize: 11, color: "var(--muted)" }}>
                {logs.slice(-15).reverse().map((l, idx) => (
                  <div key={idx} style={{ padding: "4px 0", borderBottom: "1px solid var(--border)" }}>
                    <strong>{l.action}</strong> · {l.ts}
                  </div>
                ))}
              </div>
            </div>
          </>
        )}

        {tab === "control" && (
          <>
            <div className="card">
              <div className="card-title">Autonomy & Strategy Controls</div>
              {autonomy && (
                <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                  {(
                    [
                      ["master_autonomous_mode", "Master Autonomous Mode"],
                      ["intraday_enabled", "Intraday Momentum"],
                      ["options_enabled", "Defined-Risk Options"],
                      ["options_execution_verified", "Options Leg-Level Execution Gate"],
                      ["swing_enabled", "Swing Bucket (₹3,000/trade)"],
                      ["learning_enabled", "Self-Learning Engine"],
                    ] as const
                  ).map(([k, label]) => (
                    <div key={k} className="row kpi-box">
                      <span>{label}</span>
                      <button
                        className={`btn btn-sm ${autonomy[k] ? "btn-primary" : "btn-secondary"}`}
                        onClick={() => toggleControl(k, !autonomy[k])}
                      >
                        {autonomy[k] ? "ON" : "OFF"}
                      </button>
                    </div>
                  ))}
                  <div className="row" style={{ gap: 8 }}>
                    <button
                      className="btn btn-secondary"
                      style={{ flex: 1 }}
                      onClick={async () => {
                        try {
                          const r = await apiFetch<any>("/api/autonomy/run-cycle", { method: "POST" });
                          notify(`Cycle: ${r.cycle?.status || "OK"}`);
                          refreshAll();
                        } catch (e: any) {
                          notify(e.message);
                        }
                      }}
                    >
                      Run Worker Cycle Now
                    </button>
                    <button
                      className="btn btn-danger"
                      style={{ flex: 1 }}
                      onClick={() => toggleControl("emergency_pause", !autonomy.emergency_pause)}
                    >
                      {autonomy.emergency_pause ? "Resume Autonomy" : "Emergency Pause"}
                    </button>
                  </div>
                </div>
              )}
            </div>


            <div className="card">
              <div className="card-title">
                <span>Central Supervisor — Strategy Agents</span>
                <span>{Object.keys(supervisor?.agents || {}).length} Agents</span>
              </div>
              <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                {Object.values(supervisor?.agents || {}).map((ag) => (
                  <div key={ag.agent_name} className="kpi-box">
                    <div className="row">
                      <strong>{ag.agent_name}</strong>
                      <span className={`badge ${ag.status === "ACTIVE" ? "badge-LIVE" : ag.status === "ERROR" ? "badge-UNAVAILABLE" : "badge-CACHED"}`}>
                        {ag.status}
                      </span>
                    </div>
                    <div style={{ fontSize: 11, color: "var(--muted)", marginTop: 4 }}>
                      Signals: {ag.signals_generated} · Trades: {ag.trades_opened} · Errors: {ag.error_count} · Stale: {ag.stale_data_count} · Missed: {ag.missed_cycles}
                    </div>
                    {ag.last_error && (
                      <div style={{ fontSize: 11, color: "var(--red)", marginTop: 2 }}>{ag.last_error}</div>
                    )}
                  </div>
                ))}
              </div>
            </div>

            <div className="card">
              <div className="card-title">Kotak Neo Morning TOTP Login (Primary Data)</div>
              <form onSubmit={handleKotakLogin} style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                <input className="input" value={totp} onChange={(e) => setTotp(e.target.value)} placeholder="6-digit TOTP (Required)" required />
                <div className="grid-2">
                  <input className="input" value={kotakMobile} onChange={(e) => setKotakMobile(e.target.value)} placeholder="Mobile (+91...)" />
                  <input className="input" value={kotakUcc} onChange={(e) => setKotakUcc(e.target.value)} placeholder="UCC" />
                </div>
                <div className="grid-2">
                  <input className="input" type="password" value={kotakMpin} onChange={(e) => setKotakMpin(e.target.value)} placeholder="MPIN" />
                  <input className="input" type="password" value={kotakKey} onChange={(e) => setKotakKey(e.target.value)} placeholder="Consumer Key" />
                </div>
                <button type="submit" className="btn btn-primary">Connect Kotak Neo Live Feed</button>
              </form>
            </div>

            <div className="card">
              <div className="card-title">Upstox Backup Token (Secondary Failover)</div>
              <form onSubmit={handleUpstoxSave} style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                <input
                  className="input"
                  type="password"
                  value={upstoxToken}
                  onChange={(e) => setUpstoxToken(e.target.value)}
                  placeholder="Upstox Bearer Access Token"
                />
                <button type="submit" className="btn btn-secondary">Save Upstox Backup Token</button>
              </form>
              {brokerStatus && (
                <div style={{ fontSize: 12, color: "var(--muted)", marginTop: 8 }}>
                  Active: {brokerStatus.active_provider} ({brokerStatus.data_status})
                </div>
              )}
            </div>

            <div className="card">
              <div className="card-title">Telegram Trade Notifications</div>
              <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                <button
                  className="btn btn-primary"
                  onClick={async () => {
                    try {
                      const res = await apiFetch<{ ok: boolean; detail: string }>("/api/alerts/telegram/test", { method: "POST" });
                      notify(res.detail || (res.ok ? "Test Telegram alert sent" : "Telegram test failed"));
                    } catch (e: any) {
                      notify(e.message);
                    }
                  }}
                >
                  Send Test Telegram Alert
                </button>
                <div style={{ fontSize: 11, color: "var(--muted)" }}>
                  Configure TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID, and TELEGRAM_NOTIFICATIONS_ENABLED on the backend.
                </div>
                {telegramLogs.slice(0, 5).map((tl, idx) => (
                  <div key={idx} style={{ fontSize: 11, color: "var(--muted)", borderTop: "1px solid var(--border)", paddingTop: 4 }}>
                    [{tl.status}] {tl.event_type} {tl.symbol || ""} · {tl.created_at}
                  </div>
                ))}
              </div>
            </div>

            <div className="card">
              <div className="card-title">API & System Health</div>
              <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                <input className="input" value={cfgUrl} onChange={(e) => setCfgUrl(e.target.value)} placeholder="API Base URL (blank = same origin)" />
                <input className="input" type="password" value={cfgKey} onChange={(e) => setCfgKey(e.target.value)} placeholder="X-Stockyari-API-Key" />
                <button
                  className="btn btn-secondary"
                  onClick={() => {
                    saveApiConfig(cfgUrl, cfgKey);
                    notify("API settings saved to localStorage");
                    refreshAll();
                  }}
                >
                  Save API Config
                </button>
                <div className="kpi-box" style={{ fontSize: 12 }}>
                  DB Healthy: {String(health?.db_healthy ?? false)} · Worker: {health?.worker_heartbeat?.status || "NOT_STARTED"} · WS: {wsConnected ? "CONNECTED" : "DISCONNECTED"}
                </div>
                <div style={{ fontSize: 11, color: "var(--muted)" }}>
                  On Android APK, enter your deployed HTTPS or LAN backend URL (e.g. https://your-app.replit.app) above.
                </div>
              </div>
            </div>
          </>
        )}
      </main>

      <nav className="bottom-nav">
        <button className={`nav-btn ${tab === "radar" ? "active" : ""}`} onClick={() => setTab("radar")}>
          <Activity size={19} /> Radar
        </button>
        <button className={`nav-btn ${tab === "options" ? "active" : ""}`} onClick={() => setTab("options")}>
          <BarChart3 size={19} /> Options
        </button>
        <button className={`nav-btn ${tab === "trades" ? "active" : ""}`} onClick={() => setTab("trades")}>
          <Briefcase size={19} /> Trades
        </button>
        <button className={`nav-btn ${tab === "brain" ? "active" : ""}`} onClick={() => { setTab("brain"); loadBrainAndControl(); }}>
          <Brain size={19} /> AI Brain
        </button>
        <button className={`nav-btn ${tab === "control" ? "active" : ""}`} onClick={() => { setTab("control"); loadBrainAndControl(); }}>
          <Sliders size={19} /> Control
        </button>
      </nav>
    </>
  );
}
