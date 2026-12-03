"""Internal estimate: versioned, line-keyed, computed by app.calc only."""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import func, select

from .. import calc
from ..models import Company, Crew, Estimate, EstimateLine, ProductionRate, Project
from . import takeoff as tk
from .tenancy import audit

LINE_FIELDS = ["line_key", "sort", "bid_part", "cost_type", "scope_category", "description", "assembly_code",
               "takeoff_item_ids", "quantity", "unit", "productivity", "productivity_basis", "crew_size", "labor_rate",
               "person_hours", "unit_cost", "purchase_quantity", "furnished_by", "cost", "assumptions",
               "manual_overrides", "status"]


def line_dict(l: EstimateLine) -> dict:
    d = {f: getattr(l, f) for f in LINE_FIELDS}
    d["id"] = l.id
    return d


def current(db, project_id) -> Estimate | None:
    return db.execute(select(Estimate).where(Estimate.project_id == project_id, Estimate.status != "superseded")
                      .order_by(Estimate.version_no.desc())).scalars().first()


def lines(db, estimate_id):
    return db.execute(select(EstimateLine).where(EstimateLine.estimate_id == estimate_id)
                      .order_by(EstimateLine.sort, EstimateLine.line_key)).scalars().all()


def create(db, user, project: Project, reason="Initial estimate") -> Estimate:
    co = db.get(Company, project.company_id)
    n = (db.execute(select(func.max(Estimate.version_no)).where(Estimate.project_id == project.id)).scalar() or 0) + 1
    est = Estimate(company_id=project.company_id, project_id=project.id, version_no=n, pricing_mode=project.pricing_mode,
                   overhead_pct=co.overhead_pct, margin_pct=co.target_margin_pct, reason=reason)
    db.add(est)
    db.flush()
    return est


def ensure_draft(db, user, project, reason: str) -> Estimate:
    """Approved and submitted versions are never edited. Copy-on-write."""
    est = current(db, project.id)
    if est is None:
        return create(db, user, project, reason)
    if est.status == "draft":
        return est
    new = Estimate(company_id=est.company_id, project_id=est.project_id, version_no=est.version_no + 1, parent_id=est.id,
                   pricing_mode=est.pricing_mode, overhead_pct=est.overhead_pct, margin_pct=est.margin_pct, reason=reason)
    db.add(new)
    db.flush()
    for l in lines(db, est.id):
        d = line_dict(l)
        d.pop("id")
        db.add(EstimateLine(company_id=est.company_id, estimate_id=new.id, **d))
    if est.status == "approved":
        est.status = "superseded"
    # a submitted estimate stays 'submitted' forever
    db.flush()
    audit(db, est.company_id, "estimate", new.id, "new_version", user_id=getattr(user, "id", None),
          project_id=project.id, before={"from_version": est.version_no}, reason=reason)
    return new


def _rate_lookup(db, company_id):
    rates = {r.assembly_code: r for r in db.execute(select(ProductionRate).where(ProductionRate.company_id == company_id)).scalars()}
    crews = {c.code: c for c in db.execute(select(Crew).where(Crew.company_id == company_id)).scalars()}
    return rates, crews


def labor_terms(rate: ProductionRate, crew: Crew) -> dict:
    return {"productivity": calc.dec(rate.rate), "productivity_basis": rate.basis, "crew_size": crew.size,
            "labor_rate": calc.burdened_rate(crew.base_wage, crew.burden_pct),
            "assumptions": {"rate_source": f"Company rate library: {rate.assembly_code} {rate.rate} {rate.unit}/{rate.basis.replace('_', '-')}",
                            "crew": f"{crew.name} ({crew.size} people), base ${crew.base_wage}/hr + {calc.dec(crew.burden_pct) * 100:.1f}% burden"}}


