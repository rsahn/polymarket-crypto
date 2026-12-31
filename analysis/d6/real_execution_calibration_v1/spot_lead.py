"""Does the Binance spot already know the 5m Up/Down winner while the book is still cheap?

Offline: join book snapshots with spot ticks (or Binance 1m candles) and the
Gamma resolution. Live: print the same comparison on the current slots, no orders.
"""
import argparse
import json
import time
from pathlib import Path

from . import book_replay as br
from . import paper_24h as paper
from . import public_dns
from . import spot_lag as lag

FEE = {'BTC': 0.05, 'ETH': 0.01, 'SOL': 0.01, 'XRP': 0.01, 'DOGE': 0.01}
CRYPTOS = ('BTC', 'ETH', 'SOL', 'XRP', 'DOGE')


def best_ask(book):
    asks = book.get('asks') or []
    if not asks:
        return None, 0.0
    price, size = asks[0][0], asks[0][1]
    return float(price), float(size)


def fee_per_share(crypto, price):
    return FEE.get(crypto, 0.07) * price * (1 - price)


def load_spot(directory):
    return lag.load_ticks(directory)


def binance_klines(symbol, interval, start_ms, end_ms):
    rows = []
    cursor = start_ms
    while cursor < end_ms:
        batch = paper.get(
            'https://api.binance.com/api/v3/klines',
            symbol=symbol, interval=interval, startTime=cursor, endTime=end_ms, limit=1000,
        )
        if not batch:
            break
        rows.extend(batch)
        nxt = int(batch[-1][0]) + 1
        if nxt <= cursor:
            break
        cursor = nxt
        if len(batch) < 1000:
            break
    return rows


