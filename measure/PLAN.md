# Measuring the sold-out suppression switch

**Question.** When a deal has an auto-replenish schedule running, does dropping the rep's restock task cost GP? History says little or nothing (restocked within 30 days: 95.6% left alone vs 100% called; 30-day GP £22.61 vs £23.08). But that is observational, and within-merchant the band A gap is wide: £14.56 [£2.77, £27.78] on 47 calls. The holdout gives the causal answer.

**Design.** The holdout is already in `routing/plan.py`. A sold-out is eligible when its deal is in `input/suppressions.csv`, which `tools/build_suppressions.py` rebuilds every night from running schedules. Promised callbacks are never suppressed. `in_holdout(deal_id, pct)` picks a fixed set of eligible deals that keep their task. The hash is per deal, so a deal stays in the same arm on every run. Volume is about 119 eligible sold-outs a week. **Ask on Wed 11 Nov for `suppression_holdout_pct: 25`**, not the default 10. That keeps about 30 tasks a week instead of 12, costs about 3.6 rep-hours a week, and lets the test reach a decision (see below). It is a one-line config change, and it goes into the same review as the switch.

**Metric.** Mean `gp_30d_after_gbp` per eligible sold-out, suppressed minus task kept. It is adjusted for size band, and for each deal's mean 30-day GP over the prior 12 months (`gp_baseline_gbp`). The 90% interval comes from a merchant-cluster bootstrap. `measure/readout.py` computes it, along with n per arm, 30-day restock rate and rep-hours freed.

**Guardrails** (checked weekly; any breach means switch off, which is the full rollback):
- Restock within 30 days in the suppressed arm falls below 90% (history: 95.6%).
- The refund share for suppressed-arm merchants in `merchant_months` runs more than 3 points above the kept arm or above 8%. `refunds_90d_gbp` goes in the readout.
- The rep overdue (carried-over) count rises. It should fall, because about 107 slots a week (21 rep-hours) are freed.
- The routing fail-safe or "stale suppression rows" notes start appearing.

**Decision rule** (one look, on the date below; no weekly peeking). Keep the switch on if the CI lower bound is above −£2 per sold-out. Switch it off if the upper bound is below −£2. Otherwise there is not enough data yet, and the script prints the n needed. There is no verdict before 200 kept sold-outs with GP.

**How long.** I simulated history-shaped data with `readout.py --simulate --search` (20 runs per cell). No run reached the wrong verdict.

| Holdout | Baseline adj. | 26 wk: £0 world → keep on / £5 world → switch off | 39 wk |
|---|---|---|---|
| 10% | yes | 55% / 65% | 65% / 85% |
| 10% | no | 30% / 20%, and it plateaus | 40% / 20% |
| 25% | yes | **80% / 100%** | 85% / 100% |

At 10%, only about 180 distinct deals ever sit in the holdout. Deal-to-deal spread therefore never averages out, and more weeks barely help. The baseline adjustment and the 25% holdout are what make the test conclusive.

**Dates.** Today is Tue 10 Nov. Greg's OK at change review Wed 11 Nov 15:00 means Merchant Ops deploys and the switch goes on Thu 12 Nov, before the peak freeze (Mon 16 Nov to 7 Jan).
- 25%: sold-outs 12 Nov 2026 to 13 May 2027 (26 weeks). The 30-day GP window closes 12 Jun, so the **readout is Mon 14 Jun 2027**.
- 10%: 39 weeks, readout Mon 13 Sep 2027, with only about a 75% chance of a verdict.
- If 11 Nov is missed: next review Wed 13 Jan 2027, switch on 14 Jan, readout (25%) Mon 16 Aug 2027.

**What it is worth (ranges; source `analysis/estimate.py`).**
- **(a) The switch.** 107 task slots a week are freed, about 1,100 rep-hours a year. A/B no-schedule sold-outs left alone today run at about 132 a week, enough to absorb the slots. Each slot is worth 72% connect × within-merchant uplift (B low £6.69 to A high £17.02) × 92% after refunds, which is £4.43 to £11.28. Subtract at most £1.83 per suppressed task: 34% connect × the band-mixed upper bound of the schedule-deal uplift. The total is **about £14k to £63k GP a year**. If the time is not redeployed, it is only the hours (about £28k at an assumed £25/h).
- **(b) Priya's £340k.**
  - Her uplift itself roughly holds: within-merchant, no-schedule, weighted by calls, it is £10.29 against her £11.08. The big corrections are to scope.
  - About 19% of tasks are on schedule deals, where a call adds about nothing.
  - Most of the value is already earned by calls reps make today.
  - Refunds take about 8%, and rep time costs about £5 a task.
  - Working the whole uncalled no-schedule queue is worth **about £15k to £36k a year**, not £340k. Her same formula with corrected inputs gives £159k to £234k, but that counts calls already made.
  - Her second recommendation, automated cap raises for top merchants, already ran last peak: 329 schedules on 72 band-A merchants. Refund share hit 45% in Dec and 27% in Jan, against about 8% for other band-A merchants. That is about **£39k of extra refunds** for **£5k to £7k of extra November GP**, a **net loss of about £32k to £34k**.
