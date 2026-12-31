import requests, time
from decimal import Decimal
from collections import deque

CRYPTOS = ['BTC', 'ETH', 'SOL', 'XRP', 'DOGE']
SYMBOLS = {c: f'{c}USDT' for c in CRYPTOS}
THRESHOLDS = {'BTC': 0.0006, 'ETH': 0.0007, 'SOL': 0.0008, 'XRP': 0.0009, 'DOGE': 0.0012}
LOOKBACK_MS = 120000; LONG_LOOKBACK_MS = 240000; SLOT_DURATION_MS = 300000
END_MS = int(time.time() * 1000); START_MS = END_MS - 24 * 3600 * 1000

def fetch_klines(symbol, limit=500):
    url = 'https://api.binance.com/api/v3/klines'
    r = requests.get(url, params={'symbol': symbol, 'interval': '1m', 'startTime': START_MS, 'endTime': END_MS, 'limit': limit})
    return r.json()

deduped = []
for crypto in CRYPTOS:
    symbol = SYMBOLS[crypto]; threshold = Decimal(str(THRESHOLDS[crypto]))
    klines = fetch_klines(symbol)
    if not klines or 'code' in klines: continue
    tick_window = deque(maxlen=4096)
    for k in klines:
        open_time = k[0]; close_price = Decimal(k[4])
        tick_window.append({'source_ms': open_time, 'receive_ms': open_time, 'price': close_price})
        sc = open_time - LOOKBACK_MS; lc = open_time - LONG_LOOKBACK_MS
        oldest = None; oldest_long = None
        for e in tick_window:
            ts = e['receive_ms']
            if ts < lc or ts >= open_time: continue
            if oldest_long is None or ts < oldest_long[1]: oldest_long = (e, ts)
            if ts >= sc and (oldest is None or ts < oldest[1]): oldest = (e, ts)
        if oldest is None or oldest_long is None: continue
        op = Decimal(str(oldest[0]['price'])); olp = Decimal(str(oldest_long[0]['price']))
        if op == 0 or olp == 0: continue
        sm = (close_price - op) / op; lm = (close_price - olp) / olp
        if (sm > 0) != (lm > 0): continue
        if abs(sm) <= threshold: continue
        if abs(lm) <= threshold / 2: continue
        slot_start = (open_time // SLOT_DURATION_MS) * SLOT_DURATION_MS
        deduped.append({'crypto': crypto, 'sm': float(sm), 'lm': float(lm), 'threshold': float(threshold),
                        'slot_start': slot_start, 'sp': float(close_price), 'klines': klines})

seen = set(); deduped2 = []
for s in deduped:
    sk = (s['crypto'], s['slot_start'])
    if sk not in seen: seen.add(sk); deduped2.append(s)

print('=' * 70)
print('  CONTRARIAN STRATEGY BACKTEST')
print('=' * 70)
print()
print('Rule 1: short >= 2x thr AND long >= 1.5x thr => TREND (follow direction)')
print('Rule 2: short >= 2x thr AND long < 1.0x thr  => REVERSAL (opposite direction)')
print('Rule 3: short >= 1.5x thr AND long >= 2x thr => LONG_TREND (follow long)')
print('Rule 4: Everything else => SKIP (noise)')
print()

w = 0; l = 0; skipped = 0
details = []
for s in deduped2:
    thr = s['threshold']
    abs_sm = abs(s['sm']); abs_lm = abs(s['lm'])
    sm_dir = 1 if s['sm'] > 0 else -1
    lm_dir = 1 if s['lm'] > 0 else -1
    
    trade = None
    
    if abs_sm >= thr * 2.0 and abs_lm >= thr * 1.5:
        trade = 'BUY' if sm_dir > 0 else 'SELL'
        reason = 'TREND'
    elif abs_sm >= thr * 2.0 and abs_lm < thr * 1.0:
        trade = 'SELL' if sm_dir > 0 else 'BUY'
        reason = 'REVERSAL'
    elif abs_sm >= thr * 1.5 and abs_lm >= thr * 2.0:
        trade = 'BUY' if lm_dir > 0 else 'SELL'
        reason = 'LONG_TREND'
    else:
        skipped += 1
        continue
    
    klines = s['klines']
    slot_end = s['slot_start'] + SLOT_DURATION_MS
    res_k = None
    for k in klines:
        if k[0] >= slot_end: res_k = k; break
    if res_k is None: res_k = klines[-1]
    actual_move = (float(res_k[1]) - s['sp']) / s['sp'] * 100
    thresh_pct = thr * 100
    
    win = (trade == 'BUY' and actual_move > thresh_pct) or (trade == 'SELL' and actual_move < -thresh_pct)
    if win: w += 1
    else: l += 1
    details.append({'crypto': s['crypto'], 'reason': reason, 'trade': trade,
                    'sm': s['sm']*100, 'lm': s['lm']*100, 'actual': actual_move, 'win': win})

pnl = w * 8 - l * 8
wr = w/(w+l)*100 if (w+l) > 0 else 0
print(f'TOTAL: {w+l} trades | {w} wins | {l} losses | {wr:.1f}% WR | PnL: ${pnl:+6.0f}')
print(f'Skipped: {skipped} signals (noise)')
print()

for reason in ['TREND', 'REVERSAL', 'LONG_TREND']:
    rt = [d for d in details if d['reason'] == reason]
    rw = sum(1 for d in rt if d['win'])
    if rt:
        rwr = rw/len(rt)*100
        print(f'{reason:12s}: {len(rt):3d} trades | {rw:3d} wins | {rwr:5.1f}% WR | PnL: ${rw*8 - (len(rt)-rw)*8:+6.0f}')

print()
print('Sample trades:')
for d in details[-15:]:
    em = 'WIN' if d['win'] else 'LOSS'
    c = d['crypto']
    r = d['reason']
    t = d['trade']
    print(f'  {c:4s} {r:12s} {t:4s} sm={d["sm"]:+.3f}% lm={d["lm"]:+.3f}% actual={d["actual"]:+.3f}% -> {em}')