def candle_winner(rows_5m):
    """slot_open_ms -> (open, close, 'Up'|'Down')."""
    out = {}
    for row in rows_5m:
        open_ms = int(row[0])
        open_px, close_px = float(row[1]), float(row[4])
        if open_px <= 0:
            continue
        out[open_ms // 1000] = (open_px, close_px, 'Up' if close_px >= open_px else 'Down')
    return out


def price_fresh(series, ts, max_age=20):
    if not series:
        return None
    import bisect
    i = bisect.bisect_right(series, (ts, float('inf'))) - 1
    if i < 0:
        return None
    at, value = series[i]
    if ts - at > max_age:
        return None
    return value


def minute_price(rows_1m, ts):
    """Close of the last 1m candle fully finished before ts. No future close."""
    target = int(ts) // 60 * 60 * 1000
    best = None
    for row in rows_1m:
        if int(row[0]) < target:
            best = float(row[4])
        else:
            break
    return best


def summarize(trades):
    if not trades:
        return {'n': 0}
    wins = sum(1 for t in trades if t['win'])
    pnl = sum(t['pnl'] for t in trades)
    cost = sum(t['cost'] for t in trades)
    return {
        'n': len(trades),
        'wins': wins,
        'hit': round(wins / len(trades), 4),
        'pnl': round(pnl, 2),
        'cost': round(cost, 2),
        'ev': round(pnl / len(trades), 4),
        'roi': round(pnl / cost, 4) if cost else None,
    }


def collect(samples, spot, candles, resolutions, age_min, age_max, move_bps, max_ask):
    """One decision per market: last snapshot inside the age window."""
    chosen = {}
    for sample in samples:
        age = sample.get('age')
        if age is None or not age_min <= age <= age_max:
            continue
        crypto = sample['crypto']
        slot = int(sample['slot'])
        key = (crypto, slot)
        prev = chosen.get(key)
        if prev is None or sample['age'] > prev['age']:
            chosen[key] = sample
    trades = []
    known = 0
    for (crypto, slot), sample in chosen.items():
        slug = f'{crypto.lower()}-updown-5m-{slot}'
        winner = resolutions.get(slug)
        candle = candles.get(crypto, {}).get(slot)
        if winner is None and candle is not None:
            winner = candle[2]
        if winner is None:
            continue
        known += 1
        series = (spot or {}).get(crypto)
        when = sample.get('fetched', sample['at'])
        spot_now = price_fresh(series, when) if series else None
        open_px = candle[0] if candle else price_fresh(series, slot + 5, max_age=30)
        if spot_now is None or not open_px:
            px = minute_price(candles.get(crypto + '_1m', []), sample.get('fetched', sample['at']))
            if px is None or not open_px:
                continue
            spot_now = px
        move = (spot_now / open_px - 1) * 10000
        if abs(move) < move_bps:
            continue
        side = 'Up' if move >= 0 else 'Down'
        book = (sample.get('books') or {}).get(side) or {}
        ask, size = best_ask(book)
        if ask is None or ask > max_ask or ask < 0.02 or ask >= 1:
            continue
        fee = fee_per_share(crypto, ask)
        unit = ask + fee
        shares = 1.0 / unit
        win = side == winner
        trades.append({
            'slug': slug, 'age': sample['age'], 'side': side, 'ask': ask, 'size': size,
            'move_bps': round(move, 2), 'winner': winner, 'win': win,
            'cost': 1.0, 'pnl': shares - 1.0 if win else -1.0,
        })
    return trades, known, len(chosen)


def offline(args):
    public_dns.install()
    samples = br.load_samples(args.books)
    spot = load_spot(args.spot) if Path(args.spot, 'ticks.jsonl').exists() else {}
    resolutions = {}
    path = Path(args.books) / 'resolutions.json'
    if path.exists():
        resolutions = json.loads(path.read_text(encoding='utf-8'))
    slots = sorted({int(s['slot']) for s in samples if s.get('slot')})
    if not slots:
        print('aucun carnet')
        return
    start_ms = slots[0] * 1000
    end_ms = (slots[-1] + 300) * 1000
    candles = {}
    for crypto in CRYPTOS:
        rows = binance_klines(crypto + 'USDT', '5m', start_ms, end_ms)
        candles[crypto] = candle_winner(rows)
        candles[crypto + '_1m'] = binance_klines(crypto + 'USDT', '1m', start_ms, end_ms)
        print(f'{crypto}: {len(candles[crypto])} bougies 5m, {len(candles[crypto + "_1m"])} bougies 1m')
    agree = total = 0
    for slug, winner in resolutions.items():
        parts = slug.split('-')
        if len(parts) < 4:
            continue
        crypto, slot = parts[0].upper(), int(parts[-1])
        candle = candles.get(crypto, {}).get(slot)
        if not candle:
            continue
        total += 1
        agree += int(candle[2] == winner)
    if total:
        print(f'oracle Binance vs Gamma: {agree}/{total} = {agree / total:.3f}')
    print(f'carnets: {len(samples)}  slots: {slots[0]} -> {slots[-1]}  resolutions cache: {len(resolutions)}')
    windows = [(180, 240), (240, 270), (270, 295)]
    moves = [0, 5, 10, 20]
    asks = [0.80, 0.90, 0.97, 0.99]
    for age_min, age_max in windows:
        print(f'\nfenetre {age_min}-{age_max}s')
        for move in moves:
            for cap in asks:
                trades, known, markets = collect(
                    samples, spot, candles, resolutions, age_min, age_max, move, cap,
                )
                stats = summarize(trades)
                if stats['n'] == 0:
                    continue
                span_days = max((slots[-1] - slots[0]) / 86400, 1 / 24)
                per_day = stats['pnl'] / span_days
                quote = sorted(t['ask'] for t in trades)
                med = quote[len(quote) // 2]
                depth = sum(min(1.0, t['size'] * t['ask'] * 0.25) * (t['pnl'] / t['cost']) for t in trades)
                bands = {}
                for t in trades:
                    band = round(min(t['ask'], 0.99) * 10) / 10
                    bands.setdefault(band, []).append(t)
                band_s = ' '.join(
                    f"{b:.1f}:{summarize(v)['n']}@{summarize(v)['hit']:.2f}"
                    for b, v in sorted(bands.items())
                )
                print(
                    f"  move>={move:2d}bp ask<={cap:.2f}  n={stats['n']:4d} hit={stats['hit']:.3f} "
                    f"ask~{med:.2f} ev/$1={stats['ev']:+.4f} roi={stats['roi']:+.3f} "
                    f"~{per_day:+.0f}$/j a 1$  ~{depth / span_days:+.0f}$/j profondeur"
                )
                print(f"    bandes {band_s}")


def live(args):
    public_dns.install()
    deadline = time.time() + args.seconds
    print(f'observation reelle {args.seconds:.0f}s, aucun ordre')
    seen = set()
    while time.time() < deadline:
        now = time.time()
        slot = int(now) // 300 * 300
        age = now - slot
        try:
            symbols = json.dumps([c + 'USDT' for c in CRYPTOS], separators=(',', ':'))
            rows = paper.get('https://api.binance.com/api/v3/ticker/price', symbols=symbols)
            spot = {r['symbol'][:-4]: float(r['price']) for r in rows}
            opens = {}
            for crypto in CRYPTOS:
                k = paper.get(
                    'https://api.binance.com/api/v3/klines',
                    symbol=crypto + 'USDT', interval='5m', startTime=slot * 1000, limit=1,
                )
                if k:
                    opens[crypto] = float(k[0][1])
        except Exception as exc:
            print(f'  spot erreur {type(exc).__name__}: {exc}')
            time.sleep(args.poll)
            continue
        line = [f't+{age:5.1f}s']
        for crypto in CRYPTOS:
            if crypto not in spot or crypto not in opens or opens[crypto] <= 0:
                continue
            move = (spot[crypto] / opens[crypto] - 1) * 10000
            side = 'Up' if move >= 0 else 'Down'
            ask = None
            try:
                slug = f'{crypto.lower()}-updown-5m-{slot}'
                markets = paper.get('https://gamma-api.polymarket.com/markets', slug=slug)
                if len(markets) == 1 and markets[0].get('acceptingOrders'):
                    labels = paper.array(markets[0]['outcomes'])
                    tokens = paper.array(markets[0]['clobTokenIds'])
                    token = dict(zip(labels, tokens)).get(side)
                    if token:
                        book = paper.get('https://clob.polymarket.com/book', token_id=token)
                        asks = book.get('asks') or []
                        if asks:
                            ask = min(float(a['price']) for a in asks)
            except Exception:
                ask = None
            flag = ''
            if ask is not None and age >= 240 and abs(move) >= 8 and ask <= 0.90:
                flag = ' OPPORTUNITE'
                seen.add((slot, crypto, side))
            ask_s = f'{ask:.3f}' if ask is not None else '  -  '
            line.append(f'{crypto} {side} {move:+6.1f}bp ask={ask_s}{flag}')
        print(' | '.join(line))
        time.sleep(args.poll)
    print(f'opportunites (age>=240, |move|>=8bp, ask<=0.90): {len(seen)}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mode', choices=('offline', 'live'), default='offline')
    parser.add_argument('--books', default='runtime/book_funnel_3')
    parser.add_argument('--spot', default='runtime/spot_funnel')
    parser.add_argument('--seconds', type=float, default=330)
    parser.add_argument('--poll', type=float, default=8)
    args = parser.parse_args()
    if args.mode == 'live':
        live(args)
    else:
        offline(args)


if __name__ == '__main__':
    main()
