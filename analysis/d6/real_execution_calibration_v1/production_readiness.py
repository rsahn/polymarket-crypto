"""Read-only deployment audit. Never arms a wallet or promotes a paper result."""
import argparse
import json
from pathlib import Path
import time
import xml.etree.ElementTree as ET
from .paper_24h import atomic, get, preflight, state_digest, check_accounting, stats


def connectivity():
    result = {'checked_at': time.time(), 'public_data': False, 'trading_eligible': False}
    try:
        value = get('https://polymarket.com/api/geoblock')
        result['geoblock'] = {k: value.get(k) for k in ('blocked', 'country', 'region')}
        result['trading_eligible'] = value.get('blocked') is False
    except Exception as exc:
        result['eligibility_error'] = str(exc)
    try:
        result['preflight'] = preflight()
        result['public_data'] = True
    except Exception as exc:
        result['public_data_error'] = str(exc)
    return result


def tests_result(path):
    if path is None or not Path(path).exists():
        return {'passed': False, 'reason': 'MISSING_TEST_REPORT'}
    root = ET.parse(path).getroot()
    suites = list(root.iter('testsuite'))
    totals = {key: sum(int(s.get(key, 0)) for s in suites)
              for key in ('tests', 'failures', 'errors', 'skipped')}
    return {**totals, 'passed': totals['tests'] > 0 and totals['failures'] == totals['errors'] == 0,
            'artifact': str(Path(path).resolve()), 'mtime': Path(path).stat().st_mtime}


def paper_result(directory):
    path = Path(directory) / 'state.json'
    if not path.exists():
        return {'qualified': False, 'reasons': ['NO_FORWARD_RUN']}
    try:
        state = json.loads(path.read_text())
        if state.pop('checkpoint_sha256', None) != state_digest(state):
            raise ValueError('CHECKPOINT_CORRUPT_OR_LEGACY')
        check_accounting(state)
        duration = state['deadline']-state['started']
        reasons = []
        if state['status'] != 'COMPLETE' or state['heartbeat'] < state['deadline']:
            reasons.append('FORWARD_RUN_INCOMPLETE')
        if duration < 86400:
            reasons.append('LESS_THAN_24H')
        if state['errors'] or state['max_cycle_gap'] > 60:
            reasons.append('DATA_GAPS_OR_ERRORS')
        if state['book_samples'] < 1440:
            reasons.append('INSUFFICIENT_BOOK_COVERAGE')
        summaries = {name: stats(p) for name,p in state['portfolios'].items()}
        if any(s['pending'] for s in summaries.values()):
            reasons.append('UNRESOLVED_POSITIONS')
        if not any(s['closed'] for s in summaries.values()):
            reasons.append('NO_SETTLED_TRADES')
        return {'qualified': not reasons, 'reasons': reasons, 'results': summaries,
                'duration_seconds': duration,
                'note': '24h is an exploratory observation, not proof of durable profitability'}
    except (ValueError, KeyError, TypeError) as exc:
        return {'qualified': False, 'reasons': [str(exc)]}


def verdict(network, tests, paper):
    blockers = []
    if not network.get('trading_eligible'):
        blockers.append('TRADING_ACCESS_BLOCKED_OR_UNKNOWN')
    if not network.get('public_data'):
        blockers.append('PUBLIC_DATA_UNAVAILABLE')
    if not tests.get('passed'):
        blockers.append('TEST_SUITE_NOT_PASSING')
    if not paper.get('qualified'):
        blockers.append('FORWARD_VALIDATION_MISSING')
    # This candidate has deliberately no live bridge. Paper fills cannot prove
    # acknowledgement, actual fills, cancellations, fees or settlement custody.
    blockers.extend(['INVENTORY_LIVE_ADAPTER_NOT_QUALIFIED', 'MULTIDAY_NET_EDGE_NOT_ESTABLISHED'])
    return {'checked_at': time.time(), 'production_ready': False,
            'paper_launch_ready': network.get('public_data') is True and tests.get('passed') is True,
            'blockers': blockers, 'connectivity': network, 'tests': tests, 'paper': paper,
            'real_orders_sent': False}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--experiment', default='runtime/paper_inventory_24h')
    parser.add_argument('--tests', type=Path)
    parser.add_argument('--output', type=Path, default=Path('runtime/production_readiness.json'))
    args = parser.parse_args()
    result = verdict(connectivity(), tests_result(args.tests), paper_result(args.experiment))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    atomic(args.output, result)
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
