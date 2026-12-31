import asyncio
import json
import math
import pytest

from . import inventory_live as live
from . import paper_24h as paper
from .inventory_policy import eligible, inventory


def make_market(slug='btc-updown-5m-300', condition='0xc', up='tok-up', down='tok-down'):
    return {'slug': slug, 'conditionId': condition, 'closed': False, 'acceptingOrders': True,
            'outcomes': ['Up', 'Down'], 'clobTokenIds': [up, down], 'orderPriceMinTickSize': 0.01}


def make_book(token, condition, ask, stamp, size=1000):
    return {'timestamp': stamp, 'asset_id': token, 'market': condition, 'min_order_size': 5,
            'asks': [{'price': str(ask), 'size': str(size)}],
            'bids': [{'price': str(ask - .01), 'size': str(size)}]}


def books_for(market, up_ask, down_ask, stamp):
    return {'Up': make_book(market['clobTokenIds'][0], market['conditionId'], up_ask, stamp),
            'Down': make_book(market['clobTokenIds'][1], market['conditionId'], down_ask, stamp)}


def run_step(ledger, market, books, direction, executor, now, crypto='BTC'):
    return asyncio.run(ledger.step(market, books, direction, executor, now=now, crypto=crypto))


def test_price_cap_keeps_stressed_unit_cost_within_policy_cap():
    for cap in (.30, .45, .55, .98):
        price = live.price_cap(cap)
        assert price + live.FEE_RATE * price * (1 - price) <= cap + 1e-9
        assert price == pytest.approx(round(price, 2))
    assert live.price_cap(.55) == pytest.approx(.53)
    assert live.price_cap(.98) == pytest.approx(.97)


def test_valid_book_tolerates_exchange_clock_ahead_of_local_clock():
    assert live.valid_book(make_book('tok-up', '0xc', .45, 400700), 'tok-up', '0xc', 400.)
    assert not live.valid_book(make_book('tok-up', '0xc', .45, 405000), 'tok-up', '0xc', 400.)


def test_step_fills_when_book_timestamp_runs_ahead_of_local_clock(tmp_path):
    ledger = live.InventoryLive(tmp_path, hours=24, started=50.)
    market = make_market()
    order = run_step(ledger, market, books_for(market, .40, .59, 400700), 'Up', live.BookExecutor(), 400.)
    assert order['status'] == 'matched' and order['shares'] > 0


def test_simulated_seed_hedge_and_settlement_conserve_cash(tmp_path):
    ledger = live.InventoryLive(tmp_path, hours=24, started=50.)
    market = make_market()
    executor = live.BookExecutor()
    seed = run_step(ledger, market, books_for(market, .40, .59, 400000), 'Up', executor, 400.)
    assert seed['leg_kind'] == 'SEED' and seed['status'] == 'matched' and seed['shares'] > 0
    portfolio = ledger.state['portfolio']
    assert len(portfolio['positions']) == 1 and portfolio['positions'][0]['outcome'] == 'Up'
    assert seed['limit_price'] == pytest.approx(.53)
    assert paper.stats(portfolio)['equity_at_cost'] == pytest.approx(1000.)
    first = portfolio['positions'][0]

    repeated = run_step(ledger, market, books_for(market, .40, .59, 400000), 'Up', executor, 400.)
    assert repeated is None and len(portfolio['positions']) == 1

    hedge = run_step(ledger, market, books_for(market, .40, .50, 430000), None, executor, 430.)
    assert hedge['leg_kind'] == 'HEDGE' and hedge['outcome'] == 'Down'
    assert hedge['shares_limit'] == pytest.approx(first['shares'])
    assert hedge['shares'] == pytest.approx(first['shares'])
    hedge_unit = hedge['limit_price'] + live.FEE_RATE * hedge['limit_price'] * (1 - hedge['limit_price'])
    assert hedge_unit <= .98 - first['cost'] / first['shares'] + 1e-9
    paired = inventory(portfolio['positions'])
    assert paired['paired_shares'] == pytest.approx(first['shares'])
    assert paired['unpaired_cost'] == pytest.approx(0., abs=1e-6)
    assert paired['paired_profit_floor'] > 0
    assert paper.stats(portfolio)['equity_at_cost'] == pytest.approx(1000.)

    closed = dict(market, closed=True, acceptingOrders=False, outcomePrices=['1', '0'])
    changed = ledger.settle([closed])
    assert len(changed) == 2
    summary = paper.stats(portfolio)
    assert summary['pending'] == 0 and summary['closed'] == 2
    assert summary['realized_pnl'] == pytest.approx(paired['paired_profit_floor'], abs=1e-6)
    assert portfolio['cash'] == pytest.approx(1000. + summary['realized_pnl'])
    ledger.settle([closed])
    assert portfolio['cash'] == pytest.approx(1000. + summary['realized_pnl'])


