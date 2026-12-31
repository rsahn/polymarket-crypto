"""Periodic read-only health check of the forward experiments, with a 15-minute digest.

Every poll seconds it snapshots each experiment (paper runs, simulated 50 $ adapter runs,
book funnel) and appends a line to monitor.log when something changes (new trade, order,
realized PnL, error, stale heartbeat, status change). Every 15 minutes it writes a full
digest to quarter.log so a late reader can see the trajectory without missing a beat.
"""
import argparse
import json
import time
from pathlib import Path

from . import paper_24h as paper

TARGETS = {
    'paper_r4': ('runtime/paper_inventory_24h_r4', 'state.json'),
    'sim50_r4': ('runtime/inventory_live_sim_50_r4', 'state.json'),
    'paper_opt': ('runtime/paper_inventory_24h_opt_r5', 'state.json'),
    'paper_r6': ('runtime/paper_inventory_24h_r6', 'state.json'),
    'sim50_opt': ('runtime/inventory_live_sim_50_opt_r5', 'state.json'),
    'sim50_cheap': ('runtime/inventory_live_sim_50_cheap_r5', 'state.json'),
    'sim50_opt_r6': ('runtime/inventory_live_sim_50_opt_r6', 'state.json'),
    'sim50_cheap_r6': ('runtime/inventory_live_sim_50_cheap_r6', 'state.json'),
    'sim50_hold_r7': ('runtime/inventory_live_sim_50_hold_r7', 'state.json'),
    'sim50_hold_r8': ('runtime/inventory_live_sim_50_hold_r8', 'state.json'),
    'sim50_stable_r9': ('runtime/inventory_live_sim_50_stable_r9', 'state.json'),
    'sim50_stable_hedge_r10': ('runtime/inventory_live_sim_50_stable_hedge_r10', 'state.json'),
    'sim50_stable_hedge80_r11': ('runtime/inventory_live_sim_50_stable_hedge80_r11', 'state.json'),
    'sim50_stable_v2_r12': ('runtime/inventory_live_sim_50_stable_v2_r12', 'state.json'),
    'sim50_stable_v3_r13': ('runtime/inventory_live_sim_50_stable_v3_r13', 'state.json'),
    'sim50_stable_v4_r14': ('runtime/inventory_live_sim_50_stable_v4_r14', 'state.json'),
    'sim50_penny_r15': ('runtime/inventory_live_sim_50_penny_r15', 'state.json'),
    'cap10_r16': ('runtime/inventory_live_sim_250_cap10_r16', 'state.json'),
    'cap20_r17': ('runtime/inventory_live_sim_500_cap20_r17', 'state.json'),
    'penny20_r18': ('runtime/inventory_live_sim_50_penny20_r18', 'state.json'),
    'stable_v5_r19': ('runtime/inventory_live_sim_50_stable_v5_r19', 'state.json'),
    'cap10b_r20': ('runtime/inventory_live_sim_250_cap10b_r20', 'state.json'),
    'stable_v6_r21': ('runtime/inventory_live_sim_50_stable_v6_r21', 'state.json'),
    'cap10c_r22': ('runtime/inventory_live_sim_250_cap10c_r22', 'state.json'),
    'cap20b_r23': ('runtime/inventory_live_sim_500_cap20b_r23', 'state.json'),
    'stable_v7_r24': ('runtime/inventory_live_sim_50_stable_v7_r24', 'state.json'),
    'cap20c_r25': ('runtime/inventory_live_sim_50_cap20c_r25', 'state.json'),
    'stable_v8_r26': ('runtime/inventory_live_sim_50_stable_v8_r26', 'state.json'),
    'cap10d_r27': ('runtime/inventory_live_sim_250_cap10d_r27', 'state.json'),
    'paper_r7': ('runtime/paper_inventory_24h_r7', 'state.json'),
    'funnel_3': ('runtime/book_funnel_3', 'status.json'),
    'cap30_r28': ('runtime/inventory_live_sim_1500_cap30_r28', 'state.json'),
    'cap50_r29': ('runtime/inventory_live_sim_1500_cap50_r29', 'state.json'),
    'cap50b_r30': ('runtime/inventory_live_sim_1500_cap50b_r30', 'state.json'),
    'spot': ('runtime/spot_funnel', 'status.json'),
    'funnel': ('runtime/book_funnel', 'status.json'),
}


