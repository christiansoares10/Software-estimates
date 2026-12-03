"""GC scope coverage matrix and bid-form answers.

Principles enforced here:
- A takeoff quantity proves measurement, not responsibility. Absence from the
  takeoff proves nothing. Coverage comes from approved estimate lines plus
  explicit estimator dispositions.
- Compound requirements are split into individual obligations.
- An answer is only ever one of the GC's own choices. If none is accurate the
  row stays pending and an estimator decision is opened.
- A blank amount never becomes $0.
"""
from __future__ import annotations

import difflib
import re
from datetime import datetime, timezone

from fastapi import HTTPException
from openpyxl.utils import column_index_from_string, get_column_letter, range_boundaries
from sqlalchemy import func, select
from sqlalchemy.orm.attributes import flag_modified

from .. import calc
from ..models import Document, EstimateLine, Issue, Project, ScopeForm, ScopeRow, TakeoffItem
from ..trades import get_trade
from . import estimate as est_svc
from .documents import ref_for_unit, upsert_issue
from .tenancy import audit

QUALIFIED_CHOICES = re.compile(r"qualif|see note|exception|partial|with clar", re.I)


# --------------------------------------------------------------------------- import
def import_form(db, project: Project, doc: Document, units: list[dict]):
    trade = get_trade(project.trade_code)
    form = db.execute(select(ScopeForm).where(ScopeForm.document_id == doc.id)).scalar_one_or_none()
    parsed, fmt, source = _parse_any(doc, units)
    if form is None:
        others = db.execute(select(ScopeForm).where(ScopeForm.project_id == project.id, ScopeForm.source == source)).scalars().all()
        current_exists = any(f.is_current for f in others)
        form = ScopeForm(company_id=project.company_id, project_id=project.id, document_id=doc.id, source=source,
                         format=fmt, version_no=len(others) + 1, is_current=not current_exists,
                         status="current" if not current_exists else "pending_replacement")
        db.add(form)
        db.flush()
    from .documents import upsert_issue
    if not [r for r in parsed if r["row_kind"] != "header"]:
        upsert_issue(db, project.id, project.company_id, f"noscope:{doc.id}", kind="uncertain_extraction", severity="warning",
                     title=f"{doc.filename}: no scope rows recognized",
                     detail=("No table with a description column (e.g. 'Description', 'Scope Item') was found, or no numbered clauses. "
                             "Check the document type, or send the column titles so the reader can be adapted."),
                     related_type="document", related_id=doc.id)
    for i, r in enumerate(parsed):
        row = db.execute(select(ScopeRow).where(ScopeRow.form_id == form.id, ScopeRow.row_key == r["row_key"])).scalar_one_or_none()
        if row is None:
            row = ScopeRow(company_id=project.company_id, project_id=project.id, form_id=form.id, row_key=r["row_key"],
                           order_index=i, original_text=r["text"])
            db.add(row)
        ref = ref_for_unit(db, doc, r["unit"])
        row.order_index, row.original_text, row.source_ref_id = i, r["text"], ref.id
        row.row_kind, row.response_type = r["row_kind"], r["response_type"]
        row.answer_choices = r.get("choices", [])
        row.response_cell, row.amount_cell, row.notes_cell = r.get("response_cell"), r.get("amount_cell"), r.get("notes_cell")
        if not row.response_cell_confirmed:
            row.response_cell_confirmed = r.get("confirmed", False)
        row.trade_relevant = r["row_kind"] in ("amount", "alternate", "breakout", "allowance", "unit_price") or trade.is_relevant(r["text"])
        row.categories = trade.categorize(r["text"])
        row.included_in_base = bool(re.search(r"included in (?:the )?base", r["text"], re.I))
        if not row.obligations or row.answer_status != "approved":
            if row.row_kind in ("question", "clause"):
                obs = trade.split_obligations(r["text"]) if re.search(r"\b(furnish|install|provide|supply)", r["text"], re.I) \
                    else [{"key": f"provide:{c}", "verb": "provide", "object": c, "category": c} for c in row.categories]
                prev = {o["key"]: o for o in row.obligations or []}
                row.obligations = [o | {k: prev[o["key"]][k] for k in ("disposition", "disposition_reason") if o["key"] in prev and k in prev[o["key"]]} for o in obs]
    form.response_mapping_confirmed = all(r.response_cell_confirmed for r in _rows(db, form.id) if r.response_cell or r.amount_cell)
    db.flush()
    return form


def _parse_any(doc, units):
    """Returns (rows, format, source). The GC's own form is filled in its
    original format where supported; otherwise a response schedule is made."""
    from .. import storage
    from ..ingest import readers
    if doc.file_kind == "xlsx":
        return _parse_xlsx_rows(doc, units), "xlsx", "form"
    if doc.file_kind == "docx":
        rows = _parse_docx_table_rows(storage.get(doc.storage_key), units)
        return (rows, "docx", "form") if rows else (_parse_docx_rows(units), "docx", "narrative")
    if doc.doc_type != "bid_form":
        return _parse_docx_rows(units), "pdf_flat", "narrative"
    fields = readers.read_pdf_fields(storage.get(doc.storage_key))
    if fields:
        return _parse_pdf_field_rows(fields, units), "pdf_fillable", "form"
    return _parse_flat_rows(units), "pdf_flat", "form"


