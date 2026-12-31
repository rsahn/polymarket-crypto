"""Public Polymarket feeds for the Chainlink BTC/USD 60s TWAP and the CLOB books."""
import json
import math
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

from analysis.d6.real_execution_calibration_v1 import public_dns

HEADERS = {
    'User-Agent': 'Mozilla/5.0',
    'Accept': 'application/json',
    'Referer': 'https://polymarket.com/',
}
# Local DNS still points some Polymarket hosts at a stale address.
DOH_HOSTS = (
    'gamma-api.polymarket.com',
    'polymarket.com',
    'clob.polymarket.com',
)
_doh_cache = {}
_original_getaddrinfo = None


def _doh(host):
    cached = _doh_cache.get(host)
    if cached and cached[0] > time.monotonic():
        return cached[1]
    query = urllib.parse.urlencode({'name': host, 'type': 'A'})
    request = urllib.request.Request(
        'https://cloudflare-dns.com/dns-query?' + query,
        headers={'Accept': 'application/dns-json'},
    )
    with urllib.request.urlopen(request, timeout=5) as response:
        answers = json.load(response).get('Answer', [])
    addresses = [row['data'] for row in answers if row.get('type') == 1]
    if not addresses:
        raise OSError('DOH_EMPTY_' + host)
    _doh_cache[host] = (time.monotonic() + 300, addresses)
    return addresses


def install_dns():
    """Resolve the public Polymarket hosts through Cloudflare when local DNS is stale."""
    global _original_getaddrinfo
    public_dns.install()
    if _original_getaddrinfo is not None:
        return
    _original_getaddrinfo = socket.getaddrinfo

    def patched(host, port, family=0, type=0, proto=0, flags=0):
        if isinstance(host, str) and host in DOH_HOSTS and family in (0, socket.AF_INET):
            try:
                address = _doh(host)[0]
                return _original_getaddrinfo(address, port, family, type, proto, flags)
            except Exception:
                return _original_getaddrinfo(host, port, family, type, proto, flags)
        return _original_getaddrinfo(host, port, family, type, proto, flags)

    socket.getaddrinfo = patched


def get_json(url, timeout=6):
    install_dns()
    request = urllib.request.Request(url, headers=HEADERS)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.load(response)
    except urllib.error.HTTPError as exc:
        if exc.code == 429:
            time.sleep(1.5)
        raise


def iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def slot_now(now=None):
    now = time.time() if now is None else now
    return int(now) // 300 * 300


def slug_for(slot):
    return f'btc-updown-5m-{int(slot)}'


def crypto_price(slot):
    url = (
        'https://polymarket.com/api/crypto/crypto-price?'
        + urllib.parse.urlencode({
            'symbol': 'BTC',
            'eventStartTime': iso(slot),
            'variant': 'fiveminute',
            'endDate': iso(slot + 300),
            'twapEnabled': 'true',
            'twapLookbackSeconds': '60',
        })
    )
    return get_json(url)


def price_history(slot):
    url = (
        'https://polymarket.com/api/crypto/price-history?'
        + urllib.parse.urlencode({
            'symbol': 'BTC',
            'eventStartTime': iso(slot - 120),
            'twapEnabled': 'true',
            'historySeed': 'true',
            'twapLookbackSeconds': '60',
            'variant': 'fiveminute',
            'endDate': iso(slot + 300),
        })
    )
    rows = get_json(url)
    points = []
    for row in rows or []:
        ts = float(row['timestamp']) / 1000.0
        value = float(row['value'])
        if value > 0:
            points.append((ts, value))
    points.sort()
    return points


_market_cache = {'slot': None, 'row': None, 'at': 0.0}


def market(slot):
    if _market_cache['slot'] == slot and _market_cache['row'] is not None and time.time() - _market_cache['at'] < 20:
        return _market_cache['row']
    rows = get_json(
        'https://gamma-api.polymarket.com/markets?'
        + urllib.parse.urlencode({'slug': slug_for(slot)})
    )
    if len(rows) != 1 or rows[0].get('slug') != slug_for(slot):
        return None
    _market_cache['slot'] = slot
    _market_cache['row'] = rows[0]
    _market_cache['at'] = time.time()
    return rows[0]


def closed_market(slug):
    rows = get_json(
        'https://gamma-api.polymarket.com/markets?'
        + urllib.parse.urlencode({'slug': slug, 'closed': 'true'})
    )
    if len(rows) != 1:
        return None
    return rows[0]


def book(token):
    return get_json(
        'https://clob.polymarket.com/book?' + urllib.parse.urlencode({'token_id': token})
    )


def outcomes(market_row):
    labels = market_row['outcomes']
    tokens = market_row['clobTokenIds']
    if isinstance(labels, str):
        labels = json.loads(labels)
    if isinstance(tokens, str):
        tokens = json.loads(tokens)
    return dict(zip(labels, tokens))


def fee_rate(market_row):
    schedule = market_row.get('feeSchedule') or {}
    if isinstance(schedule, str):
        schedule = json.loads(schedule)
    try:
        rate = float(schedule['rate'])
    except (TypeError, ValueError, KeyError):
        return 0.05
    if rate < 0 or rate > 1:
        return 0.05
    return rate


_sigma_cache = {'at': 0.0, 'value': 1.0e-4}


def spot_sigma():
    """BTC spot volatility per sqrt-second. Used only to scale uncertainty, not as the settlement price."""
    if time.time() - _sigma_cache['at'] < 30 and _sigma_cache['value']:
        return _sigma_cache['value']
    rows = get_json('https://api.binance.com/api/v3/klines?symbol=BTCUSDT&interval=1m&limit=30')
    closes = [float(row[4]) for row in rows if float(row[4]) > 0]
    rets = []
    for left, right in zip(closes, closes[1:]):
        rets.append(math_log_return(left, right))
    if len(rets) < 8:
        return 1.0e-4
    mean = sum(rets) / len(rets)
    var = sum((r - mean) ** 2 for r in rets) / (len(rets) - 1)
    per_minute = var ** 0.5
    value = max(6e-5, min(4e-4, per_minute / (60 ** 0.5)))
    _sigma_cache['at'] = time.time()
    _sigma_cache['value'] = value
    return value


def math_log_return(left, right):
    return math.log(right / left)


def winner_from_market(market_row):
    if not market_row or market_row.get('closed') is not True:
        return None
    labels = market_row.get('outcomes')
    prices = market_row.get('outcomePrices')
    if isinstance(labels, str):
        labels = json.loads(labels)
    if isinstance(prices, str):
        prices = json.loads(prices)
    values = [float(p) for p in prices]
    if sorted(values) != [0.0, 1.0] or set(labels) != {'Up', 'Down'}:
        return None
    return labels[values.index(1.0)]
