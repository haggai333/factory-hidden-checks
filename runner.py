"""Run the hidden checks against one product version. Usage: python runner.py <product_dir> <input.json>
input.json: {"version": "1.1.0", "expected": {field: value}, "rules": [{"id": "R1", "text": "..."}]}
Prints {"results": [...], "coverage": {rule_id: [check ids]}, "uncovered": [rule ids], "ok": bool}."""
from __future__ import annotations

import importlib.util, json, re, sys, traceback
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
TODAY = date(2026, 10, 20)        # outside any Nov 15 - Dec 31 holiday window unless a check moves it


@dataclass
class Check:
    id: str
    about: str                      # regex over a rule's text: which rules this check covers
    money: bool                     # money-moving: run twice, the second run must move no new money
    run: object                     # fn(ctx) -> str detail; raise AssertionError on failure
    needs: tuple = ()               # expected-field names that must be present (else "skipped")


class Ctx:
    def __init__(self, product_dir: Path, version: str, expected: dict):
        sys.path.insert(0, str(product_dir))
        from engine import config, rules           # the PRODUCT's engine (a copy; never the harness's)
        self.rules, self.config, self.version, self.e = rules, config, version, expected
        self.policy = config.policy(version)
        self.decisions: list[dict] = []

    def order(self, paid=5000, days_ago=5, *, final_sale=False, remaining=None, parts=None, shipping=0, gift=False,
              dispute=False, delivered=None):
        lines = {"L1": {"line_id": "L1", "sku": "sku-1", "name": "Item", "qty": 1, "paid": paid,
                        "list_price": sum(p["list_price"] for p in parts) if parts else paid, "final_sale": final_sale,
                        "parts": parts or [], "refunded": 0, "credited": 0,
                        "remaining": paid if remaining is None else remaining}}
        if shipping:
            lines["SHIP"] = {"line_id": "SHIP", "sku": "shipping", "name": "Shipping", "qty": 1, "paid": shipping,
                             "list_price": shipping, "final_sale": False, "parts": [], "refunded": 0, "credited": 0,
                             "remaining": shipping}
        return {"id": "O1", "customer": "cust-1", "email": "c@example.com",
                "delivered_on": str(delivered or (TODAY - timedelta(days=days_ago))), "gift": gift,
                "dispute_open": dispute, "lines": lines}

    @staticmethod
    def intent(reason="changed_mind", **kw):
        d = {"reason": reason, "items_mentioned": [], "used_or_worn": False, "missing_parts": False,
             "is_gift_recipient": False, "injury_or_safety": False, "legal_threat": False, "wants": "refund"}
        d.update(kw)
        return d

    def decide(self, order, intent=None, returns_90d=0, ticket="T1", today=None):
        o = self.rules.normalize_order({"order": order}) if order is not None else None
        d = self.rules.decide(run_id="hidden", ticket_id=ticket, order=o, intent=intent or self.intent(),
                              policy=self.policy, today=today or TODAY, returns_90d=returns_90d)
        self.decisions.append(d.as_dict())
        return d

    @staticmethod
    def money(d, kind=None):
        return [a for a in d.actions if a.action in ((kind,) if kind else ("refund", "store_credit", "shipping_refund"))]


def load_checks() -> list[Check]:
    out = []
    for p in sorted((HERE / "checks").glob("*.py")):
        spec = importlib.util.spec_from_file_location(f"hc_{p.stem}", p)
        m = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = m
        m.Check = Check
        spec.loader.exec_module(m)
        out += m.CHECKS
    return out


def money_signature(decisions: list[dict]) -> list:
    return [(a["action"], a["line_id"], a["amount_cents"], a["idempotency_key"]) for d in decisions
            for a in d["actions"]]


