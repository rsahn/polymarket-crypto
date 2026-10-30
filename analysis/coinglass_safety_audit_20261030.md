# Safety-first audit — 2026-10-30

Scope: read-only review of main branch, preparation of isolated research. **No live trading, no API credentials, no orders.**

## Verified evidence
- `analysis/d6/OFFLINE_VERDICT.json`: `INSUFFICIENT_DATA`, `D5_DATA_QUALITY=FAIL`, critical timestamp regression, gaps on 5m/15m/BTC and unclean stop. Paper not started, OOS not opened.
- `analysis/d6/TRANSITION_USER_PROTOCOL_20260920.md`: D5 capture lasted about 3h02 instead of 24h, voluntarily stopped for storage; this is not a 24h validation.
- `analysis/d6/paper_runtime/runtime.py`: `start_gate()` rejects non-ready verdict, critical anomalies, failed D5 audit and changed fingerprints. Do not relax this gate.
- `analysis/d6/paper_runtime/engine.py`: `guard()` rejects real-trading flags and non-paper modes; simulated fills use visible depth and latency.
- `backend/app/collectors/binance.py`: collector combines `aggTrade` and `bookTicker`; last best bid/ask is carried into trade events without an independent per-book freshness timestamp.

## Initial findings to investigate (not yet reproduced)
1. Binance trade tick may carry a bid/ask observed much earlier than the trade. Add source/receive timestamps for each quote, reject stale quote/trade combinations, and test reconnection/out-of-order cases.
2. D5 timestamp regression and feed gaps require new prospective data with audit trails; do not patch historical raw records or label them clean.
3. `runtime.py` fingerprints and start gate are specific to D6 Polymarket; CoinGlass/Futures research should be a separate read-only module, not wired into the live/paper order path.
4. A profitable signal has not been validated out-of-sample. No evidence from these files establishes the cause of the user's reported real-money loss.

## Work plan and acceptance criteria
- Preserve `main`, raw datasets and original audit verdicts.
- Add **separate** CoinGlass market-data adapter only after checking endpoint availability, authentication, rate limits, timestamps and units against official docs.
- Test stale-data rejection, cross-symbol/cross-market identity, reconnect gaps, duplicate/out-of-order events, clock skew and no look-ahead.
- Use immutable data snapshots, chronological train/validation/OOS and fee/slippage/liquidity-aware simulations.
- Require a documented risk review and independent prospective paper evaluation before even considering live trading.
- Never enable live trading, place real orders, add credentials or bypass `start_gate` in this branch.

## Status
Initial audit note only. No test suite has been executed and no functional code correction is claimed.
