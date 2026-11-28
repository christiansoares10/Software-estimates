"""Cross-document reconciliation: estimate vs proposal vs GC form vs scope."""
from __future__ import annotations

from sqlalchemy import select

from .. import calc
from ..models import Issue, ScopeForm
from . import addenda as add_svc
from . import estimate as est_svc
from . import proposal as prop_svc
from . import scope as scope_svc


def run(db, project) -> list[dict]:
    checks = []

    def add(key, ok, msg, related=None):
        checks.append({"key": key, "ok": bool(ok), "message": msg, "related": related or []})

    est = est_svc.current(db, project.id)
    add("estimate_approved", est is not None and est.status in ("approved", "submitted"),
        "Estimate approved" if est and est.status in ("approved", "submitted") else "Estimate not approved")
    base = est_svc.base_price(est) if est else None
    prop = prop_svc.current(db, project.id)
    add("proposal_current", prop is not None and not prop.stale and est is not None and prop.estimate_id == est.id,
        "Proposal built from current estimate" if prop and not prop.stale and est and prop.estimate_id == est.id
        else f"Proposal missing or stale{': ' + prop.stale_reason if prop and prop.stale_reason else ''}")
    add("proposal_approved", prop is not None and prop.status in ("approved", "submitted"),
        "Proposal approved" if prop and prop.status in ("approved", "submitted") else "Proposal not approved")
    if prop and base is not None:
        pb = calc.dec(prop.content.get("base_price"))
        add("proposal_total", pb == base, f"Proposal base ${pb:,.0f} vs estimate ${base:,.0f}")

    form = scope_svc.current_bid_form(db, project.id)
    pending_forms = db.execute(select(ScopeForm).where(ScopeForm.project_id == project.id, ScopeForm.status == "pending_replacement")).scalars().all()
    add("form_current", form is not None and not pending_forms,
        "Current GC bid form identified" if form and not pending_forms else
        ("A newer bid form was received but has not been applied through its addendum" if pending_forms else "No GC bid form uploaded"))
    rows = []
    for f in scope_svc.current_forms(db, project.id):
        rows += scope_svc._rows(db, f.id)
    if form:
        add("form_mapping", form.response_mapping_confirmed, "Response cell mapping confirmed" if form.response_mapping_confirmed
            else "Some response cells are unconfirmed; approve the cell mapping")
        frows = [r for r in rows if r.form_id == form.id]
        base_rows = [r for r in frows if r.row_kind == "amount"]
        for r in base_rows:
            ok = r.proposed_amount is not None and base is not None and calc.dec(r.proposed_amount) == base
            add(f"form_base:{r.row_key}", ok, f"GC form row {r.row_key} base ${r.proposed_amount if r.proposed_amount is not None else 'blank'} vs estimate ${base}", [r.id])
        brk = [r for r in frows if r.row_kind == "breakout" and r.proposed_amount is not None]
        if brk and base is not None:
            total = sum(calc.dec(r.proposed_amount) for r in brk)
            add("breakouts_within_base", all(r.included_in_base for r in brk) and total <= base,
                f"Breakouts ${total:,.0f} are included in (not added to) base ${base:,.0f}", [r.id for r in brk])
            add("breakout_disclosure", all(r.disclosure_approved for r in brk), "Breakout disclosures approved" if all(r.disclosure_approved for r in brk)
                else "Breakout disclosure not yet approved", [r.id for r in brk if not r.disclosure_approved])
    relevant = [r for r in rows if r.trade_relevant and r.row_kind != "header"]
    unanswered = [r for r in relevant if r.answer_status != "approved"]
    add("scope_rows_approved", not unanswered, f"{len(unanswered)} GC scope rows not approved" if unanswered else "All relevant GC rows approved",
        [r.id for r in unanswered])
    stale = [r for r in relevant if r.stale]
    add("scope_rows_fresh", not stale, f"{len(stale)} rows stale after revisions" if stale else "No stale rows", [r.id for r in stale])
    no_basis = [r for r in relevant if r.internal_status in ("included", "partial") and not r.linked_estimate_line_keys
                and r.row_kind not in ("header",) and not any(o.get("disposition") for o in r.obligations or [])
                and not set(r.categories or []) <= {"administrative"}]
    add("rows_have_cost_basis", not no_basis, f"{len(no_basis)} included rows with no cost basis" if no_basis else "Every included row has a cost basis",
        [r.id for r in no_basis])
    if est:
        cats_disp = set()
        for r in relevant:
            if r.internal_status in ("included", "partial", "alternate"):
                cats_disp |= set(r.categories or [])
        undisp = [l for l in est_svc.lines(db, est.id) if l.status == "approved" and calc.dec(l.cost) > 0
                  and l.scope_category not in cats_disp]
        add("costs_dispositioned", not undisp, f"{len(undisp)} cost lines not tied to any GC scope row: " + ", ".join(l.line_key for l in undisp)
            if undisp else "Every cost line maps to a GC scope row", [l.id for l in undisp])
    acks = add_svc.acknowledgment_list(db, project)
    unrev = [a for a in acks if not a["reviewed"]]
    add("addenda_reviewed", not unrev, "All addenda reviewed" if not unrev else
        "Addenda received but not fully reviewed: " + ", ".join(str(a["addendum_number"]) for a in unrev))
    decisions = db.execute(select(Issue).where(Issue.project_id == project.id, Issue.status == "open",
                                               Issue.category.in_(["decision", "rfi"]))).scalars().all()
    add("decisions_closed", not decisions, "No open estimator decisions or RFIs" if not decisions else
        f"{len(decisions)} open decisions/RFIs: " + "; ".join(i.title for i in decisions[:5]), [i.id for i in decisions])
    blocking = db.execute(select(Issue).where(Issue.project_id == project.id, Issue.status == "open", Issue.severity == "blocking")).scalars().all()
    add("no_blocking_issues", not blocking, "No blocking issues" if not blocking else "Blocking: " + "; ".join(i.title for i in blocking),
        [i.id for i in blocking])
    return checks
