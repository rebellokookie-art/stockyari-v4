# StockYari V5.2 — Ten-Agent Test Report

**Status:** STATIC INVENTORY + EXISTING TEST REVIEW; requested 200-case scenario suite NOT RUN.  
**Baseline:** `510c7989c33c8b3b1ebeb06a9738a57f76200080`

## Test evidence inspected

Existing relevant files:
- `backend/tests/test_ten_agents_and_demo_account.py`: 4 tests, including a broad independent-agent lifecycle test.
- `backend/tests/test_dynamic_agent_universe_v5.py`: 5 tests for rotating pages, normalization, option underlyings and empty universe.
- `backend/tests/test_v5_agent_scanning.py`: 10 tests for per-agent pages, freshness, illiquidity, market hours, macro breadth and fault isolation.
- `backend/tests/test_v5_risk_enforcement.py`: 11 tests covering position caps, loss streak, wallet isolation, pause and partial exits.
- `backend/tests/test_v5_worker.py`: 7 tests for central scan, quote drift, stops, square-off, sync retry and empty master.
- `backend/tests/test_v5_integrations_complete.py`: 6 integration-oriented tests.

These tests are useful existing regression coverage. They are not 20 independent scenarios for each of ten agents. The latest recorded main CI run (#95) passed the configured test jobs on 2026-12-23, but this session did not execute tests.

## Agent inventory

| Agent | Code identity | Current source-level observations | V5.2 result |
|---|---|---|---|
| Technical Analysis | `technical_analysis` / `TechnicalAnalysisAgent` | Uses 15m candles and technical features; profile permits intraday and swing, but swing branch is specifically gated to institutional agent. | NOT VERIFIED |
| Options Intelligence | `options_intelligence` / `OptionsIntelligenceAgent` | Reads option chain and generates defined-risk candidates. Central orchestrator blocks OPTIONS proposals pending leg-level MTM and safe exits. | ANALYSIS PRESENT; EXECUTION BLOCKED |
| Order Flow | `order_flow` / `OrderFlowAgent` | Uses quote depth/bid-ask fields and 15m history. | NOT VERIFIED |
| Institutional | `institutional_intelligence` / `InstitutionalIntelligenceAgent` | Uses daily candles and FII/DII history; only agent explicitly wired to swing proposals. | NOT VERIFIED |
| Macro | `macro_intelligence` / `MacroIntelligenceAgent` | Depends on VIX and market breadth; regime tradability requires VIX and valid NIFTY. | NOT VERIFIED |
| News Sentiment | `news_sentiment` / `NewsSentimentAgent` | Reads recent stored company news; maximum age configured as 72 hours. | NOT VERIFIED |
| Market Regime | `market_regime` / `MarketRegimeAgent` | Regime-aware; uncertain regime blocks entries. | NOT VERIFIED |
| Strategy Selection | `strategy_selection` / `SpecialistStrategySelectionAgent` | Uses strategy-suite ranking and risk/reward gates. | NOT VERIFIED |
| Risk Auditor | `independent_risk_auditor` / `IndependentRiskAuditorAgent` | Audits risk and has a separate specialist profile; central deterministic risk engine remains authoritative. | NOT VERIFIED |
| Trade Review | `trade_review` / `TradeReviewAgent` | Post-trade review and learning/weight logic; must not be treated as a market-entry signal without proving entry path. | NOT VERIFIED |

## Required 20-scenario matrix per agent

The following 20 cases must be run separately for every agent (200 agent/scenario executions minimum). Each case must record input fixture ID, timestamps, data status, expected outcome, actual outcome, attribution, elapsed time and exception details.

1. Strong bullish market.
2. Strong bearish market.
3. Sideways market.
4. High volatility.
5. Low volume.
6. Gap up.
7. Gap down.
8. Stale feed.
9. Missing candles.
10. Invalid OHLCV.
11. Conflicting indicators.
12. Extreme spread.
13. Market holiday.
14. Market closed.
15. Insufficient history.
16. Broker disconnection.
17. Duplicate signal.
18. Risk limit breach.
19. Emergency pause/stop.
20. Recovery after agent failure.

Expected behavior is not always a trade. For stale, invalid, closed-market, holiday, emergency-stop and risk-breach cases, NO TRADE/BLOCKED is the correct expected result.

## Required additional assertions

- Each agent executes through its actual production entry point, not only a specialist unit method.
- Each result has the correct `agent_id` and display attribution persisted to the trade journal.
- One agent exception/timeout cannot abort the other nine.
- Agent confidence and signal direction are bounded and explainable.
- Every proposed stop/target and quantity is revalidated by the central risk engine.
- No agent can spend another agent's wallet or bypass the global ₹3,000 intraday/options budget.
- Runtime status distinguishes RUNNING, IDLE, BLOCKED, ERROR and DISCONNECTED.
- Recovery after worker restart restores agent cursor and open-position state without duplicate proposals.

## Conclusion

Ten specialist classes and manager registration are present in source. That proves code inventory, not that all ten agents execute reliably against authenticated live feeds. The requested 200-case suite is NOT RUN and remains a release blocker.