def _kind_and_type(text):
    kind = _row_kind(text)
    return kind, ("amount" if kind in ("amount", "alternate", "breakout", "allowance", "unit_price") else "text")


def _parse_flat_rows(units):
    """Numbered rows of a flat PDF form. No writable cells exist, so these
    rows are answered in a numbered response schedule."""
    out = []
    for u in units:
        m = re.match(r"^\s*(\d+[a-z]?)[.)]?\s+(.{6,})$", u["text"].strip())
        if m and not re.match(r"^\d+\s*(of|/)\s*\d+", u["text"].strip()):
            kind, rtype = _kind_and_type(m.group(2))
            out.append({"row_key": m.group(1), "text": m.group(2).strip(), "unit": u, "row_kind": kind,
                        "response_type": rtype, "choices": [], "confirmed": False})
    return out


CHECKBOX = re.compile(r"[☐☒☑□■]\s*([A-Za-z/ ]+?)(?=\s*[☐☒☑□■]|$)")


def _parse_docx_table_rows(data: bytes, units):
    import io

    import docx

    d = docx.Document(io.BytesIO(data))
    by_nk = {u["nk"]: u for u in units}
    out = []
    for ti, t in enumerate(d.tables):
        if not t.rows:
            continue
        hdr = [c.text.strip().lower() for c in t.rows[0].cells]
        cols = {}
        for ci, v in enumerate(hdr):
            if ITEM_RE.search(v) and not DESC_RE.search(v):
                cols.setdefault("item", ci)
            elif DESC_RE.search(v) and "desc" not in cols:
                cols["desc"] = ci
            elif NOTES_RE.search(v):
                cols["notes"] = ci
            elif RESP_RE.search(v):
                cols.setdefault("resp", ci)
            elif AMT_RE.search(v):
                cols.setdefault("amt", ci)
        if "desc" not in cols or not ({"resp", "amt"} & set(cols)):
            continue
        header_choices = [x.strip().title() for x in re.split(r"/", re.sub(r".*\(|\).*", "", hdr[cols["resp"]]))] \
            if "resp" in cols and "/" in hdr[cols["resp"]] else []
        for ri, row in enumerate(t.rows[1:], start=1):
            cells = [c.text.strip() for c in row.cells]
            desc = cells[cols["desc"]] if cols["desc"] < len(cells) else ""
            if not desc:
                continue
            item = cells[cols["item"]] if "item" in cols else ""
            key = item or "h:" + re.sub(r"[^a-z0-9]+", "-", desc.lower())[:50]
            unit = by_nk.get(f"t{ti}:r{ri}") or {"text": " | ".join(cells), "kind": "docx_table_row",
                                                  "locator": {"table": ti, "row": ri}, "nk": f"t{ti}:r{ri}"}
            rec = {"row_key": key, "text": desc, "unit": unit, "row_kind": "header" if not item else _row_kind(desc), "response_type": "none"}
            if rec["row_kind"] != "header":
                if rec["row_kind"] in ("amount", "alternate", "breakout", "allowance", "unit_price") and "amt" in cols:
                    rec["response_type"], rec["amount_cell"] = "amount", f"T{ti}R{ri}C{cols['amt']}"
                    rec["confirmed"] = True  # an explicit Amount column on a numbered row
                elif "resp" in cols:
                    boxes = [b.strip() for b in CHECKBOX.findall(cells[cols["resp"]])]
                    rec["response_cell"] = f"T{ti}R{ri}C{cols['resp']}"
                    rec["choices"] = boxes or header_choices
                    rec["response_type"] = "choice" if rec["choices"] else "text"
                    # printed check boxes are explicit; header-implied choices need estimator confirmation
                    rec["confirmed"] = bool(boxes)
                if "notes" in cols:
                    rec["notes_cell"] = f"T{ti}R{ri}C{cols['notes']}"
            out.append(rec)
    return out


def _parse_pdf_field_rows(fields, units):
    """Attach each form field to the printed row whose text sits level with it
    and to its left. Ambiguous placement stays unconfirmed."""
    lines = [u for u in units if u["kind"] == "pdf_region"]
    rows: dict[str, dict] = {}
    order = []
    for f in fields:
        x0, y0, x1, y1 = f["bbox"]
        cy = (y0 + y1) / 2
        cands = [u for u in lines if u["locator"]["page"] == f["page"] and u["locator"]["bbox"][2] <= x0 + 2
                 and u["locator"]["bbox"][1] - 4 <= cy <= u["locator"]["bbox"][3] + 4]
        cands = [u for u in cands if re.match(r"^\s*\d+[a-z]?[.)]?\s+\S", u["text"])] or cands
        if not cands:
            continue
        u = max(cands, key=lambda u: u["locator"]["bbox"][2])  # nearest printed text to the left
        m = re.match(r"^\s*(\d+[a-z]?)[.)]?\s+(.+)$", u["text"])
        key, text = (m.group(1), m.group(2).strip()) if m else ("f:" + f["name"], u["text"].strip())
        r = rows.get(key)
        if r is None:
            kind = _row_kind(text) if m else "question"
            r = rows[key] = {"row_key": key, "text": text, "unit": u, "row_kind": kind, "response_type": "none",
                             "choices": [], "confirmed": len(cands) == 1}
            order.append(key)
        lname = f["name"].lower()
        if f["type"] == "text" and re.search(r"amount|amt|price|\$", lname) or (f["type"] == "text" and r["row_kind"] in ("amount", "alternate", "breakout", "allowance", "unit_price") and "amount_cell" not in r):
            r["amount_cell"], r["response_type"] = f"pdf:{f['name']}", "amount"
        elif f["type"] == "text" and re.search(r"note|comment|qualif", lname):
            r["notes_cell"] = f"pdf:{f['name']}"
        elif f["type"] in ("choice", "button"):
            r["response_cell"], r["choices"] = f"pdf:{f['name']}", f["options"]
            r["response_type"] = "choice" if f["options"] else "text"
        elif "response_cell" not in r:
            r["response_cell"], r["response_type"] = f"pdf:{f['name']}", "text"
    return [rows[k] for k in order]


