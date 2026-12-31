import copy
import json
import random
from pathlib import Path
import pytest
from . import paper_24h as paper
from .inventory_policy import eligible, hedge_plan, inventory, risk, POLICY


def trade(side, shares, cost, **kwargs):
    return {'outcome': side, 'shares': shares, 'cost': cost, 'fees': 0,
            'condition': 'c', 'entered': 100, 'token': side, **kwargs}


def test_unmatched_first_leg_loss_is_not_removed():
    result = inventory([trade('Up', 10, 4)])
    assert result['paired_shares'] == 0
    assert result['unpaired_cost'] == 4
    assert result['worst_case_loss'] == 4


def test_fifo_paired_and_residual_costs_are_conserved():
    result = inventory([trade('Up', 10, 4), trade('Up', 5, 3), trade('Down', 12, 6)])
    assert result['paired_shares'] == 12
    assert result['paired_cost'] == pytest.approx(11.2)
    assert result['unpaired_cost'] == pytest.approx(1.8)
    assert result['paired_profit_floor'] == pytest.approx(.8)
    assert result['worst_case_loss'] == pytest.approx(1)


def test_random_paths_conserve_cost_and_binary_payout():
    rng = random.Random(912)
    for _ in range(500):
        rows = [trade(rng.choice(['Up','Down']), rng.randint(1,100), rng.uniform(.1,80))
                for _ in range(rng.randint(1,30))]
        result = inventory(rows)
        up = sum(t['shares'] for t in rows if t['outcome'] == 'Up')
        down = sum(t['shares'] for t in rows if t['outcome'] == 'Down')
        cost = sum(t['cost'] for t in rows)
        assert result['paired_shares'] == min(up,down)
        assert result['paired_cost']+result['unpaired_cost'] == pytest.approx(cost)
        assert result['worst_case_loss'] == pytest.approx(max(0,cost-min(up,down)))


def test_hedge_uses_all_in_cost_and_most_expensive_lot():
    plan = hedge_plan([trade('Up', 10, 4), trade('Up', 5, 3)])
    assert plan['outcome'] == 'Down'
    assert plan['shares'] == 15
    assert plan['max_unit_cost'] == pytest.approx(.38)


def test_hedge_possible_without_new_signal_but_not_after_cutoff():
    portfolio = paper.new_state(24)['portfolios']['inventory_pairing']
    rows = [trade('Up', 10, 4)]
    portfolio['positions'] = rows
    assert eligible(portfolio, rows, 130, 0, None, 5)['kind'] == 'HEDGE'
    assert eligible(portfolio, rows, 280, 0, None, 5) is None
    portfolio['halted'] = True
    assert eligible(portfolio, rows, 130, 0, None, 5)['kind'] == 'HEDGE'


def test_cash_reserve_cooldown_and_halt_prevent_new_seeds():
    portfolio = paper.new_state(24)['portfolios']['inventory_pairing']
    assert eligible(portfolio, [], 100, 0, 'Up', 5)['kind'] == 'SEED'
    portfolio['cash'] = 10
    assert eligible(portfolio, [], 100, 0, 'Up', 5) is None
    portfolio['cash'] = 1000
    portfolio['halted'] = True
    assert eligible(portfolio, [], 100, 0, 'Up', 5) is None
    portfolio['halted'] = False
    assert eligible(portfolio, [trade('Up',10,4)], 105, 0, 'Up', 5) is None


def test_settlement_of_two_legs_cannot_create_artificial_drawdown():
    market = {'conditionId': 'c', 'closed': True, 'outcomes': ['Up','Down'], 'outcomePrices': [0,1]}
    rows = [trade('Up',100,40), trade('Down',100,50)]
    results = []
    for ordering in (rows, rows[::-1]):
        portfolio = paper.new_state(24)['portfolios']['inventory_pairing']
        portfolio['positions'] = copy.deepcopy(ordering)
        portfolio['cash'] -= 90
        paper.settle(portfolio, market)
        results.append(paper.stats(portfolio))
        assert not portfolio['halted']
        assert portfolio['max_drawdown'] == 0
        assert portfolio['cash'] == 1010
    assert results[0] == results[1]


def make_book(outcome, ask, stamp):
    return {'timestamp': stamp, 'asset_id': outcome, 'market': 'c', 'min_order_size': 5,
            'asks': [{'price': str(ask), 'size': '1000'}],
            'bids': [{'price': str(ask-.01), 'size': '1000'}]}


