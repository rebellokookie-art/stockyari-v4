export type DataLabel = "LIVE" | "DELAYED" | "CACHED" | "DEMO_SAMPLE" | "UNAVAILABLE";
export type ThemeMode = "dark" | "light";

export interface HealthStatus {
  status: string;
  version: string;
  execution_mode: string;
  paper_only: boolean;
  db_healthy: boolean;
  data_provider: string;
  data_mode: DataLabel;
  combined_daily_risk_limit: number;
  daily_warning_threshold: number;
  swing_per_trade_risk_limit: number;
  worker_heartbeat?: {
    worker_name: string;
    status: string;
    last_heartbeat: string;
    last_cycle_summary?: {
      universe_size?: number;
      specialist_agents_count?: number;
      specialist_packets_evaluated?: number;
      last_market_data_update?: string;
      cycle?: {status?: string; reason?: string};
    };
  } | null;
  last_market_data_update?: string | null;
  agent_health?: {
    total_agents: number;
    online_agents: number;
    degraded_agents: number;
    current_regime: string;
  } | null;
  latest_error?: string | null;
}

export interface QuoteItem {
  symbol: string;
  ltp: number;
  source: string;
  status: DataLabel;
  bid?: number | null;
  ask?: number | null;
  volume?: number;
  change_pct?: number | null;
  high_52w?: number | null;
  low_52w?: number | null;
  exchange_timestamp: string;
  delay_seconds?: number;
}

export interface Candle {
  ts: string;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
}

export interface ScannerSetup {
  symbol: string;
  ltp: number;
  data_status: DataLabel;
  bias: "BULLISH" | "BEARISH";
  ema_9: number;
  ema_21: number;
  rsi_14: number;
  suggested_strategy: string;
  stop_loss: number;
  target_price: number;
  order_flow?: {
    bid_ask_imbalance_ratio?: number | null;
    vwap_deviation_pct?: number;
    cumulative_delta?: number;
    pressure?: string;
  };
  volume_analysis?: {
    rvol?: number;
    confirmation?: string;
  };
}

export interface OptionChainRow {
  strike: number;
  expiry?: string;
  ce_oi: number;
  pe_oi: number;
  ce_oi_change?: number;
  pe_oi_change?: number;
  ce_vol: number;
  pe_vol: number;
  ce_ltp: number;
  pe_ltp: number;
  ce_iv: number;
  pe_iv: number;
  ce_gamma?: number;
  pe_gamma?: number;
  is_atm?: boolean;
}

export interface TradeRecord {
  order_id: string;
  proposal_id: string;
  symbol: string;
  asset_type: string;
  side: string;
  strategy_name: string;
  agent_name?: string;
  quantity: number;
  entry_price: number;
  stop_loss: number;
  original_stop_loss: number;
  target_price: number;
  target_2?: number | null;
  exit_price?: number | null;
  allocated_risk: number;
  gross_pnl: number;
  charges: number;
  net_pnl: number;
  status: string;
  opened_at: string;
  closed_at?: string | null;
  reasoning: string;
  data_status?: string;
  data_provider?: string;
}

export interface TradeTimelineStage {
  stage: string;
  status: "COMPLETED" | "ACTIVE" | "PENDING";
  timestamp?: string | null;
  detail: string;
}

export interface TradeDetail {
  order_id: string;
  proposal_id: string;
  symbol: string;
  asset_type: string;
  side: string;
  strategy_name: string;
  status: string;
  entry_price: number;
  opened_at: string;
  current_price: number;
  stop_loss: number;
  original_stop_loss: number;
  target_1: number;
  target_2?: number | null;
  risk_reward_ratio: number;
  position_size: number;
  allocated_risk: number;
  unrealized_pnl: number;
  realized_pnl: number;
  gross_pnl: number;
  charges: number;
  data_status: string;
  data_provider: string;
  market_conditions: Record<string, any>;
  technical_indicators: Record<string, any>;
  volume_and_order_flow: {
    volume: string;
    order_flow: string;
  };
  fii_dii_context: string;
  why_entered: string;
  why_selected?: string;
  why_sl_and_targets: string;
  risk_reward_and_check?: {
    risk_reward_ratio: number;
    allocated_risk: number;
    within_2400_warning: boolean;
    within_3000_cap: boolean;
    summary: string;
  };
  technical_evidence?: Record<string, any>;
  volume_order_flow_evidence?: {
    rvol?: number | null;
    bid_ask_imbalance_ratio?: number | null;
    vwap_deviation_pct?: number | null;
    cumulative_delta?: number | null;
    pressure?: string | null;
    volume_summary?: string;
    order_flow_summary?: string;
  };
  confidence_score?: number;
  final_pnl?: number | null;
  invalidation_conditions: string[];
  timeline: TradeTimelineStage[];
}

