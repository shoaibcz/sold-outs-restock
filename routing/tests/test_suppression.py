"""Sold-out suppression behind `suppress_soldout_tasks`.

What Greg needs to be true before switching it on:
- switch off  -> output identical to 2.15.0 (golden file captured before the change)
- switch on   -> listed deals lose their task, except promised callbacks and the holdout
- override    -> env_overrides.json wins over routing.json, both directions
- fail-safes  -> stale rows ignored; a file that would wipe most of a list suppresses nothing
"""
import json
import subprocess
import sys
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

from routing.plan import DEFAULTS, build_plan, in_holdout, load_config, load_rows, plan

ROOT = Path(__file__).resolve().parent.parent
ROWS = load_rows(ROOT / "input" / "todays_soldouts.csv")
TODAY = date(2026, 10, 28)


def cfg(**kw):
    c = dict(load_config())
    c.update(kw)
    return c


def sup(deal_id="", merchant_id="", added_on="2026-10-28"):
    return {"deal_id": deal_id, "merchant_id": merchant_id, "reason": "auto-replenish weekly",
            "source": "test", "added_on": added_on}


def non_holdout_deal(pct=10):
    for r in ROWS:
        if (r["callback_promised"] == "0" and r["do_not_contact"] == "0" and r["failed_attempts"] == "0"
                and not in_holdout(r["deal_id"], pct)):
            return r
    raise AssertionError("fixture has no eligible deal")


class SwitchOff(unittest.TestCase):
    def test_cli_output_identical_to_v2_15_0(self):
        golden = (ROOT / "tests" / "golden_plan_v2_15_0.txt").read_text()
        out = subprocess.run([sys.executable, "-m", "routing.plan", "input/todays_soldouts.csv"],
                             cwd=ROOT, capture_output=True, text=True, check=True).stdout
        self.assertEqual(out.replace("\r\n", "\n"), golden.replace("\r\n", "\n"))

    def test_switch_off_ignores_a_full_suppression_file(self):
        everything = [sup(deal_id=r["deal_id"]) for r in ROWS]
        off = plan(ROWS, config=cfg(suppress_soldout_tasks=False), suppressions=everything, today=TODAY)
        base_today, base_carried = build_plan(ROWS)
        self.assertEqual(off["today"], base_today)
        self.assertEqual(off["carried"], base_carried)
        self.assertEqual(off["suppressed"], [])


class SwitchOn(unittest.TestCase):
    def test_listed_deal_gets_no_task(self):
        r = non_holdout_deal()
        res = plan(ROWS, config=cfg(suppress_soldout_tasks=True), suppressions=[sup(deal_id=r["deal_id"])], today=TODAY)
        listed = [i["task_id"] for i in res["today"] + res["carried"]]
        self.assertNotIn(r["task_id"], listed)
        self.assertEqual([s["task_id"] for s in res["suppressed"]], [r["task_id"]])

    def test_merchant_row_suppresses_all_its_deals(self):
        m = "M11688"  # two sold-outs in the fixture
        res = plan(ROWS, config=cfg(suppress_soldout_tasks=True, suppression_holdout_pct=0),
                   suppressions=[sup(merchant_id=m)], today=TODAY)
        self.assertTrue(all(i["merchant_id"] != m for i in res["today"] + res["carried"]))
        self.assertEqual(len(res["suppressed"]), 2)

    def test_promised_callback_is_never_suppressed(self):
        cb = next(r for r in ROWS if r["callback_promised"] == "1")
        res = plan(ROWS, config=cfg(suppress_soldout_tasks=True, suppression_holdout_pct=0),
                   suppressions=[sup(deal_id=cb["deal_id"])], today=TODAY)
        self.assertIn(cb["task_id"], [i["task_id"] for i in res["today"]])

    def test_holdout_keeps_task_and_is_tagged(self):
        res = plan(ROWS, config=cfg(suppress_soldout_tasks=True, suppression_holdout_pct=100),
                   suppressions=[sup(deal_id=non_holdout_deal()["deal_id"])], today=TODAY)
        self.assertEqual(res["suppressed"], [])
        self.assertEqual(sum(1 for i in res["today"] + res["carried"] if i.get("holdout")), 1)

    def test_holdout_is_stable_and_about_the_right_size(self):
        ids = [f"D{n}-1" for n in range(10000, 14000)]
        share = sum(in_holdout(d, 10) for d in ids) / len(ids)
        self.assertTrue(0.08 < share < 0.12, share)
        self.assertEqual([in_holdout(d, 10) for d in ids[:50]], [in_holdout(d, 10) for d in ids[:50]])

    def test_freed_minutes_go_to_the_next_best_task(self):
        r = non_holdout_deal()
        base_today, base_carried = build_plan(ROWS)
        res = plan(ROWS, config=cfg(suppress_soldout_tasks=True), suppressions=[sup(deal_id=r["deal_id"])], today=TODAY)
        self.assertEqual(len(res["today"]), len(base_today))  # day still full
        self.assertEqual(len(res["carried"]), len(base_carried) - 1)


