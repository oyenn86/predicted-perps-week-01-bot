"""Offline tests: python3 -m unittest test_strategy -v"""
import math
import unittest

from strategy import CAPS, GROSS_CAP, plan_orders, target_weights, trend_score

PRICES = {"BTC-PERP.HYPERLIQUID": 90000.0, "ETH-PERP.HYPERLIQUID": 3000.0,
          "SOL-PERP.HYPERLIQUID": 130.0}


def series(drift, vol=0.002, n=96, start=100.0):
    return [start * math.exp(drift * i + vol * math.sin(i / 3.0)) for i in range(n)]


class StrategyTests(unittest.TestCase):
    def test_uptrend_long_downtrend_short(self):
        self.assertGreater(trend_score(series(0.004)), 0.5)
        self.assertLess(trend_score(series(-0.004)), -0.5)
        self.assertAlmostEqual(trend_score(series(0.0)), 0.0, delta=0.55)

    def test_gross_cap_and_caps(self):
        closes = {s: series(0.01) for s in CAPS}
        w = target_weights(closes, 100000.0)
        self.assertLessEqual(sum(abs(x) for x in w.values()), GROSS_CAP + 1e-9)
        for s, cap in CAPS.items():
            self.assertLessEqual(abs(w[s]), cap + 1e-9)

    def test_drawdown_brake_flattens(self):
        closes = {s: series(0.01) for s in CAPS}
        w = target_weights(closes, 90000.0)
        self.assertTrue(all(x == 0.0 for x in w.values()))

    def test_deadband_and_order_cap(self):
        weights = {"BTC-PERP.HYPERLIQUID": 0.10}
        plan = plan_orders(100000.0, {"BTC-PERP.HYPERLIQUID": 9500.0},
                           weights, PRICES)
        self.assertEqual(plan, [])  # 0.5% drift is inside the deadband
        plan = plan_orders(100000.0, {}, weights, PRICES)
        self.assertEqual(len(plan), 2)  # 10% split into <=8% chunks
        for sym, side, notional, qty in plan:
            self.assertLessEqual(notional, 8000.0 + 1e-6)
            self.assertEqual(side, "buy")
            self.assertAlmostEqual(qty * PRICES[sym], notional, places=4)

    def test_short_plan_insufficient_data_and_dust_floor(self):
        # Fewer than 50 closes is not a signal, and missing series stay flat.
        self.assertEqual(trend_score(series(0.01, n=20)), 0.0)
        self.assertTrue(all(w == 0.0 for w in target_weights({}, 100000.0).values()))
        # A -10% target from flat sells in <=8% chunks, mirroring the long case.
        plan = plan_orders(100000.0, {}, {"BTC-PERP.HYPERLIQUID": -0.10}, PRICES)
        self.assertEqual(len(plan), 2)
        self.assertTrue(all(side == "sell" for _, side, _, _ in plan))
        # Forced activity guarantees one dust-floor order toward target
        # even when the delta itself is under the dust floor, so the
        # fills gate cannot stall in a flat week.
        plan = plan_orders(100000.0, {"BTC-PERP.HYPERLIQUID": 9700.0},
                           {"BTC-PERP.HYPERLIQUID": 0.10}, PRICES,
                           force_after_hours=10, hours_since_order=11)
        self.assertEqual(len(plan), 1)
        self.assertEqual(plan[0][1], "buy")
        self.assertAlmostEqual(plan[0][2], 400.0)

    def test_forced_activity_after_quiet_hours(self):
        weights = {"BTC-PERP.HYPERLIQUID": 0.10}
        plan = plan_orders(100000.0, {"BTC-PERP.HYPERLIQUID": 9500.0}, weights,
                           PRICES, force_after_hours=10, hours_since_order=11)
        self.assertEqual(len(plan), 1)


if __name__ == "__main__":
    unittest.main()
