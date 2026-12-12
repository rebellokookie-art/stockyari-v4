export type DataLabel = "LIVE" | "DELAYED" | "CACHED" | "DEMO_SAMPLE" | "UNAVAILABLE";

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
  } | null;
}

export interface QuoteItem {
  symbol: string;
  ltp: number;
  source: string;
  status: DataLabel;
  bid?: number;
  ask?: number;
  volume?: number;
  exchange_timestamp: string;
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
  agent_name?: string;
  timeframe?: string;
  quality_score?: number;
  risk_reward?: number;
  signal_tags?: string[];
  reasoning?: string;
}

export interface OptionChainRow {
  strike: number;
  ce_oi: number;
  pe_oi: number;
  ce_vol: number;
  pe_vol: number;
  ce_ltp: number;
  pe_ltp: number;
  ce_iv: number;
  pe_iv: number;
  is_atm?: boolean;
}

export interface TradeRecord {
  order_id: string;
  proposal_id: string;
  symbol: string;
  asset_type: string;
  side: string;
  strategy_name: string;
  quantity: number;
  entry_price: number;
  stop_loss: number;
  original_stop_loss: number;
  target_price: number;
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
}

export interface PortfolioSummary {
  execution_mode: string;
  virtual_capital: number;
  capital_source?: string;
  is_simulated_capital?: boolean;
  available_capital?: number;
  capital_used?: number;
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

export interface AutonomyStatus {
  master_autonomous_mode: boolean;
  intraday_enabled: boolean;
  options_enabled: boolean;
  options_execution_verified?: boolean;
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

export interface AgentHealth {
  agent_name: string;
  status: string;
  last_run_at?: string | null;
  last_error?: string | null;
  error_count: number;
  stale_data_count: number;
  missed_cycles: number;
  recovered_count: number;
  signals_generated: number;
  trades_opened: number;
  open_trades: number;
  closed_trades: number;
  realised_pnl: number;
  unrealised_pnl: number;
}

export interface SupervisedTrade {
  order_id: string;
  agent_name: string;
  strategy_name: string;
  timeframe: string;
  symbol: string;
  direction: string;
  asset_type: string;
  entry_price: number;
  current_price: number;
  stop_loss: number;
  target_price: number;
  quantity: number;
  capital_used: number;
  risk_amount: number;
  status: string;
  unrealised_pnl: number;
  realised_pnl: number;
  target_progress_pct: number;
  sl_distance_pct: number;
  reasoning: string;
  exit_reasoning: string;
}

export interface SupervisorSnapshot {
  agents: Record<string, AgentHealth>;
  open_trades: SupervisedTrade[];
  closed_trades_count: number;
  total_capital_used: number;
  total_unrealised_pnl: number;
  total_realised_pnl: number;
}
