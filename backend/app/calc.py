"""Deterministic estimating arithmetic. No AI, no floats: Decimal throughout.

Conventions
- Productivity ``basis`` is either ``person_hour`` (units per person-hour) or
  ``crew_hour`` (units per crew-hour; person-hours = crew-hours x crew size).
- Margin = profit / price.  Markup = profit / cost.  price = cost / (1 - margin).
- Purchase quantity = installed quantity x (1 + waste), rounded up to a whole unit.
"""
from __future__ import annotations

from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal

D = Decimal
CENT = D("0.01")
HOUR = D("0.01")


def dec(v) -> Decimal:
    if v is None:
        return D(0)
    return v if isinstance(v, Decimal) else D(str(v))


def money(v) -> Decimal:
    return dec(v).quantize(CENT, rounding=ROUND_HALF_UP)


def whole_dollars(v) -> Decimal:
    return dec(v).quantize(D(1), rounding=ROUND_HALF_UP)


def purchase_quantity(installed, waste_pct) -> Decimal:
    q = dec(installed) * (D(1) + dec(waste_pct))
    return q.quantize(D(1), rounding=ROUND_CEILING)


def burdened_rate(base_wage, burden_pct) -> Decimal:
    return money(dec(base_wage) * (D(1) + dec(burden_pct)))


def person_hours(quantity, productivity, basis="person_hour", crew_size=1) -> Decimal:
    q, p = dec(quantity), dec(productivity)
    if p <= 0:
        raise ValueError("productivity must be positive")
    if basis == "person_hour":
        ph = q / p
    elif basis == "crew_hour":
        ph = (q / p) * D(int(crew_size))
    else:
        raise ValueError(f"unknown productivity basis {basis!r}")
    return ph.quantize(HOUR, rounding=ROUND_HALF_UP)


def labor_cost(ph, rate) -> Decimal:
    return money(dec(ph) * dec(rate))


def price_from_margin(cost, margin_pct) -> Decimal:
    m = dec(margin_pct)
    if not (D(0) <= m < D(1)):
        raise ValueError("margin must be in [0, 1)")
    return dec(cost) / (D(1) - m)


def markup_from_margin(margin_pct) -> Decimal:
    m = dec(margin_pct)
    return m / (D(1) - m)


def compute_line(line: dict, pricing_mode: str) -> dict:
    """Pure function: returns a copy of an estimate line with person_hours and
    cost computed. Lines for owner/GC furnished material are carried at zero."""
    out = dict(line)
    ct = line["cost_type"]
    if ct == "labor":
        ph = person_hours(line["quantity"], line["productivity"], line.get("productivity_basis") or "person_hour",
                          line.get("crew_size") or 1)
        out["person_hours"] = ph
        out["cost"] = labor_cost(ph, line["labor_rate"])
    elif ct == "material":
        out["person_hours"] = D(0)
        charged = pricing_mode == "labor_materials" and line.get("furnished_by", "sub") == "sub"
        qty = line.get("purchase_quantity") if line.get("purchase_quantity") is not None else line["quantity"]
        out["cost"] = money(dec(qty) * dec(line.get("unit_cost"))) if charged else D("0.00")
    else:
        out["person_hours"] = dec(line.get("person_hours") or 0)
        out["cost"] = money(dec(line["quantity"]) * dec(line.get("unit_cost")))
    return out


def summarize(lines: list[dict], pricing_mode: str, overhead_pct, margin_pct, approved_only=True) -> dict:
    """Totals per bid part. Base bid, alternates, allowances and unit prices are
    kept separate. Only approved lines can carry money into a price."""
    computed = [compute_line(l, pricing_mode) for l in lines]
    parts: dict[str, dict] = {}
    for l in computed:
        if approved_only and l.get("status") != "approved":
            continue
        p = parts.setdefault(l.get("bid_part", "base"), {
            "labor": D(0), "material": D(0), "equipment": D(0), "supervision": D(0), "other": D(0),
            "person_hours": D(0), "by_category": {}})
        p[l["cost_type"] if l["cost_type"] in p else "other"] += l["cost"]
        p["person_hours"] += l["person_hours"]
        cat = l.get("scope_category") or "other"
        p["by_category"][cat] = p["by_category"].get(cat, D(0)) + l["cost"]
    out = {}
    for name, p in parts.items():
        direct = p["labor"] + p["material"] + p["equipment"] + p["supervision"] + p["other"]
        overhead = money(direct * dec(overhead_pct))
        cost = direct + overhead
        price = whole_dollars(price_from_margin(cost, margin_pct))
        profit = price - cost
        out[name] = {
            "labor": money(p["labor"]), "material": money(p["material"]), "equipment": money(p["equipment"]),
            "supervision": money(p["supervision"]), "other": money(p["other"]),
            "person_hours": p["person_hours"], "direct_cost": money(direct), "overhead": overhead,
            "total_cost": money(cost), "price": price, "profit": money(profit),
            "margin_pct": (profit / price).quantize(D("0.0001")) if price else D(0),
            "markup_pct": (profit / cost).quantize(D("0.0001")) if cost else D(0),
            "by_category": {k: money(v) for k, v in p["by_category"].items()},
        }
    return {"parts": out, "lines": computed}


def sell_allocation(cost, overhead_pct, margin_pct) -> Decimal:
    """Price attributable to a cost component (used for GC breakouts that are
    *included in* the base bid)."""
    return whole_dollars(price_from_margin(dec(cost) * (D(1) + dec(overhead_pct)), margin_pct))


def jsonable(obj):
    if isinstance(obj, Decimal):
        return str(obj)
    if isinstance(obj, dict):
        return {k: jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [jsonable(v) for v in obj]
    return obj
