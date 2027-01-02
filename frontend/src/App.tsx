import { formatTime, quotePrice } from "./market";
import React, { useEffect, useRef, useState } from "react";
import {
  Activity,
  BarChart3,
  Brain,
  Briefcase,
  Compass,
  Moon,
  RefreshCw,
  ShieldAlert,
  Sliders,
  Sun,
  type LucideIcon,
} from "lucide-react";
import { apiFetch, getApiConfig, initApiConfig, isAndroidNative, saveApiConfig } from "./api";
import { version } from "../package.json";
import { CandlestickChart } from "./components/CandlestickChart";
import { EquityCurveChart } from "./components/EquityCurveChart";
import { IntelligenceView } from "./components/IntelligenceView";
import { MultiAgentExplorer } from "./components/MultiAgentExplorer";
import { ReplayPanel } from "./components/ReplayPanel";
import { TradeDetailModal } from "./components/TradeDetailModal";
import {
  AutonomyStatus,
  Candle,
  DataLabel,
  FiiDiiHistoryResponse,
  HealthStatus,
  IntelligenceOverview,
  MarketNewsItem,
  OptionChainRow,
  PortfolioAnalytics,
  QuoteItem,
  ScannerSetup,
  ThemeMode,
  TradeDetail,
  TradeRecord,
} from "./types";

type TabId = "radar" | "intel" | "options" | "trades" | "brain" | "control";

const NAV_ITEMS: Array<{ id: TabId; label: string; Icon: LucideIcon }> = [
  { id: "radar", label: "Watch", Icon: Activity },
  { id: "intel", label: "Intel", Icon: Compass },
  { id: "options", label: "Options", Icon: BarChart3 },
  { id: "trades", label: "Portfolio", Icon: Briefcase },
  { id: "brain", label: "AI Brain", Icon: Brain },
  { id: "control", label: "Control", Icon: Sliders },
];

