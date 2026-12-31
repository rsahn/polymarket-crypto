"""Study: how to push the daily win probability toward 98% over the recorded books.

Replays book_funnel samples for several cover/hedge policies and reports per-market
win rate, drawdown, losing streak and a bootstrap of P(day PnL > 0) by trade count.
Run: python -m analysis.d6.real_execution_calibration_v1.winrate98_study
"""
import io
import json
import random
import statistics
from pathlib import Path

from . import book_replay as br
from . import inventory_live as live
from . import paper_24h as paper

ROOT = Path(__file__).resolve().parents[3]
DIR = ROOT / 'runtime' / 'book_funnel'
RES_DELAY = 360.


def replay(samples, resolved, cash=50., variant='cheap', policy_overrides=None, reserve_multiple=1.):
    portfolio = {'cash': cash, 'positions': [], 'halted': False}
    policy = live.build_policy(reserve_multiple, policy_overrides)
    trades, settle_after = [], []
    for sample in samples:
        now, slot = sample['fetched'], sample['slot']
        while settle_after and settle_after[0][0] <= now:
            _, slug, condition = settle_after.pop(0)
            winner = resolved.get(slug)
            if winner is None:
                continue
            for position in portfolio['positions']:
                if position['condition'] == condition and 'pnl' not in position:
                    payout = position['shares'] * (1. if position['outcome'] == winner else 0.)
                    position['pnl'] = payout - position['cost']
                    position['settled_at'] = now
                    portfolio['cash'] += payout
        if sample['age'] < paper.CONFIG['entry_age_min'] or sample['age'] > live.POLICY['hedge_age_max']:
            continue
        side, gated = br.seed_direction(sample, variant)
        pending_same = any(t['condition'] == sample['condition'] and 'pnl' not in t for t in portfolio['positions'])
        if not gated and not pending_same:
            continue
        plan = live.plan_order(portfolio, br.market_of(sample), br.books_of(sample), side, now,
                               sample['crypto'], policy=policy)
        if plan is None:
            continue
        trade = {k: plan['preview'][k] for k in ('shares', 'cost', 'fees', 'entry_price')}
        trade.update(slug=br.slug_of(sample), condition=sample['condition'], outcome=plan['outcome'],
                     entered=now, crypto=sample['crypto'], leg_kind=plan['leg_kind'], age=round(sample['age'], 1))
        portfolio['positions'].append(trade)
        portfolio['cash'] -= trade['cost']
        trades.append(trade)
        if not any(s == trade['slug'] for _, s, _ in settle_after):
            settle_after.append((slot + 300 + RES_DELAY, trade['slug'], sample['condition']))
    return trades, portfolio


def stats(trades, samples, cash=50.):
    markets = {}
    for t in trades:
        markets.setdefault(t['slug'], []).append(t)
    closed = {s: sum(t.get('pnl', 0.) for t in legs) for s, legs in markets.items()
              if all('pnl' in t for t in legs)}
    pnls = [closed[s] for s in sorted(closed, key=lambda k: max(t['entered'] for t in markets[k]))]
    wins = [p for p in pnls if p > 0]
    losses = [p for p in pnls if p <= 0]
    equity, peak, dd = cash, cash, 0.
    streak = worst_streak = 0
    for p in pnls:
        equity += p
        peak = max(peak, equity)
        dd = max(dd, peak - equity)
        streak = streak + 1 if p <= 0 else 0
        worst_streak = max(worst_streak, streak)
    hours = (samples[-1]['fetched'] - samples[0]['fetched']) / 3600
    hedged = [s for s, legs in markets.items() if any(t['leg_kind'] == 'HEDGE' for t in legs)]
    return {'markets': len(markets), 'closed': len(closed), 'wins': len(wins),
            'win_rate': round(100. * len(wins) / len(closed), 1) if closed else 0.,
            'pnl': round(sum(pnls), 2), 'avg_win': round(statistics.mean(wins), 2) if wins else 0.,
            'avg_loss': round(statistics.mean(losses), 2) if losses else 0.,
            'max_dd': round(dd, 2), 'worst_streak': worst_streak, 'hours': round(hours, 2),
            'pnl_per_h': round(sum(pnls) / hours, 2), 'markets_per_h': round(len(markets) / hours, 1),
            'hedged': len(hedged), 'hedge_rate': round(100. * len(hedged) / len(markets), 1) if markets else 0.,
            'fees': round(sum(t['fees'] for t in trades), 2)}, pnls


def day_probability(pnls, n, trials=20000, seed=7):
    rng = random.Random(seed)
    positive = 0
    worst = 0.
    for _ in range(trials):
        total = sum(rng.choice(pnls) for _ in range(n))
        positive += total > 0
        worst = min(worst, total)
    return 100. * positive / trials, worst