export interface PortfolioSummary {
  unpriced_symbols?: string[];
  execution_mode: string;
  virtual_capital: number;
  current_equity: number;
  realized_gross_pnl: number;
  total_charges: number;
  realized_net_pnl: number;
  unrealized_pnl: number;
  open_count: number;
  closed_count: number;
  win_rate: number;
  profit_factor: number;
  daily_risk_budget: number;
  daily_risk_used: number;
  daily_risk_remaining: number;
  daily_warning_triggered: boolean;
  daily_loss_locked: boolean;
  swing_open_risk: number;
  swing_max_per_trade: number;
}

export interface PortfolioAnalytics extends PortfolioSummary {
  total_pnl: number;
  todays_pnl: number;
  weekly_pnl: number;
  monthly_pnl: number;
  avg_winning_trade: number;
  avg_losing_trade: number;
  max_drawdown: number;
  max_drawdown_pct: number;
  strategy_performance: Array<{
    strategy: string;
    trades: number;
    wins: number;
    win_rate: number;
    net_pnl: number;
    avg_pnl: number;
  }>;
  segment_performance: Array<{
    segment: string;
    trades: number;
    wins: number;
    win_rate: number;
    net_pnl: number;
  }>;
  agent_performance?: Array<{
    agent: string;
    trades: number;
    wins: number;
    win_rate: number;
    net_pnl: number;
  }>;
  instrument_performance?: Array<{
    symbol: string;
    trades: number;
    wins: number;
    win_rate: number;
    net_pnl: number;
  }>;
  equity_curve: Array<{
    ts: string;
    equity: number;
    pnl: number;
  }>;
}

export interface IntelligenceOverview {
  timestamp: string;
  regime: {
    label: string;
    confidence: number;
    nifty_change_pct: number;
    summary: string;
    evidence: string[];
  };
  fii_dii: {
    status: string;
    fii_net_cr: number | null;
    dii_net_cr: number | null;
    combined_net_cr: number | null;
    trade_date?: string;
    bias: string;
    confidence: number;
    source: string;
    timestamp: string;
    evidence: string[];
    summary: string;
  };
  india_vix: {
    status: string;
    vix: number | null;
    regime: string;
    is_live?: boolean;
    confidence: number;
    source: string;
    timestamp: string;
    evidence: string[];
    impact: string;
  };
  breadth_and_sectors: {
    status: string;
    advances: number;
    declines: number;
    unchanged: number;
    evaluated: number;
    ad_ratio: number;
    pct_above_ema20?: number;
    pct_above_ema21: number;
    pct_above_ema50?: number;
    market_regime?: string;
    sector_indices?: Array<{
      sector: string;
      ltp: number;
      change_pct: number;
      status: string;
    }>;
    sectors: Array<{
      sector: string;
      avg_change_pct: number;
      constituents: number;
      strength: string;
    }>;
    confidence: number;
    source: string;
    timestamp: string;
    evidence: string[];
  };
  options_intelligence?: any;
  symbol_microstructure: Array<{
    symbol: string;
    status: string;
    source: string;
    timestamp: string;
    confidence: number;
    ltp: number;
    price_change_pct: number;
    indicators: Record<string, number>;
    order_flow: {
      depth_available: boolean;
      bid?: number | null;
      ask?: number | null;
      spread_pct?: number | null;
      candle_clv: number;
      pressure: string;
    };
    volume_analysis: {
      current_volume: number;
      avg_20_volume: number;
      rvol: number;
      z_score: number;
      unusual_activity: boolean;
      confirmation: string;
    };
    breakout: {
      state: string;
      confirmed: boolean;
    };
    catalysts: {
      status: string;
      catalyst_risk: string;
      items: any[];
      note?: string;
    };
    evidence: string[];
  }>;
}

export interface AutonomyStatus {
  master_autonomous_mode: boolean;
  intraday_enabled: boolean;
  options_enabled: boolean;
  swing_enabled: boolean;
  learning_enabled: boolean;
  emergency_pause: boolean;
  current_agent_state: string;
  daily_risk_consumed: number;
  remaining_daily_allocation: number;
  open_swing_risk: number;
  daily_loss_locked: boolean;
  daily_warning_triggered: boolean;
  active_positions_count: number;
}


export interface FiiDiiHistoryRecord {
  date: string;
  fii_cash_net: number;
  fii_fno_net: number;
  dii_cash_net: number;
  total_net: number;
  raw_source: string;
  fetched_at: string;
}

export interface FiiDiiHistoryResponse {
  status: string;
  days_requested: number;
  count: number;
  latest: FiiDiiHistoryRecord | null;
  summary_7d: { fii_cash_net: number; dii_cash_net: number; total_net: number };
  summary_30d: { fii_cash_net: number; dii_cash_net: number; total_net: number };
  history: FiiDiiHistoryRecord[];
}

export interface MarketNewsItem {
  announcement_id: string;
  symbol: string;
  category: string;
  headline: string;
  summary: string;
  impact_level: string;
  source: string;
  published_at: string;
  fetched_at: string;
  url: string;
}
