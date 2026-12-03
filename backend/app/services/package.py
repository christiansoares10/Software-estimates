"""Submission package: draft exports any time; final exports only after all
checks pass and an estimator signs off. Nothing is ever sent automatically."""
from __future__ import annotations

import re
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import select

from .. import calc, storage
from ..exports import builders as B
from ..models import (
    AddendumInstruction, Calibration, Crew, Document, DocumentPage, ExportFile, Issue, ProductionRate, Project,
    ScopeForm, SheetVersion, SourceRef, SubmissionPackage, SuggestedChange, TakeoffItem, User,
)
from . import estimate as est_svc
from . import proposal as prop_svc
from . import reconcile
from . import scope as scope_svc
from . import takeoff as tk
from .tenancy import audit


def _ref_label(db, ref_id):
    r = db.get(SourceRef, ref_id) if ref_id else None
    if not r:
        return ""
    d = db.get(Document, r.document_id)
    loc = r.locator
    if "page" in loc:
        return f"{d.filename} p.{loc['page'] + 1}"
    if "cell" in loc:
        return f"{d.filename} {loc['sheet']}!{loc['cell']}"
    if "paragraph" in loc:
        return f"{d.filename} para {loc['paragraph'] + 1}"
    return f"{d.filename} table {loc.get('table')} row {loc.get('row')}"


def scope_rows_data(db, project):
    out = []
    for f in scope_svc.current_forms(db, project.id):
        for r in scope_svc._rows(db, f.id):
            out.append({"form": f.source, "row_key": r.row_key, "original_text": r.original_text, "row_kind": r.row_kind,
                        "trade_relevant": r.trade_relevant, "categories": r.categories or [], "internal_status": r.internal_status,
                        "obligations": r.obligations or [], "linked_estimate_line_keys": r.linked_estimate_line_keys or [],
                        "proposed_answer": r.proposed_answer, "proposed_amount": r.proposed_amount, "proposed_note": r.proposed_note,
                        "answer_basis": r.answer_basis, "answer_status": r.answer_status, "stale": r.stale})
    return out


def _gc_form_writes(db, form: ScopeForm, final: bool):
    writes, skipped = [], []
    for r in scope_svc._rows(db, form.id):
        if r.answer_status != "approved":
            if r.trade_relevant and r.row_kind != "header":
                skipped.append(f"{r.row_key}: not approved")
            continue
        if r.response_type == "choice" and r.response_cell and r.proposed_answer:
            (writes if r.response_cell_confirmed else skipped).append({"cell": r.response_cell, "value": r.proposed_answer} if r.response_cell_confirmed else f"{r.row_key}: cell unconfirmed")
        if r.response_type == "text" and r.response_cell and (r.proposed_answer or r.proposed_note):
            (writes if r.response_cell_confirmed else skipped).append({"cell": r.response_cell, "value": r.proposed_answer or r.proposed_note} if r.response_cell_confirmed else f"{r.row_key}: cell unconfirmed")
        if r.response_type == "amount" and r.amount_cell and r.proposed_amount is not None:
            if r.response_cell_confirmed:
                writes.append({"cell": r.amount_cell, "value": float(r.proposed_amount)})
            else:
                skipped.append(f"{r.row_key}: cell unconfirmed")
        if r.notes_cell and r.proposed_note and r.response_cell_confirmed:
            writes.append({"cell": r.notes_cell, "value": r.proposed_note})
    return writes, skipped