def test_unknown_order_halts_new_entries_and_is_persisted(tmp_path):
    class Exploding:
        async def buy(self, order):
            raise TimeoutError('socket timeout')
    ledger = live.InventoryLive(tmp_path, hours=24, started=50.)
    market = make_market()
    record = run_step(ledger, market, books_for(market, .40, .59, 400000), 'Up', Exploding(), 400.)
    assert record['status'] == 'UNKNOWN' and 'socket timeout' in record['error']
    assert ledger.state['portfolio']['halted'] is True
    assert ledger.state['portfolio']['positions'] == []
    assert ledger.state['orders'][-1]['status'] == 'UNKNOWN'
    other = make_market(slug='btc-updown-5m-600')
    assert run_step(ledger, other, books_for(other, .40, .59, 700000), 'Up', live.BookExecutor(), 700.) is None
    restored = live.InventoryLive(tmp_path, hours=24)
    assert restored.state['portfolio']['halted'] is True
    assert restored.state['orders'][-1]['status'] == 'UNKNOWN'


def test_rejected_order_records_no_position_and_keeps_trading(tmp_path):
    class Rejecting:
        async def buy(self, order):
            return {'status': 'rejected', 'code': 'fak_not_filled',
                    'message': 'no match', 'order_id': None}
    ledger = live.InventoryLive(tmp_path, hours=24, started=50.)
    market = make_market()
    record = run_step(ledger, market, books_for(market, .40, .59, 400000), 'Up', Rejecting(), 400.)
    assert record['status'] == 'rejected' and record['shares'] == 0.
    assert ledger.state['portfolio']['positions'] == []
    assert ledger.state['portfolio']['cash'] == pytest.approx(1000.)
    assert ledger.state['portfolio']['halted'] is False
    other = make_market(slug='btc-updown-5m-600')
    accepted = run_step(ledger, other, books_for(other, .40, .59, 700000), 'Up', live.BookExecutor(), 700.)
    assert accepted['status'] == 'matched'


def test_checkpoint_detects_tampering_and_configuration_change(tmp_path):
    ledger = live.InventoryLive(tmp_path, hours=24, started=50.)
    market = make_market()
    run_step(ledger, market, books_for(market, .40, .59, 400000), 'Up', live.BookExecutor(), 400.)
    restored = live.InventoryLive(tmp_path, hours=24)
    assert restored.state['portfolio'] == ledger.state['portfolio']
    with pytest.raises(ValueError, match='configuration changed'):
        live.InventoryLive(tmp_path, hours=24, mode='LIVE')
    path = tmp_path / 'state.json'
    state = json.loads(path.read_text())
    state['portfolio']['cash'] += 1
    path.write_text(json.dumps(state))
    with pytest.raises(ValueError, match='CHECKPOINT_CORRUPT'):
        live.InventoryLive(tmp_path, hours=24)


def test_accounting_error_does_not_replace_valid_checkpoint(tmp_path):
    ledger = live.InventoryLive(tmp_path, hours=24, started=50.)
    before = ledger.path.read_bytes()
    ledger.state['portfolio']['cash'] -= 1
    with pytest.raises(ValueError, match='INVENTORY_CASH_CONSERVATION'):
        ledger.save()
    assert ledger.path.read_bytes() == before


class FakePost:
    def __init__(self, raw):
        self.raw = raw
        self.calls = []

    async def post_json(self, path, *, json):
        self.calls.append((path, json))
        return self.raw


