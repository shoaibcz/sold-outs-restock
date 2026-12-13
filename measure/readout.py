"""Readout for the sold-out suppression holdout. Standard library only, runs offline.

    python measure/readout.py SOLDOUTS.csv [--holdout-pct 10] [--reps 2000] [--seed 7]
    python measure/readout.py --simulate [--weeks 26] [--per-week 119]

Input CSV, one row per sold-out: deal_id, merchant_id, size_band, sold_out_date,
suppression_eligible (0/1), restocked_date, gp_30d_after_gbp, refunds_90d_gbp (optional),
gp_baseline_gbp (optional: the deal's mean 30-day GP on its sold-outs in the 12 months before
the switch went on). Rows whose 30-day GP is blank (window not closed) count for n and restock,
not for GP.

Arm comes from the same stable hash routing uses (routing.plan.in_holdout):
eligible & in holdout -> "kept" (task still created), eligible & not in holdout -> "suppressed".
Non-eligible rows are ignored.

Effect = suppressed - kept, mean 30-day GP per sold-out, post-stratified by size band
(weights = eligible sold-outs per band; valid because the hash is random with respect to band).
If every GP row has gp_baseline_gbp, GP is first adjusted for it (CUPED: y - theta_band * (x - mean)),
which removes most of the persistent deal-to-deal spread and cuts the n needed several-fold.
90% interval: bootstrap over merchants (a merchant's deals stay together), fixed seed.
No verdict before MIN_KEPT kept sold-outs with GP: small holdouts give over-confident intervals.
Read it once, at the pre-registered date; re-reading every week inflates false calls.

Decision at THRESHOLD = -£2 per sold-out:
  lower bound > -2 -> keep on;  upper bound < -2 -> switch off;  else not enough data yet.
"""
import argparse
import csv
import math
import random
import statistics
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "routing"))
from routing.plan import in_holdout  # noqa: E402  (same hash as production routing)

THRESHOLD = -2.0
MINUTES_PER_TASK = 12
MIN_KEPT = 200
BANDS = "ABCD"
KEPT, SUPP = "task kept", "suppressed"

# Historical profile of sold-outs on deals with a running auto-replenish schedule,
# Oct 2025 - Sep 2026, from analysis/estimate.py (schedule_soldout_profile in uplift.json).
PROFILE = {
    "A": {"share": 0.115, "mean": 74.82, "between_cv": 0.77, "within_cv": 0.44, "restock30": 0.965, "merchants": 95},
    "B": {"share": 0.290, "mean": 24.77, "between_cv": 0.51, "within_cv": 0.53, "restock30": 0.954, "merchants": 209},
    "C": {"share": 0.342, "mean": 14.50, "between_cv": 0.72, "within_cv": 0.49, "restock30": 0.961, "merchants": 403},
    "D": {"share": 0.253, "mean": 7.94, "between_cv": 0.64, "within_cv": 0.42, "restock30": 0.953, "merchants": 431},
}
DEAL_CV = 0.25  # deal-to-deal spread within a merchant (assumption)


# ---------------------------------------------------------------- data in

def _num(v):
    v = (v or "").strip()
    return float(v) if v else None


def _day(v):
    v = (v or "").strip()
    return date.fromisoformat(v[:10]) if v else None


def load_rows(path):
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def prepare(rows, holdout_pct=10):
    """Eligible rows only, typed, with an arm."""
    out = []
    for r in rows:
        if str(r.get("suppression_eligible", "")).strip() not in ("1", "1.0", "true", "True"):
            continue
        sold, rest = _day(r["sold_out_date"]), _day(r.get("restocked_date"))
        band = (r.get("size_band") or "").strip().upper() or "?"
        out.append({
            "deal_id": r["deal_id"], "merchant_id": r["merchant_id"], "band": band, "sold": sold,
            "arm": KEPT if in_holdout(r["deal_id"], holdout_pct) else SUPP,
            "restock30": rest is not None and (rest - sold).days <= 30,
            "gp": _num(r.get("gp_30d_after_gbp")),
            "refunds": _num(r.get("refunds_90d_gbp")),
            "base": _num(r.get("gp_baseline_gbp")),
        })
    return out


# ---------------------------------------------------------------- estimate

