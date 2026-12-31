# Reliability review ? 12 December 2026

## Outcome
The 24-hour forward experiment was attempted but did not start: the Gamma public API preflight returned HTTP 421. No real orders were placed. `runtime/paper_20261212_24h/report.json` records FAILED with zero cycles/trades.

The local hosts file pins gamma-api.polymarket.com to 104.18.34.205. The server says this hostname is no longer served there. The configured DNS resolves the hostname to offre-illegale.anj.fr. No hosts, DNS or network configuration was changed.

## Changes
- Removed global TLS verification overrides and process-killing import side effects from multi_runner.
- Legacy multi_runner live execution is disabled pending a complete fill/account audit; --simulate delegates to paper_24h before wallet/SDK imports.
- Position-reader failures and account identity mismatches fail closed. New account trades are no longer automatically labeled experiment trades.
- Durable journal uses exclusive creation, full writes and fsync. Disk errors propagate and stop the ledger. Live log quota/write failures propagate.
- Restored signed BUY limit-price enforcement, future-tick rejection, and book/account checks after disconnection.
- Legacy simulator no longer resolves on merely directional prices; its summary no longer counts realized profits twice.
- Replaced destructive simulation launch scripts with a bounded paper-only runner. No deletion of old evidence, global python kill, capital reset loop or automatic live submission.

## Forward experiment
Run `python -m analysis.d6.real_execution_calibration_v1.paper_24h --hours 24 --directory runtime/paper_NEW_RUN` from the repository after public data access is available.

Frozen independent hypotheses: dual_momentum and dual_contrarian. Each has $1,000 virtual capital, $10 all-in entries, maximum five pending positions and $50 realized drawdown stop. No parameter tuning during the run. This is a new closed-minute-candle formulation of the prior dual-lookback hypothesis, not an exact tick replay.

Only completed contiguous Binance candles; threshold moves over two and four minutes. Entries between 60 and 240 seconds into each market, once per market per portfolio. Real public ask depth, at most 25% of observed liquidity, 0.005 adverse price adjustment, stale/crossed/wide-spread book rejection. Fee stress coefficient 0.07 applied as shares * coefficient * price * (1-price), no rebates. This is intentionally a stress assumption, not a claim about exact current per-market charges. Current documentation lists 0.05 for BTC 5/15m and 0.01 for other crypto: https://docs.polymarket.com/trading/fees

Cash, positions, seen markets and the absolute deadline persist atomically. An OS lock prevents concurrent writers. Restart uses the same state and code hash; it does not restart the 24h clock. A STOP file in the output directory stops the run. The process must remain running on an awake machine; no automatic OS reboot recovery has been installed.

Settlement requires matching condition ID, closed market, exact binary payout and explicit outcome mapping. Pending positions remain pending at shutdown. The report separates cash, realized PnL, pending cost, cost-basis equity and worst-case equity; no invented liquidation or forced scratch trade.

## Validation
131 tests passed across test_paper_24h, test_simulation_calibration, test_calibration, test_live_logging, test_clock_bounds and test_ws_reconnect. A timing-dependent mock state-machine test now waits for its expected state with a bounded timeout rather than assuming a 20ms scheduler delay.

Binance public access passed. Gamma access failed before any experiment cycle. No complete end-to-end live-data paper run is validated yet. The broader repository and legacy live execution are not certified. Historical fixed-0.50 fills, forced scratch settlements and candle-open timestamp lookahead prevent selecting a proven best strategy from the old results. A 24h comparison is exploratory and cannot guarantee profit.
