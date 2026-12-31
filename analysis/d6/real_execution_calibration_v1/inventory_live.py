"""Live execution adapter for the frozen inventory_pairing candidate.

The decisions reuse inventory_policy.eligible with the paper_24h parameters and
the paper_24h.fill preview, so a simulated run through this adapter reproduces
the paper experiment. Real orders are FAK BUY through the pinned SDK codec with
a price-only limit such that price + stressed fee stays within the policy cap.

Every order attempt is persisted before it is sent. A send whose outcome is
unknown halts new entries instead of retrying. Settlement credits claim
proceeds; on-chain redemption is not automated here.
"""
import argparse
import asyncio
import hashlib
import json
import math
import os
import time
import uuid
from pathlib import Path

from . import paper_24h as paper
from . import public_dns
from .inventory_policy import POLICY, eligible, hedge_plan, inventory

ROOT = Path(__file__).resolve().parents[3]
CONFIG = paper.CONFIG
FEE_RATE = CONFIG['fee_rate_stress']
DEFAULT_TICK = 0.01
SHARE_UNIT = 1_000_000
# CLOB rejects marketable BUY orders below $1 (live probe 2026-12-25).
MIN_MARKET_BUY = 1.0


def slot_of(market):
    return int(market['slug'].rsplit('-', 1)[1])


def price_cap(max_unit_cost, tick=DEFAULT_TICK, rate=None):
    """Highest tick-aligned price whose stressed unit cost stays within the cap."""
    fee = FEE_RATE if rate is None else rate
    cap = max_unit_cost
    for _ in range(12):
        cap = max_unit_cost - fee * cap * (1 - cap)
    return math.floor(cap / tick + 1e-9) * tick


def valid_book(book, token, condition, now):
    if not isinstance(book, dict):
        return False
    if str(book.get('asset_id')) != str(token) or book.get('market') != condition:
        return False
    try:
        age = int(now * 1000) - int(book.get('timestamp', 0))
    except (TypeError, ValueError):
        return False
    if not -paper.CLOCK_SKEW_MS <= age <= 10000:
        return False
    try:
        asks = sorted((float(x['price']), float(x['size'])) for x in book.get('asks', []))
        bids = sorted((float(x['price']), float(x['size'])) for x in book.get('bids', []))
    except (KeyError, TypeError, ValueError):
        return False
    if not asks or not bids or asks[0][0] <= bids[-1][0] or asks[0][0] - bids[-1][0] > .05:
        return False
    if any(not math.isfinite(p * q) or not 0 < p < 1 or q <= 0 for p, q in asks + bids):
        return False
    if len({p for p, _ in asks}) != len(asks) or len({p for p, _ in bids}) != len(bids):
        return False
    return True


def build_policy(reserve_multiple=None, policy_overrides=None):
    policy = dict(POLICY)
    if reserve_multiple is not None:
        policy['reserve_multiple'] = float(reserve_multiple)
    if policy_overrides:
        unknown = set(policy_overrides) - set(POLICY)
        if unknown:
            raise ValueError(f'UNKNOWN_POLICY_KEY: {sorted(unknown)}')
        policy.update(policy_overrides)
    return policy


