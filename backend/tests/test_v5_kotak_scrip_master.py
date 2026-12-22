"""Kotak scrip-master parsing against the row shapes documented by the official Kotak Neo SDK.

Sources: Kotak-Neo/kotak-neo-python docs/functions/market_data/{search_scrip,scrip_master}.md and tests/unit/test_scrip_search.py.
"""
import csv
import io
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from app.data.instrument_master import NSE_1980_EPOCH_OFFSET, InstrumentMasterService
from app.portfolio.ledger_store import PersistentLedgerStore

IST = ZoneInfo("Asia/Kolkata")
EXPIRY = (datetime.now(IST) + timedelta(days=10)).replace(hour=15, minute=30, second=0, microsecond=0)
EPOCH = int(EXPIRY.timestamp())

CASH_HEADER = "pSymbol,pGroup,pExchSeg,pInstType,pSymbolName,pTrdSymbol,pOptionType,pISIN,pDesc,dTickSize,lLotSize,lExpiryDate,dStrikePrice;,pExpiryDate\n"
NSE_CM = CASH_HEADER + (
    # Other series come first on purpose: they must never supply the regular market's token.
    "12900,BL,nse_cm,,YESBANK,YESBANK-BL,,INE528G01035,YES BANK LIMITED,1,1,-1,-1,\n"
    "11915,EQ,nse_cm,,YESBANK,YESBANK-EQ,,INE528G01035,YES BANK LIMITED,1,1,-1,-1,\n"
    "2800,BE,nse_cm,,RELIANCE,RELIANCE-BE,,INE002A01018,RELIANCE INDUSTRIES LTD,10,1,-1,-1,\n"
    "2885,EQ,nse_cm,,RELIANCE,RELIANCE-EQ,,INE002A01018,RELIANCE INDUSTRIES LTD,10,1,-1,-1,\n"
    "16669,EQ,nse_cm,,BAJAJ-AUTO,BAJAJ-AUTO-EQ,,INE917I01010,BAJAJ AUTO LIMITED,50,1,-1,-1,\n"
    "10576,EQ,nse_cm,,NIFTYBEES,NIFTYBEES-EQ,,INF204KB14I2,NIP IND ETF NIFTY BEES,1,1,-1,-1,\n"
    "26000,,nse_cm,,NIFTY,NIFTY,,,NIFTY,5,1,-1,-1,\n"  # an index: no series, no ISIN
)
BSE_CM = CASH_HEADER + (
    "500325,A,bse_cm,,RELIANCE,RELIANCE,,INE002A01018,RELIANCE INDUSTRIES LTD,5,1,-1,-1,\n"
    "590001,B,bse_cm,,BSEONLY,BSEONLY,,INE111B01012,BSE ONLY LIMITED,1,1,-1,-1,\n"
    "935001,F,bse_cm,,9XYZ27,9XYZ27,,INE111B07019,XYZ NCD 9% 2027,1,1,-1,-1,\n"  # debenture, not equity
)


def nse_fo(expiry_cells: str = f"{EPOCH},", header_tail: str = "") -> str:
    head = f"pSymbol,pTrdSymbol,pExchSeg,pSymbolName,pOptionType,dStrikePrice;,pExpiryDate,{header_tail}pInstType,lLotSize,dTickSize\n"
    return head + (
        f"71472,RELIANCE26DEC1400CE,nse_fo,RELIANCE,CE,140000,{expiry_cells}OPTSTK,500,5\n"
        f"71473,RELIANCE26DEC1412.5PE,nse_fo,RELIANCE,PE,141250,{expiry_cells}OPTSTK,500,5\n"
        f"53001,RELIANCE26DECFUT,nse_fo,RELIANCE,XX,-1,{expiry_cells}FUTSTK,500,10\n"
        f"40001,NIFTY26DEC24600CE,nse_fo,NIFTY,CE,2460000,{expiry_cells}OPTIDX,75,5\n"
    )


def load(svc, **segments):
    for seg, text in segments.items():
        rows = svc.parse_kotak_csv_rows(csv.DictReader(io.StringIO(text)), seg)
        res = svc.ingest_segment_records(rows, seg, "KOTAK_NEO_API")
        assert (res["status"], res["invalid_skipped"]) == ("SUCCESS", 0), res
    svc.refresh_fno_flags()


@pytest.fixture
def svc():
    service = InstrumentMasterService(PersistentLedgerStore(":memory:").SessionLocal)
    load(service, nse_cm=NSE_CM, bse_cm=BSE_CM, nse_fo=nse_fo())
    return service