def adjusted_gp(rows):
    """{id(row): outcome}. CUPED-adjusted when every GP row has a baseline, else raw GP."""
    gp_rows = [r for r in rows if r["gp"] is not None]
    if not gp_rows or any(r["base"] is None for r in gp_rows):
        return {id(r): r["gp"] for r in gp_rows}, False
    out = {}
    for band in {r["band"] for r in gp_rows}:
        b = [r for r in gp_rows if r["band"] == band]
        mx, my = statistics.fmean(r["base"] for r in b), statistics.fmean(r["gp"] for r in b)
        vx = sum((r["base"] - mx) ** 2 for r in b)
        theta = sum((r["base"] - mx) * (r["gp"] - my) for r in b) / vx if vx else 0.0
        for r in b:
            out[id(r)] = r["gp"] - theta * (r["base"] - mx)
    return out, True


def _cells(rows, y):
    """Per merchant: band, sum_kept, n_kept, sum_supp, n_supp of the outcome y."""
    m = {}
    for r in rows:
        if id(r) not in y:
            continue
        c = m.setdefault(r["merchant_id"], [r["band"], 0.0, 0, 0.0, 0])
        j = 1 if r["arm"] == KEPT else 3
        c[j] += y[id(r)]
        c[j + 1] += 1
    return list(m.values())


def _stratified(cells, weights):
    """Post-stratified difference (suppressed - kept). Bands missing an arm are skipped."""
    agg = defaultdict(lambda: [0.0, 0, 0.0, 0])
    for band, sk, nk, ss, ns in cells:
        a = agg[band]
        a[0] += sk; a[1] += nk; a[2] += ss; a[3] += ns
    num = den = 0.0
    for band, (sk, nk, ss, ns) in agg.items():
        if nk and ns:
            w = weights.get(band, 0)
            num += w * (ss / ns - sk / nk)
            den += w
    return num / den if den else None


def summarize(rows, reps=2000, seed=7, threshold=THRESHOLD):
    res = {"threshold": threshold, "arms": {}}
    for arm in (KEPT, SUPP):
        a = [r for r in rows if r["arm"] == arm]
        gp = [r["gp"] for r in a if r["gp"] is not None]
        rf = [r["refunds"] for r in a if r["refunds"] is not None]
        res["arms"][arm] = {
            "n": len(a), "n_gp": len(gp),
            "restock30": sum(r["restock30"] for r in a) / len(a) if a else None,
            "gp_mean": statistics.fmean(gp) if gp else None,
            "refunds_mean": statistics.fmean(rf) if rf else None,
        }
    res["rep_hours_freed"] = res["arms"][SUPP]["n"] * MINUTES_PER_TASK / 60
    days = [r["sold"] for r in rows]
    res["weeks"] = ((max(days) - min(days)).days + 1) / 7 if days else 0
    weights = defaultdict(int)
    for r in rows:
        if r["gp"] is not None:
            weights[r["band"]] += 1
    y, res["adjusted"] = adjusted_gp(rows)
    cells = _cells(rows, y)
    est = _stratified(cells, weights)
    res["diff"] = est
    lo = hi = None
    if est is not None and len(cells) > 1:
        rnd = random.Random(seed)
        bs = []
        for _ in range(reps):
            d = _stratified(rnd.choices(cells, k=len(cells)), weights)
            if d is not None:
                bs.append(d)
        bs.sort()
        if bs:
            lo, hi = bs[int(0.05 * (len(bs) - 1))], bs[int(math.ceil(0.95 * (len(bs) - 1)))]
    res["ci90"] = (lo, hi)
    res["verdict"], res["n_needed"] = decide(est, lo, hi, threshold, len(rows), res["arms"][KEPT]["n_gp"])
    return res


def decide(est, lo, hi, threshold, n, n_kept=MIN_KEPT):
    """(verdict, n needed or None)."""
    if lo is None:
        return "not enough data yet", None
    if n_kept >= MIN_KEPT:
        if lo > threshold:
            return "keep on", None
        if hi < threshold:
            return "switch off", None
    # Interval half-width shrinks ~1/sqrt(n). Assume the truth is the estimate, but at least
    # £1 away from the threshold (otherwise no finite sample settles it).
    half = (hi - lo) / 2
    dist = max(abs(est - threshold), 1.0)
    need = math.ceil(n * (half / dist) ** 2)
    if n_kept < MIN_KEPT:
        need = max(need, math.ceil(n * MIN_KEPT / max(n_kept, 1)))
    return "not enough data yet", max(need, n + 1)


