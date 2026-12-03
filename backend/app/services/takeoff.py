"""Traceable takeoff: calibration, measurement, rollup."""
from __future__ import annotations

import math
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import select

from .. import calc
from ..ingest.readers import feet_per_point_from_scale
from ..models import Calibration, DocumentPage, ProductionRate, SheetVersion, TakeoffItem
from .tenancy import audit

D = Decimal
UNITS = {"area": "SF", "linear": "LF", "count": "EA"}


# --------------------------------------------------------------------------- geometry
def polygon_area(pts) -> float:
    s = 0.0
    for (x1, y1), (x2, y2) in zip(pts, pts[1:] + pts[:1]):
        s += x1 * y2 - x2 * y1
    return abs(s) / 2.0


def polyline_length(pts) -> float:
    return sum(math.dist(a, b) for a, b in zip(pts, pts[1:]))


def measure(geometry, measure_type, fpp: Decimal) -> Decimal:
    if measure_type == "count":
        return D(len(geometry))
    if measure_type == "area":
        if len(geometry) < 3:
            raise HTTPException(422, "An area needs at least three points.")
        return (D(str(polygon_area(geometry))) * fpp * fpp).quantize(D("0.01"))
    if measure_type == "linear":
        if len(geometry) < 2:
            raise HTTPException(422, "A linear measurement needs at least two points.")
        return (D(str(polyline_length(geometry))) * fpp).quantize(D("0.01"))
    raise HTTPException(422, f"Unknown measure type {measure_type}")


# --------------------------------------------------------------------------- calibration
def calibrate_known_dimension(db, user, page: DocumentPage, p1, p2, real_length_ft, name="Sheet", viewport_bbox=None):
    dist = math.dist(p1, p2)
    if dist < 5:
        raise HTTPException(422, "Calibration points are too close together.")
    fpp = D(str(real_length_ft)) / D(str(dist))
    cal = Calibration(company_id=page.company_id, page_id=page.id, name=name, viewport_bbox=viewport_bbox,
                      method="known_dimension", p1=p1, p2=p2, real_length_ft=D(str(real_length_ft)),
                      feet_per_point=fpp, confidence="high", confirmed=True, confirmed_by=user.id)
    db.add(cal)
    db.flush()
    # compare against title block scale so a mis-click is caught
    tb = feet_per_point_from_scale(page.scale_text)
    warning = None
    if tb and abs(float(fpp) - tb) / tb > 0.03:
        warning = (f"Known-dimension calibration differs from the title-block scale ({page.scale_text}) by "
                   f"{abs(float(fpp) - tb) / tb:.0%}. Check for a different viewport scale or a mis-click.")
    audit(db, page.company_id, "calibration", cal.id, "created", user_id=user.id,
          after={"fpp": str(fpp), "method": "known_dimension"})
    return cal, warning


def suggest_from_title_block(db, page: DocumentPage):
    if page.scale_text and "NOT TO SCALE" in page.scale_text.upper():
        raise HTTPException(422, "Sheet is marked NOT TO SCALE. Calibrate from a known dimension or enter quantities manually.")
    fpp = feet_per_point_from_scale(page.scale_text)
    if not fpp:
        raise HTTPException(422, "No usable scale found in the title block. Calibrate from a known dimension.")
    cal = Calibration(company_id=page.company_id, page_id=page.id, name=f"Title block {page.scale_text}",
                      method="title_block", feet_per_point=D(str(fpp)), confidence="medium", confirmed=False)
    db.add(cal)
    db.flush()
    return cal


def pick_calibration(db, page: DocumentPage, geometry) -> Calibration:
    cals = db.execute(select(Calibration).where(Calibration.page_id == page.id)).scalars().all()
    cx = sum(p[0] for p in geometry) / len(geometry)
    cy = sum(p[1] for p in geometry) / len(geometry)

    def contains(c):
        if not c.viewport_bbox:
            return True
        x0, y0, x1, y1 = c.viewport_bbox
        return x0 <= cx <= x1 and y0 <= cy <= y1

    def area(c):
        if not c.viewport_bbox:
            return float("inf")
        x0, y0, x1, y1 = c.viewport_bbox
        return (x1 - x0) * (y1 - y0)

    applicable = sorted([c for c in cals if contains(c)], key=lambda c: (area(c), -c.created_at.timestamp()))
    if not applicable:
        raise HTTPException(422, "This sheet/viewport has no scale. Calibrate it from a known dimension first.")
    best = applicable[0]
    if not best.confirmed:
        raise HTTPException(422, f"The scale '{best.name}' is unconfirmed. Confirm it (or calibrate from a known dimension) before measuring.")
    return best


# --------------------------------------------------------------------------- items
def effective_qty(item: TakeoffItem) -> Decimal:
    base = item.override_quantity if item.override_quantity is not None else item.measured_quantity
    return calc.dec(base) * calc.dec(item.multiplier)


