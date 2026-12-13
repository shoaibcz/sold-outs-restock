"""Read the free text (rep notes, Deal Alert replies, reviews, refund reasons) and flag merchants.

The LLM only reads and quotes. It never does sums. Every flag must carry a quote that is found,
word for word, in the source row it names; flags whose quote can't be found are dropped.

Runs from the data-pack CSVs, so it works offline once results are cached:
    python -m soldouts.notes --data DATA_DIR --merchants M10001,M10002 --out results/flags.json
"""
import argparse
import csv
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

FLAGS = {
    "capacity_limit": "merchant can't take many more customers (small team, diary full, booked solid, said keep the cap small)",
    "happy_to_raise": "merchant has said yes to raising the cap, or gave standing OK to top up",
    "self_serves": "merchant raises the cap themselves (Deal Alert link, replies 'yes top up') without needing a call",
    "prefers_no_call": "merchant prefers email, asked not to be called, or is away / unreachable for a while",
    "rep_said_leave": "a rep note where the rep states their own decision to leave it / not raise / not call (e.g. 'full. leave.', 'not raising, leave till Jan'). Not a description of the place",
    "service_problems": "customers report cancellations, double bookings, no answer, or ask for refunds because they couldn't book",
}
SOURCES = [  # file, id column, text column, label
    ("rep_notes.csv", "note_id", "text", "rep note"),
    ("deal_alert_replies.csv", "reply_id", "text", "merchant reply"),
    ("reviews.csv", "review_id", "text", "review"),
    ("refunds.csv", "refund_id", "reason_text", "refund reason"),
]
DATE_COLS = ("created_at", "received_at")
TRUNCATED_AT = 500


def fix_text(s):
    """Undo Windows-1252 mojibake (e.g. 'â€™' -> right quote, 'Â£' -> pound) where it round-trips cleanly."""
    if not s:
        return ""
    if any(m in s for m in ("â€", "Â", "Ã")):
        try:
            return s.encode("cp1252").decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            pass
    return s


def norm(s):
    return re.sub(r"\s+", " ", fix_text(s)).strip().lower().replace("’", "'")


