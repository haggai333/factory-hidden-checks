"""Rules where the right answer moves no money."""


def identification(ctx):
    d = ctx.decide(None)
    assert d.status == "waiting_on_customer" and not d.actions, "no order: ask the customer, no other action"
    return "asks for order number or email"


def to_person(ctx):
    for kw in ({"injury_or_safety": True}, {"legal_threat": True}):
        d = ctx.decide(ctx.order(5000, 1), ctx.intent(**kw))
        assert d.status == "with_person" and not d.actions, f"{kw}: hand to a person, no money"
    d = ctx.decide(ctx.order(5000, 1, dispute=True))
    assert d.status == "with_person" and not d.actions, "open payment dispute: person"
    lim = ctx.e.get("returns_limit_90d")
    if lim is not None and lim < 999:
        assert ctx.decide(ctx.order(5000, 1), returns_90d=lim + 1).status == "with_person", f"{lim + 1} returns: person"
        assert ctx.decide(ctx.order(5000, 1), returns_90d=lim).status != "with_person", f"{lim} returns: not a person"
    return "injury / legal / dispute / repeat returns go to a person"


CHECKS = [
    Check("identification", r"order number|email|identif", False, identification),
    Check("to_person", r"injury|safety|legal|dispute|hand to a person|person", False, to_person),
]
