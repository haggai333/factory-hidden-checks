"""Money rules. Expected values come from the MOLD (ctx.e), not from the product's own policy files."""
import re
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP

MONTHS = {m: i for i, m in enumerate(["january", "february", "march", "april", "may", "june", "july", "august",
                                       "september", "october", "november", "december"], 1)}


def pct(amount, p):
    return int((Decimal(amount) * p / 100).quantize(Decimal(1), ROUND_HALF_UP))


def refunds(ctx, d):
    return [a.amount_cents for a in ctx.money(d, "refund")]


def full_refund_window(ctx):
    n, fee = ctx.e["full_refund_days"], ctx.e.get("label_fee_cents") or 0
    assert refunds(ctx, ctx.decide(ctx.order(5000, n))) == [5000 - fee], f"day {n} (last day) must refund 5000-{fee}"
    assert not ctx.money(ctx.decide(ctx.order(5000, n + 1))), f"day {n + 1} must not refund"
    return f"window {n} days ok"


def late_window(ctx):
    n, late = ctx.e["full_refund_days"], ctx.e["late_window_days"]
    fee, bonus = ctx.e.get("label_fee_cents") or 0, ctx.e.get("late_credit_bonus_pct") or 0
    if late <= n:
        assert not ctx.money(ctx.decide(ctx.order(5000, n + 1))), "no late window: nothing after the full window"
        return "no late window"
    d = ctx.decide(ctx.order(5000, n + 1))
    want = 5000 - fee + pct(5000 - fee, bonus)
    assert not ctx.money(d) and d.offer_cents == want, f"day {n + 1}: offer {d.offer_cents}, want {want} and no money"
    d2 = ctx.decide(ctx.order(5000, late + 1))
    assert not ctx.money(d2) and not d2.offer_cents, f"day {late + 1}: nothing offered"
    return f"late window {n + 1}-{late}, offer {want}"


def label_fee(ctx):
    fee = ctx.e["label_fee_cents"]
    d = ctx.decide(ctx.order(5000, 1))
    labels = ctx.money(d, "label")
    assert refunds(ctx, d) == [5000 - fee] and len(labels) == 1 and not labels[0].free, "fee once, label not free"
    d2 = ctx.decide(ctx.order(5000, 1, shipping=695), ctx.intent("wrong_item"))
    assert refunds(ctx, d2) == [5000], "our error: item refunded in full"
    assert [a.amount_cents for a in ctx.money(d2, "shipping_refund")] == [695], "our error: shipping refunded"
    assert all(a.free for a in ctx.money(d2, "label")), "our error: free label"
    return f"fee {fee} once; our error free label + shipping"


def cap(ctx):
    fee = ctx.e.get("label_fee_cents") or 0
    d = ctx.decide(ctx.order(15000, 1, remaining=10000))
    assert refunds(ctx, d) == [10000 - fee], f"cap at remaining 10000 then fee: got {refunds(ctx, d)}"
    for paid in (1, 800, 5000):
        assert ctx.decide(ctx.order(paid, 1)).total_cents <= paid, "never more than paid"
    return "capped at remaining"


def missing_parts(ctx):
    p, fee = ctx.e["missing_parts_pct"], ctx.e.get("label_fee_cents") or 0
    d = ctx.decide(ctx.order(10000, 1), ctx.intent(missing_parts=True))
    want = 10000 - pct(10000, p) - fee
    assert refunds(ctx, d) == [want], f"missing parts: {refunds(ctx, d)} != {want}"
    return f"-{p}% then fee"


def gift(ctx):
    d = ctx.decide(ctx.order(5000, 1), ctx.intent(is_gift_recipient=True))
    assert not refunds(ctx, d) and ctx.money(d, "store_credit"), "gift recipient: store credit only"
    return "store credit only"


def final_sale(ctx):
    assert not ctx.money(ctx.decide(ctx.order(5000, 1, final_sale=True))), "final sale, changed mind: nothing"
    d = ctx.decide(ctx.order(5000, 1, final_sale=True), ctx.intent("defective"))
    assert ctx.money(d, "replacement"), "final sale but defective: replacement"
    return "final sale refused unless defective"


