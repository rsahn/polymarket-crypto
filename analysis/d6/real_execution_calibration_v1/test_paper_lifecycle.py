import json
import pytest
from . import paper_24h as paper
from .production_readiness import verdict, paper_result
from .test_inventory_policy import make_book


def test_corrupt_checkpoint_never_restarts_with_fresh_capital(tmp_path):
    experiment = paper.Experiment(tmp_path, 24)
    state = json.loads(experiment.path.read_text())
    state['portfolios']['dual_momentum']['cash'] += 1000
    experiment.path.write_text(json.dumps(state))
    with pytest.raises(ValueError, match='CHECKPOINT_CORRUPT'):
        paper.Experiment(tmp_path, 24)


def test_in_memory_accounting_error_does_not_replace_valid_checkpoint(tmp_path):
    experiment = paper.Experiment(tmp_path, 24)
    original = experiment.path.read_bytes()
    experiment.state['portfolios']['dual_momentum']['cash'] -= 1
    with pytest.raises(ValueError, match='CASH_CONSERVATION'):
        experiment.save()
    assert experiment.path.read_bytes() == original


def test_full_cycle_shares_books_across_policies_and_settles(tmp_path, monkeypatch):
    now = [400.]
    monkeypatch.setattr(paper.time, 'time', lambda: now[0])
    monkeypatch.setattr(paper, 'CRYPTOS', {'BTC': .0006})
    market = {'conditionId': 'c', 'slug': 'btc-updown-5m-300', 'closed': False,
              'acceptingOrders': True, 'outcomes': ['Up','Down'], 'clobTokenIds': ['Up','Down']}
    calls = []
    def fake_get(url, **params):
        calls.append((url, params))
        if url.endswith('/klines'):
            return [[i*60000,0,0,0,str(100+i),0,(i+1)*60000-1] for i in range(7)]
        if url.endswith('/markets'):
            return [market]
        if url.endswith('/book'):
            side = params['token_id']
            price = (.4 if side == 'Up' else .59) if now[0] == 400 else (.49 if side == 'Up' else .5)
            return make_book(side, price, int(now[0]*1000))
        raise AssertionError(url)
    monkeypatch.setattr(paper, 'get', fake_get)
    experiment = paper.Experiment(tmp_path, 24)
    experiment.cycle()
    portfolios = experiment.state['portfolios']
    assert [len(portfolios[k]['positions']) for k in paper.STRATEGIES] == [1,1,1,0]
    assert sum(url.endswith('/book') for url,p in calls) == 2
    now[0] = 430
    experiment.cycle()
    assert [len(portfolios[k]['positions']) for k in paper.STRATEGIES] == [1,1,2,0]
    now[0] = 601
    market.update(closed=True, acceptingOrders=False, outcomePrices=[0,1])
    experiment.cycle()
    assert paper.stats(portfolios['inventory_pairing'])['realized_pnl'] > 0
    assert paper.stats(portfolios['dual_momentum'])['realized_pnl'] < 0
    assert paper.stats(portfolios['no_trade'])['cash'] == 1000
    assert all(paper.stats(p)['pending'] == 0 for p in portfolios.values())
    restored = paper.Experiment(tmp_path, 24)
    assert restored.state['portfolios'] == portfolios
    assert restored.state['deadline'] == experiment.state['deadline']
    events = [json.loads(line) for line in (tmp_path/'events.jsonl').read_text().splitlines()]
    assert any(e['kind'] == 'RESOLUTION_OBSERVATION' for e in events)


def test_blocked_access_and_missing_run_cannot_be_production_ready(tmp_path):
    paper_verdict = paper_result(tmp_path)
    result = verdict({'trading_eligible':False,'public_data':False}, {'passed':True}, paper_verdict)
    assert not result['production_ready'] and not result['paper_launch_ready']
    assert 'TRADING_ACCESS_BLOCKED_OR_UNKNOWN' in result['blockers']
    assert 'FORWARD_VALIDATION_MISSING' in result['blockers']


def test_green_paper_flags_cannot_qualify_unimplemented_live_bridge():
    result = verdict({'trading_eligible':True,'public_data':True}, {'passed':True}, {'qualified':True})
    assert result['paper_launch_ready']
    assert not result['production_ready']
    assert 'INVENTORY_LIVE_ADAPTER_NOT_QUALIFIED' in result['blockers']


def test_min_order_size_and_duplicate_depth_rejected():
    book = make_book('Up', .4, 100000)
    book['min_order_size'] = 100
    assert paper.fill(book, 5, 100000) is None
    book['min_order_size'] = 5
    book['asks'] *= 2
    assert paper.fill(book, 5, 100000) is None
    assert paper.fill(make_book('Up', .4, 100000 + paper.CLOCK_SKEW_MS + 1), 5, 100000) is None


def test_settlement_asks_gamma_for_the_closed_market(tmp_path, monkeypatch):
    now = [400.]
    monkeypatch.setattr(paper.time, 'time', lambda: now[0])
    monkeypatch.setattr(paper, 'CRYPTOS', {'BTC': .0006})
    market = {'conditionId': 'c', 'slug': 'btc-updown-5m-300', 'closed': False,
              'acceptingOrders': True, 'outcomes': ['Up', 'Down'], 'clobTokenIds': ['Up', 'Down']}
    closed = dict(market, closed=True, acceptingOrders=False, outcomePrices=[0, 1])
    calls = []
    def fake_get(url, **params):
        calls.append((url, params))
        if url.endswith('/klines'):
            return [[i*60000, 0, 0, 0, str(100+i), 0, (i+1)*60000-1] for i in range(7)]
        if url.endswith('/markets'):
            # Like Gamma: the slug query only reaches a resolved market with closed=true.
            return [closed] if params.get('closed') == 'true' else [market]
        if url.endswith('/book'):
            side = params['token_id']
            return make_book(side, .4 if side == 'Up' else .59, int(now[0]*1000))
        raise AssertionError(url)
    monkeypatch.setattr(paper, 'get', fake_get)
    experiment = paper.Experiment(tmp_path, 24)
    experiment.cycle()
    assert paper.stats(experiment.state['portfolios']['inventory_pairing'])['pending'] == 1
    now[0] = 601
    experiment.cycle()
    stats = paper.stats(experiment.state['portfolios']['inventory_pairing'])
    assert stats['pending'] == 0 and stats['closed'] == 1
    assert any(url.endswith('/markets') and params.get('closed') == 'true' for url, params in calls)
