import logging
import os
import time
from typing import Any, Dict, Optional, Set, Tuple

import httpx

logger = logging.getLogger("stockyari.alerts.telegram")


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
            except Exception:
                pass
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

        agent_name = _infer_agent_name(trade.get("strategy_name", ""), trade.get("agent_name"))

        risk_line = f"Risk: {format_inr(risk_per_unit)} {unit_label}"
        reward_line = f"Reward: {format_inr(reward_per_unit)} {unit_label}"
        if qty > 0:
            risk_line += f" (Total: {format_inr(total_risk)})"
            reward_line += f" (Total: {format_inr(total_reward)})"
        elif total_risk > 0:
            risk_line += f" (Total: {format_inr(total_risk)})"

        lines = [
            "STOCKYARI AI — NEW PAPER TRADE",
            "",
            f"Symbol: {symbol}",
            f"Action: {action}",
            f"Entry Price: {format_inr(entry)}",
            f"Stop Loss: {format_inr(sl)}",
            f"Target: {format_inr(target)}",
            "",
        ]
        if qty > 0:
            lines.append(f"Quantity: {qty}")
        reason = str(trade.get("reasoning") or trade.get("strategy_name") or "Systematic signal")
        ts = str(trade.get("opened_at") or "")
        lines.extend([
            risk_line,
            reward_line,
            f"Risk/Reward: {_format_ratio(rr_ratio)}",
            "",
            f"Agent: {agent_name}",
            f"Reason: {reason[:160]}",
        ])
        if ts:
            lines.append(f"Timestamp: {ts}")
        lines.append("Status: PAPER TRADE EXECUTED")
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

    def send_stop_loss_hit(self, trade: dict) -> bool:
        raw_id = str(trade.get("order_id") or trade.get("proposal_id") or "")
        sym = str(trade.get("symbol", "")).upper()
        msg = (
            "STOCKYARI AI — STOP LOSS HIT\n\n"
            f"Symbol: {sym} ({trade.get('side')})\n"
            f"Qty: {trade.get('quantity')}\n"
            f"Entry: {format_inr(float(trade.get('entry_price') or 0))} -> Exit: {format_inr(float(trade.get('exit_price') or 0))}\n"
            f"Net P&L: {format_inr(float(trade.get('net_pnl') or 0))} (Charges: {format_inr(float(trade.get('charges') or 0))})\n"
            "Status: CLOSED (STOP_LOSS_HIT)"
        )
        return self.send_safe(msg, dedup_key=f"SL_HIT:{raw_id}" if raw_id else "", event_type="STOP_LOSS_HIT", symbol=sym)

    def send_target_hit(self, trade: dict) -> bool:
        raw_id = str(trade.get("order_id") or trade.get("proposal_id") or "")
        sym = str(trade.get("symbol", "")).upper()
        msg = (
            "STOCKYARI AI — TARGET HIT\n\n"
            f"Symbol: {sym} ({trade.get('side')})\n"
            f"Qty: {trade.get('quantity')}\n"
            f"Entry: {format_inr(float(trade.get('entry_price') or 0))} -> Exit: {format_inr(float(trade.get('exit_price') or 0))}\n"
            f"Net P&L: {format_inr(float(trade.get('net_pnl') or 0))} (Charges: {format_inr(float(trade.get('charges') or 0))})\n"
            "Status: CLOSED (TARGET_HIT)"
        )
        return self.send_safe(msg, dedup_key=f"TARGET_HIT:{raw_id}" if raw_id else "", event_type="TARGET_HIT", symbol=sym)

    def send_trailing_sl_update(self, trade: dict, old_sl: float, new_sl: float) -> bool:
        raw_id = str(trade.get("order_id") or "")
        sym = str(trade.get("symbol", "")).upper()
        msg = (
            "STOCKYARI AI — TRAILING SL UPDATED\n\n"
            f"Symbol: {sym} ({trade.get('side')})\n"
            f"Old Stop Loss: {format_inr(old_sl)}\n"
            f"New Stop Loss: {format_inr(new_sl)}\n"
            "Status: RISK PROTECTED"
        )
        dedup_key = f"TRAIL:{raw_id}:{round(new_sl, 2)}" if raw_id else ""
        return self.send_safe(msg, dedup_key=dedup_key, event_type="TRAILING_SL_UPDATE", symbol=sym)

    def send_daily_risk_warning(self, loss_amount: float, trade_date: str) -> bool:
        msg = (
            "STOCKYARI AI — DAILY RISK WARNING (₹2,400)\n\n"
            f"Combined Intraday/Options Loss: {format_inr(loss_amount)}\n"
            "Threshold: ₹2,400 / ₹3,000\n"
            "Status: WARNING ACTIVE"
        )
        return self.send_safe(msg, dedup_key=f"WARN_2400:{trade_date}", event_type="DAILY_RISK_WARNING_2400")

    def send_daily_loss_lock(self, loss_amount: float, trade_date: str) -> bool:
        msg = (
            "STOCKYARI AI — DAILY LOSS LOCK (₹3,000)\n\n"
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
            "STOCKYARI AI — EOD 15:00 IST SQUARE-OFF SUMMARY\n\n"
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
            f"STOCKYARI AI — PAPER TRADE CLOSED ({status})\n\n"
            f"Symbol: {sym} | Qty: {trade.get('quantity')}\n"
            f"Entry: {format_inr(float(trade.get('entry_price') or 0))} -> "
            f"Exit: {format_inr(float(trade.get('exit_price') or 0))}\n"
            f"Gross P&L: {format_inr(float(trade.get('gross_pnl') or 0))} | "
            f"Charges: {format_inr(float(trade.get('charges') or 0))}\n"
            f"Net P&L: {format_inr(float(trade.get('net_pnl') or 0))}"
        )
        return self.send_safe(msg, dedup_key=f"CLOSE:{raw_id}:{status}" if raw_id else "", event_type="TRADE_CLOSE", symbol=sym)

    def send_opportunity_alert(self, alert: Dict[str, Any]) -> bool:
        sym = str(alert.get("symbol", "")).upper()
        score = float(alert.get("quality_score") or 0.0)
        ts = str(alert.get("ts") or "")
        dedup_key = f"OPP:{sym}:{alert.get('suggested_strategy', '')}:{ts[:13]}"
        msg = (
            "STOCKYARI AI — HIGH-QUALITY OPPORTUNITY\n\n"
            f"Agent: {alert.get('agent_name', 'Stock Scanner Agent')}\n"
            f"Symbol: {sym} ({alert.get('side', 'BUY')})\n"
            f"Entry: {format_inr(float(alert.get('entry_price') or 0))} | "
            f"SL: {format_inr(float(alert.get('stop_loss') or 0))} | "
            f"Target: {format_inr(float(alert.get('target_price') or 0))}\n"
            f"Quality Score: {score:.1f}/100\n"
            f"Reason: {str(alert.get('reasoning') or '')[:180]}"
        )
        return self.send_safe(msg, dedup_key=dedup_key, event_type="OPPORTUNITY_ALERT", symbol=sym)

    def send_trade_levels_updated(
        self,
        trade: Dict[str, Any],
        entry_price: float,
        stop_loss: float,
        target_price: float,
        reason: str = "Trade levels adjusted",
    ) -> bool:
        raw_id = str(trade.get("order_id") or "")
        sym = str(trade.get("symbol", "")).upper()
        msg = (
            "STOCKYARI AI — TRADE LEVELS UPDATED\n\n"
            f"Agent: {trade.get('agent_name', 'Strategy Agent')}\n"
            f"Symbol: {sym} ({trade.get('side')})\n"
            f"Entry: {format_inr(entry_price)} | SL: {format_inr(stop_loss)} | Target: {format_inr(target_price)}\n"
            f"Reason: {reason}"
        )
        dedup_key = f"LVL:{raw_id}:{round(entry_price,2)}:{round(stop_loss,2)}:{round(target_price,2)}" if raw_id else ""
        return self.send_safe(msg, dedup_key=dedup_key, event_type="TRADE_LEVELS_UPDATED", symbol=sym)

    def send_system_failure_alert(self, component: str, error: str, dedup_bucket: str = "") -> bool:
        dedup_key = f"SYS_FAIL:{component}:{dedup_bucket}" if dedup_bucket else ""
        msg = (
            "STOCKYARI AI — SYSTEM / BROKER FAILURE\n\n"
            f"Component: {component}\n"
            f"Error: {str(error)[:240]}\n"
            "Status: FAIL-SAFE ENGAGED (NO NEW TRADES)"
        )
        return self.send_safe(msg, dedup_key=dedup_key, event_type="SYSTEM_FAILURE", symbol=component)

    def send_daily_performance_report(
        self,
        summary: Dict[str, Any],
        agent_snapshot: Dict[str, Any],
        trade_date: str,
    ) -> bool:
        agent_lines = []
        for name, stats in (agent_snapshot or {}).items():
            agent_lines.append(
                f"- {name}: Open {stats.get('open_trades', 0)} | Closed {stats.get('closed_trades', 0)} | Net {format_inr(float(stats.get('realised_pnl', 0.0)))}"
            )
        agents_block = "\n".join(agent_lines) if agent_lines else "No agent activity recorded."
        msg = (
            f"STOCKYARI AI — DAILY PERFORMANCE REPORT ({trade_date})\n\n"
            f"Equity: {format_inr(float(summary.get('current_equity') or 0))}\n"
            f"Realized Net P&L: {format_inr(float(summary.get('realized_net_pnl') or 0))}\n"
            f"Unrealized P&L: {format_inr(float(summary.get('unrealized_pnl') or 0))}\n"
            f"Win Rate: {summary.get('win_rate', 0)}% | Closed: {summary.get('closed_count', 0)}\n\n"
            f"Agent Breakdown:\n{agents_block}"
        )
        return self.send_safe(msg, dedup_key=f"DAILY_PERF:{trade_date}", event_type="DAILY_PERFORMANCE_REPORT")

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
            "STOCKYARI AI — TELEGRAM CONNECTION TEST\n\n"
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
