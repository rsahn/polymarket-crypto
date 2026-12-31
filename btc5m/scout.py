"""Scout: Chainlink TWAP versus the window open, then a win probability for each side."""
import math


def norm_cdf(x):
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def sigma_per_sqrt_s(points):
    """Per-sqrt-second volatility from recent TWAP prints, inflated toward spot."""
    rets = []
    for (t0, p0), (t1, p1) in zip(points, points[1:]):
        dt = t1 - t0
        if dt <= 0 or p0 <= 0 or p1 <= 0:
            continue
        rets.append(math.log(p1 / p0) / math.sqrt(dt))
    if len(rets) < 8:
        return 8e-5
    mean = sum(rets) / len(rets)
    var = sum((r - mean) ** 2 for r in rets) / (len(rets) - 1)
    return min(0.0004, max(3e-5, math.sqrt(max(var, 0.0)) * 1.8))


def probability_up(twap, price_to_beat, remaining, sigma):
    """P(closing 60s TWAP >= opening TWAP)."""
    if twap <= 0 or price_to_beat <= 0:
        return None
    if remaining <= 0:
        return 1.0 if twap >= price_to_beat else 0.0
    if remaining >= 60:
        horizon = remaining - 30.0
        scale = 0.70
    else:
        horizon = remaining
        scale = remaining / 60.0
    std = twap * sigma * math.sqrt(max(horizon, 0.5)) * scale
    if std <= 1e-9:
        raw = 1.0 if twap >= price_to_beat else 0.0
    else:
        raw = norm_cdf((twap - price_to_beat) / std)
    return min(0.995, max(0.005, raw))


def observe(slot, now, price_to_beat, points, spot_sigma=None):
    if not points or not price_to_beat:
        return None
    twap_at, twap = points[-1]
    remaining = slot + 300 - now
    # The TWAP path is smoothed, so its own prints understate the move still ahead.
    sigma = max(sigma_per_sqrt_s(points[-80:]), spot_sigma or 0.0, 8e-5)
    p_up = probability_up(twap, price_to_beat, remaining, sigma)
    if p_up is None:
        return None
    lead_bps = (twap / price_to_beat - 1.0) * 10000.0
    return {
        'slot': slot,
        'age': now - slot,
        'remaining': remaining,
        'price_to_beat': price_to_beat,
        'twap': twap,
        'twap_at': twap_at,
        'twap_age': now - twap_at,
        'lead_bps': lead_bps,
        'sigma': sigma,
        'p_up': p_up,
        'p_down': 1.0 - p_up,
        'source': 'chainlink-btc-usd-twap-60s',
    }
