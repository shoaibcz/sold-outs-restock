"""Note reader: cleaning, de-duplication and quote verification. No network, no key."""
import json
import unittest
from pathlib import Path

from soldouts import notes

DATA = Path(__file__).resolve().parent / "fixtures" / "text"


class FakeLLM:
    def __init__(self, reply):
        self.reply, self.prompts = reply, []

    def __call__(self, prompt):
        self.prompts.append(prompt)
        return self.reply


class CleanTest(unittest.TestCase):
    def test_mojibake_is_repaired(self):
        self.assertEqual(notes.fix_text("itâ€™s Â£20"), "it’s £20")

    def test_clean_text_is_untouched(self):
        self.assertEqual(notes.fix_text("plain text"), "plain text")

    def test_sync_replay_duplicates_are_dropped(self):
        items = notes.load_items(DATA, ["M1"])["M1"]
        texts = [x["text"] for x in items if x["source"] == "rep note"]
        self.assertEqual(len(texts), len(set(texts)))

    def test_old_rows_are_skipped(self):
        items = notes.load_items(DATA, ["M1"])["M1"]
        self.assertNotIn("too old to matter", [x["text"] for x in items])

    def test_all_four_sources_are_read(self):
        items = notes.load_items(DATA, ["M1", "M2"])
        sources = {x["source"] for v in items.values() for x in v}
        self.assertEqual(sources, {"rep note", "merchant reply", "review", "refund reason"})


class VerifyTest(unittest.TestCase):
    def setUp(self):
        self.items = notes.load_items(DATA, ["M1"])["M1"]

    def test_exact_quote_is_kept(self):
        kept, dropped = notes.verify([{"flag": "capacity_limit", "id": "N-1", "quote": "diary full most weeks"}], self.items)
        self.assertEqual(len(kept), 1)
        self.assertEqual(kept[0]["source"], "rep note")

    def test_paraphrase_is_dropped(self):
        kept, dropped = notes.verify([{"flag": "capacity_limit", "id": "N-1", "quote": "the diary is always full"}], self.items)
        self.assertEqual(kept, [])
        self.assertEqual(len(dropped), 1)

    def test_quote_from_a_different_row_is_dropped(self):
        kept, _ = notes.verify([{"flag": "service_problems", "id": "N-1", "quote": "Double booked"}], self.items)
        self.assertEqual(kept, [])

    def test_unknown_flag_and_unknown_id_are_dropped(self):
        kept, _ = notes.verify([{"flag": "made_up", "id": "N-1", "quote": "diary full"},
                                {"flag": "capacity_limit", "id": "N-999", "quote": "diary full"}], self.items)
        self.assertEqual(kept, [])

    def test_quote_matches_after_mojibake_fix(self):
        kept, _ = notes.verify([{"flag": "happy_to_raise", "id": "N-3", "quote": "it’s £20 off"}], self.items)
        self.assertEqual(len(kept), 1)

    def test_garbage_shapes_do_not_crash(self):
        self.assertEqual(notes.verify("nonsense", self.items), ([], []))
        self.assertEqual(notes.verify([None, 3], self.items), ([], []))


class ReadMerchantTest(unittest.TestCase):
    def test_end_to_end_with_fake_llm(self):
        items = notes.load_items(DATA, ["M1"])["M1"]
        reply = json.dumps({"flags": [
            {"flag": "capacity_limit", "id": "N-1", "quote": "one man band", "why": "solo"},
            {"flag": "service_problems", "id": "RV-1", "quote": "they never turn up", "why": "invented"}]})
        llm = FakeLLM("Sure! " + reply)
        res = notes.read_merchant("M1", items, llm)
        self.assertEqual([f["flag"] for f in res["flags"]], ["capacity_limit"])
        self.assertEqual(len(res["dropped"]), 1)
        self.assertIn("[N-1]", llm.prompts[0])

    def test_bad_llm_reply_is_recorded_not_raised(self):
        items = notes.load_items(DATA, ["M1"])["M1"]
        res = notes.read_merchant("M1", items, FakeLLM("I can't help with that"))
        self.assertEqual(res["flags"], [])
        self.assertIsNotNone(res["error"])

    def test_merchant_without_text_skips_the_llm(self):
        llm = FakeLLM("{}")
        res = notes.read_merchant("M9", [], llm)
        self.assertEqual(llm.prompts, [])
        self.assertEqual(res["n_texts"], 0)


if __name__ == "__main__":
    unittest.main()