def _parse_docx_rows(units):
    out, parent = [], None
    for u in units:
        t = u["text"].strip()
        m = re.match(r"^(\d+(?:\.\d+)*)[.)]?\s+(.+)$", t)
        if m:
            parent = m.group(1)
            out.append({"row_key": m.group(1), "text": m.group(2).strip(), "unit": u, "row_kind": "clause", "response_type": "none"})
            continue
        m = re.match(r"^([a-z])[.)]\s+(.+)$", t)
        if m and parent:
            out.append({"row_key": f"{parent}.{m.group(1)}", "text": m.group(2).strip(), "unit": u, "row_kind": "clause", "response_type": "none"})
    return out


# Column headers seen on real GC scope sheets / bid forms
ITEM_RE = re.compile(r"^(item|no\.?|#|ref|line|seq)\b|^(item|line)\s*(no|#)", re.I)
DESC_RE = re.compile(r"description|^scope( item| of work| description)?$|work item|scope item|^item description|^task$|^inclusions?$", re.I)
RESP_RE = re.compile(r"response|yes\s*/\s*no|^y\s*/\s*n|included|^incl|excl|answer|^bid\??$|acknowledg|confirm", re.I)
AMT_RE = re.compile(r"amount|price|\$|cost|total|value|lump sum", re.I)
NOTES_RE = re.compile(r"note|comment|qualif|clarif|remark|exception", re.I)


def _row_kind(text: str) -> str:
    t = text.lower()
    if re.search(r"\bbase bid\b", t) and re.search(r"amount|lump sum|price|total", t):
        return "amount"
    if re.search(r"break ?out|breakout", t):
        return "breakout"
    if re.match(r"^\s*alternate", t) or re.search(r"\balternate\s*(?:no\.?\s*)?\d", t):
        return "alternate"
    if "allowance" in t:
        return "allowance"
    if "unit price" in t:
        return "unit_price"
    return "question"