def build(db, user, project: Project, final: bool, signoff_statement: str = "") -> SubmissionPackage:
    if user.role not in ("estimator", "admin"):
        raise HTTPException(403, "Only an estimator can export a package.")
    checks = reconcile.run(db, project)
    if final:
        failed = [c for c in checks if not c["ok"]]
        if failed:
            raise HTTPException(409, {"message": "Final package blocked", "failed_checks": failed})
        if not signoff_statement.strip():
            raise HTTPException(422, "Estimator sign-off statement is required for a final package.")
    est = est_svc.current(db, project.id)
    if est is None:
        raise HTTPException(409, "No estimate yet.")
    prop = prop_svc.current(db, project.id)
    form = scope_svc.current_bid_form(db, project.id)
    pkg = SubmissionPackage(company_id=project.company_id, project_id=project.id, status="final" if final else "draft",
                            estimate_id=est.id, proposal_id=prop.id if prop else "", form_id=form.id if form else None,
                            checks={"checks": checks})
    if final:
        pkg.signed_off_by, pkg.signed_off_at, pkg.signoff_statement = user.id, datetime.now(timezone.utc), signoff_statement
    db.add(pkg)
    db.flush()
    draft = not final
    prefix = "DRAFT_" if draft else ""
    slug = re.sub(r"[^A-Za-z0-9]+", "_", project.name)[:40]

    def save(kind, audience, name, data):
        key = storage.put(project.company_id, "exports", data, "." + name.rsplit(".", 1)[1])
        db.add(ExportFile(company_id=project.company_id, project_id=project.id, package_id=pkg.id, kind=kind, audience=audience,
                          filename=f"{prefix}{slug}_{name}", storage_key=key, is_draft=draft, sha256=storage.sha256(data)))

    # internal estimate
    crews = db.execute(select(Crew).where(Crew.company_id == project.company_id)).scalars().all()
    rates = db.execute(select(ProductionRate).where(ProductionRate.company_id == project.company_id)).scalars().all()
    est_data = {"project": project.name, "version": est.version_no, "status": est.status, "pricing_mode": est.pricing_mode,
                "overhead_pct": est.overhead_pct, "margin_pct": est.margin_pct, "parts": est.totals.get("parts", {}),
                "lines": [est_svc.line_dict(l) for l in est_svc.lines(db, est.id)],
                "crews": [{"name": c.name, "size": c.size, "base_wage": c.base_wage, "burden_pct": c.burden_pct,
                           "burdened": calc.burdened_rate(c.base_wage, c.burden_pct), "overtime_factor": c.overtime_factor} for c in crews],
                "rates": [{k: getattr(r, k) for k in ("assembly_code", "description", "rate", "unit", "basis", "crew_code", "waste_pct", "material_unit_cost")} for r in rates],
                "scope_rows": scope_rows_data(db, project)}
    save("internal_estimate", "internal", "INTERNAL_Estimate.xlsx", B.estimate_workbook(est_data, draft))

    # takeoff workbook + markup
    groups = tk.rollup(db, project)
    items = db.execute(select(TakeoffItem).where(TakeoffItem.project_id == project.id).order_by(TakeoffItem.created_at)).scalars().all()
    item_rows, shapes_by_doc = [], {}
    for i in items:
        page = db.get(DocumentPage, i.page_id) if i.page_id else None
        doc = db.get(Document, page.document_id) if page else None
        cal = db.get(Calibration, i.calibration_id) if i.calibration_id else None
        item_rows.append({"id": i.id, "current": i.is_current, "building": i.building, "elevation": i.elevation, "level": i.level,
                          "label": i.label, "category": i.category, "assembly_code": i.assembly_code, "material": i.material,
                          "measure_type": i.measure_type, "measured_quantity": i.measured_quantity, "override_quantity": i.override_quantity,
                          "override_reason": i.override_reason, "multiplier": i.multiplier, "multiplier_reason": i.multiplier_reason,
                          "effective_quantity": tk.effective_qty(i), "unit": i.unit, "deduct": i.deduct, "parent_id": i.parent_id,
                          "document": doc.filename if doc else "", "page": page.page_index + 1 if page else None,
                          "sheet": page.sheet_number if page else "", "sheet_revision": page.revision if page else "",
                          "calibration": f"{cal.method} {cal.name} fpp={cal.feet_per_point} confirmed={cal.confirmed}" if cal else "",
                          "dedupe_key": i.dedupe_key, "source": i.source, "revised_by_change": i.revised_by_change_id, "geometry": i.geometry})
        if i.is_current and page and i.geometry:
            shapes_by_doc.setdefault(doc.id, {}).setdefault(page.page_index, []).append(
                {"type": i.measure_type, "points": i.geometry, "label": f"{i.label} {tk.effective_qty(i):,.0f} {i.unit}",
                 "category": i.category, "deduct": i.deduct})
    save("takeoff_workbook", "internal", "Takeoff.xlsx", B.takeoff_workbook({"project": project.name, "rollup": [
        {k: (v if k != "items" else v) for k, v in g.items()} for g in groups.values()], "items": item_rows}, draft))
    for doc_id, pages in shapes_by_doc.items():
        d = db.get(Document, doc_id)
        save("markup", "internal", f"Markup_{re.sub(r'[^A-Za-z0-9]+', '_', d.filename.rsplit('.', 1)[0])}.pdf",
             B.markup_pdf(storage.get(d.storage_key), pages, draft, project.name))

    # client-facing proposal
    if prop:
        if final and prop.status != "approved":
            raise HTTPException(409, "Proposal not approved.")
        save("proposal_pdf", "client", "Proposal.pdf", B.proposal_pdf(prop.content, draft))
        save("proposal_docx", "client", "Proposal.docx", B.proposal_docx(prop.content, draft))

    # GC form
    if form:
        fdoc = db.get(Document, form.document_id)
        writes, skipped = _gc_form_writes(db, form, final)
        if form.format == "xlsx":
            save("gc_form", "client", f"GC_Form_{fdoc.filename}", B.fill_gc_xlsx(storage.get(fdoc.storage_key), writes, draft))
        elif form.format == "docx":
            save("gc_form", "client", f"GC_Form_{fdoc.filename}", B.fill_gc_docx(storage.get(fdoc.storage_key), writes, draft))
        elif form.format == "pdf_fillable":
            save("gc_form", "client", f"GC_Form_{fdoc.filename}", B.fill_gc_pdf(storage.get(fdoc.storage_key), writes, draft))
        else:
            rows = [{"row_key": r.row_key, "source": _ref_label(db, r.source_ref_id), "original_text": r.original_text,
                     "answer": r.proposed_answer if r.answer_status == "approved" else None,
                     "amount": r.proposed_amount if r.answer_status == "approved" else None, "note": r.proposed_note}
                    for r in scope_svc._rows(db, form.id) if r.row_kind != "header"]
            save("gc_response_schedule", "client", "GC_Response_Schedule.pdf",
                 B.response_schedule_pdf({"project": project.name, "form_filename": fdoc.filename, "rows": rows}, draft))
        pkg.checks = {"checks": checks, "gc_form_skipped": skipped}

    # internal issues / impact
    issues = db.execute(select(Issue).where(Issue.project_id == project.id).order_by(Issue.severity, Issue.created_at)).scalars().all()
    save("issues", "internal", "INTERNAL_Unresolved_RFI.xlsx", B.issues_workbook({"project": project.name, "issues": [
        {"category": i.category, "kind": i.kind, "severity": i.severity, "status": i.status, "title": i.title, "detail": i.detail,
         "suggestion": i.suggestion, "sources": [_ref_label(db, s) for s in i.source_ref_ids or []], "resolution": i.resolution}
        for i in issues if final is False or True]}, draft))
    changes = db.execute(select(SuggestedChange).where(SuggestedChange.project_id == project.id)).scalars().all()
    ch_rows = []
    for c in changes:
        ins = db.get(AddendumInstruction, c.instruction_id)
        rv = db.get(User, c.reviewer_id) if c.reviewer_id else None
        ch_rows.append({"addendum": ins.addendum_number, "item": ins.item_identifier, "title": c.title,
                        "original_condition": c.original_condition, "revised_condition": c.revised_condition,
                        "sources": [_ref_label(db, s) for s in c.source_ref_ids or []], "impact": c.impact, "status": c.status,
                        "reviewer": rv.name if rv else "", "decision_reason": c.decision_reason, "open_questions": c.open_questions})
    ch_rows.sort(key=lambda r: (r["addendum"], r["item"]))
    save("revision_impact", "internal", "INTERNAL_Revision_Impact.xlsx",
         B.revision_impact_workbook({"project": project.name, "changes": ch_rows}, draft))

    if final:
        est.status = "submitted"
        prop.status = "submitted"
        project.status = "ready_to_submit"
    db.flush()
    audit(db, project.company_id, "package", pkg.id, "final_signed_off" if final else "draft_exported", user_id=user.id,
          project_id=project.id, reason=signoff_statement)
    return pkg
