"""Frozen paper hypothesis: small directional seeds, then cost-limited opposite legs.

This is not Bonereaper's private strategy. Every seed remains at risk until hedged
or settled. No assumption is made that an opposite leg will become affordable.
"""
from decimal import Decimal

D = lambda x: Decimal(str(x))
POLICY = {'seed_budget': 5., 'market_budget': 30., 'max_legs': 6,
          'max_seed_price': .55, 'pair_cost_limit': .98,
          'seed_age_min': 60., 'seed_age_max': 180, 'hedge_age_max': 270, 'cooldown': 15,
          'max_unpaired_cost': 10., 'portfolio_risk_limit': 50.,
          'reserve_multiple': 9., 'hedge_enabled': True, 'daily_loss_limit': None, 'trail_loss_limit': None}


def inventory(trades):
    """FIFO accounting convention, including every unmatched first leg."""
    lots = {'Up': [], 'Down': []}
    paired = pair_cost = Decimal(0)
    total_cost = Decimal(0)
    for trade in trades:
        side = trade['outcome']
        opposite = 'Down' if side == 'Up' else 'Up'
        qty, cost = D(trade['shares']), D(trade['cost'])
        if side not in lots or not qty.is_finite() or not cost.is_finite() or qty <= 0 or cost < 0:
            raise ValueError('INVALID_INVENTORY_TRADE')
        unit = cost / qty
        total_cost += cost
        while qty > 0 and lots[opposite]:
            other = lots[opposite][0]
            amount = min(qty, other[0])
            paired += amount
            pair_cost += amount * (unit + other[1])
            qty -= amount
            other[0] -= amount
            if other[0] == 0:
                lots[opposite].pop(0)
        if qty > 0:
            lots[side].append([qty, unit])
    unpaired_cost = sum((q*p for values in lots.values() for q,p in values), Decimal(0))
    return {'paired_shares': float(paired), 'paired_cost': float(pair_cost),
            'paired_profit_floor': float(paired-pair_cost),
            'unpaired_cost': float(unpaired_cost),
            'worst_case_loss': float(max(Decimal(0), total_cost-paired)),
            'unmatched': {s: [[float(q), float(p)] for q,p in values] for s,values in lots.items()}}


def hedge_plan(trades, policy=None):
    policy = POLICY if policy is None else policy
    inv = inventory(trades)
    for side, lots in inv['unmatched'].items():
        if lots:
            # One seed at a time: hedge all outstanding shares, with enough room
            # for the most expensive outstanding lot, not a favorable average.
            return {'outcome': 'Down' if side == 'Up' else 'Up',
                    'shares': sum(q for q,p in lots),
                    'max_unit_cost': policy['pair_cost_limit']-max(p for q,p in lots)}
    return None


def risk(portfolio):
    markets = {}
    for trade in portfolio['positions']:
        if 'pnl' not in trade:
            markets.setdefault(trade['condition'], []).append(trade)
    return sum(inventory(trades)['worst_case_loss'] for trades in markets.values())


def eligible(portfolio, trades, now, slot, direction, max_open, policy=None, hedge_ok=True):
    policy = POLICY if policy is None else policy
    if len(trades) >= policy['max_legs']:
        return None
    spent = sum(t['cost'] for t in trades)
    if spent >= policy['market_budget']:
        return None
    if trades and now-trades[-1]['entered'] < policy['cooldown']:
        return None
    hedge = hedge_plan(trades, policy) if policy.get('hedge_enabled', True) else None
    if hedge and hedge_ok:
        if now-slot > policy['hedge_age_max'] or hedge['max_unit_cost'] <= 0:
            return None
        return dict(hedge, kind='HEDGE', budget=min(portfolio['cash'], policy['market_budget']-spent))
    pending = {t['condition'] for t in portfolio['positions'] if 'pnl' not in t}
    if (portfolio['halted'] or direction not in ('Up', 'Down')
            or not policy.get('seed_age_min', 60.) <= now-slot <= policy['seed_age_max']
            or (not trades and len(pending) >= max_open)):
        return None
    # Reserve enough cash to buy the opposite outcome at par plus fee stress.
    # Also reserve for every existing unpaired lot across the portfolio.
    reserved = sum(t['shares'] for t in portfolio['positions'] if 'pnl' not in t) * 1.07 if policy.get('hedge_enabled', True) else 0.
    budget = min(policy['seed_budget'], policy['market_budget']-spent)
    if portfolio['cash']-reserved < budget*policy['reserve_multiple'] or risk(portfolio)+budget > policy['portfolio_risk_limit']:
        return None
    if inventory(trades)['unpaired_cost']+budget > policy['max_unpaired_cost']:
        return None
    return {'kind': 'SEED', 'outcome': direction, 'budget': budget,
            'shares': None, 'max_unit_cost': policy['max_seed_price']}