def test_official_cash_rows_resolve_to_the_bare_symbol_and_regular_market_token(svc):
    for symbol, token in {"RELIANCE": "2885", "YESBANK": "11915", "BAJAJ-AUTO": "16669"}.items():
        meta = svc.resolve_for_kotak(symbol)
        assert (meta["exchange_segment"], meta["instrument_token"]) == ("nse_cm", token), symbol
    reliance = svc.get_instrument("RELIANCE")
    assert reliance["company_name"] == "RELIANCE INDUSTRIES LTD"
    assert reliance["tick_size"] == 0.1  # file quotes paise
    assert svc.get_instrument("NIFTYBEES")["instrument_type"] == "ETF"
    assert svc.get_instrument("9XYZ27") is None
    assert svc.get_instrument("YESBANK-BL") is None


def test_index_rows_are_kept_apart_from_shares(svc):
    nifty = svc.get_instrument("NIFTY")
    assert (nifty["instrument_type"], nifty["kotak_token"]) == ("INDEX", "26000")
    assert "NIFTY" not in {r["trading_symbol"] for r in svc.get_scan_universe()}


def test_official_option_rows_get_rupee_strikes_expiries_and_fno_flags(svc):
    assert svc.get_strikes("RELIANCE") == [1400.0, 1412.5]
    assert svc.get_strikes("NIFTY") == [24600.0]
    assert svc.get_expiries("RELIANCE") == [EXPIRY.date().isoformat()]
    assert svc.get_lot_size("RELIANCE") == 500
    assert svc.get_instrument("RELIANCE")["has_fno"] is True
    assert svc.get_instrument("YESBANK")["has_fno"] is False


@pytest.mark.parametrize("cells,tail", [
    (f"{EPOCH - NSE_1980_EPOCH_OFFSET},", ""),  # files that count NSE expiries from 1980
    (f"1,{EXPIRY.strftime('%d-%b-%Y').upper()},", "readableExpiryDate,"),  # current files: readable column wins
])
def test_other_expiry_encodings_give_the_same_date(cells, tail):
    service = InstrumentMasterService(PersistentLedgerStore(":memory:").SessionLocal)
    load(service, nse_cm=NSE_CM, nse_fo=nse_fo(cells, tail))
    assert service.get_expiries("RELIANCE") == [EXPIRY.date().isoformat()]


def test_scan_universe_lists_each_company_once_with_nse_first(svc):
    listed = [(r["exchange"], r["trading_symbol"]) for r in svc.get_scan_universe()]
    assert listed == [
        ("NSE", "RELIANCE"),  # F&O names lead
        ("NSE", "BAJAJ-AUTO"), ("NSE", "NIFTYBEES"), ("NSE", "YESBANK"),
        ("BSE", "BSEONLY"),  # BSE-only listings are kept
    ]
    # An explicit exchange filter still shows that exchange's own listing.
    assert "RELIANCE" in {r["trading_symbol"] for r in svc.get_scan_universe(exchange="BSE")}


def test_option_underlyings_come_from_live_contracts(svc):
    assert svc.get_option_underlyings() == ["NIFTY", "RELIANCE"]  # index options first
    assert svc.get_option_underlyings(limit=1, offset=1) == ["RELIANCE"]


def test_upgrade_retires_rows_stored_under_broker_names_and_renamed_tickers():
    service = InstrumentMasterService(PersistentLedgerStore(":memory:").SessionLocal)

    def row(symbol, series, token):
        return {"exchange": "NSE", "exchange_segment": "nse_cm", "instrument_type": "EQUITY", "series": series,
                "trading_symbol": symbol, "kotak_token": token, "exchange_token": token}

    service.ingest_segment_records(
        [row("RELIANCE-EQ", "EQ", "2885"), row("YESBANK-BL", "BL", "12900"), row("OLDNAME", "EQ", "16669"),
         row("UNSEEN", "EQ", "99")],
        "nse_cm", "KOTAK_NEO_API",
    )
    load(service, nse_cm=NSE_CM)
    symbols = {r["trading_symbol"] for r in service.get_scan_universe()}
    assert symbols == {"RELIANCE", "YESBANK", "BAJAJ-AUTO", "NIFTYBEES", "UNSEEN"}  # a gap in a file never delists
    # A position opened under the broker name before the upgrade can still be priced and closed.
    assert service.resolve_for_kotak("RELIANCE-EQ")["instrument_token"] == "2885"


def test_index_synced_from_the_backup_provider_is_requested_from_kotak_by_name():
    service = InstrumentMasterService(PersistentLedgerStore(":memory:").SessionLocal)
    rows = service.parse_upstox_records([{
        "segment": "NSE_INDEX", "exchange": "NSE", "instrument_type": "INDEX", "trading_symbol": "NIFTY IT",
        "name": "Nifty IT", "instrument_key": "NSE_INDEX|Nifty IT", "exchange_token": "26008",
    }])
    service.ingest_segment_records(rows, "nse_cm", "UPSTOX_API")
    assert service.resolve_for_kotak("NIFTY IT")["instrument_token"] == "Nifty IT"