def test_prospective_seed_hedge_and_restart_without_double_spending(tmp_path):
    experiment = paper.Experiment(tmp_path, 24)
    portfolio = experiment.state['portfolios']['inventory_pairing']
    market = {'conditionId': 'c', 'slug': 'btc-test'}
    books = {'Up': make_book('Up', .4, 100000), 'Down': make_book('Down', .59, 100000)}
    experiment.inventory_entry(portfolio, market, books, 'Up', 'BTC', 0, 100)
    assert len(portfolio['positions']) == 1
    first = portfolio['positions'][0]
    assert first['leg_kind'] == 'SEED'
    # Expensive opposite leg is refused, original cost remains exposed.
    books['Down']['timestamp'] = 130000
    experiment.inventory_entry(portfolio, market, books, None, 'BTC', 0, 130)
    assert len(portfolio['positions']) == 1
    assert paper.stats(portfolio)['open_risk'] == pytest.approx(5)
    # Price improves later, independent of any future resolution information.
    books['Down'] = make_book('Down', .5, 160000)
    experiment.inventory_entry(portfolio, market, books, None, 'BTC', 0, 160)
    assert len(portfolio['positions']) == 2
    assert portfolio['positions'][1]['shares'] == pytest.approx(first['shares'])
    assert inventory(portfolio['positions'])['paired_profit_floor'] > 0
    restored = paper.Experiment(tmp_path, 24)
    assert restored.state['portfolios']['inventory_pairing'] == portfolio
    assert portfolio['cash']+sum(t['cost'] for t in portfolio['positions']) == pytest.approx(1000)
    paper.settle(portfolio, dict(market, closed=True, outcomes=['Down','Up'], outcomePrices=[1,0]))
    assert paper.stats(portfolio)['realized_pnl'] > 0
    assert portfolio['cash'] == pytest.approx(1000+paper.stats(portfolio)['realized_pnl'])


def test_stale_book_and_insufficient_depth_cannot_hedge(tmp_path):
    experiment = paper.Experiment(tmp_path, 24)
    portfolio = experiment.state['portfolios']['inventory_pairing']
    portfolio['positions'] = [trade('Up', 10, 4)]
    portfolio['cash'] -= 4
    books = {'Down': make_book('Down', .4, 100000)}
    experiment.inventory_entry(portfolio, {'conditionId':'c','slug':'test'}, books, None, 'BTC', 0, 130)
    assert len(portfolio['positions']) == 1
    books['Down']['timestamp'] = 130000
    books['Down']['asks'][0]['size'] = '1'
    experiment.inventory_entry(portfolio, {'conditionId':'c','slug':'test'}, books, None, 'BTC', 0, 130)
    assert len(portfolio['positions']) == 1


def test_repeated_book_cannot_seed_again_after_hedge(tmp_path):
    experiment = paper.Experiment(tmp_path, 24)
    portfolio = experiment.state['portfolios']['inventory_pairing']
    portfolio['positions'] = [trade('Up',10,4,book_timestamp=160000),
                              trade('Down',10,5,book_timestamp=160000)]
    books = {'Up': make_book('Up', .4, 160000)}
    experiment.inventory_entry(portfolio, {'conditionId':'c','slug':'test'}, books, 'Up', 'BTC', 0, 160)
    assert len(portfolio['positions']) == 2


def test_event_disk_error_stops_before_paper_fill(tmp_path, monkeypatch):
    experiment = paper.Experiment(tmp_path, 24)
    def broken(*args, **kwargs):
        raise OSError('disk full')
    monkeypatch.setattr(experiment, 'event', broken)
    portfolio = experiment.state['portfolios']['inventory_pairing']
    with pytest.raises(OSError, match='disk full'):
        experiment.inventory_entry(portfolio, {'conditionId':'c','slug':'test'},
                                   {'Up':make_book('Up',.4,100000)}, 'Up', 'BTC', 0, 100)
    assert portfolio['cash'] == 1000
    assert portfolio['positions'] == []


def test_hedge_disabled_policy_returns_a_seed_instead_of_a_hedge():
    positions = [dict(trade('Up', 10., 5.), entered=100)]
    portfolio = {'cash': 100., 'positions': positions, 'halted': False}
    assert eligible(portfolio, positions, 130, 0, 'Up', 6)['kind'] == 'HEDGE'
    plan = eligible(portfolio, positions, 130, 0, 'Up', 6, dict(POLICY, hedge_enabled=False))
    assert plan['kind'] == 'SEED' and plan['outcome'] == 'Up'
    assert eligible(portfolio, positions, 130, 0, None, 6, dict(POLICY, hedge_enabled=False)) is None


def test_seed_age_min_blocks_early_entries_but_allows_late_ones():
    portfolio = {'cash': 100., 'positions': [], 'halted': False}
    assert eligible(portfolio, [], 90, 0, 'Up', 6, POLICY)['kind'] == 'SEED'
    late = dict(POLICY, seed_age_min=120.)
    assert eligible(portfolio, [], 90, 0, 'Up', 6, late) is None
    assert eligible(portfolio, [], 130, 0, 'Up', 6, late)['kind'] == 'SEED'
