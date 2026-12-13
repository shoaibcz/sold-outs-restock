"""What a sold-out is worth chasing, in GBP. Plain arithmetic: no AI in here.

    net = call uplift (band, auto-replenish?)  - rep time  - refund risk

- call uplift: 30-day GP a connected call adds vs leaving it, from params.json (low/mid/high).
- rep time: minutes per task x rep cost per hour.
- refund risk: uplift x expected refund share for this merchant; higher if the notes flag
  that the merchant can't take more customers (capacity flag from the note reader).
"""
import json
from dataclasses import dataclass, field
from pathlib import Path

PARAMS = json.loads((Path(__file__).resolve().parent / "params.json").read_text())


SIZE_WORDS = {"A": "big", "B": "mid-sized", "C": "smaller", "D": "small"}


@dataclass
class Verdict:
    action: str            # "call", "skip", "check_capacity", "do_not_contact"
    why: str
    net_gbp: float         # mid estimate
    net_low: float
    net_high: float
    parts: dict = field(default_factory=dict)


def _band(b):
    b = (b or "").strip().upper()
    if b not in "ABCD" or not b:
        raise ValueError(f"unknown size band {b!r}")
    return b


def value(size_band, auto_replenish, do_not_contact=False, capacity_flag=False,
          merchant_refund_share=None, params=PARAMS):
    band = _band(size_band)
    if do_not_contact:
        return Verdict("do_not_contact", "Merchant is do-not-contact.", 0.0, 0.0, 0.0)

    key = "auto_replenish" if auto_replenish else "no_schedule"
    low, mid, high = params["call_uplift_gbp"][key][band]
    rep_cost = params["minutes_per_task"] / 60 * params["rep_cost_gbp_per_hour"]
    drag = params["refund_drag"]
    share = drag["baseline_share"] if merchant_refund_share is None else max(0.0, min(1.0, merchant_refund_share))
    if capacity_flag:
        share = min(1.0, share * drag["capacity_flag_multiplier"])

    def net(u):
        return round(u - rep_cost - max(u, 0) * share, 2)

    parts = {"uplift": mid, "rep_time": round(-rep_cost, 2), "refund_risk": round(-max(mid, 0) * share, 2)}
    v_mid, v_low, v_high = net(mid), net(low), net(high)

    if auto_replenish:
        return Verdict("skip", "It tops itself up automatically within days, call or no call. Leave it.",
                       v_mid, v_low, v_high, parts)
    if capacity_flag:
        return Verdict("check_capacity",
                       "Worth a call, but notes say they struggle with volume: agree a small raise, not a big one.",
                       v_mid, v_low, v_high, parts)
    size = SIZE_WORDS[band]
    if v_mid >= params["call_threshold_gbp"]:
        return Verdict("call", f"A call to a {size} merchant like this adds about £{mid:.0f}. Worth the 12 minutes.",
                       v_mid, v_low, v_high, parts)
    return Verdict("skip", f"For a {size} merchant a call adds about £{mid:.0f}, less than your time costs. Leave it.",
                   v_mid, v_low, v_high, parts)
