import json
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

import app
from soldouts.api import OfflineClient, SandboxClient, mark_payload
from soldouts.today import build_cards, refund_share, schedule_running

FIX = Path(__file__).resolve().parent / "fixtures"
TODAY = "2026-11-10"


def row(mid, band="A", deal=None, dnc=False, rep="R10", name=None):
    return {"sold_out_id": f"SO-{mid}", "deal_id": deal or f"D{mid}-1", "deal_name": "Deal", "merchant_id": mid,
            "merchant_name": name or f"Merchant {mid}", "city": "York", "size_band": band, "rep_id": rep,
            "rep_name": f"Rep {rep}", "do_not_contact": dnc, "cap": 20, "team_time": "07:00"}


def sched(deal, start, end=None):
    return {"deal_id": deal, "start_date": start, "end_date": end, "cadence": "weekly", "top_up_qty": 5}


class ScheduleTest(unittest.TestCase):
    def test_open_ended_schedule_is_running(self):
        self.assertTrue(schedule_running([sched("D1", "2025-01-01")], "D1", date(2026, 11, 10)))

    def test_blank_string_end_is_running(self):
        self.assertTrue(schedule_running([sched("D1", "2025-01-01", "")], "D1", TODAY))

    def test_ended_schedule_is_not_running(self):
        self.assertFalse(schedule_running([sched("D1", "2024-01-01", "2026-11-09")], "D1", TODAY))

    def test_end_date_today_still_running(self):
        self.assertTrue(schedule_running([sched("D1", "2024-01-01", "2026-11-10")], "D1", TODAY))

    def test_future_start_not_running(self):
        self.assertFalse(schedule_running([sched("D1", "2026-11-11")], "D1", TODAY))

    def test_other_deal_of_same_merchant_does_not_count(self):
        self.assertFalse(schedule_running([sched("D1", "2025-01-01")], "D2", TODAY))

    def test_one_of_several_rows_running(self):
        rows = [sched("D1", "2024-01-01", "2024-06-01"), sched("D1", "2025-01-01")]
        self.assertTrue(schedule_running(rows, "D1", TODAY))


class RefundShareTest(unittest.TestCase):
    def months(self, pairs):
        return [{"month": m, "gp_gbp": gp, "refunds_gbp": r} for m, gp, r in pairs]

    def test_last_six_complete_months_only(self):
        ms = self.months([("2026-03", 100, 100)] + [(f"2026-{m:02d}", 90, 10) for m in range(4, 11)]
                         + [("2026-11", 0, 999)])
        self.assertAlmostEqual(refund_share(ms, TODAY), 0.10)  # March and current month excluded

    def test_no_data(self):
        self.assertIsNone(refund_share([], TODAY))
        self.assertIsNone(refund_share(self.months([("2026-10", 0, 0)]), TODAY))


class CardsTest(unittest.TestCase):
    def test_actions_and_sorting(self):
        today = {"date": TODAY, "data": [
            row("M1", "D"), row("M2", "B"), row("M3", "A"), row("M4", "A", deal="DX"),
            row("M5", "A"), row("M6", "A", dnc=True)]}
        schedules = {"M4": [sched("DX", "2025-01-01")]}
        flags = {"M5": {"flags": [{"flag": "service_problems", "id": "rv1", "quote": "no one answered",
                                   "why": "x", "source": "merchant reply", "date": "2026-10-01"}]}}
        cards = build_cards(today, schedules, {}, flags)
        self.assertEqual([c["merchant_id"] for c in cards], ["M3", "M2", "M5", "M1", "M4", "M6"])
        self.assertEqual([c["action"] for c in cards],
                         ["call", "call", "check_capacity", "skip", "skip", "do_not_contact"])
        m4 = next(c for c in cards if c["merchant_id"] == "M4")
        self.assertTrue(m4["auto_replenish"])
        m5 = next(c for c in cards if c["merchant_id"] == "M5")
        self.assertTrue(m5["capacity_flag"])
        self.assertEqual(m5["flags"][0]["quote"], "no one answered")
        self.assertEqual(m5["flags"][0]["source"], "merchant reply")

    def test_calls_sorted_by_money(self):
        today = {"date": TODAY, "data": [row("M1", "B"), row("M2", "A")]}
        months = {"M2": [{"month": "2026-10", "gp_gbp": 50, "refunds_gbp": 50}]}  # 50% refunds
        cards = build_cards(today, {}, months, None)
        self.assertGreaterEqual(cards[0]["net_gbp"], cards[1]["net_gbp"])
        self.assertEqual(next(c for c in cards if c["merchant_id"] == "M2")["refund_share"], 0.5)

    def test_happy_to_raise_is_not_a_capacity_flag(self):
        flags = {"M1": {"flags": [{"flag": "happy_to_raise", "quote": "yes", "source": "merchant reply"}]}}
        c = build_cards({"date": TODAY, "data": [row("M1", "A")]}, {}, {}, flags)[0]
        self.assertFalse(c["capacity_flag"])
        self.assertEqual(c["action"], "call")

    def test_missing_flags_file_is_fine(self):
        c = build_cards({"date": TODAY, "data": [row("M1", "A")]}, {}, {}, None)[0]
        self.assertEqual(c["flags"], [])

    def test_fixtures_build(self):
        client = OfflineClient(FIX)
        flags = json.loads((FIX / "flags.json").read_text(encoding="utf-8"))
        _, cards = app.load_cards(client, flags)
        self.assertEqual(len(cards), len(client.today()["data"]))
        self.assertEqual(next(c for c in cards if c["deal_id"] == "D10703-1")["action"], "skip")  # running schedule
        self.assertFalse(next(c for c in cards if c["deal_id"] == "D11893-2")["auto_replenish"])  # ended 2025