def plan_order(portfolio, market, books, direction, now, crypto=None, seed_side='signal', policy=None):
    """Mirror paper_24h.observe for inventory_pairing and return a FAK BUY order."""
    policy = POLICY if policy is None else policy
    try:
        slot = slot_of(market)
        labels, tokens = paper.array(market['outcomes']), paper.array(market['clobTokenIds'])
        tick = float(market.get('orderPriceMinTickSize') or DEFAULT_TICK)
    except (KeyError, TypeError, ValueError):
        return None
    if set(labels) != {'Up', 'Down'} or len(labels) != 2 or len(tokens) != 2:
        return None
    condition = market.get('conditionId')
    if not condition or not 0 < tick <= 0.05:
        return None
    same_market = [t for t in portfolio['positions'] if t['condition'] == condition]
    if any('pnl' in t for t in same_market):
        return None
    if same_market and not policy.get('hedge_enabled', True):
        # Hold variant: one entry per market, kept to settlement.
        return None
    if seed_side in ('cheap', 'both') and (direction or seed_side == 'both'):
        # Contrarian variant: the momentum signal only gates entry, the seed buys the cheaper outcome.
        # Both variant: no signal gate, every poll buys whichever side is cheaper.
        asks = {}
        for label in ('Up', 'Down'):
            side_book = books.get(label) if isinstance(books, dict) else None
            try:
                asks[label] = min(float(a['price']) for a in side_book['asks']) if side_book.get('asks') else None
            except (TypeError, KeyError, ValueError, AttributeError):
                asks[label] = None
        if None not in asks.values() and asks['Up'] != asks['Down']:
            direction = min(asks, key=asks.get)
        if seed_side == 'both':
            # Alternate sides: always top up the outcome with fewer shares held in this market.
            held = {label: sum(t['shares'] for t in same_market if t['outcome'] == label) for label in ('Up', 'Down')}
            if held['Up'] != held['Down']:
                direction = 'Up' if held['Up'] < held['Down'] else 'Down'
    hedge_ok = True
    if seed_side == 'both' and same_market and policy.get('hedge_enabled', True):
        # Both variant: when the pair hedge is not affordable, keep buying the cheaper side instead of idling.
        hedge = hedge_plan(same_market, policy)
        if hedge:
            opp = books.get(hedge['outcome']) if isinstance(books, dict) else None
            try:
                ask = min(float(a['price']) for a in opp['asks']) if opp and opp.get('asks') else None
            except (TypeError, KeyError, ValueError, AttributeError):
                ask = None
            if ask is None or ask + CONFIG['slippage'] > hedge['max_unit_cost']:
                hedge_ok = False
    plan = eligible(portfolio, same_market, now, slot, direction, CONFIG['max_open'], policy, hedge_ok=hedge_ok)
    if plan is None or now - slot > policy['hedge_age_max']:
        return None
    outcome = plan['outcome']
    token = str(tokens[labels.index(outcome)])
    book = books.get(outcome) if isinstance(books, dict) else None
    if not valid_book(book, token, condition, now):
        return None
    if any(t.get('book_timestamp') == book.get('timestamp') and t.get('token') == token for t in same_market):
        return None
    rate = paper.market_fee_rate(market)
    preview = paper.fill(book, plan['budget'], int(now * 1000), plan.get('shares'), plan['max_unit_cost'], fee_rate=rate)
    if preview is None:
        return None
    cap = price_cap(plan['max_unit_cost'], tick, rate)
    if cap <= 0:
        return None
    if plan['kind'] == 'HEDGE':
        amount = min(plan['budget'], plan['shares'] * cap)
    else:
        amount = plan['budget']
    amount = min(amount, portfolio['cash'])
    if amount < MIN_MARKET_BUY:
        return None
    return {'slug': market.get('slug'), 'condition': condition, 'crypto': crypto, 'slot': slot,
            'outcome': outcome, 'token': token, 'leg_kind': plan['kind'],
            'amount': round(amount, 6), 'limit_price': round(cap, 6),
            'max_unit_cost': plan['max_unit_cost'], 'shares_limit': plan.get('shares'),
            'plan_budget': plan['budget'], 'book_timestamp': book.get('timestamp'), 'fee_rate': rate,
            'book': book, 'preview': preview}


class BookExecutor:
    """Offline fills using the paper_24h rules (25% depth, slippage, stress fee)."""

    def __init__(self, prefix='book'):
        self.prefix = prefix
        self.sent = 0

    async def buy(self, order):
        self.sent += 1
        trade = paper.fill(order['book'], order['plan_budget'], int(order['at'] * 1000),
                           order['shares_limit'], order['max_unit_cost'], fee_rate=order.get('fee_rate'))
        if trade is None:
            return {'status': 'unfilled', 'order_id': f'{self.prefix}-{self.sent}'}
        return {**trade, 'status': 'matched', 'order_id': f'{self.prefix}-{self.sent}'}


