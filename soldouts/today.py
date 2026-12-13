"""Today's restock tasks as cards a rep can act on. Pure functions: no network, no files.

    build_cards(today, schedules, months, flags, marks) -> [card, ...]   (sorted)

- today:     GET /soldouts/today response ({"date": "YYYY-MM-DD", "data": [...]}) or just its rows
- schedules: {merchant_id: [schedule rows]}           (GET /automation/schedules)
- months:    {merchant_id: [merchant-month rows]}     (GET /merchant-months)
- flags:     results/flags.json contents, {merchant_id: {"flags": [...]}}; may be {} or None
- marks:     {merchant_id: mark row}                  (GET /marks); optional

The money comes from soldouts.money.value; this module only gathers its inputs.
"""
from datetime import date

from soldouts.money import value

CAPACITY_FLAGS = ("capacity_limit", "service_problems")
ACTION_ORDER = {"call": 0, "check_capacity": 1, "skip": 2, "do_not_contact": 3}
ACTION_LABEL = {"call": "Call", "check_capacity": "Small raise only", "skip": "Skip",
                "do_not_contact": "Do not contact"}
REFUND_MONTHS = 6


def _day(s):
    s = (s or "").strip()
    return date.fromisoformat(s[:10]) if s else None


def schedule_running(schedules, deal_id, on):
    """True if a schedule for this deal has started by `on` and not ended before it (blank end = running)."""
    on = _day(on) if isinstance(on, str) else on
    for s in schedules or []:
        if s.get("deal_id") != deal_id:
            continue
        start, end = _day(s.get("start_date")), _day(s.get("end_date"))
        if start and start > on:
            continue
        if end is None or end >= on:
            return True
    return False


def refund_share(months, on, n=REFUND_MONTHS):
    """refunds / (gp + refunds) over the last n complete months before `on`. None if no usable data."""
    on = _day(on) if isinstance(on, str) else on
    current = f"{on.year:04d}-{on.month:02d}"
    rows = sorted((m for m in months or [] if (m.get("month") or "") < current), key=lambda m: m["month"])[-n:]
    gp = sum(float(m.get("gp_gbp") or 0) for m in rows)
    ref = sum(float(m.get("refunds_gbp") or 0) for m in rows)
    if gp + ref <= 0:
        return None
    return round(ref / (gp + ref), 4)


def merchant_flags(flags, merchant_id):
    entry = (flags or {}).get(merchant_id) or {}
    out = []
    for f in entry.get("flags", []) if isinstance(entry, dict) else []:
        if not isinstance(f, dict) or not f.get("flag"):
            continue
        out.append({k: f.get(k, "") or "" for k in ("flag", "quote", "why", "source", "date", "id")})
    return out


DECIDING_SOURCES = ("merchant reply",)
FLAG_MAX_AGE_DAYS = 270  # older flags are shown but don't change today's advice


REP_CALL_MAX_AGE_DAYS = 90
FULL_MEANS_BUSY_CATEGORIES = ("Food & Drink",)


def _recent(d, on, max_age=FLAG_MAX_AGE_DAYS):
    try:
        on_d = on if isinstance(on, date) else _day(on)
        return (on_d - _day(d)).days <= max_age
    except Exception:
        return False


def build_card(row, on, schedules, months, flags, mark=None):
    mid = row.get("merchant_id")
    auto = schedule_running(schedules.get(mid, []), row.get("deal_id"), on)
    share = refund_share(months.get(mid, []), on)
    fl = merchant_flags(flags, mid)
    recent = [f for f in fl if _recent(f.get("date"), on)]
    # Checked with Renee Walsh (results/renee_check.json): flags were right when the merchant
    # said it in their own words, wrong 4/4 times when taken from rep shorthand. So only a
    # merchant's own recent reply changes the advice; everything else is shown, not acted on.
    capacity = any(f["flag"] in CAPACITY_FLAGS and f.get("source") in DECIDING_SOURCES for f in recent) \
        and (row.get("category") or "") not in FULL_MEANS_BUSY_CATEGORIES
    # Renee: "when i write full. leave. i mean it" but "older ones are out of date". So a rep's
    # explicit call counts too, for 90 days. Descriptions of the place never decide.
    leave = [f for f in fl if f["flag"] == "rep_said_leave" and _recent(f.get("date"), on, REP_CALL_MAX_AGE_DAYS)]
    v = value(row.get("size_band"), auto, do_not_contact=bool(row.get("do_not_contact")),
              capacity_flag=capacity, merchant_refund_share=share)
    # Renee: "full over xmas isnt the same as full full. marcus's lot write full and mean send
    # more. theyre restaurants". So "full" only decides outside Food & Drink.
    full_means_limit = (row.get("category") or "") not in FULL_MEANS_BUSY_CATEGORIES
    said_full = [f for f in recent if f["flag"] == "capacity_limit" and f.get("source") in DECIDING_SOURCES
                 and full_means_limit]
    if said_full and v.action in ("call", "check_capacity"):
        v.action, v.why = "skip", f"Merchant said: \"{said_full[0]['quote']}\" ({said_full[0]['date']})."
    elif leave and v.action in ("call", "check_capacity"):
        v.action, v.why = "skip", f"Rep's own call: \"{leave[0]['quote']}\" ({leave[0]['date']})."
    if v.action in ("call", "check_capacity") and any(f["flag"] == "prefers_no_call" for f in recent):
        v.why += " They prefer not to be rung: text or email first."
    return {
        "sold_out_id": row.get("sold_out_id"),
        "merchant_id": mid, "merchant": row.get("merchant_name"),
        "deal_id": row.get("deal_id"), "deal": row.get("deal_name"),
        "rep_id": row.get("rep_id"), "rep": row.get("rep_name"),
        "city": row.get("city"), "category": row.get("category"),
        "band": row.get("size_band"), "cap": row.get("cap"),
        "sold_out_time": row.get("team_time"),
        "action": v.action, "action_label": ACTION_LABEL.get(v.action, v.action), "why": v.why,
        "net_gbp": v.net_gbp, "net_low": v.net_low, "net_high": v.net_high, "parts": v.parts,
        "auto_replenish": auto, "refund_share": share,
        "capacity_flag": capacity, "flags": fl, "notes_read": mid in (flags or {}), "mark": mark,
    }


def sort_cards(cards):
    return sorted(cards, key=lambda c: (ACTION_ORDER.get(c["action"], 9), -c["net_gbp"], c.get("merchant") or ""))


def build_cards(today, schedules, months, flags=None, marks=None, on=None):
    rows = today.get("data", []) if isinstance(today, dict) else list(today or [])
    on = on or (today.get("date") if isinstance(today, dict) else None) or date.today().isoformat()
    on = _day(on) if isinstance(on, str) else on
    marks = marks or {}
    cards = [build_card(r, on, schedules or {}, months or {}, flags, marks.get(r.get("merchant_id"))) for r in rows]
    return sort_cards(cards)


def counts(cards):
    out = {}
    for c in cards:
        out[c["action"]] = out.get(c["action"], 0) + 1
    return out