def summary(name, state):
    if name == 'funnel' or 'portfolios' not in state and 'portfolio' not in state:
        return {'status': state.get('status'), 'errors': state.get('errors'), 'heartbeat': state.get('heartbeat')}
    if 'portfolio' in state:
        results = paper.stats(state['portfolio'])
        return {'status': state.get('status'), 'cycles': state.get('cycles'), 'errors': state.get('errors'),
                'heartbeat': state.get('heartbeat'), 'orders': len(state.get('orders', [])),
                'trades': results['trades'], 'realized_pnl': results['realized_pnl'], 'cash': results['cash'],
                'halted': results['halted'], 'books': state.get('book_samples')}
    results = {k: paper.stats(v) for k, v in state['portfolios'].items()}
    return {'status': state.get('status'), 'cycles': state.get('cycles'), 'errors': state.get('errors'),
            'heartbeat': state.get('heartbeat'), 'books': state.get('book_samples'),
            'trades': {k: v['trades'] for k, v in results.items()},
            'realized_pnl': {k: v['realized_pnl'] for k, v in results.items()}}


def poll(root, previous, now):
    current, alerts = {}, []
    for name, (directory, state_file) in TARGETS.items():
        path = root / directory / state_file
        try:
            state = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError) as exc:
            current[name] = {'status': 'UNREADABLE', 'error': str(exc)}
            if previous.get(name, {}).get('status') != 'UNREADABLE':
                alerts.append(f'{name}: unreadable state ({exc})')
            continue
        current[name] = summary(name, state)
        heartbeat = current[name].get('heartbeat')
        old = previous.get(name, {})
        if state.get('errors') and state.get('errors') != old.get('errors'):
            alerts.append(f'{name}: errors={state["errors"]}')
        if current[name].get('halted'):
            alerts.append(f'{name}: halted')
        if heartbeat and now - heartbeat > 150 and state.get('status') == 'RUNNING' and old.get('status') == 'RUNNING':
            alerts.append(f'{name}: stale heartbeat {now - heartbeat:.0f}s')
        if old and state.get('status') not in ('RUNNING', None) and old.get('status') != state.get('status'):
            alerts.append(f'{name}: status={state.get("status")}')
        for key in ('trades', 'orders', 'realized_pnl'):
            if key in current[name] and key in old and current[name][key] != old[key]:
                alerts.append(f'{name}: {key} {old[key]} -> {current[name][key]}')
    return current, alerts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--hours', type=float, default=23.)
    parser.add_argument('--poll', type=float, default=60.)
    parser.add_argument('--digest', type=float, default=900.)
    parser.add_argument('--directory', default='runtime/monitor')
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[3]
    directory = Path(args.directory) if Path(args.directory).is_absolute() else root / args.directory
    directory.mkdir(parents=True, exist_ok=True)
    deadline = time.time() + args.hours * 3600
    previous, pending_alerts, next_digest = {}, [], time.time() + args.digest
    log, quarter = directory / 'monitor.log', directory / 'quarter.log'
    while True:
        now = time.time()
        current, alerts = poll(root, previous, now)
        paper.atomic(directory / 'status.json', {'at': now, 'targets': current, 'alerts': alerts[-20:]})
        if alerts:
            pending_alerts.extend(alerts)
            with log.open('a', encoding='utf-8') as stream:
                for alert in alerts:
                    stream.write(json.dumps({'at': now, 'alert': alert}) + '\n')
        if now >= next_digest:
            with quarter.open('a', encoding='utf-8') as stream:
                stream.write(json.dumps({'at': now, 'targets': current, 'alerts': pending_alerts[-40:]}) + '\n')
            pending_alerts, next_digest = [], now + args.digest
        previous = current
        if now >= deadline:
            break
        time.sleep(min(args.poll, max(0., next_digest - time.time()) if args.digest < args.poll else args.poll))


if __name__ == '__main__':
    main()