def _parse_xlsx_rows(doc, units):
    from io import BytesIO

    from openpyxl import load_workbook

    from .. import storage
    wb = load_workbook(BytesIO(storage.get(doc.storage_key)))
    unit_by_cell = {(u["locator"]["sheet"], u["locator"]["cell"]): u for u in units}
    out = []
    seen_keys = set()
    for ws in wb.worksheets:
        header_row, cols = None, {}
        for row in ws.iter_rows(min_row=1, max_row=min(ws.max_row, 40)):
            labels = {c.column: str(c.value).strip().lower() for c in row if isinstance(c.value, str)}
            if any(DESC_RE.search(v) for v in labels.values()) and any(RESP_RE.search(v) or AMT_RE.search(v) for v in labels.values()):
                header_row = row[0].row
                for col, v in labels.items():
                    if ITEM_RE.search(v) and not DESC_RE.search(v):
                        cols.setdefault("item", col)
                    elif DESC_RE.search(v) and "desc" not in cols:
                        cols["desc"] = col
                    elif NOTES_RE.search(v):
                        cols["notes"] = col
                    elif RESP_RE.search(v):
                        cols.setdefault("resp", col)
                    elif AMT_RE.search(v):
                        cols.setdefault("amt", col)
                break
        if not header_row:  # a plain scope list: description column only
            for row in ws.iter_rows(min_row=1, max_row=min(ws.max_row, 40)):
                labels = {c.column: str(c.value).strip().lower() for c in row if isinstance(c.value, str)}
                d = [c for c, v in labels.items() if DESC_RE.search(v)]
                if d:
                    header_row, cols = row[0].row, {"desc": d[0]}
                    it = [c for c, v in labels.items() if ITEM_RE.search(v) and c != d[0]]
                    if it:
                        cols["item"] = it[0]
                    break
        if not header_row or "desc" not in cols:
            continue
        validations = []
        for dv in ws.data_validations.dataValidation:
            choices = []
            if dv.type == "list" and dv.formula1 and not dv.formula1.startswith("="):
                choices = [x.strip() for x in dv.formula1.strip('"').split(",")]
            for rng in str(dv.sqref).split():
                validations.append((range_boundaries(rng), choices))

        def choices_for(col, r):
            for (c0, r0, c1, r1), ch in validations:
                if c0 <= col <= c1 and r0 <= r <= r1:
                    return ch, True
            return [], False

        for r in range(header_row + 1, ws.max_row + 1):
            desc = ws.cell(r, cols["desc"]).value
            if not isinstance(desc, str) or not desc.strip():
                continue
            item = ws.cell(r, cols["item"]).value if "item" in cols else None
            text = desc.strip()
            dcell = ws.cell(r, cols["desc"])
            others = [ws.cell(r, c).value for c in range(1, ws.max_column + 1) if c != cols["desc"]]
            looks_header = bool(dcell.font and dcell.font.b and not any(o not in (None, "") for o in others)) or \
                (text.isupper() and len(text) < 50 and not any(o not in (None, "") for o in others))
            if "item" in cols:
                kind = _row_kind(text) if item not in (None, "") else "header"
            else:  # no numbering column: section titles are bold / all-caps rows with nothing else on them
                kind = "header" if looks_header else _row_kind(text)
            # rows without a GC number are keyed by wording so inserted rows don't shift them
            key = str(item).strip() if item not in (None, "") else ("h:" if kind == "header" else "t:") + re.sub(r"[^a-z0-9]+", "-", text.lower())[:50]
            base_key, n = key, 2
            while key in seen_keys:
                key, n = f"{base_key}~{n}", n + 1
            seen_keys.add(key)
            unit = unit_by_cell.get((ws.title, f"{get_column_letter(cols['desc'])}{r}"))
            rec = {"row_key": key, "text": text, "unit": unit, "row_kind": kind, "response_type": "none"}
            if kind == "header":
                rec["row_kind"], rec["response_type"] = "header", "none"
            elif kind in ("amount", "alternate", "breakout", "allowance", "unit_price") and "amt" in cols:
                rec["response_type"] = "amount"
                rec["amount_cell"] = f"{ws.title}!{get_column_letter(cols['amt'])}{r}"
                rec["confirmed"] = not ws.protection.sheet
            elif "resp" in cols:
                ch, has_dv = choices_for(cols["resp"], r)
                rec["response_type"] = "choice" if ch else "text"
                rec["choices"] = ch
                rec["response_cell"] = f"{ws.title}!{get_column_letter(cols['resp'])}{r}"
                rec["confirmed"] = has_dv and not ws.protection.sheet
            if "notes" in cols and rec["row_kind"] != "header":
                rec["notes_cell"] = f"{ws.title}!{get_column_letter(cols['notes'])}{r}"
            if rec["response_type"] == "amount" and "resp" in cols:
                rec["response_cell"] = None
            if unit is None:
                unit = {"text": text, "kind": "xlsx_cell", "locator": {"sheet": ws.title, "cell": f"{get_column_letter(cols['desc'])}{r}"},
                        "nk": f"{ws.title}!{get_column_letter(cols['desc'])}{r}"}
                rec["unit"] = unit
            out.append(rec)
    return out


def _rows(db, form_id):
    return db.execute(select(ScopeRow).where(ScopeRow.form_id == form_id).order_by(ScopeRow.order_index)).scalars().all()


def current_forms(db, project_id):
    return db.execute(select(ScopeForm).where(ScopeForm.project_id == project_id, ScopeForm.is_current.is_(True))).scalars().all()


def current_bid_form(db, project_id) -> ScopeForm | None:
    return db.execute(select(ScopeForm).where(ScopeForm.project_id == project_id, ScopeForm.is_current.is_(True),
                                              ScopeForm.source == "form")).scalars().first()


# --------------------------------------------------------------------------- form replacement
def preview_replacement(db, old: ScopeForm, new: ScopeForm) -> list[dict]:
    old_rows = {r.row_key: r for r in _rows(db, old.id)}
    out, matched = [], set()
    for nr in _rows(db, new.id):
        orow = old_rows.get(nr.row_key)
        if orow is None:  # try text match when numbering shifted
            best = max(old_rows.values(), key=lambda o: difflib.SequenceMatcher(None, o.original_text, nr.original_text).ratio(), default=None)
            if best and best.row_key not in matched and difflib.SequenceMatcher(None, best.original_text, nr.original_text).ratio() > 0.92:
                orow = best
        if orow is None:
            out.append({"new_row_id": nr.id, "row_key": nr.row_key, "flag": "added", "new_text": nr.original_text})
            continue
        matched.add(orow.row_key)
        ratio = difflib.SequenceMatcher(None, orow.original_text, nr.original_text).ratio()
        same_choices = (orow.answer_choices or []) == (nr.answer_choices or [])
        flag = "unchanged" if ratio > 0.97 and same_choices and orow.row_kind == nr.row_kind else "changed"
        out.append({"new_row_id": nr.id, "old_row_id": orow.id, "row_key": nr.row_key, "flag": flag,
                    "old_text": orow.original_text, "new_text": nr.original_text, "similarity": round(ratio, 3)})
    for k, orow in old_rows.items():
        if k not in matched:
            out.append({"old_row_id": orow.id, "row_key": k, "flag": "deleted", "old_text": orow.original_text})
    return out