# ---------------------------------------------------------------- report

def _gbp(x):
    return "n/a" if x is None else f"£{x:,.2f}"


def report(res):
    a, lines = res["arms"], []
    lines.append(f"Suppression holdout readout ({res['weeks']:.1f} weeks of eligible sold-outs)")
    for arm in (KEPT, SUPP):
        r = a[arm]
        rs = "n/a" if r["restock30"] is None else f"{r['restock30']:.1%}"
        extra = f", refunds 90d {_gbp(r['refunds_mean'])}" if r["refunds_mean"] is not None else ""
        lines.append(f"  {arm:<10} n={r['n']:>6,} (GP known {r['n_gp']:,})  restocked <=30d {rs}"
                     f"  mean 30-day GP {_gbp(r['gp_mean'])}{extra}")
    lo, hi = res["ci90"]
    adj = "band- and baseline-adjusted" if res["adjusted"] else "band-adjusted"
    lines.append(f"  suppressed - kept, 30-day GP per sold-out ({adj}): {_gbp(res['diff'])}"
                 f"  90% CI [{_gbp(lo)}, {_gbp(hi)}]")
    lines.append(f"  rep-hours freed: {res['rep_hours_freed']:,.1f} ({a[SUPP]['n']:,} tasks x {MINUTES_PER_TASK} min)")
    v, thr = res["verdict"], res["threshold"]
    if v == "keep on":
        msg = (f"KEEP ON. Even the worst case in the interval ({_gbp(lo)} per sold-out) costs less than "
               f"£{-thr:.0f}; the freed rep time is worth more.")
    elif v == "switch off":
        msg = (f"SWITCH OFF. Even the best case in the interval ({_gbp(hi)} per sold-out) loses more than "
               f"£{-thr:.0f} per sold-out.")
    else:
        need = res["n_needed"]
        if a[KEPT]["n_gp"] < MIN_KEPT:
            msg = f"NOT ENOUGH DATA YET. Fewer than {MIN_KEPT} kept sold-outs with 30-day GP."
        else:
            msg = "NOT ENOUGH DATA YET. The interval still straddles " + f"-£{-thr:.0f}."
        if need:
            rate = (a[KEPT]["n"] + a[SUPP]["n"]) / res["weeks"] if res["weeks"] else 0
            wk = f", about {need / rate:.0f} weeks at the current rate" if rate else ""
            msg += f" n needed ≈ {need:,} eligible sold-outs{wk}."
    lines.append("  verdict: " + msg)
    return "\n".join(lines)


# ---------------------------------------------------------------- simulation

def _gamma_mean(rnd, mean, cv):
    if cv <= 0:
        return mean
    k = 1 / cv ** 2
    return rnd.gammavariate(k, mean / k)


