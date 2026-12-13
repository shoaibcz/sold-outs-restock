# Sold-outs: what's worth a call

Built for Dan Okafor's brief ("Sold-outs: the ask"), Tue–Thu, about 3 hours. Python 3.10+, standard library only
for everything that runs day to day (pandas only for `analysis/estimate.py`).

## Run it

```
python app.py --offline          # rep tool on http://localhost:8000 with fixture data, no key, no network
SANDBOX_KEY=... python app.py    # same tool on today's sandbox sold-outs (key from your Desk; never committed)
python -m unittest discover -s tests -t .              # tool, money, note reader, readout (offline)
cd routing && python -m unittest discover -s tests     # routing service (offline)
```

Note reader (spends LLM budget; results are cached in `results/flags.json`, so nothing else needs the key):
`SANDBOX_KEY=... python -m soldouts.notes --data <data-pack dir> --merchants @results/merchants_run1.txt`

Numbers behind every claim below: `python analysis/estimate.py --data <data-pack dir>` and `measure/PLAN.md`.

## What's here

| Brief item | Where | State |
|---|---|---|
| 1. Rep tool on a phone | `app.py`, `web/` (index.html, app.css, app.js), `soldouts/today.py`, `soldouts/api.py` | Works. A phone-first single page built from the Gold design: Home (next call), Merchants (search, advice filters, priority bars), merchant detail (£ and range, advice, latest quote with Yes/No, timeline), Done today, Results, choose-rep. Outcomes after a call (Mark agreed with a new cap in steps of 5, Said no, No answer, Don't call) with Undo; notes for next time. Screens in `screenshots/`. |
| 2. Reads the notes, checked against a rep | `soldouts/notes.py`, `results/flags.json`, `results/renee_check.json` | Ran on 151 merchants (today's + Renee Walsh's book), twice (prompt v1, v2): $1.15 of $20 in total. Checked with Renee; rules changed twice because of her. |
| 3. The money, in code | `soldouts/money.py`, `soldouts/params.json` | Works. Uplift − rep time − refund risk, per size band, low/mid/high. |
| 4. Routing change | `routing/` (diff against first commit) | Works, off by default, 32 tests. Not switched on. Greg took it to review Wed 11 Nov 15:00 and agreed the 25% holdout; the owner of the nightly script is settled there. |
| 5. How we'll know | `measure/readout.py`, `measure/PLAN.md` | Script + simulated power check. Real readout Mon 14 Jun 2027. |
| 6. Repo, tests, README | here | 30+ commits, ~70 tests. |
| 7. AI sessions | handed in separately | |
| 8. Notes for people | `notes/dan.txt`, `notes/greg_change_request.md` | |

## What I found (and decided)

> **Read every £ per call below as an upper bound.** The within-merchant comparison only learns from merchants
> that were called on some sold-outs and left on others, so it describes those merchants, not the whole band; and
> reps still choose which of a merchant's sold-outs to call. (Priya Nair, reviewing `analysis/estimate.py`: "'upper-ish'
> feels like the right wording. I'd keep that caveat in big letters.") The holdout is what turns it into a real number.

1. **About 1 in 5 restock tasks is on a deal that tops itself up.** Sold-outs on a deal with a running auto-replenish
   schedule restocked within 30 days 96% of the time when nobody called, 100% when called, same 30-day GP (£22.6 vs
   £23.1). ~119 a week. Routing can't see schedules, so it makes a task anyway. **Decision:** suppress those tasks,
   behind the existing switch, with a holdout to prove it.
2. **Priya's £11/call mostly survives; the £340k doesn't.** Within the same merchant the uplift is A £14.6, B £8.2,
   C £4.1, D £2.0 per connected call (weighted ≈ £10.3). But most of that is already earned by calls reps make today,
   ~19% of tasks are on self-restocking deals, refunds take ~8% and a task costs ~£5 of rep time. Working the whole
   uncalled queue is worth **~£15k–£36k a year**, not £340k.
   Checked with Priya first, privately (Dan asked that this stays between him, Priya and me until Friday). She
   confirmed the memo never joined the schedules ("Merchant Ops own them and I didn't have access, so I put it down as a
   caveat and assumed it was small"). She reviewed `analysis/estimate.py` (setup fair; keep the upper-bound caveat; band A
   schedule deals too thin to call) and is **updating the memo herself** (left-alone definition, schedules, scale-up,
   recommendation 2). Data issues fixed on the way: 526 duplicated CRM rows
   (sync replay) and 1,400 "Deal Alert sent" pseudo-calls logged as 0–4s calls in the Feb 2026 migration.
3. **Don't automate cap raises for top merchants before peak.** It was tried last year: 329 weekly schedules on 72
   band-A merchants, 10 Nov–5 Dec 2025. Their refund share hit **45% in December and 27% in January** (other band-A
   merchants: ~8%). ≈£39k extra refunds for £5–7k extra November GP. Priya's memo misses it because her outcome is
   30-day GP and the refunds land later. Big rep-agreed raises (>1.5× cap) show the same pattern, smaller (refund share
   14% vs 6% two months later).
4. **Call or not, per sold-out, is arithmetic, not AI.** `money.value()`: band uplift − 12 min × £25/h − refund risk.
   Band A/B without a schedule → call; C/D → skip; schedule running → skip. The £25/h is my assumption (no rep cost
   in the data). Ask Dan/Finance for the real one; it's one number in `params.json`.
5. **The AI reads and quotes; it doesn't decide alone.** Every flag must cite a row id and a quote that appears word for
   word in that row, or it's dropped (0 dropped in 302 merchant reads; 3 reads errored and are recorded, not guessed). Renee checked 7 merchants: **2 right, 4 wrong, 1 unknown**. Both right ones
   were the merchant's own words; all four wrong ones came from rep shorthand describing the place ("1 rooms",
   "auto top up"). She added: her own "full. leave." means it, older notes go stale, "full over Christmas" isn't
   "full full", and Food & Drink merchants say "full" and mean "send more". So now:
   - a merchant's own "we're full" (last 9 months) → leave it, except Food & Drink;
   - a rep's own explicit call ("full. leave.", last 90 days) → leave it;
   - everything else (descriptions, reviews, refunds) shows as quotes for the rep, never changes the advice.

   After the changes (prompt v2 + these rules) the tool's advice matches Renee on **6 of 7**; the miss (Linen Room)
   errs towards a call. Those are the same 7 merchants the rules were built from, so that's a fit, not a test.
   Prompt v2 also cut capacity flags 42 → 29 and "prefers no call" 34 → 20 (out-of-office replies no longer count).