class FakeResp:
    def __init__(self, body):
        self.body = body

    def read(self):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class MarkRequestTest(unittest.TestCase):
    def test_put_mark_payload(self):
        opener = mock.Mock(return_value=FakeResp(b'{"merchant_id":"M1","mark":"no_call"}'))
        c = SandboxClient("test-key", base_url="https://example.test/v1", opener=opener, max_per_sec=1000)
        c.put_mark("M1", "no_call", "  Auto schedule   covers it ", "r10")
        req = opener.call_args[0][0]
        self.assertEqual(req.get_method(), "PUT")
        self.assertEqual(req.full_url, "https://example.test/v1/merchants/M1/mark")
        self.assertEqual(req.get_header("Authorization"), "Bearer test-key")
        self.assertEqual(req.get_header("Content-type"), "application/json")
        self.assertEqual(json.loads(req.data), {"mark": "no_call", "reason": "Auto schedule covers it", "marked_by": "R10"})

    def test_bad_mark_never_sent(self):
        opener = mock.Mock()
        c = SandboxClient("k", opener=opener)
        for args in (("bogus", "r", "R1"), ("no_call", "", "R1"), ("no_call", "r", "")):
            with self.assertRaises(ValueError):
                c.put_mark("M1", *args)
        opener.assert_not_called()

    def test_reads_are_cached(self):
        opener = mock.Mock(return_value=FakeResp(b'{"data":[],"next_cursor":null,"total":0}'))
        c = SandboxClient("k", opener=opener, max_per_sec=1000)
        c.schedules("M1")
        c.schedules("M1")
        self.assertEqual(opener.call_count, 1)

    def test_payload_helper(self):
        self.assertEqual(mark_payload("closed", "shut", "r1"), {"mark": "closed", "reason": "shut", "marked_by": "R1"})