def create_item(db, user, project, data: dict, source="manual") -> TakeoffItem:
    mt = data["measure_type"]
    page = db.get(DocumentPage, data["page_id"]) if data.get("page_id") else None
    if page is not None and page.company_id != project.company_id:
        raise HTTPException(404, "page not found")
    mult = calc.dec(data.get("multiplier") or 1)
    if page is not None and page.is_typical_detail and not data.get("multiplier_reason"):
        raise HTTPException(422, "This is a typical detail. Enter how many times it repeats (multiplier) and why.")
    if mult != 1 and not data.get("multiplier_reason"):
        raise HTTPException(422, "A multiplier other than 1 needs a reason (e.g. '3 identical buildings').")
    dk = data.get("dedupe_key")
    if dk:
        dup = db.execute(select(TakeoffItem).where(TakeoffItem.project_id == project.id, TakeoffItem.is_current.is_(True),
                                                   TakeoffItem.dedupe_key == dk)).scalar_one_or_none()
        if dup:
            raise HTTPException(409, f"'{dk}' is already measured as '{dup.label}'. Measure each element once "
                                     "(e.g. a corner shown on two elevations).")
    item = TakeoffItem(company_id=project.company_id, project_id=project.id, trade_code=project.trade_code,
                       building=data.get("building", ""), elevation=data.get("elevation", ""), level=data.get("level", ""),
                       category=data["category"], assembly_code=data.get("assembly_code", ""),
                       material=data.get("material", ""), measure_type=mt, unit=UNITS[mt],
                       page_id=page.id if page else None, geometry=data.get("geometry") or [],
                       parent_id=data.get("parent_id"), deduct=bool(data.get("deduct")), multiplier=mult,
                       multiplier_reason=data.get("multiplier_reason", ""), waste_pct=data.get("waste_pct"),
                       dedupe_key=dk, source=source, scope_refs=data.get("scope_refs") or [],
                       label=data.get("label", ""))
    if item.geometry:
        if page is None:
            raise HTTPException(422, "Geometry requires a page.")
        cal = pick_calibration(db, page, item.geometry)
        item.calibration_id = cal.id
        item.measured_quantity = measure(item.geometry, mt, calc.dec(cal.feet_per_point))
    elif data.get("quantity") is not None:
        item.override_quantity = calc.dec(data["quantity"])
        item.override_reason = data.get("override_reason") or "Manual quantity entry (no geometry)"
    else:
        raise HTTPException(422, "Provide geometry on a calibrated sheet or a manual quantity.")
    if page is not None:
        sv = db.execute(select(SheetVersion).where(SheetVersion.page_id == page.id)).scalar_one_or_none()
        if sv is not None and sv.status == "superseded":
            raise HTTPException(409, "This sheet version has been superseded by an addendum. Measure the current version.")
    db.add(item)
    db.flush()
    audit(db, project.company_id, "takeoff_item", item.id, "created", user_id=getattr(user, "id", None),
          project_id=project.id, after={"qty": str(effective_qty(item)), "label": item.label})
    return item


def override_quantity(db, user, item: TakeoffItem, qty, reason: str):
    if not reason:
        raise HTTPException(422, "A reason is required to override a measured quantity.")
    before = {"override": str(item.override_quantity) if item.override_quantity is not None else None,
              "measured": str(item.measured_quantity)}
    item.override_quantity = calc.dec(qty) if qty is not None else None
    item.override_reason = reason
    audit(db, item.company_id, "takeoff_item", item.id, "quantity_override", user_id=user.id,
          project_id=item.project_id, before=before, after={"override": str(qty)}, reason=reason)


def current_items(db, project_id):
    return db.execute(select(TakeoffItem).where(TakeoffItem.project_id == project_id, TakeoffItem.is_current.is_(True))
                      .order_by(TakeoffItem.created_at)).scalars().all()


def rollup(db, project) -> dict:
    """Quantities by assembly. Installed and purchase quantities are separate."""
    items = current_items(db, project.id)
    rates = {r.assembly_code: r for r in db.execute(select(ProductionRate).where(ProductionRate.company_id == project.company_id)).scalars()}
    by_id = {i.id: i for i in items}
    groups: dict[str, dict] = {}
    for it in items:
        if it.deduct:
            parent = by_id.get(it.parent_id)
            key = parent.assembly_code if parent else it.assembly_code
        else:
            key = it.assembly_code
        if not key:
            continue
        g = groups.setdefault(key, {"assembly_code": key, "unit": None, "category": None, "material": "",
                                    "gross": D(0), "deducts": D(0), "items": [], "waste_pct": None})
        q = effective_qty(it)
        if it.deduct:
            g["deducts"] += q
        else:
            g["gross"] += q
            g["unit"], g["category"] = it.unit, it.category
            g["material"] = it.material or g["material"]
            if it.waste_pct is not None:
                g["waste_pct"] = calc.dec(it.waste_pct)
        g["items"].append(it.id)
    for key, g in groups.items():
        r = rates.get(key)
        waste = g["waste_pct"] if g["waste_pct"] is not None else (calc.dec(r.waste_pct) if r else D(0))
        g["waste_pct"] = waste
        g["net"] = g["gross"] - g["deducts"]
        g["installed"] = g["net"]
        g["purchase"] = calc.purchase_quantity(g["net"], waste)
        g["unit"] = g["unit"] or (r.unit if r else "")
        g["description"] = r.description if r else key
    return groups