class FakeContext:
    def __init__(self, raw):
        self.secure_clob = FakePost(raw)
        self.credentials = type('Credentials', (), {'key': 'owner-key'})()


class FakeClient:
    def __init__(self, raw):
        self._ctx = FakeContext(raw)
        self.kwargs = None

    async def create_market_order(self, **kwargs):
        self.kwargs = kwargs
        return 'signed-order'


def test_sdk_executor_converts_matched_fill_and_fee_stress(monkeypatch):
    from polymarket.clients.async_secure import _post_actions
    raw = {'success': True, 'errorMsg': '', 'orderID': '0xabc', 'status': 'matched',
           'makingAmount': '4.0', 'takingAmount': '9.90099',
           'tradeIDs': ['t1'], 'transactionsHashes': []}
    client = FakeClient(raw)
    monkeypatch.setattr(_post_actions, 'build_post_order_request',
                        lambda signed, owner_api_key: ('/order', {'signed': signed, 'key': owner_api_key}))
    order = {'token': 'tok-up', 'amount': 4., 'limit_price': .41, 'at': 100.}
    result = asyncio.run(live.SdkExecutor(client).buy(order))
    assert client.kwargs == dict(token_id='tok-up', side='BUY', amount='4.0',
                                 max_price='0.41', order_type='FAK')
    assert client._ctx.secure_clob.calls == [('/order', {'signed': 'signed-order', 'key': 'owner-key'})]
    assert result['status'] == 'matched' and result['order_id'] == '0xabc'
    assert result['shares'] == pytest.approx(9.90099)
    price = 4.0 / 9.90099
    fee = live.FEE_RATE * price * (1 - price)
    assert result['entry_price'] == pytest.approx(price)
    assert result['fees'] == pytest.approx(9.90099 * fee)
    assert result['cost'] == pytest.approx(4.0 + 9.90099 * fee)
    assert result['price_over_limit'] is False


def test_sdk_executor_reports_rejected_fak_without_fill(monkeypatch):
    from polymarket.clients.async_secure import _post_actions
    monkeypatch.setattr(_post_actions, 'build_post_order_request',
                        lambda signed, owner_api_key: ('/order', {}))
    raw = {'success': False, 'orderID': '', 'status': 'unmatched',
           'errorMsg': 'no orders found to match with FAK order. FAK orders are partially filled or killed if no match is found.',
           'makingAmount': '', 'takingAmount': '', 'tradeIDs': [], 'transactionsHashes': []}
    result = asyncio.run(live.SdkExecutor(FakeClient(raw)).buy(
        {'token': 'tok-up', 'amount': 4., 'limit_price': .41, 'at': 100.}))
    assert result == {'status': 'rejected', 'code': 'unmatched',
                      'message': raw['errorMsg'], 'order_id': None}


def test_step_through_sdk_executor_records_live_fill(tmp_path, monkeypatch):
    from polymarket.clients.async_secure import _post_actions
    raw = {'success': True, 'errorMsg': '', 'orderID': '0xabc', 'status': 'matched',
           'makingAmount': '5.0', 'takingAmount': '12.3',
           'tradeIDs': ['t1'], 'transactionsHashes': []}
    client = FakeClient(raw)
    monkeypatch.setattr(_post_actions, 'build_post_order_request',
                        lambda signed, owner_api_key: ('/order', {}))
    ledger = live.InventoryLive(tmp_path, hours=24, started=50., mode='LIVE')
    market = make_market()
    record = run_step(ledger, market, books_for(market, .40, .59, 400000), 'Up',
                      live.SdkExecutor(client), 400.)
    assert record['status'] == 'matched' and record['order_id'] == '0xabc'
    position = ledger.state['portfolio']['positions'][0]
    assert position['shares'] == pytest.approx(12.3)
    assert ledger.state['portfolio']['cash'] < 1000. - 5.
    assert ledger.state['portfolio']['cash'] + position['cost'] == pytest.approx(1000.)
    events = [json.loads(line) for line in (tmp_path / 'events.jsonl').read_text().splitlines()]
    assert [e['kind'] for e in events if e['kind'] in ('ORDER_SENT', 'ENTRY')] == ['ORDER_SENT', 'ENTRY']


