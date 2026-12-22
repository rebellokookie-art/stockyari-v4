"""The real API on the real Kotak SDK, with a simulated broker behind it, for end-to-end tests of the app.

    cd backend && pip install time-machine && PYTHONPATH=. python -m tests.e2e_server --port 8000 --api-key test-key

It is always Tuesday 10:30 in this server, so prices are live and paper trades are accepted at any hour.
"""
import argparse
import os
import tempfile
from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import time_machine
import uvicorn

from tests.kotak_server import CONSUMER_KEY, CREDENTIALS, TOTP_SECRET, KotakServer

COMPANIES = "RELIANCE TCS HDFCBANK INFY ICICIBANK SBIN TMPV TRENT SUNPHARMA ITC TATASTEEL NTPC DLF".split()
HEADER = "pSymbol,pGroup,pExchSeg,pInstType,pSymbolName,pTrdSymbol,pOptionType,pISIN,pDesc,dTickSize,lLotSize,lExpiryDate,dStrikePrice;,pExpiryDate\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--api-key", required=True)
    args = parser.parse_args()

    time_machine.travel(datetime(2026, 12, 22, 10, 30, tzinfo=ZoneInfo("Asia/Kolkata")), tick=True).start()
    shares = "".join(
        f"{i + 1},EQ,nse_cm,,{name},{name}-EQ,,INE{i:04d}01011,{name} LTD,5,1,-1,-1,\n" for i, name in enumerate(COMPANIES)
    )
    prices = {("nse_cm", str(i + 1)): 250.0 + 75 * i for i in range(len(COMPANIES))}
    broker = KotakServer({"nse_cm-v1.csv": HEADER + shares}, prices=prices).start()
    broker.point_sdk_here(SimpleNamespace(setattr=setattr))

    os.environ.update(
        STOCKYARI_ENV="production", STOCKYARI_API_KEY=args.api_key, TELEGRAM_NOTIFICATIONS_ENABLED="false",
        SQLITE_PATH=os.path.join(tempfile.mkdtemp(), "e2e.db"), KOTAK_CONSUMER_KEY=CONSUMER_KEY,
        KOTAK_TOTP_SECRET=TOTP_SECRET, KOTAK_MOBILE_NUMBER=CREDENTIALS["mobileNumber"], KOTAK_UCC=CREDENTIALS["ucc"],
        KOTAK_MPIN=CREDENTIALS["mpin"],
    )
    os.environ.pop("DATABASE_URL", None)
    from app import main as api

    api._instrument_master.sync_all(segments=["nse_cm"])
    uvicorn.run(api.app, host="127.0.0.1", port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
