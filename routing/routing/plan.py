"""Build the morning task list for one rep."""
import csv
import hashlib
import json
import sys
from datetime import date, timedelta
from pathlib import Path

from routing.suppressions import load_suppressions

ROOT = Path(__file__).resolve().parent.parent

# Used when a key is missing from config/routing.json.
DEFAULTS = {
    "suppressed_deal_ids": [],
    "suppress_soldout_tasks": False,
    "suppression_file": "input/suppressions.csv",
    # Share of suppression-eligible deals that still get a task, so we can measure what
    # suppression costs. Chosen per deal by a stable hash: same deal, same answer, every run.
    "suppression_holdout_pct": 10,
    # Rows older than this are ignored: a stale file must not keep hiding tasks. One missed
    # nightly build -> yesterday's file still used; two -> nothing suppressed, lists as today.
    "suppression_max_age_days": 1,
    # Fail-safe: if the file would remove more than this share of the sold-outs in this run's
    # input, suppress nothing and say so. Something upstream is wrong. The input is one rep's
    # file today (see README), so this is per rep; if a run ever takes all reps at once it is
    # per run, as the input has no rep column to split on.
    "suppression_max_share": 0.5,
}


def load_overrides():
    return json.loads((ROOT / "config" / "env_overrides.json").read_text())


def load_config():
    config = dict(DEFAULTS)
    config.update(json.loads((ROOT / "config" / "routing.json").read_text()))
    config.update(load_overrides().get("routing", {}))
    if not isinstance(config["suppress_soldout_tasks"], bool):
        # "false" as a string is truthy in Python; refuse rather than guess.
        raise ValueError("suppress_soldout_tasks must be true or false (JSON boolean)")
    return config


def load_priors():
    priors = json.loads((ROOT / "priors.json").read_text())
    priors.update(load_overrides().get("priors", {}))
    return priors


def load_rows(path):
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


def expected_gp(row, priors):
    p = priors["restock"]
    return (p["called"] - p["left_alone"]) * float(row["value_30d_gbp"])


def is_active(row, config):
    if row["do_not_contact"] == "1":
        return False
    if row["deal_id"] in set(config.get("suppressed_deal_ids", [])):
        return False
    return True


def in_holdout(deal_id, pct):
    """Stable 0-99 bucket per deal. Same deal -> same bucket on every run and machine."""
    bucket = int(hashlib.sha256(deal_id.encode()).hexdigest(), 16) % 100
    return bucket < pct


def _fresh(row, today, max_age_days):
    added = (row.get("added_on") or "").strip()
    try:
        return date.fromisoformat(added) >= today - timedelta(days=max_age_days)
    except ValueError:
        return False


def apply_suppressions(rows, config, suppressions, today=None):
    """Split rows into (kept, suppressed, notes). Only called when the switch is on.

    Never suppressed: promised callbacks (someone told the merchant we would ring).
    Held out: a stable pct of eligible deals keep their task and are tagged `holdout`.
    """
    today = today or date.today()
    live = [s for s in suppressions if _fresh(s, today, config["suppression_max_age_days"])]
    deals = {s["deal_id"] for s in live if s["deal_id"]}
    merchants = {s["merchant_id"] for s in live if s["merchant_id"] and not s["deal_id"]}
    notes = []
    if not suppressions:
        notes.append("switch is on but the suppression file is missing or empty: nothing suppressed")
    elif not live:
        notes.append("switch is on but every suppression row is stale (nightly build not run?): nothing suppressed")
    if len(live) < len(suppressions):
        notes.append(f"ignored {len(suppressions) - len(live)} stale/undated suppression rows")

    kept, suppressed = [], []
    for r in rows:
        eligible = (r["deal_id"] in deals or r["merchant_id"] in merchants) and r["callback_promised"] != "1"
        if not eligible:
            kept.append(r)
        elif in_holdout(r["deal_id"], config["suppression_holdout_pct"]):
            kept.append(dict(r, holdout="1"))
        else:
            suppressed.append(r)

    if rows and len(suppressed) / len(rows) > config["suppression_max_share"]:
        notes.append(f"fail-safe: would suppress {len(suppressed)}/{len(rows)}, suppressing none")
        return list(rows), [], notes
    return kept, suppressed, notes


def plan(rows, priors=None, config=None, suppressions=None, today=None):
    """Full result: today's list, carried over, suppressed rows and run notes."""
    priors = priors or load_priors()
    config = {**DEFAULTS, **(config or load_config())}
    suppressed, notes = [], []
    if config["suppress_soldout_tasks"]:
        if suppressions is None:
            suppressions = load_suppressions(ROOT / config["suppression_file"])
        rows, suppressed, notes = apply_suppressions(rows, config, suppressions, today)

    active = [r for r in rows if is_active(r, config)]
    promised = [r for r in active if r["callback_promised"] == "1"]
    rest = [r for r in active
            if r["callback_promised"] != "1" and int(r["failed_attempts"]) < config["max_failed_attempts"]]
    rest.sort(key=lambda r: expected_gp(r, priors), reverse=True)

    today_list, carried, minutes = [], [], 0
    for r in promised + rest:
        item = {
            "task_id": r["task_id"], "merchant_id": r["merchant_id"], "merchant_name": r["merchant_name"],
            "deal_id": r["deal_id"], "reason": "callback" if r in promised else "restock",
            "expected_gp": round(expected_gp(r, priors), 2),
        }
        if r.get("holdout") == "1":
            item["holdout"] = True
        if minutes + config["minutes_per_task"] <= config["minutes_per_day"]:
            today_list.append(item)
            minutes += config["minutes_per_task"]
        else:
            carried.append(item)
    return {"today": today_list, "carried": carried, "suppressed": suppressed, "notes": notes}


def build_plan(rows, priors=None, config=None):
    """Return (today's list, carried over). Unchanged signature."""
    result = plan(rows, priors, config)
    return result["today"], result["carried"]


if __name__ == "__main__":
    result = plan(load_rows(sys.argv[1]))
    for item in result["today"]:
        print(item["task_id"], item["merchant_name"], item["reason"], item["expected_gp"])
    print(f"carried over: {len(result['carried'])}")
    # Extra lines only when the switch is on, so switch-off output is byte-identical.
    if load_config()["suppress_soldout_tasks"]:
        print(f"suppressed: {len(result['suppressed'])}")
        for n in result["notes"]:
            print(f"note: {n}")