def sync_from_takeoff(db, user, project, est: Estimate, approve_keys: set[str] | None = None) -> dict:
    """Create/update takeoff-driven lines by key. Re-running never duplicates.
    Manual overrides on a line (productivity, rate) survive re-sync."""
    if est.status != "draft":
        raise HTTPException(409, "Only a draft estimate can be changed.")
    approve_keys = approve_keys or set()
    groups = tk.rollup(db, project)
    rates, crews = _rate_lookup(db, project.company_id)
    existing = {l.line_key: l for l in lines(db, est.id)}
    seen = set()
    report = {"created": [], "updated": [], "removed": [], "unpriced": []}
    for code, g in groups.items():
        rate = rates.get(code)
        if not rate:
            report["unpriced"].append(code)
            continue
        crew = crews[rate.crew_code]
        terms = labor_terms(rate, crew)
        for ct in ("labor", "material"):
            key = f"{ct}:{code}"
            seen.add(key)
            l = existing.get(key)
            new = l is None
            if new:
                l = EstimateLine(company_id=est.company_id, estimate_id=est.id, line_key=key, cost_type=ct,
                                 sort=(10 if g["category"] in ("siding", "base", "doors") else 20) + (0 if ct == "labor" else 1))
                db.add(l)
            before = (calc.dec(l.quantity), calc.dec(l.productivity) if l.productivity is not None else None) if not new else None
            l.scope_category = g["category"]
            l.assembly_code = code
            l.takeoff_item_ids = g["items"]
            l.unit = g["unit"]
            l.quantity = g["installed"]
            if ct == "labor":
                l.description = f"Install {rate.description}"
                ov = l.manual_overrides or {}
                l.productivity = calc.dec(ov["productivity"]) if "productivity" in ov else terms["productivity"]
                l.productivity_basis = ov.get("productivity_basis", terms["productivity_basis"])
                l.crew_size = terms["crew_size"]
                l.labor_rate = calc.dec(ov["labor_rate"]) if "labor_rate" in ov else terms["labor_rate"]
                l.assumptions = terms["assumptions"] | {"quantity_basis": f"Net installed {g['installed']} {g['unit']} from {len(g['items'])} takeoff items"}
            else:
                l.description = f"Material: {rate.description}"
                l.purchase_quantity = g["purchase"]
                l.unit_cost = calc.dec(rate.material_unit_cost)
                l.furnished_by = "sub" if est.pricing_mode == "labor_materials" else "gc"
                l.assumptions = {"waste": f"{calc.dec(g['waste_pct']) * 100:.1f}% waste; purchase {g['purchase']} {g['unit']} vs installed {g['installed']} {g['unit']}",
                                 "furnished": "Charged" if l.furnished_by == "sub" else "Labor-only bid: material shown for context, furnished by others, not charged"}
            if key in approve_keys:
                l.status = "approved"
            elif not new and before != (calc.dec(l.quantity), calc.dec(l.productivity) if l.productivity is not None else None) \
                    and l.status == "approved":
                l.status = "proposed"  # changed inputs need re-approval
            (report["created"] if new else report["updated"]).append(key)
    for key, l in existing.items():
        if (key.startswith("labor:") or key.startswith("material:")) and key not in seen and not (l.manual_overrides or {}).get("manual_line"):
            db.delete(l)
            report["removed"].append(key)
    db.flush()
    recalc(db, est)
    return report


def add_manual_line(db, user, est: Estimate, data: dict) -> EstimateLine:
    if est.status != "draft":
        raise HTTPException(409, "Only a draft estimate can be changed.")
    if data.get("cost_type") == "labor" and data.get("crew_code") and not data.get("labor_rate"):
        crew = db.execute(select(Crew).where(Crew.company_id == est.company_id, Crew.code == data["crew_code"])).scalar_one_or_none()
        if crew is None:
            raise HTTPException(422, f"Crew '{data['crew_code']}' does not exist")
        data = {**data, "labor_rate": calc.burdened_rate(crew.base_wage, crew.burden_pct), "crew_size": crew.size,
                "assumptions": {**(data.get("assumptions") or {}), "crew": f"{crew.name}: ${crew.base_wage}/hr + {calc.dec(crew.burden_pct) * 100:.1f}% burden"}}
    if data.get("cost_type") == "labor" and (data.get("unit") or "").upper() == "HR" and not data.get("productivity"):
        # time-based labor: the quantity IS the person-hours (1 HR per person-hour)
        data = {**data, "unit": "HR", "productivity": 1, "productivity_basis": "person_hour"}
    if data.get("cost_type") == "labor" and not data.get("labor_rate"):
        raise HTTPException(422, "Labor lines need a crew (or an hourly rate)")
    if data.get("cost_type") == "labor" and not data.get("productivity"):
        raise HTTPException(422, "Labor lines need a productivity (units per person-hour or per crew-hour), or use unit HR for hours")
    key = data.get("line_key") or f"{data['cost_type']}:{data.get('scope_category', 'other')}:{data['description'][:30].lower().replace(' ', '-')}"
    if db.execute(select(EstimateLine).where(EstimateLine.estimate_id == est.id, EstimateLine.line_key == key)).scalar_one_or_none():
        raise HTTPException(409, f"Line '{key}' already exists; edit it instead of adding it twice.")
    l = EstimateLine(company_id=est.company_id, estimate_id=est.id, line_key=key, sort=data.get("sort", 50),
                     bid_part=data.get("bid_part", "base"), cost_type=data["cost_type"],
                     scope_category=data.get("scope_category", ""), description=data["description"],
                     quantity=calc.dec(data.get("quantity", 0)), unit=data.get("unit", ""),
                     unit_cost=calc.dec(data["unit_cost"]) if data.get("unit_cost") is not None else None,
                     person_hours=calc.dec(data.get("person_hours", 0)),
                     productivity=calc.dec(data["productivity"]) if data.get("productivity") else None,
                     productivity_basis=data.get("productivity_basis"), crew_size=data.get("crew_size"),
                     labor_rate=calc.dec(data["labor_rate"]) if data.get("labor_rate") else None,
                     furnished_by=data.get("furnished_by", "sub"), assumptions=data.get("assumptions") or {},
                     manual_overrides={"manual_line": True}, status=data.get("status", "proposed"))
    db.add(l)
    db.flush()
    recalc(db, est)
    audit(db, est.company_id, "estimate_line", l.id, "created", user_id=getattr(user, "id", None),
          project_id=est.project_id, after={"key": key})
    return l