def test_sdk_executor_uses_observed_human_unit_response(monkeypatch):
    """Regression from the 2026-12-25 live probe: 5 shares at 0.01 -> 0.05 / 5."""
    from polymarket.clients.async_secure import _post_actions
    raw = {'success': True, 'errorMsg': '', 'orderID': '0xprobe', 'status': 'matched',
           'makingAmount': '0.05', 'takingAmount': '5',
           'tradeIDs': ['t1'], 'transactionsHashes': []}
    monkeypatch.setattr(_post_actions, 'build_post_order_request',
                        lambda signed, owner_api_key: ('/order', {}))
    result = asyncio.run(live.SdkExecutor(FakeClient(raw)).buy(
        {'token': 'tok-down', 'amount': 0.05, 'limit_price': .01, 'at': 100.}))
    assert result['status'] == 'matched' and result['shares'] == pytest.approx(5.0)
    assert result['entry_price'] == pytest.approx(0.01)
    assert result['cost'] == pytest.approx(0.05 + 5 * live.FEE_RATE * 0.01 * 0.99)


def test_market_fee_schedule_scales_stress_rate_and_price_caps():
    assert paper.market_fee_rate({'feeSchedule': {'rate': 0.01}}) == pytest.approx(0.015)
    assert paper.market_fee_rate({'feeSchedule': {'rate': 0.05}}) == pytest.approx(paper.CONFIG['fee_rate_stress'])
    assert paper.market_fee_rate({'feeSchedule': '{"rate": 0.01, "exponent": 1}'}) == pytest.approx(0.015)
    assert paper.market_fee_rate({}) == paper.CONFIG['fee_rate_stress']
    assert paper.market_fee_rate({'feeSchedule': {'rate': 'nan'}}) == paper.CONFIG['fee_rate_stress']
    assert live.price_cap(0.55, 0.01, 0.015) == pytest.approx(0.54)
    assert live.price_cap(0.55, 0.01) == pytest.approx(0.53)


def test_plan_order_uses_the_market_fee_schedule():
    portfolio = {'cash': 50., 'positions': [], 'halted': False}
    market = make_market()
    market['feeSchedule'] = {'rate': 0.01, 'exponent': 1}
    plan = live.plan_order(portfolio, market, books_for(market, 0.52, 0.49, 400000), 'Up', 400.)
    assert plan['limit_price'] == pytest.approx(0.54)
    assert plan['fee_rate'] == pytest.approx(0.015)
    market['feeSchedule'] = {'rate': 0.05, 'exponent': 1}
    plan = live.plan_order(portfolio, market, books_for(market, 0.52, 0.49, 400000), 'Up', 400.)
    assert plan['limit_price'] == pytest.approx(0.53)
    assert plan['fee_rate'] == pytest.approx(paper.CONFIG['fee_rate_stress'])


def test_cheap_seed_side_buys_the_cheaper_outcome_when_signal_exists():
    portfolio = {'cash': 50., 'positions': [], 'halted': False}
    market = make_market()
    books = books_for(market, 0.40, 0.52, 400000)
    signal_plan = live.plan_order(portfolio, market, books, 'Down', 400., 'BTC')
    cheap_plan = live.plan_order(portfolio, market, books, 'Down', 400., 'BTC', seed_side='cheap')
    assert signal_plan['outcome'] == 'Down'
    assert cheap_plan['outcome'] == 'Up' and cheap_plan['leg_kind'] == 'SEED'
    assert live.plan_order(portfolio, market, books, None, 400., 'BTC', seed_side='cheap') is None


