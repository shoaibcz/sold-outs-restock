import unittest
from datetime import date

from tools.build_suppressions import build

S = [
    {"schedule_id": "AR-1", "deal_id": "D1-1", "merchant_id": "M1", "start_date": "2026-01-01", "end_date": "", "cadence": "weekly", "top_up_qty": "7"},
    {"schedule_id": "AR-2", "deal_id": "D2-1", "merchant_id": "M2", "start_date": "2025-11-10", "end_date": "2025-12-05", "cadence": "weekly", "top_up_qty": "12"},
    {"schedule_id": "AR-3", "deal_id": "D3-1", "merchant_id": "M3", "start_date": "2026-12-01", "end_date": "", "cadence": "monthly", "top_up_qty": "5"},
    {"schedule_id": "AR-4", "deal_id": "D1-1", "merchant_id": "M1", "start_date": "2026-02-01", "end_date": "", "cadence": "monthly", "top_up_qty": "5"},
]


class BuildTest(unittest.TestCase):
    def test_only_running_schedules_once_per_deal_dated_today(self):
        rows = build(S, date(2026, 11, 10))
        self.assertEqual([r["deal_id"] for r in rows], ["D1-1"])
        self.assertEqual(rows[0]["added_on"], "2026-11-10")
        self.assertTrue(rows[0]["reason"].startswith("auto-replenish"))

    def test_ended_schedule_is_not_suppressed(self):
        self.assertEqual(build(S, date(2026, 1, 5))[0]["deal_id"], "D1-1")
        self.assertNotIn("D2-1", [r["deal_id"] for r in build(S, date(2026, 1, 5))])
