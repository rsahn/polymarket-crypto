"""Read-only recorder of 5m crypto order books for offline replay of policy variants.

Samples both outcome books once per poll while the slot is young enough to matter,
with the momentum direction, so that inventory variants can be replayed on the same
snapshots without touching the running paper/live experiments.
"""
import argparse
import json
import time
import urllib.error
from pathlib import Path

from . import paper_24h as paper
from . import public_dns

LEVELS = 8
AGE_MIN = 40.
AGE_MAX = 290.


def top(book):
    asks = sorted(((float(x['price']), float(x['size'])) for x in book.get('asks', [])), key=lambda x: x[0])
    bids = sorted(((float(x['price']), float(x['size'])) for x in book.get('bids', [])), key=lambda x: -x[0])
    return {'timestamp': book.get('timestamp'), 'min_order_size': book.get('min_order_size'),
            'asks': [[p, q] for p, q in asks[:LEVELS]], 'bids': [[p, q] for p, q in bids[:LEVELS]]}


def sample(crypto, threshold):
    rows = paper.get('https://api.binance.com/api/v3/klines', symbol=crypto + 'USDT', interval='1m', limit=7)
    now = time.time()
    slot = int(now) // 300 * 300
    record = {'at': now, 'crypto': crypto, 'slot': slot, 'age': round(now - slot, 2)}
    if not AGE_MIN <= now - slot <= AGE_MAX:
        return record
    direction = paper.signal(rows, int(now * 1000), threshold)
    record['direction'] = direction
    slug = f'{crypto.lower()}-updown-5m-{slot}'
    markets = paper.get('https://gamma-api.polymarket.com/markets', slug=slug)
    if len(markets) != 1 or markets[0].get('slug') != slug or markets[0].get('closed') or not markets[0].get('acceptingOrders'):
        record['missing'] = True
        return record
    market = markets[0]
    labels, tokens = paper.array(market['outcomes']), paper.array(market['clobTokenIds'])
    if set(labels) != {'Up', 'Down'} or len(tokens) != 2:
        record['missing'] = True
        return record
    books = {}
    for label, token in zip(labels, tokens):
        book = paper.get('https://clob.polymarket.com/book', token_id=token)
        if book.get('asset_id') != token or book.get('market') != market['conditionId']:
            raise ValueError('BOOK_IDENTITY')
        books[label] = top(book)
    record.update(condition=market['conditionId'], tick=float(market.get('orderPriceMinTickSize') or 0.01),
                  books=books, fetched=time.time())
    return record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--directory', default='runtime/book_funnel')
    parser.add_argument('--hours', type=float, default=24)
    parser.add_argument('--poll', type=float, default=paper.CONFIG['poll_seconds'])
    parser.add_argument('--cryptos', default='BTC,ETH,SOL,XRP,DOGE')
    args = parser.parse_args()
    public_dns.install()
    directory = Path(args.directory)
    directory.mkdir(parents=True, exist_ok=True)
    deadline = time.time() + args.hours * 3600
    cryptos = {k: paper.CRYPTOS[k] for k in args.cryptos.split(',') if k}
    errors = 0
    with (directory / 'samples.jsonl').open('a', encoding='utf-8') as stream:
        while time.time() < deadline and not (directory / 'STOP').exists():
            cycle = time.time()
            for crypto, threshold in cryptos.items():
                try:
                    stream.write(json.dumps(sample(crypto, threshold), allow_nan=False) + '\n')
                    stream.flush()
                except (urllib.error.URLError, TimeoutError, ValueError, KeyError, TypeError) as exc:
                    errors += 1
                    stream.write(json.dumps({'at': time.time(), 'crypto': crypto, 'error': f'{type(exc).__name__}: {exc}'}) + '\n')
                    stream.flush()
            paper.atomic(directory / 'status.json', {'status': 'RUNNING', 'heartbeat': time.time(), 'errors': errors,
                                                       'deadline': deadline})
            time.sleep(min(args.poll, max(0., deadline - time.time())))
    paper.atomic(directory / 'status.json', {'status': 'STOPPED' if (directory / 'STOP').exists() else 'COMPLETE',
                                              'heartbeat': time.time(), 'errors': errors, 'deadline': deadline})


if __name__ == '__main__':
    main()