def replace_form(db, user, project, old: ScopeForm, new: ScopeForm, instruction_id: str):
    plan = preview_replacement(db, old, new)
    for p in plan:
        if p["flag"] == "deleted":
            o = db.get(ScopeRow, p["old_row_id"])
            o.change_flag = "deleted"
            upsert_issue(db, project.id, project.company_id, f"formrow-del:{o.id}", kind="form_row_changed", severity="info",
                         title=f"Bid form row {o.row_key} was removed by the revised form",
                         detail=o.original_text, related_type="scope_row", related_id=o.id)
            continue
        nr = db.get(ScopeRow, p["new_row_id"])
        nr.change_flag = p["flag"]
        if p["flag"] == "unchanged":
            o = db.get(ScopeRow, p["old_row_id"])
            nr.carried_from_row_id = o.id
            if o.answer_status in ("drafted", "approved", "needs_review") and not o.stale:
                # still-valid answers carry over as drafts; approval is never carried
                nr.internal_status, nr.internal_status_source = o.internal_status, o.internal_status_source
                nr.obligations = o.obligations
                nr.proposed_answer, nr.proposed_amount, nr.proposed_note = o.proposed_answer, o.proposed_amount, o.proposed_note
                nr.answer_basis = (o.answer_basis + f" [carried from superseded form row {o.row_key}]").strip()
                nr.answer_status = "drafted" if o.proposed_answer or o.proposed_amount is not None else "pending"
                nr.disclosure_approved = False
        else:
            upsert_issue(db, project.id, project.company_id, f"formrow:{nr.id}", kind="form_row_changed", severity="warning",
                         title=f"Bid form row {nr.row_key} is {p['flag']} in the revised form - review required",
                         detail=(f"Before: {p.get('old_text', '(none)')}\nAfter: {p['new_text']}"),
                         source_ref_ids=[nr.source_ref_id] if nr.source_ref_id else [],
                         related_type="scope_row", related_id=nr.id)
    old.is_current, old.status, old.superseded_by_id = False, "superseded", new.id
    old_ids = [r.id for r in _rows(db, old.id)]
    for iss in db.execute(select(Issue).where(Issue.project_id == project.id, Issue.status == "open",
                                              Issue.related_type == "scope_row", Issue.related_id.in_(old_ids))).scalars():
        iss.status, iss.resolution_type = "resolved", "form_superseded"
        iss.resolution = "Row belongs to a bid form superseded by an addendum; reviewed on the current form instead."
    new.is_current, new.status, new.replaced_by_instruction_id = True, "current", instruction_id
    db.flush()
    audit(db, project.company_id, "scope_form", new.id, "replaced_form", user_id=getattr(user, "id", None),
          project_id=project.id, before={"form": old.id}, after={"form": new.id})


# --------------------------------------------------------------------------- drafting
class Ctx:
    def __init__(self, db, project):
        self.db = db
        self.project = project
        self.est = est_svc.current(db, project.id)
        self.lines = est_svc.lines(db, self.est.id) if self.est else []
        self.approved = [l for l in self.lines if l.status == "approved"]
        self.takeoff = db.execute(select(TakeoffItem).where(TakeoffItem.project_id == project.id, TakeoffItem.is_current.is_(True))).scalars().all()
        self.blocking = db.execute(select(Issue).where(Issue.project_id == project.id, Issue.status == "open",
                                                       Issue.severity == "blocking")).scalars().all()
        self.narrative = []
        for f in current_forms(db, project.id):
            if f.source == "narrative":
                self.narrative += _rows(db, f.id)


def obligation_coverage(ob: dict, ctx: Ctx) -> tuple[bool | None, str, list[str]]:
    """Returns (covered, basis, line_keys). None = undetermined."""
    if ob.get("disposition"):
        d = ob["disposition"]
        return (d == "included"), f"Estimator disposition: {d}. {ob.get('disposition_reason', '')}".strip(), []
    cat, verb = ob["category"], ob["verb"]
    base = [l for l in ctx.approved if l.bid_part == "base" and l.scope_category == cat]
    keys = [l.line_key for l in base]
    if cat == "other":
        return None, "No matching scope category; estimator must disposition.", []
    if cat == "administrative":
        from . import addenda as add_svc
        acks = add_svc.acknowledgment_list(ctx.db, ctx.project)
        unrev = [a for a in acks if not a["reviewed"]]
        if unrev:
            return False, "Addenda received but not yet reviewed: " + ", ".join(str(a["addendum_number"]) for a in unrev), []
        return True, ("Acknowledging addenda " + ", ".join(str(a["addendum_number"]) for a in acks)) if acks else "No addenda received to date.", []
    if cat == "access":
        eq = [l for l in base if l.cost_type == "equipment"]
        return (bool(eq), f"Equipment priced: {', '.join(l.description for l in eq)}" if eq else "No access equipment line is priced.", [l.line_key for l in eq])
    if verb == "install":
        lab = [l for l in base if l.cost_type == "labor"]
        return (bool(lab), f"Installation labor priced ({', '.join(l.line_key for l in lab)})" if lab else f"No installation labor priced for {cat}.", [l.line_key for l in lab])
    if verb in ("furnish", "provide") and cat in get_trade(ctx.project.trade_code).MATERIAL_CATS:
        mat = [l for l in base if l.cost_type == "material" and l.furnished_by == "sub" and ctx.project.pricing_mode == "labor_materials"]
        if mat:
            return True, "Material priced and furnished by Pinto.", [l.line_key for l in mat]
        if ctx.project.pricing_mode == "labor_only":
            return False, f"Labor-only bid: {ob['object']} is not furnished or priced by us.", keys
        return False, f"No material priced for {cat}.", keys
    return (bool(base), "Priced in: " + ", ".join(keys) if base else f"Nothing priced for {cat}.", keys)


