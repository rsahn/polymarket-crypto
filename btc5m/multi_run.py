"""Paper runner for the crypto lead rule: age >= 120 s, lead >= 8 bp, ask <= 0.80, 15 $ stake."""
import argparse
import json
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from . import feeds, scout, trader
from .run import append_event, atomic
from .web import serve

SYMBOLS = ('BTC', 'ETH', 'SOL', 'XRP', 'DOGE', 'BNB', 'HYPE', 'ZEC')
STAKE = 15.0
AGE_MIN = 120.0
REMAIN_MIN = 8.0
LEAD_BPS = 8.0
LEAD_FADE_BPS = 2.5
LEAD_FADE_LOOKBACK = 60.0
MAX_ASK = 0.80
MIN_ASK = 0.05
MIN_PROB = 0.70
ETH_MIN_PROB = 0.93
MIN_EDGE = 0.05
SIGMA_FLOOR = 8e-5
MAX_TWAP_AGE = 30.0
MAX_OPEN = 5
MAX_SIDE_FILLS = 2
DAILY_LOSS_LIMIT = 75.0
START_CASH = 1000.0
RULE = {
    'age_min': AGE_MIN, 'remain_min': REMAIN_MIN, 'lead_bps': LEAD_BPS, 'max_ask': MAX_ASK,
    'min_ask': MIN_ASK, 'min_prob': MIN_PROB, 'eth_min_prob': ETH_MIN_PROB,
    'min_edge': MIN_EDGE, 'stake': STAKE,
    'daily_loss_limit': DAILY_LOSS_LIMIT, 'lead_fade_bps': LEAD_FADE_BPS,
    'lead_fade_lookback': LEAD_FADE_LOOKBACK, 'max_side_fills': MAX_SIDE_FILLS,
}

_markets = {}
_fill_lock = threading.Lock()


def slug_of(symbol, slot):
    return f'{symbol.lower()}-updown-5m-{int(slot)}'


def crypto_price(symbol, slot):
    url = (
        'https://polymarket.com/api/crypto/crypto-price?'
        + urllib.parse.urlencode({
            'symbol': symbol,
            'eventStartTime': feeds.iso(slot),
            'variant': 'fiveminute',
            'endDate': feeds.iso(slot + 300),
            'twapEnabled': 'true',
            'twapLookbackSeconds': '60',
        })
    )
    return feeds.get_json(url)


def price_history(symbol, slot):
    url = (
        'https://polymarket.com/api/crypto/price-history?'
        + urllib.parse.urlencode({
            'symbol': symbol,
            'eventStartTime': feeds.iso(slot - 120),
            'twapEnabled': 'true',
            'historySeed': 'true',
            'twapLookbackSeconds': '60',
            'variant': 'fiveminute',
            'endDate': feeds.iso(slot + 300),
        })
    )
    rows = feeds.get_json(url)
    points = []
    for row in rows or []:
        ts = float(row['timestamp']) / 1000.0
        value = float(row['value'])
        if value > 0:
            points.append((ts, value))
    points.sort()
    return points


def market(symbol, slot):
    key = (symbol, slot)
    hit = _markets.get(key)
    if hit and time.time() - hit[0] < 10:
        return hit[1]
    slug = slug_of(symbol, slot)
    rows = feeds.get_json(
        'https://gamma-api.polymarket.com/markets?' + urllib.parse.urlencode({'slug': slug})
    )
    if len(rows) != 1 or rows[0].get('slug') != slug:
        return None
    _markets[key] = (time.time(), rows[0])
    return rows[0]


def lead_at(points, beat, at):
    past = [point for point in points if point[0] <= at]
    if not past or not beat:
        return None
    return (past[-1][1] / beat - 1.0) * 10000.0


def signed_lead_fade(points, beat, now, side, lookback=LEAD_FADE_LOOKBACK):
    """Fade of the signed Chainlink lead over the lookback, using prints at or before now."""
    lead_now = lead_at(points, beat, now)
    lead_then = lead_at(points, beat, now - lookback)
    if lead_now is None or lead_then is None:
        return None
    sign = 1.0 if side == 'Up' else -1.0
    return sign * lead_then - sign * lead_now


def min_prob_for(symbol):
    return ETH_MIN_PROB if symbol == 'ETH' else MIN_PROB


def side_fills_in_slot(state, slot, side):
    return sum(
        1 for position in state.get('open') or []
        if position.get('slot') == slot and position.get('side') == side
    )


def allow_entry(state, stake):
    if state.get('halted'):
        return False, 'HALTED'
    if state['cash'] < stake:
        return False, 'CASH'
    if len(state['open']) >= MAX_OPEN:
        return False, 'MAX_OPEN'
    day = datetime.now().strftime('%Y-%m-%d')
    if state.get('daily_pnl', {}).get(day, 0.0) <= -DAILY_LOSS_LIMIT:
        return False, 'DAILY_LOSS'
    return True, 'OK'


