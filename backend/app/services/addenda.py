"""Addendum review.

Each addendum item becomes an AddendumInstruction; each concrete effect becomes
a SuggestedChange (one row on the revision impact screen). Nothing is applied
until an estimator accepts it. Precedence is never inferred from upload order
or dates: a change is only auto-suggested when the item uses explicit
supersession language or is a clear administrative instruction; otherwise a
side-by-side estimator decision is opened.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import select

from .. import calc
from ..ingest import extract
from ..models import (
    AddendumInstruction, Document, DocumentFact, DocumentPage, EquipmentRate, Issue, ProductionRate, Project,
    Proposal, ScopeForm, ScopeRow, Sheet, SheetVersion, SourceRef, SuggestedChange, TakeoffItem,
)
from ..trades import get_trade
from . import estimate as est_svc
from . import scope as scope_svc
from .documents import ref_for_units, upsert_issue
from .tenancy import audit


# --------------------------------------------------------------------------- extraction
def extract_instructions(db, project: Project, doc: Document, units: list[dict]):
    trade = get_trade(project.trade_code)
    if doc.addendum_number is None:
        upsert_issue(db, project.id, project.company_id, f"addno:{doc.id}", kind="uncertain_extraction", severity="warning",
                     title=f"{doc.filename}: addendum number not found", detail="Set the addendum number on the Documents screen.",
                     related_type="document", related_id=doc.id)
    items = extract.extract_addendum_items(units)
    if not items:
        upsert_issue(db, project.id, project.company_id, f"noitems:{doc.id}", kind="uncertain_extraction", severity="warning",
                     title=f"{doc.filename}: no numbered items found",
                     detail="Review the addendum manually and add instructions by hand.", related_type="document", related_id=doc.id)
    for it in items:
        info = extract.classify_instruction(it["text"])
        ref = ref_for_units(db, doc, [units[i] for i in it["units"]], f"item:{it['item_identifier']}", it["text"])
        ins = db.execute(select(AddendumInstruction).where(AddendumInstruction.document_id == doc.id,
                                                           AddendumInstruction.item_identifier == it["item_identifier"])).scalar_one_or_none()
        if ins is None:
            ins = AddendumInstruction(company_id=project.company_id, project_id=project.id, document_id=doc.id,
                                      addendum_number=doc.addendum_number or 0, item_identifier=it["item_identifier"],
                                      text=it["text"], source_ref_id=ref.id)
            db.add(ins)
        ins.text, ins.source_ref_id, ins.addendum_number = it["text"], ref.id, doc.addendum_number or 0
        for k in ("action_types", "referenced_sheets", "referenced_specs", "referenced_attachments", "new_deadline",
                  "requires_acknowledgment", "explicit_supersession"):
            setattr(ins, k, info[k])
        cats = trade.categorize(it["text"])
        admin = set(info["action_types"]) & {"deadline_change", "replace_bid_form"}
        ins.trade_relevant = bool(cats) or bool(admin) or trade.is_relevant(it["text"])
        ins.affected_trade = project.trade_code if ins.trade_relevant else None
    db.flush()


# --------------------------------------------------------------------------- project refresh
def instructions(db, project_id):
    return db.execute(select(AddendumInstruction).where(AddendumInstruction.project_id == project_id)
                      .order_by(AddendumInstruction.addendum_number, AddendumInstruction.item_identifier)).scalars().all()


def refresh_project(db, project: Project):
    """Idempotent re-evaluation after any document arrives."""
    for ins in instructions(db, project.id):
        _check_attachments(db, project, ins)
        _build_changes(db, project, ins)
    scope_svc.draft_all(db, project)
    db.flush()


def _precedence_basis(db, project, ins) -> str:
    rules = db.execute(select(DocumentFact).where(DocumentFact.project_id == project.id, DocumentFact.kind == "precedence_rule")).scalars().all()
    rule = rules[0].value["text"] if rules else "No precedence rule found in the bid instructions."
    if ins.explicit_supersession:
        return f"Explicit supersession language in Addendum {ins.addendum_number} item {ins.item_identifier}. Bid instructions: {rule}"
    return f"No explicit supersession language. Bid instructions: {rule}"


def _find_attachment(db, project, ins, att) -> object | None:
    if att["type"] == "sheet":
        sh = db.execute(select(Sheet).where(Sheet.project_id == project.id, Sheet.sheet_number == att["ref"])).scalar_one_or_none()
        if not sh:
            return None
        versions = db.execute(select(SheetVersion).where(SheetVersion.sheet_id == sh.id).order_by(SheetVersion.created_at)).scalars().all()
        if ins.referenced_sheets and len(versions) >= 2:
            return versions[-1]
        # sheet that only exists inside the addendum itself
        for v in versions:
            page = db.get(DocumentPage, v.page_id)
            if page.document_id == ins.document_id:
                return v
        return None
    if att["type"] == "spec_section":
        return db.execute(select(DocumentFact).where(DocumentFact.project_id == project.id, DocumentFact.kind == "spec_section",
                                                     DocumentFact.key == att["ref"])).scalars().first()
    if att["type"] == "bid_form":
        forms = db.execute(select(ScopeForm).where(ScopeForm.project_id == project.id, ScopeForm.source == "form")).scalars().all()
        for f in forms:
            if f.replaced_by_instruction_id == ins.id:
                return f
        for f in forms:
            if f.status == "pending_replacement":
                d = db.get(Document, f.document_id)
                pages = db.execute(select(DocumentPage).where(DocumentPage.document_id == d.id)).scalars().all()
                txt = (d.filename + " " + " ".join(p.text for p in pages)).lower()
                if re.search(rf"addendum\s*(?:no\.?\s*)?#?\s*{ins.addendum_number}\b", txt) or f"addendum_{ins.addendum_number}" in txt \
                        or f"addendum{ins.addendum_number}" in txt.replace(" ", ""):
                    return f
        return None
    return None


def _check_attachments(db, project, ins: AddendumInstruction):
    trade = get_trade(project.trade_code)
    for att in ins.referenced_attachments or []:
        found = _find_attachment(db, project, ins, att)
        key = f"missing_att:{ins.id}:{att['type']}:{att['ref']}"
        iss = db.execute(select(Issue).where(Issue.project_id == project.id, Issue.dedupe_key == key)).scalar_one_or_none()
        if found is None:
            cats = trade.categorize(ins.text) or trade.DEFAULT_SCOPE_SECTIONS[:2]
            label = {"sheet": f"sheet {att['ref']}", "spec_section": f"Section {att['ref']}", "bid_form": "revised bid form"}[att["type"]]
            upsert_issue(db, project.id, project.company_id, key, kind="missing_attachment", severity="blocking",
                         title=f"Addendum {ins.addendum_number} item {ins.item_identifier} references attached {label}, which was not received",
                         detail=(f"\"{ins.text}\"\nThe attachment is not in the uploaded documents. Affected scope "
                                 f"({', '.join(cats)}) cannot receive final approval until the attachment is uploaded or the "
                                 "estimator documents an authorized resolution (e.g. written GC confirmation)."),
                         source_ref_ids=[ins.source_ref_id], affected_scope_keywords=cats,
                         related_type="instruction", related_id=ins.id,
                         suggestion=f"Request {label} from the GC (RFI) or upload it.")
        elif iss and iss.status == "open":
            iss.status, iss.resolution_type = "resolved", "attachment_received"
            iss.resolution = f"Attachment received and matched ({type(found).__name__} {getattr(found, 'id', '')[:8]})."
            iss.resolved_at = datetime.now(timezone.utc)
    db.flush()


def _upsert_change(db, project, ins, key, **fields) -> SuggestedChange:
    fields.setdefault("open_questions", [])
    fields.setdefault("status", "pending")
    ch = db.execute(select(SuggestedChange).where(SuggestedChange.instruction_id == ins.id, SuggestedChange.change_key == key)).scalar_one_or_none()
    if ch is None:
        ch = SuggestedChange(company_id=project.company_id, project_id=project.id, instruction_id=ins.id, change_key=key, **fields)
        db.add(ch)
    elif ch.status in ("pending", "blocked"):
        for k, v in fields.items():
            setattr(ch, k, v)
    db.flush()
    return ch


def _spec_title(db, project, section):
    f = db.execute(select(DocumentFact).where(DocumentFact.project_id == project.id, DocumentFact.kind == "spec_section",
                                              DocumentFact.key == section)).scalars().first()
    return (f.value.get("title") if f else "") or "", f


def _build_changes(db, project: Project, ins: AddendumInstruction):
    if not ins.trade_relevant:
        _upsert_change(db, project, ins, "not_relevant", change_type="clarification",
                       title=f"Not related to {get_trade(project.trade_code).NAME} (suggested)",
                       revised_condition=ins.text, source_ref_ids=[ins.source_ref_id],
                       impact={"summary": "No impact on this trade expected. Confirm and dismiss."})
        return
    acts = set(ins.action_types)
    open_att = db.execute(select(Issue).where(Issue.project_id == project.id, Issue.status == "open",
                                              Issue.kind == "missing_attachment", Issue.related_id == ins.id)).scalars().all()
    basis = _precedence_basis(db, project, ins)
    ins.precedence_basis = basis

    if "deadline_change" in acts and ins.new_deadline:
        _upsert_change(db, project, ins, "deadline", change_type="set_deadline",
                       title="Bid deadline changed", original_condition=project.bid_due_at or "(none recorded)",
                       revised_condition=ins.new_deadline, params={"new_deadline": ins.new_deadline},
                       source_ref_ids=[ins.source_ref_id],
                       impact={"summary": "Administrative update only; no quantity or cost change.",
                               "proposal_sections": ["header"], "administrative": True})

    if "spec_change" in acts and len(ins.referenced_specs) >= 1:
        m_old = re.search(r"delete[sd]?[^.]*?Section\s+(\d{2}\s\d{2}\s\d{2})", ins.text, re.I)
        m_new = re.search(r"(?:substitute[sd]?|replace[sd]?\s+(?:it\s+)?with|in lieu|add(?:ed)?)[^.]*?Section\s+(\d{2}\s\d{2}\s\d{2})", ins.text, re.I)
        old_sec = m_old.group(1) if m_old else None
        new_sec = m_new.group(1) if m_new else None
        if old_sec and new_sec and ins.explicit_supersession:
            _material_change(db, project, ins, old_sec, new_sec, basis, open_att)
        else:
            _ambiguous(db, project, ins, basis)

    if ("replace_sheet" in acts or "revise_detail" in acts) and ins.referenced_sheets:
        for sn in ins.referenced_sheets:
            _sheet_change(db, project, ins, sn, open_att)

    if "replace_bid_form" in acts:
        _form_change(db, project, ins, open_att)

    if "add_requirement" in acts:
        _requirement_change(db, project, ins)

    if "add_alternate" in acts:
        _upsert_change(db, project, ins, "alternate", change_type="add_alternate", title="Alternate introduced",
                       revised_condition=ins.text, source_ref_ids=[ins.source_ref_id],
                       impact={"summary": "Price as a separate bid part; never added to the base bid."},
                       open_questions=["Price the alternate as bid part 'alternate:N' or decline to price it."])

    if acts == {"clarification"}:
        if (ins.referenced_specs or ins.referenced_sheets) and not ins.explicit_supersession:
            _ambiguous(db, project, ins, basis)
        else:
            _upsert_change(db, project, ins, "clarification", change_type="clarification", title="Written clarification",
                           revised_condition=ins.text, source_ref_ids=[ins.source_ref_id],
                           impact={"summary": "Review for scope impact; no automatic quantity or cost change."})


def _material_change(db, project, ins, old_sec, new_sec, basis, open_att):
    old_title, old_fact = _spec_title(db, project, old_sec)
    new_title, new_fact = _spec_title(db, project, new_sec)
    if not new_title:
        m = re.search(rf"{new_sec}\s*[-–—]?\s*([A-Za-z ]+?)(?:\s*\(|\.|,|$)", ins.text)
        new_title = m.group(1).strip() if m else ""
    if not old_title:
        m = re.search(rf"{old_sec}\s*[-–—]?\s*([A-Za-z ]+?)(?:\s+in\s|\s*\(|\.|,|$)", ins.text)
        old_title = m.group(1).strip() if m else ""
    trade = get_trade(project.trade_code)
    rates = db.execute(select(ProductionRate).where(ProductionRate.company_id == project.company_id)).scalars().all()
    from_asm = trade.assembly_for_material(old_title, rates)
    to_asm = trade.assembly_for_material(new_title, rates)
    affected = db.execute(select(TakeoffItem).where(TakeoffItem.project_id == project.id, TakeoffItem.is_current.is_(True),
                                                    TakeoffItem.assembly_code == from_asm)).scalars().all() if from_asm else []
    questions = []
    if not to_asm:
        questions.append(f"No production rate in the company library matches '{new_title}'. Add one before accepting.")
    if not from_asm:
        questions.append(f"No assembly in the takeoff matches '{old_title}'.")
    refs = [ins.source_ref_id] + [f.source_ref_id for f in (old_fact, new_fact) if f]
    params = {"from_assembly": from_asm, "to_assembly": to_asm, "old_section": old_sec, "new_section": new_sec,
              "new_material": f"{extract.material_from_spec_title(new_title)} (Section {new_sec}, Addendum {ins.addendum_number})"}
    impact = compute_material_impact(db, project, params, affected) if to_asm and from_asm else {}
    cats = sorted({t.category for t in affected}) or trade.categorize(new_title + " " + old_title)
    impact |= {"proposal_sections": cats, "gc_rows": _gc_rows_for(db, project, set(cats))}
    _upsert_change(db, project, ins, f"material:{old_sec}->{new_sec}", change_type="change_material",
                   title=f"Material change: {old_title or old_sec} -> {new_title or new_sec}",
                   original_condition=f"Section {old_sec} {old_title}", revised_condition=f"Section {new_sec} {new_title}",
                   params=params, source_ref_ids=[r for r in refs if r], impact=impact, open_questions=questions,
                   status="blocked" if questions else "pending")


def compute_material_impact(db, project, params, affected_items) -> dict:
    rates = {r.assembly_code: r for r in db.execute(select(ProductionRate).where(ProductionRate.company_id == project.company_id)).scalars()}
    new_rate = rates[params["to_assembly"]]
    from_key, to_key = f"labor:{params['from_assembly']}", f"labor:{params['to_assembly']}"
    est = est_svc.current(db, project.id)
    out = {"takeoff": [{"item_id": t.id, "label": t.label, "unit": t.unit,
                        "quantity_before": str(t.override_quantity if t.override_quantity is not None else t.measured_quantity),
                        "quantity_after": str(t.override_quantity if t.override_quantity is not None else t.measured_quantity),
                        "material_before": t.material, "material_after": params["new_material"]} for t in affected_items]}
    if est is None:
        out["summary"] = "No estimate yet; takeoff assemblies will change. Quantities unchanged."
        return out

    def transform(lines):
        for l in lines:
            if l["line_key"] == from_key:
                l["line_key"], l["assembly_code"] = to_key, params["to_assembly"]
                l["productivity"], l["productivity_basis"] = calc.dec(new_rate.rate), new_rate.basis
                l["description"] = f"Install {new_rate.description}"
            if l["line_key"] == f"material:{params['from_assembly']}":
                l["unit_cost"] = calc.dec(new_rate.material_unit_cost)
        return lines

    b, a, base, after = est_svc.simulate(db, est, transform)
    bl = next((l for l in b["lines"] if l["line_key"] == from_key), None)
    al = next((l for l in a["lines"] if l["line_key"] == to_key), None)
    if bl and al:
        out["labor"] = {
            "quantity": str(bl["quantity"]), "unit": bl["unit"],
            "productivity_before": f"{bl['productivity']} {bl['unit']}/{(bl['productivity_basis'] or 'person_hour').replace('_', '-')}",
            "productivity_after": f"{al['productivity']} {al['unit']}/{(al['productivity_basis'] or 'person_hour').replace('_', '-')}",
            "person_hours_before": str(bl["person_hours"]), "person_hours_after": str(al["person_hours"]),
            "labor_cost_before": str(bl["cost"]), "labor_cost_after": str(al["cost"]),
            "labor_cost_delta": str(calc.money(al["cost"] - bl["cost"])),
        }
    pb, pa = b["parts"].get("base"), a["parts"].get("base")
    if pb and pa:
        out["price"] = {"before": str(pb["price"]), "after": str(pa["price"]), "delta": str(pa["price"] - pb["price"]),
                        "material_before": str(pb["material"]), "material_after": str(pa["material"])}
    out["summary"] = ("Installed quantity unchanged; productivity, labor hours and price change." if bl and al
                      else "Assembly change; review estimate.")
    return out


def _gc_rows_for(db, project, cats: set[str]) -> list[dict]:
    out = []
    for f in scope_svc.current_forms(db, project.id):
        for r in scope_svc._rows(db, f.id):
            if r.trade_relevant and (set(r.categories or []) & cats or r.row_kind in ("amount",)):
                out.append({"row_id": r.id, "row_key": r.row_key, "form": f.source, "text": r.original_text[:140]})
    return out


def _ambiguous(db, project, ins, basis):
    refs = [ins.source_ref_id]
    excerpts = [{"label": f"Addendum {ins.addendum_number} item {ins.item_identifier}", "ref": ins.source_ref_id, "text": ins.text}]
    for sec in ins.referenced_specs:
        _, fact = _spec_title(db, project, sec)
        if fact and fact.source_ref_id:
            refs.append(fact.source_ref_id)
            sref = db.get(SourceRef, fact.source_ref_id)
            excerpts.append({"label": f"Section {sec}", "ref": fact.source_ref_id, "text": _section_excerpt(db, sref, ins.text)})
    for sn in ins.referenced_sheets:
        sh = db.execute(select(Sheet).where(Sheet.project_id == project.id, Sheet.sheet_number == sn)).scalar_one_or_none()
        if sh:
            v = db.execute(select(SheetVersion).where(SheetVersion.sheet_id == sh.id, SheetVersion.status == "current")).scalars().first()
            if v:
                excerpts.append({"label": f"Sheet {sn} (current)", "page_id": v.page_id, "text": sh.title})
    upsert_issue(db, project.id, project.company_id, f"ambiguous:{ins.id}", kind="precedence_ambiguous", category="decision",
                 severity="warning", title=f"Addendum {ins.addendum_number} item {ins.item_identifier}: unclear whether it supersedes the original",
                 detail=basis + "\n" + "\n---\n".join(f"[{e['label']}] {e['text']}" for e in excerpts),
                 source_ref_ids=refs, affected_scope_keywords=get_trade(project.trade_code).categorize(ins.text),
                 related_type="instruction", related_id=ins.id,
                 suggestion="Decide which governs and record why, or send an RFI to the GC.")
    _upsert_change(db, project, ins, "ambiguous", change_type="clarification",
                   title="Clarification without explicit supersession - estimator decision",
                   revised_condition=ins.text, source_ref_ids=refs, params={"excerpts": excerpts},
                   impact={"summary": "No automatic change. Compare excerpts side by side and decide or issue an RFI."},
                   open_questions=["Does this item supersede the referenced document, or is an RFI needed?"])


def _section_excerpt(db, sref: SourceRef, near_text: str) -> str:
    """Pull lines of the referenced spec section that share words with the instruction."""
    pages = db.execute(select(DocumentPage).where(DocumentPage.document_id == sref.document_id)).scalars().all()
    words = {w for w in re.findall(r"[a-z]{4,}", near_text.lower())} - {"section", "shall", "addendum", "item", "with", "clarification", "this"}
    best = []
    for p in pages:
        for line in (p.text or "").splitlines():
            if re.match(r"^\s*ITEM\s", line, re.I) or re.match(r"^\s*\d+-\d+\s*[:.]", line):
                continue  # addendum item text is the other side of the comparison
            score = len(words & set(re.findall(r"[a-z]{4,}", line.lower())))
            if score >= 2:
                best.append((score, line.strip()))
    best.sort(key=lambda x: -x[0])
    return " / ".join(l for _, l in best[:3]) or sref.excerpt


def _sheet_change(db, project, ins, sheet_number, open_att):
    sh = db.execute(select(Sheet).where(Sheet.project_id == project.id, Sheet.sheet_number == sheet_number)).scalar_one_or_none()
    versions = db.execute(select(SheetVersion).where(SheetVersion.sheet_id == sh.id).order_by(SheetVersion.created_at)).scalars().all() if sh else []
    missing = [i for i in open_att if sheet_number in i.title]
    current = next((v for v in versions if v.status == "current"), None)
    candidate = next((v for v in reversed(versions) if v.status == "pending_review" or v.introduced_by_instruction_id == ins.id), None)
    takeoff_on_old = []
    if current:
        takeoff_on_old = [t.id for t in db.execute(select(TakeoffItem).where(TakeoffItem.page_id == current.page_id,
                                                                              TakeoffItem.is_current.is_(True))).scalars()]
    if missing or not candidate:
        _upsert_change(db, project, ins, f"sheet:{sheet_number}", change_type="replace_sheet",
                       title=f"Revised sheet {sheet_number} - attachment not received",
                       original_condition=f"{sheet_number} rev {current.revision if current else '?'}",
                       revised_condition="(missing)", params={"sheet_number": sheet_number}, source_ref_ids=[ins.source_ref_id],
                       impact={"summary": "Blocked: the revised sheet was referenced but not received.",
                               "takeoff_on_superseded_sheet": takeoff_on_old,
                               "gc_rows": _gc_rows_for(db, project, set(get_trade(project.trade_code).categorize(ins.text)))},
                       open_questions=[f"Obtain revised {sheet_number} from the GC, or record an authorized resolution."],
                       status="blocked")
        return
    _upsert_change(db, project, ins, f"sheet:{sheet_number}", change_type="replace_sheet",
                   title=f"Replace sheet {sheet_number}",
                   original_condition=f"{sheet_number} rev {current.revision if current else '?'} ({current.issue_date if current else ''})",
                   revised_condition=f"{sheet_number} rev {candidate.revision} ({candidate.issue_date})",
                   params={"sheet_number": sheet_number, "new_version_id": candidate.id, "old_version_id": current.id if current else None,
                           "new_page_id": candidate.page_id, "old_page_id": current.page_id if current else None},
                   source_ref_ids=[ins.source_ref_id],
                   impact={"summary": ("Prior version is preserved. Takeoff measured on the old sheet must be re-verified."
                                       if takeoff_on_old else "Prior version is preserved. No takeoff was measured on the old sheet."),
                           "takeoff_on_superseded_sheet": takeoff_on_old,
                           "gc_rows": _gc_rows_for(db, project, set(get_trade(project.trade_code).categorize(ins.text)))},
                   status="pending")


def _form_change(db, project, ins, open_att):
    cur = scope_svc.current_bid_form(db, project.id)
    att = next((a for a in ins.referenced_attachments if a["type"] == "bid_form"), {"type": "bid_form", "ref": "bid_form"})
    new = _find_attachment(db, project, ins, att)
    if new is None or cur is None or new.id == cur.id and new.replaced_by_instruction_id != ins.id:
        _upsert_change(db, project, ins, "bid_form", change_type="replace_bid_form", title="Bid form replaced - revised form not received",
                       original_condition="Current bid form", revised_condition="(missing)", source_ref_ids=[ins.source_ref_id],
                       impact={"summary": "Blocked until the revised bid form is uploaded."}, status="blocked",
                       open_questions=["Upload the revised bid form attached to this addendum."])
        return
    if new.replaced_by_instruction_id == ins.id:
        return  # already applied
    plan = scope_svc.preview_replacement(db, cur, new)
    counts = {k: sum(1 for p in plan if p["flag"] == k) for k in ("added", "deleted", "changed", "unchanged")}
    _upsert_change(db, project, ins, "bid_form", change_type="replace_bid_form",
                   title=f"Replace GC bid form ({counts['added']} added, {counts['changed']} changed, {counts['deleted']} deleted rows)",
                   original_condition=db.get(Document, cur.document_id).filename,
                   revised_condition=db.get(Document, new.document_id).filename,
                   params={"old_form_id": cur.id, "new_form_id": new.id}, source_ref_ids=[ins.source_ref_id],
                   impact={"summary": "Obsolete form is preserved but can no longer be exported as the submission form. "
                                      "Still-valid draft answers carry over; added/changed rows need review.",
                           "row_plan": plan, "counts": counts}, status="pending")


def _requirement_change(db, project, ins):
    trade = get_trade(project.trade_code)
    cats = set(trade.categorize(ins.text))
    est = est_svc.current(db, project.id)
    lines = [l for l in est_svc.lines(db, est.id) if l.scope_category in cats and l.bid_part == "base"] if est else []
    if "access" in cats:
        lines = [l for l in lines if l.cost_type == "equipment"] or lines
    if lines:
        summ = (f"Already carried in {', '.join(l.line_key for l in lines)} (${sum(calc.dec(l.cost) for l in lines):,.2f} cost). "
                "Map the requirement to the existing line; base bid does not change and nothing is counted twice.")
        _upsert_change(db, project, ins, "requirement", change_type="add_requirement",
                       title=f"Requirement: {', '.join(sorted(cats)) or 'general'}", revised_condition=ins.text,
                       params={"categories": sorted(cats), "existing_line_keys": [l.line_key for l in lines]},
                       source_ref_ids=[ins.source_ref_id],
                       impact={"summary": summ, "price": {"delta": "0"}, "gc_rows": _gc_rows_for(db, project, cats)})
    else:
        eq = db.execute(select(EquipmentRate).where(EquipmentRate.company_id == project.company_id)).scalars().all()
        sugg = next((e for e in eq if any(k in ins.text.lower() for k in e.keywords or [])), None)
        _upsert_change(db, project, ins, "requirement", change_type="add_requirement",
                       title=f"New requirement not currently priced: {', '.join(sorted(cats)) or 'general'}",
                       revised_condition=ins.text,
                       params={"categories": sorted(cats), "suggested_equipment": sugg.code if sugg else None},
                       source_ref_ids=[ins.source_ref_id],
                       impact={"summary": "Cost may change without any drawing change. Accepting adds a proposed line that needs a duration/quantity.",
                               "gc_rows": _gc_rows_for(db, project, cats)},
                       open_questions=["Enter quantity/duration for the new line, or qualify/exclude."])


# --------------------------------------------------------------------------- decisions
def decide(db, user, ch: SuggestedChange, accept: bool, reason: str, params_override: dict | None = None):
    if ch.status in ("accepted", "rejected"):
        raise HTTPException(409, f"Change already {ch.status}.")
    if not reason or not reason.strip():
        raise HTTPException(422, "A reason is required to accept or reject a change.")
    project = db.get(Project, ch.project_id)
    ins = db.get(AddendumInstruction, ch.instruction_id)
    if accept and ch.status == "blocked":
        raise HTTPException(409, "This change is blocked: " + "; ".join(ch.open_questions or ["missing information"]))
    if accept:
        apply = {"change_material": _apply_material, "set_deadline": _apply_deadline, "replace_sheet": _apply_sheet,
                 "replace_bid_form": _apply_form, "add_requirement": _apply_requirement,
                 "clarification": _apply_clarification, "add_alternate": _apply_clarification}[ch.change_type]
        apply(db, user, project, ins, ch, params_override or {})
    ch.status = "accepted" if accept else "rejected"
    ch.decision_reason, ch.reviewer_id, ch.reviewed_at = reason, user.id, datetime.now(timezone.utc)
    audit(db, project.company_id, "suggested_change", ch.id, "accepted" if accept else "rejected", user_id=user.id,
          project_id=project.id, reason=reason, after={"title": ch.title})
    remaining = db.execute(select(SuggestedChange).where(SuggestedChange.instruction_id == ins.id,
                                                         SuggestedChange.status.in_(["pending", "blocked"]))).scalars().all()
    ins.status = "reviewed" if not remaining else "in_review"
    db.flush()
    refresh_project(db, project)


def mark_downstream_stale(db, project, categories: set[str] | None, reason: str, estimate_changed=True):
    for p in db.execute(select(Proposal).where(Proposal.project_id == project.id, Proposal.status.in_(["draft", "approved"]))).scalars():
        p.stale, p.stale_reason = True, reason
        if p.status == "approved":
            p.status = "draft"
    scope_svc.mark_stale(db, project.id, categories, reason)


def _apply_material(db, user, project, ins, ch, _):
    p = ch.params
    rates = {r.assembly_code: r for r in db.execute(select(ProductionRate).where(ProductionRate.company_id == project.company_id)).scalars()}
    if p["to_assembly"] not in rates:
        raise HTTPException(409, "Target assembly has no production rate.")
    items = db.execute(select(TakeoffItem).where(TakeoffItem.project_id == project.id, TakeoffItem.is_current.is_(True),
                                                 TakeoffItem.assembly_code == p["from_assembly"])).scalars().all()
    id_map = {}
    for old in items:
        # Copy-on-write so the prior quantity/material stays on record.
        new = TakeoffItem(**{c.name: getattr(old, c.name) for c in TakeoffItem.__table__.columns if c.name not in ("id", "created_at", "updated_at")})
        new.assembly_code, new.material = p["to_assembly"], p["new_material"]
        new.revised_by_change_id = ch.id
        new.scope_refs = list(old.scope_refs or []) + [ins.source_ref_id]
        db.add(new)
        db.flush()
        old.is_current, old.superseded_by_id = False, new.id
        id_map[old.id] = new.id
    for it in db.execute(select(TakeoffItem).where(TakeoffItem.project_id == project.id, TakeoffItem.is_current.is_(True),
                                                   TakeoffItem.parent_id.in_(list(id_map)))).scalars():
        it.parent_id = id_map[it.parent_id]
    est = est_svc.ensure_draft(db, user, project, f"Addendum {ins.addendum_number} item {ins.item_identifier}: {ch.title}")
    # carry the approval forward: the estimator approved this exact change
    est_svc.sync_from_takeoff(db, user, project, est, approve_keys={f"labor:{p['to_assembly']}", f"material:{p['to_assembly']}"})
    for l in est_svc.lines(db, est.id):
        if l.assembly_code == p["to_assembly"]:
            l.assumptions = dict(l.assumptions or {}) | {"revision": f"Addendum {ins.addendum_number} item {ins.item_identifier} accepted: {ch.decision_reason or ''}".strip()}
    est_svc.recalc(db, est)
    mark_downstream_stale(db, project, set(ch.impact.get("proposal_sections") or []) or set(get_trade(project.trade_code).DEFAULT_SCOPE_SECTIONS[:1]),
                          f"Addendum {ins.addendum_number}: {ch.title}")


def _apply_deadline(db, user, project, ins, ch, _):
    project.bid_due_history = (project.bid_due_history or []) + [
        {"when": ch.params["new_deadline"], "source_ref_id": ins.source_ref_id, "by": f"Addendum {ins.addendum_number}",
         "previous": project.bid_due_at}]
    project.bid_due_at, project.bid_due_source_ref_id = ch.params["new_deadline"], ins.source_ref_id
    for p in db.execute(select(Proposal).where(Proposal.project_id == project.id, Proposal.status.in_(["draft", "approved"]))).scalars():
        p.stale, p.stale_reason = True, "Administrative: bid date changed"
        if p.status == "approved":
            p.status = "draft"


def _apply_sheet(db, user, project, ins, ch, _):
    p = ch.params
    new = db.get(SheetVersion, p["new_version_id"])
    if p.get("old_version_id"):
        old = db.get(SheetVersion, p["old_version_id"])
        old.status, old.superseded_by_id = "superseded", new.id
        for t in db.execute(select(TakeoffItem).where(TakeoffItem.page_id == old.page_id, TakeoffItem.is_current.is_(True))).scalars():
            upsert_issue(db, project.id, project.company_id, f"reverify:{t.id}", kind="decision", category="decision", severity="warning",
                         title=f"Re-verify takeoff '{t.label}' against revised sheet {p['sheet_number']}",
                         detail="Measured on a superseded sheet version.", related_type="takeoff_item", related_id=t.id)
    new.status, new.introduced_by_instruction_id = "current", ins.id
    mark_downstream_stale(db, project, set(get_trade(project.trade_code).categorize(ins.text)) or None,
                          f"Addendum {ins.addendum_number}: sheet {p['sheet_number']} replaced")


def _apply_form(db, user, project, ins, ch, _):
    old = db.get(ScopeForm, ch.params["old_form_id"])
    new = db.get(ScopeForm, ch.params["new_form_id"])
    scope_svc.replace_form(db, user, project, old, new, ins.id)
    for p in db.execute(select(Proposal).where(Proposal.project_id == project.id, Proposal.status.in_(["draft", "approved"]))).scalars():
        p.stale, p.stale_reason = True, f"Addendum {ins.addendum_number}: bid form replaced"


def _apply_requirement(db, user, project, ins, ch, override):
    keys = ch.params.get("existing_line_keys") or []
    if keys:
        # Map only. No new cost line, so nothing is counted twice.
        for f in scope_svc.current_forms(db, project.id):
            for r in scope_svc._rows(db, f.id):
                if set(r.categories or []) & set(ch.params["categories"]):
                    r.linked_instruction_ids = sorted(set((r.linked_instruction_ids or []) + [ins.id]))
        return
    code = override.get("equipment_code") or ch.params.get("suggested_equipment")
    eq = db.execute(select(EquipmentRate).where(EquipmentRate.company_id == project.company_id, EquipmentRate.code == code)).scalar_one_or_none() if code else None
    est = est_svc.ensure_draft(db, user, project, f"Addendum {ins.addendum_number} item {ins.item_identifier}: new requirement")
    est_svc.add_manual_line(db, user, est, {
        "cost_type": "equipment" if eq else "other", "scope_category": (ch.params["categories"] or ["other"])[0],
        "description": eq.description if eq else f"Addendum {ins.addendum_number} requirement",
        "quantity": override.get("quantity", 0), "unit": eq.unit if eq else "LS", "unit_cost": eq.rate if eq else 0,
        "assumptions": {"source": f"Addendum {ins.addendum_number} item {ins.item_identifier}"}})
    mark_downstream_stale(db, project, set(ch.params["categories"]), f"Addendum {ins.addendum_number}: new requirement")


def _apply_clarification(db, user, project, ins, ch, _):
    for iss in db.execute(select(Issue).where(Issue.project_id == project.id, Issue.related_id == ins.id,
                                              Issue.kind == "precedence_ambiguous", Issue.status == "open")).scalars():
        iss.status, iss.resolution_type, iss.resolution = "resolved", "estimator_decision", "Decided via revision impact review."
        iss.resolved_by, iss.resolved_at = user.id, datetime.now(timezone.utc)


# --------------------------------------------------------------------------- acknowledgments
def acknowledgment_list(db, project) -> list[dict]:
    docs = db.execute(select(Document).where(Document.project_id == project.id, Document.doc_type == "addendum")
                      .order_by(Document.addendum_number)).scalars().all()
    out = []
    for d in docs:
        ins = db.execute(select(AddendumInstruction).where(AddendumInstruction.document_id == d.id)).scalars().all()
        chs = db.execute(select(SuggestedChange).where(SuggestedChange.instruction_id.in_([i.id for i in ins]))).scalars().all() if ins else []
        undecided = [c for c in chs if c.status in ("pending", "blocked")]
        date = None
        pages = db.execute(select(DocumentPage).where(DocumentPage.document_id == d.id, DocumentPage.page_index == 0)).scalars().first()
        if pages:
            m = re.search(extract.DATE_RE, pages.text or "")
            date = m.group(0) if m else None
        out.append({"document_id": d.id, "addendum_number": d.addendum_number, "filename": d.filename, "date": date,
                    "received_at": d.created_at.isoformat(), "items": len(ins),
                    "reviewed": bool(ins) and not undecided, "undecided_changes": len(undecided)})
    return out