def _blocked_by(row: ScopeRow, ctx: Ctx) -> list[Issue]:
    cats = set(row.categories or [])
    return [i for i in ctx.blocking if cats & set(i.affected_scope_keywords or [])]


def draft_row(db, row: ScopeRow, ctx: Ctx, project: Project):
    if row.answer_status == "approved" and not row.stale:
        return
    trade = get_trade(project.trade_code)
    row.proposal_section = (row.categories or [None])[0]
    row.linked_takeoff_ids = [t.id for t in ctx.takeoff if t.category in (row.categories or [])]
    row.linked_clause_ids = [c.id for c in ctx.narrative if c.id != row.id and set(c.categories or []) & set(row.categories or [])][:12]
    if row.row_kind == "header":
        row.internal_status, row.answer_status = "not_applicable", "pending"
        return
    if not row.trade_relevant:
        row.internal_status, row.internal_status_source = "not_applicable", "suggested"
        row.proposed_answer = next((c for c in row.answer_choices if c.upper() in ("N/A", "NA")), None)
        row.answer_basis = "Not related to siding/exterior trim scope (suggested). Confirm."
        row.answer_status = "needs_review"
        return

    est = ctx.est
    approved_est = est is not None and est.status in ("approved", "submitted")
    if row.row_kind in ("amount", "alternate", "breakout", "allowance", "unit_price"):
        row.proposed_answer = None
        if not approved_est:
            row.proposed_amount, row.answer_status = None, "pending"
            row.answer_basis = "Waiting for an approved estimate. Amounts are never filled from a draft."
            return
        parts = (est.totals or {}).get("parts", {})
        if row.row_kind == "amount":
            row.proposed_amount = calc.dec(parts["base"]["price"]) if "base" in parts else None
            row.answer_basis = f"Base bid price from approved estimate v{est.version_no} (approved lines only)."
            row.linked_estimate_line_keys = [l.line_key for l in ctx.approved if l.bid_part == "base"]
            row.internal_status = "included"
        elif row.row_kind == "alternate":
            m = re.search(r"alternate\s*(?:no\.?\s*)?(\d+)", row.original_text, re.I)
            part = f"alternate:{m.group(1)}" if m else None
            if part and part in parts:
                row.proposed_amount = calc.dec(parts[part]["price"])
                row.answer_basis = f"{part} price from approved estimate v{est.version_no}."
                row.linked_estimate_line_keys = [l.line_key for l in ctx.approved if l.bid_part == part]
                row.internal_status = "alternate"
            else:
                row.proposed_amount, row.answer_status = None, "pending"
                row.answer_basis = "No priced estimate lines for this alternate."
                upsert_issue(db, project.id, project.company_id, f"unpriced:{row.id}", kind="unpriced_row", severity="warning",
                             title=f"GC row {row.row_key}: alternate not priced", detail=row.original_text,
                             source_ref_ids=[row.source_ref_id], related_type="scope_row", related_id=row.id,
                             suggestion="Price the alternate as a separate bid part, or mark it 'No Bid' with the estimator's reason.")
                return
        elif row.row_kind == "breakout":
            cats = set(row.categories or [])
            src = [l for l in ctx.approved if l.bid_part == "base" and l.scope_category in cats]
            if not src:
                row.proposed_amount, row.answer_status = None, "pending"
                row.answer_basis = "No approved base-bid cost matches this breakout; price it or qualify."
                upsert_issue(db, project.id, project.company_id, f"unpriced:{row.id}", kind="unpriced_row", severity="warning",
                             title=f"GC row {row.row_key}: breakout has no cost basis", detail=row.original_text,
                             source_ref_ids=[row.source_ref_id], related_type="scope_row", related_id=row.id)
                return
            cost = sum((calc.dec(l.cost) for l in src), calc.D(0))
            row.proposed_amount = calc.sell_allocation(cost, est.overhead_pct, est.margin_pct)
            row.linked_estimate_line_keys = [l.line_key for l in src]
            row.included_in_base = row.included_in_base or True
            row.answer_basis = (f"Sell value of {', '.join(l.line_key for l in src)} INCLUDED IN the base bid (not added to it). "
                                "Disclosure of this breakout requires estimator approval.")
            row.internal_status = "included"
        else:
            row.proposed_amount, row.answer_status = None, "pending"
            row.answer_basis = "Allowance / unit price rows require an estimator-entered value backed by an estimate line."
            upsert_issue(db, project.id, project.company_id, f"unpriced:{row.id}", kind="unpriced_row", severity="warning",
                         title=f"GC row {row.row_key}: {row.row_kind.replace('_', ' ')} not priced", detail=row.original_text,
                         source_ref_ids=[row.source_ref_id], related_type="scope_row", related_id=row.id)
            return
        row.answer_status = "drafted" if row.proposed_amount is not None else "pending"
        return

    # obligations (questions and narrative clauses)
    results = []
    keys = []
    obs = [dict(o) for o in row.obligations or []]
    for ob in obs:
        cov, basis, lk = obligation_coverage(ob, ctx)
        results.append((ob, cov, basis))
        keys += lk
        ob["covered"], ob["basis"] = cov, basis
    row.obligations = obs
    flag_modified(row, "obligations")
    row.linked_estimate_line_keys = sorted(set(keys))
    covered = [r for r in results if r[1] is True]
    not_cov = [r for r in results if r[1] is False]
    unknown = [r for r in results if r[1] is None]
    if row.internal_status_source != "estimator":
        if results and len(covered) == len(results):
            row.internal_status = "included"
        elif covered:
            row.internal_status = "partial"
        elif results and all(r[0].get("disposition") in ("by_others",) for r in results):
            row.internal_status = "by_others"
        elif results and all(r[0].get("disposition") in ("excluded",) for r in results):
            row.internal_status = "excluded"
        else:
            row.internal_status = "clarification_required"
    basis = "; ".join(f"{r[0]['verb']} {r[0]['object']}: {'covered' if r[1] else 'NOT covered' if r[1] is False else 'undetermined'} - {r[2]}" for r in results)
    row.answer_basis = basis
    qualification = _qualification(results)
    row.proposed_note = qualification if (not_cov or unknown) else ""
    yes = next((c for c in row.answer_choices if c.lower() in ("yes", "y", "included")), None)
    no = next((c for c in row.answer_choices if c.lower() in ("no", "n", "excluded")), None)
    qual = next((c for c in row.answer_choices if QUALIFIED_CHOICES.search(c)), None)

    if row.response_type != "choice":
        row.proposed_answer = None if row.response_type == "none" else (qualification or ("Included" if covered and not not_cov else None))
        row.answer_status = "drafted" if row.internal_status == "included" else "needs_review"
    elif results and len(covered) == len(results) and yes:
        row.proposed_answer, row.answer_status = yes, "drafted"
    elif results and not covered and not unknown and all(r[0].get("disposition") in ("excluded", "by_others") for r in results) and no:
        row.proposed_answer, row.answer_status = no, "drafted"
    elif qual and (covered or not_cov):
        row.proposed_answer, row.answer_status = qual, "drafted"
    else:
        # Neither GC choice is accurate (or coverage unknown): leave pending.
        row.proposed_answer, row.answer_status = None, "pending"

    if row.response_type in ("choice", "none") and (not_cov or unknown):
        compound = len(results) > 1 and covered
        kind = "compound_answer" if compound else "scope_gap"
        title = (f"GC row {row.row_key}: requirement only partly covered - estimator decision needed" if compound
                 else f"GC row {row.row_key}: requirement not priced or addressed")
        options = ("Options: (1) price the missing obligations, (2) qualify the bid with the suggested note, "
                   "(3) issue an RFI to the GC.")
        upsert_issue(db, project.id, project.company_id, f"{kind}:{row.id}", kind=kind, category="decision",
                     severity="warning", title=title,
                     detail=f"GC text: \"{row.original_text}\"\n{basis}\n{options}" +
                            ("\nThe GC form only accepts " + "/".join(row.answer_choices) + "; no accurate choice is available, so the answer is left blank."
                             if row.response_type == "choice" and row.proposed_answer is None else ""),
                     source_ref_ids=[row.source_ref_id] if row.source_ref_id else [],
                     affected_scope_keywords=row.categories, related_type="scope_row", related_id=row.id,
                     suggestion=qualification)
    else:
        for k in (f"compound_answer:{row.id}", f"scope_gap:{row.id}"):
            iss = db.execute(select(Issue).where(Issue.project_id == project.id, Issue.dedupe_key == k)).scalar_one_or_none()
            if iss and iss.status == "open":
                iss.status, iss.resolution, iss.resolution_type = "resolved", "Coverage now complete.", "auto"


