"""Offline replay of inventory_pairing variants over book_funnel samples.

The signal variant calls inventory_live.plan_order unchanged (same policy, same
fill preview), so its trades must match what a simulated run would have done at
those snapshots. The cheap variant only changes the side chosen for a seed: the
momentum direction still gates entry, but the seed buys the cheaper outcome.
Settlement uses the resolved Gamma outcome of each slot (cached in resolutions.json).
"""
import argparse
import json
import time
import urllib.error
from pathlib import Path

from . import inventory_live as live
from . import paper_24h as paper

RESOLUTION_DELAY = 360.


def load_samples(directory):
    rows = []
    for line in (Path(directory) / 'samples.jsonl').read_text(encoding='utf-8').splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        if row.get('books'):
            rows.append(row)
    rows.sort(key=lambda r: r.get('fetched', r['at']))
    return rows


def slug_of(sample):
    return f"{sample['crypto'].lower()}-updown-5m-{sample['slot']}"


def market_of(sample):
    return {'slug': slug_of(sample), 'conditionId': sample['condition'], 'outcomes': json.dumps(['Up', 'Down']),
            'clobTokenIds': json.dumps(['Up', 'Down']), 'orderPriceMinTickSize': sample['tick']}


def books_of(sample):
    out = {}
    for label, book in sample['books'].items():
        out[label] = {'asset_id': label, 'market': sample['condition'], 'timestamp': book['timestamp'],
                      'min_order_size': book.get('min_order_size') or 0,
                      'asks': [{'price': p, 'size': q} for p, q in book['asks']],
                      'bids': [{'price': p, 'size': q} for p, q in book['bids']]}
    return out


def resolutions(directory, slugs, online=True):
    path = Path(directory) / 'resolutions.json'
    cache = json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
    missing = [s for s in sorted(set(slugs)) if s not in cache]
    if online and missing:
        for slug in missing:
            try:
                markets = paper.get('https://gamma-api.polymarket.com/markets', slug=slug, closed='true')
            except (urllib.error.URLError, TimeoutError, ValueError) as exc:
                print(f'resolution error {slug}: {exc}')
                continue
            winner = None
            if len(markets) == 1:
                market = markets[0]
                labels = paper.array(market.get('outcomes', []))
                prices = [float(p) for p in paper.array(market.get('outcomePrices', []))]
                if market.get('closed') is True and sorted(prices) == [0., 1.] and set(labels) == {'Up', 'Down'}:
                    winner = labels[prices.index(1.)]
            if winner:
                cache[slug] = winner
        path.write_text(json.dumps(cache, indent=1, sort_keys=True), encoding='utf-8')
    return cache


def seed_direction(sample, variant):
    direction = sample.get('direction')
    if variant == 'signal':
        return direction, bool(direction)
    if variant == 'cheap' and not direction:
        return None, False
    books = books_of(sample)
    asks = {label: min((float(a['price']) for a in book['asks']), default=None) for label, book in books.items()}
    if None in asks.values() or asks['Up'] == asks['Down']:
        return None, False
    return min(asks, key=asks.get), True


