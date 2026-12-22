"""A local HTTP server that answers like the Kotak Neo API, so tests can run the real vendored SDK.

Response shapes come from the official SDK's docs. The batch-size and history limits are those measured on the live API.
"""
import json
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pyotp

CONSUMER_KEY = "consumer-key"
TOTP_SECRET = "JBSWY3DPEHPK3PXP"
CREDENTIALS = {"mobileNumber": "+919999999999", "ucc": "ABC12", "mpin": "123456"}
INDEX_PRICES = {"Nifty 50": 24600.0, "Nifty Bank": 52100.0, "India VIX": 14.0}


class KotakServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, files=None, prices=None, clock=time.time):
        super().__init__(("127.0.0.1", 0), _Handler)
        self.url = f"http://127.0.0.1:{self.server_port}"
        self.files = {} if files is None else files
        self.prices = {} if prices is None else prices
        self.clock = clock
        self.requests = []
        self.last_history = 0.0
        self.throttle_history = True

    def start(self):
        threading.Thread(target=self.serve_forever, daemon=True).start()
        return self

    def point_sdk_here(self, monkeypatch):
        from neo_api_client.utils import neo_utility

        for name in ("PROD_BASE_URL", "SESSION_PROD_BASE_URL"):
            monkeypatch.setattr(neo_utility, name, self.url)
        monkeypatch.setattr(neo_utility, "CONFIG_SERVICE_URL_PROD", f"{self.url}/5config/config")


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def _reply(self, status, body):
        raw = body.encode() if isinstance(body, str) else json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "text/csv" if isinstance(body, str) else "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _fault(self, status, message):
        self._reply(status, {"fault": {"code": str(status), "message": message, "description": message}})

    def _authorized(self):
        if self.headers.get("Authorization") == CONSUMER_KEY:
            return True
        self._fault(401, "Invalid consumer key")
        return False

    def do_POST(self):
        path = self.path.split("?")[0]
        self.server.requests.append(path)
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        if not self._authorized():
            return
        if path == "/login/1.0/tradeApiLogin":
            code_ok = pyotp.TOTP(TOTP_SECRET).verify(str(body.get("totp")), for_time=self.server.clock(), valid_window=1)
            if code_ok and all(body.get(k) == CREDENTIALS[k] for k in ("mobileNumber", "ucc")):
                self._reply(200, {"data": {"token": "view", "sid": "view-sid", "ucc": body["ucc"], "kType": "View", "status": "success"}})
            else:
                self._reply(401, {"error": [{"code": "10020", "message": "Invalid credentials"}]})
        elif path == "/login/1.0/tradeApiValidate":
            if (self.headers.get("sid"), self.headers.get("Auth"), body.get("mpin")) == ("view-sid", "view", CREDENTIALS["mpin"]):
                self._reply(200, {"data": {"token": "trade", "sid": "trade-sid", "rid": "r1", "baseUrl": self.server.url,
                                           "dataCenter": "gdc", "kType": "Trade", "status": "success"}})
            else:
                self._reply(401, {"error": [{"code": "10021", "message": "Invalid MPIN"}]})
        else:
            self._fault(404, "Unknown endpoint")

    def do_GET(self):
        parsed = urllib.parse.urlsplit(self.path)
        path, query = urllib.parse.unquote(parsed.path), dict(urllib.parse.parse_qsl(parsed.query))
        self.server.requests.append(path)
        if path.startswith("/files/"):
            self._reply(200, self.server.files[path.rsplit("/", 1)[1]])
        elif path == "/5config/config":
            self._reply(200, {"data": {"configs": {}}})
        elif not self._authorized():
            pass
        elif path == "/script-details/1.0/masterscrip/file-paths":
            self._reply(200, {"data": {"filesPaths": [f"{self.server.url}/files/{name}" for name in self.server.files]}})
        elif path.startswith("/script-details/1.0/quotes/neosymbol/"):
            self._quotes(path.split("/")[5].split(","))
        elif path == "/market-data/1.0/historical/details":
            self._history(query["neosymbol"])
        else:
            self._fault(400, "No data found")

    def _quotes(self, symbols):
        if len(symbols) >= 50:
            return self._fault(400, "Please set the Neo symbol max value to 50.")
        rows = []
        for item in symbols:
            segment, token = item.split("|", 1)
            price = INDEX_PRICES.get(token) or self.server.prices.get((segment, token))
            if price:
                rows.append({
                    "exchange_token": token, "display_symbol": token, "exchange": segment,
                    "lstup_time": str(int(self.server.clock())), "ltp": f"{price:.4f}", "last_volume": "900000",
                    "per_change": "1.1000", "total_buy": "90000", "total_sell": "20000", "open_int": "0",
                    "ohlc": {"open": f"{price:.4f}", "high": f"{price:.4f}", "low": f"{price:.4f}", "close": f"{price:.4f}"},
                    "depth": {"buy": [{"price": f"{price - 0.05:.4f}", "quantity": "5000", "orders": "9"}],
                              "sell": [{"price": f"{price + 0.05:.4f}", "quantity": "1500", "orders": "4"}]},
                })
        self._reply(200, rows)

    def _history(self, neosymbol):
        now = time.monotonic()
        if self.server.throttle_history and now - self.server.last_history < 0.9:
            return self._fault(429, "Message throttled out")
        self.server.last_history = now
        segment, token = neosymbol.split("|", 1)
        price = self.server.prices.get((segment, token)) or {k.upper(): v for k, v in INDEX_PRICES.items()}.get(token)
        if not price:
            return self._fault(400, "Invalid neosymbol")
        step, start, candles = price * 0.0016, self.server.clock() - 60 * 900, []
        for i in range(60):
            close = price - (59 - i) * step + (step * 0.6 if i % 4 else 0) * (i < 59)
            stamp = time.strftime("%Y-%m-%dT%H:%M:%S+05:30", time.gmtime(start + i * 900 + 19800))
            candles.append([stamp, round(close - step * 0.7, 2), round(close + step * 0.4, 2), round(close - step, 2),
                            round(close, 2), 160000 if i == 59 else 40000])  # six fields: the live API may omit OI
        self._reply(200, {"status": "success", "data": {"candles": candles}})