def _qualification(results) -> str:
    inc = [f"{r[0]['verb']} {r[0]['object']}" for r in results if r[1] is True]
    exc = [f"{r[0]['verb']} {r[0]['object']}" for r in results if r[1] is False]
    unk = [f"{r[0]['verb']} {r[0]['object']}" for r in results if r[1] is None]
    parts = []
    if inc:
        parts.append("Included: " + ", ".join(inc) + ".")
    if exc:
        parts.append("Not included (by others): " + ", ".join(exc) + ".")
    if unk:
        parts.append("To be confirmed: " + ", ".join(unk) + ".")
    return " ".join(parts)


def draft_all(db, project):
    ctx = Ctx(db, project)
    for f in current_forms(db, project.id):
        for r in _rows(db, f.id):
            draft_row(db, r, ctx, project)
    db.flush()


def mark_stale(db, project_id, categories: set[str] | None, reason: str):
    for f in current_forms(db, project_id):
        for r in _rows(db, f.id):
            if categories is None or set(r.categories or []) & categories or r.row_kind in ("amount", "breakout", "alternate"):
                if r.answer_status in ("approved", "drafted", "needs_review") and r.trade_relevant:
                    r.stale, r.stale_reason = True, reason
                    if r.answer_status == "approved":
                        r.answer_status = "needs_review"
    db.flush()