def simulate(weeks=26, per_week=119, cost=0.0, seed=1, holdout_pct=10, start=date(2027, 1, 11),
             profile=PROFILE):
    """Synthetic eligible sold-outs shaped like history (band mix, GP level and spread, how much of
    the spread is merchant-to-merchant, ~1.6 schedule deals per merchant, restock rate).
    `cost` = £ of 30-day GP a suppressed sold-out loses on average, applied in proportion to its GP.
    gp_baseline_gbp = mean of three earlier sold-outs of the same deal (what the deal history gives)."""
    rnd = random.Random(seed)
    overall = sum(p["share"] * p["mean"] for p in profile.values())
    factor = max(0.0, 1 - cost / overall)
    deals = {}
    for band, p in profile.items():
        deals[band] = []
        for i in range(p["merchants"]):
            mid, mu = f"S{band}{i:04d}", _gamma_mean(rnd, p["mean"], p["between_cv"])
            for k in range(rnd.choices([1, 2, 3], [0.6, 0.3, 0.1])[0]):
                deals[band].append((f"D{mid}-{k + 1}", mid, _gamma_mean(rnd, mu, DEAL_CV)))
    bands, shares = list(profile), [profile[b]["share"] for b in profile]
    rows = []
    for w in range(weeks):
        for _ in range(per_week):
            band = rnd.choices(bands, shares)[0]
            deal, mid, mu = rnd.choice(deals[band])
            cv = profile[band]["within_cv"]
            gp = _gamma_mean(rnd, mu, cv)
            base = statistics.fmean(_gamma_mean(rnd, mu, cv) for _ in range(3))
            supp = not in_holdout(deal, holdout_pct)
            r30 = profile[band]["restock30"] - (0.06 if (supp and cost) else 0)
            if not supp:
                r30 = min(1.0, r30 + 0.01)
            sold = date.fromordinal(start.toordinal() + 7 * w + rnd.randint(0, 6))
            rest = date.fromordinal(sold.toordinal() + rnd.randint(1, 30)) if rnd.random() < r30 else None
            rows.append({"deal_id": deal, "merchant_id": mid, "size_band": band,
                         "sold_out_date": sold.isoformat(), "suppression_eligible": "1",
                         "restocked_date": rest.isoformat() if rest else "",
                         "gp_30d_after_gbp": f"{gp * factor if supp else gp:.2f}",
                         "refunds_90d_gbp": f"{gp * 0.08:.2f}",
                         "gp_baseline_gbp": f"{base:.2f}"})
    return rows


def power(cost, weeks_list=(13, 26, 39, 52, 78, 104), per_week=119, holdout_pct=10, runs=20,
          reps=300, seed=100, use_baseline=True):
    """Single pre-registered look at each horizon: share of synthetic histories per verdict."""
    tally = {w: defaultdict(int) for w in weeks_list}
    for k in range(runs):
        raw = simulate(max(weeks_list), per_week, cost, seed=seed + k, holdout_pct=holdout_pct)
        if not use_baseline:
            for r in raw:
                r["gp_baseline_gbp"] = ""
        rows = prepare(raw, holdout_pct)
        start = min(r["sold"] for r in rows)
        for w in weeks_list:
            sub = [r for r in rows if (r["sold"] - start).days < 7 * w]
            tally[w][summarize(sub, reps=reps, seed=seed)["verdict"]] += 1
    return tally


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("csv", nargs="?")
    ap.add_argument("--holdout-pct", type=int, default=10, help="must match suppression_holdout_pct")
    ap.add_argument("--reps", type=int, default=2000)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--simulate", action="store_true")
    ap.add_argument("--weeks", type=int, default=26)
    ap.add_argument("--per-week", type=int, default=119)
    ap.add_argument("--search", action="store_true",
                    help="with --simulate: verdicts at 13..104 weeks over many synthetic histories")
    ap.add_argument("--runs", type=int, default=20)
    a = ap.parse_args(argv)
    if a.simulate:
        for cost, label in [(0.0, "no-effect world (suppression costs £0)"),
                            (5.0, "cost world (suppression costs £5 per sold-out)")]:
            print(f"--- simulated {label}, {a.weeks} weeks x {a.per_week}/week, holdout {a.holdout_pct}%")
            rows = prepare(simulate(a.weeks, a.per_week, cost, seed=a.seed, holdout_pct=a.holdout_pct),
                           a.holdout_pct)
            print(report(summarize(rows, a.reps, a.seed)))
            if a.search:
                for use_base in (True, False):
                    t = power(cost, per_week=a.per_week, holdout_pct=a.holdout_pct, runs=a.runs,
                              use_baseline=use_base)
                    lab = "with baseline adjustment" if use_base else "GP only, no baseline"
                    print(f"  single readout after N weeks, {a.runs} synthetic histories, {lab}:")
                    for w, c in t.items():
                        print(f"    {w:>3} wk: keep on {c['keep on']:>2}  switch off {c['switch off']:>2}"
                              f"  not enough data {c['not enough data yet']:>2}")
        return
    if not a.csv:
        ap.error("give a CSV or --simulate")
    rows = prepare(load_rows(a.csv), a.holdout_pct)
    if not rows:
        print("No suppression-eligible rows in the file.")
        return
    print(report(summarize(rows, a.reps, a.seed)))


if __name__ == "__main__":
    main()
