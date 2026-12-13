"""Write input/suppressions.csv: deals with an auto-replenish schedule running on --date.

Why these deals: 2025-10..2026-09, sold-outs on a deal with a running schedule were restocked
within 30 days 96% of the time when left alone and 100% when called; 30-day GP was the same
(about GBP 23 either way). The call adds nothing measurable, so the task is noise.

Input is the Merchant Ops schedules export (same columns as auto_replenish_schedules.csv).
Run nightly before routing:  python tools/build_suppressions.py SCHEDULES.csv --date 2026-11-10
"""
import argparse
import csv
import sys
from datetime import date
from pathlib import Path

COLUMNS = ["deal_id", "merchant_id", "reason", "source", "added_on"]


def active_on(row, day):
    start = date.fromisoformat(row["start_date"])
    end = date.fromisoformat(row["end_date"]) if row["end_date"] else None
    return start <= day and (end is None or end >= day)


def build(schedule_rows, day):
    out, seen = [], set()
    for r in schedule_rows:
        if active_on(r, day) and r["deal_id"] not in seen:
            seen.add(r["deal_id"])
            out.append({"deal_id": r["deal_id"], "merchant_id": r["merchant_id"],
                        "reason": f"auto-replenish {r['cadence']} +{r['top_up_qty']}",
                        "source": f"schedule {r['schedule_id']}", "added_on": day.isoformat()})
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("schedules")
    ap.add_argument("--date", default=date.today().isoformat())
    ap.add_argument("--out", default=str(Path(__file__).resolve().parent.parent / "input" / "suppressions.csv"))
    a = ap.parse_args(argv)
    with open(a.schedules, newline="") as f:
        rows = build(csv.DictReader(f), date.fromisoformat(a.date))
    with open(a.out, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS)
        w.writeheader()
        w.writerows(rows)
    print(f"{len(rows)} deals written to {a.out}", file=sys.stderr)


if __name__ == "__main__":
    main()
