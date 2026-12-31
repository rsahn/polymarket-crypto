import json
import time
import pytest
from .paper_24h import CONFIG, Experiment, fill, new_state, payout, settle, signal, stats


def book():
    return {'timestamp': 100000, 'asks': [{'price': '.51', 'size': '100'},
                                        {'price': '.50', 'size': '100'}],
            'bids': [{'price': '.49', 'size': '100'}]}


def test_depth_fees_slippage_and_budget():
    trade = fill(book(), 10, 100000)
    assert trade['cost'] == pytest.approx(10)
    assert trade['entry_price'] == pytest.approx(.505)
    assert trade['shares'] < 10/.505
    assert trade['fees'] > 0
    shallow = book(); shallow['asks'] = [{'price': '.50', 'size': '1'}]
    assert fill(shallow, 10, 100000) is None


def test_stale_crossed_and_nonfinite_books_rejected():
    assert fill(book(), 10, 120000) is None
    bad = book(); bad['bids'][0]['price'] = '.51'
    assert fill(bad, 10, 100000) is None
    bad = book(); bad['asks'][0]['size'] = 'nan'
    assert fill(bad, 10, 100000) is None


def test_book_stamped_slightly_ahead_of_local_clock_is_accepted():
    ahead = book(); ahead['timestamp'] = 101500
    assert fill(ahead, 10, 100000) is not None
    too_far = book(); too_far['timestamp'] = 103000
    assert fill(too_far, 10, 100000) is None


def test_no_early_or_wrong_market_resolution():
    market = {'conditionId': 'c', 'closed': False, 'outcomes': '["Down", "Up"]',
              'outcomePrices': '["0", "1"]'}
    assert payout(market, 'c', 'Up') is None
    market['closed'] = True
    assert payout(market, 'other', 'Up') is None
    assert payout(market, 'c', 'Up') == 1
    market['outcomePrices'] = '["0.05", "0.95"]'
    assert payout(market, 'c', 'Up') is None


def test_settlement_idempotent_cash_conservation():
    portfolio = new_state(24)['portfolios']['dual_momentum']
    trade = fill(book(), 10, 100000)
    trade.update(condition='c', outcome='Up')
    portfolio['positions'].append(trade); portfolio['cash'] -= trade['cost']
    assert stats(portfolio)['equity_at_cost'] == pytest.approx(1000)
    market = {'conditionId': 'c', 'closed': True, 'outcomes': ['Up','Down'], 'outcomePrices': [1,0]}
    settle(portfolio, market); settle(portfolio, market)
    assert portfolio['cash'] == pytest.approx(1000+trade['pnl'])
    assert stats(portfolio)['pending'] == 0


def test_signal_never_uses_unfinished_candle_and_requires_full_history():
    rows = [[i*60000, 0, 0, 0, str(100+i), 0, (i+1)*60000-1] for i in range(6)]
    assert signal(rows, 300000, .0006) == 'Up'
    rows[-1][4] = '.001'
    assert signal(rows, 300000, .0006) == 'Up'
    assert signal(rows[:4], 300000, .0006) is None
    assert signal(rows, 600000, .0006) is None


def test_restart_keeps_cash_deadline_and_seen(tmp_path):
    first = Experiment(tmp_path, 24)
    first.state['portfolios']['dual_momentum']['cash'] = 987
    first.state['portfolios']['dual_momentum']['positions'] = [dict(outcome='Up', shares=20, cost=13, fees=0, condition='c')]
    first.state['portfolios']['dual_momentum']['seen'] = ['market']
    first.save()
    again = Experiment(tmp_path, 1)
    assert again.state['deadline'] == first.state['deadline']
    assert again.state['portfolios']['dual_momentum']['cash'] == 987
    assert again.state['portfolios']['dual_momentum']['seen'] == ['market']


def test_expired_experiment_does_not_open_positions(tmp_path, monkeypatch):
    experiment = Experiment(tmp_path, 1)
    experiment.state['deadline'] = time.time()-1
    monkeypatch.setattr(experiment, 'observe', lambda *args: pytest.fail('entry after deadline'))
    experiment.run()
    assert experiment.state['status'] == 'COMPLETE'


def test_drawdown_latches_stop_without_resetting_capital():
    portfolio = new_state(24)['portfolios']['dual_momentum']
    portfolio['cash'] -= 60
    portfolio['positions'].append({'condition': 'c', 'outcome': 'Up', 'shares': 100,
                                   'cost': 60, 'fees': 1})
    settle(portfolio, {'conditionId': 'c', 'closed': True,
                       'outcomes': ['Up','Down'], 'outcomePrices': [0,1]})
    assert portfolio['halted']
    assert portfolio['cash'] == 940
    assert portfolio['max_drawdown'] == 60
