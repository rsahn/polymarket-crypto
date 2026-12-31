"""Builder: one-second paper loop, terminal line, and the live dashboard.

Paper only. Real orders stay locked until seven profitable days, and this
runner refuses --mode live even after that until a later explicit unlock.
"""
import argparse
import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from . import feeds, risk, scout, trader
from .web import serve

START_CASH = 1000.0


def atomic(path, value):
    path = Path(path)
    tmp = path.with_suffix('.tmp')
    with tmp.open('w', encoding='utf-8') as stream:
        json.dump(value, stream, indent=2, allow_nan=False)
        stream.flush()
        os.fsync(stream.fileno())
    for attempt in range(20):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if attempt == 19:
                raise
            time.sleep(0.05 * (attempt + 1))


def new_state(hours):
    now = time.time()
    return {
        'mode': 'paper',
        'status': 'RUNNING',
        'started': now,
        'deadline': now + hours * 3600,
        'cash': START_CASH,
        'realized_pnl': 0.0,
        'open': [],
        'seen': [],
        'daily_pnl': {},
        'fills': 0,
        'settled': 0,
        'wins': 0,
        'errors': 0,
        'halted': False,
        'live_unlocked': False,
    }


def append_event(directory, row):
    row = dict(row)
    row.setdefault('at', time.time())
    with (Path(directory) / 'events.jsonl').open('a', encoding='utf-8') as stream:
        stream.write(json.dumps(row, allow_nan=False) + '\n')


def settle_open(directory, state):
    still = []
    for position in state['open']:
        if time.time() < position['slot'] + 305:
            still.append(position)
            continue
        winner = None
        try:
            price = feeds.crypto_price(position['slot'])
            if price.get('closePrice') and price.get('openPrice'):
                winner = 'Up' if float(price['closePrice']) >= float(price['openPrice']) else 'Down'
            if winner is None:
                winner = feeds.winner_from_market(feeds.closed_market(position['slug']))
        except Exception as exc:
            state['errors'] += 1
            append_event(directory, {'kind': 'ERROR', 'where': 'settle', 'error': type(exc).__name__})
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
        day = risk.local_day()
        state['daily_pnl'][day] = state['daily_pnl'].get(day, 0.0) + pnl
        append_event(directory, {
            'kind': 'SETTLE', 'slug': position['slug'], 'side': position['side'],
            'winner': winner, 'shares': position['shares'], 'cost': position['cost'],
            'payout': payout, 'pnl': pnl,
        })
    state['open'] = still


_market_cache = {'slot': None, 'market': None}


def current_market(slot):
    if _market_cache['slot'] == slot and _market_cache['market'] is not None:
        return _market_cache['market']
    market = feeds.market(slot)
    _market_cache['slot'] = slot
    _market_cache['market'] = market
    return market


def cycle(directory, state):
    now = time.time()
    slot = feeds.slot_now(now)
    slug = feeds.slug_for(slot)
    with ThreadPoolExecutor(max_workers=4) as pool:
        price_f = pool.submit(feeds.crypto_price, slot)
        history_f = pool.submit(feeds.price_history, slot)
        market_f = pool.submit(feeds.market, slot)
        sigma_f = pool.submit(feeds.spot_sigma)
        price = price_f.result()
        points = history_f.result()
        market = market_f.result()
        spot_sigma = sigma_f.result()
    beat = price.get('openPrice')
    observation = scout.observe(slot, time.time(), float(beat) if beat else None, points, spot_sigma)
    books = {}
    asks = {'Up': None, 'Down': None}
    rate = 0.05
    signal = None
    reason = 'NO_MARKET'
    if market and market.get('acceptingOrders') and not market.get('closed'):
        tokens = feeds.outcomes(market)
        rate = feeds.fee_rate(market)
        with ThreadPoolExecutor(max_workers=2) as pool:
            pending = {side: pool.submit(feeds.book, token) for side, token in tokens.items()}
            for side, future in pending.items():
                books[side] = future.result()
                asks[side] = trader.best_ask(books[side])
        signal = trader.signal(observation, books, rate)
        ok, reason = risk.allow_entry(state, observation, trader.STAKE)
        if signal and ok and slug not in state['seen']:
            fill = trader.paper_fill(books[signal['side']], trader.STAKE, int(now * 1000), rate)
            if fill is None:
                reason = 'NO_FILL'
                append_event(directory, {'kind': 'SKIP', 'slug': slug, 'side': signal['side'], 'reason': reason})
            else:
                state['cash'] -= fill['cost']
                state['fills'] += 1
                state['seen'].append(slug)
                position = {
                    'slug': slug, 'slot': slot, 'side': signal['side'],
                    'shares': fill['shares'], 'cost': fill['cost'],
                    'entry_price': fill['entry_price'], 'edge': signal['edge'],
                }
                state['open'].append(position)
                append_event(directory, {
                    'kind': 'FILL', 'slug': slug, 'side': signal['side'],
                    'ask': signal['ask'], 'prob': signal['prob'], 'edge': signal['edge'],
                    **fill,
                })
                reason = 'FILLED'
        elif signal and not ok:
            append_event(directory, {'kind': 'SKIP', 'slug': slug, 'side': signal['side'], 'reason': reason})
        elif slug in state['seen']:
            reason = 'ALREADY_IN'
        elif observation is None:
            reason = 'WAITING_CHAINLINK'
        else:
            reason = 'NO_EDGE'
    settle_open(directory, state)
    status = {
        'status': state['status'],
        'mode': 'paper',
        'heartbeat': time.time(),
        'deadline': state['deadline'],
        'slug': slug,
        'cash': state['cash'],
        'realized_pnl': state['realized_pnl'],
        'fills': state['fills'],
        'settled': state['settled'],
        'wins': state['wins'],
        'open': state['open'],
        'errors': state['errors'],
        'scout': observation,
        'signal': signal,
        'ask_up': asks['Up'],
        'ask_down': asks['Down'],
        'risk': reason,
        'live_gate': risk.live_gate(state)[1],
        'fee_rate': rate,
    }
    atomic(Path(directory) / 'status.json', status)
    atomic(Path(directory) / 'state.json', state)
    return status