class SdkExecutor:
    """Real FAK BUY through an already built AsyncSecureClient. Never retries."""

    def __init__(self, client, timeout=15.0):
        self.client = client
        self.timeout = timeout

    async def buy(self, order):
        from polymarket.clients.async_secure import _post_actions
        signed = await self.client.create_market_order(
            token_id=order['token'], side='BUY', amount=str(order['amount']),
            max_price=str(order['limit_price']), order_type='FAK')
        path, payload = _post_actions.build_post_order_request(
            signed, owner_api_key=self.client._ctx.credentials.key)
        raw = await asyncio.wait_for(
            self.client._ctx.secure_clob.post_json(path, json=payload), self.timeout)
        response = _post_actions.parse_order_response(raw)
        if not getattr(response, 'ok', False):
            return {'status': 'rejected', 'code': getattr(response, 'code', None),
                    'message': getattr(response, 'message', None), 'order_id': None}
        # Live probe 2026-12-25: the SDK response already reports human units
        # (makingAmount 0.05 USD, takingAmount 5 shares), not 1e6 base units.
        spent = float(response.making_amount)
        shares = float(response.taking_amount)
        result = {'status': str(response.status), 'order_id': str(response.order_id),
                  'trade_ids': list(response.trade_ids)}
        if shares <= 0 or spent <= 0:
            result.update(shares=0., cost=0., fees=0., filled=False)
            return result
        price = spent / shares
        fee = FEE_RATE * price * (1 - price)
        result.update(shares=shares, cost=spent + shares * fee, fees=shares * fee,
                      entry_price=price, filled=True,
                      price_over_limit=price > order['limit_price'] + 1e-6)
        return result


def new_state(hours, mode, initial_cash, started, policy=None):
    started = time.time() if started is None else started
    cash = float(CONFIG['cash'] if initial_cash is None else initial_cash)
    return {'version': 1, 'mode': mode, 'started': started, 'deadline': started + hours * 3600,
            'config': dict(CONFIG), 'inventory_policy': dict(POLICY if policy is None else policy), 'initial_cash': cash,
            'status': 'RUNNING', 'cycles': 0, 'errors': 0, 'observations': 0, 'book_samples': 0,
            'max_cycle_gap': 0., 'last_cycle_started': None,
            'portfolio': {'cash': cash, 'positions': [], 'seen': [], 'peak': cash,
                          'max_drawdown': 0., 'halted': False},
            'orders': []}


def check_accounting(state):
    summary = paper.stats(state['portfolio'])
    if not math.isclose(summary['equity_at_cost'], state['initial_cash'] + summary['realized_pnl'], abs_tol=1e-7):
        raise ValueError('INVENTORY_CASH_CONSERVATION')
    if not math.isfinite(state['portfolio']['cash']) or state['portfolio']['cash'] < -1e-8:
        raise ValueError('INVENTORY_CASH_INVALID')


