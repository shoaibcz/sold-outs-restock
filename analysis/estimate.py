"""What is a restock call worth? Reproduces the memo, fixes it, and prices the suppression switch.

    python analysis/estimate.py --data DATA_DIR [--reps 2000] [--seed 7]

DATA_DIR holds the data-pack CSVs (activities, sold_out_deals, merchants,
auto_replenish_schedules, merchant_months). Nothing here is needed by the tests.
Writes analysis/output/uplift.json (uplift table + the numbers quoted in measure/PLAN.md).

Definitions
- Period: sold-outs 2025-10-01..2026-09-30 (the memo's window; Oct 2026 has no 30-day GP yet).
- Connected call: activities type=call, duration_s>=120, sold_out_id filled.
- Clean CRM: drop rows repeated by the sync replay (same merchant, sold-out, date, type, owner,
  duration, subject) and the Feb 2026 migration rows 'Deal Alert sent' (0-4s automated "calls").
- Schedule running: an auto_replenish_schedules row on the deal with start <= sold-out date and
  end blank or >= sold-out date.
- Uplift: within-merchant (merchant fixed effects) difference in gp_30d_after_gbp, connected call
  vs left alone (no logged activity), by size band. 90% interval: merchant-cluster bootstrap.
  Still observational: reps choose which deals to call, so read it as an upper-ish estimate.
"""
import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

PERIOD = ("2025-10-01", "2026-09-30")
DUP_KEY = ["merchant_id", "sold_out_id", "activity_date", "type", "owner_id", "duration_s", "subject"]
PSEUDO_SUBJECT = "Deal Alert sent"
BANDS = "ABCD"
MIN_PER_TASK = 12
REP_COST_PER_HOUR = 25.0      # assumption, same as soldouts/params.json
REFUND_DRAG = 0.08            # baseline refund share of GP (merchant_months, ~6-8%)
THRESHOLD = -2.0              # decision threshold on (suppressed - kept) GP per sold-out
OUT = Path(__file__).resolve().parent / "output"


def gbp(x):
    return f"£{x:,.0f}" if abs(x) >= 100 else f"£{x:,.2f}"


def load(data):
    d = Path(data)
    act = pd.read_csv(d / "activities.csv")
    so = pd.read_csv(d / "sold_out_deals.csv", parse_dates=["sold_out_date", "restocked_date"])
    mer = pd.read_csv(d / "merchants.csv")
    sch = pd.read_csv(d / "auto_replenish_schedules.csv", parse_dates=["start_date", "end_date"])
    mm = pd.read_csv(d / "merchant_months.csv")
    so = so.merge(mer[["merchant_id", "size_band"]], on="merchant_id", how="left")
    j = so[["sold_out_id", "deal_id", "sold_out_date"]].merge(sch, on="deal_id")
    run = j[(j.start_date <= j.sold_out_date) & (j.end_date.isna() | (j.end_date >= j.sold_out_date))]
    so["sched"] = so.sold_out_id.isin(run.sold_out_id)
    so["sched_bulk"] = so.sold_out_id.isin(run[run.created_by == "merchant_ops_bulk"].sold_out_id)
    so["r30"] = (so.restocked_date - so.sold_out_date).dt.days <= 30
    return act, so, mer, sch, mm


def classify(so, act):
    x = act[act.sold_out_id.notna()]
    called = set(x[(x.type == "call") & (x.duration_s >= 120)].sold_out_id)
    touched = set(x.sold_out_id)
    g = pd.Series("left alone", index=so.index)
    g[so.sold_out_id.isin(touched)] = "attempted"
    g[so.sold_out_id.isin(called)] = "called"
    return g


def fe_parts(z):
    """Per-merchant pieces of the within-merchant estimator (sum(yd*td) / sum(td^2))."""
    z = z[z.grp.isin(["called", "left alone"])].copy()
    z["T"] = (z.grp == "called").astype(float)
    both = z.groupby("merchant_id")["T"].agg(["min", "max"])
    z = z[z.merchant_id.isin(both[(both["min"] == 0) & (both["max"] == 1)].index)]
    z["yd"] = z.gp_30d_after_gbp - z.groupby("merchant_id").gp_30d_after_gbp.transform("mean")
    z["td"] = z["T"] - z.groupby("merchant_id")["T"].transform("mean")
    z["num"], z["den"] = z.yd * z.td, z.td ** 2
    return z.groupby("merchant_id")[["num", "den"]].sum().to_numpy(), int((z["T"] == 1).sum())


