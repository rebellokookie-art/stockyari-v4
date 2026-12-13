export type DataLabel = "LIVE" | "DELAYED" | "CACHED" | "DEMO_SAMPLE" | "UNAVAILABLE";

export interface HealthStatus {
  status: string;
  version: string;
  execution_mode: string;
  paper_only: boolean;
  db_healthy: boolean;
  data_provider: string;
  data_mode: DataLabel;
  last_successful_update_at?: string | null;
  instrument_universe?: InstrumentStats | null;
  combined_daily_risk_limit: number;
  daily_warning_threshold: number;
  swing_per_trade_risk_limit: number;
  worker_heartbeat?: {
    worker_name: string;
    status: string;
    last_heartbeat: string;
  } | null;
}

export interface InstrumentItem {
  instrument_uid: string;
  exchange: string;
  exchange_segment: string;
  instrument_type: string;
  trading_symbol: string;
  underlying_symbol: string;
  company_name: string;
  isin?: string | null;
  sector?: string | null;
  has_fno: boolean;
  lot_size: number;
  is_active: boolean;
  is_newly_listed?: boolean;
}

export interface InstrumentStats {
  total_active: number;
  delisted_inactive: number;
  newly_listed: number;
  fno_enabled_underlyings: number;
  by_exchange_type: Record<string, Record<string, number>>;
  last_sync?: {
    provider: string;
    exchange_segment: string;
    status: string;
    synced_at: string;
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
  last_updated_at?: string;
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
  exchange?: string;
  instrument_type?: string;
  sector?: string | null;
  has_fno?: boolean;
  ltp: number;
  data_status: DataLabel;
  bias: "BULLISH" | "BEARISH";
  ema_9: number;
  ema_21: number;
  rsi_14: number;
  signals?: string[];
  suggested_strategy: string;
  stop_loss: number;
  target_price: number;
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