def process(symbol, slot, now, state, directory, opens):
    key = f'{symbol}:{slot}'
    slug = slug_of(symbol, slot)
    row = {'symbol': symbol, 'slug': slug, 'age': now - slot, 'remaining': slot + 300 - now}
    if key in state['seen']:
        row['reason'] = 'ALREADY_IN'
        return row
    if now - slot < AGE_MIN - 5 or slot + 300 - now < REMAIN_MIN:
        row['reason'] = 'WINDOW'
        return row
    beat = opens.get(key)
    if beat is None:
        raw = crypto_price(symbol, slot).get('openPrice')
        beat = opens[key] = float(raw) if raw else None
    if not beat:
        row['reason'] = 'NO_BEAT'
        return row
    faults = price_history(symbol, slot)
    obs = scout.observe(slot, now, beat, faults, SIGMA_FLOOR)
    if obs is None:
        row['reason'] = 'WAITING_CHAINLINK'
        return row
    row.update({name: obs[name] for name in ('twap', 'price_to_beat', 'lead_bps', 'twap_age', 'p_up', 'p_down', 'sigma')})
    if obs['age'] < AGE_MIN or obs['remaining'] < REMAIN_MIN:
        row['reason'] = 'WINDOW'
        return row
    if obs['twap_age'] > MAX_TWAP_AGE:
        row['reason'] = 'STALE_TWAP'
        return row
    if abs(obs['lead_bps']) < LEAD_BPS:
        row['reason'] = 'LEAD'
        return row
    side = 'Up' if obs['lead_bps'] > 0 else 'Down'
    prob = obs['p_up'] if side == 'Up' else obs['p_down']
    row['side'] = side
    fade = signed_lead_fade(faults, beat, now, side)
    row['lead_fade_60'] = fade
    if fade is not None and fade >= LEAD_FADE_BPS:
        row['reason'] = 'LEAD_FADE'
        return row
    if prob < min_prob_for(symbol):
        row['reason'] = 'PROB'
        return row
    market_row = market(symbol, slot)
    if not market_row or market_row.get('closed') or not market_row.get('acceptingOrders'):
        row['reason'] = 'NO_MARKET'
        return row
    rate = feeds.fee_rate(market_row)
    token = feeds.outcomes(market_row).get(side)
    if not token:
        row['reason'] = 'NO_TOKEN'
        return row
    book = feeds.book(token)
    ask = trader.best_ask(book)
    row['ask'] = ask
    if ask is None or ask > MAX_ASK or ask < MIN_ASK:
        row['reason'] = 'ASK'
        return row
    edge = prob - trader.unit_cost(ask, rate)
    row['edge'] = edge
    if edge < MIN_EDGE:
        row['reason'] = 'EDGE'
        return row
    with _fill_lock:
        if side_fills_in_slot(state, slot, side) >= MAX_SIDE_FILLS:
            row['reason'] = 'SIDE_CAP'
            return row
        ok, reason = allow_entry(state, STAKE)
        if not ok:
            row['reason'] = reason
            return row
        fill = trader.paper_fill(book, STAKE, int(now * 1000), rate, MAX_ASK)
        if fill is None:
            row['reason'] = 'NO_FILL'
            return row
        position = {
            'crypto': symbol, 'slug': slug, 'slot': slot, 'side': side,
            'shares': fill['shares'], 'cost': fill['cost'], 'fees': fill['fees'],
            'entry_price': fill['entry_price'], 'ask': ask, 'prob': prob, 'edge': edge,
            'lead_bps': obs['lead_bps'], 'lead_fade_60': fade, 'fee_rate': rate, 'opened': now,
        }
        state['cash'] -= fill['cost']
        state['fills'] += 1
        state['seen'].append(key)
        state['open'].append(position)
        append_event(directory, {
            'kind': 'FILL', 'crypto': symbol, 'slug': slug, 'side': side,
            'ask': ask, 'prob': prob, 'edge': edge, 'lead_bps': obs['lead_bps'],
            'lead_fade_60': fade, **fill,
        })
    row['reason'] = 'FILLED'
    return row


def settle_open(directory, state):
    still = []
    now = time.time()
    for position in state['open']:
        if now < position['slot'] + 305:
            still.append(position)
            continue
        winner = None
        try:
            price = crypto_price(position['crypto'], position['slot'])
            if price.get('closePrice') and price.get('openPrice'):
                winner = 'Up' if float(price['closePrice']) >= float(price['openPrice']) else 'Down'
            if winner is None:
                winner = feeds.winner_from_market(feeds.closed_market(position['slug']))
        except Exception as exc:
            state['errors'] += 1
            append_event(directory, {'kind': 'ERROR', 'where': 'settle', 'crypto': position['crypto'], 'error': type(exc).__name__})
            still.append(position)
            continue
        if winner is None:
            still.append(position)
            continue
        payout = position['shares'] if winner == position['side'] else 0.0
        pnl = payout - position['cost']
        state['cash'] += payout
        state['realized_pnl'] += pnl
        state['settled'] += 1
        state['wins'] += int(pnl > 0)
        day = datetime.now().strftime('%Y-%m-%d')
        state['daily_pnl'][day] = state['daily_pnl'].get(day, 0.0) + pnl
        append_event(directory, {
            'kind': 'SETTLE', 'crypto': position['crypto'], 'slug': position['slug'],
            'side': position['side'], 'winner': winner, 'shares': position['shares'],
            'cost': position['cost'], 'payout': payout, 'pnl': pnl,
        })
    state['open'] = still


