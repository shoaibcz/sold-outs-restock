# Change request: routing 2.16.0, sold-out suppression for auto-replenish deals

**For:** Greg Lindqvist (Merchant Ops). **Review:** Wed 11 Nov, 15:00. **From:** new builder, sold-outs.
**Code review:** Hana reviewed the diff against 2.15.0 (Tue 09:27-09:47). Her points (fail-safe scope, nightly build owner and failure mode) are fixed; her reply: "better. stale rows after 1 day, a note when the file's missing or empty, owner as an open question for Greg. that's where it belongs." After reading the full build script (09:47): "reads fine. switch stays off until Greg says so in writing."
**Greg (Tue 10:31):** "A config change that removes work and touches no merchant, I can live with before Monday. One page. Small, reversible, off by default. And Hana's seen it. Bring it to tomorrow's 15:00. If it's agreed there it can go through Friday's gate. Keep the holdout."
**Greg (Tue 10:44):** "Stop numbers are good. Who watches them? A name ... This is a deploy as well as a switch. It goes through Friday's gate and out before 17:00, or it waits for January. ... 25% holdout is fine. June is a long time to wait for an answer, though. Who runs the script we'll settle at 15:00 with Hana in the room."
**Greg (Tue 10:54):** "That's a page I can take to tomorrow. Nothing missing. Freeze: switching it off is allowed. Off is the safe direction. If a number trips, it goes off that day and you tell me in writing, same as you'd want from me. Review at 15:00, script owner settled there, then Friday's gate. If it clears both, it goes on."
**Status (Wed 16:13):** reviewed Wed 15:00; goes to Friday's gate, 11:00 (Greg: "Nothing new needed from you"). Agreed: 25% holdout, switching off during the freeze is allowed (same day, tell Greg in writing), script owner is Merchant Ops. Not yet agreed: switching it on; the switch stays off until Greg says so in writing.

**Timing:** this is a deploy (routing 2.16.0) as well as a switch. It goes through Friday 13 Nov's gate and out before 17:00, or it waits for January (freeze runs to 7 Jan).

## What changes
- Wires the existing `suppress_soldout_tasks` switch and `input/suppressions.csv` (both shipped unused in 2.15.0) into `plan.py`.
- With the switch **on**: a sold-out on a deal listed in the file gets no restock task. Listed = an auto-replenish schedule running that day (`tools/build_suppressions.py`, from your team's schedules export).
- Not suppressed, ever: promised callbacks; do-not-contact handling unchanged.
- A fixed share of listed deals keeps its task (holdout, by hash of deal_id), tagged in output, so we can measure what suppression costs. **25%** (`suppression_holdout_pct: 25`, agreed by Greg Tue 10:44); default in code is 10.
- No change to caps, schedules, Deal Alerts, ranking or priors. `env_overrides.json` untouched.

## Why
Deals with a running schedule restock within 30 days 96% of the time with no call (100% with one), same 30-day GP. ~119 such tasks a week (last 13 weeks of the data pack: sold-outs joined on deal_id to a schedule running on the sold-out date); ~107 come off lists with a 10% holdout, ~89 with 25% (the agreed holdout), ~18 rep-hours a week back to calls that pay (89 × 12 min).

## Risk
- **Switch off: none.** Output is byte-identical to 2.15.0 (golden-file test).
- **Switch on, wrong file:** a stale or bad file could hide real tasks. Guarded: rows older than 1 day are ignored; if the file would remove >50% of the sold-outs in the run's input, nothing is suppressed and the run logs a note (per rep while the input is one rep's file, as the routing README says; per run if all reps come in one file); a non-boolean switch value is refused at start.
- **Switch on, wrong idea:** if a call on a schedule deal does add GP, we lose it on ~107 tasks a week. Upper bound from history ≈ £1.83 per task (~£10k a year); the holdout measures it.
- **Precedence:** `env_overrides.json` wins over `routing.json` in both directions (tested). It has no routing keys today.

## Nightly build of the file (owner settled: Merchant Ops)
- `tools/build_suppressions.py` rewrites `input/suppressions.csv` from the schedules export, dated that day. It must run before the overnight routing run.
- **Owner (Greg, Wed 16:13):** "my team runs it, first step of the routing job, same scheduler, as your page proposed." Merchant Ops runs it as the first step of the routing job, in the same scheduler, so one can't run without the other.
- **The morning it doesn't run:** one missed night, yesterday's file is still used (schedules rarely change overnight). Two or more, every row is stale, nothing is suppressed and reps get their full lists, exactly as today. Each run logs a note when the switch is on and the file is missing, empty or stale, so it shows in the run logs.
- Input stays one rep's file per run, as the routing README defines it. No new columns in this change.

## Rollback
Set `suppress_soldout_tasks` to `false` (or in `env_overrides.json`). Applies from the next run. Nothing else to undo: tasks resume next morning; no data is changed.

## Who watches, and when (proposed)
- **Shoaib Mehdi (sold-outs builder)** checks every stop number below every Monday from 16 Nov, using `measure/readout.py`, and posts the result in #uk-soldouts, including during the freeze. Switching off is a config flip with no code; allowed (Greg, Tue 10:54): off the same day if a number trips, and I tell Greg in writing.
- **First real read, Mon 28 Dec:** sold-outs from the first two weeks (12-25 Nov), 30-day window closed. ~180 suppressed vs ~60 kept, enough to tell 96% restock from the 90% stop line. That answers "is it safe" in seven weeks.
- **The GP answer still needs until Mon 14 Jun 2027.** A gap of a few pounds per sold-out takes ~26 weeks at 25% to tell apart from zero. Shorter would mean a bigger holdout, which puts tasks back on lists.

## When to stop (any one → switch off)
- Suppressed-arm restock within 30 days < 90% (history 96%).
- Refund share for suppressed-arm merchants > 3 points above the holdout arm, or above 8%.
- Reps' overdue count goes up instead of down.
- Fail-safe or "stale rows" notes appear in run logs two nights running.
- Readout (Mon 14 Jun 2027): switch off if the 90% CI upper bound on GP per sold-out is below −£2.

## What I need from you
1. ~~OK to bring it to Wednesday's review~~ (yes, Tue 10:31). Switch it on before the freeze if it passes at the review and Friday's gate.
2. ~~Who runs `build_suppressions.py` nightly~~ (Merchant Ops, as the first step of the routing job, same scheduler: Greg, Wed 16:13).
3. ~~25% holdout~~ (yes, Tue 10:44).
4. OK that I'm the named watcher for the stop numbers, Mondays, in #uk-soldouts.
5. ~~Switch off during the freeze~~ (yes, Tue 10:54: off that day, tell Greg in writing).