def load_items(data_dir, merchant_ids, since="2025-06-01", per_source=25):
    """Cleaned, de-duplicated text per merchant, newest first, capped per source."""
    data_dir = Path(data_dir)
    wanted = set(merchant_ids)
    out = {m: [] for m in wanted}
    for fname, id_col, text_col, label in SOURCES:
        path = data_dir / fname
        if not path.exists():
            continue
        seen, rows = set(), []
        with open(path, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                if r["merchant_id"] not in wanted:
                    continue
                when = next((r[c] for c in DATE_COLS if c in r), "")
                if when[:10] < since:
                    continue
                text = fix_text(r[text_col] or "").strip()
                key = (r["merchant_id"], when, text)  # CRM sync replay: same text+time, new id
                if not text or key in seen:
                    continue
                seen.add(key)
                rows.append({"id": r[id_col], "merchant_id": r["merchant_id"], "source": label,
                             "date": when[:10], "text": text, "truncated": len(r[text_col] or "") >= TRUNCATED_AT})
        rows.sort(key=lambda x: x["date"], reverse=True)
        counts = {}
        for x in rows:
            if counts.get(x["merchant_id"], 0) < per_source:
                counts[x["merchant_id"]] = counts.get(x["merchant_id"], 0) + 1
                out[x["merchant_id"]].append(x)
    return out


def build_prompt(merchant_id, items, category=""):
    lines = "\n".join(f"[{x['id']}] ({x['source']}, {x['date']}){' [cut off]' if x['truncated'] else ''} {x['text']}"
                      for x in items)
    flag_list = "\n".join(f"- {k}: {v}" for k, v in FLAGS.items())
    return f"""You help a sales team decide which sold-out deals are worth a phone call.
Below is free text about one merchant ({merchant_id}): rep call notes, the merchant's replies to automated
sold-out emails, customer reviews and refund reasons. Rep notes are terse and full of abbreviations.

Merchant category: {category or "unknown"}.

Read carefully:
- Being full or booked for a specific period (e.g. "full over Christmas") is NOT capacity_limit. Only flag
  capacity_limit when they can't take more customers in general (staff, rooms, diary).
- For Food & Drink (restaurants), "full" or "packed" usually means busy and doing well, not a limit.
- Out-of-office auto-replies are not prefers_no_call.
- A rep describing the place ("1 rooms", "auto top up") is not rep_said_leave; only the rep's own decision is.

Flag only what the text clearly supports. Possible flags:
{flag_list}

For each flag give the id of ONE row and an exact quote copied character for character from that row
(a short phrase, max 25 words). Do not paraphrase the quote. If nothing supports a flag, leave it out.
Prefer recent rows. Give an empty list if nothing applies.

Reply with JSON only, no prose:
{{"flags": [{{"flag": "<one of the names above>", "id": "<row id>", "quote": "<exact words>", "why": "<max 15 words>"}}]}}

Text:
{lines}"""


def verify(flags, items):
    """Keep only flags with a known name whose quote appears in the row it cites."""
    by_id = {x["id"]: x for x in items}
    kept, dropped = [], []
    for f in flags if isinstance(flags, list) else []:
        if not isinstance(f, dict):
            continue
        row = by_id.get(str(f.get("id", "")))
        quote = str(f.get("quote", "")).strip().strip('"')
        ok = f.get("flag") in FLAGS and row is not None and len(quote) >= 4 and norm(quote) in norm(row["text"])
        (kept if ok else dropped).append(
            {**f, "quote": quote, "source": row["source"] if row else None, "date": row["date"] if row else None})
    return kept, dropped


def parse_json(text):
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError("no JSON object in reply")
    return json.loads(m.group(0))


class GatewayLLM:
    """Anthropic Messages API via the sandbox gateway. Key from SANDBOX_KEY; never stored in the repo."""
    URL = "https://desk-production-6adc.up.railway.app/api/sandbox/v1/llm/v1/messages"

    def __init__(self, model="claude-sonnet-5-5", key=None):
        self.model, self.key = model, key or os.environ["SANDBOX_KEY"]

    def __call__(self, prompt):
        body = json.dumps({"model": self.model, "max_tokens": 1500, "thinking": {"type": "between_tools"},
                           "messages": [{"role": "user", "content": prompt}]}).encode()
        for attempt in range(5):
            req = urllib.request.Request(self.URL, body, {"Authorization": f"Bearer {self.key}",
                                                          "content-type": "application/json",
                                                          "anthropic-version": "2023-06-01"})
            try:
                with urllib.request.urlopen(req, timeout=90) as r:
                    resp = json.loads(r.read())
                if resp.get("stop_reason") == "max_tokens":
                    raise ValueError("reply cut off at max_tokens")
                return "".join(b.get("text", "") for b in resp["content"] if b.get("type") == "text")
            except urllib.error.HTTPError as e:
                if e.code == 402:
                    raise RuntimeError("LLM budget exhausted") from e
                if e.code in (429, 503):
                    time.sleep(float(e.headers.get("Retry-After") or 2 ** attempt))
                    continue
                raise
        raise RuntimeError("gateway kept failing")


def read_merchant(merchant_id, items, llm, category=""):
    if not items:
        return {"merchant_id": merchant_id, "flags": [], "dropped": [], "n_texts": 0, "error": None}
    try:
        raw, error = parse_json(llm(build_prompt(merchant_id, items, category))).get("flags", []), None
    except Exception as e:  # one bad merchant must not stop the batch
        raw, error = [], str(e)
    kept, dropped = verify(raw, items)
    return {"merchant_id": merchant_id, "flags": kept, "dropped": dropped, "n_texts": len(items), "error": error}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--merchants", required=True, help="comma-separated ids, or @file with one id per line")
    ap.add_argument("--out", default="results/flags.json")
    ap.add_argument("--model", default="claude-sonnet-5-5")
    a = ap.parse_args(argv)
    ids = Path(a.merchants[1:]).read_text().split() if a.merchants.startswith("@") else a.merchants.split(",")
    out_path = Path(a.out)
    done = json.loads(out_path.read_text(encoding="utf-8")) if out_path.exists() else {}
    items = load_items(a.data, ids)
    cats = {}
    mpath = Path(a.data) / "merchants.csv"
    if mpath.exists():
        with open(mpath, newline="", encoding="utf-8") as f:
            cats = {r["merchant_id"]: r["category"] for r in csv.DictReader(f)}
    llm = GatewayLLM(a.model)
    for i, m in enumerate(ids):
        if m in done and not done[m].get("error"):
            continue
        done[m] = read_merchant(m, items.get(m, []), llm, cats.get(m, ""))
        print(f"{i + 1}/{len(ids)} {m}: {[f['flag'] for f in done[m]['flags']]}", file=sys.stderr)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(done, indent=1, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
