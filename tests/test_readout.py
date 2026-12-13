"""Offline tests for measure/readout.py. Small synthetic data only; no data pack needed."""
import csv
import io
import random
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "measure"))
sys.path.insert(0, str(ROOT / "routing"))

import readout  # noqa: E402
from routing.plan import in_holdout  # noqa: E402


def deals(n, holdout, pct=10):
    """First n deal ids that are (holdout=True) or are not in the holdout."""
    out, i = [], 0
    while len(out) < n:
        d = f"DT{i:05d}-1"
        if in_holdout(d, pct) == holdout:
            out.append(d)
        i += 1
    return out


def make_rows(n_kept=300, n_supp=900, cost=0.0, noise=1.0, seed=3, band="B", merchants=150):
    """Eligible sold-outs; GP ~ 20 +/- noise, suppressed arm loses `cost`."""
    rnd = random.Random(seed)
    rows = []
    for arm, ids in ((False, deals(n_kept, True)), (True, deals(n_supp, False))):
        for k, d in enumerate(ids):
            gp = 20 + rnd.gauss(0, noise) - (cost if arm else 0)
            rows.append({"deal_id": d, "merchant_id": f"M{k % merchants}", "size_band": band,
                         "sold_out_date": f"2027-01-{1 + k % 18:02d}", "suppression_eligible": "1",
                         "restocked_date": f"2027-01-{11 + k % 18:02d}" if k % 10 else "",
                         "gp_30d_after_gbp": f"{gp:.2f}"})
    return rows


class ArmTest(unittest.TestCase):
    def test_arm_matches_routing_hash(self):
        rows = make_rows(20, 20)
        for r in readout.prepare(rows):
            expected = readout.KEPT if in_holdout(r["deal_id"], 10) else readout.SUPP
            self.assertEqual(r["arm"], expected)

    def test_not_eligible_rows_are_ignored(self):
        rows = make_rows(5, 5)
        rows[0]["suppression_eligible"] = "0"
        self.assertEqual(len(readout.prepare(rows)), 9)

    def test_holdout_pct_is_respected(self):
        ids = [f"D{i}-1" for i in range(5000)]
        rows = [{"deal_id": d, "merchant_id": "M1", "size_band": "A", "sold_out_date": "2027-01-01",
                 "suppression_eligible": "1", "restocked_date": "", "gp_30d_after_gbp": "1"} for d in ids]
        share = sum(r["arm"] == readout.KEPT for r in readout.prepare(rows, 10)) / len(ids)
        self.assertAlmostEqual(share, 0.10, delta=0.015)


class SummaryTest(unittest.TestCase):
    def test_counts_restock_and_hours(self):
        res = readout.summarize(readout.prepare(make_rows(30, 60)), reps=50)
        self.assertEqual(res["arms"][readout.KEPT]["n"], 30)
        self.assertEqual(res["arms"][readout.SUPP]["n"], 60)
        self.assertAlmostEqual(res["arms"][readout.KEPT]["restock30"], 27 / 30)
        self.assertAlmostEqual(res["rep_hours_freed"], 60 * 12 / 60)

    def test_restock_over_30_days_does_not_count(self):
        r = make_rows(1, 0)[0]
        r.update(sold_out_date="2027-01-01", restocked_date="2027-02-15")
        self.assertFalse(readout.prepare([r])[0]["restock30"])

    def test_blank_gp_counts_for_n_not_gp(self):
        rows = make_rows(30, 30)
        rows[0]["gp_30d_after_gbp"] = ""
        res = readout.summarize(readout.prepare(rows), reps=50)
        arm = res["arms"][readout.KEPT]
        self.assertEqual((arm["n"], arm["n_gp"]), (30, 29))

    def test_difference_is_suppressed_minus_kept(self):
        res = readout.summarize(readout.prepare(make_rows(250, 250, cost=3.0, noise=0.0)), reps=50)
        self.assertAlmostEqual(res["diff"], -3.0, places=6)

    def test_bootstrap_is_reproducible(self):
        rows = readout.prepare(make_rows(250, 500, noise=10))
        self.assertEqual(readout.summarize(rows, reps=200)["ci90"], readout.summarize(rows, reps=200)["ci90"])

    def test_baseline_adjustment_narrows_interval(self):
        rnd = random.Random(5)
        rows = make_rows(300, 600, noise=0.5)
        for r in rows:  # persistent deal level drives most of the spread; baseline sees it
            level = rnd.gauss(0, 15)
            r["gp_30d_after_gbp"] = f"{float(r['gp_30d_after_gbp']) + level:.2f}"
            r["gp_baseline_gbp"] = f"{20 + level + rnd.gauss(0, 1):.2f}"
        adj = readout.summarize(readout.prepare(rows), reps=300)
        for r in rows:
            r["gp_baseline_gbp"] = ""
        raw = readout.summarize(readout.prepare(rows), reps=300)
        self.assertTrue(adj["adjusted"])
        self.assertFalse(raw["adjusted"])
        self.assertLess(adj["ci90"][1] - adj["ci90"][0], (raw["ci90"][1] - raw["ci90"][0]) / 3)


class VerdictTest(unittest.TestCase):
    def test_keep_on_when_no_cost(self):
        res = readout.summarize(readout.prepare(make_rows(300, 900, cost=0.0, noise=2)), reps=300)
        self.assertEqual(res["verdict"], "keep on")

    def test_switch_off_when_cost_is_large(self):
        res = readout.summarize(readout.prepare(make_rows(300, 900, cost=5.0, noise=2)), reps=300)
        self.assertEqual(res["verdict"], "switch off")

    def test_not_enough_data_gives_n_needed(self):
        res = readout.summarize(readout.prepare(make_rows(300, 300, cost=0.0, noise=40)), reps=300)
        self.assertEqual(res["verdict"], "not enough data yet")
        self.assertGreater(res["n_needed"], 600)

    def test_small_holdout_never_decides(self):
        res = readout.summarize(readout.prepare(make_rows(50, 500, cost=0.0, noise=0.1)), reps=100)
        self.assertEqual(res["verdict"], "not enough data yet")

    def test_decide_rule_edges(self):
        self.assertEqual(readout.decide(0, -1.9, 2, -2, 1000)[0], "keep on")
        self.assertEqual(readout.decide(-5, -8, -2.1, -2, 1000)[0], "switch off")
        self.assertEqual(readout.decide(-1, -3, 1, -2, 1000)[0], "not enough data yet")


class EndToEndTest(unittest.TestCase):
    def _run(self, argv):
        buf = io.StringIO()
        with redirect_stdout(buf):
            readout.main(argv)
        return buf.getvalue()

    def test_cli_reads_csv(self):
        rows = make_rows(250, 500, noise=2)
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "s.csv"
            with open(path, "w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=list(rows[0]))
                w.writeheader()
                w.writerows(rows)
            out = self._run([str(path), "--reps", "200"])
        self.assertIn("task kept", out)
        self.assertIn("rep-hours freed", out)
        self.assertIn("KEEP ON", out)

    def test_simulation_detects_both_worlds(self):
        # 26 weeks at 3x the real volume keeps the test quick and the answer unambiguous.
        none = readout.prepare(readout.simulate(26, 357, cost=0.0, seed=11))
        cost = readout.prepare(readout.simulate(26, 357, cost=5.0, seed=11))
        self.assertEqual(readout.summarize(none, reps=300)["verdict"], "keep on")
        self.assertEqual(readout.summarize(cost, reps=300)["verdict"], "switch off")


if __name__ == "__main__":
    unittest.main()
