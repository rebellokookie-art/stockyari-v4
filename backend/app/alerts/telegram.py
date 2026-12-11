import os
from typing import Optional

import httpx


class TelegramNotifier:
    def __init__(self, bot_token: str = "", chat_id: str = "", http_client: Optional[httpx.Client] = None):
        self.bot_token = bot_token or os.getenv("TELEGRAM_BOT_TOKEN", "")
        self.chat_id = chat_id or os.getenv("TELEGRAM_CHAT_ID", "")
        self._http = http_client or httpx.Client(timeout=5.0)

    def send_safe(self, message: str, simulate_outage: bool = False) -> bool:
        """Never raises exceptions so Telegram outages cannot impair risk controls."""
        try:
            if simulate_outage or not self.bot_token or not self.chat_id:
                return False
            resp = self._http.post(
                f"https://api.telegram.org/bot{self.bot_token}/sendMessage",
                json={
                    "chat_id": self.chat_id,
                    "text": message,
                    "disable_web_page_preview": True,
                },
            )
            return resp.status_code == 200
        except Exception:
            return False

    def send_trade_open(self, trade: dict) -> bool:
        msg = (
            f"[STOCKYARI PAPER OPEN]\n"
            f"Strategy: {trade.get('strategy_name')}\n"
            f"Symbol: {trade.get('symbol')} ({trade.get('side')} | {trade.get('asset_type')})\n"
            f"Qty: {trade.get('quantity')} @ ₹{trade.get('entry_price')}\n"
            f"SL: ₹{trade.get('stop_loss')} | Target: ₹{trade.get('target_price')}\n"
            f"Risk: ₹{trade.get('allocated_risk')}\n"
            f"Reason: {trade.get('reasoning', '')}"
        )
        return self.send_safe(msg)

    def send_trade_close(self, trade: dict) -> bool:
        msg = (
            f"[STOCKYARI PAPER CLOSE - {trade.get('status')}]\n"
            f"Symbol: {trade.get('symbol')} | Qty: {trade.get('quantity')}\n"
            f"Entry: ₹{trade.get('entry_price')} -> Exit: ₹{trade.get('exit_price')}\n"
            f"Gross P&L: ₹{trade.get('gross_pnl', 0):.2f} | Charges: ₹{trade.get('charges', 0):.2f}\n"
            f"Net P&L: ₹{trade.get('net_pnl', 0):.2f}"
        )
        return self.send_safe(msg)