class InventoryLive:
    def __init__(self, directory, *, hours=24, mode='SIMULATED', initial_cash=None, started=None, seed_side='signal',
                 reserve_multiple=None, policy_overrides=None, resume=False):
        if mode not in ('SIMULATED', 'LIVE'):
            raise ValueError('MODE_INVALID')
        if seed_side not in ('signal', 'cheap', 'both'):
            raise ValueError('SEED_SIDE_INVALID')
        self.seed_side = seed_side
        self.policy = build_policy(reserve_multiple, policy_overrides)
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.path = self.directory / 'state.json'
        self.code_hash = hashlib.sha256(
            Path(__file__).read_bytes() + Path(paper.__file__).read_bytes()
            + Path(paper.__file__).with_name('inventory_policy.py').read_bytes()).hexdigest()
        if self.path.exists():
            checkpoint = json.loads(self.path.read_text(encoding='utf-8'))
            expected = checkpoint.pop('checkpoint_sha256', None)
            if expected != paper.state_digest(checkpoint):
                raise ValueError('CHECKPOINT_CORRUPT')
            self.state = checkpoint
            if resume:
                if (self.state.get('version') != 1 or self.state.get('mode') != mode
                        or self.state.get('seed_side', 'signal') != seed_side):
                    raise ValueError('Incompatible checkpoint')
                self.policy = dict(POLICY, **self.state.get('inventory_policy', {}))
                self.state['inventory_policy'] = dict(self.policy)
                self.state['code_hash'] = self.code_hash
            elif (self.state.get('version') != 1 or self.state.get('config') != CONFIG
                    or self.state.get('inventory_policy') != self.policy or self.state.get('mode') != mode
                    or self.state.get('seed_side', 'signal') != seed_side
                    or self.state.get('code_hash') != self.code_hash):
                raise ValueError('Experiment configuration changed: use a new directory')
        else:
            self.state = new_state(hours, mode, initial_cash, started, self.policy)
            self.state['seed_side'] = seed_side
            self.state['code_hash'] = self.code_hash
        check_accounting(self.state)
        self.save()

    def event(self, kind, **payload):
        with (self.directory / 'events.jsonl').open('a', encoding='utf-8') as stream:
            stream.write(json.dumps({'at': time.time(), 'kind': kind, **payload}, allow_nan=False) + '\n')
            stream.flush()
            os.fsync(stream.fileno())

    def save(self):
        check_accounting(self.state)
        self.state['heartbeat'] = time.time()
        paper.atomic(self.path, self.state | {'checkpoint_sha256': paper.state_digest(self.state)})
        paper.atomic(self.directory / 'report.json', {
            k: v for k, v in self.state.items() if k not in ('portfolio', 'orders')} | {
            'results': paper.stats(self.state['portfolio']),
            'orders': len(self.state['orders']),
            'limitations': ['Simulated fills are not guaranteed executions',
                            'Live fills depend on the exchange response; on-chain redemption is not automated',
                            'Open positions valued at cost, not liquidation value']})

    def settle(self, markets):
        portfolio = self.state['portfolio']
        before = [p for p in portfolio['positions'] if 'pnl' not in p]
        for market in markets:
            if market:
                paper.settle(portfolio, market)
        changed = [p for p in before if 'pnl' in p]
        for position in changed:
            self.event('SETTLEMENT', slug=position.get('slug'), outcome=position['outcome'],
                       shares=position['shares'], cost=position['cost'], pnl=position['pnl'],
                       payout=position['payout'])
        if changed:
            self.refresh_daily_halt()
            self.save()
        return changed

    def refresh_daily_halt(self):
        """Daily stop: pause new seeds once today's realized PnL reaches -daily_loss_limit
        or falls trail_loss_limit below the day's realized peak."""
        limit = self.policy.get('daily_loss_limit')
        trail = self.policy.get('trail_loss_limit')
        if not limit and not trail:
            return
        portfolio = self.state['portfolio']
        day = time.strftime('%Y-%m-%d')
        realized = sum(p['pnl'] for p in portfolio['positions'] if 'pnl' in p)
        if self.state.get('halt_day') != day:
            self.state['halt_day'] = day
            self.state['day_start_realized'] = realized
            self.state['day_peak_pnl'] = 0.
            if self.state.get('daily_halt'):
                self.state['daily_halt'] = False
                portfolio['halted'] = False
                self.event('DAILY_RESUME', day=day)
        today = realized - self.state.get('day_start_realized', 0.)
        self.state['day_peak_pnl'] = max(self.state.get('day_peak_pnl', 0.), today)
        trail_hit = bool(trail) and self.state['day_peak_pnl'] - today >= abs(trail)
        if ((limit and today <= -abs(limit)) or trail_hit) and not self.state.get('daily_halt'):
            self.state['daily_halt'] = True
            portfolio['halted'] = True
            self.event('DAILY_HALT', day=day, realized_today=today, limit=limit, trail=trail,
                       day_peak=self.state['day_peak_pnl'])

    def error(self, source, exc):
        self.state['errors'] += 1
        self.state['last_error'] = {'source': source, 'error': str(exc), 'at': time.time()}
        self.event('ERROR', source=source, error=str(exc))
        self.save()

    async def step(self, market, books, direction, executor, now=None, crypto=None):
        now = time.time() if now is None else now
        plan = plan_order(self.state['portfolio'], market, books, direction, now, crypto, seed_side=self.seed_side, policy=self.policy)
        if plan is None:
            return None
        order = {k: v for k, v in plan.items() if k not in ('book', 'preview')}
        order.update(client_id=uuid.uuid4().hex, at=now, book=plan['book'])
        record = {k: v for k, v in order.items() if k != 'book'}
        record['status'] = 'SENDING'
        self.state['orders'].append(record)
        self.save()
        self.event('ORDER_SENT', order={k: v for k, v in order.items() if k != 'book'})
        try:
            result = await executor.buy(order)
        except Exception as exc:
            record['status'] = 'UNKNOWN'
            record['error'] = f'{type(exc).__name__}: {exc}'
            self.state['portfolio']['halted'] = True
            self.save()
            self.event('ORDER_UNKNOWN', client_id=order['client_id'], error=record['error'])
            return record
        record['status'] = result.get('status', 'unknown')
        record['order_id'] = result.get('order_id')
        for key in ('code', 'message', 'trade_ids', 'price_over_limit'):
            if key in result:
                record[key] = result[key]
        shares = float(result.get('shares') or 0.)
        record.update(shares=shares, cost=float(result.get('cost') or 0.),
                      fees=float(result.get('fees') or 0.),
                      entry_price=float(result.get('entry_price') or 0.))
        if shares > 0:
            portfolio = self.state['portfolio']
            trade = {'shares': shares, 'cost': record['cost'], 'fees': record['fees'],
                     'entry_price': record['entry_price'], 'slug': order['slug'],
                     'condition': order['condition'], 'token': order['token'],
                     'outcome': order['outcome'], 'entered': now, 'crypto': order.get('crypto'),
                     'leg_kind': order['leg_kind'], 'order_id': record['order_id'],
                     'client_id': order['client_id'], 'book_timestamp': order['book_timestamp']}
            portfolio['positions'].append(trade)
            portfolio['cash'] -= trade['cost']
            if record['cost'] > order['amount'] + 1e-6:
                record['over_budget'] = record['cost'] - order['amount']
            self.event('ENTRY', strategy='inventory_pairing', trade=trade, order_id=record['order_id'])
        self.save()
        return record


