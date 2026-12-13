import unittest

from soldouts.money import PARAMS, value


class MoneyTest(unittest.TestCase):
    def test_auto_replenish_is_never_a_call(self):
        for b in "ABCD":
            self.assertEqual(value(b, auto_replenish=True).action, "skip")

    def test_big_merchant_without_schedule_is_a_call(self):
        v = value("A", auto_replenish=False)
        self.assertEqual(v.action, "call")
        self.assertGreater(v.net_gbp, 0)

    def test_small_merchant_is_not_worth_it(self):
        self.assertEqual(value("D", auto_replenish=False).action, "skip")

    def test_parts_add_up(self):
        v = value("B", auto_replenish=False)
        self.assertAlmostEqual(sum(v.parts.values()), v.net_gbp, places=2)

    def test_range_is_ordered(self):
        for b in "ABCD":
            v = value(b, auto_replenish=False)
            self.assertLessEqual(v.net_low, v.net_gbp)
            self.assertLessEqual(v.net_gbp, v.net_high)

    def test_capacity_flag_lowers_value_and_changes_advice(self):
        plain, flagged = value("A", False), value("A", False, capacity_flag=True)
        self.assertLess(flagged.net_gbp, plain.net_gbp)
        self.assertEqual(flagged.action, "check_capacity")

    def test_do_not_contact_wins(self):
        self.assertEqual(value("A", False, do_not_contact=True).action, "do_not_contact")

    def test_rep_cost_comes_from_params(self):
        p = dict(PARAMS, rep_cost_gbp_per_hour=0)
        self.assertGreater(value("C", False, params=p).net_gbp, value("C", False).net_gbp)

    def test_bad_band_is_refused(self):
        with self.assertRaises(ValueError):
            value("Z", False)
        with self.assertRaises(ValueError):
            value("", False)

    def test_refund_share_is_clamped(self):
        self.assertGreaterEqual(value("A", False, merchant_refund_share=5).net_gbp, -100)


if __name__ == "__main__":
    unittest.main()