def replay(samples, resolved, cash=50., variant='signal', min_price=paper.CONFIG['min_price'], reserve_multiple=None,
           policy_overrides=None):
    portfolio = {'cash': cash, 'positions': [], 'halted': False}
    policy = live.build_policy(reserve_multiple, policy_overrides)
    trades = []
    settle_after = []
    last_entered = {}
    day_peak = 0.
    for sample in samples:
        now = sample['fetched']
        slot = sample['slot']
        while settle_after and settle_after[0][0] <= now:
            due, slug, condition = settle_after[0]
            winner = resolved.get(slug)
            if winner is None:
                break
            settle_after.pop(0)
            for position in portfolio['positions']:
                if position['condition'] == condition and 'pnl' not in position:
                    payout = position['shares'] * (1. if position['outcome'] == winner else 0.)
                    position['pnl'] = payout - position['cost']
                    position['settled_at'] = now
                    portfolio['cash'] += payout
            realized = sum(p['pnl'] for p in portfolio['positions'] if 'pnl' in p)
            day_peak = max(day_peak, realized)
            if ((policy.get('daily_loss_limit') and realized <= -abs(policy['daily_loss_limit']))
                    or (policy.get('trail_loss_limit') and day_peak - realized >= abs(policy['trail_loss_limit']))):
                portfolio['halted'] = True
        # Seeds are age-gated by eligible() itself; hedges stay allowed until hedge_age_max.
        if sample['age'] < paper.CONFIG['entry_age_min'] or sample['age'] > live.POLICY['hedge_age_max']:
            continue
        side, gated = seed_direction(sample, variant)
        pending_same = any(t['condition'] == sample['condition'] and 'pnl' not in t for t in portfolio['positions'])
        if not gated and not pending_same:
            continue
        market = market_of(sample)
        books = books_of(sample)
        same = [t for t in portfolio['positions'] if t['condition'] == sample['condition'] and 'pnl' not in t]
        # The policy has an internal cooldown against the slot; replay the same book snapshot
        # twice would otherwise fill twice, so the second identical snapshot is skipped by plan_order.
        plan = live.plan_order(portfolio, market, books, side, now, sample['crypto'], policy=policy)
        if plan is None:
            continue
        # paper.fill preview already applied; execute at the preview price with the paper rules.
        trade = {k: plan['preview'][k] for k in ('shares', 'cost', 'fees', 'entry_price')}
        trade.update(slug=market['slug'], condition=sample['condition'], token=plan['token'], outcome=plan['outcome'],
                     entered=now, crypto=sample['crypto'], leg_kind=plan['leg_kind'], age=round(sample['age'], 1))
        portfolio['positions'].append(trade)
        portfolio['cash'] -= trade['cost']
        trades.append(trade)
        if not any(s == market['slug'] for _, s, _ in settle_after):
            settle_after.append((slot + 300 + RESOLUTION_DELAY, market['slug'], sample['condition']))
    return trades, portfolio


def report(trades, portfolio, cash, resolved, samples):
    closed = [t for t in trades if 'pnl' in t]
    open_ = [t for t in trades if 'pnl' not in t]
    realized = sum(t['pnl'] for t in closed)
    win_slots = {t['slug']: resolved.get(t['slug']) for t in open_}
    open_value = sum(t['shares'] * (1. if win_slots.get(t['slug']) == t['outcome'] else 0.) for t in open_)
    slots = {(s['crypto'], s['slot']) for s in samples}
    with_signal = {(s['crypto'], s['slot']) for s in samples if s.get('direction')}
    return {'cash': round(cash, 4), 'final_cash': round(portfolio['cash'], 4), 'trades': len(trades),
            'seeds': sum(t['leg_kind'] == 'SEED' for t in trades), 'hedges': sum(t['leg_kind'] == 'HEDGE' for t in trades),
            'closed': len(closed), 'open': len(open_), 'realized_pnl': round(realized, 4),
            'open_cost': round(sum(t['cost'] for t in open_), 4), 'open_payout': round(open_value, 4),
            'net_pnl_incl_open': round(realized + open_value - sum(t['cost'] for t in open_), 4),
            'fees': round(sum(t['fees'] for t in trades), 4),
            'slots_observed': len(slots), 'slots_with_signal': len(with_signal),
            'samples': len(samples), 'hours': round((samples[-1]['fetched'] - samples[0]['fetched']) / 3600, 2) if len(samples) > 1 else 0.}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--directory', default='runtime/book_funnel')
    parser.add_argument('--cash', type=float, default=50.)
    parser.add_argument('--variant', choices=('signal', 'cheap', 'cheap_any'), default='signal')
    parser.add_argument('--reserve-multiple', type=float, default=None)
    parser.add_argument('--policy', default=None, help='POLICY overrides: JSON object or comma list key=value')
    parser.add_argument('--offline', action='store_true')
    args = parser.parse_args()
    overrides = live.parse_policy(args.policy) if args.policy else None
    samples = load_samples(args.directory)
    resolved = resolutions(args.directory, [slug_of(s) for s in samples], online=not args.offline)
    trades, portfolio = replay(samples, resolved, cash=args.cash, variant=args.variant, reserve_multiple=args.reserve_multiple,
                               policy_overrides=overrides)
    print(json.dumps(report(trades, portfolio, args.cash, resolved, samples), indent=2))
    for trade in trades:
        print(f"{time.strftime('%H:%M:%S', time.localtime(trade['entered']))} {trade['crypto']:>4} {trade['leg_kind']:<5} "
              f"{trade['outcome']:<4} shares={trade['shares']:.3f} cost={trade['cost']:.4f} age={trade['age']} pnl={trade.get('pnl')}")


if __name__ == '__main__':
    main()