async def run(args):
    public_dns.install()
    from . import paper_24h as paper_module
    if getattr(args, 'min_price', None) is not None:
        paper_module.CONFIG['min_price'] = float(args.min_price)
    if getattr(args, 'max_price', None) is not None:
        paper_module.CONFIG['max_price'] = float(args.max_price)
    if getattr(args, 'loss_limit', None) is not None:
        paper_module.CONFIG['loss_limit'] = float(args.loss_limit)
    mode = 'LIVE' if args.mode == 'live' else 'SIMULATED'
    client = None
    initial_cash = args.cash
    if mode == 'LIVE':
        client = await build_secure_client(args.wallet)
        executor = SdkExecutor(client)
        if initial_cash is None and not (Path(args.directory) / 'state.json').exists():
            initial_cash = await account_cash(client)
    else:
        executor = BookExecutor()
    ledger = InventoryLive(args.directory, hours=args.hours, mode=mode, initial_cash=initial_cash, seed_side=args.seed_side,
                           reserve_multiple=args.reserve_multiple, policy_overrides=args.policy_overrides,
                           resume=getattr(args, 'resume', False))
    cryptos = {k: paper_module.CRYPTOS[k] for k in (args.cryptos or '').split(',') if k}
    portfolio = ledger.state['portfolio']
    ledger.event('LAUNCH', mode=mode, directory=str(ledger.directory), executor=type(executor).__name__)
    try:
        while time.time() < ledger.state['deadline'] and not (ledger.directory / 'STOP').exists():
            cycle_started = time.time()
            previous = ledger.state.get('last_cycle_started')
            if previous is not None:
                ledger.state['max_cycle_gap'] = max(ledger.state['max_cycle_gap'], cycle_started - previous)
            ledger.state['last_cycle_started'] = cycle_started
            try:
                pending = sorted({p['slug'] for p in portfolio['positions'] if 'pnl' not in p and p.get('slug')})
                for slug in pending:
                    markets = paper_module.get('https://gamma-api.polymarket.com/markets', slug=slug, closed='true')
                    ledger.settle(markets)
                ledger.refresh_daily_halt()
                for crypto, threshold in cryptos.items():
                    ledger.state['observations'] += 1
                    rows = paper_module.get('https://api.binance.com/api/v3/klines',
                                            symbol=crypto + 'USDT', interval='1m', limit=7)
                    now = time.time()
                    direction = paper_module.signal(rows, int(now * 1000), threshold)
                    ledger.event('OBSERVATION', crypto=crypto, direction=direction)
                    if not CONFIG['entry_age_min'] <= now - int(now) // 300 * 300 <= POLICY['hedge_age_max']:
                        continue
                    slot = int(now) // 300 * 300
                    slug = f'{crypto.lower()}-updown-5m-{slot}'
                    markets = paper_module.get('https://gamma-api.polymarket.com/markets', slug=slug)
                    if len(markets) != 1:
                        continue
                    market = markets[0]
                    if market.get('slug') != slug or market.get('closed') or not market.get('acceptingOrders'):
                        continue
                    labels, tokens = paper_module.array(market['outcomes']), paper_module.array(market['clobTokenIds'])
                    if set(labels) != {'Up', 'Down'} or len(tokens) != 2:
                        continue
                    books = {label: paper_module.get('https://clob.polymarket.com/book', token_id=token)
                             for label, token in zip(labels, tokens)}
                    for label, token in zip(labels, tokens):
                        if books[label].get('asset_id') != token or books[label].get('market') != market['conditionId']:
                            raise ValueError('BOOK_IDENTITY')
                    ledger.state['book_samples'] += 1
                    ledger.event('MARKET_SAMPLE', crypto=crypto, slug=slug, direction=direction)
                    await ledger.step(market, books, direction, executor, now=time.time(), crypto=crypto)
            except Exception as exc:
                ledger.error('cycle', exc)
            ledger.state['cycles'] += 1
            ledger.save()
            remaining = ledger.state['deadline'] - time.time()
            await asyncio.sleep(min(args.poll, max(0., remaining)))
        ledger.state['status'] = 'STOPPED' if (ledger.directory / 'STOP').exists() else 'COMPLETE'
        ledger.event('FINISH', status=ledger.state['status'])
        ledger.save()
    finally:
        if client is not None:
            close = getattr(client, 'close', None)
            if close is not None:
                await close()
    return ledger


