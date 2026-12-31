import math
import unittest

from btc5m import multi_run, risk, scout, trader


class ScoutTests(unittest.TestCase):
    def test_probability_rises_when_twap_leads(self):
        low = scout.probability_up(100.0, 100.2, 40, 8e-5)
        high = scout.probability_up(100.4, 100.2, 40, 8e-5)
        self.assertGreater(high, low)
        self.assertGreater(high, 0.5)
        self.assertLess(low, 0.5)

    def test_late_lead_is_almost_certain(self):
        p = scout.probability_up(101.0, 100.0, 8, 8e-5)
        self.assertGreater(p, 0.9)

    def test_observe_needs_a_beat(self):
        self.assertIsNone(scout.observe(0, 10, None, [(9, 100.0)]))


class TraderTests(unittest.TestCase):
    def test_rejects_price_above_seventy_cents(self):
        scout_row = {'p_up': 0.95, 'p_down': 0.05}
        books = {
            'Up': {'asks': [{'price': '0.71', 'size': '100'}]},
            'Down': {'asks': [{'price': '0.40', 'size': '100'}]},
        }
        self.assertIsNone(trader.signal(scout_row, books, 0.05))

    def test_requires_five_points_after_fees(self):
        scout_row = {'p_up': 0.60, 'p_down': 0.40}
        books = {
            'Up': {'asks': [{'price': '0.58', 'size': '100'}]},
            'Down': {'asks': [{'price': '0.50', 'size': '100'}]},
        }
        self.assertIsNone(trader.signal(scout_row, books, 0.05))

    def test_signals_a_cheap_side(self):
        scout_row = {'p_up': 0.80, 'p_down': 0.20, 'lead_bps': 8.0}
        books = {
            'Up': {'asks': [{'price': '0.60', 'size': '200'}]},
            'Down': {'asks': [{'price': '0.42', 'size': '200'}]},
        }
        chosen = trader.signal(scout_row, books, 0.05)
        self.assertEqual(chosen['side'], 'Up')
        self.assertGreater(chosen['edge'], 0.05)
        self.assertLessEqual(chosen['ask'], 0.70)

    def test_rejects_a_coin_flip_even_when_the_ask_is_cheap(self):
        scout_row = {'p_up': 0.52, 'p_down': 0.48, 'lead_bps': 1.0}
        books = {
            'Up': {'asks': [{'price': '0.23', 'size': '400'}]},
            'Down': {'asks': [{'price': '0.78', 'size': '400'}]},
        }
        self.assertIsNone(trader.signal(scout_row, books, 0.05))

    def test_paper_fill_respects_stake_and_cap(self):
        book = {
            'timestamp': 1_000_000,
            'min_order_size': 5,
            'asks': [{'price': '0.50', 'size': '400'}],
            'bids': [{'price': '0.49', 'size': '400'}],
        }
        fill = trader.paper_fill(book, 15, 1_000_000, 0.05)
        self.assertIsNotNone(fill)
        self.assertGreaterEqual(fill['cost'], 15 * 0.95)
        self.assertLessEqual(fill['entry_price'], 0.70)
        self.assertTrue(math.isfinite(fill['shares']))


class RiskTests(unittest.TestCase):
    def test_live_gate_needs_seven_green_days(self):
        state = {'daily_pnl': {f'2026-12-{day:02d}': 1.0 for day in range(20, 26)}}
        ok, _ = risk.live_gate(state)
        self.assertFalse(ok)
        state['daily_pnl']['2026-12-26'] = 2.0
        ok, _ = risk.live_gate(state)
        self.assertTrue(ok)
        state['daily_pnl']['2026-12-26'] = -1.0
        ok, _ = risk.live_gate(state)
        self.assertFalse(ok)


class LeadFadeTests(unittest.TestCase):
    def test_skips_when_signed_lead_fades_by_two_point_five(self):
        beat = 100.0
        now = 180.0
        points = [(now - 60.0, 100.12), (now, 100.09)]
        fade = multi_run.signed_lead_fade(points, beat, now, 'Up')
        self.assertGreaterEqual(fade, 2.5)
        self.assertEqual(multi_run.LEAD_FADE_BPS, 2.5)

    def test_keeps_entry_when_lead_is_stable(self):
        beat = 100.0
        now = 180.0
        points = [(now - 60.0, 100.10), (now, 100.10)]
        fade = multi_run.signed_lead_fade(points, beat, now, 'Up')
        self.assertLess(fade, 2.5)

    def test_down_side_uses_signed_lead(self):
        beat = 100.0
        now = 180.0
        points = [(now - 60.0, 99.88), (now, 99.91)]
        fade = multi_run.signed_lead_fade(points, beat, now, 'Down')
        self.assertGreaterEqual(fade, 2.5)


class EthProbTests(unittest.TestCase):
    def test_eth_requires_ninety_three(self):
        self.assertEqual(multi_run.min_prob_for('ETH'), 0.93)
        self.assertEqual(multi_run.ETH_MIN_PROB, 0.93)

    def test_other_cryptos_keep_seventy(self):
        for symbol in ('BTC', 'SOL', 'XRP', 'DOGE', 'HYPE', 'ZEC'):
            self.assertEqual(multi_run.min_prob_for(symbol), 0.70)
        self.assertEqual(multi_run.MIN_PROB, 0.70)
        self.assertEqual(multi_run.LEAD_FADE_BPS, 2.5)
        self.assertEqual(multi_run.SYMBOLS, ('BTC', 'ETH', 'SOL', 'XRP', 'DOGE', 'HYPE', 'ZEC'))
        self.assertNotIn('BNB', multi_run.SYMBOLS)


class SideCapTests(unittest.TestCase):
    def test_second_same_side_fill_in_slot_is_blocked(self):
        state = {'open': [
            {'slot': 100, 'side': 'Up'},
            {'slot': 100, 'side': 'Down'},
            {'slot': 200, 'side': 'Up'},
        ]}
        self.assertEqual(multi_run.MAX_SIDE_FILLS, 1)
        self.assertEqual(multi_run.MAX_ASK, 0.70)
        self.assertGreaterEqual(multi_run.side_fills_in_slot(state, 100, 'Up'), 1)
        self.assertGreaterEqual(multi_run.side_fills_in_slot(state, 100, 'Down'), 1)
        self.assertEqual(multi_run.side_fills_in_slot(state, 200, 'Down'), 0)


if __name__ == '__main__':
    unittest.main()
