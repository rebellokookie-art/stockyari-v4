"""Market Data Reliability & Validation Layer for StockYari V5.

Implements strict validation without silent fallbacks:
- Exchange timestamp & stale-data rejection
- Duplicate tick/quote detection
- Missing-candle detection
- Price/OHLC outlier detection
- Primary vs Backup provider reconciliation
- Token-bucket rate limiting
"""
from __future__ import annotations

import math
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Deque, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from app.models.schemas import DataStatus, MarketDataRecord

IST = ZoneInfo("Asia/Kolkata")


@dataclass
class ValidationReport:
    valid: bool
    reasons: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    duplicate_detected: bool = False
    outlier_detected: bool = False
    stale_detected: bool = False


class RateLimiter:
    """Sliding-window rate limiter for broker API calls."""

    def __init__(self, max_calls: int = 30, period_seconds: float = 1.0):
        self.max_calls = max(1, int(max_calls))
        self.period_seconds = max(0.05, float(period_seconds))
        self._timestamps: Deque[float] = deque()

    def allow(self) -> bool:
        now = time.monotonic()
        cutoff = now - self.period_seconds
        while self._timestamps and self._timestamps[0] < cutoff:
            self._timestamps.popleft()
        if len(self._timestamps) >= self.max_calls:
            return False
        self._timestamps.append(now)
        return True


