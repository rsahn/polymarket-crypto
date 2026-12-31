"""24h logical clock on synthetic data; not a market performance measurement."""
import json
from . import paper_24h as paper


def test_unresolved_positions_stay_locked_for_full_logical_day(tmp_path, monkeypatch):
    now = [300000.]
    monkeypatch.setattr(paper.time, 'time', lambda: now[0])
    monkeypatch.setattr(paper.time, 'monotonic', lambda: now[0])
    monkeypatch.setattr(paper.time, 'sleep', lambda seconds: now.__setitem__(0, now[0]+seconds))
    # Exercise checkpoints but coalesce physical barriers in this accelerated
    # fixture. Separate disk/crash tests retain actual fsync behavior.
    monkeypatch.setattr(paper.os, 'fsync', lambda fd: None)
    def fake_get(url, **params):
        if url.endswith('/klines'):
            last = int(now[0]*1000)//60000*60000
            return [[last-(6-i)*60000,0,0,0,str(100+i),0,last-(5-i)*60000-1] for i in range(7)]
        if url.endswith('/markets'):
            slug = params['slug']
            slot = int(slug.rsplit('-',1)[1])
            return [{'conditionId':slug, 'slug':slug, 'closed':False,
                     'acceptingOrders': slot <= now[0] < slot+300,
                     'outcomes':['Up','Down'], 'clobTokenIds':[slug+'|Up',slug+'|Down']}]
        if url.endswith('/book'):
            token = params['token_id'];slug, side = token.split('|')
            price = .4 if side == 'Up' else .59
            return {'asset_id':token, 'market':slug, 'timestamp':int(now[0]*1000),
                    'min_order_size':5, 'asks':[{'price':str(price),'size':'1000'}],
                    'bids':[{'price':str(price-.01),'size':'1000'}]}
        raise AssertionError(url)
    monkeypatch.setattr(paper, 'get', fake_get)
    experiment = paper.Experiment(tmp_path, 24)
    events = {}
    def count_event(kind, **payload):
        events[kind] = events.get(kind,0)+1
    monkeypatch.setattr(experiment, 'event', count_event)
    experiment.run()
    assert now[0]-experiment.state['started'] == 86400
    assert experiment.state['cycles'] == 5760
    assert experiment.state['status'] == 'COMPLETE'
    assert experiment.state['errors'] == 0
    for name, portfolio in experiment.state['portfolios'].items():
        summary = paper.stats(portfolio)
        assert summary['closed'] == 0 and summary['realized_pnl'] == 0
        if name != 'no_trade':
            assert summary['pending'] == 5
            assert summary['cash'] < 1000
            assert summary['cash']+summary['open_cost'] == 1000
    restored = paper.Experiment(tmp_path, 24)
    assert restored.state['portfolios'] == experiment.state['portfolios']
    assert events['RESOLUTION_OBSERVATION'] > 5000
    # Explicitly not a successful economic qualification despite completing time.
    from .production_readiness import paper_result
    assert 'UNRESOLVED_POSITIONS' in paper_result(tmp_path)['reasons']