6. **Routing change is built to be switched off.** Off by default; switch-off output is byte-identical to v2.15.0 (golden
   file test); `env_overrides.json` wins in both directions (tested); a string `"false"` is refused; promised callbacks
   are never suppressed; suppression rows older than 1 day are ignored (one missed nightly build is tolerated, two revert to full lists); if a file would wipe >50% of the run's input (one rep's file today) it
   suppresses nothing. Rollback = switch off.

## What it can't do / limits

- **Renee's check is 7 merchants, one rep, one region.** Enough to change the rule, not to quote an accuracy rate.
  Food & Drink rules are from Renee's word about Marcus's merchants; not checked with Marcus.
- **Uplift numbers are observational upper bounds.** Within-merchant removes "reps call big merchants" but not "reps
  call the deal that's hottest this week". The holdout only tests suppression, not the uplift of calls in general.
- **Auto-replenish deals, band A:** within merchant a call still shows £14.6 [£2.8, £27.8] on only 47 calls (mostly
  last year's bulk schedules). Treated as ~0 on the raw comparison; the holdout settles it.
- **Refunds are a flat 8% in every £ figure** (`REFUND_DRAG`, the merchant_months baseline). Big cap raises show 14.4% vs
  6.1% for small ones, but that is pulled up by the bulk-raise merchants (12.8% without them, 7.3% median) and reps choose
  who gets a big raise. If every extra call ended in a big raise, the totals would be ~7% lower; only some do, so the
  real effect is smaller. Read the £ ranges as upper-ish. (Raised by Priya Nair, reviewing `analysis/estimate.py`.)
- The tool reads today's sold-outs live but values each deal from history (the sandbox gives no 30-day value).
- `prefers_no_call` changes how to contact (text/email first), not whether.
- Marks go to the sandbox only; nothing reads them back into routing yet.
- The sandbox has no "call outcome" endpoint, only merchant marks. So the one-tap buttons after a call save a mark
  ("Raised the cap", "Said no", "No answer" as `other`; "Don't contact" as `no_call`), Undo deletes it, and "calls
  done" counts Call merchants that have a mark. Marks persist, so an old mark also counts as done.
- The tool isn't hosted; it runs with one command. `app.py` is a small stdlib server: it serves `web/` and a JSON API (`GET /api/cards`; `POST /api/mark`, `/api/unmark`, `/api/note`, `/api/answer`). All money maths stays on the server; the page only draws it and escapes all text.
- **No phone numbers in the data**, so the Call button can't dial. It shows "Calling..." with a line to dial from your own phone.
- **"Mark agreed" records the new cap as a sandbox mark** ("Raised the cap to N", code `other`). There is no API to change the real cap, so nothing else changes.
- The sandbox keeps one mark per merchant, so a later outcome replaces an earlier one. Plain notes and Yes/No answers on quotes are stored locally (`results/rep_notes.json`, `results/flag_answers.json`, git-ignored); only a "Don't contact" note reaches the shared mark.
- The Results screen shows no measured uplift yet: that comes from the holdout readout (Mon 14 Jun 2027).

## What I cut, and why

- **Note reader over all ~3,000 merchants.** Ran 151 (today's + Renee's book) so a rep could check it. A full run
  is ~$20 and unchecked; worth doing only after a Food & Drink rep (Marcus) has checked it the way Renee did.
- **Re-ranking the morning list with the money model.** Routing ranks with the `env_overrides` priors (0.46/0.43, a
  "temporary" fix from March that Hana confirms is still live). Changing ranking during the freeze is a bigger ask
  than suppression; left as is.
- **Nightly job for `suppressions.csv`.** `routing/tools/build_suppressions.py` builds it from schedules; who runs it
  is Greg's team's call (Hana: "not my call. Greg's").
- **Hosting**, login, and writing marks back into routing.
- **Deal Alert opens/clicks**: not in the pack (access takes days).

## Where AI is used, and how I checked it

- **In the product:** only `soldouts/notes.py` (Claude Sonnet 5.5 via the sandbox gateway). Quotes verified
  mechanically against the source row; results checked with Renee; rules changed on her answers. All sums are in
  `money.py`.
- **To build it:** Claude Code (sessions handed in). Two sub-agents wrote the rep tool and the measurement script; I
  reviewed their output, fixed two advice bugs in the tool (stale flags, `prefers_no_call`) and re-ran their numbers.
  The measurement agent corrected two of mine (refund share 14.4% not 13.8%; band A auto-replenish uplift not zero).