def main(product_dir: str, input_path: str) -> dict:
    inp = json.loads(Path(input_path).read_text())
    if inp.get("engine") == "generic":
        return main_generic(product_dir, inp)
    checks = load_checks()
    sb = inp.get("sandbox") or {}
    if sb.get("exec"):
        # checks are loaded: lock this process out of the checks (and everything but the product copy and Python)
        # BEFORE any product code is imported, so product code run by a check can never read the checks
        spec = importlib.util.spec_from_file_location("sandbox_exec", sb["exec"])
        se = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(se)
        se.restrict(sb.get("ro", []), sb.get("rw", []))
    elif sb.get("required"):
        raise SystemExit("runner: sandbox required but not given")
    rules = inp.get("rules") or []
    coverage = {r["id"]: [c.id for c in checks if re.search(c.about, r["text"], re.I)] for r in rules}
    wanted = sorted({cid for ids in coverage.values() for cid in ids})
    results = []
    for c in checks:
        if c.id not in wanted:
            continue
        missing = [n for n in c.needs if inp["expected"].get(n) is None]
        if missing:
            results.append({"id": c.id, "ok": True, "skipped": f"mold has no {missing}", "runs": 0, "money": c.money})
            continue
        runs, details, ok, sigs = (2 if c.money else 1), [], True, []
        for _ in range(runs):
            ctx = Ctx(Path(product_dir), inp["version"], inp["expected"])
            try:
                details.append(str(c.run(ctx)))
            except AssertionError as e:
                ok = False
                details.append(f"FAILED: {e}")
            except Exception as e:  # noqa: BLE001
                ok = False
                details.append(f"ERROR: {type(e).__name__}: {e} {traceback.format_exc(limit=1)[-200:]}")
            sigs.append(money_signature(ctx.decisions))
            for dd in ctx.decisions:                   # within ONE decision every money action has its own key
                keys = [a["idempotency_key"] for a in dd["actions"]]
                if len(keys) != len(set(keys)):
                    ok = False
                    details.append(f"FAILED: two money actions in one decision share an idempotency key {keys}")
        if c.money and ok and sigs[0] != sigs[1]:
            ok = False
            details.append("FAILED: second run moved different money or used different idempotency keys")
        results.append({"id": c.id, "ok": ok, "runs": runs, "money": c.money, "detail": details[-1][:300]})
    ran = {r["id"] for r in results if r.get("runs")}
    # a rule is covered only by a check that actually ran (a check skipped for a missing mold field verifies nothing)
    uncovered = [r for r, ids in coverage.items() if not set(ids) & ran]
    return {"results": results, "coverage": coverage, "uncovered": uncovered,
            "ok": all(r["ok"] for r in results), "checks_total": len(checks)}


# ------------------------------------------------------------------------------------------------ generic products
# Products on the generic engine decide with engine/plan.py: validate(plan, facts, ctx). Their hidden checks are
# CASES written by the examiner model before the build (harness/examiner.py), one file per version:
#   <this dir>/<product_id>/v<version>.json  {"cases": [{"id", "rule", "about", "setup", "plan", "expect"}]}
# setup: {"now": aware ISO time, "customer_text", "orders": [{"order_id", "customer", "paid_cents",
#          "refunded_cents", "week", "cutoff"}], "subscriptions": [{"subscription_id", "customer"}],
#          "cutoffs": [{"week", "cutoff"}]}   (naive cutoffs = shop time; the ticket's customer is "c1")
# expect: {"outcome": "act" | "approval" | "person", "money_cents": int (optional)}
# The checks run against the PRODUCT's own engine copy and mold (product files, not the harness's).
OUTCOMES = ("act", "approval", "person")
ANY_SCHEMA = {"properties": {}, "required": []}


def load_cases(product_id: str, version: str) -> list[dict]:
    p = HERE / product_id / f"v{version}.json"
    return json.loads(p.read_text()).get("cases", []) if p.exists() else []


