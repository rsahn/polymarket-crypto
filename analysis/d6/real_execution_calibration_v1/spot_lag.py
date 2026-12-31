"""Lag study: does the Polymarket 5m book follow the Binance spot price, and with what delay?

Reads runtime/spot_funnel/ticks.jsonl (1 s spot prices) and the book samples of a
book_funnel directory, then correlates the book mid for Up with the spot return since
slot start measured at t - lag, for several lags.
Run: python -m analysis.d6.real_execution_calibration_v1.spot_lag [--books runtime/book_funnel_3]
"""
import argparse
import bisect
import json
import math
from pathlib import Path

from . import book_replay as br


def load_ticks(directory):
    ticks = {}
    path = Path(directory) / 'ticks.jsonl'
    for line in path.read_text(encoding='utf-8').splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        for crypto, value in (row.get('prices') or {}).items():
            ticks.setdefault(crypto, []).append((row['at'], value))
    for crypto in ticks:
        ticks[crypto].sort()
    return ticks


def price_at(series, ts):
    i = bisect.bisect_right(series, (ts, float('inf'))) - 1
    return series[i][1] if i >= 0 else None


def corr(xs, ys):
    n = len(xs)
    if n < 3:
        return None
    mx, my = sum(xs) / n, sum(ys) / n
    sx = math.sqrt(sum((x - mx) ** 2 for x in xs))
    sy = math.sqrt(sum((y - my) ** 2 for y in ys))
    if sx == 0 or sy == 0:
        return None
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / (sx * sy)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--spot', default='runtime/spot_funnel')
    parser.add_argument('--books', default='runtime/book_funnel_3')
    parser.add_argument('--lags', default='0,2,5,10,15,20,30,45,60')
    args = parser.parse_args()
    ticks = load_ticks(args.spot)
    samples = br.load_samples(args.books)
    first_tick = min(t[0][0] for t in ticks.values() if t)
    rows = []
    for x in samples:
        crypto = x['crypto']
        if crypto not in ticks or x['fetched'] < first_tick + 1:
            continue
        book = {}
        for side in ('Up', 'Down'):
            b = x['books'].get(side) or {}
            asks = [float(p) for p, _ in (b.get('asks') or [])]
            bids = [float(p) for p, _ in (b.get('bids') or [])]
            if not asks or not bids:
                book = None
                break
            book[side] = (min(asks), max(bids))
        if not book:
            continue
        mid_up = (book['Up'][0] + book['Up'][1]) / 2
        slot_price = price_at(ticks[crypto], x['slot'])
        if not slot_price:
            continue
        rows.append((x, mid_up, slot_price, crypto))
    print(f'echantillons exploitables : {len(rows)}')
    if not rows:
        return
    lags = [int(v) for v in args.lags.split(',')]
    out = {}
    for lag in lags:
        xs, ys = [], []
        for x, mid_up, slot_price, crypto in rows:
            p = price_at(ticks[crypto], x['at'] - lag)
            if not p or p <= 0:
                continue
            xs.append(math.log(p / slot_price))
            ys.append(mid_up)
        value = corr(xs, ys)
        out[lag] = value
        print(f'  lag {lag:3d} s : n={len(xs):4d} corr(midUp, retour spot depuis debut slot) = {value:+.3f}' if value is not None else f'  lag {lag:3d} s : n={len(xs)}')
    best = max((v, k) for k, v in out.items() if v is not None)
    print(f'meilleur lag : {best[1]} s (corr {best[0]:+.3f})')
    xs, ys = [], []
    for x, mid_up, slot_price, crypto in rows:
        p = price_at(ticks[crypto], x['at'])
        if p and p > 0:
            xs.append(math.log(p / slot_price)); ys.append(mid_up)
    print('corr contemporaine : %+.3f' % corr(xs, ys))


if __name__ == '__main__':
    main()