# --------------------------------------------------------------------------- estimator actions
def set_disposition(db, user, row: ScopeRow, obligation_key: str, disposition: str, reason: str):
    if disposition not in ("included", "excluded", "by_others"):
        raise HTTPException(422, "disposition must be included, excluded or by_others")
    if not reason:
        raise HTTPException(422, "A reason is required.")
    obs = [dict(o) for o in row.obligations]
    for o in obs:
        if o["key"] == obligation_key:
            o["disposition"], o["disposition_reason"] = disposition, reason
    row.obligations = obs
    flag_modified(row, "obligations")
    audit(db, row.company_id, "scope_row", row.id, "obligation_disposition", user_id=user.id, project_id=row.project_id,
          after={"obligation": obligation_key, "disposition": disposition}, reason=reason)


def approve_row(db, user, row: ScopeRow, *, answer=None, amount=None, note=None, internal_status=None,
                approve_disclosure=False, reason=""):
    project = db.get(Project, row.project_id)
    form = db.get(ScopeForm, row.form_id)
    if not form.is_current:
        raise HTTPException(409, "This row belongs to a superseded form and cannot be answered.")
    ctx = Ctx(db, project)
    blocked = _blocked_by(row, ctx)
    if blocked:
        raise HTTPException(409, "Blocked until resolved: " + "; ".join(i.title for i in blocked))
    if row.response_type == "choice":
        if answer is None or answer == "":
            raise HTTPException(422, "Choose one of the GC's answer choices, or leave the row pending.")
        if answer not in row.answer_choices:
            raise HTTPException(422, f"'{answer}' is not one of the GC's choices {row.answer_choices}. "
                                     "Answers are never invented; add a note or open an RFI instead.")
    if row.response_type == "choice" and answer.strip().lower() in ("yes", "y", "included"):
        ctx_obs = []
        for ob in row.obligations or []:
            cov, basis, _ = obligation_coverage(ob, ctx)
            if cov is not True:
                ctx_obs.append(f"{ob['verb']} {ob['object']} ({basis})")
        if ctx_obs:
            raise HTTPException(409, "Unsupported 'Yes': these obligations are not priced or dispositioned as included: "
                                     + "; ".join(ctx_obs) + ". Price them, disposition them, or answer otherwise with a qualification.")
    if row.response_type == "amount":
        if amount in (None, ""):
            raise HTTPException(422, "Amount rows need a value backed by the estimate; a blank is never converted to $0.")
        if row.proposed_amount is None or calc.dec(amount) != calc.dec(row.proposed_amount):
            raise HTTPException(409, "Amount must equal the value derived from the approved estimate "
                                     f"({row.proposed_amount}). Change the estimate, not the form.")
        if row.row_kind == "breakout" and not (approve_disclosure or row.disclosure_approved):
            raise HTTPException(409, "This breakout discloses part of the price to the GC. Review and approve the disclosure.")
        if row.row_kind == "breakout":
            row.disclosure_approved = True
    if internal_status:
        row.internal_status, row.internal_status_source = internal_status, "estimator"
    row.proposed_answer = answer if row.response_type == "choice" else (answer if answer is not None else row.proposed_answer)
    if note is not None:
        row.proposed_note = note
    if amount is not None:
        row.proposed_amount = calc.dec(amount)
    row.answer_status, row.reviewer_id, row.approved_at = "approved", user.id, datetime.now(timezone.utc)
    row.stale, row.stale_reason = False, ""
    # the estimator's explicit answer closes the decision opened for this row
    for k in (f"compound_answer:{row.id}", f"scope_gap:{row.id}", f"formrow:{row.id}", f"unpriced:{row.id}"):
        iss = db.execute(select(Issue).where(Issue.project_id == row.project_id, Issue.dedupe_key == k)).scalar_one_or_none()
        if iss and iss.status == "open":
            iss.status, iss.resolution_type, iss.resolved_by = "resolved", "estimator_decision", user.id
            iss.resolution = (f"Estimator approved answer '{row.proposed_answer or row.proposed_amount or row.internal_status}'"
                              + (f" with note: {row.proposed_note}" if row.proposed_note else "") + (f". {reason}" if reason else ""))
            iss.resolved_at = datetime.now(timezone.utc)
    audit(db, row.company_id, "scope_row", row.id, "approved", user_id=user.id, project_id=row.project_id,
          after={"answer": row.proposed_answer, "amount": str(row.proposed_amount) if row.proposed_amount is not None else None,
                 "note": row.proposed_note, "status": row.internal_status}, reason=reason)


def confirm_mapping(db, user, row: ScopeRow, cell: str | None):
    if cell:
        if not re.match(r"^[^!]+![A-Z]{1,3}\d+$", cell):
            raise HTTPException(422, "Cell must look like Sheet!C12")
        if row.response_type == "amount":
            row.amount_cell = cell
        else:
            row.response_cell = cell
    row.response_cell_confirmed = True
    form = db.get(ScopeForm, row.form_id)
    form.response_mapping_confirmed = all(r.response_cell_confirmed for r in _rows(db, form.id) if r.response_cell or r.amount_cell)
    audit(db, row.company_id, "scope_row", row.id, "mapping_confirmed", user_id=user.id, project_id=row.project_id,
          after={"cell": cell or row.response_cell or row.amount_cell})
