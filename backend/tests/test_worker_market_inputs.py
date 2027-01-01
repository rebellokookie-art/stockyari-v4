from datetime import datetime, timedelta
from unittest.mock import Mock
from zoneinfo import ZoneInfo

from app.autonomy.orchestrator import AutonomousOrchestrator
from app.autonomy.specialist_agents import (AgentInput, MacroIntelligenceAgent, OptionsIntelligenceAgent,
                                             OrderFlowAgent, SignalDirection)
from app.data.failover_manager import MarketDataFailoverManager
from app.data.kotak_neo_provider import KotakNeoMarketDataProvider
from app.data.upstox_provider import UpstoxMarketDataProvider
from app.models.schemas import DataStatus, MarketDataRecord, MarketRegime
from app.portfolio.ledger_store import PersistentLedgerStore
from app.worker import build_scanner_candidates, run_single_worker_tick

NOW = datetime(2026, 12, 11, 10, 30, tzinfo=ZoneInfo('Asia/Kolkata'))


def test_kotak_failure_is_not_a_connected_feed():
    client = Mock()
    client.totp_login.return_value = {'error': 'rejected'}
    provider = KotakNeoMarketDataProvider('test', client_factory=lambda **kw: client)
    assert not provider.login_totp('000000', 'mobile', 'client', 'test')['ok']
    client.totp_validate.assert_not_called()
    assert not provider.is_healthy()


def test_upstox_nested_chain_depth_and_interval():
    http = Mock()
    provider = UpstoxMarketDataProvider('test', http_client=http)
    response = http.get.return_value
    response.json.return_value = {'data': [{'strike_price': 100, 'underlying_spot_price': 101,
        'call_options': {'market_data': {'ltp': 3, 'oi': 200}},
        'put_options': {'market_data': {'ltp': 1, 'oi': 100}}}]}
    row = provider.get_option_chain('NIFTY', '2026-12-15')[0]
    assert (row['strike'], row['ce_oi'], row['pe_ltp'], row['spot']) == (100, 200, 1, 101)
    response.json.return_value = {'data': {'candles': [['2026-12-11', 101, 103, 99, 102, 1000]]}}
    result = MarketDataFailoverManager(upstox=provider).get_historical_candles('NIFTY', '15m', 10)
    assert '/minutes/15/' in http.get.call_args.args[0]
    assert result['interval'] == '15m' and result['candles'][0]['close'] == 102
    q = provider._parse_quote_obj('ABC', {'last_price': 101, 'ohlc': {'close': 100}, 'depth': {
        'buy': [{'price': 100, 'quantity': 20}], 'sell': [{'price': 102, 'quantity': 10}]}}, NOW)
    assert q.ask_qty == 10 and q.bid_qty == 20 and round(q.change_pct) == 1


def test_stale_primary_falls_back_to_fresh_quote():
    k, u = Mock(), Mock()
    live_now = datetime.now(ZoneInfo('Asia/Kolkata'))
    k.get_quote.return_value = MarketDataRecord('ABC', 20, 'K', live_now - timedelta(minutes=1), live_now, DataStatus.DELAYED)
    u.get_quote.return_value = MarketDataRecord('ABC', 21, 'U', live_now, live_now, DataStatus.LIVE)
    assert MarketDataFailoverManager(k, u).get_quote('ABC').source == 'U'


def test_worker_strategy_uses_observed_levels_and_rejects_wrong_interval():
    market = Mock(instrument_master=None)
    bars = [dict(close=100+i, high=101+i, low=99+i, open=100+i, volume=1000) for i in range(60)]
    bars[-1]['volume'] = 3000
    hist = dict(data_status='LIVE', candles=bars, interval='15m')
    market.get_historical_candles.return_value = hist
    quotes = {'ABC': MarketDataRecord('ABC', 160, 'TEST', NOW, NOW, DataStatus.LIVE)}
    setups = build_scanner_candidates(quotes, market, NOW, MarketRegime.STRONG_BULLISH)
    assert setups[0]['indicators']['resistance'] == 159
    assert setups[0]['max_risk_inr'] <= 1500
    hist['interval'] = '30m'
    assert not build_scanner_candidates(quotes, market, NOW, MarketRegime.STRONG_BULLISH)


def test_scan_cursor_advances_across_worker_restarts():
    ledger = PersistentLedgerStore()
    market = Mock(instrument_master=None, active_data_status='UNAVAILABLE', active_provider='NONE')
    market.get_quotes_batch.return_value = {}
    market.get_historical_candles.return_value = {'data_status': 'UNAVAILABLE'}
    market.get_active_universe.side_effect = [[f'S{i}' for i in range(60)], ['S60']]
    for _ in range(2):
        run_single_worker_tick(AutonomousOrchestrator(ledger), market, NOW)
    assert market.get_active_universe.call_args.kwargs['offset'] == 60
    assert ledger.load_state('scan_cursor')['offset'] == 0


def test_specialists_do_not_create_evidence_from_absent_or_cached_inputs():
    inp = AgentInput('ABC', macro={'india_vix': 16}, quote={'bid_qty': 50},
                     option_chain={'data_status': 'CACHED', 'chain': [{'ce_oi': 20, 'pe_oi': 100}]})
    assert OptionsIntelligenceAgent().analyze(inp).direction == SignalDirection.UNAVAILABLE
    assert OrderFlowAgent().analyze(inp).direction == SignalDirection.UNAVAILABLE
    assert MacroIntelligenceAgent().analyze(inp).metrics['advance_decline_ratio'] is None