def uplift(z, rng, reps):
    P, n_called = fe_parts(z)
    est = P[:, 0].sum() / P[:, 1].sum()
    idx = rng.integers(0, len(P), (reps, len(P)))
    bs = P[idx, 0].sum(1) / P[idx, 1].sum(1)
    lo, hi = np.percentile(bs, [5, 95])
    return {"mid": round(est, 2), "low": round(lo, 2), "high": round(hi, 2),
            "merchants": len(P), "called": n_called}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--reps", type=int, default=2000)
    ap.add_argument("--seed", type=int, default=7)
    a = ap.parse_args(argv)
    rng = np.random.default_rng(a.seed)
    act_raw, so, mer, sch, mm = load(a.data)
    out = {"period": PERIOD, "bootstrap": {"reps": a.reps, "seed": a.seed, "level": 0.90, "cluster": "merchant"}}

    # 1. Memo replication ----------------------------------------------------------------
    so["grp_raw"] = classify(so, act_raw)
    p = so[so.sold_out_date.between(*PERIOD)].copy()
    weeks = (pd.Timestamp(PERIOD[1]) - pd.Timestamp(PERIOD[0])).days / 7 + 1 / 7
    print(f"== 1. Memo replication (raw CRM, {PERIOD[0]}..{PERIOD[1]}): {len(p):,} sold-outs")
    g = p.groupby("grp_raw").gp_30d_after_gbp.agg(["size", "mean"])
    for k in ["called", "attempted", "left alone"]:
        print(f"   {k:<11} n={g.loc[k, 'size']:>6,}  30-day GP {gbp(g.loc[k, 'mean'])}")
    t = p.groupby(["size_band", "grp_raw"]).gp_30d_after_gbp.agg(["size", "mean"]).unstack()
    diff = t["mean"]["called"] - t["mean"]["left alone"]
    memo_w = float(np.average(diff, weights=t["size"]["called"]))
    for b in BANDS:
        print(f"   band {b}: called {gbp(t['mean']['called'][b])} vs left alone {gbp(t['mean']['left alone'][b])}"
              f"  diff {gbp(diff[b])}")
    print(f"   weighted by calls: {gbp(memo_w)}/call  -> x600 tasks/wk x52 = {gbp(memo_w * 600 * 52)}/yr"
          f"  (memo: £11.08, £340k)")
    out["memo"] = {"weighted_diff": round(memo_w, 2), "by_band": diff.round(2).to_dict(),
                   "annual_gbp": round(memo_w * 600 * 52), "tasks_per_week_actual": round(len(p) / weeks)}

    # 2. Fixes ---------------------------------------------------------------------------
    dup = act_raw.duplicated(DUP_KEY)
    act = act_raw[~dup]
    pseudo = act[act.subject == PSEUDO_SUBJECT]
    act = act[act.subject != PSEUDO_SUBJECT]
    so["grp"] = classify(so, act)
    p = so[so.sold_out_date.between(*PERIOD)].copy()
    moved = int(((p.grp_raw == "attempted") & (p.grp == "left alone")).sum())
    print(f"\n== 2. Fixes")
    print(f"   sync-replay duplicates dropped: {int(dup.sum()):,} activity rows")
    print(f"   'Deal Alert sent' pseudo-calls dropped: {len(pseudo):,} rows, duration {pseudo.duration_s.min():.0f}-"
          f"{pseudo.duration_s.max():.0f}s, {pseudo.activity_date.min()}..{pseudo.activity_date.max()}, "
          f"owner {', '.join(pseudo.owner_id.unique())}; {moved:,} sold-outs move attempted -> left alone")
    print(f"   (neither fix changes who counts as 'called': both only touch <120s rows or repeats)")
    sg = p.groupby(["sched", "grp"]).agg(n=("gp_30d_after_gbp", "size"), gp=("gp_30d_after_gbp", "mean"),
                                         r30=("r30", "mean"))
    for s_, lab in [(False, "no schedule"), (True, "schedule running")]:
        print(f"   {lab}:")
        for k in ["called", "attempted", "left alone"]:
            r = sg.loc[(s_, k)]
            print(f"      {k:<11} n={int(r.n):>6,}  GP {gbp(r.gp)}  restocked <=30d {r.r30:.1%}")
    out["fixes"] = {"duplicates": int(dup.sum()), "pseudo_calls": len(pseudo), "moved_to_left_alone": moved,
                    "schedule_restock30": {k: round(float(sg.loc[(True, k)].r30), 3) for k in ["called", "left alone"]},
                    "schedule_gp": {k: round(float(sg.loc[(True, k)].gp), 2) for k in ["called", "left alone"]}}

    # 3. Within-merchant uplift ------------------------------------------------------------
    print(f"\n== 3. Within-merchant call uplift on 30-day GP (90% merchant-cluster bootstrap, {a.reps} reps)")
    table = {"no_schedule": {}, "schedule_running": {}}
    for key, mask in [("no_schedule", ~p.sched), ("schedule_running", p.sched)]:
        print(f"   {key}:")
        for b in BANDS:
            u = uplift(p[mask & (p.size_band == b)], rng, a.reps)
            table[key][b] = u
            print(f"      {b}: {gbp(u['mid'])} [{gbp(u['low'])}, {gbp(u['high'])}]"
                  f"  ({u['merchants']} merchants, {u['called']} called)")
    ns = p[~p.sched]
    wcalls = ns[ns.grp == "called"].size_band.value_counts()
    w_avg = sum(table["no_schedule"][b]["mid"] * wcalls[b] for b in BANDS) / wcalls.sum()
    print(f"   no-schedule, weighted by calls (memo's weighting): {gbp(w_avg)}")
    s_ex = p[p.sched & ~p.sched_bulk & ~p.sold_out_date.between("2025-11-01", "2026-01-31")]
    uA = uplift(s_ex[s_ex.size_band == "A"], rng, a.reps)
    print(f"   schedule band A excl. bulk schedules and Nov-Jan: {gbp(uA['mid'])} [{gbp(uA['low'])}, {gbp(uA['high'])}]")
    print("   NOTE: on schedule deals raw means are equal (called vs left alone) but within-merchant A and B are")
    print("   positive with wide intervals: few called (reps rarely call these) and the same selection as above.")
    out["uplift_gbp"] = table
    out["uplift_weighted_by_calls_no_schedule"] = round(w_avg, 2)

    # 4. Refunds after a big cap raise ---------------------------------------------------------
    mm["share"] = mm.refunds_gbp / (mm.gp_gbp + mm.refunds_gbp)
    raised = set(act[(act.type == "call") & (act.duration_s >= 120) &
                     (act.subject == "Restock call - cap raised")].sold_out_id.dropna())
    c = so[so.sold_out_id.isin(raised)].copy()
    c["month"] = (c.sold_out_date.dt.to_period("M") + 2).astype(str)
    c = c.merge(mm[["merchant_id", "month", "share"]], on=["merchant_id", "month"])
    c["big"] = c.new_cap / c.cap > 1.5
    r = c.groupby("big").share.agg(["size", "mean", "median"])
    print(f"\n== 4. Merchant refund share 2 months after a call that raised the cap (all months in pack)")
    print(f"   raise >1.5x: {r.loc[True, 'mean']:.1%} (n={int(r.loc[True, 'size'])}, median {r.loc[True, 'median']:.1%})"
          f"   raise <=1.5x: {r.loc[False, 'mean']:.1%} (n={int(r.loc[False, 'size'])})")
    rex = c[~c.merchant_id.isin(sch[sch.created_by == "merchant_ops_bulk"].merchant_id)].groupby("big").share.mean()
    print(f"   excluding the 72 bulk-raise merchants: {rex[True]:.1%} vs {rex[False]:.1%}")
    out["refund_after_big_raise"] = {"big": round(r.loc[True, "mean"], 4), "small": round(r.loc[False, "mean"], 4),
                                     "big_median": round(r.loc[True, "median"], 4),
                                     "big_excl_bulk_merchants": round(rex[True], 4)}

    # 5. Bulk automated cap raise, last peak ----------------------------------------------------
    bulk = sch[sch.created_by == "merchant_ops_bulk"]
    bm = set(bulk.merchant_id)
    A = set(mer[mer.size_band == "A"].merchant_id)
    mm["grp"] = np.where(mm.merchant_id.isin(bm), "bulk", np.where(mm.merchant_id.isin(A), "otherA", ""))
    g = mm[mm.grp != ""].groupby(["month", "grp"])[["gp_gbp", "refunds_gbp"]].sum().unstack()
    gross = g["gp_gbp"] + g["refunds_gbp"]
    share = g["refunds_gbp"] / gross
    print(f"\n== 5. Bulk cap raise: {len(bulk)} {bulk.cadence.iloc[0]} schedules, {len(bm)} merchants "
          f"(bands {''.join(sorted(mer[mer.merchant_id.isin(bm)].size_band.unique()))}), "
          f"{bulk.start_date.min():%Y-%m-%d}..{bulk.end_date.max():%Y-%m-%d}")
    extra = 0.0
    for mth in ["2025-12", "2026-01"]:
        exp_ = share.loc[mth, "otherA"] * gross.loc[mth, "bulk"]
        extra += g["refunds_gbp"].loc[mth, "bulk"] - exp_
        print(f"   {mth}: refund share {share.loc[mth, 'bulk']:.1%} vs other A {share.loc[mth, 'otherA']:.1%}; "
              f"refunds {gbp(g['refunds_gbp'].loc[mth, 'bulk'])} vs {gbp(exp_)} at the other-A share")
    base = ["2025-08", "2025-09", "2025-10"]
    gains = {}
    for lab, ref in [("vs Oct 2025", ["2025-10"]), ("vs Aug-Oct 2025", base)]:
        idx = g["gp_gbp"].loc["2025-11", "otherA"] / g["gp_gbp"].loc[ref, "otherA"].mean()
        gains[lab] = g["gp_gbp"].loc["2025-11", "bulk"] - idx * g["gp_gbp"].loc[ref, "bulk"].mean()
    print(f"   extra refunds Dec-Jan: {gbp(extra)}.  Nov 2025 GP gained (diff-in-diff vs other A): "
          f"{gbp(min(gains.values()))}-{gbp(max(gains.values()))}")
    print(f"   net: roughly {gbp(min(gains.values()) - extra)} to {gbp(max(gains.values()) - extra)} "
          f"- the memo's recommendation 2 already ran once and lost money")
    out["bulk_raise"] = {"schedules": len(bulk), "merchants": len(bm),
                         "share": {m_: {"bulk": round(share.loc[m_, "bulk"], 3), "otherA": round(share.loc[m_, "otherA"], 3)}
                                   for m_ in ["2025-11", "2025-12", "2026-01", "2026-02"]},
                         "extra_refunds_dec_jan": round(extra), "nov_gp_gained": {k: round(v) for k, v in gains.items()}}

    # 6. Weekly suppressible volume -------------------------------------------------------------
    last = so.sold_out_date.max()
    recent = so[so.sold_out_date > last - pd.Timedelta(days=91)]
    per_wk = recent.sched.sum() / 13
    print(f"\n== 6. Sold-outs on a deal with a running schedule (suppressible tasks), last 13 weeks to {last:%Y-%m-%d}")
    print(f"   {per_wk:.0f}/week -> ~{per_wk * 0.9:.0f} suppressed + ~{per_wk * 0.1:.0f} holdout; "
          f"{per_wk * 0.9 * MIN_PER_TASK / 60:.1f} rep-hours/week of task slots freed")
    ps = p[p.sched]
    band_share = ps.size_band.value_counts(normalize=True).reindex(list(BANDS))
    print(f"   band mix: " + ", ".join(f"{b} {band_share[b]:.0%}" for b in BANDS))
    out["suppressible_per_week"] = round(float(per_wk), 1)

    # Profile for the readout simulator (measure/readout.py embeds these)
    prof = {}
    for b in BANDS:
        z = ps[(ps.size_band == b) & ps.gp_30d_after_gbp.notna()]
        mmean = z.groupby("merchant_id").gp_30d_after_gbp.mean()
        within = z.gp_30d_after_gbp - z.groupby("merchant_id").gp_30d_after_gbp.transform("mean")
        prof[b] = {"share": round(band_share[b], 3), "mean": round(z.gp_30d_after_gbp.mean(), 2),
                   "between_cv": round(mmean.std() / mmean.mean(), 2),
                   "within_cv": round(within.std() / z.gp_30d_after_gbp.mean(), 2),
                   "restock30": round(z[z.grp != "called"].r30.mean(), 3),
                   "merchants": int(z.merchant_id.nunique())}
    out["schedule_soldout_profile"] = prof
    print("   simulator profile: " + json.dumps(prof))

    # 7. Value ranges -----------------------------------------------------------------------------
    print(f"\n== 7. Value")
    sup = per_wk * 0.9
    u = table["no_schedule"]
    nsab = ns[ns.size_band.isin(["A", "B"])]
    conn_ab = (nsab.grp == "called").sum() / nsab.grp.isin(["called", "attempted"]).sum()
    conn_s = (ps.grp == "called").sum() / ps.grp.isin(["called", "attempted"]).sum()
    left_ab = nsab[nsab.grp == "left alone"].size_band.value_counts() / weeks
    cost_ub = conn_s * sum(band_share[b] * max(table["schedule_running"][b]["high"], 0) for b in BANDS)
    slot_lo = conn_ab * u["B"]["low"] * (1 - REFUND_DRAG)
    slot_hi = conn_ab * u["A"]["high"] * (1 - REFUND_DRAG)
    a_lo, a_hi = sup * (slot_lo - cost_ub) * 52, sup * slot_hi * 52
    print(f"   (a) switch: {sup:.0f} slots/wk freed; A/B no-schedule tasks left alone today: "
          f"{left_ab.get('A', 0):.0f}+{left_ab.get('B', 0):.0f}/wk (enough to fill them)")
    print(f"       per slot: connect rate {conn_ab:.0%} x uplift (B low {gbp(u['B']['low'])} .. A high {gbp(u['A']['high'])})"
          f" x (1-{REFUND_DRAG:.0%} refunds) = {gbp(slot_lo)}..{gbp(slot_hi)}")
    print(f"       minus at most {gbp(cost_ub)}/suppressed task (connect {conn_s:.0%} x band-mixed upper bound of the"
          f" schedule-deal uplift)")
    print(f"       => {gbp(a_lo)} to {gbp(a_hi)} GP/yr, plus {sup * MIN_PER_TASK / 60 * 52:,.0f} rep-hours/yr"
          f" (~{gbp(sup * MIN_PER_TASK / 60 * 52 * REP_COST_PER_HOUR)} at £{REP_COST_PER_HOUR:.0f}/h if not redeployed)")
    # (b) Priya's 340k, corrected
    wk_ns = ns.size_band.value_counts() / weeks
    wk_unc = ns[ns.grp != "called"].size_band.value_counts() / weeks
    rep_cost = MIN_PER_TASK / 60 * REP_COST_PER_HOUR
    conn_ns = {b: (ns[ns.size_band == b].grp == "called").sum() / ns[ns.size_band == b].grp.isin(["called", "attempted"]).sum()
               for b in BANDS}

    def same_formula(k):
        return sum(wk_ns[b] * u[b][k] for b in BANDS) * 52 * (1 - REFUND_DRAG)

    def incremental(k):  # work every currently-uncalled no-schedule task; only bands where it pays
        tot = 0.0
        for b in BANDS:
            v = conn_ns[b] * u[b][k] * (1 - REFUND_DRAG) - rep_cost
            tot += wk_unc[b] * max(v, 0) * 52
        return tot
    b1 = (same_formula("low"), same_formula("high"))
    b2 = (incremental("low"), incremental("high"))
    print(f"   (b) memo £340k = £11 x 600 x 52. Corrected:")
    print(f"       same formula, no-schedule tasks only ({wk_ns.sum():.0f}/wk), within-merchant uplift by band, "
          f"less {REFUND_DRAG:.0%} refunds: {gbp(b1[0])}..{gbp(b1[1])}/yr - but most of that is earned by calls already made")
    print(f"       incremental from working the uncalled queue ({wk_unc.sum():.0f}/wk), x connect rate, less refunds"
          f" and £{rep_cost:.0f} rep time, only where positive: {gbp(b2[0])}..{gbp(b2[1])}/yr")
    out["value"] = {"switch_gbp_per_year": [round(a_lo), round(a_hi)], "slots_per_week": round(sup, 1),
                    "connect_rate_ab": round(conn_ab, 3), "suppression_cost_ub_per_task": round(cost_ub, 2),
                    "memo_same_formula_corrected": [round(x) for x in b1],
                    "memo_incremental_corrected": [round(x) for x in b2]}

    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "uplift.json").write_text(json.dumps(out, indent=2, default=float))
    print(f"\nwrote {OUT / 'uplift.json'}")


if __name__ == "__main__":
    main()