export default function App() {
  const [tab, setTab] = useState<TabId>("radar");
  const [theme, setTheme] = useState<ThemeMode>(
    () => (localStorage.getItem("stockyari_theme") as ThemeMode) || "dark"
  );
  const [toast, setToast] = useState<string>("");
  const [loadingSync, setLoadingSync] = useState<boolean>(false);

  const [health, setHealth] = useState<HealthStatus | null>(null);
  const [quotes, setQuotes] = useState<Record<string, QuoteItem>>({});
  const [chartSym, setChartSym] = useState<string>("NIFTY");
  const [chartInterval, setChartInterval] = useState<string>("15m");
  const [candles, setCandles] = useState<Candle[]>([]);
  const [chartDataStatus, setChartDataStatus] = useState<DataLabel>("UNAVAILABLE");
  const [indicators, setIndicators] = useState<Record<string, number>>({});
  const [setups, setSetups] = useState<ScannerSetup[]>([]);

  const [intel, setIntel] = useState<IntelligenceOverview | null>(null);
  const [fiiHistory, setFiiHistory] = useState<FiiDiiHistoryResponse | null>(null);
  const [newsItems, setNewsItems] = useState<MarketNewsItem[]>([]);
  const [brokerHealth, setBrokerHealth] = useState<any>(null);
  const [systemHealth, setSystemHealth] = useState<any>(null);
  const [marketCalendar, setMarketCalendar] = useState<any>(null);
  const [telegramStatus, setTelegramStatus] = useState<any>(null);
  const [loadingIntel, setLoadingIntel] = useState<boolean>(false);

  const [optSymbol, setOptSymbol] = useState<"NIFTY" | "BANKNIFTY">("NIFTY");
  const [optExpiry, setOptExpiry] = useState<string>("");
  const [optExpiries, setOptExpiries] = useState<string[]>([]);
  const [optStrikeFilter, setOptStrikeFilter] = useState<string>("ALL");
  const [optChain, setOptChain] = useState<OptionChainRow[]>([]);
  const [optDataStatus, setOptDataStatus] = useState<DataLabel>("UNAVAILABLE");
  const [optAnalytics, setOptAnalytics] = useState<Record<string, number>>({});
  const [optGreeks, setOptGreeks] = useState<Record<string, number>>({});
  const [optPayoff, setOptPayoff] = useState<Record<string, number>>({});
  const [optPayoffCurve, setOptPayoffCurve] = useState<Array<{ spot: number; pnl: number }>>([]);
  const [latestError, setLatestError] = useState<string>("");
  const [lastMarketUpdate, setLastMarketUpdate] = useState<string>("");
  const [apiLatencyMs, setApiLatencyMs] = useState<number | null>(null);

  const [trades, setTrades] = useState<TradeRecord[]>([]);
  const [analytics, setAnalytics] = useState<PortfolioAnalytics | null>(null);
  const [demoAccount, setDemoAccount] = useState<{
    starting_capital: number;
    available_cash: number;
    open_exposure: number;
    equity: number;
    return_pct: number;
    reset_count: number;
  } | null>(null);
  const [demoCapInput, setDemoCapInput] = useState("100000");
  const [selectedTradeDetail, setSelectedTradeDetail] = useState<TradeDetail | null>(null);
  const [loadingTradeDetail, setLoadingTradeDetail] = useState<boolean>(false);
  const [chartReturnedInterval, setChartReturnedInterval] = useState<string>("15m");
  const [watchFilter, setWatchFilter] = useState("");
  const optionReqRef = useRef(0);
  const skipNextOptFetchRef = useRef<string>("");
  const chartReqRef = useRef(0);
  const intelligenceReqRef = useRef(0);
  const tradeDetailReqRef = useRef(0);

  const [autonomy, setAutonomy] = useState<AutonomyStatus | null>(null);
  const [brain, setBrain] = useState<any>(null);
  const [journal, setJournal] = useState<any[]>([]);
  const [logs, setLogs] = useState<any[]>([]);
  const [brokerStatus, setBrokerStatus] = useState<any>(null);
  const [supervisorOverview, setSupervisorOverview] = useState<any>(null);
  const [optionsSafety, setOptionsSafety] = useState<any>(null);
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

  useEffect(() => {
    document.documentElement.setAttribute("data-theme", theme);
    localStorage.setItem("stockyari_theme", theme);
  }, [theme]);

  const notify = (msg: string) => {
    setToast(msg);
    setTimeout(() => setToast(""), 5000);
  };

  async function refreshAll() {
    setLoadingSync(true);
    const t0 = performance.now();
    // The scanner can be slow; it must not take the rest of the screen down with it.
    apiFetch<{ setups: ScannerSetup[] }>("/api/scanner/run")
      .then((s) => setSetups(s.setups))
      .catch(() => setSetups([]));
    apiFetch<any>("/api/market/calendar")
      .then((cal) => setMarketCalendar(cal))
      .catch(() => {});
    try {
      const [h, q, p, t, a] = await Promise.all([
        apiFetch<HealthStatus>("/api/health"),
        apiFetch<{ quotes: Record<string, QuoteItem> }>("/api/market/quotes"),
        apiFetch<PortfolioAnalytics>("/api/portfolio/analytics"),
        apiFetch<{ trades: TradeRecord[] }>("/api/trades"),
        apiFetch<AutonomyStatus>("/api/autonomy/status"),
      ]);
      setApiLatencyMs(Math.round(performance.now() - t0));
      setHealth(h);
      setQuotes(q.quotes);
      setAnalytics(p);
      apiFetch<any>("/api/demo-account").then((da) => {
        setDemoAccount(da);
        if (da?.starting_capital) setDemoCapInput(String(da.starting_capital));
      }).catch(() => {});
      setTrades(t.trades);
      setAutonomy(a);
      setLatestError(h.latest_error || "");
      const quoteList = Object.values(q.quotes || {});
      const liveTimestamps = quoteList
        .filter((item) => (item.status === "LIVE" || item.status === "DELAYED") && Boolean(item.exchange_timestamp))
        .map((item) => String(item.exchange_timestamp))
        .sort();
      if (h.last_market_data_update) {
        setLastMarketUpdate(h.last_market_data_update);
      } else if (liveTimestamps.length > 0) {
        setLastMarketUpdate(liveTimestamps[liveTimestamps.length - 1]);
      } else {
        setLastMarketUpdate("");
      }
    } catch (e: any) {
      const msg = e?.message || "Connection error";
      setHealth(null);
      setQuotes({});
      setAnalytics(null);
      setAutonomy(null);
      setLatestError(msg);
      notify(`Sync error: ${msg}`);
    } finally {
      setLoadingSync(false);
    }
  }

  async function loadChart(sym: string, iv: string = chartInterval) {
    const reqId = ++chartReqRef.current;
    setCandles([]);
    setIndicators({});
    setChartDataStatus("UNAVAILABLE");
    try {
      const res = await apiFetch<{ candles: Candle[]; interval?: string; data_status?: DataLabel; indicators: Record<string, number> }>(
        `/api/market/history/${sym}?interval=${iv}&days=${iv === "1d" ? 60 : 10}`
      );
      if (reqId !== chartReqRef.current) return;
      setCandles(res.candles);
      setChartReturnedInterval(res.interval || iv);
      if (res.data_status) setChartDataStatus(res.data_status);
      setIndicators(res.candles.length ? res.indicators : {});
    } catch {
      if (reqId === chartReqRef.current) notify(`Chart unavailable for ${sym}`);
    }
  }

  async function loadIntelligence() {
    const reqId = ++intelligenceReqRef.current;
    setLoadingIntel(true);
    try {
      const [ovRes, fiiRes, newsRes] = await Promise.allSettled([
        apiFetch<IntelligenceOverview>("/api/intelligence/overview"),
        apiFetch<FiiDiiHistoryResponse>("/api/market/fii-dii?days=30"),
        apiFetch<{ items: MarketNewsItem[] }>("/api/market/news?limit=30"),
      ]);
      if (reqId !== intelligenceReqRef.current) return;
      if (ovRes.status === "fulfilled") {
        setIntel(ovRes.value);
      } else {
        notify(`Intelligence overview error: ${ovRes.reason?.message || "Failed"}`);
      }
      if (fiiRes.status === "fulfilled" && fiiRes.value) {
        setFiiHistory(fiiRes.value);
      }
      if (newsRes.status === "fulfilled") {
        setNewsItems(newsRes.value.items || []);
      }
    } finally {
      if (reqId === intelligenceReqRef.current) setLoadingIntel(false);
    }
  }

  async function handleCollectFiiDii() {
    try {
      const res = await apiFetch<any>("/api/market/fii-dii/collect", { method: "POST" });
      notify(res.ok ? "NSE FII/DII data collected and stored." : `FII/DII unavailable: ${res.error || "NSE feed error"}`);
      loadIntelligence();
    } catch (e: any) {
      notify(`FII/DII collect error: ${e.message}`);
    }
  }

  async function handleRefreshNews() {
    try {
      const res = await apiFetch<any>("/api/market/news/refresh", { method: "POST" });
      notify(res.ok ? `News refreshed (${res.inserted || 0} new)` : `News unavailable: ${res.error || "NSE feed error"}`);
      loadIntelligence();
    } catch (e: any) {
      notify(`News refresh error: ${e.message}`);
    }
  }

  async function loadOptions(sym: "NIFTY" | "BANKNIFTY", expiryOverride?: string) {
    const reqId = ++optionReqRef.current;
    setOptDataStatus("UNAVAILABLE");
    setOptChain([]);
    setOptAnalytics({});
    setOptGreeks({});
    setOptPayoff({});
    setOptPayoffCurve([]);
    try {
      const exp = expiryOverride !== undefined ? expiryOverride : optExpiry;
      const q = exp ? `?expiry=${encodeURIComponent(exp)}` : "";
      const res = await apiFetch<any>(`/api/market/option-chain/${sym}${q}`);
      if (reqId !== optionReqRef.current) return;
      setOptChain(res.chain || []);
      setOptExpiries(res.expiries || (res.expiry ? [res.expiry] : []));
      if (!exp && res.expiry) {
        skipNextOptFetchRef.current = `${sym}|${res.expiry}`;
        setOptExpiry(res.expiry);
      }
      if (res.data_status) setOptDataStatus(res.data_status);
      setOptAnalytics(res.analytics || {});
      setOptGreeks(res.atm_ce_greeks || {});
      setOptPayoff(res.sample_spread_payoff || {});
      setOptPayoffCurve(res.payoff_curve || []);
    } catch (e: any) {
      if (reqId !== optionReqRef.current) return;
      setLatestError(e.message);
      notify(`Options load error: ${e.message}`);
    }
  }

  async function loadBrainAndControl() {
    try {
      const [b, j, l, bs, sup, bh, sh, tg] = await Promise.all([
        apiFetch<any>("/api/ai/brain"),
        apiFetch<{ entries: any[] }>("/api/journal"),
        apiFetch<{ logs: any[] }>("/api/logs"),
        apiFetch<any>("/api/broker/status"),
        apiFetch<any>("/api/supervisor/overview").catch(() => null),
        apiFetch<any>("/api/health/brokers").catch(() => null),
        apiFetch<any>("/api/health/system").catch(() => null),
        apiFetch<any>("/api/alerts/telegram/status").catch(() => null),
      ]);
      setBrain(b);
      setJournal(j.entries || []);
      setLogs(l.logs || []);
      setBrokerStatus(bs);
      if (sup) setSupervisorOverview(sup);
      if (bh) setBrokerHealth(bh);
      if (sh) setSystemHealth(sh);
      if (tg) setTelegramStatus(tg);
    } catch {
      // ignore
    }
  }

  async function openTradeDetail(orderId: string) {
    const reqId = ++tradeDetailReqRef.current;
    setLoadingTradeDetail(true);
    setSelectedTradeDetail(null);
    try {
      const detail = await apiFetch<TradeDetail>(`/api/trades/${orderId}/detail`);
      if (reqId !== tradeDetailReqRef.current) return;
      setSelectedTradeDetail(detail);
    } catch (e: any) {
      if (reqId !== tradeDetailReqRef.current) return;
      notify(`Trade detail error: ${e.message}`);
    } finally {
      if (reqId === tradeDetailReqRef.current) {
        setLoadingTradeDetail(false);
      }
    }
  }

  useEffect(() => {
    let ws: WebSocket | null = null;
    let reconnectTimer: ReturnType<typeof setTimeout> | null = null;
    let disposed = false;

    const connectWs = () => {
      if (disposed) return;
      const { apiUrl, apiKey } = getApiConfig();
      if (!apiUrl && isAndroidNative()) return;
      const base = apiUrl || window.location.origin;
      if (!base || base === "null") return;
      const wsBase = base.replace(/^http:/i, "ws:").replace(/^https:/i, "wss:");
      try {
        ws = new WebSocket(`${wsBase}/ws/quotes`);
        ws.onopen = () => {
          ws?.send(JSON.stringify({ type: "auth", api_key: apiKey }));

        };
        ws.onmessage = (ev) => {
          try {
            const payload = JSON.parse(ev.data);
            if (payload?.quotes && !disposed) {
              setWsConnected(true);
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
            // ignore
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

    const timer = setInterval(() => {
      refreshAll();
    }, 15000);

    initApiConfig().then((cfg) => {
      if (disposed) return;
      setCfgUrl(cfg.apiUrl);
      setCfgKey(cfg.apiKey);
      refreshAll();
      loadIntelligence();
      loadBrainAndControl();
      connectWs();
    });

    return () => {
      disposed = true;
      clearInterval(timer);
      if (reconnectTimer) clearTimeout(reconnectTimer);
      if (ws) ws.close();
    };
  }, []);

  useEffect(() => {
    if (tab !== "radar") return;
    loadChart(chartSym, chartInterval);
    const timer = setInterval(() => loadChart(chartSym, chartInterval), 60000);
    return () => { clearInterval(timer); chartReqRef.current++; };
  }, [tab, chartSym, chartInterval]);

  useEffect(() => {
    if (tab !== "options") return;
    const key = `${optSymbol}|${optExpiry}`;
    if (optExpiry && skipNextOptFetchRef.current === key) {
      skipNextOptFetchRef.current = "";
    } else {
      loadOptions(optSymbol, optExpiry);
    }
    const timer = setInterval(() => loadOptions(optSymbol, optExpiry), 30000);
    return () => { clearInterval(timer); optionReqRef.current++; };
  }, [tab, optSymbol, optExpiry]);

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

  async function partialCloseTrade(orderId: string, qty: number) {
    const exitQty = Math.max(1, Math.floor(qty / 2));
    try {
      await apiFetch(`/api/paper/partial-close/${orderId}`, {
        method: "POST",
        body: JSON.stringify({ exit_qty: exitQty, reason: "PARTIAL_EXIT" }),
      });
      notify(`Partially exited ${exitQty} qty of ${orderId}`);
      await refreshAll();
    } catch (e: any) {
      notify(e.message || "Partial close failed");
    }
  }

  async function updateDemoCapital() {
    const cap = Number(demoCapInput);
    if (!Number.isFinite(cap) || cap < 1000) {
      notify("Demo capital must be at least ₹1,000");
      return;
    }
    try {
      const res = await apiFetch<{ demo_account: any }>("/api/demo-account/config", {
        method: "PUT",
        body: JSON.stringify({ starting_capital: cap }),
      });
      setDemoAccount(res.demo_account);
      notify(`Demo capital updated to ₹${cap.toLocaleString("en-IN")}`);
      await refreshAll();
    } catch (e: any) {
      notify(e.message || "Failed to update demo capital");
    }
  }

  async function resetDemoAccount() {
    if (!window.confirm("Reset demo account? This clears active demo positions/trades and logs an audit entry.")) {
      return;
    }
    const cap = Number(demoCapInput) || 100000;
    try {
      const res = await apiFetch<{ demo_account: any }>("/api/demo-account/reset", {
        method: "POST",
        body: JSON.stringify({ confirm: true, starting_capital: cap }),
      });
      setDemoAccount(res.demo_account);
      notify(`Demo account reset with ₹${cap.toLocaleString("en-IN")} virtual capital.`);
      await refreshAll();
    } catch (e: any) {
      notify(e.message || "Demo account reset failed");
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

  async function handleRunOptionsSafety() {
    try {
      const res = await apiFetch<any>("/api/options/safety-check", { method: "POST" });
      setOptionsSafety(res);
      notify(`Options Safety Suite: ${res.passed_count}/${res.total_checks} checks passed`);
      loadBrainAndControl();
    } catch (err: any) {
      notify(`Options safety check failed: ${err.message}`);
    }
  }

  async function handleSendDailyReport() {
    try {
      const res = await apiFetch<any>("/api/alerts/telegram/daily-report", { method: "POST" });
      notify(res.ok ? `Daily Telegram report sent (${res.agents_reported} agents)` : "Telegram daily report skipped (configure bot token & chat ID)");
    } catch (err: any) {
      notify(`Daily report error: ${err.message}`);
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

  const worker = health?.worker_heartbeat;
  const scan = worker?.last_cycle_summary;
  const dataMode = health?.data_mode || "UNAVAILABLE";
  const openTrades = trades.filter((t) => t.status === "OPEN");
  const closedTrades = trades.filter((t) => t.status !== "OPEN");
  const riskPct = analytics ? Math.min(100, (analytics.daily_risk_used / analytics.daily_risk_budget) * 100) : 0;

  return (
    <>
      <header className="topbar">
        <div>
          <div className="brand">
            STOCKYARI <span style={{ color: "var(--blue)" }}>V{version}</span>
          </div>
          <div style={{ fontSize: 11, color: "var(--muted)" }}>
            {health?.data_provider || (loadingSync ? "Connecting..." : "Disconnected")} · {wsConnected ? "Connected" : health ? "Polling" : "Offline"}
          </div>
        </div>

        <nav className="desktop-nav">
          {NAV_ITEMS.map(({ id, label, Icon }) => (
            <button
              key={id}
              className={`desk-tab ${tab === id ? "active" : ""}`}
              onClick={() => {
                setTab(id);
                if (id === "intel") loadIntelligence();
                if (id === "brain" || id === "control") loadBrainAndControl();
              }}
            >
              <Icon size={15} /> {label}
            </button>
          ))}
        </nav>

        <div className="badges">
          <span className="badge badge-paper">PAPER_ONLY</span>
          <span className={`badge badge-${dataMode}`}>{dataMode}</span>
          <button
            className="btn btn-secondary btn-sm"
            onClick={() => setTheme((t) => (t === "dark" ? "light" : "dark"))}
            aria-label="Toggle theme"
          >
            {theme === "dark" ? <Sun size={14} /> : <Moon size={14} />}
          </button>
          <button className="btn btn-secondary btn-sm" onClick={refreshAll} aria-label="Refresh" disabled={loadingSync}>
            <RefreshCw size={14} />
          </button>
        </div>
      </header>

      <main className="container">
        {!health && !loadingSync && tab !== "control" && (
          <div className="card row" role="status">
            <span>Market data unavailable. Check your connection and API settings.</span>
            <button className="btn btn-secondary" onClick={() => setTab("control")}>Open Control</button>
          </div>
        )}
        {toast && <div className="toast">{toast}</div>}
        {((isAndroidNative() && !getApiConfig().apiUrl) || (!health && latestError)) && tab !== "control" && (
          <div className="card" style={{ borderColor: "var(--amber)", background: "rgba(245, 158, 11, 0.08)" }}>
            <div className="row" style={{ flexWrap: "wrap", gap: 8 }}>
              <div style={{ fontSize: 12 }}>
                <strong>{isAndroidNative() && !getApiConfig().apiUrl ? "Backend Setup Required:" : "Backend Disconnected:"}</strong>{" "}
                {latestError || "Enter your deployed HTTPS Backend URL and API Key in Control."}
              </div>
              <div style={{ display: "flex", gap: 6 }}>
                <button className="btn btn-secondary btn-sm" onClick={refreshAll} disabled={loadingSync}>
                  {loadingSync ? "Retrying..." : "Retry"}
                </button>
                <button className="btn btn-primary btn-sm" onClick={() => setTab("control")}>
                  Connection Setup
                </button>
              </div>
            </div>
          </div>
        )}

        {tab === "radar" && (
          <>
            <div className="grid-4">
              {["NIFTY", "BANKNIFTY", "SENSEX", "INDIAVIX"].map((idx) => {
                const q = quotes[idx];
                const chg = q?.change_pct;
                return (
                  <div
                    className="card"
                    key={idx}
                    onClick={() => idx !== "INDIAVIX" && setChartSym(idx)}
                    style={{ cursor: idx !== "INDIAVIX" ? "pointer" : "default" }}
                  >
                    <div className="row">
                      <span className="kpi-label">{idx === "NIFTY" ? "NIFTY 50" : idx === "BANKNIFTY" ? "BANK NIFTY" : idx === "INDIAVIX" ? "INDIA VIX" : idx}</span>
                      <span className={`badge badge-${q?.status || "UNAVAILABLE"}`}>{q?.status || "UNAVAILABLE"}</span>
                    </div>
                    <div className="kpi-value">
                      {quotePrice(q, idx !== "INDIAVIX")}
                    </div>
                    {chg != null && (
                      <div className={`tabular ${chg >= 0 ? "text-green" : "text-red"}`} style={{ fontSize: 11, fontWeight: 700, marginTop: 2 }}>
                        {chg >= 0 ? "+" : ""}{chg.toFixed(2)}%
                      </div>
                    )}
                  </div>
                );
              })}
            </div>

            <div className="card" style={{ padding: "10px 14px" }}>
              <div className="row" style={{ flexWrap: "wrap", gap: 8, fontSize: 12 }}>
                <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                  <span className={`badge ${marketCalendar?.session_open ? "badge-LIVE" : "badge-CACHED"}`}>
                    {marketCalendar ? (marketCalendar.session_open ? "NSE/BSE OPEN" : "MARKET CLOSED") : "SESSION CHECKING"}
                  </span>
                  <span style={{ color: "var(--muted)" }}>
                    {marketCalendar?.reason || "09:15–15:30 IST"}
                  </span>
                </div>
                <div style={{ color: "var(--muted)", fontSize: 11 }} className="tabular">
                  Source: <strong>{health?.data_provider || "NONE"}</strong> · Updated: <strong>{formatTime(lastMarketUpdate || health?.last_market_data_update) || "—"}</strong>
                </div>
              </div>
            </div>

            {intel && (
              <div className="card" style={{ padding: "10px 14px" }}>
                <div className="row" style={{ flexWrap: "wrap" }}>
                  <div style={{ fontSize: 13 }}>
                    <strong>Market Regime:</strong> {intel.regime.label.replace(/_/g, " ")} ({intel.regime.confidence}% conf)
                    <span style={{ color: "var(--muted)", marginLeft: 8 }}>{intel.regime.summary}</span>
                  </div>
                  <button className="btn btn-secondary btn-sm" onClick={() => setTab("intel")}>
                    Full Intelligence
                  </button>
                </div>
              </div>
            )}

            <div className="card">
              <div className="card-title">
                <span style={{ display: "flex", alignItems: "center", gap: 6 }}>
                  Technical Chart <span className={`badge badge-${chartDataStatus}`}>{chartDataStatus}</span>
                </span>
                <select
                  value={chartSym}
                  onChange={(e) => setChartSym(e.target.value)}
                  style={{ width: "auto", minHeight: 32, padding: "4px 8px", fontSize: 12 }}
                >
                  {Object.keys(quotes)
                    .filter((s) => s !== "INDIAVIX")
                    .map((s) => (
                      <option key={s} value={s}>
                        {s}
                      </option>
                    ))}
                </select>
              </div>
              <CandlestickChart
                candles={candles}
                symbol={chartSym}
                interval={chartReturnedInterval || chartInterval}
                indicators={indicators}
                trades={trades}
                onIntervalChange={setChartInterval}
              />
              <div className="grid-3" style={{ marginTop: 10 }}>
                <div className="kpi-box">
                  <div className="kpi-label">EMA 9 / EMA 21</div>
                  <div className="tabular" style={{ fontWeight: 700 }}>
                    {indicators.ema_9 ?? "--"} / {indicators.ema_21 ?? "--"}
                  </div>
                </div>
                <div className="kpi-box">
                  <div className="kpi-label">RSI (14) / ATR (14)</div>
                  <div className="tabular" style={{ fontWeight: 700 }}>
                    {indicators.rsi_14 ?? "--"} / {indicators.atr_14 ?? "--"}
                  </div>
                </div>
                <div className="kpi-box">
                  <div className="kpi-label">VWAP (20-bar)</div>
                  <div className="tabular" style={{ fontWeight: 700 }}>₹{indicators.vwap ?? "--"}</div>
                </div>
              </div>
            </div>

            {(() => {
              const equities = Object.values(quotes).filter(
                (q) => !["NIFTY", "BANKNIFTY", "SENSEX", "INDIAVIX"].includes(q.symbol) && (q.status === "LIVE" || q.status === "DELAYED") && q.ltp > 0
              );
              const withChg = equities.filter((q) => q.change_pct != null);
              const gainers = [...withChg].sort((a, b) => (b.change_pct || 0) - (a.change_pct || 0)).slice(0, 3);
              const losers = [...withChg].sort((a, b) => (a.change_pct || 0) - (b.change_pct || 0)).slice(0, 3);
              const highVol = [...equities].sort((a, b) => Math.abs(b.change_pct || 0) - Math.abs(a.change_pct || 0) || (b.volume || 0) - (a.volume || 0)).slice(0, 3);
              const near52H = equities.filter((q) => q.high_52w && q.high_52w > 0).sort((a, b) => (a.high_52w! - a.ltp) / a.high_52w! - (b.high_52w! - b.ltp) / b.high_52w!).slice(0, 2);
              const near52L = equities.filter((q) => q.low_52w && q.low_52w > 0).sort((a, b) => (a.ltp - a.low_52w!) / a.low_52w! - (b.ltp - b.low_52w!) / b.low_52w!).slice(0, 2);
              return (
                <div className="card">
                  <div className="card-title">
                    <span>Market Movers & 52W Extremes</span>
                    <span className={`badge badge-${dataMode}`}>{equities.length} Priced</span>
                  </div>
                  {equities.length === 0 ? (
                    <div className="kpi-label">Waiting for verified LIVE/DELAYED equity quotes to compute gainers, losers, and 52-week highs/lows.</div>
                  ) : (
                    <div className="grid-4">
                      <div className="kpi-box">
                        <div className="kpi-label">Top Gainers</div>
                        {gainers.length ? gainers.map((g) => (
                          <div key={g.symbol} className="row tabular" style={{ fontSize: 11, marginTop: 4, cursor: "pointer" }} onClick={() => setChartSym(g.symbol)}>
                            <strong>{g.symbol}</strong>
                            <span className="text-green">+{Number(g.change_pct).toFixed(2)}%</span>
                          </div>
                        )) : <div className="kpi-label" style={{ marginTop: 4 }}>—</div>}
                      </div>
                      <div className="kpi-box">
                        <div className="kpi-label">Top Losers</div>
                        {losers.length ? losers.map((l) => (
                          <div key={l.symbol} className="row tabular" style={{ fontSize: 11, marginTop: 4, cursor: "pointer" }} onClick={() => setChartSym(l.symbol)}>
                            <strong>{l.symbol}</strong>
                            <span className="text-red">{Number(l.change_pct).toFixed(2)}%</span>
                          </div>
                        )) : <div className="kpi-label" style={{ marginTop: 4 }}>—</div>}
                      </div>
                      <div className="kpi-box">
                        <div className="kpi-label">High Volatility</div>
                        {highVol.map((v) => (
                          <div key={v.symbol} className="row tabular" style={{ fontSize: 11, marginTop: 4, cursor: "pointer" }} onClick={() => setChartSym(v.symbol)}>
                            <strong>{v.symbol}</strong>
                            <span>₹{v.ltp.toLocaleString("en-IN")}</span>
                          </div>
                        ))}
                      </div>
                      <div className="kpi-box">
                        <div className="kpi-label">52W High / Low</div>
                        {near52H.map((h) => (
                          <div key={`h-${h.symbol}`} className="row tabular" style={{ fontSize: 11, marginTop: 4 }}>
                            <strong className="text-green">H {h.symbol}</strong>
                            <span>₹{h.high_52w?.toLocaleString("en-IN")}</span>
                          </div>
                        ))}
                        {near52L.map((l) => (
                          <div key={`l-${l.symbol}`} className="row tabular" style={{ fontSize: 11, marginTop: 4 }}>
                            <strong className="text-red">L {l.symbol}</strong>
                            <span>₹{l.low_52w?.toLocaleString("en-IN")}</span>
                          </div>
                        ))}
                        {!near52H.length && !near52L.length && <div className="kpi-label" style={{ marginTop: 4 }}>Provider 52W fields unavailable</div>}
                      </div>
                    </div>
                  )}
                </div>
              );
            })()}

            <div className="card">
              <div className="card-title">
                <span>Watchlist</span>
                <input className="input watch-filter" aria-label="Filter watchlist" placeholder="Filter symbols" value={watchFilter} onChange={e => setWatchFilter(e.target.value)} />
                <span>{Object.keys(quotes).length} Instruments</span>
              </div>
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Symbol</th>
                      <th>LTP</th>
                      <th>Chg%</th>
                      <th>Bid / Ask</th>
                      <th>Volume</th>
                      <th>Status</th>
                    </tr>
                  </thead>
                  <tbody>
                    {Object.values(quotes).filter(q => q.symbol.includes(watchFilter.trim().toUpperCase())).map((q) => (
                      <tr key={q.symbol} onClick={() => q.symbol !== "INDIAVIX" && setChartSym(q.symbol)} style={{ cursor: "pointer" }}>
                        <td><strong>{q.symbol}</strong></td>
                        <td className="tabular">{quotePrice(q, q.symbol !== "INDIAVIX")}</td>
                        <td className={`tabular ${(q.change_pct ?? 0) >= 0 ? "text-green" : "text-red"}`}>
                          {q.change_pct != null ? `${q.change_pct >= 0 ? "+" : ""}${q.change_pct.toFixed(2)}%` : "—"}
                        </td>
                        <td>{q.bid && q.ask ? `${q.bid} / ${q.ask}` : "--"}</td>
                        <td>{(q.volume || 0).toLocaleString("en-IN")}</td>
                        <td><span className={`badge badge-${q.status}`}>{q.status}</span></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>

            <div className="card">
              <div className="card-title">
                <span>AI Quantitative Scanner</span>
                <span>{setups.length} Live Setups</span>
              </div>
              {setups.length === 0 ? (
                <div className="kpi-label">
                  No LIVE/DELAYED setups qualified right now. Connect Kotak Neo or Upstox in Control to scan live markets.
                </div>
              ) : (
                <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
                  {setups.map((s) => (
                    <div key={s.symbol} className="kpi-box">
                      <div className="row">
                        <span style={{ display: "flex", alignItems: "center", gap: 6 }}>
                          <strong>{s.symbol} · ₹{s.ltp}</strong>
                          <span className={`badge badge-${s.data_status}`}>{s.data_status}</span>
                        </span>
                        <span className={s.bias === "BULLISH" ? "text-green" : "text-red"} style={{ fontWeight: 700 }}>
                          {s.bias} (RSI {s.rsi_14})
                        </span>
                      </div>
                      <div style={{ fontSize: 12, color: "var(--muted)", margin: "4px 0 6px" }}>
                        {s.suggested_strategy} · SL ₹{s.stop_loss} · Target ₹{s.target_price}
                      </div>
                      {(s.order_flow || s.volume_analysis) && (
                        <div style={{ fontSize: 11, color: "var(--muted)", marginBottom: 8, display: "flex", gap: 8, flexWrap: "wrap" }} className="tabular">
                          {s.volume_analysis?.rvol != null && <span>RVOL: <strong>{s.volume_analysis.rvol}x</strong></span>}
                          {s.order_flow?.pressure && <span>Flow: <strong>{s.order_flow.pressure}</strong></span>}
                          {s.order_flow?.bid_ask_imbalance_ratio != null && (
                            <span>Bid/Ask: <strong>{s.order_flow.bid_ask_imbalance_ratio}x</strong></span>
                          )}
                          {s.order_flow?.vwap_deviation_pct != null && (
                            <span>VWAP Dev: <strong>{s.order_flow.vwap_deviation_pct}%</strong></span>
                          )}
                        </div>
                      )}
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
              )}
            </div>

            {intel && (
              <div className="card">
                <div className="card-title">
                  <span>Market Breadth & Sector Heatmap</span>
                  <span className={`badge badge-${intel.breadth_and_sectors.status || "UNAVAILABLE"}`}>
                    {intel.breadth_and_sectors.market_regime || intel.regime.label}
                  </span>
                </div>
                <div className="grid-4" style={{ marginBottom: 8 }}>
                  <div className="kpi-box">
                    <div className="kpi-label">A/D Ratio</div>
                    <div className="kpi-value">{intel.breadth_and_sectors.ad_ratio}</div>
                  </div>
                  <div className="kpi-box">
                    <div className="kpi-label">&gt; EMA20</div>
                    <div className="kpi-value">
                      {intel.breadth_and_sectors.pct_above_ema20 ?? intel.breadth_and_sectors.pct_above_ema21}%
                    </div>
                  </div>
                  <div className="kpi-box">
                    <div className="kpi-label">&gt; EMA50</div>
                    <div className="kpi-value">{intel.breadth_and_sectors.pct_above_ema50 ?? "--"}%</div>
                  </div>
                  <div className="kpi-box">
                    <div className="kpi-label">FII / DII</div>
                    <div className="kpi-value" style={{ fontSize: 13 }}>
                      {fiiHistory?.latest ? `₹${fiiHistory.latest.fii_cash_net}/${fiiHistory.latest.dii_cash_net}` : intel.fii_dii.status}
                    </div>
                  </div>
                </div>
                <div className="sector-heatmap">
                  {intel.breadth_and_sectors.sectors.slice(0, 9).map((sec) => (
                    <div
                      key={sec.sector}
                      className={`sector-tile ${sec.avg_change_pct >= 0.15 ? "pos" : sec.avg_change_pct <= -0.15 ? "neg" : ""}`}
                    >
                      <strong style={{ fontSize: 10 }}>{sec.sector}</strong>
                      <span className={`tabular ${sec.avg_change_pct >= 0 ? "text-green" : "text-red"}`} style={{ fontWeight: 700 }}>
                        {sec.avg_change_pct >= 0 ? "+" : ""}{sec.avg_change_pct}%
                      </span>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </>
        )}

        {tab === "intel" && (
          <IntelligenceView
            intel={intel}
            fiiHistory={fiiHistory}
            newsItems={newsItems}
            loading={loadingIntel}
            onRefresh={loadIntelligence}
            onCollectFiiDii={handleCollectFiiDii}
            onRefreshNews={handleRefreshNews}
          />
        )}

        {tab === "options" && (
          <>
            <div className="card">
              <div className="card-title">
                <span style={{ display: "flex", alignItems: "center", gap: 6 }}>
                  Options Intelligence <span className={`badge badge-${optDataStatus}`}>{optDataStatus}</span>
                </span>
                <div style={{ display: "flex", gap: 6, flexWrap: "wrap", alignItems: "center" }}>
                  {(["NIFTY", "BANKNIFTY"] as const).map((sym) => (
                    <button
                      key={sym}
                      className={`btn btn-sm ${optSymbol === sym ? "btn-primary" : "btn-secondary"}`}
                      onClick={() => { setOptExpiry(""); setOptStrikeFilter("ALL"); setOptSymbol(sym); }}
                    >
                      {sym}
                    </button>
                  ))}
                  {optExpiries.length > 0 && (
                    <select className="input" style={{ width: "auto", minHeight: 30, padding: "2px 8px", fontSize: 12 }} value={optExpiry} onChange={(e) => setOptExpiry(e.target.value)}>
                      {optExpiries.map((exp) => <option key={exp} value={exp}>{exp}</option>)}
                    </select>
                  )}
                  {optChain.length > 0 && (
                    <select className="input" style={{ width: "auto", minHeight: 30, padding: "2px 8px", fontSize: 12 }} value={optStrikeFilter} onChange={(e) => setOptStrikeFilter(e.target.value)}>
                      <option value="ALL">All Strikes</option>
                      <option value="ATM">Near ATM (±3)</option>
                      {optChain.map((r) => <option key={r.strike} value={String(r.strike)}>{r.strike}</option>)}
                    </select>
                  )}
                </div>
              </div>
              <div className="grid-4">
                <div className="kpi-box">
                  <div className="kpi-label">PCR (OI / Vol)</div>
                  <div className="kpi-value">{optAnalytics.pcr_oi ?? "--"} / {optAnalytics.pcr_vol ?? "--"}</div>
                </div>
                <div className="kpi-box">
                  <div className="kpi-label">Max Pain</div>
                  <div className="kpi-value">{optAnalytics.max_pain ?? "--"}</div>
                </div>
                <div className="kpi-box">
                  <div className="kpi-label">Call / Put Wall</div>
                  <div className="kpi-value" style={{ fontSize: 15 }}>
                    {optAnalytics.call_wall ?? "--"} / {optAnalytics.put_wall ?? "--"}
                  </div>
                </div>
                <div className="kpi-box">
                  <div className="kpi-label">ATM CE Δ / Γ / Θ / V</div>
                  <div className="kpi-value" style={{ fontSize: 13 }}>
                    {optGreeks.delta ?? "--"} / {optGreeks.gamma ?? "--"} / {optGreeks.theta ?? "--"} / {optGreeks.vega ?? "--"}
                  </div>
                </div>
              </div>
            </div>

            <div className="card">
              <div className="card-title">
                <span>Defined-Risk Bull Call Spread Payoff</span>
                <span className="badge badge-LIVE">Leg-Level MTM Active (PAPER_ONLY)</span>
              </div>
              <div className="kpi-label" style={{ marginBottom: 10 }}>
                Options analytics, Greeks, leg-level MTM tracking, and expiry intrinsic settlement are active for verified LIVE/DELAYED spreads under central ₹3,000 risk controls.
              </div>
              <div className="grid-2">
                <div className="kpi-box">
                  <div className="kpi-label">Max Loss (Defined Risk)</div>
                  <div className="kpi-value text-red">₹{optPayoff.max_loss ?? "--"}</div>
                </div>
                <div className="kpi-box">
                  <div className="kpi-label">Max Profit / Breakeven</div>
                  <div className="kpi-value text-green">₹{optPayoff.max_profit ?? "--"} ({optPayoff.breakeven ?? "--"})</div>
                </div>
              </div>
              {optPayoffCurve.length >= 2 && (() => {
                const pw = 480, ph = 90;
                const pnls = optPayoffCurve.map((p) => p.pnl);
                const maxY = Math.max(...pnls, 1);
                const minY = Math.min(...pnls, -1);
                const spanY = maxY - minY || 1;
                const y0 = 10 + ((maxY - 0) / spanY) * (ph - 20);
                const pts = optPayoffCurve.map((pt, i) => {
                  const x = 10 + (i / (optPayoffCurve.length - 1)) * (pw - 20);
                  const y = 10 + ((maxY - pt.pnl) / spanY) * (ph - 20);
                  return `${x.toFixed(1)},${y.toFixed(1)}`;
                }).join(" ");
                return (
                  <svg viewBox={`0 0 ${pw} ${ph}`} style={{ width: "100%", height: 95, marginTop: 10, background: "var(--chart-bg)", borderRadius: 8, border: "1px solid var(--border)" }}>
                    <line x1={10} y1={y0} x2={pw - 10} y2={y0} stroke="var(--muted)" strokeDasharray="3 3" strokeWidth={0.9} />
                    <polyline fill="none" stroke="var(--green)" strokeWidth={2} points={pts} />
                  </svg>
                );
              })()}
            </div>

            <div className="card">
              <div className="card-title">Option Chain ({optSymbol})</div>
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>CE OI</th>
                      <th>CE IV%</th>
                      <th>CE LTP</th>
                      <th>Strike</th>
                      <th>PE LTP</th>
                      <th>PE IV%</th>
                      <th>PE OI</th>
                    </tr>
                  </thead>
                  <tbody>
                    {!optChain.length && <tr><td colSpan={7}>No option chain available for {optSymbol}.</td></tr>}
                    {optChain
                      .filter((row, idx, arr) => {
                        if (optStrikeFilter === "ALL") return true;
                        if (optStrikeFilter === "ATM") {
                          const atmIdx = arr.findIndex((r) => r.is_atm);
                          return atmIdx < 0 || Math.abs(idx - atmIdx) <= 3;
                        }
                        return String(row.strike) === optStrikeFilter;
                      })
                      .map((row) => (
                        <tr key={row.strike} style={row.is_atm ? { background: "var(--green-soft)" } : undefined}>
                          <td>{(row.ce_oi / 100000).toFixed(1)}L{row.ce_oi_change ? ` (${row.ce_oi_change > 0 ? "+" : ""}${(row.ce_oi_change / 1000).toFixed(0)}k)` : ""}</td>
                          <td>{row.ce_iv == null ? "—" : `${row.ce_iv}%`}</td>
                          <td>₹{row.ce_ltp}</td>
                          <td style={{ fontWeight: 700 }}>{row.strike}</td>
                          <td>₹{row.pe_ltp}</td>
                          <td>{row.pe_iv == null ? "—" : `${row.pe_iv}%`}</td>
                          <td>{(row.pe_oi / 100000).toFixed(1)}L{row.pe_oi_change ? ` (${row.pe_oi_change > 0 ? "+" : ""}${(row.pe_oi_change / 1000).toFixed(0)}k)` : ""}</td>
                        </tr>
                      ))}
                  </tbody>
                </table>
              </div>
            </div>
          </>
        )}

        {tab === "trades" && !analytics && (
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

        {tab === "trades" && analytics && (
          <>
            {demoAccount && (
              <div className="card">
                <div className="card-title">
                  <span>Demo Account (PAPER_ONLY)</span>
                  <span className="badge badge-LIVE">Resets: {demoAccount.reset_count}</span>
                </div>
                <div className="grid-4" style={{ marginBottom: 10 }}>
                  <div className="kpi-box">
                    <div className="kpi-label">Starting Capital</div>
                    <div className="kpi-val">₹{demoAccount.starting_capital.toLocaleString("en-IN")}</div>
                  </div>
                  <div className="kpi-box">
                    <div className="kpi-label">Available Cash</div>
                    <div className="kpi-val text-green">₹{demoAccount.available_cash.toLocaleString("en-IN")}</div>
                  </div>
                  <div className="kpi-box">
                    <div className="kpi-label">Open Exposure</div>
                    <div className="kpi-val">₹{demoAccount.open_exposure.toLocaleString("en-IN")}</div>
                  </div>
                  <div className="kpi-box">
                    <div className="kpi-label">Return %</div>
                    <div className={`kpi-val ${demoAccount.return_pct >= 0 ? "text-green" : "text-red"}`}>{demoAccount.return_pct}%</div>
                  </div>
                </div>
                <div className="row" style={{ gap: 8, flexWrap: "wrap" }}>
                  <input
                    className="input"
                    type="number"
                    style={{ width: 140 }}
                    value={demoCapInput}
                    onChange={(e) => setDemoCapInput(e.target.value)}
                    placeholder="Virtual Capital"
                  />
                  <button className="btn btn-secondary btn-sm" onClick={updateDemoCapital}>Set Capital</button>
                  <button className="btn btn-danger btn-sm" onClick={resetDemoAccount}>Reset Demo Account</button>
                </div>
              </div>
            )}
            <div className="card">
              <div className="card-title">
                <span>Daily Risk Budget (Intraday + Options)</span>
                <span className={analytics.daily_loss_locked ? "text-red" : "text-green"}>
                  ₹{analytics.daily_risk_used.toFixed(0)} / ₹{analytics.daily_risk_budget.toFixed(0)}
                </span>
              </div>
              <div className="risk-bar-bg">
                <div
                  className="risk-bar-fill"
                  style={{
                    width: `${riskPct}%`,
                    background: analytics.daily_loss_locked ? "var(--red)" : analytics.daily_risk_used >= 2400 ? "var(--amber)" : "var(--green)",
                  }}
                />
              </div>
              <div className="row" style={{ marginTop: 8, fontSize: 12, color: "var(--muted)" }}>
                <span>Warning: ₹2,400 · Hard Lock: ₹3,000</span>
                <span>Swing Open: ₹{analytics.swing_open_risk.toFixed(0)} / ₹{analytics.swing_max_per_trade.toFixed(0)}</span>
              </div>
              <button className="btn btn-danger" style={{ width: "100%", marginTop: 12 }} onClick={emergencySquareOff}>
                <ShieldAlert size={16} /> 1-Tap Emergency Square-Off (Intraday/Options)
              </button>
            </div>

            <div className="grid-4">
              <div className="card">
                <div className="kpi-label">Virtual Equity</div>
                {analytics.unpriced_symbols?.length ? (
                  <div role="status">Valuation unavailable: {analytics.unpriced_symbols.join(", ")}</div>
                ) : <div className="kpi-value">₹{analytics.current_equity.toLocaleString("en-IN")}</div>}
              </div>
              <div className="card">
                <div className="kpi-label">Total P&L (Real / MTM)</div>
                <div className={`kpi-value ${analytics.total_pnl >= 0 ? "text-green" : "text-red"}`}>
                  ₹{analytics.total_pnl.toFixed(2)}
                </div>
                <div className="kpi-label tabular" style={{ marginTop: 2 }}>
                  R: ₹{analytics.realized_net_pnl.toFixed(0)} · U: ₹{analytics.unrealized_pnl.toFixed(0)}
                </div>
              </div>
              <div className="card">
                <div className="kpi-label">Today's P&L</div>
                <div className={`kpi-value ${analytics.todays_pnl >= 0 ? "text-green" : "text-red"}`}>
                  ₹{analytics.todays_pnl.toFixed(2)}
                </div>
              </div>
              <div className="card">
                <div className="kpi-label">Weekly / Monthly</div>
                <div className="kpi-value" style={{ fontSize: 14 }}>
                  ₹{analytics.weekly_pnl.toFixed(0)} / ₹{analytics.monthly_pnl.toFixed(0)}
                </div>
              </div>
            </div>

            <div className="grid-4">
              <div className="kpi-box">
                <div className="kpi-label">Win Rate</div>
                <div className="kpi-value">{analytics.win_rate}%</div>
              </div>
              <div className="kpi-box">
                <div className="kpi-label">Profit Factor</div>
                <div className="kpi-value">{analytics.profit_factor}</div>
              </div>
              <div className="kpi-box">
                <div className="kpi-label">Avg Win / Avg Loss</div>
                <div className="kpi-value" style={{ fontSize: 14 }}>
                  <span className="text-green">₹{analytics.avg_winning_trade.toFixed(0)}</span> /{" "}
                  <span className="text-red">₹{analytics.avg_losing_trade.toFixed(0)}</span>
                </div>
              </div>
              <div className="kpi-box">
                <div className="kpi-label">Max Drawdown</div>
                <div className="kpi-value text-red">
                  ₹{analytics.max_drawdown.toFixed(0)} ({analytics.max_drawdown_pct.toFixed(1)}%)
                </div>
              </div>
            </div>

            <div className="card">
              <div className="card-title">Equity Curve</div>
              <EquityCurveChart points={analytics.equity_curve} />
            </div>

            <div className="grid-2">
              <div className="card">
                <div className="card-title">Segment Performance</div>
                <div className="table-wrap">
                  <table>
                    <thead>
                      <tr>
                        <th>Segment</th>
                        <th>Trades</th>
                        <th>Win%</th>
                        <th>Net P&L</th>
                      </tr>
                    </thead>
                    <tbody>
                      {analytics.segment_performance.map((s) => (
                        <tr key={s.segment}>
                          <td><strong>{s.segment}</strong></td>
                          <td>{s.trades}</td>
                          <td>{s.win_rate}%</td>
                          <td className={s.net_pnl >= 0 ? "text-green" : "text-red"}>₹{s.net_pnl.toFixed(2)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>

              <div className="card">
                <div className="card-title">Strategy Performance</div>
                {analytics.strategy_performance.length === 0 ? (
                  <div className="kpi-label">No closed strategy trades yet.</div>
                ) : (
                  <div className="table-wrap">
                    <table>
                      <thead>
                        <tr>
                          <th>Strategy</th>
                          <th>Trades</th>
                          <th>Win%</th>
                          <th>Net P&L</th>
                        </tr>
                      </thead>
                      <tbody>
                        {analytics.strategy_performance.map((s) => (
                          <tr key={s.strategy}>
                            <td><strong>{s.strategy}</strong></td>
                            <td>{s.trades}</td>
                            <td>{s.win_rate}%</td>
                            <td className={s.net_pnl >= 0 ? "text-green" : "text-red"}>₹{s.net_pnl.toFixed(2)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>
            </div>

            {((analytics.agent_performance?.length || 0) > 0 || (analytics.instrument_performance?.length || 0) > 0) && (
              <div className="grid-2">
                <div className="card">
                  <div className="card-title">Performance by Agent</div>
                  <div className="table-wrap">
                    <table>
                      <thead>
                        <tr><th>Agent</th><th>Trades</th><th>Win%</th><th>Net P&L</th></tr>
                      </thead>
                      <tbody>
                        {(analytics.agent_performance || []).map((a) => (
                          <tr key={a.agent}>
                            <td><strong>{a.agent}</strong></td>
                            <td>{a.trades}</td>
                            <td>{a.win_rate}%</td>
                            <td className={a.net_pnl >= 0 ? "text-green" : "text-red"}>₹{a.net_pnl.toFixed(2)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
                <div className="card">
                  <div className="card-title">Performance by Instrument</div>
                  <div className="table-wrap">
                    <table>
                      <thead>
                        <tr><th>Symbol</th><th>Trades</th><th>Win%</th><th>Net P&L</th></tr>
                      </thead>
                      <tbody>
                        {(analytics.instrument_performance || []).slice(0, 10).map((inst) => (
                          <tr key={inst.symbol}>
                            <td><strong>{inst.symbol}</strong></td>
                            <td>{inst.trades}</td>
                            <td>{inst.win_rate}%</td>
                            <td className={inst.net_pnl >= 0 ? "text-green" : "text-red"}>₹{inst.net_pnl.toFixed(2)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              </div>
            )}

            <div className="card">
              <div className="card-title">
                <span>Open Paper Positions ({openTrades.length})</span>
                <span className="kpi-label">Tap any trade for full AI explanation & timeline</span>
              </div>
              {openTrades.length === 0 ? (
                <div className="kpi-label">No open paper positions.</div>
              ) : (
                <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                  {openTrades.map((t) => {
                    const liveQ = quotes[t.symbol];
                    const hasLtp = liveQ && (liveQ.status === "LIVE" || liveQ.status === "DELAYED") && liveQ.ltp > 0;
                    const ltp = hasLtp ? liveQ.ltp : null;
                    const upnl = ltp != null ? ((t.side === "BUY" ? ltp - t.entry_price : t.entry_price - ltp) * t.quantity) : null;
                    const rewardPot = Math.abs(t.target_price - t.entry_price) * t.quantity;
                    return (
                      <div key={t.order_id} className="kpi-box clickable" onClick={() => openTradeDetail(t.order_id)}>
                        <div className="row">
                          <span style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
                            <strong>{t.symbol} ({t.side} · {t.asset_type})</strong>
                            <span className={`badge badge-${(hasLtp ? liveQ.status : t.data_status) || "CACHED"}`}>
                              {t.data_provider || (hasLtp ? liveQ.source : t.data_status) || "PAPER"}
                            </span>
                          </span>
                          <span className={`tabular ${upnl == null ? "" : upnl >= 0 ? "text-green" : "text-red"}`} style={{ fontWeight: 700 }}>
                            {upnl != null ? `${upnl >= 0 ? "+" : ""}₹${upnl.toFixed(2)}` : `Qty ${t.quantity}`}
                          </span>
                        </div>
                        <div style={{ fontSize: 12, color: "var(--muted)", margin: "4px 0" }} className="tabular">
                          Qty {t.quantity} · Entry ₹{t.entry_price} · LTP {ltp != null ? `₹${ltp.toFixed(2)}` : "—"} · SL ₹{t.stop_loss} · T1 ₹{t.target_price}
                        </div>
                        <div style={{ fontSize: 11, color: "var(--muted)", marginBottom: 8 }} className="tabular">
                          Agent: <strong>{t.agent_name || t.strategy_name}</strong> · Risk ₹{t.allocated_risk.toFixed(0)} · Reward ₹{rewardPot.toFixed(0)} · {formatTime(t.opened_at)}
                        </div>
                        <div className="row" style={{ gap: 6 }}>
                          {t.quantity > 1 && (
                            <button
                              className="btn btn-secondary btn-sm"
                              style={{ flex: 1 }}
                              onClick={(e) => {
                                e.stopPropagation();
                                partialCloseTrade(t.order_id, t.quantity);
                              }}
                            >
                              Partial Exit ({Math.floor(t.quantity / 2)})
                            </button>
                          )}
                          <button
                            className="btn btn-amber btn-sm"
                            style={{ flex: 1 }}
                            onClick={(e) => {
                              e.stopPropagation();
                              closeTrade(t.order_id);
                            }}
                          >
                            Close Position
                          </button>
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </div>

            <div className="card">
              <div className="card-title">
                <span>Closed Trade History ({closedTrades.length})</span>
                <span className="kpi-label">Tap for audit timeline</span>
              </div>
              {closedTrades.length === 0 ? (
                <div className="kpi-label">No closed trades yet.</div>
              ) : (
                <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                  {closedTrades.map((t) => (
                    <div key={t.order_id} className="kpi-box clickable" onClick={() => openTradeDetail(t.order_id)}>
                      <div className="row">
                        <strong>{t.symbol} ({t.status})</strong>
                        <span className={`tabular ${t.net_pnl >= 0 ? "text-green" : "text-red"}`} style={{ fontWeight: 700 }}>
                          ₹{t.net_pnl.toFixed(2)}
                        </span>
                      </div>
                      <div style={{ fontSize: 11, color: "var(--muted)" }} className="tabular">
                        Gross ₹{t.gross_pnl.toFixed(2)} · Charges ₹{t.charges.toFixed(2)} · {t.strategy_name}
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </>
        )}

        {tab === "brain" && (
          <>
            <section className="card" aria-label="Autonomous worker">
              <div className="card-title">
                <span>Autonomous worker</span>
                <span className="badge badge-CACHED">{worker?.status === "STALLED" ? "STALLED" : scan?.cycle?.status || worker?.status || "NOT STARTED"}</span>
              </div>
              <div className="row">
                <span>{scan?.specialist_agents_count ?? "—"} specialists</span>
                <span>{scan?.universe_size ?? "—"} symbols scanned</span>
                <span>{scan?.specialist_packets_evaluated ?? "—"} evaluations</span>
              </div>
              <p className="kpi-label">Last heartbeat: {formatTime(worker?.last_heartbeat) || "Unavailable"}</p>
              {scan?.cycle?.reason && <p>{scan.cycle.reason}</p>}
            </section>

            <ReplayPanel />
            <MultiAgentExplorer showRoster={true} />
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
              <div className="row" style={{ marginBottom: 8 }}>
                <div className="card-title" style={{ margin: 0 }}>Central Supervisor Runtime Status</div>
                <span className="badge badge-LIVE">{supervisorOverview?.capital_label || "SIMULATED_PAPER_PORTFOLIO"}</span>
              </div>
              <div style={{ display: "flex", flexDirection: "column", gap: 6, marginBottom: 10 }}>
                {(supervisorOverview?.agents || []).map((ag: any) => (
                  <div key={ag.agent_id} className="row kpi-box" style={{ fontSize: 12 }}>
                    <div>
                      <strong>{ag.agent_name}</strong>
                      <div style={{ color: "var(--muted)", fontSize: 11 }}>
                        Cycles: {ag.cycles_run} · Signals: {ag.signals_generated} · Open: {ag.open_trades} · Err: {ag.error_count}
                      </div>
                    </div>
                    <span className="badge badge-CACHED">{ag.status}</span>
                  </div>
                ))}
              </div>
              <div className="grid-2">
                <button className="btn btn-secondary" onClick={handleRunOptionsSafety}>
                  Verify Options Safety ({optionsSafety ? `${optionsSafety.passed_count}/${optionsSafety.total_checks}` : "6 Checks"})
                </button>
                <button className="btn btn-primary" onClick={handleSendDailyReport}>
                  Send Daily Telegram Report
                </button>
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
                      ["swing_enabled", "Swing Bucket (₹3,000/trade)"],
                      ["learning_enabled", "Self-Learning Engine"],
                    ] as const
                  ).map(([k, label]) => (
                    <div key={k} className="row kpi-box">
                      <span>{label}</span>
                      <button
                        className={`btn btn-sm ${autonomy[k] ? "btn-green" : "btn-secondary"}`}
                        onClick={() => toggleControl(k, !autonomy[k])}
                      >
                        {autonomy[k] ? "ON" : "OFF"}
                      </button>
                    </div>
                  ))}
                  <button
                    className="btn btn-danger"
                    onClick={() => toggleControl("emergency_pause", !autonomy.emergency_pause)}
                  >
                    {autonomy.emergency_pause ? "Resume From Emergency Pause" : "Emergency Pause All"}
                  </button>
                </div>
              )}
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
              <div className="card-title">
                <span>Telegram Trade Notifications</span>
                {telegramStatus && (
                  <span className={`badge ${telegramStatus.configured && telegramStatus.enabled ? "badge-LIVE" : "badge-CACHED"}`}>
                    {telegramStatus.configured ? (telegramStatus.enabled ? "CONFIGURED" : "DISABLED") : "UNCONFIGURED"}
                  </span>
                )}
              </div>
              <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                {telegramStatus && (
                  <div className="kpi-box" style={{ fontSize: 12 }}>
                    Enabled: <strong>{String(telegramStatus.enabled)}</strong> · Bot Token: <strong>{telegramStatus.bot_token_set ? "SET" : "MISSING"}</strong> · Chat ID: <strong>{telegramStatus.chat_id_set ? "SET" : "MISSING"}</strong> · Sent: <strong>{telegramStatus.sent_notifications_count ?? 0}</strong>
                  </div>
                )}
                <button
                  className="btn btn-primary"
                  onClick={async () => {
                    try {
                      const res = await apiFetch<{ ok: boolean; detail: string }>("/api/alerts/telegram/test", { method: "POST" });
                      notify(res.detail || (res.ok ? "Test Telegram alert sent" : "Telegram test failed"));
                      loadBrainAndControl();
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
              </div>
            </div>

            <div className="card">
              <div className="card-title">
                <span>Broker & System Persistence Diagnostics</span>
                <button className="btn btn-secondary btn-sm" onClick={loadBrainAndControl}>Verify</button>
              </div>
              {brokerHealth && (
                <>
                  <div className="grid-2" style={{ marginBottom: 8 }}>
                    <div className="kpi-box">
                      <div className="kpi-label">Kotak Neo (Primary)</div>
                      <div style={{ fontSize: 12 }}>
                        Configured: <strong>{String(brokerHealth.kotak_neo?.configured)}</strong> · Healthy: <strong>{String(brokerHealth.kotak_neo?.healthy)}</strong>
                      </div>
                      {brokerHealth.kotak_neo?.last_error && (
                        <div style={{ fontSize: 10, color: "var(--red)", marginTop: 2 }}>{brokerHealth.kotak_neo.last_error}</div>
                      )}
                    </div>
                    <div className="kpi-box">
                      <div className="kpi-label">Upstox (Fallback)</div>
                      <div style={{ fontSize: 12 }}>
                        Configured: <strong>{String(brokerHealth.upstox?.configured)}</strong> · Healthy: <strong>{String(brokerHealth.upstox?.healthy)}</strong>
                      </div>
                      {brokerHealth.upstox?.last_error && (
                        <div style={{ fontSize: 10, color: "var(--red)", marginTop: 2 }}>{brokerHealth.upstox.last_error}</div>
                      )}
                    </div>
                  </div>
                  {brokerHealth.shared_session_diagnostics && (
                    <div
                      className="kpi-box"
                      style={{
                        fontSize: 11,
                        marginBottom: 8,
                        borderColor: brokerHealth.shared_session_diagnostics.ready ? "var(--border)" : "var(--red)",
                      }}
                    >
                      <div className="row" style={{ marginBottom: 4 }}>
                        <strong>Shared API ↔ Worker Session Secret</strong>
                        <span className={`badge ${brokerHealth.shared_session_diagnostics.ready ? "badge-LIVE" : "badge-SAMPLE"}`}>
                          {brokerHealth.shared_session_diagnostics.ready ? "READY" : "MISCONFIGURED"}
                        </span>
                      </div>
                      <div>
                        Explicit Secret: <strong>{String(brokerHealth.shared_session_diagnostics.configured)}</strong> ·
                        Prod Mode: <strong>{String(brokerHealth.shared_session_diagnostics.production)}</strong> ·
                        Derived from API Key: <strong>{String(brokerHealth.shared_session_diagnostics.derived_from_api_key)}</strong>
                      </div>
                      {brokerHealth.shared_session_diagnostics.error && (
                        <div style={{ color: "var(--red)", marginTop: 2 }}>
                          Error: {brokerHealth.shared_session_diagnostics.error}
                        </div>
                      )}
                      {brokerHealth.shared_session_diagnostics.providers && (
                        <div style={{ marginTop: 4, display: "flex", gap: 10, flexWrap: "wrap" }}>
                          {Object.entries(brokerHealth.shared_session_diagnostics.providers as Record<string, any>).map(([prov, st]) => (
                            <span key={prov}>
                              <strong>{prov.toUpperCase()}:</strong> {st?.status || "UNKNOWN"}
                              {st?.error ? <span style={{ color: "var(--red)" }}> ({st.error})</span> : null}
                            </span>
                          ))}
                        </div>
                      )}
                    </div>
                  )}
                  {(brokerHealth.kotak_neo?.quotes || brokerHealth.upstox?.quotes) && (
                    <div className="table-wrap" style={{ marginBottom: 8 }}>
                      <table>
                        <thead>
                          <tr>
                            <th>Symbol</th>
                            <th>Source</th>
                            <th>LTP</th>
                            <th>Status</th>
                            <th>Exch TS</th>
                            <th>Recv TS</th>
                          </tr>
                        </thead>
                        <tbody>
                          {(brokerHealth.diagnostic_symbols || Object.keys(brokerHealth.kotak_neo?.quotes || {})).map((sym: string) => {
                            const kq = brokerHealth.kotak_neo?.quotes?.[sym];
                            const uq = brokerHealth.upstox?.quotes?.[sym];
                            const q = (kq && (kq.status === "LIVE" || kq.status === "DELAYED")) ? kq : (uq && (uq.status === "LIVE" || uq.status === "DELAYED")) ? uq : (kq || uq);
                            return (
                              <tr key={sym} style={{ fontSize: 11 }}>
                                <td><strong>{sym}</strong></td>
                                <td>{q?.source || "—"}</td>
                                <td className="tabular">{q?.ltp > 0 ? `₹${Number(q.ltp).toFixed(2)}` : "—"}</td>
                                <td><span className={`badge badge-${q?.status || "UNAVAILABLE"}`}>{q?.status || "UNAVAILABLE"}</span></td>
                                <td className="tabular">{formatTime(q?.exchange_timestamp) || "—"}</td>
                                <td className="tabular">{formatTime(q?.received_timestamp) || "—"}</td>
                              </tr>
                            );
                          })}
                        </tbody>
                      </table>
                    </div>
                  )}
                  {brokerHealth.dhanhq && (
                    <div className="kpi-box" style={{ fontSize: 11, marginBottom: 8, color: "var(--muted)" }}>
                      <strong>DhanHQ (Optional 3rd Provider):</strong> {brokerHealth.dhanhq.status} — {brokerHealth.dhanhq.reason}
                    </div>
                  )}
                </>
              )}
              {systemHealth && (
                <>
                  <div className="kpi-box" style={{ fontSize: 12, marginBottom: 8 }}>
                    DB Backend: <strong>{systemHealth.database?.backend}</strong> (RW OK: {String(systemHealth.database?.ok)}) ·
                    PAPER_ONLY: <strong>{String(systemHealth.paper_only)}</strong> · TZ: <strong>{systemHealth.timezone}</strong>
                  </div>
                  {systemHealth.worker_broker_probe && (
                    <div className="kpi-box" style={{ fontSize: 11, marginBottom: 8 }}>
                      <div className="row" style={{ marginBottom: 2 }}>
                        <strong>Independent Worker Quote Probe ({systemHealth.worker_broker_probe.label})</strong>
                        <span className={`badge ${(systemHealth.worker_broker_probe.live_or_delayed_count || 0) > 0 ? "badge-LIVE" : "badge-CACHED"}`}>
                          {systemHealth.worker_broker_probe.live_or_delayed_count}/{systemHealth.worker_broker_probe.total_probed} LIVE/DELAYED
                        </span>
                      </div>
                      <div>
                        Provider: <strong>{systemHealth.worker_broker_probe.active_provider}</strong> ·
                        Kotak Healthy: <strong>{String(systemHealth.worker_broker_probe.kotak_healthy)}</strong> ·
                        Upstox Healthy: <strong>{String(systemHealth.worker_broker_probe.upstox_healthy)}</strong> ·
                        Checked: <strong>{formatTime(systemHealth.worker_broker_probe.checked_at) || "—"}</strong>
                      </div>
                    </div>
                  )}
                  {systemHealth.risk_limits && (
                    <div className="kpi-box tabular" style={{ fontSize: 11, color: "var(--muted)" }}>
                      Risk Policy: Daily Intraday/Options Cap <strong>₹{systemHealth.risk_limits.combined_daily_intraday_options_limit}</strong> (Warn ₹{systemHealth.risk_limits.daily_warning_threshold}) · Swing Cap <strong>₹{systemHealth.risk_limits.swing_risk_limit}</strong> · Cutoff <strong>{systemHealth.risk_limits.intraday_entry_cutoff} IST</strong> · Square-off <strong>{systemHealth.risk_limits.intraday_force_squareoff} IST</strong>
                    </div>
                  )}
                </>
              )}
            </div>

            <div className="card">
              <div className="card-title">
                <span>Connection Diagnostics & API Configuration</span>
                <span className={`badge ${health ? "badge-LIVE" : "badge-SAMPLE"}`}>
                  {health ? `CONNECTED${apiLatencyMs != null ? ` · ${apiLatencyMs}ms` : ""}` : "DISCONNECTED"}
                </span>
              </div>
              <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                <input className="input" value={cfgUrl} onChange={(e) => setCfgUrl(e.target.value)} placeholder="HTTPS Backend URL (e.g. https://stockyari-backend.onrender.com)" />
                <input className="input" type="password" value={cfgKey} onChange={(e) => setCfgKey(e.target.value)} placeholder="X-Stockyari-API-Key (stored in Android Keystore)" />
                <div className="grid-2">
                  <button
                    className="btn btn-secondary"
                    onClick={async () => {
                      try {
                        await saveApiConfig(cfgUrl, cfgKey);
                        notify("API settings saved securely on this device");
                        refreshAll();
                        loadBrainAndControl();
                      } catch (error) {
                        const msg = error instanceof Error ? error.message : "Invalid API settings";
                        setLatestError(msg);
                        notify(msg);
                      }
                    }}
                  >
                    Save API Config
                  </button>
                  <button
                    className="btn btn-primary"
                    onClick={async () => {
                      const t0 = performance.now();
                      try {
                        await saveApiConfig(cfgUrl, cfgKey);
                        const result = await apiFetch<HealthStatus>("/api/health");
                        setApiLatencyMs(Math.round(performance.now() - t0));
                        setHealth(result);
                        setLatestError(result.latest_error || "");
                        notify(`Backend connected · ${result.version} · ${result.execution_mode}`);
                        refreshAll();
                        loadBrainAndControl();
                      } catch (error) {
                        const msg = error instanceof Error ? error.message : String(error);
                        setLatestError(msg);
                        notify(`Backend connection failed: ${msg}`);
                      }
                    }}
                  >
                    Test & Reconnect
                  </button>
                </div>
                <div className="grid-2" style={{ fontSize: 12 }}>
                  <div className="kpi-box">
                    <div className="kpi-label">API & Database</div>
                    <div>API: <strong>{health ? "OK" : "UNREACHABLE"}</strong> · DB: <strong>{health?.db_healthy ? "CONNECTED" : "OFFLINE"}</strong></div>
                  </div>
                  <div className="kpi-box">
                    <div className="kpi-label">Market-Data Provider</div>
                    <div>{health?.data_provider || "NONE"} · <strong>{health?.data_mode || "UNAVAILABLE"}</strong></div>
                  </div>
                  <div className="kpi-box">
                    <div className="kpi-label">Worker Heartbeat & WS</div>
                    <div>Worker: <strong>{health?.worker_heartbeat?.status || "NOT_STARTED"}</strong> · WS: <strong>{wsConnected ? "CONNECTED" : "DISCONNECTED"}</strong></div>
                  </div>
                  <div className="kpi-box">
                    <div className="kpi-label">10-Agent Health</div>
                    <div>Online: <strong>{health?.agent_health ? `${health.agent_health.online_agents}/${health.agent_health.total_agents}` : "0/10"}</strong> · {health?.agent_health?.current_regime || "UNKNOWN"}</div>
                  </div>
                </div>
                <div className="kpi-box" style={{ fontSize: 11 }}>
                  <div>Last Market Update: <strong>{formatTime(lastMarketUpdate || health?.last_market_data_update) || "Never"}</strong></div>
                  <div>Worker Beat: <strong>{formatTime(health?.worker_heartbeat?.last_heartbeat) || "None"}</strong></div>
                  <div style={{ color: latestError ? "var(--red)" : "var(--muted)" }}>
                    Latest Error: <strong>{latestError || "None"}</strong>
                  </div>
                </div>
                <div style={{ fontSize: 11, color: "var(--muted)" }}>
                  On Android APK, enter your deployed HTTPS backend URL above. API key is encrypted with Android Keystore.
                </div>
              </div>
            </div>
          </>
        )}
      </main>

      <TradeDetailModal
        detail={selectedTradeDetail}
        loading={loadingTradeDetail}
        onClose={() => {
          tradeDetailReqRef.current += 1;
          setSelectedTradeDetail(null);
          setLoadingTradeDetail(false);
        }}
      />

      <nav className="bottom-nav">
        {NAV_ITEMS.map(({ id, label, Icon }) => (
          <button
            key={id}
            className={`nav-btn ${tab === id ? "active" : ""}`}
            onClick={() => {
              setTab(id);
              if (id === "intel") loadIntelligence();
              if (id === "brain" || id === "control") loadBrainAndControl();
            }}
          >
            <Icon size={18} /> {label}
          </button>
        ))}
      </nav>
    </>
  );
}