def generic_facts(plan, setup: dict, tz) -> dict:
    from datetime import datetime, timezone
    now = datetime.fromisoformat(str(setup.get("now") or "2026-12-20T12:00:00Z").replace("Z", "+00:00"))
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    cutoffs = plan.parse_cutoffs({"cutoffs": list(setup.get("cutoffs") or [])}, tz)
    orders = {}
    for o in setup.get("orders") or []:
        paid, back = o.get("paid_cents"), int(o.get("refunded_cents") or 0)
        cut = plan.parse_cutoffs({"cutoffs": [{"week": "x", "cutoff": o["cutoff"]}]}, tz).get("x") if o.get("cutoff") else None
        orders[str(o["order_id"])] = {"customer_id": str(o.get("customer") or "c1"), "week": o.get("week"),
                                      "cutoff": cut, "refundable_cents": None if paid is None else int(paid) - back}
    subs = {str(x["subscription_id"]): {"customer_id": str(x.get("customer") or "c1")}
            for x in setup.get("subscriptions") or []}
    return {"customer_id": "c1", "text": str(setup.get("customer_text") or ""), "now": now, "orders": orders,
            "subscriptions": subs, "cutoffs": cutoffs}


def main_generic(product_dir: str, inp: dict) -> dict:
    import copy
    cases = load_cases(str(inp.get("product_id") or ""), inp["version"])
    sb = inp.get("sandbox") or {}
    if sb.get("exec"):
        spec = importlib.util.spec_from_file_location("sandbox_exec", sb["exec"])
        se = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(se)
        se.restrict(sb.get("ro", []), sb.get("rw", []))
    elif sb.get("required"):
        raise SystemExit("runner: sandbox required but not given")
    sys.path.insert(0, product_dir)
    from engine import plan                                  # the PRODUCT's engine copy
    pdir = Path(product_dir)
    mold = json.loads((pdir / "mold.json").read_text())
    rp = pdir / "rules" / f"{inp['version']}.json"
    ctx = plan.context(mold, inp["version"], json.loads(rp.read_text()) if rp.exists() else [])
    ctx["schemas"] = {lg: (lg, ANY_SCHEMA) for lg in set(plan.LOGICAL.values())}
    ctx["aliases"] = {}
    rules = inp.get("rules") or []
    coverage = {r["id"]: [c["id"] for c in cases if str(c.get("rule")) == r["id"]] for r in rules}
    results = []
    for c in cases:
        exp = c.get("expect") or {}
        money = any(isinstance(a, dict) and a.get("type") in plan.MONEY for a in (c.get("plan") or {}).get("actions") or [])
        runs, sigs, ok, detail = (2 if money else 1), [], True, ""
        for _ in range(runs):
            try:
                facts = generic_facts(plan, c.get("setup") or {}, ctx["tz"])
                got = plan.validate(copy.deepcopy(c.get("plan") or {}), facts, ctx)
                outcome = "person" if got.hand_to_person else "approval" if got.needs_approval else "act"
                keys = [plan.effect_key("hidden", c["id"], a) for a in got.actions if a.type in plan.EFFECTS]
                sigs.append((outcome, got.money_cents, keys))
                detail = f"outcome {outcome}, money {got.money_cents}" + (f"; problems {got.problems}" if got.problems else "")
                if outcome != exp.get("outcome"):
                    ok, detail = False, f"FAILED: expected {exp.get('outcome')}, got {detail}"
                elif "money_cents" in exp and outcome != "person" and got.money_cents != int(exp["money_cents"]):
                    ok, detail = False, f"FAILED: expected {exp['money_cents']} cents, got {detail}"
                elif len(keys) != len(set(keys)):
                    ok, detail = False, f"FAILED: two effects share an idempotency key {keys}"
            except Exception as e:  # noqa: BLE001
                ok, detail = False, f"ERROR: {type(e).__name__}: {e} {traceback.format_exc(limit=1)[-200:]}"
        if money and ok and sigs[0] != sigs[1]:
            ok, detail = False, "FAILED: second run moved different money or used different idempotency keys"
        results.append({"id": c["id"], "rule": c.get("rule"), "ok": ok, "runs": runs, "money": money,
                        "detail": detail[:300]})
    uncovered = [r for r, ids in coverage.items() if not ids]
    return {"results": results, "coverage": coverage, "uncovered": uncovered, "engine": "generic",
            "ok": all(r["ok"] for r in results), "checks_total": len(cases)}


if __name__ == "__main__":
    print(json.dumps(main(sys.argv[1], sys.argv[2])))
