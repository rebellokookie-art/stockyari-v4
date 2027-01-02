import logging
import os
import time
from typing import Any, Dict, Optional, Set, Tuple

import httpx

logger = logging.getLogger("stockyari.alerts.telegram")
# Telegram expects the bot token in the address, and httpx logs every address at INFO level.
logging.getLogger("httpx").setLevel(logging.WARNING)


def _parse_bool_env(val: Optional[str], default: bool = True) -> bool:
    if val is None or val.strip() == "":
        return default
    return val.strip().lower() in ("1", "true", "yes", "on")


def format_inr(amount: float) -> str:
    """Format a number using Indian numbering system (e.g. 1450 -> ₹1,450, 100000 -> ₹1,00,000)."""
    sign = "-" if amount < 0 else ""
    val = abs(float(amount))
    if abs(val - round(val)) < 1e-6:
        int_part = str(int(round(val)))
        dec_part = ""
    else:
        formatted = f"{val:.2f}"
        int_part, dec_str = formatted.split(".")
        dec_part = f".{dec_str}"

    if len(int_part) <= 3:
        grouped = int_part
    else:
        last_three = int_part[-3:]
        rest = int_part[:-3]
        groups = []
        while len(rest) > 2:
            groups.append(rest[-2:])
            rest = rest[:-2]
        if rest:
            groups.append(rest)
        grouped = ",".join(reversed(groups)) + "," + last_three
    return f"{sign}₹{grouped}{dec_part}"


def _format_ratio(rr: float) -> str:
    if rr <= 0:
        return "N/A"
    rounded = round(rr, 2)
    if abs(rounded - round(rounded, 1)) < 1e-6:
        text = f"{rounded:.1f}"
        if text.endswith(".0"):
            text = text[:-2]
        return f"1:{text}"
    return f"1:{rounded:.2f}"


def _infer_agent_name(strategy_name: str, explicit_agent: Optional[str] = None) -> str:
    if explicit_agent:
        return explicit_agent
    s = (strategy_name or "").upper()
    if not s or s == "MANUAL_PAPER":
        return "Manual Paper Trade"
    return "Strategy Agent"


