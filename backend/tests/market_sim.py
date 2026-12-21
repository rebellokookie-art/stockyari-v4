"""A simulated Kotak Neo market for end-to-end tests: real app code on top of a fake SDK client.

Responses follow the official SDK documentation. Every network call advances the simulated clock, because
the bugs these tests guard against only appear when quotes arrive after a cycle has started.
"""
import sys
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from app.autonomy.orchestrator import AutonomousOrchestrator
from app.data.failover_manager import MarketDataFailoverManager
from app.data.instrument_master import InstrumentMasterService
from app.data.kotak_neo_provider import KotakNeoMarketDataProvider
from app.data.rate_limiter import TokenBucketRateLimiter
from app.data.upstox_provider import UpstoxMarketDataProvider
from app.portfolio.ledger_store import PersistentLedgerStore

IST = ZoneInfo("Asia/Kolkata")
SESSION = datetime(2026, 12, 22, 10, 30, tzinfo=IST)  # a trading Tuesday
INDICES = {"Nifty 50": ("NIFTY", 24600.0), "Nifty Bank": ("BANKNIFTY", 52100.0), "India VIX": ("INDIAVIX", 14.0)}


class SimulatedMarket:
    """Fake NeoAPI client plus the clock it moves."""

    def __init__(self, symbols, now=SESSION, latency=0.3):
        self.now = now
        self.latency = latency
        self.tokens = {str(5000 + i): sym for i, sym in enumerate(symbols)}
        self.prices = {sym: 200.0 + 3 * i for i, sym in enumerate(symbols)}
        self.prices.update(dict(INDICES.values()))
        self.change = {"NIFTY": 1.1}
        self.last_trade_age = {}  # seconds since the last trade, per symbol
        self.history_calls = []
        self.chain_calls = []
        self.quote_calls = 0

    def _tick(self):
        self.now += timedelta(seconds=self.latency)

    def _symbol(self, token):
        return INDICES[token][0] if token in INDICES else self.tokens[token]

    def quotes(self, instrument_tokens, quote_type="all"):
        self._tick()
        self.quote_calls += 1
        rows = []
        for item in instrument_tokens:
            sym = self._symbol(item["instrument_token"])
            px = self.prices[sym]
            traded_at = self.now.timestamp() - self.last_trade_age.get(sym, 0)
            rows.append({
                "exchange_token": item["instrument_token"], "exchange": item["exchange_segment"],
                "lstup_time": str(int(traded_at)), "ltp": f"{px:.4f}", "last_volume": "900000",
                "per_change": str(self.change.get(sym, 1.4)), "total_buy": "90000", "total_sell": "20000",
                "depth": {"buy": [{"price": f"{px - 0.05:.4f}", "quantity": "5000", "orders": "9"}],
                          "sell": [{"price": f"{px + 0.05:.4f}", "quantity": "1500", "orders": "4"}]},
            })
        return rows

    def historical_data(self, neosymbol, interval, from_date, to_date):
        """An uptrend with pullbacks and a volume spike that ends at the current price."""
        self._tick()
        sym = self._symbol(neosymbol.split("|", 1)[1])
        self.history_calls.append(sym)
        end, step, closes = self.prices[sym], self.prices[sym] * 0.0016, [1.0]
        for i in range(59):
            closes.append(closes[-1] + (1.35 if i % 4 else -0.35))
        candles = []
        for i, rel in enumerate(closes):
            close = end - (closes[-1] - rel) * step
            opened = close - step * 0.9
            candles.append([(self.now - timedelta(minutes=15 * (60 - i))).isoformat(), round(opened, 2),
                            round(close + step * 0.4, 2), round(opened - step * 0.4, 2), round(close, 2),
                            160000 if i == 59 else 40000, None])
        return {"status": "success", "data": {"candles": candles}}

    def expiries(self, exchange, underlying, instrument_type=None):
        return {"expiries": [(self.now + timedelta(days=7)).date().isoformat()]}

    def option_chain(self, exchange, underlying, expiry=None, instrument_type=None, count=None):
        self._tick()
        self.chain_calls.append((exchange, underlying))
        return {"error": "no chain in this simulation"}

    def pin_clock(self, monkeypatch):
        """Make every app module read the simulated time."""
        market = self

        class SimulatedDatetime(datetime):
            @classmethod
            def now(cls, tz=None):
                return market.now.astimezone(tz)

        for name, module in list(sys.modules.items()):
            if name.startswith("app.") and getattr(module, "datetime", None) is datetime:
                monkeypatch.setattr(module, "datetime", SimulatedDatetime)


def listing(symbol, token, segment="nse_cm", kind="EQUITY", **extra):
    return {"exchange": "BSE" if segment.startswith("bse") else "NSE", "exchange_segment": segment,
            "instrument_type": kind, "series": "EQ", "trading_symbol": symbol, "company_name": f"{symbol} Ltd",
            "kotak_token": token, "exchange_token": token, "lot_size": 1, "tick_size": 0.05, **extra}


def build_stack(market, db=":memory:"):
    """The worker's real object graph on top of the simulated broker."""
    ledger = PersistentLedgerStore(db)
    unlimited = TokenBucketRateLimiter(rate_per_sec=1e6, burst=10**6)  # it paces on real time, not simulated time
    kotak = KotakNeoMarketDataProvider(
        consumer_key="ck", client_factory=lambda **kw: market, rate_limiter=unlimited, history_limiter=unlimited
    )
    master = InstrumentMasterService(ledger.SessionLocal)
    master.ingest_segment_records([listing(sym, tok) for tok, sym in market.tokens.items()], "nse_cm", "KOTAK_NEO_API")
    failover = MarketDataFailoverManager(
        kotak=kotak, upstox=UpstoxMarketDataProvider(access_token=""), instrument_master=master
    )
    orchestrator = AutonomousOrchestrator(ledger)
    orchestrator.recover_and_reconcile_on_restart()
    return orchestrator, failover