def update_line(db, user, line: EstimateLine, changes: dict, reason: str):
    est = db.get(Estimate, line.estimate_id)
    if est.status != "draft":
        raise HTTPException(409, "This estimate version is locked. Create a new draft version to change it.")
    before = calc.jsonable(line_dict(line))
    ov = dict(line.manual_overrides or {})
    for k in ("productivity", "labor_rate", "productivity_basis"):
        if k in changes:
            if not reason:
                raise HTTPException(422, "A reason is required to override a rate.")
            ov[k] = str(changes[k])
            setattr(line, k, calc.dec(changes[k]) if k != "productivity_basis" else changes[k])
    for k in ("quantity", "unit_cost", "person_hours"):
        if k in changes:
            setattr(line, k, calc.dec(changes[k]))
    for k in ("description", "bid_part", "scope_category", "furnished_by"):
        if k in changes:
            setattr(line, k, changes[k])
    if "status" in changes:
        if changes["status"] not in ("proposed", "approved"):
            raise HTTPException(422, "bad status")
        line.status = changes["status"]
    elif any(k in changes for k in ("productivity", "labor_rate", "quantity", "unit_cost")):
        line.status = "proposed"
    line.manual_overrides = ov
    recalc(db, est)
    audit(db, line.company_id, "estimate_line", line.id, "updated", user_id=user.id, project_id=est.project_id,
          before=before, after=calc.jsonable(line_dict(line)), reason=reason)


def recalc(db, est: Estimate) -> dict:
    ls = lines(db, est.id)
    result = calc.summarize([line_dict(l) for l in ls], est.pricing_mode, est.overhead_pct, est.margin_pct)
    for l, c in zip(ls, result["lines"]):
        l.person_hours, l.cost = c["person_hours"], c["cost"]
    unapproved = [l.line_key for l in ls if l.status != "approved"]
    est.totals = calc.jsonable({"parts": result["parts"], "unapproved_lines": unapproved})
    db.flush()
    return result


def simulate(db, est: Estimate, transform) -> tuple[dict, dict, list, list]:
    """Run ``transform(list_of_line_dicts)`` on a copy and return before/after
    totals and line lists, without touching the database."""
    base = [line_dict(l) for l in lines(db, est.id)]
    after = transform([dict(d) for d in base])
    b = calc.summarize(base, est.pricing_mode, est.overhead_pct, est.margin_pct, approved_only=False)
    a = calc.summarize(after, est.pricing_mode, est.overhead_pct, est.margin_pct, approved_only=False)
    return b, a, base, after


def approve(db, user, est: Estimate):
    if est.status != "draft":
        raise HTTPException(409, f"Estimate is {est.status}.")
    ls = lines(db, est.id)
    pending = [l.line_key for l in ls if l.status != "approved"]
    if pending:
        raise HTTPException(409, f"Approve or delete these lines first: {', '.join(pending)}")
    if not ls:
        raise HTTPException(409, "Estimate has no lines.")
    recalc(db, est)
    est.status, est.approved_by, est.approved_at, est.stale = "approved", user.id, datetime.now(timezone.utc), False
    audit(db, est.company_id, "estimate", est.id, "approved", user_id=user.id, project_id=est.project_id)


def base_price(est: Estimate) -> Decimal | None:
    p = (est.totals or {}).get("parts", {}).get("base")
    return calc.dec(p["price"]) if p else None
