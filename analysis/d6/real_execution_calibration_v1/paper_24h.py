"""Public-data-only forward experiment. No wallet, signing or order API.

Two frozen hypotheses, equal independent paper budgets. REST sampling is deliberate:
this measures minute momentum, not a low-latency execution advantage.
"""
import argparse
import hashlib
import json
import math
import os
import shutil
from pathlib import Path
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from . import public_dns as dns
from .inventory_policy import POLICY, eligible, inventory, risk

CRYPTOS = {'BTC': .0006, 'ETH': .0007, 'SOL': .0008, 'XRP': .0009, 'DOGE': .0012}
STRATEGIES = ('dual_momentum', 'dual_contrarian', 'inventory_pairing', 'no_trade')
CONFIG = {'cash': 1000., 'budget': 10., 'max_open': 5, 'loss_limit': 50.,
          'min_price': .15, 'max_price': .75, 'slippage': .005,
          'fee_rate_stress': .07, 'depth_fraction': .25, 'poll_seconds': 15,
          'entry_age_min': 60, 'entry_age_max': 240}
# The exchange clock (CLOB book timestamps) runs ~0.6 s ahead of this host's clock;
# a fresh book can then be stamped slightly after the local read time.
CLOCK_SKEW_MS = 2000
# Taker fee schedules read from Gamma (BTC 5m 0.05, other cryptos 0.01) are scaled by this
# margin and capped at the stress coefficient, so the stress default stays an upper bound.
FEE_MARGIN = 1.5


def get(url, **params):
    dns.install()
    if params:
        url += '?' + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={'User-Agent': 'PolymarketPaperResearch/1.0'})
    with urllib.request.urlopen(req, timeout=8) as response:
        return json.load(response)


def array(value):
    return json.loads(value) if isinstance(value, str) else value


def market_fee_rate(market):
    """Fee coefficient for this market: feeSchedule.rate * FEE_MARGIN, capped at the stress rate."""
    schedule = market.get('feeSchedule') if isinstance(market, dict) else None
    try:
        if isinstance(schedule, str):
            schedule = json.loads(schedule)
        rate = float(schedule['rate'])
    except (TypeError, ValueError, KeyError):
        return CONFIG['fee_rate_stress']
    if not math.isfinite(rate) or not 0 <= rate <= 1:
        return CONFIG['fee_rate_stress']
    return min(CONFIG['fee_rate_stress'], rate * FEE_MARGIN)


def signal(klines, now_ms, threshold):
    rows = sorted((k for k in klines if int(k[6]) < now_ms), key=lambda k: k[0])
    if len(rows) < 5 or now_ms - int(rows[-1][6]) > 75000:
        return None
    rows = rows[-5:]
    if any(int(b[0]) - int(a[0]) != 60000 for a, b in zip(rows, rows[1:])):
        return None
    prices = [float(k[4]) for k in rows]
    if any(not math.isfinite(p) or p <= 0 for p in prices):
        return None
    short, long = prices[-1] / prices[-3] - 1, prices[-1] / prices[-5] - 1
    if short * long <= 0 or abs(short) < threshold or abs(long) < threshold / 2:
        return None
    return 'Up' if short > 0 else 'Down'


def fill(book, budget, now_ms, shares_limit=None, max_unit_cost=None, fee_rate=None):
    """Consume at most 25% of observed asks; charge adverse slippage and stress fees."""
    skew = int(now_ms) - int(book.get('timestamp', 0))
    if not math.isfinite(budget) or budget <= 0 or not -CLOCK_SKEW_MS <= skew <= 10000:
        return None
    fee_rate = CONFIG['fee_rate_stress'] if fee_rate is None else fee_rate
    asks = sorted((float(x['price']), float(x['size'])) for x in book.get('asks', []))
    bids = sorted((float(x['price']), float(x['size'])) for x in book.get('bids', []))
    if not asks or not bids or asks[0][0] <= bids[-1][0] or asks[0][0] - bids[-1][0] > .05:
        return None
    if (any(not math.isfinite(p*q) or not 0 < p < 1 or q <= 0 for p, q in asks + bids)
            or len({p for p,q in asks}) != len(asks) or len({p for p,q in bids}) != len(bids)):
        return None
    if shares_limit is not None and (not math.isfinite(shares_limit) or shares_limit <= 0):
        return None
    shares = cost = fees = 0.
    for raw, size in asks:
        price = raw + CONFIG['slippage']
        if not CONFIG['min_price'] <= price <= CONFIG['max_price']:
            break
        fee = fee_rate * price * (1 - price)
        if max_unit_cost is not None and price+fee > max_unit_cost:
            break
        quantity = min(size * CONFIG['depth_fraction'], (budget - cost) / (price + fee))
        if shares_limit is not None:
            quantity = min(quantity, shares_limit-shares)
        if quantity <= 0:
            break
        shares += quantity
        fees += quantity * fee
        cost += quantity * (price + fee)
    if (shares_limit is None and cost < budget * .95) or (shares_limit is not None and shares < shares_limit-1e-8):
        return None
    if shares < float(book.get('min_order_size', 0)) or shares <= 0:
        return None
    return {'shares': shares, 'cost': cost, 'fees': fees, 'entry_price': (cost-fees)/shares}