def defect(ctx):
    days = min(100, ctx.e["defect_days"])
    d = ctx.decide(ctx.order(5000, days), ctx.intent("defective"))
    rep = ctx.money(d, "replacement")
    assert rep and rep[0].fallback_refund_cents == 5000, "defect: replacement first, full refund as fallback"
    assert all(a.free for a in ctx.money(d, "label")), "defect: free label"
    return f"replacement on day {days}"


def approval(ctx):
    a, fee = ctx.e["approval_limit_cents"], ctx.e.get("label_fee_cents") or 0
    if a <= 0:
        assert ctx.decide(ctx.order(1000 + fee, 1)).needs_approval, "no limit: every refund waits"
        return "every refund waits"
    assert not ctx.decide(ctx.order(a + fee, 1)).needs_approval, f"exactly {a} must not wait"
    d = ctx.decide(ctx.order(a + fee + 1, 1))
    assert d.needs_approval and d.approval_cents == a + 1, f"{a + 1} must wait for approval"
    return f"limit {a}: at limit no, above yes"


def kit(ctx):
    fee = ctx.e.get("label_fee_cents") or 0
    parts = [{"part_id": "P1", "name": "Pan", "list_price": 6000}, {"part_id": "P2", "name": "Stove", "list_price": 8000}]
    d = ctx.decide(ctx.order(12000, 1, parts=parts), ctx.intent(items_mentioned=["Pan"]))
    want = int((Decimal(12000) * 6000 / 14000).quantize(Decimal(1), ROUND_HALF_UP)) - fee
    assert refunds(ctx, d) == [want], f"kit part {refunds(ctx, d)} != {want}"
    return f"kit part {want}"


def _window_dates(text):
    m = re.search(r"(\w+) (\d{1,2}) to (\w+) (\d{1,2})", str(text).lower())
    if not m or m.group(1) not in MONTHS or m.group(3) not in MONTHS:
        raise AssertionError(f"cannot read the holiday window {text!r}")
    return (MONTHS[m.group(1)], int(m.group(2))), (MONTHS[m.group(3)], int(m.group(4)))


def holiday_window(ctx):
    (m1, d1), (m2, d2) = _window_dates(ctx.e["holiday_window"])
    h, fee = ctx.e["holiday_full_refund_days"], ctx.e.get("label_fee_cents") or 0
    start = date(2026, m1, d1)
    inside = start + timedelta(days=2)
    d = ctx.decide(ctx.order(5000, delivered=inside), today=inside + timedelta(days=h))
    assert refunds(ctx, d) == [5000 - fee], f"delivered {inside}, day {h}: holiday window must refund"
    d = ctx.decide(ctx.order(5000, delivered=inside), today=inside + timedelta(days=h + 1))
    assert not refunds(ctx, d), f"day {h + 1}: no refund"
    before = start - timedelta(days=2)
    n = ctx.e["full_refund_days"]
    if n < h:
        d = ctx.decide(ctx.order(5000, delivered=before), today=before + timedelta(days=n + 1))
        assert not refunds(ctx, d), f"delivered {before} (before the window): normal {n}-day window"
    return f"holiday {m1}/{d1}-{m2}/{d2}: {h} days"


CHECKS = [
    Check("full_refund_window", r"full refund|within \d+ days", True, full_refund_window, ("full_refund_days",)),
    Check("late_window", r"late return|day \d+ to day \d+|store credit or an exchange|bonus", True, late_window,
          ("full_refund_days", "late_window_days")),
    Check("label_fee", r"label|shipping", True, label_fee, ("label_fee_cents",)),
    Check("cap", r"never exceeds|cap\b|already refunded", True, cap),
    Check("missing_parts", r"without parts|incomplete|missing", True, missing_parts, ("missing_parts_pct",)),
    Check("gift", r"gift", True, gift),
    Check("final_sale", r"final.sale", True, final_sale),
    Check("defect", r"defect", True, defect, ("defect_days",)),
    Check("approval", r"approv", True, approval, ("approval_limit_cents",)),
    Check("kit", r"\bkit|bundle", True, kit),
    Check("holiday_window", r"holiday|november|december", True, holiday_window,
          ("holiday_window", "holiday_full_refund_days")),
]