CONFIGS = [
    ('hold r9  2$ 60-180 cap.45', dict(reserve_multiple=1., policy_overrides=dict(
        hedge_enabled=False, seed_budget=2., max_seed_price=.45, seed_age_max=180, max_unpaired_cost=10., portfolio_risk_limit=10.))),
    ('hold 2$ 120-180 cap.45', dict(reserve_multiple=1., policy_overrides=dict(
        hedge_enabled=False, seed_budget=2., max_seed_price=.45, seed_age_min=120., seed_age_max=180, max_unpaired_cost=10., portfolio_risk_limit=10.))),
    ('hold 2$ 120-180 cap.25', dict(reserve_multiple=1., policy_overrides=dict(
        hedge_enabled=False, seed_budget=2., max_seed_price=.25, seed_age_min=120., seed_age_max=180, max_unpaired_cost=10., portfolio_risk_limit=10.))),
    ('hold r8 5$ 60-180 cap.45', dict(reserve_multiple=1., policy_overrides=dict(
        hedge_enabled=False, seed_budget=5., max_seed_price=.45, seed_age_max=180, max_unpaired_cost=25., portfolio_risk_limit=25.))),
    ('hedge .99 2$ 60-180 cap.45', dict(reserve_multiple=1., policy_overrides=dict(
        hedge_enabled=True, pair_cost_limit=.99, seed_budget=2., max_seed_price=.45, seed_age_max=180, max_unpaired_cost=2., portfolio_risk_limit=10.))),
    ('hedge .98 2$ 60-180 cap.45', dict(reserve_multiple=1., policy_overrides=dict(
        hedge_enabled=True, pair_cost_limit=.98, seed_budget=2., max_seed_price=.45, seed_age_max=180, max_unpaired_cost=2., portfolio_risk_limit=10.))),
    ('hedge .95 2$ 60-180 cap.45', dict(reserve_multiple=1., policy_overrides=dict(
        hedge_enabled=True, pair_cost_limit=.95, seed_budget=2., max_seed_price=.45, seed_age_max=180, max_unpaired_cost=2., portfolio_risk_limit=10.))),
    ('hedge .90 2$ 60-180 cap.45', dict(reserve_multiple=1., policy_overrides=dict(
        hedge_enabled=True, pair_cost_limit=.90, seed_budget=2., max_seed_price=.45, seed_age_max=180, max_unpaired_cost=2., portfolio_risk_limit=10.))),
    ('hedge .80 2$ 60-180 cap.45', dict(reserve_multiple=1., policy_overrides=dict(
        hedge_enabled=True, pair_cost_limit=.80, seed_budget=2., max_seed_price=.45, seed_age_max=180, max_unpaired_cost=2., portfolio_risk_limit=10.))),
    ('hedge .95 2$ 120-180 cap.45', dict(reserve_multiple=1., policy_overrides=dict(
        hedge_enabled=True, pair_cost_limit=.95, seed_budget=2., max_seed_price=.45, seed_age_min=120., seed_age_max=180, max_unpaired_cost=2., portfolio_risk_limit=10.))),
    ('hedge .98 2$ 120-180 cap.45', dict(reserve_multiple=1., policy_overrides=dict(
        hedge_enabled=True, pair_cost_limit=.98, seed_budget=2., max_seed_price=.45, seed_age_min=120., seed_age_max=180, max_unpaired_cost=2., portfolio_risk_limit=10.))),
    ('hedge .95 2$ 60-180 cap.25', dict(reserve_multiple=1., policy_overrides=dict(
        hedge_enabled=True, pair_cost_limit=.95, seed_budget=2., max_seed_price=.25, seed_age_max=180, max_unpaired_cost=2., portfolio_risk_limit=10.))),
]


def main():
    samples = br.load_samples(str(DIR))
    resolved = br.resolutions(str(DIR), [br.slug_of(s) for s in samples], online=False)
    out = []
    for name, kwargs in CONFIGS:
        trades, portfolio = replay(samples, resolved, cash=50., variant='cheap', **kwargs)
        s, pnls = stats(trades, samples)
        s['name'] = name
        s['pnls'] = pnls
        out.append(s)
        print(f"{name:30s} mkt={s['markets']:3d} W={s['wins']:3d} WR={s['win_rate']:5.1f}% pnl={s['pnl']:7.2f} "
              f"($/h {s['pnl_per_h']:5.2f}) avgW={s['avg_win']:5.2f} avgL={s['avg_loss']:6.2f} DD={s['max_dd']:5.2f} "
              f"streak={s['worst_streak']:2d} hedge={s['hedge_rate']:5.1f}% (fees {s['fees']:.2f})")
    print()
    for s in out:
        pnls = s['pnls']
        mkt_day = round(s['markets_per_h'] * 24)
        line = [f"{s['name']:30s} mkt/jour={mkt_day:4d}"]
        for n in (10, 20, 40, 80, 150):
            p, worst = day_probability(pnls, n)
            line.append(f"n={n}:{p:5.1f}%")
        print(" ".join(line))
    Path(ROOT / 'runtime' / 'winrate98_study.json').write_text(
        json.dumps([{k: v for k, v in s.items() if k != 'pnls'} for s in out], indent=1), encoding='utf-8')


if __name__ == '__main__':
    main()