def test_low_reserve_multiple_keeps_a_50_dollar_account_trading_after_losses(tmp_path):
    portfolio = {'cash': 40.0, 'positions': [], 'halted': False}
    frozen = {'seed_budget': 5., 'market_budget': 30., 'max_legs': 6, 'max_seed_price': .55, 'pair_cost_limit': .98,
              'seed_age_max': 180, 'hedge_age_max': 270, 'cooldown': 15, 'max_unpaired_cost': 10.,
              'portfolio_risk_limit': 50., 'reserve_multiple': 9.}
    assert eligible(portfolio, [], 100, 0, 'Up', 5, frozen) is None
    lean = dict(frozen, reserve_multiple=1.)
    assert eligible(portfolio, [], 100, 0, 'Up', 5, lean)['kind'] == 'SEED'
    ledger = live.InventoryLive(tmp_path, hours=24, initial_cash=40., started=50., reserve_multiple=1.)
    assert ledger.state['inventory_policy']['reserve_multiple'] == 1.
    market = make_market()
    seed = run_step(ledger, market, books_for(market, .40, .59, 400000), 'Up', live.BookExecutor(), 400.)
    assert seed['status'] == 'matched' and ledger.state['portfolio']['cash'] < 36.


def test_policy_overrides_parse_and_persist(tmp_path):
    assert live.parse_policy('hedge_enabled=false,seed_age_max=240') == {'hedge_enabled': False, 'seed_age_max': 240}
    assert live.parse_policy('{"hedge_enabled": false}') == {'hedge_enabled': False}
    ledger = live.InventoryLive(tmp_path, hours=24, initial_cash=50., started=50.,
                                policy_overrides={'hedge_enabled': False, 'seed_age_max': 240})
    assert ledger.state['inventory_policy']['hedge_enabled'] is False
    assert ledger.state['inventory_policy']['seed_age_max'] == 240
    with pytest.raises(ValueError, match='UNKNOWN_POLICY_KEY'):
        live.InventoryLive(tmp_path / 'x', hours=24, policy_overrides={'nope': 1})


def test_daily_loss_limit_halts_seeds_then_resumes_next_day(tmp_path, monkeypatch):
    import time as _time
    monkeypatch.setattr(_time, 'strftime', lambda fmt, *a: '2026-12-25' if fmt == '%Y-%m-%d' else _time.strftime(fmt, *a))
    ledger = live.InventoryLive(tmp_path, hours=24, initial_cash=50., started=50., reserve_multiple=1.,
                                policy_overrides={'daily_loss_limit': 15., 'seed_budget': 5.})
    ledger.refresh_daily_halt()
    ledger.state['portfolio']['positions'].append({'condition': '0xc', 'outcome': 'Up', 'shares': 10., 'cost': 5.,
                                                   'entered': 100., 'pnl': -15.5, 'resolved': _time.time()})
    ledger.refresh_daily_halt()
    assert ledger.state['portfolio']['halted'] is True and ledger.state['daily_halt'] is True
    market = make_market(slug='btc-updown-5m-700', condition='0xd')
    assert live.plan_order(ledger.state['portfolio'], market, books_for(market, .40, .59, 760000), 'Up', 760., 'BTC',
                           policy=ledger.policy) is None
    monkeypatch.setattr(_time, 'strftime', lambda fmt, *a: '2026-12-26' if fmt == '%Y-%m-%d' else _time.strftime(fmt, *a))
    ledger.refresh_daily_halt()
    assert ledger.state['portfolio']['halted'] is False and ledger.state['daily_halt'] is False
    assert live.plan_order(ledger.state['portfolio'], market, books_for(market, .40, .59, 760000), 'Up', 760., 'BTC',
                           policy=ledger.policy) is not None


def test_trailing_stop_halts_after_giving_BACK_part_of_the_day_peak(tmp_path):
    ledger = live.InventoryLive(tmp_path, hours=24, initial_cash=50., started=50., reserve_multiple=1.,
                                policy_overrides={'trail_loss_limit': 8., 'seed_budget': 5.})
    ledger.refresh_daily_halt()
    positions = ledger.state['portfolio']['positions']
    positions.append({'condition': '0xa', 'outcome': 'Up', 'shares': 10., 'cost': 5., 'entered': 100., 'pnl': 20.})
    ledger.refresh_daily_halt()
    assert ledger.state['day_peak_pnl'] == 20. and ledger.state['portfolio']['halted'] is False
    positions.append({'condition': '0xb', 'outcome': 'Down', 'shares': 10., 'cost': 5., 'entered': 200., 'pnl': -11.})
    ledger.refresh_daily_halt()
    assert ledger.state['portfolio']['halted'] is True and ledger.state['daily_halt'] is True
