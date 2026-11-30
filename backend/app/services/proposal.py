"""GC-facing proposal built only from approved estimate lines and reviewed scope."""
from __future__ import annotations

from datetime import date

from fastapi import HTTPException
from sqlalchemy import func, select

from .. import calc
from ..models import Company, Issue, Project, Proposal, ScopeRow
from ..trades import get_trade
from . import addenda as add_svc
from . import estimate as est_svc
from . import scope as scope_svc
from .tenancy import audit

SECTION_TITLES = {"siding": "Siding", "trim": "Exterior Trim", "sealant": "Sealants", "wrb": "Weather-Resistive Barrier",
                  "flashing": "Flashing", "access": "Access Equipment", "cleanup": "Cleanup & Disposal", "other": "General"}


def current(db, project_id) -> Proposal | None:
    return db.execute(select(Proposal).where(Proposal.project_id == project_id, Proposal.status != "superseded")
                      .order_by(Proposal.version_no.desc())).scalars().first()


def build_content(db, project: Project) -> dict:
    est = est_svc.current(db, project.id)
    if est is None or est.status not in ("approved", "submitted"):
        raise HTTPException(409, "Approve the estimate before drafting the proposal. Every amount must come from approved lines.")
    co = db.get(Company, project.company_id)
    parts = est.totals["parts"]
    if "base" not in parts:
        raise HTTPException(409, "The estimate has no approved base-bid lines.")
    lines = [l for l in est_svc.lines(db, est.id) if l.status == "approved"]
    sections: dict[str, list[str]] = {}
    for l in lines:
        if l.bid_part != "base":
            continue
        if l.cost_type == "material" and l.furnished_by != "sub":
            continue
        qty = f" (approx. {calc.dec(l.quantity):,.0f} {l.unit})" if l.cost_type == "labor" and l.unit else ""
        text = l.description + qty
        if l.assumptions and l.assumptions.get("revision"):
            text += " - per " + l.assumptions["revision"].split(" accepted")[0]
        sections.setdefault(l.scope_category or "other", []).append(text)
    exclusions, clarifications = [], []
    if project.pricing_mode == "labor_only":
        mats = ", ".join(sorted(get_trade(project.trade_code).SECTION_TITLES.get(c, c).lower() for c in get_trade(project.trade_code).MATERIAL_CATS)[:6])
        exclusions.append(f"Furnishing of materials ({mats}, fasteners and accessories). "
                          "This proposal is for installation labor only; materials furnished by others.")
    rows = []
    for f in scope_svc.current_forms(db, project.id):
        rows += scope_svc._rows(db, f.id)
    for r in rows:
        if r.answer_status != "approved" or not r.trade_relevant:
            continue
        if r.internal_status in ("excluded", "by_others"):
            exclusions.append(f"{r.original_text} ({'by others' if r.internal_status == 'by_others' else 'excluded'}; GC item {r.row_key})")
        if r.proposed_note:
            clarifications.append(f"GC item {r.row_key}: {r.proposed_note}")
    open_rfis = db.execute(select(Issue).where(Issue.project_id == project.id, Issue.category == "rfi", Issue.status == "open")).scalars().all()
    for i in open_rfis:
        clarifications.append(f"Pending RFI: {i.title}")
    alternates = []
    for name, p in sorted(parts.items()):
        if name.startswith("alternate:"):
            desc = next((l.description for l in lines if l.bid_part == name), name)
            alternates.append({"name": f"Alternate No. {name.split(':')[1]}", "description": desc, "price": p["price"]})
    disclosures = []
    for r in rows:
        if r.row_kind == "breakout" and r.disclosure_approved and r.answer_status == "approved":
            disclosures.append({"row_key": r.row_key, "text": r.original_text, "amount": str(r.proposed_amount),
                                "included_in_base": r.included_in_base})
    acks = [a for a in add_svc.acknowledgment_list(db, project) if a["reviewed"]]
    tmpl = co.proposal_template or {}
    return {
        "company": co.name, "project": project.name, "location": project.location, "gc": project.gc_name,
        "bid_date": project.bid_due_at, "proposal_date": date.today().isoformat(),
        "trade": get_trade(project.trade_code).NAME, "pricing_mode": project.pricing_mode,
        "base_price": parts["base"]["price"], "estimate_version": est.version_no,
        "scope": [{"key": k, "title": get_trade(project.trade_code).SECTION_TITLES.get(k, k.replace("_", " ").title()), "items": v}
                  for k, v in sections.items()],
        "exclusions": exclusions, "clarifications": clarifications, "alternates": alternates,
        "breakouts": disclosures,
        "addenda": [{"number": a["addendum_number"], "date": a["date"], "filename": a["filename"]} for a in acks],
        "terms": tmpl.get("terms", ["Price valid for 30 days from the proposal date.",
                                    "Work performed during normal working hours unless noted."]),
        "signature": tmpl.get("signature", co.name),
        "is_sample": project.is_sample,
    }


def draft(db, user, project) -> Proposal:
    content = calc.jsonable(build_content(db, project))
    est = est_svc.current(db, project.id)
    cur = current(db, project.id)
    if cur and cur.status == "draft":
        cur.content, cur.estimate_id, cur.stale, cur.stale_reason = content, est.id, False, ""
        p = cur
    else:
        n = (db.execute(select(func.max(Proposal.version_no)).where(Proposal.project_id == project.id)).scalar() or 0) + 1
        if cur and cur.status == "approved":
            cur.status = "superseded"
        p = Proposal(company_id=project.company_id, project_id=project.id, estimate_id=est.id, version_no=n, content=content)
        db.add(p)
    db.flush()
    audit(db, project.company_id, "proposal", p.id, "drafted", user_id=getattr(user, "id", None), project_id=project.id)
    return p


def approve(db, user, p: Proposal):
    if p.status != "draft":
        raise HTTPException(409, f"Proposal is {p.status}.")
    if p.stale:
        raise HTTPException(409, f"Proposal is stale ({p.stale_reason}). Regenerate it first.")
    est = est_svc.current(db, p.project_id)
    if est.id != p.estimate_id:
        raise HTTPException(409, "Proposal was built from an older estimate version. Regenerate it.")
    p.status, p.approved_by = "approved", user.id
    audit(db, p.company_id, "proposal", p.id, "approved", user_id=user.id, project_id=p.project_id)