def payout(market, condition, outcome):
    if market.get('conditionId') != condition or market.get('closed') is not True:
        return None
    labels = array(market.get('outcomes', []))
    prices = [float(p) for p in array(market.get('outcomePrices', []))]
    if sorted(prices) != [0., 1.] or set(labels) != {'Up', 'Down'} or len(labels) != 2 or outcome not in labels:
        return None
    return prices[labels.index(outcome)]


def new_state(hours):
    now = time.time()
    return {'version': 2, 'mode': 'PAPER_ONLY', 'started': now, 'deadline': now + hours*3600,
            'config': dict(CONFIG), 'inventory_policy': dict(POLICY),
            'status': 'RUNNING', 'cycles': 0, 'errors': 0, 'observations': 0,
            'book_samples': 0, 'max_cycle_gap': 0.,
            'portfolios': {s: {'cash': CONFIG['cash'], 'positions': [], 'seen': [],
                               'peak': CONFIG['cash'], 'max_drawdown': 0., 'halted': False}
                           for s in STRATEGIES}}


def stats(portfolio):
    positions = portfolio['positions']
    closed = [p for p in positions if 'pnl' in p]
    opened = [p for p in positions if 'pnl' not in p]
    pnl = sum(p['pnl'] for p in closed)
    markets = {}
    for pos in opened:
        markets.setdefault(pos.get('condition', 'unknown'), []).append(pos)
    inventories = [inventory(trades) for trades in markets.values()]
    paired_floor = sum(i['paired_shares'] for i in inventories)
    return {'cash': portfolio['cash'], 'realized_pnl': pnl,
            'open_cost': sum(p['cost'] for p in opened),
            'equity_at_cost': portfolio['cash'] + sum(p['cost'] for p in opened),
            'worst_case_equity': portfolio['cash']+paired_floor,
            'open_risk': sum(i['worst_case_loss'] for i in inventories),
            'paired_profit_floor': sum(i['paired_profit_floor'] for i in inventories),
            'unpaired_cost': sum(i['unpaired_cost'] for i in inventories),
            'trades': len(positions), 'closed': len(closed), 'pending': len(opened),
            'wins': sum(p['pnl'] > 0 for p in closed),
            'fees': sum(p['fees'] for p in positions),
            'max_drawdown_realized': portfolio['max_drawdown'], 'halted': portfolio['halted']}


def settle(portfolio, market):
    changed = False
    for pos in portfolio['positions']:
        if 'pnl' in pos:
            continue
        result = payout(market, pos['condition'], pos['outcome'])
        if result is None:
            continue
        proceeds = pos['shares'] * result
        pos.update(pnl=proceeds-pos['cost'], resolved=time.time(), payout=result)
        portfolio['cash'] += proceeds
        changed = True
    # Apply both legs atomically: intermediate leg order must not create drawdown.
    if changed:
        equity = stats(portfolio)['equity_at_cost']
        portfolio['peak'] = max(portfolio['peak'], equity)
        portfolio['max_drawdown'] = max(portfolio['max_drawdown'], portfolio['peak']-equity)
        if portfolio['max_drawdown'] >= CONFIG['loss_limit']:
            portfolio['halted'] = True


