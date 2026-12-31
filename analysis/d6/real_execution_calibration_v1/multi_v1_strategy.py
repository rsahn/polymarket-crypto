"""Generic V1 strategy evaluator — one per crypto.

Replicates the core V1 logic without depending on the hash-locked binding:
- Maintains a price tick window (deque, 4096 entries)
- Detects price moves > 0.05% within a 250ms lookback
- Generates BUY/SELL signals with direction and move magnitude
"""
import time
from collections import deque
from decimal import Decimal


class V1Strategy:
    """Per-crypto strategy evaluator mirroring the V1 BTC logic.

    Improvements v2:
    - Per-crypto volatility thresholds (BTC least volatile, DOGE most)
    - Momentum filter: require N consecutive ticks in same direction
    - Signal strength scoring for dynamic position sizing
    """

    # Per-crypto move thresholds (higher = less volatile = tighter threshold)
    # BTC daily range ~1-2%, DOGE ~3-5% so DOGE needs wider threshold
    CRYPTO_THRESHOLDS = {
        "BTC": Decimal("0.0006"),   # 0.06% — tight, BTC is least volatile
        "ETH": Decimal("0.0007"),   # 0.07%
        "SOL": Decimal("0.0008"),   # 0.08%
        "XRP": Decimal("0.0009"),   # 0.09%
        "DOGE": Decimal("0.0012"),  # 0.12% — wider, DOGE is most volatile
    }
    DEFAULT_THRESHOLD = Decimal("0.0008")  # 0.08% fallback

    # Lookback: 120s — longer window = more stable trend detection.
    # Filters short-term wicks and micro-spikes.
    LOOKBACK_MS = 120000

    # Long lookback: 240s — confirms the trend held for most of the 5-min candle.
    # Only signal when BOTH short (120s) AND long (240s) windows agree on direction.
    # This eliminates the "2-min pump then dump" pattern that killed earlier runs.
    LONG_LOOKBACK_MS = 240000

    # Momentum filter: require 1 tick (instant signal, dual-lookback is already strict enough)
    # Setting to 1 to avoid filtering ALL signals in calm markets.
    MOMENTUM_TICKS = 1

    def __init__(self, symbol: str, on_opportunity=None):
        self.symbol = symbol
        self.on_opportunity = on_opportunity  # async callback(signal_ts, move, side)
        self.tick_window = deque(maxlen=4096)
        self.last_receive_ms = None
        self.metrics = {
            'TICKS': 0,
            'EVALUATIONS': 0,
            'SIGNALS': 0,
            'LAST_TICK_MS': None,
        }

        # Determine threshold based on crypto
        crypto_name = symbol.replace('USDT', '')
        self.move_threshold = self.CRYPTO_THRESHOLDS.get(crypto_name, self.DEFAULT_THRESHOLD)

        # Momentum tracking
        self._consecutive_same_direction = 0
        self._last_move_sign = 0  # +1 for up, -1 for down, 0 for neutral
        self._last_signal_ms = 0

    async def on_tick(self, tick):
        """Process a price tick from Binance (or any price feed).

        tick must have: event_ts_ms, recv_ts_ms, price
        """
        if tick.event_ts_ms is None or tick.recv_ts_ms is None:
            return

        self.metrics['TICKS'] += 1
        self.metrics['LAST_TICK_MS'] = tick.recv_ts_ms

        self.tick_window.append({
            'source_ms': tick.event_ts_ms,
            'receive_ms': tick.recv_ts_ms,
            'price': tick.price,
        })

        await self._evaluate(tick)

    async def _evaluate(self, tick):
        """Evaluate whether the current tick triggers a signal.

        DUAL LOOKBACK v3:
        - Short window (120s): detects the initial move
        - Long window (240s): confirms the trend held for ~4 of 5 minutes
        - Only signal when BOTH windows agree on direction
        - This eliminates the "2-min pump then dump" pattern

        Momentum filter: requires N consecutive ticks in the same direction
        before emitting a signal. This eliminates whipsaw noise from rapid
        micro-reversals that plagued v1.
        """
        self.metrics['EVALUATIONS'] += 1

        current_price = Decimal(str(tick.price))

        # --- Find oldest ticks for BOTH windows ---
        oldest = None
        oldest_ts = None
        oldest_long = None
        oldest_long_ts = None
        short_cutoff = tick.recv_ts_ms - self.LOOKBACK_MS
        long_cutoff = tick.recv_ts_ms - self.LONG_LOOKBACK_MS

        for entry in self.tick_window:
            ts = entry['receive_ms']
            if ts < long_cutoff or ts >= tick.recv_ts_ms:
                continue
            # Long window (240s)
            if oldest_long_ts is None or ts < oldest_long_ts:
                oldest_long_ts = ts
                oldest_long = entry
            # Short window (120s)
            if ts >= short_cutoff and (oldest_ts is None or ts < oldest_ts):
                oldest_ts = ts
                oldest = entry

        if oldest is None or oldest_long is None:
            return  # Not enough history

        oldest_price = Decimal(str(oldest['price']))
        oldest_long_price = Decimal(str(oldest_long['price']))

        if oldest_price == 0 or oldest_long_price == 0:
            return

        # --- Compute moves for both windows ---
        short_move = (current_price - oldest_price) / oldest_price
        long_move = (current_price - oldest_long_price) / oldest_long_price

        # --- CHECK 1: Both windows must agree on direction ---
        if (short_move > 0) != (long_move > 0):
            self._consecutive_same_direction = 0
            self._last_move_sign = 0
            return  # Windows disagree — trend not sustained

        # --- CHECK 2: Short window must exceed threshold ---
        if abs(short_move) <= self.move_threshold:
            self._consecutive_same_direction = 0
            self._last_move_sign = 0
            return  # Move too small

        # --- CHECK 3: Long window must show meaningful move (half threshold) ---
        if abs(long_move) <= self.move_threshold / 2:
            self._consecutive_same_direction = 0
            self._last_move_sign = 0
            return  # Long-term trend too weak

        # --- Momentum filter ---
        current_sign = 1 if short_move > 0 else -1
        if current_sign == self._last_move_sign:
            self._consecutive_same_direction += 1
        else:
            self._consecutive_same_direction = 1
        self._last_move_sign = current_sign

        if self._consecutive_same_direction < self.MOMENTUM_TICKS:
            return  # Need more consecutive ticks in this direction

        # Signal!
        side = "BUY" if short_move > 0 else "SELL"
        self.metrics['SIGNALS'] += 1

        signal_ts = tick.recv_ts_ms
        btc_move = float(short_move * 100)  # percentage (use short move for magnitude)

        if self.on_opportunity:
            await self.on_opportunity(signal_ts, btc_move, side)

    def diagnostics(self):
        """Return metrics for logging."""
        values = sorted(
            [self.tick_window[i+1]['receive_ms'] - self.tick_window[i]['receive_ms']
             for i in range(len(self.tick_window) - 1)]
        )
        p50 = values[int(len(values) * 0.50)] if values else None
        p95 = values[int(len(values) * 0.95)] if values else None
        return {
            **self.metrics,
            'WINDOW_SIZE': len(self.tick_window),
            'INTERVAL_P50_MS': p50,
            'INTERVAL_P95_MS': p95,
        }