class FailSafes(unittest.TestCase):
    def test_stale_rows_are_ignored(self):
        r = non_holdout_deal()
        res = plan(ROWS, config=cfg(suppress_soldout_tasks=True),
                   suppressions=[sup(deal_id=r["deal_id"], added_on="2026-10-01")], today=TODAY)
        self.assertEqual(res["suppressed"], [])
        self.assertTrue(any("stale" in n for n in res["notes"]))

    def test_one_missed_night_still_uses_yesterdays_file(self):
        r = non_holdout_deal()
        res = plan(ROWS, config=cfg(suppress_soldout_tasks=True),
                   suppressions=[sup(deal_id=r["deal_id"], added_on="2026-10-27")], today=TODAY)
        self.assertEqual(len(res["suppressed"]), 1)

    def test_two_missed_nights_suppress_nothing_and_say_so(self):
        r = non_holdout_deal()
        res = plan(ROWS, config=cfg(suppress_soldout_tasks=True),
                   suppressions=[sup(deal_id=r["deal_id"], added_on="2026-10-26")], today=TODAY)
        self.assertEqual(res["suppressed"], [])
        self.assertEqual(res["today"], build_plan(ROWS)[0])
        self.assertTrue(any("nightly build not run" in n for n in res["notes"]))

    def test_missing_file_with_switch_on_is_logged(self):
        res = plan(ROWS, config=cfg(suppress_soldout_tasks=True), suppressions=[], today=TODAY)
        self.assertEqual(res["suppressed"], [])
        self.assertTrue(any("missing or empty" in n for n in res["notes"]))

    def test_undated_rows_are_ignored(self):
        r = non_holdout_deal()
        res = plan(ROWS, config=cfg(suppress_soldout_tasks=True),
                   suppressions=[sup(deal_id=r["deal_id"], added_on="")], today=TODAY)
        self.assertEqual(res["suppressed"], [])

    def test_file_that_would_wipe_the_list_suppresses_nothing(self):
        everything = [sup(deal_id=r["deal_id"]) for r in ROWS]
        res = plan(ROWS, config=cfg(suppress_soldout_tasks=True, suppression_holdout_pct=0),
                   suppressions=everything, today=TODAY)
        self.assertEqual(res["suppressed"], [])
        self.assertEqual(res["today"], build_plan(ROWS)[0])
        self.assertTrue(any("fail-safe" in n for n in res["notes"]))

    def test_partial_config_gets_defaults(self):
        c = {k: v for k, v in cfg().items() if k not in DEFAULTS}
        c["suppress_soldout_tasks"] = True
        plan(ROWS, config=c, suppressions=[], today=TODAY)  # must not KeyError


class Overrides(unittest.TestCase):
    def _with(self, routing_value, override_value):
        base = json.loads((ROOT / "config" / "routing.json").read_text())
        base["suppress_soldout_tasks"] = routing_value
        over = {} if override_value is None else {"routing": {"suppress_soldout_tasks": override_value}}
        real_read = Path.read_text

        def fake(path, *a, **k):
            if path.name == "routing.json":
                return json.dumps(base)
            if path.name == "env_overrides.json":
                return json.dumps(over)
            return real_read(path, *a, **k)
        with mock.patch.object(Path, "read_text", fake):
            return load_config()["suppress_soldout_tasks"]

    def test_override_wins_switching_on(self):
        self.assertIs(self._with(False, True), True)

    def test_override_wins_switching_off(self):
        # Rollback path: if routing.json was flipped on, the override still turns it off.
        self.assertIs(self._with(True, False), False)

    def test_string_value_is_refused(self):
        with self.assertRaises(ValueError):
            self._with("false", None)

    def test_shipped_override_file_does_not_touch_the_switch(self):
        over = json.loads((ROOT / "config" / "env_overrides.json").read_text())
        self.assertNotIn("suppress_soldout_tasks", over.get("routing", {}))


if __name__ == "__main__":
    unittest.main()