def atomic(path, value):
    tmp = path.with_suffix('.tmp')
    with tmp.open('w', encoding='utf-8') as stream:
        json.dump(value, stream, indent=2, allow_nan=False)
        stream.flush()
        os.fsync(stream.fileno())
    # Windows sync/indexers briefly lock the target; retry the replace instead of
    # failing the 24h run (observed 2026-12-25 on report.json).
    for attempt in range(20):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if attempt == 19:
                raise
            time.sleep(0.05 * (attempt + 1))


def state_digest(state):
    return hashlib.sha256(json.dumps(state, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def check_accounting(state):
    for portfolio in state['portfolios'].values():
        summary = stats(portfolio)
        if not math.isclose(summary['equity_at_cost'], state['config']['cash']+summary['realized_pnl'], abs_tol=1e-7):
            raise ValueError('PAPER_CASH_CONSERVATION')
        if not math.isfinite(portfolio['cash']) or portfolio['cash'] < -1e-8:
            raise ValueError('PAPER_CASH_INVALID')


def preflight():
    remote = int(get('https://api.binance.com/api/v3/time')['serverTime'])
    if abs(remote-time.time()*1000) > 5000:
        raise ValueError('CLOCK_SKEW')
    slot = int(time.time())//300*300
    markets = get('https://gamma-api.polymarket.com/markets', slug=f'btc-updown-5m-{slot}')
    if len(markets) != 1 or not markets[0].get('acceptingOrders'):
        raise ValueError('NO_CURRENT_MARKET')
    tokens = array(markets[0]['clobTokenIds'])
    book = get('https://clob.polymarket.com/book', token_id=tokens[0])
    if not book.get('asks') or abs(int(book.get('timestamp', 0))-time.time()*1000) > 10000:
        raise ValueError('BOOK_UNAVAILABLE_OR_STALE')
    return {'checked_at': time.time(), 'market': markets[0]['slug'], 'public_data': True}


class Experiment:
    def __init__(self, directory, hours, resume=False):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.path = self.directory / 'state.json'
        if self.path.exists():
            checkpoint = json.loads(self.path.read_text())
            expected = checkpoint.pop('checkpoint_sha256', None)
            if expected != state_digest(checkpoint):
                raise ValueError('CHECKPOINT_CORRUPT')
            self.state = checkpoint
        else:
            self.state = new_state(hours)
        self.code_hash = hashlib.sha256(Path(__file__).read_bytes() +
                                       Path(__file__).with_name('inventory_policy.py').read_bytes()).hexdigest()
        if resume and self.path.exists():
            if self.state.get('version') != 2:
                raise ValueError('CHECKPOINT_VERSION')
            self.state['config'] = dict(CONFIG)
            self.state['inventory_policy'] = dict(POLICY)
        else:
            if self.state.get('version') != 2 or self.state.get('config') != CONFIG or self.state.get('inventory_policy') != POLICY:
                raise ValueError('Experiment configuration changed: use a new directory')
            if self.state.get('code_hash', self.code_hash) != self.code_hash:
                raise ValueError('Code changed: use a new experiment directory')
        self.state['code_hash'] = self.code_hash
        check_accounting(self.state)
        self.save()

    def event(self, kind, **payload):
        path = self.directory / 'events.jsonl'
        if ((path.exists() and path.stat().st_size >= 256*1024**2)
                or shutil.disk_usage(self.directory).free < 256*1024**2):
            raise OSError('PAPER_STORAGE_LIMIT')
        with path.open('a', encoding='utf-8') as stream:
            stream.write(json.dumps({'at': time.time(), 'kind': kind, **payload}, allow_nan=False) + '\n')
            stream.flush()
            os.fsync(stream.fileno())

    def save(self):
        check_accounting(self.state)
        self.state['heartbeat'] = time.time()
        atomic(self.path, self.state | {'checkpoint_sha256': state_digest(self.state)})
        atomic(self.directory / 'report.json', {
            k: v for k, v in self.state.items() if k != 'portfolios'} | {
            'results': {k: stats(p) for k, p in self.state['portfolios'].items()},
            'limitations': ['Paper fills are not guaranteed executions',
                'Open positions valued at cost, not liquidation value',
                'No proven best strategy; 24h is exploratory',
                'Stress fee coefficient 0.07, no rebates; verify market-specific fees before live']})

    def cycle(self):
        cycle_started = time.time()
        previous = self.state.get('last_cycle_started', cycle_started)
        self.state['max_cycle_gap'] = max(self.state['max_cycle_gap'], cycle_started-previous)
        self.state['last_cycle_started'] = cycle_started
        # Settle only authoritative binary outcomes; a timeout never refunds capital.
        pending = {p['slug'] for f in self.state['portfolios'].values()
                   for p in f['positions'] if 'pnl' not in p}
        for slug in pending:
            try:
                # Gamma only returns a resolved market when closed=true is explicit.
                markets = get('https://gamma-api.polymarket.com/markets', slug=slug, closed='true')
                for market in markets:
                    self.event('RESOLUTION_OBSERVATION', slug=slug, market=market)
                    for portfolio in self.state['portfolios'].values():
                        settle(portfolio, market)
            except (urllib.error.URLError, TimeoutError, ValueError, KeyError, TypeError) as exc:
                self.error('resolution', exc)
        self.save()
        if time.time() >= self.state['deadline'] or (self.directory / 'STOP').exists():
            return
        for crypto, threshold in CRYPTOS.items():
            try:
                self.observe(crypto, threshold)
            except (urllib.error.URLError, TimeoutError, ValueError, KeyError, TypeError) as exc:
                self.error(crypto, exc)
        self.state['cycles'] += 1
        self.save()

    def error(self, source, exc):
        self.state['errors'] += 1
        self.state['last_error'] = {'source': source, 'error': str(exc), 'at': time.time()}
        self.event('ERROR', source=source, error=str(exc))

    def observe(self, crypto, threshold):
        rows = get('https://api.binance.com/api/v3/klines', symbol=crypto+'USDT', interval='1m', limit=7)
        now = time.time()
        direction = signal(rows, int(now*1000), threshold)
        self.event('OBSERVATION', crypto=crypto, direction=direction, klines=rows)
        self.state['observations'] += 1
        slot = int(now)//300*300
        if not CONFIG['entry_age_min'] <= now-slot <= POLICY['hedge_age_max']:
            return
        slug = f'{crypto.lower()}-updown-5m-{slot}'
        markets = get('https://gamma-api.polymarket.com/markets', slug=slug)
        if len(markets) != 1:
            return
        market = markets[0]
        if market.get('slug') != slug or market.get('closed') or not market.get('acceptingOrders'):
            return
        labels, tokens = array(market['outcomes']), array(market['clobTokenIds'])
        if set(labels) != {'Up', 'Down'} or len(tokens) != 2:
            return
        # Both outcomes observed once, shared unchanged across independent policies.
        books = {label: get('https://clob.polymarket.com/book', token_id=token)
                 for label, token in zip(labels, tokens)}
        now = time.time()
        for label, token in zip(labels, tokens):
            if books[label].get('asset_id') != token or books[label].get('market') != market['conditionId']:
                raise ValueError('BOOK_IDENTITY')
        if now >= self.state['deadline'] or (self.directory / 'STOP').exists() or now-slot > POLICY['hedge_age_max']:
            return
        self.state['book_samples'] += 1
        self.event('MARKET_SAMPLE', crypto=crypto, slug=slug, books=books, direction=direction)
        for name, portfolio in self.state['portfolios'].items():
            if name == 'no_trade':
                continue
            if name == 'inventory_pairing':
                self.inventory_entry(portfolio, market, books, direction, crypto, slot, now)
                continue
            if direction is None or now-slot > CONFIG['entry_age_max']:
                continue
            summary = stats(portfolio)
            if (portfolio['halted'] or slug in portfolio['seen'] or summary['pending'] >= CONFIG['max_open']
                    or portfolio['cash'] < CONFIG['budget']):
                continue
            outcome = direction if name == 'dual_momentum' else ('Down' if direction == 'Up' else 'Up')
            token = tokens[labels.index(outcome)]
            book = books[outcome]
            if (now >= self.state['deadline'] or now-slot > CONFIG['entry_age_max']
                    or (self.directory / 'STOP').exists()):
                return
            if book.get('asset_id') != token or book.get('market') != market['conditionId']:
                return
            trade = fill(book, CONFIG['budget'], int(now*1000), fee_rate=market_fee_rate(market))
            self.event('BOOK', strategy=name, slug=slug, book=book, accepted=trade is not None)
            if trade is None:
                continue
            trade.update(slug=slug, condition=market['conditionId'], token=token,
                         outcome=outcome, entered=now, crypto=crypto)
            portfolio['positions'].append(trade)
            portfolio['seen'].append(slug)
            portfolio['cash'] -= trade['cost']
            self.save()
            self.event('PAPER_ENTRY', strategy=name, trade=trade)

    def inventory_entry(self, portfolio, market, books, direction, crypto, slot, now):
        trades = [t for t in portfolio['positions'] if t['condition'] == market['conditionId']]
        if any('pnl' in t for t in trades):
            return
        plan = eligible(portfolio, trades, now, slot, direction, CONFIG['max_open'])
        if plan is None:
            return
        book = books[plan['outcome']]
        # A repeated snapshot cannot create another fill from the same liquidity.
        if any(t.get('book_timestamp') == book.get('timestamp') and t['token'] == book['asset_id'] for t in trades):
            return
        trade = fill(book, plan['budget'], int(now*1000), plan['shares'], plan['max_unit_cost'],
                     fee_rate=market_fee_rate(market))
        if trade is None:
            return
        trade.update(slug=market['slug'], condition=market['conditionId'], token=book['asset_id'],
                     outcome=plan['outcome'], entered=now, crypto=crypto, leg_kind=plan['kind'],
                     book_timestamp=book['timestamp'])
        prospective = inventory(trades+[trade])
        if prospective['unpaired_cost'] > POLICY['max_unpaired_cost']+1e-8:
            return
        self.event('PAPER_ENTRY_INTENT', strategy='inventory_pairing', trade=trade)
        portfolio['positions'].append(trade)
        portfolio['cash'] -= trade['cost']
        self.save()
        self.event('PAPER_ENTRY', strategy='inventory_pairing', trade=trade)

    def run(self, poll=None):
        poll = CONFIG['poll_seconds'] if poll is None else poll
        self.state['status'] = 'RUNNING'
        self.save()
        previous_wall, previous_mono = time.time(), time.monotonic()
        monotonic_deadline = previous_mono+max(0,self.state['deadline']-previous_wall)
        while time.time() < self.state['deadline'] and not (self.directory / 'STOP').exists():
            wall, mono = time.time(), time.monotonic()
            if abs((wall-previous_wall)-(mono-previous_mono)) > 5:
                raise ValueError('RUNTIME_CLOCK_JUMP')
            if mono >= monotonic_deadline:
                break
            previous_wall, previous_mono = wall, mono
            self.cycle()
            time.sleep(min(poll, max(0, self.state['deadline']-time.time())))
        self.state['status'] = 'STOPPED' if (self.directory / 'STOP').exists() else 'COMPLETE'
        # Pending contracts remain explicit in the final report, with no fictitious exit.
        self.save()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--hours', type=float, default=24)
    parser.add_argument('--directory', default='runtime/paper_24h')
    parser.add_argument('--poll', type=float, default=None)
    parser.add_argument('--resume', action='store_true', help='continue an existing checkpoint even if code or policy defaults changed')
    args = parser.parse_args()
    if not 0 < args.hours <= 24:
        parser.error('hours must be in (0, 24]')
    if args.poll is not None and not 1 <= args.poll <= CONFIG['poll_seconds']:
        parser.error('poll must be in [1, %s]' % CONFIG['poll_seconds'])
    # OS file lock is released on process death; retained lock file is harmless.
    directory = Path(args.directory)
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / 'run.lock').open('a+b') as lock:
        lock.write(b'0'); lock.flush(); lock.seek(0)
        if os.name == 'nt':
            import msvcrt
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        # A failed preflight does not start or consume the 24-hour observation period.
        try:
            checked = preflight()
        except Exception as exc:
            atomic(directory / 'launch_status.json', {'status':'BLOCKED', 'at':time.time(),
                   'reason':str(exc), 'type':type(exc).__name__, 'real_orders':False})
            raise SystemExit('PAPER_PREFLIGHT_BLOCKED: '+str(exc)) from exc
        experiment = Experiment(directory, args.hours, resume=args.resume)
        try:
            experiment.state['preflight'] = checked
            experiment.run(poll=args.poll)
        except BaseException as exc:
            experiment.state['status'] = 'FAILED'
            experiment.state['failure'] = {'type': type(exc).__name__, 'message': str(exc)}
            experiment.save()
            raise


if __name__ == '__main__':
    main()
