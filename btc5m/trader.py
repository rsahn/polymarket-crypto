"""Trader: paper-buy a side only when it is more than 5 points cheap after fees, and never above 70 cents."""
import math

MAX_ASK = 0.70
MIN_EDGE = 0.05
MIN_PROB = 0.75
MIN_LEAD_BPS = 6.0
STAKE = 15.0
SLIPPAGE = 0.005
MIN_PRICE = 0.02
DEPTH_FRACTION = 0.25
CLOCK_SKEW_MS = 2000


def fee_per_share(price, rate):
    return rate * price * (1.0 - price)


def unit_cost(ask, rate):
    price = ask + SLIPPAGE
    return price + fee_per_share(price, rate)


def best_ask(book):
    asks = book.get('asks') or []
    if not asks:
        return None
    return min(float(level['price']) for level in asks)


def signal(scout, books, rate):
    """Return the cheap side, or None. books maps Up/Down to CLOB books."""
    if not scout or abs(scout.get('lead_bps') or 0) < MIN_LEAD_BPS:
        return None
    choices = []
    for side, prob in (('Up', scout['p_up']), ('Down', scout['p_down'])):
        ask = best_ask(books.get(side) or {})
        if ask is None or ask > MAX_ASK or ask < MIN_PRICE or prob < MIN_PROB:
            continue
        cost = unit_cost(ask, rate)
        edge = prob - cost
        if edge > MIN_EDGE:
            choices.append({
                'side': side,
                'ask': ask,
                'prob': prob,
                'unit_cost': cost,
                'edge': edge,
            })
    if not choices:
        return None
    choices.sort(key=lambda row: row['edge'], reverse=True)
    return choices[0]


def paper_fill(book, budget, now_ms, rate, max_ask=MAX_ASK):
    """Take at most 25% of each ask level, with slippage and the market taker fee."""
    skew = int(now_ms) - int(book.get('timestamp', 0))
    if not math.isfinite(budget) or budget <= 0 or not -CLOCK_SKEW_MS <= skew <= 10000:
        return None
    asks = sorted((float(x['price']), float(x['size'])) for x in book.get('asks', []))
    bids = sorted((float(x['price']), float(x['size'])) for x in book.get('bids', []))
    if not asks or not bids or asks[0][0] <= bids[-1][0]:
        return None
    shares = cost = fees = 0.0
    for raw, size in asks:
        price = raw + SLIPPAGE
        if price > max_ask or price < MIN_PRICE:
            break
        fee = fee_per_share(price, rate)
        quantity = min(size * DEPTH_FRACTION, (budget - cost) / (price + fee))
        if quantity <= 0:
            break
        shares += quantity
        fees += quantity * fee
        cost += quantity * (price + fee)
        if cost >= budget * 0.95:
            break
    if cost < budget * 0.95 or shares < float(book.get('min_order_size') or 0) or shares <= 0:
        return None
    return {
        'shares': shares,
        'cost': cost,
        'fees': fees,
        'entry_price': (cost - fees) / shares,
    }
