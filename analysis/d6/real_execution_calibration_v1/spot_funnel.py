"""Read-only recorder of Binance spot prices for the book/spot latency study.

One JSON line per poll: at (epoch) and prices (crypto -> last price).
Polled every second so the lag between the spot move and the Polymarket 5m book
recorded by book_funnel.py can be measured offline.
"""
import argparse
import json
import time
import urllib.error
from pathlib import Path

from . import paper_24h as paper
from . import public_dns


def prices(cryptos):
    symbols = json.dumps([c + 'USDT' for c in cryptos], separators=(',', ':'))
    rows = paper.get('https://api.binance.com/api/v3/ticker/price', symbols=symbols)
    out = {}
    for row in rows:
        symbol = str(row.get('symbol', ''))
        if symbol.endswith('USDT'):
            crypto = symbol[:-4]
            if crypto in cryptos:
                value = float(row['price'])
                if value > 0:
                    out[crypto] = value
    return out, time.time()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--directory', default='runtime/spot_funnel')
    parser.add_argument('--hours', type=float, default=24)
    parser.add_argument('--poll', type=float, default=1.)
    parser.add_argument('--cryptos', default='BTC,ETH,SOL,XRP,DOGE')
    args = parser.parse_args()
    public_dns.install()
    directory = Path(args.directory)
    directory.mkdir(parents=True, exist_ok=True)
    deadline = time.time() + args.hours * 3600
    cryptos = [k for k in args.cryptos.split(',') if k]
    errors = 0
    with (directory / 'ticks.jsonl').open('a', encoding='utf-8') as stream:
        while time.time() < deadline and not (directory / 'STOP').exists():
            try:
                values, at = prices(cryptos)
                stream.write(json.dumps({'at': at, 'prices': values}, allow_nan=False) + '\n')
                stream.flush()
            except (urllib.error.URLError, TimeoutError, ValueError, KeyError, TypeError) as exc:
                errors += 1
                stream.write(json.dumps({'at': time.time(), 'error': type(exc).__name__ + ' ' + str(exc)}) + '\n')
                stream.flush()
            paper.atomic(directory / 'status.json', {'status': 'RUNNING', 'heartbeat': time.time(), 'errors': errors,
                                                       'deadline': deadline})
            time.sleep(min(args.poll, max(0., deadline - time.time())))
    paper.atomic(directory / 'status.json', {'status': 'STOPPED' if (directory / 'STOP').exists() else 'COMPLETE',
                                              'heartbeat': time.time(), 'errors': errors, 'deadline': deadline})


if __name__ == '__main__':
    main()