async def account_cash(client):
    from decimal import Decimal
    balance = await client.get_balance_allowance(asset_type='COLLATERAL')
    return float(Decimal(str(balance.balance)) / SHARE_UNIT)


async def build_secure_client(wallet=None):
    import sys
    for path in (str(ROOT), str(ROOT / 'backend')):
        if path not in sys.path:
            sys.path.insert(0, path)
    from polymarket import AsyncSecureClient, ApiKeyCreds
    from app.live.l2_existing_reader import load_existing
    key = os.environ.get('SIGNER_PRIVATE_KEY')
    if not key:
        env_file = ROOT / '.env'
        if env_file.exists():
            for line in env_file.read_text(encoding='utf-8').splitlines():
                if line.strip().startswith('SIGNER_PRIVATE_KEY='):
                    key = line.split('=', 1)[1].strip()
    if not key:
        raise ValueError('PRIVATE_KEY_REQUIRED')
    credentials, report = load_existing(ROOT)
    if credentials is None or not report.get('storage_validated'):
        raise ValueError('L2_CREDENTIALS_UNAVAILABLE')
    creds = ApiKeyCreds(key=credentials['apiKey'], secret=credentials['secret'],
                        passphrase=credentials['passphrase'])
    maker = wallet or os.environ.get('INVENTORY_LIVE_WALLET') or '0x871d37b430c42ddbd0bbd37c29c02a2974109de9'
    return await AsyncSecureClient.create(private_key=key, wallet=maker, credentials=creds, nonce=0)


def parse_policy(text):
    """Parse POLICY overrides from a JSON object or a comma-separated key=value list."""
    text = text.strip()
    if not text.startswith('{'):
        parts = [item for item in text.split(',') if item.strip()]
        text = '{' + ','.join('"%s":%s' % (k.strip(), v.strip()) for k, _, v in (item.partition('=') for item in parts)) + '}'
    overrides = json.loads(text)
    if not isinstance(overrides, dict):
        raise ValueError('POLICY_OVERRIDES_NOT_OBJECT')
    return overrides


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--directory', default='runtime/inventory_live_sim')
    parser.add_argument('--hours', type=float, default=24)
    parser.add_argument('--mode', choices=('simulate', 'live'), default='simulate')
    parser.add_argument('--cash', type=float, default=None)
    parser.add_argument('--poll', type=float, default=CONFIG['poll_seconds'])
    parser.add_argument('--cryptos', default='BTC,ETH,SOL,XRP,DOGE')
    parser.add_argument('--wallet', default=None)
    parser.add_argument('--seed-side', choices=('signal', 'cheap', 'both'), default='signal')
    parser.add_argument('--reserve-multiple', type=float, default=None)
    parser.add_argument('--resume', action='store_true', help='continue an existing checkpoint even if code or policy defaults changed')
    parser.add_argument('--min-price', type=float, default=None, help='override paper CONFIG min_price for this process (e.g. 0.02 for penny seeds)')
    parser.add_argument('--max-price', type=float, default=None, help='override paper CONFIG max_price for this process (e.g. 0.98 for both-side fills)')
    parser.add_argument('--loss-limit', type=float, default=None, help='override paper CONFIG loss_limit (global realized drawdown halt) for this process')
    parser.add_argument('--policy', default=None,
                        help='POLICY overrides: JSON object or comma list key=value, e.g. hedge_enabled=false,seed_age_max=240')
    args = parser.parse_args()
    args.policy_overrides = parse_policy(args.policy) if args.policy else None
    ledger = asyncio.run(run(args))
    print(json.dumps(paper.stats(ledger.state['portfolio']), indent=2))


if __name__ == '__main__':
    main()