class ApiTest(unittest.TestCase):
    MID = "M11571"

    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.client = OfflineClient(FIX)
        self.a = app.App(self.client, FIX / "flags.json", self.tmp.name)

    def card(self):
        return next(c for c in self.a.cards()["cards"] if c["id"] == self.MID)

    def test_cards_shape(self):
        d = self.a.cards()
        self.assertEqual(len(d["cards"]), len(self.client.today()["data"]))
        self.assertEqual(d["footer"], app.FOOTER)
        for k in ("id", "name", "deal", "value", "cap", "group", "advice", "flags", "notes", "logged", "notes_read", "rep_id"):
            self.assertIn(k, d["cards"][0])
        self.assertEqual(d["kinds"], list(app.NOTE_KINDS))

    def test_raised_needs_cap_not_below_current(self):
        cap = int(self.card()["cap"])
        for bad in (cap - 5, "50", None, True, 10**6):
            with self.assertRaises(app.Refused):
                self.a.mark({"merchant_id": self.MID, "rep": "R18", "outcome": "raised", "cap": bad})
        self.assertNotIn(self.MID, self.client.marks())
        self.a.mark({"merchant_id": self.MID, "rep": "R18", "outcome": "raised", "cap": cap + 20})
        m = self.client.marks()[self.MID]
        self.assertEqual((m["mark"], m["reason"]), ("other", f"Raised the cap to {cap + 20}"))
        c = self.card()
        self.assertTrue(c["logged"])
        self.assertEqual(c["status"], "Agreed")
        self.assertEqual(c["agreed_cap"], cap + 20)

    def test_outcomes_and_undo(self):
        self.a.mark({"merchant_id": self.MID, "rep": "R18", "outcome": "said_no"})
        self.assertEqual(self.client.marks()[self.MID]["reason"], "Said no")
        self.a.mark({"merchant_id": self.MID, "rep": "R18", "outcome": "no_answer"})
        self.assertEqual(self.client.marks()[self.MID]["reason"], "No answer")
        self.a.mark({"merchant_id": self.MID, "rep": "R18", "outcome": "dont_contact"})
        self.assertEqual(self.client.marks()[self.MID]["mark"], "no_call")
        with self.assertRaises(app.Refused):
            self.a.mark({"merchant_id": self.MID, "outcome": "delete_everything"})
        with self.assertRaises(app.Refused):
            self.a.mark({"merchant_id": "NOPE", "outcome": "said_no"})
        self.a.unmark({"merchant_id": self.MID})
        self.assertNotIn(self.MID, self.client.marks())
        self.assertFalse(self.card()["logged"])

    def test_notes(self):
        with self.assertRaises(app.Refused):
            self.a.note({"merchant_id": self.MID, "kind": "Gossip", "text": "x"})
        with self.assertRaises(app.Refused):
            self.a.note({"merchant_id": self.MID, "kind": "Can take more", "text": "   "})
        self.a.note({"merchant_id": self.MID, "rep": "R18", "kind": "Can take more", "text": "Says rammed all week"})
        self.assertNotIn(self.MID, self.client.marks())  # a plain note stays local
        self.assertEqual(self.card()["notes"][0]["text"], "Says rammed all week")
        self.a.note({"merchant_id": self.MID, "rep": "R18", "kind": "Don't contact", "text": "Asked us to stop"})
        self.assertEqual(self.client.marks()[self.MID]["mark"], "no_call")

    def test_flag_answers(self):
        flagged = next(c for c in self.a.cards()["cards"] if c["flags"])
        q = flagged["flags"][0]["quote"]
        with self.assertRaises(app.Refused):
            self.a.answer({"merchant_id": flagged["id"], "quote": q, "answer": "maybe"})
        with self.assertRaises(app.Refused):
            self.a.answer({"merchant_id": flagged["id"], "quote": "not a real quote", "answer": "yes"})
        self.a.answer({"merchant_id": flagged["id"], "quote": q, "answer": "no"})
        again = next(c for c in self.a.cards()["cards"] if c["id"] == flagged["id"])
        self.assertEqual(again["flags"][0]["answer"], "no")

    def test_text_is_not_html_escaped_by_the_server(self):
        # escaping is done once, in the browser (esc() in web/app.js); the API returns plain text
        evil = "<script>x</script>"
        r = row("M1", "A", name=evil)
        cards = build_cards({"date": TODAY, "data": [r]}, {}, {}, None)
        self.assertEqual(app.card_json(cards[0], {}, {})["name"], evil)

    def test_static_files_and_escaping_helper_exist(self):
        for f in ("index.html", "app.css", "app.js"):
            self.assertTrue((app.WEB / f).is_file(), f)
        js = (app.WEB / "app.js").read_text(encoding="utf-8")
        self.assertIn("function esc(", js)
        self.assertNotIn("eval(", js)


class FlagAgeTest(unittest.TestCase):
    def _card(self, date, flag="capacity_limit", source="merchant reply", category="Health & Beauty"):
        from soldouts.today import build_card
        row = {"merchant_id": "MX", "deal_id": "DX-1", "size_band": "A", "do_not_contact": False,
               "category": category}
        flags = {"MX": {"flags": [{"flag": flag, "quote": "booked solid", "date": date, "source": source}]}}
        return build_card(row, "2026-11-10", {}, {}, flags)

    def test_recent_capacity_flag_changes_advice(self):
        c = self._card("2026-09-01")
        self.assertEqual(c["action"], "skip")  # Renee: merchant said full -> leave
        self.assertIn("Merchant said", c["why"])

    def test_old_capacity_flag_is_shown_but_does_not_change_advice(self):
        c = self._card("2025-01-01")
        self.assertEqual(c["action"], "call")
        self.assertEqual(len(c["flags"]), 1)

    def test_prefers_no_call_changes_how_not_whether(self):
        c = self._card("2026-10-01", flag="prefers_no_call")
        self.assertEqual(c["action"], "call")
        self.assertIn("text or email", c["why"])


    def test_rep_note_capacity_flag_is_shown_but_does_not_decide(self):
        c = self._card("2026-09-01", source="rep note")
        self.assertEqual(c["action"], "call")
        self.assertEqual(len(c["flags"]), 1)


    def test_recent_rep_call_to_leave_counts(self):
        c = self._card("2026-10-01", flag="rep_said_leave", source="rep note")
        self.assertEqual(c["action"], "skip")
        self.assertIn("Rep's own call", c["why"])

    def test_old_rep_call_to_leave_does_not(self):
        self.assertEqual(self._card("2026-05-01", flag="rep_said_leave", source="rep note")["action"], "call")


    def test_full_at_a_restaurant_means_busy_not_a_limit(self):
        c = self._card("2026-09-01", category="Food & Drink")
        self.assertEqual(c["action"], "call")
        self.assertEqual(len(c["flags"]), 1)  # still shown