class MarketDataValidator:
    """Validates quotes, historical candles, and cross-provider consistency."""

    def __init__(self, max_staleness_seconds: float = 15.0, max_tick_jump_pct: float = 0.20):
        self.max_staleness_seconds = max_staleness_seconds
        self.max_tick_jump_pct = max_tick_jump_pct
        self._last_seen: Dict[str, Tuple[datetime, float]] = {}

    def validate_quote(
        self,
        rec: MarketDataRecord,
        now_ist: Optional[datetime] = None,
        check_duplicate: bool = True,
    ) -> ValidationReport:
        reasons: List[str] = []
        warnings: List[str] = []
        now = (now_ist or datetime.now(IST)).astimezone(IST)

        if not isinstance(rec.ltp, (int, float)) or not math.isfinite(rec.ltp) or rec.ltp <= 0:
            reasons.append(f"Invalid or non-positive LTP ({rec.ltp}) for {rec.symbol}")
        if rec.bid is not None and (not isinstance(rec.bid, (int, float)) or not math.isfinite(rec.bid) or rec.bid < 0):
            reasons.append(f"Invalid bid ({rec.bid}) for {rec.symbol}")
        if rec.ask is not None and (not isinstance(rec.ask, (int, float)) or not math.isfinite(rec.ask) or rec.ask < 0):
            reasons.append(f"Invalid ask ({rec.ask}) for {rec.symbol}")
        if (
            rec.bid is not None
            and rec.ask is not None
            and math.isfinite(rec.bid)
            and math.isfinite(rec.ask)
            and rec.bid > 0
            and rec.ask > 0
            and rec.bid > rec.ask
        ):
            reasons.append(f"Crossed bid/ask ({rec.bid} > {rec.ask}) for {rec.symbol}")

        ex_ts = rec.exchange_timestamp
        if ex_ts.tzinfo is None:
            ex_ts = ex_ts.replace(tzinfo=IST)
        else:
            ex_ts = ex_ts.astimezone(IST)

        rx_ts = rec.received_timestamp
        if rx_ts.tzinfo is None:
            rx_ts = rx_ts.replace(tzinfo=IST)
        else:
            rx_ts = rx_ts.astimezone(IST)

        age = (now - ex_ts).total_seconds()
        rx_age = (now - rx_ts).total_seconds()
        stale = False
        if age < -5.0:
            reasons.append(f"Future exchange timestamp ({age:.1f}s) for {rec.symbol}")
        elif rx_age < -5.0:
            reasons.append(f"Future receipt timestamp ({rx_age:.1f}s) for {rec.symbol}")
        elif rec.status == DataStatus.LIVE and (age > self.max_staleness_seconds or rx_age > self.max_staleness_seconds):
            stale = True
            reasons.append(
                f"Stale LIVE quote (exch_age={age:.1f}s, rx_age={rx_age:.1f}s > {self.max_staleness_seconds}s) for {rec.symbol}"
            )

        sym = rec.symbol.upper()
        dup = False
        outlier = False
        if sym in self._last_seen:
            prev_ts, prev_ltp = self._last_seen[sym]
            if abs((ex_ts - prev_ts).total_seconds()) <= 3600.0:
                if check_duplicate and ex_ts == prev_ts and rec.ltp == prev_ltp:
                    dup = True
                    warnings.append(f"Duplicate quote timestamp/price for {sym}")
                if prev_ltp > 0 and rec.ltp > 0 and math.isfinite(rec.ltp):
                    jump = abs(rec.ltp - prev_ltp) / prev_ltp
                    if jump > self.max_tick_jump_pct:
                        outlier = True
                        reasons.append(f"Outlier price jump {jump*100:.1f}% ({prev_ltp} -> {rec.ltp}) for {sym}")

        if not reasons:
            self._last_seen[sym] = (ex_ts, rec.ltp)

        return ValidationReport(
            valid=len(reasons) == 0,
            reasons=reasons,
            warnings=warnings,
            duplicate_detected=dup,
            outlier_detected=outlier,
            stale_detected=stale,
        )

    @staticmethod
    def _looks_like_corporate_action(prev_close: float, cur_close: float, bar_high: float, bar_low: float) -> bool:
        if prev_close <= 0 or cur_close <= 0 or prev_close <= cur_close:
            return False
        factor = prev_close / cur_close
        standard_factors = (1.5, 2.0, 2.5, 3.0, 4.0, 5.0, 10.0)
        matches_factor = any(abs(factor - s) / s <= 0.05 for s in standard_factors)
        sane_bar_spread = ((bar_high - bar_low) / cur_close) <= 0.15 if cur_close > 0 else False
        return matches_factor and sane_bar_spread

    @staticmethod
    def validate_candles(
        candles: List[Dict[str, Any]],
        expected_interval_minutes: Optional[int] = None,
        allow_corporate_actions: bool = True,
    ) -> Dict[str, Any]:
        """Checks OHLC integrity, duplicates, corporate splits, outliers, and missing-candle gaps."""
        if not candles:
            return {
                "valid": False,
                "count": 0,
                "duplicates": 0,
                "missing_gaps": 0,
                "outliers": 0,
                "corporate_actions": 0,
                "warnings": [],
                "errors": ["Empty candle series"],
            }

        seen_ts = set()
        duplicates = 0
        outliers = 0
        corporate_actions = 0
        missing_gaps = 0
        errors: List[str] = []
        warnings: List[str] = []
        prev_ts: Optional[datetime] = None
        prev_close: Optional[float] = None

        for idx, c in enumerate(candles):
            ts_raw = str(c.get("ts") or "")
            if ts_raw in seen_ts:
                duplicates += 1
            seen_ts.add(ts_raw)

            try:
                o = float(c.get("open") or 0)
                h = float(c.get("high") or 0)
                low_px = float(c.get("low") or 0)
                cl = float(c.get("close") or 0)
            except (TypeError, ValueError):
                outliers += 1
                if len(errors) < 5:
                    errors.append(f"Non-numeric OHLC at index {idx}")
                continue
            if not all(math.isfinite(v) for v in (o, h, low_px, cl)) or min(o, h, low_px, cl) <= 0 or h < max(o, cl) or low_px > min(o, cl) or h < low_px:
                outliers += 1
                if len(errors) < 5:
                    errors.append(f"Invalid OHLC at index {idx}")

            if prev_close and cl > 0 and math.isfinite(cl) and abs(cl - prev_close) / prev_close > 0.25:
                if allow_corporate_actions and MarketDataValidator._looks_like_corporate_action(prev_close, cl, h, low_px):
                    corporate_actions += 1
                    warnings.append(f"Possible corporate action/split ({prev_close} -> {cl}) at index {idx}")
                else:
                    outliers += 1
                    if len(errors) < 5:
                        errors.append(f"Outlier >25% candle move at index {idx}")
            prev_close = cl if (cl > 0 and math.isfinite(cl)) else prev_close

            if expected_interval_minutes and ts_raw:
                try:
                    cur_ts = datetime.fromisoformat(ts_raw.replace("Z", "+00:00"))
                    if prev_ts is not None:
                        diff_min = (cur_ts - prev_ts).total_seconds() / 60.0
                        # Same-day gap check (> 1.5x expected interval and < 4 hours)
                        if expected_interval_minutes * 1.5 < diff_min < 240:
                            missing_gaps += int(diff_min // expected_interval_minutes) - 1
                    prev_ts = cur_ts
                except ValueError:
                    pass

        return {
            "valid": outliers == 0 and len(candles) > 0,
            "count": len(candles),
            "duplicates": duplicates,
            "missing_gaps": missing_gaps,
            "outliers": outliers,
            "corporate_actions": corporate_actions,
            "warnings": warnings,
            "errors": errors,
        }

    @staticmethod
    def reconcile_providers(primary: MarketDataRecord, backup: MarketDataRecord, max_divergence_pct: float = 0.015) -> Dict[str, Any]:
        """Reconciles primary (Kotak Neo) vs backup (Upstox) quote prices."""
        if primary.ltp <= 0 or backup.ltp <= 0:
            return {"reconciled": False, "reason": "One or both quotes have non-positive LTP"}
        diff_pct = abs(primary.ltp - backup.ltp) / primary.ltp
        return {
            "reconciled": diff_pct <= max_divergence_pct,
            "primary_source": primary.source,
            "backup_source": backup.source,
            "primary_ltp": primary.ltp,
            "backup_ltp": backup.ltp,
            "divergence_pct": round(diff_pct * 100.0, 4),
        }