def terminal_line(status):
    scout_row = status.get('scout') or {}
    signal = status.get('signal')
    signal_s = '—'
    if signal:
        signal_s = f"{signal['side']} edge {signal['edge']*100:.1f}"
    twap = scout_row.get('twap')
    beat = scout_row.get('price_to_beat')
    p_up = scout_row.get('p_up')
    return (
        f"{datetime.now().strftime('%H:%M:%S')}  {status.get('slug')}  "
        f"TWAP {twap:.2f} / beat {beat:.2f}  " if twap and beat else
        f"{datetime.now().strftime('%H:%M:%S')}  {status.get('slug')}  TWAP —  "
    ) + (
        f"P(up) {p_up*100:.1f}%  " if p_up is not None else "P(up) —  "
    ) + (
        f"ask {status.get('ask_up')}/{status.get('ask_down')}  "
        f"sig {signal_s}  cash {status['cash']:.2f}  pnl {status['realized_pnl']:+.2f}  "
        f"{status.get('risk')}"
    )


def maybe_morning_review(directory, state):
    marker = Path(directory) / 'risk' / 'last_review.txt'
    today = risk.local_day()
    hour = datetime.now().hour
    if hour < 8:
        return
    if marker.exists() and marker.read_text(encoding='utf-8').strip() == today:
        return
    risk.morning_review(directory, state)
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(today, encoding='utf-8')


def run(directory, hours, port):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    feeds.install_dns()
    state_path = directory / 'state.json'
    if state_path.exists():
        state = json.loads(state_path.read_text(encoding='utf-8'))
        state['status'] = 'RUNNING'
    else:
        state = new_state(hours)
    server = serve(directory, port)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    print(f'tableau http://127.0.0.1:{port}   papier seulement   fin dans {hours:g} h')
    append_event(directory, {'kind': 'START', 'hours': hours, 'cash': state['cash']})
    try:
        while time.time() < state['deadline'] and not (directory / 'STOP').exists():
            started = time.time()
            try:
                maybe_morning_review(directory, state)
                status = cycle(directory, state)
                print(terminal_line(status), flush=True)
            except Exception as exc:
                state['errors'] += 1
                append_event(directory, {'kind': 'ERROR', 'where': 'cycle', 'error': f'{type(exc).__name__}: {exc}'})
                print(f'{datetime.now().strftime("%H:%M:%S")}  erreur {type(exc).__name__}: {exc}', flush=True)
            delay = 2.0 - (time.time() - started)
            if delay > 0:
                time.sleep(delay)
    finally:
        state['status'] = 'STOPPED' if (directory / 'STOP').exists() else 'COMPLETE'
        atomic(directory / 'state.json', state)
        server.shutdown()
        print('arrêt', state['status'], 'pnl', round(state['realized_pnl'], 2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--directory', default='runtime/btc5m_paper_24h')
    parser.add_argument('--hours', type=float, default=24)
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--mode', choices=('paper', 'live'), default='paper')
    args = parser.parse_args()
    if args.mode == 'live':
        raise SystemExit('LIVE_LOCKED: une semaine de gains papier est exigée, et ce lanceur reste en papier.')
    run(args.directory, args.hours, args.port)


if __name__ == '__main__':
    main()