class TelegramNotifier:
    def __init__(
        self,
        bot_token: str = "",
        chat_id: str = "",
        enabled: Optional[bool] = None,
        http_client: Optional[httpx.Client] = None,
        max_retries: int = 2,
        ledger: Optional[Any] = None,
    ):
        self.bot_token = (bot_token or os.getenv("TELEGRAM_BOT_TOKEN", "")).strip()
        self.chat_id = (chat_id or os.getenv("TELEGRAM_CHAT_ID", "")).strip()
        if enabled is not None:
            self.enabled = bool(enabled)
        else:
            self.enabled = _parse_bool_env(os.getenv("TELEGRAM_NOTIFICATIONS_ENABLED"), default=True)
        self._http = http_client or httpx.Client(timeout=5.0)
        self.max_retries = max(0, int(max_retries))
        self.ledger = ledger
        self._sent_trade_keys: Set[str] = set()

    def is_configured(self) -> bool:
        return bool(self.bot_token and self.chat_id)

    def _mask_secret(self, text: str) -> str:
        if self.bot_token and self.bot_token in text:
            return text.replace(self.bot_token, "***REDACTED***")
        return text

    def _already_sent(self, dedup_key: str) -> bool:
        if not dedup_key:
            return False
        if dedup_key in self._sent_trade_keys:
            return True
        if self.ledger is not None and hasattr(self.ledger, "has_sent_telegram_notification"):
            try:
                if self.ledger.has_sent_telegram_notification(dedup_key):
                    self._sent_trade_keys.add(dedup_key)
                    return True
            except Exception as exc:
                logger.warning("Failed to query Telegram dedup store: %s", exc)
        return False

    def _record_delivery(self, dedup_key: str, event_type: str, symbol: str, status: str, attempts: int, error: str = "") -> None:
        if status == "SENT" and dedup_key:
            self._sent_trade_keys.add(dedup_key)
        if self.ledger is not None and hasattr(self.ledger, "record_telegram_delivery"):
            try:
                self.ledger.record_telegram_delivery(
                    dedup_key=dedup_key,
                    event_type=event_type,
                    symbol=symbol,
                    status=status,
                    attempts=attempts,
                    error=self._mask_secret(error),
                )
            except Exception as exc:
                logger.warning("Failed to persist Telegram delivery log: %s", exc)

    def get_status(self) -> Dict[str, Any]:
        return {
            "enabled": self.enabled,
            "configured": self.is_configured(),
            "bot_token_set": bool(self.bot_token),
            "chat_id_set": bool(self.chat_id),
            "sent_notifications_count": len(self._sent_trade_keys),
        }

    def _send_with_retry(self, message: str, simulate_outage: bool = False) -> Tuple[bool, int, str]:
        if simulate_outage or not self.enabled or not self.is_configured():
            reason = "SIMULATED_OUTAGE" if simulate_outage else ("DISABLED" if not self.enabled else "UNCONFIGURED")
            return False, 0, reason

        url = f"https://api.telegram.org/bot{self.bot_token}/sendMessage"
        payload = {
            "chat_id": self.chat_id,
            "text": message,
            "disable_web_page_preview": True,
        }
        last_err = ""
        attempts = 0
        for attempt in range(self.max_retries + 1):
            attempts = attempt + 1
            try:
                resp = self._http.post(url, json=payload)
                if resp.status_code == 200:
                    return True, attempts, ""
                if 400 <= resp.status_code < 500:
                    last_err = f"HTTP_{resp.status_code}"
                    logger.warning("Telegram API client error status=%s (not retrying).", resp.status_code)
                    return False, attempts, last_err
                last_err = f"HTTP_{resp.status_code}"
                logger.warning("Telegram API transient error status=%s (attempt %d/%d).", resp.status_code, attempts, self.max_retries + 1)
            except Exception as exc:
                last_err = self._mask_secret(str(exc))
                logger.warning("Telegram delivery failed (attempt %d/%d): %s", attempts, self.max_retries + 1, last_err)
            if attempt < self.max_retries:
                time.sleep(0.15 * (attempt + 1))

        logger.error("Telegram notification delivery failed after %d attempts.", attempts)
        return False, attempts, last_err

    def send_safe(
        self,
        message: str,
        simulate_outage: bool = False,
        dedup_key: str = "",
        event_type: str = "GENERAL",
        symbol: str = "",
    ) -> bool:
        """Send a Telegram message with persistent dedup, safe retries, and delivery logs."""
        if dedup_key and self._already_sent(dedup_key):
            logger.info("Skipping duplicate Telegram notification for %s", dedup_key)
            return False

        ok, attempts, err = self._send_with_retry(message, simulate_outage=simulate_outage)
        if attempts > 0:
            self._record_delivery(
                dedup_key=dedup_key,
                event_type=event_type,
                symbol=symbol,
                status="SENT" if ok else "FAILED",
                attempts=attempts,
                error=err,
            )
        return ok

    @staticmethod
    def _trade_duration(trade: dict) -> str:
        opened = trade.get("opened_at")
        closed = trade.get("closed_at")
        if not opened or not closed:
            return "N/A"
        try:
            from datetime import datetime
            t0 = datetime.fromisoformat(str(opened))
            t1 = datetime.fromisoformat(str(closed))
            secs = max(0, int((t1 - t0).total_seconds()))
            mins, s = divmod(secs, 60)
            hrs, m = divmod(mins, 60)
            if hrs > 0:
                return f"{hrs}h {m}m"
            if m > 0:
                return f"{m}m {s}s"
            return f"{s}s"
        except Exception:
            return "N/A"

    @staticmethod
    def _return_pct(trade: dict) -> str:
        entry = float(trade.get("entry_price") or 0.0)
        exit_px = float(trade.get("exit_price") or 0.0)
        if entry <= 0 or exit_px <= 0:
            return "0.00%"
        side = str(trade.get("side") or "BUY").upper()
        pct = ((exit_px - entry) / entry) * 100.0 if side == "BUY" else ((entry - exit_px) / entry) * 100.0
        return f"{pct:+.2f}%"

    def format_trade_open_message(self, trade: dict) -> str:
        symbol = str(trade.get("symbol", "")).upper()
        action = str(trade.get("side", "BUY")).upper()
        entry = float(trade.get("entry_price") or 0.0)
        sl = float(trade.get("stop_loss") or 0.0)
        target = float(trade.get("target_price") or 0.0)
        qty = int(trade.get("quantity") or 0)
        asset_type = str(trade.get("asset_type", "EQUITY_INTRADAY")).upper()
        unit_label = "per lot" if asset_type == "OPTIONS" else "per share"

        risk_per_unit = abs(entry - sl)
        reward_per_unit = abs(target - entry)
        total_risk = float(trade.get("allocated_risk") or (risk_per_unit * qty))
        total_reward = reward_per_unit * qty if qty > 0 else 0.0
        rr_ratio = (reward_per_unit / risk_per_unit) if risk_per_unit > 0 else 0.0

        strategy = str(trade.get("strategy_name") or "N/A")
        raw_ctx = trade.get("trade_context")
        ctx = raw_ctx if isinstance(raw_ctx, dict) else {}
        agent_name = _infer_agent_name(strategy, trade.get("agent_name") or ctx.get("agent_name"))
        exchange = str(trade.get("exchange") or ctx.get("exchange") or ("BFO" if symbol in ("SENSEX", "BANKEX") else "NSE"))
        data_source = str(trade.get("data_provider") or trade.get("data_status") or "VERIFIED")
        trade_id = str(trade.get("order_id") or trade.get("proposal_id") or "N/A")
        timestamp = str(trade.get("opened_at") or "N/A")

        risk_line = f"Risk: {format_inr(risk_per_unit)} {unit_label}"
        reward_line = f"Reward: {format_inr(reward_per_unit)} {unit_label}"
        if qty > 0:
            risk_line += f" (Total: {format_inr(total_risk)})"
            reward_line += f" (Total: {format_inr(total_reward)})"
        elif total_risk > 0:
            risk_line += f" (Total: {format_inr(total_risk)})"

        lines = [
            "Trade with Lukas | StockYari V5 — PAPER TRADE",
            "STOCKYARI AI — NEW PAPER TRADE",
            "",
            f"Agent: {agent_name}",
            f"Strategy: {strategy}",
            f"Instrument: {symbol}",
            f"Symbol: {symbol}",
            f"Exchange: {exchange}",
            f"Direction: {action}",
            f"Action: {action}",
            f"Entry Price: {format_inr(entry)}",
            f"Stop Loss: {format_inr(sl)}",
            f"Target: {format_inr(target)}",
            "",
        ]
        if qty > 0:
            lines.append(f"Quantity: {qty}")
        lines.extend([
            risk_line,
            reward_line,
            f"Potential Reward: {format_inr(total_reward)}",
            f"Risk/Reward: {_format_ratio(rr_ratio)}",
            f"Data Source: {data_source}",
            f"Trade ID: {trade_id}",
            f"Timestamp: {timestamp}",
            "",
            "Status: PAPER TRADE EXECUTED",
        ])
        return "\n".join(lines)

    def send_trade_open(self, trade: dict) -> bool:
        """Send Telegram alert ONLY for confirmed OPEN paper trades, deduplicated by order/proposal ID."""
        if str(trade.get("status", "")).upper() != "OPEN":
            return False

        raw_id = str(trade.get("order_id") or trade.get("proposal_id") or "")
        dedup_key = f"OPEN:{raw_id}" if raw_id else ""
        msg = self.format_trade_open_message(trade)
        return self.send_safe(
            msg,
            dedup_key=dedup_key,
            event_type="NEW_PAPER_TRADE",
            symbol=str(trade.get("symbol", "")).upper(),
        )

    def _format_exit_details(self, trade: dict, status: str) -> str:
        raw_id = str(trade.get("order_id") or trade.get("proposal_id") or "N/A")
        sym = str(trade.get("symbol", "")).upper()
        raw_ctx = trade.get("trade_context")
        ctx = raw_ctx if isinstance(raw_ctx, dict) else {}
        agent_name = _infer_agent_name(str(trade.get("strategy_name") or ""), trade.get("agent_name") or ctx.get("agent_name"))
        entry = float(trade.get("entry_price") or 0.0)
        exit_px = float(trade.get("exit_price") or 0.0)
        net_pnl = float(trade.get("net_pnl") or 0.0)
        return (
            f"Agent: {agent_name}\n"
            f"Instrument: {sym}\n"
            f"Symbol: {sym} ({trade.get('side')}) | Qty: {trade.get('quantity')}\n"
            f"Entry Price: {format_inr(entry)}\n"
            f"Exit Price: {format_inr(exit_px)}\n"
            f"Entry: {format_inr(entry)} -> Exit: {format_inr(exit_px)}\n"
            f"Exit Reason: {status}\n"
            f"Realized P&L: {format_inr(net_pnl)} (Charges: {format_inr(float(trade.get('charges') or 0))})\n"
            f"Net P&L: {format_inr(net_pnl)}\n"
            f"Percentage Return: {self._return_pct(trade)}\n"
            f"Trade Duration: {self._trade_duration(trade)}\n"
            f"Trade ID: {raw_id}"
        )

    def send_stop_loss_hit(self, trade: dict) -> bool:
        raw_id = str(trade.get("order_id") or trade.get("proposal_id") or "")
        sym = str(trade.get("symbol", "")).upper()
        msg = (
            "Trade with Lukas | STOCKYARI AI — STOP LOSS HIT\n\n"
            + self._format_exit_details(trade, "STOP_LOSS_HIT")
            + "\nStatus: CLOSED (STOP_LOSS_HIT)"
        )
        return self.send_safe(msg, dedup_key=f"SL_HIT:{raw_id}" if raw_id else "", event_type="STOP_LOSS_HIT", symbol=sym)

    def send_target_hit(self, trade: dict) -> bool:
        raw_id = str(trade.get("order_id") or trade.get("proposal_id") or "")
        sym = str(trade.get("symbol", "")).upper()
        msg = (
            "Trade with Lukas | STOCKYARI AI — TARGET HIT\n\n"
            + self._format_exit_details(trade, "TARGET_HIT")
            + "\nStatus: CLOSED (TARGET_HIT)"
        )
        return self.send_safe(msg, dedup_key=f"TARGET_HIT:{raw_id}" if raw_id else "", event_type="TARGET_HIT", symbol=sym)

    def send_trailing_sl_update(self, trade: dict, old_sl: float, new_sl: float) -> bool:
        raw_id = str(trade.get("order_id") or "")
        sym = str(trade.get("symbol", "")).upper()
        msg = (
            "Trade with Lukas | STOCKYARI AI — TRAILING SL UPDATED\n\n"
            f"Symbol: {sym} ({trade.get('side')})\n"
            f"Old Stop Loss: {format_inr(old_sl)}\n"
            f"New Stop Loss: {format_inr(new_sl)}\n"
            "Status: RISK PROTECTED"
        )
        dedup_key = f"TRAIL:{raw_id}:{round(new_sl, 2)}" if raw_id else ""
        return self.send_safe(msg, dedup_key=dedup_key, event_type="TRAILING_SL_UPDATE", symbol=sym)

    def send_daily_risk_warning(self, loss_amount: float, trade_date: str) -> bool:
        msg = (
            "Trade with Lukas | STOCKYARI AI — DAILY RISK WARNING (₹2,400)\n\n"
            f"Combined Intraday/Options Loss: {format_inr(loss_amount)}\n"
            "Threshold: ₹2,400 / ₹3,000\n"
            "Status: WARNING ACTIVE"
        )
        return self.send_safe(msg, dedup_key=f"WARN_2400:{trade_date}", event_type="DAILY_RISK_WARNING_2400")

    def send_daily_loss_lock(self, loss_amount: float, trade_date: str) -> bool:
        msg = (
            "Trade with Lukas | STOCKYARI AI — DAILY LOSS LOCK (₹3,000)\n\n"
            f"Combined Intraday/Options Loss: {format_inr(loss_amount)}\n"
            "Hard Limit: ₹3,000\n"
            "Status: NEW ENTRIES LOCKED FOR SESSION"
        )
        return self.send_safe(msg, dedup_key=f"LOCK_3000:{trade_date}", event_type="DAILY_LOSS_LOCK_3000")

    def send_eod_squareoff_summary(
        self,
        closed_count: int,
        preserved_swing_count: int,
        summary: Dict[str, Any],
        trade_date: str,
    ) -> bool:
        msg = (
            "Trade with Lukas | STOCKYARI AI — EOD 15:00 IST SQUARE-OFF SUMMARY\n\n"
            f"Intraday/Options Closed: {closed_count}\n"
            f"Swing Positions Preserved: {preserved_swing_count}\n"
            f"Realized Net P&L: {format_inr(float(summary.get('realized_net_pnl') or 0))}\n"
            f"Equity: {format_inr(float(summary.get('current_equity') or 0))}"
        )
        return self.send_safe(msg, dedup_key=f"EOD_SQ:{trade_date}", event_type="EOD_SQUAREOFF_SUMMARY")

    def send_trade_close(self, trade: dict) -> bool:
        status = str(trade.get("status", "")).upper()
        if status == "STOP_LOSS_HIT":
            return self.send_stop_loss_hit(trade)
        if status == "TARGET_HIT":
            return self.send_target_hit(trade)
        raw_id = str(trade.get("order_id") or trade.get("proposal_id") or "")
        sym = str(trade.get("symbol", "")).upper()
        msg = (
            f"Trade with Lukas | STOCKYARI AI — PAPER TRADE CLOSED ({status})\n\n"
            + self._format_exit_details(trade, status)
            + f"\nGross P&L: {format_inr(float(trade.get('gross_pnl') or 0))}"
        )
        return self.send_safe(msg, dedup_key=f"CLOSE:{raw_id}:{status}" if raw_id else "", event_type="TRADE_CLOSE", symbol=sym)

    def send_test_notification(self) -> Dict[str, Any]:
        if not self.enabled:
            return {
                "ok": False,
                "enabled": False,
                "configured": self.is_configured(),
                "detail": "Telegram notifications are disabled via TELEGRAM_NOTIFICATIONS_ENABLED.",
            }
        if not self.is_configured():
            return {
                "ok": False,
                "enabled": True,
                "configured": False,
                "detail": "TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID must be configured.",
            }
        msg = (
            "Trade with Lukas | STOCKYARI AI — TELEGRAM CONNECTION TEST\n\n"
            "Status: CONNECTED\n"
            "Mode: PAPER_ONLY\n"
            "Paper trade notifications are active."
        )
        ok = self.send_safe(msg, event_type="CONNECTION_TEST")
        return {
            "ok": ok,
            "enabled": self.enabled,
            "configured": self.is_configured(),
            "detail": "Test notification sent successfully." if ok else "Telegram API delivery failed; check bot token and chat ID.",
        }

    def send_opportunity_alert(self, alert: Dict[str, Any]) -> bool:
        """Send Telegram alert when Stock Scanner Agent detects a high-quality NSE opportunity."""
        sym = str(alert.get("symbol", "")).upper()
        alert_id = str(alert.get("alert_id") or f"{sym}:{alert.get('timestamp', '')}")
        msg = (
            "Trade with Lukas | STOCKYARI AI — HIGH-QUALITY STOCK OPPORTUNITY\n\n"
            f"Agent: {alert.get('agent_name', 'Stock Scanner Agent')}\n"
            f"Symbol: {sym} ({alert.get('direction', 'BUY')})\n"
            f"Pattern: {alert.get('breakout_type', 'MOMENTUM')}\n"
            f"Entry: {format_inr(float(alert.get('entry_price') or 0))}\n"
            f"Stop Loss: {format_inr(float(alert.get('stop_loss') or 0))}\n"
            f"Targets: {format_inr(float(alert.get('target_1') or 0))} / {format_inr(float(alert.get('target_2') or 0))}\n"
            f"Score: {alert.get('quality_score', 0)}/100 | RVOL: {alert.get('rvol', 1.0)}x\n"
            f"Reason: {alert.get('reasoning', '')}\n"
            f"Timestamp: {alert.get('timestamp', '')}\n"
            "Status: ALERT ONLY (PAPER_ONLY)"
        )
        return self.send_safe(msg, dedup_key=f"OPP:{alert_id}", event_type="OPPORTUNITY_ALERT", symbol=sym)

    def send_connection_failure(self, component: str, reason: str, trade_date: str) -> bool:
        """Send Telegram alert when an agent or broker market-data feed fails."""
        comp = str(component).upper()
        masked_reason = self._mask_secret(str(reason))
        msg = (
            "Trade with Lukas | STOCKYARI AI — CONNECTION / AGENT FAILURE\n\n"
            f"Component: {comp}\n"
            f"Reason: {masked_reason}\n"
            f"Date: {trade_date}\n"
            "Status: FAILOVER / SAFE-HALT ACTIVE"
        )
        return self.send_safe(
            msg,
            dedup_key=f"FAIL:{comp}:{trade_date}:{masked_reason[:40]}",
            event_type="CONNECTION_FAILURE",
            symbol=comp,
        )

    def send_worker_failure(self, worker_name: str, reason: str, trade_date: str) -> bool:
        """Send Telegram alert when the autonomous worker crashes, stalls, or loses DB lease."""
        masked_reason = self._mask_secret(str(reason))
        msg = (
            "Trade with Lukas | STOCKYARI AI — WORKER FAILURE ALERT\n\n"
            f"Worker: {worker_name}\n"
            f"Reason: {masked_reason}\n"
            f"Date: {trade_date}\n"
            "Status: WORKER ATTENTION REQUIRED (PAPER_ONLY)"
        )
        return self.send_safe(
            msg,
            dedup_key=f"WORKER_FAIL:{worker_name}:{trade_date}:{masked_reason[:40]}",
            event_type="WORKER_FAILURE",
            symbol=str(worker_name).upper(),
        )

    def send_agent_signal_alert(
        self,
        agent_id: str,
        agent_name: str,
        symbol: str,
        action: str,
        entry_price: float,
        stop_loss: float,
        target_price: float,
        risk_amount: float,
        reward_amount: float,
        confidence: float,
        reasoning: str,
        trade_date_hour: str,
    ) -> bool:
        """Send deduplicated Telegram notification for qualifying autonomous agent signals."""
        sym = str(symbol).upper()
        act = str(action).upper()
        risk_u = abs(float(entry_price) - float(stop_loss))
        rew_u = abs(float(target_price) - float(entry_price))
        rr = (rew_u / risk_u) if risk_u > 0 else 0.0
        msg = (
            "Trade with Lukas | STOCKYARI AI — AGENT SIGNAL\n\n"
            f"Agent: {agent_name}\n"
            f"Symbol: {sym} ({act})\n"
            f"Entry: {format_inr(entry_price)} | SL: {format_inr(stop_loss)} | Target: {format_inr(target_price)}\n"
            f"Risk: {format_inr(risk_amount)} | Reward: {format_inr(reward_amount)} | R:R {_format_ratio(rr)}\n"
            f"Confidence: {round(float(confidence) * 100, 1)}%\n"
            f"Reason: {self._mask_secret(str(reasoning))[:240]}\n"
            "Mode: PAPER_ONLY"
        )
        return self.send_safe(
            msg,
            dedup_key=f"SIG:{agent_id}:{sym}:{act}:{trade_date_hour}",
            event_type="AGENT_SIGNAL",
            symbol=sym,
        )

    def send_partial_exit(
        self,
        trade: dict,
        exit_qty: int,
        exit_price: float,
        remaining_qty: int,
        partial_pnl: Dict[str, Any],
    ) -> bool:
        """Send Telegram alert when a partial target exit is booked."""
        raw_id = str(trade.get("order_id") or trade.get("proposal_id") or "")
        sym = str(trade.get("symbol", "")).upper()
        msg = (
            "Trade with Lukas | STOCKYARI AI — PARTIAL TARGET BOOKED\n\n"
            f"Symbol: {sym} ({trade.get('side')})\n"
            f"Exited Qty: {exit_qty} @ {format_inr(exit_price)} | Remaining Qty: {remaining_qty}\n"
            f"Entry: {format_inr(float(trade.get('entry_price') or 0))}\n"
            f"Realized Net P&L: {format_inr(float(partial_pnl.get('net_pnl') or 0))} "
            f"(Charges: {format_inr(float(partial_pnl.get('charges') or 0))})\n"
            "Status: OPEN (PARTIAL_EXIT)"
        )
        dedup_key = f"PARTIAL:{raw_id}:{remaining_qty}" if raw_id else ""
        return self.send_safe(msg, dedup_key=dedup_key, event_type="PARTIAL_EXIT", symbol=sym)

    def send_emergency_stop(self, reason: str, trade_date: str) -> bool:
        """Send Telegram alert when emergency stop is activated."""
        masked = self._mask_secret(str(reason))
        msg = (
            "Trade with Lukas | STOCKYARI AI — EMERGENCY STOP ACTIVATED\n\n"
            f"Reason: {masked}\n"
            f"Date: {trade_date}\n"
            "Status: ALL NEW PAPER ENTRIES BLOCKED"
        )
        return self.send_safe(
            msg,
            dedup_key=f"ESTOP:{trade_date}:{masked[:40]}",
            event_type="EMERGENCY_STOP",
        )

    def send_daily_performance_report(
        self,
        portfolio_summary: Dict[str, Any],
        agent_reports: list,
        trade_date: str,
    ) -> bool:
        """Send daily portfolio & per-agent performance summary."""
        lines = [
            f"Trade with Lukas | STOCKYARI AI — DAILY PERFORMANCE REPORT ({trade_date})",
            "",
            "Portfolio Type: SIMULATED PAPER PORTFOLIO (PAPER_ONLY)",
            f"Equity: {format_inr(float(portfolio_summary.get('current_equity') or 0))}",
            f"Realized Net P&L: {format_inr(float(portfolio_summary.get('realized_net_pnl') or 0))}",
            f"Unrealized P&L: {format_inr(float(portfolio_summary.get('unrealized_pnl') or 0))}",
            "",
            "Agent Breakdown:",
        ]
        for ag in agent_reports:
            lines.append(
                f"- {ag.get('agent_name')}: {ag.get('status')} | Cycles: {ag.get('cycles_run', 0)} "
                f"| Open: {ag.get('open_trades', 0)} | Closed: {ag.get('closed_trades', 0)} "
                f"| Net P&L: {format_inr(float(ag.get('realized_pnl') or 0))}"
            )
        msg = "\n".join(lines)
        return self.send_safe(msg, dedup_key=f"DAILY_RPT:{trade_date}", event_type="DAILY_PERFORMANCE_REPORT")
