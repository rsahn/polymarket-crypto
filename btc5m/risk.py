"""Risk: block bad entries, and write the morning review of the journals."""
import json
from datetime import datetime, timedelta
from pathlib import Path

DAILY_LOSS_LIMIT = 75.0
MAX_TWAP_AGE = 16.0
MAX_OPEN = 4
LIVE_GAIN_DAYS = 7


def local_day(ts=None):
    return datetime.fromtimestamp(ts or datetime.now().timestamp()).strftime('%Y-%m-%d')


def allow_entry(state, scout, stake):
    if state.get('halted'):
        return False, 'HALTED'
    if state['cash'] < stake:
        return False, 'CASH'
    if len(state['open']) >= MAX_OPEN:
        return False, 'MAX_OPEN'
    if scout is None:
        return False, 'NO_SCOUT'
    if scout['twap_age'] > MAX_TWAP_AGE:
        return False, 'STALE_TWAP'
    if scout['age'] < 180 or scout['remaining'] < 8:
        return False, 'WINDOW'
    if abs(scout.get('lead_bps') or 0) < 6:
        return False, 'LEAD'
    day = local_day()
    realized = state.get('daily_pnl', {}).get(day, 0.0)
    if realized <= -DAILY_LOSS_LIMIT:
        return False, 'DAILY_LOSS'
    return True, 'OK'


def live_gate(state):
    """Real orders stay locked until seven separate local days each closed in profit."""
    days = state.get('daily_pnl') or {}
    ordered = sorted(days)
    if len(ordered) < LIVE_GAIN_DAYS:
        return False, f'need {LIVE_GAIN_DAYS} settled days, have {len(ordered)}'
    last = ordered[-LIVE_GAIN_DAYS:]
    # The seven days must be consecutive and each strictly positive.
    start = datetime.strptime(last[0], '%Y-%m-%d')
    for i, day in enumerate(last):
        expected = (start + timedelta(days=i)).strftime('%Y-%m-%d')
        if day != expected or days[day] <= 0:
            return False, 'seven consecutive profitable days required'
    return True, 'paper week is green; live still requires an explicit unlock'


def morning_review(directory, state, now=None):
    """Summarise yesterday, or today if the review runs before any close."""
    directory = Path(directory)
    now = now or datetime.now()
    target = (now - timedelta(days=1)).strftime('%Y-%m-%d') if now.hour < 12 else now.strftime('%Y-%m-%d')
    events_path = directory / 'events.jsonl'
    trades = []
    if events_path.exists():
        for line in events_path.read_text(encoding='utf-8').splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            if row.get('kind') == 'SETTLE' and local_day(row.get('at')) == target:
                trades.append(row)
    wins = sum(1 for row in trades if row.get('pnl', 0) > 0)
    pnl = sum(row.get('pnl', 0) for row in trades)
    report = {
        'day': target,
        'reviewed_at': now.isoformat(timespec='seconds'),
        'settled': len(trades),
        'wins': wins,
        'pnl': round(pnl, 4),
        'cash': state.get('cash'),
        'open': len(state.get('open') or []),
        'live_gate': live_gate(state)[1],
        'notes': [],
    }
    if trades and wins / len(trades) < 0.45:
        report['notes'].append('win rate under 45 percent')
    if pnl < 0:
        report['notes'].append('day closed red')
    if not trades:
        report['notes'].append('no settlement that day')
    out = directory / 'risk'
    out.mkdir(parents=True, exist_ok=True)
    path = out / f'{target}.json'
    path.write_text(json.dumps(report, indent=2), encoding='utf-8')
    return report