def cycle(directory, state, opens):
    now = time.time()
    slot = feeds.slot_now(now)
    rows = {}
    with ThreadPoolExecutor(max_workers=len(SYMBOLS)) as pool:
        pending = {symbol: pool.submit(process, symbol, slot, now, state, directory, opens) for symbol in SYMBOLS}
        for symbol, future in pending.items():
            try:
                rows[symbol] = future.result()
            except Exception as exc:
                state['errors'] += 1
                append_event(directory, {'kind': 'ERROR', 'where': 'cycle', 'crypto': symbol, 'error': f'{type(exc).__name__}: {exc}'})
                rows[symbol] = {'symbol': symbol, 'slug': slug_of(symbol, slot), 'reason': f'ERROR {type(exc).__name__}'}
    settle_open(directory, state)
    for key in [k for k in opens if k.split(':')[1] != str(slot)]:
        opens.pop(key, None)
    for key in [k for k in _markets if k[1] < slot - 300]:
        _markets.pop(key, None)
    primary = next((rows[s] for s in SYMBOLS if rows[s].get('twap') is not None), rows[SYMBOLS[0]])
    status = {
        'status': state['status'],
        'mode': 'paper',
        'heartbeat': time.time(),
        'deadline': state['deadline'],
        'slug': primary.get('slug'),
        'cash': state['cash'],
        'realized_pnl': state['realized_pnl'],
        'fills': state['fills'],
        'settled': state['settled'],
        'wins': state['wins'],
        'open': state['open'],
        'errors': state['errors'],
        'scout': primary,
        'signal': {'side': primary.get('side'), 'edge': primary.get('edge')} if primary.get('edge') is not None else None,
        'ask_up': primary.get('ask') if primary.get('side') == 'Up' else None,
        'ask_down': primary.get('ask') if primary.get('side') == 'Down' else None,
        'risk': primary.get('reason'),
        'cryptos': [rows[s] for s in SYMBOLS],
        'rule': RULE,
        'live_gate': 'paper only, no real orders',
    }
    atomic(Path(directory) / 'status.json', status)
    atomic(Path(directory) / 'state.json', state)
    return status


def terminal_line(status):
    brief = ' '.join(f"{row['symbol']}:{row.get('reason')}" for row in status.get('cryptos') or [])
    return (
        f"{datetime.now().strftime('%H:%M:%S')}  cash {status['cash']:.2f}  pnl {status['realized_pnl']:+.2f}  "
        f"fills {status['fills']}  settled {status['settled']}  {brief}"
    )


def run(directory, hours, port):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    feeds.install_dns()
    state_path = directory / 'state.json'
    if state_path.exists():
        state = json.loads(state_path.read_text(encoding='utf-8'))
        state['status'] = 'RUNNING'
    else:
        now = time.time()
        state = {
            'mode': 'paper', 'status': 'RUNNING', 'started': now, 'deadline': now + hours * 3600,
            'cash': START_CASH, 'realized_pnl': 0.0, 'open': [], 'seen': [], 'daily_pnl': {},
            'fills': 0, 'settled': 0, 'wins': 0, 'errors': 0, 'halted': False,
        }
    server = serve(directory, port)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    print(f'tableau http://127.0.0.1:{port}   papier seulement   fin dans {hours:g} h', flush=True)
    append_event(directory, {'kind': 'START', 'hours': hours, 'cash': state['cash'], 'rule': RULE})
    opens = {}
    try:
        while time.time() < state['deadline'] and not (directory / 'STOP').exists():
            started = time.time()
            try:
                status = cycle(directory, state, opens)
                print(terminal_line(status), flush=True)
            except Exception as exc:
                state['errors'] += 1
                append_event(directory, {'kind': 'ERROR', 'where': 'cycle', 'error': f'{type(exc).__name__}: {exc}'})
                print(f'{datetime.now().strftime("%H:%M:%S")}  erreur {type(exc).__name__}: {exc}', flush=True)
            delay = 4.0 - (time.time() - started)
            if delay > 0:
                time.sleep(delay)
    finally:
        state['status'] = 'STOPPED' if (directory / 'STOP').exists() else 'COMPLETE'
        atomic(directory / 'state.json', state)
        server.shutdown()
        print('arret', state['status'], 'pnl', round(state['realized_pnl'], 2), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--directory', default='runtime/btc5m_multi_paper_10h')
    parser.add_argument('--hours', type=float, default=10)
    parser.add_argument('--port', type=int, default=8765)
    args = parser.parse_args()
    run(args.directory, args.hours, args.port)


if __name__ == '__main__':
    main()
