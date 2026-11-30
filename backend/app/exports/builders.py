"""Export file builders. Each returns bytes. Client-facing builders receive only
client-safe data (no wages, burden, productivity, overhead or margin)."""
from __future__ import annotations

import io
import json
import re
from decimal import Decimal

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

DRAFT = "DRAFT - NOT FOR SUBMISSION"
HDR = PatternFill("solid", fgColor="1F3A5F")


def _hdr(ws, row, values):
    for i, v in enumerate(values, 1):
        c = ws.cell(row, i, v)
        c.font, c.fill = Font(bold=True, color="FFFFFF"), HDR
        c.alignment = Alignment(wrap_text=True, vertical="top")


def _autowidth(ws, maxw=60):
    for col in ws.columns:
        w = max((len(str(c.value)) if c.value is not None else 0) for c in col)
        ws.column_dimensions[get_column_letter(col[0].column)].width = min(maxw, max(10, w + 2))


def _num(v):
    if v is None or v == "":
        return None
    try:
        return float(Decimal(str(v)))
    except Exception:  # noqa: BLE001
        return v


def _banner(ws, draft, title):
    ws["A1"] = title
    ws["A1"].font = Font(bold=True, size=14)
    ws["A2"] = DRAFT if draft else "FINAL - estimator approved"
    ws["A2"].font = Font(bold=True, color="C00000" if draft else "006100")


# --------------------------------------------------------------------------- internal estimate
def estimate_workbook(data: dict, draft: bool) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Summary"
    _banner(ws, draft, f"INTERNAL ESTIMATE - {data['project']} - v{data['version']} ({data['status']})")
    ws["A3"] = "CONFIDENTIAL: contains wages, productivity, overhead and margin. Do not send to the GC."
    ws["A3"].font = Font(italic=True, color="C00000")
    ws["A4"] = f"Pricing mode: {data['pricing_mode']}   Overhead {float(data['overhead_pct']) * 100:.1f}%   Target margin {float(data['margin_pct']) * 100:.1f}% (margin = profit / price)"
    _hdr(ws, 6, ["Bid part", "Labor", "Material", "Equipment", "Supervision", "Other", "Person-hours", "Direct cost",
                 "Overhead", "Total cost", "Price", "Profit", "Margin %", "Markup %"])
    r = 7
    for name, p in data["parts"].items():
        ws.append([name] + [_num(p[k]) for k in ("labor", "material", "equipment", "supervision", "other", "person_hours",
                                                 "direct_cost", "overhead", "total_cost", "price", "profit", "margin_pct", "markup_pct")])
        r += 1
    _autowidth(ws)
    ls = wb.create_sheet("Estimate Lines")
    cols = ["line_key", "status", "bid_part", "cost_type", "scope_category", "description", "quantity", "unit",
            "productivity", "productivity_basis", "crew_size", "labor_rate", "person_hours", "purchase_quantity",
            "unit_cost", "furnished_by", "cost", "assumptions", "manual_overrides"]
    _hdr(ls, 1, cols)
    for l in data["lines"]:
        ls.append([_num(l.get(c)) if c in ("quantity", "productivity", "labor_rate", "person_hours", "purchase_quantity", "unit_cost", "cost")
                   else (json.dumps(l.get(c)) if isinstance(l.get(c), (dict, list)) else l.get(c)) for c in cols])
    n = len(data["lines"]) + 1
    ls.cell(n + 1, 16, "TOTAL (all lines incl. unapproved)").font = Font(bold=True)
    ls.cell(n + 1, 17, f"=SUM(Q2:Q{n})").font = Font(bold=True)
    _autowidth(ls)
    cr = wb.create_sheet("Crews & Rates")
    _hdr(cr, 1, ["Crew", "Size", "Base wage $/hr", "Burden %", "Burdened $/person-hr", "Overtime factor"])
    for c in data["crews"]:
        cr.append([c["name"], c["size"], _num(c["base_wage"]), _num(c["burden_pct"]), _num(c["burdened"]), _num(c["overtime_factor"])])
    cr.append([])
    _hdr(cr, cr.max_row + 1, ["Assembly", "Description", "Rate", "Unit", "Basis", "Crew", "Waste %", "Material $/unit"])
    for p in data["rates"]:
        cr.append([p["assembly_code"], p["description"], _num(p["rate"]), p["unit"], p["basis"], p["crew_code"], _num(p["waste_pct"]), _num(p["material_unit_cost"])])
    _autowidth(cr)
    sm = wb.create_sheet("Scope Matrix")
    _hdr(sm, 1, ["Form", "Row", "GC wording", "Kind", "Relevant", "Categories", "Internal status", "Obligations",
                 "Linked estimate lines", "Proposed answer", "Amount", "Note", "Basis", "Answer status", "Stale"])
    for r in data["scope_rows"]:
        sm.append([r["form"], r["row_key"], r["original_text"], r["row_kind"], r["trade_relevant"], ", ".join(r["categories"]),
                   r["internal_status"], "; ".join(f"{o['verb']} {o['object']}={'Y' if o.get('covered') else 'N' if o.get('covered') is False else '?'}" for o in r["obligations"]),
                   ", ".join(r["linked_estimate_line_keys"]), r["proposed_answer"], _num(r["proposed_amount"]), r["proposed_note"],
                   r["answer_basis"], r["answer_status"], r["stale"]])
    _autowidth(sm)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# --------------------------------------------------------------------------- takeoff
def takeoff_workbook(data: dict, draft: bool) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Rollup"
    _banner(ws, draft, f"TAKEOFF - {data['project']}")
    _hdr(ws, 4, ["Assembly", "Description", "Unit", "Gross", "Deducted openings", "Net installed", "Waste %", "Purchase qty", "Items"])
    for g in data["rollup"]:
        ws.append([g["assembly_code"], g["description"], g["unit"], _num(g["gross"]), _num(g["deducts"]), _num(g["installed"]),
                   _num(g["waste_pct"]), _num(g["purchase"]), len(g["items"])])
    _autowidth(ws)
    it = wb.create_sheet("Items (audit)")
    cols = ["id", "current", "building", "elevation", "level", "label", "category", "assembly_code", "material", "measure_type",
            "measured_quantity", "override_quantity", "override_reason", "multiplier", "multiplier_reason", "effective_quantity", "unit",
            "deduct", "parent_id", "document", "page", "sheet", "sheet_revision", "calibration", "dedupe_key", "source",
            "revised_by_change", "geometry"]
    _hdr(it, 1, cols)
    for i in data["items"]:
        it.append([_num(i.get(c)) if c in ("measured_quantity", "override_quantity", "multiplier", "effective_quantity")
                   else (json.dumps(i.get(c)) if isinstance(i.get(c), (dict, list)) else i.get(c)) for c in cols])
    _autowidth(it)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def issues_workbook(data: dict, draft: bool) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Unresolved & RFIs"
    _banner(ws, draft, f"UNRESOLVED ITEMS / RFI LIST - {data['project']} (internal)")
    _hdr(ws, 4, ["Category", "Kind", "Severity", "Status", "Title", "Detail", "Suggestion", "Sources", "Resolution"])
    for i in data["issues"]:
        ws.append([i["category"], i["kind"], i["severity"], i["status"], i["title"], i["detail"], i["suggestion"],
                   "; ".join(i["sources"]), i["resolution"]])
    _autowidth(ws, 80)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def revision_impact_workbook(data: dict, draft: bool) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Revision Impact"
    _banner(ws, draft, f"REVISION IMPACT REPORT - {data['project']} (internal)")
    _hdr(ws, 4, ["Addendum", "Item", "Change", "Original condition", "Revised condition", "Sources", "Takeoff before -> after",
                 "Person-hours before -> after", "Labor $ before -> after", "Labor delta", "Price before -> after",
                 "Proposal sections", "GC rows", "Status", "Reviewer", "Decision reason", "Open questions"])
    for c in data["changes"]:
        im = c["impact"] or {}
        lab = im.get("labor") or {}
        pr = im.get("price") or {}
        tk = "; ".join(f"{t['label']}: {t['quantity_before']} -> {t['quantity_after']} ({t['material_after']})" for t in im.get("takeoff", []))
        ws.append([c["addendum"], c["item"], c["title"], c["original_condition"], c["revised_condition"], "; ".join(c["sources"]), tk,
                   f"{lab.get('person_hours_before', '')} -> {lab.get('person_hours_after', '')}" if lab else "",
                   f"{lab.get('labor_cost_before', '')} -> {lab.get('labor_cost_after', '')}" if lab else "",
                   _num(lab.get("labor_cost_delta")) if lab else None,
                   f"{pr.get('before', '')} -> {pr.get('after', '')}" if pr.get("before") else (pr.get("delta") or ""),
                   ", ".join(im.get("proposal_sections", []) or []), ", ".join(r["row_key"] for r in im.get("gc_rows", []) or []),
                   c["status"], c["reviewer"], c["decision_reason"], "; ".join(c["open_questions"] or [])])
    _autowidth(ws, 70)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# --------------------------------------------------------------------------- GC form
def fill_gc_xlsx(original: bytes, writes: list[dict], draft: bool) -> bytes:
    """Write approved answers into a *copy* of the GC workbook. Only confirmed
    cells are passed in. Everything else (formulas, merges, validations, print
    setup, styles) is left as loaded."""
    wb = load_workbook(io.BytesIO(original))
    for w in writes:
        sheet, cell = w["cell"].split("!")
        ws = wb[sheet]
        if ws.protection.sheet:
            raise ValueError(f"Sheet {sheet} is protected; cannot write {cell}")
        target = ws[cell]
        if isinstance(target.value, str) and target.value.startswith("="):
            raise ValueError(f"Refusing to overwrite formula in {w['cell']}")
        target.value = w["value"]
    if draft:
        for ws in wb.worksheets:
            ws.oddHeader.center.text = DRAFT
            ws.oddHeader.center.color = "C00000"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def fill_gc_docx(original: bytes, writes: list[dict], draft: bool) -> bytes:
    import docx

    d = docx.Document(io.BytesIO(original))
    for w in writes:
        m = re.match(r"T(\d+)R(\d+)C(\d+)", w["cell"])
        t, r, c = (int(x) for x in m.groups())
        cell = d.tables[t].rows[r].cells[c]
        value = f"{w['value']:,.0f}" if isinstance(w["value"], float) else str(w["value"])
        if re.search(r"[☐□]", cell.text) and re.search(rf"[☐□]\s*{re.escape(value)}\b", cell.text):
            # printed check boxes: tick the chosen one, keep the rest of the layout
            for p in cell.paragraphs:
                for run in p.runs:
                    run.text = re.sub(rf"[☐□](\s*{re.escape(value)}\b)", r"☒\1", run.text)
            if not re.search(rf"☒\s*{re.escape(value)}", cell.text):  # glyph split across runs
                cell.paragraphs[0].runs[0].text = re.sub(rf"[☐□](\s*{re.escape(value)}\b)", r"☒\1", cell.text)
                for run in cell.paragraphs[0].runs[1:]:
                    run.text = ""
            continue
        p = cell.paragraphs[0]
        if p.runs:  # keep the GC's font and size
            p.runs[0].text = value
            for run in p.runs[1:]:
                run.text = ""
        else:
            p.add_run(value)
    if draft:
        hdr = d.sections[0].header.paragraphs[0]
        hdr.text = DRAFT
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def fill_gc_pdf(original: bytes, writes: list[dict], draft: bool) -> bytes:
    """Fill AcroForm fields on a copy of the GC's PDF form."""
    from pypdf import PdfReader, PdfWriter
    from pypdf.generic import NameObject, BooleanObject

    writer = PdfWriter(clone_from=PdfReader(io.BytesIO(original)))
    values = {w["cell"].removeprefix("pdf:"): (f"{w['value']:,.0f}" if isinstance(w["value"], float) else str(w["value"])) for w in writes}
    for page in writer.pages:
        names = {str((a.get_object().get("/T") or a.get_object().get("/Parent", {}).get("/T") or "")) for a in page.get("/Annots") or []}
        vals = {k: v for k, v in values.items() if k in names}
        if vals:
            writer.update_page_form_field_values(page, vals, auto_regenerate=False)
    writer._root_object["/AcroForm"][NameObject("/NeedAppearances")] = BooleanObject(True)
    if draft:
        from reportlab.pdfgen import canvas as rl_canvas
        for page in writer.pages:
            w, h = float(page.mediabox.width), float(page.mediabox.height)
            ob = io.BytesIO()
            cv = rl_canvas.Canvas(ob, pagesize=(w, h))
            cv.setFont("Helvetica-Bold", 9)
            cv.setFillColorRGB(0.8, 0, 0)
            cv.drawString(20, h - 14, DRAFT)
            cv.save()
            page.merge_page(PdfReader(io.BytesIO(ob.getvalue())).pages[0])
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


# --------------------------------------------------------------------------- PDFs
def _draft_canvas(draft):
    def deco(canvas, doc):
        if draft:
            canvas.saveState()
            canvas.setFont("Helvetica-Bold", 46)
            canvas.setFillColorRGB(0.85, 0.2, 0.2, alpha=0.18)
            canvas.translate(300, 400)
            canvas.rotate(35)
            canvas.drawCentredString(0, 0, "DRAFT")
            canvas.restoreState()
            canvas.setFont("Helvetica-Bold", 8)
            canvas.setFillColorRGB(0.8, 0, 0)
            canvas.drawString(40, 20, DRAFT)
    return deco


def _money(v) -> str:
    return f"${Decimal(str(v)):,.0f}"


def proposal_pdf(c: dict, draft: bool) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import letter
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=letter, leftMargin=54, rightMargin=54, topMargin=54, bottomMargin=54,
                            title=f"Proposal - {c['project']}")
    ss = getSampleStyleSheet()
    s = []
    s.append(Paragraph(f"<b>{c['company']}</b>", ss["Title"]))
    if c.get("is_sample"):
        s.append(Paragraph("<font color='#C00000'>FICTIONAL SAMPLE PROJECT - for demonstration only</font>", ss["Normal"]))
    s.append(Paragraph(f"Subcontract Proposal - {c['trade']}", ss["Heading2"]))
    meta = [["Project", c["project"]], ["Location", c.get("location") or ""], ["To (GC)", c["gc"]],
            ["Bid date", c.get("bid_date") or ""], ["Proposal date", c["proposal_date"]]]
    t = Table(meta, colWidths=[100, 380])
    t.setStyle(TableStyle([("FONT", (0, 0), (0, -1), "Helvetica-Bold"), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
    s += [t, Spacer(1, 10)]
    s.append(Paragraph(f"<b>BASE BID: {_money(c['base_price'])}</b>", ss["Heading2"]))
    s.append(Paragraph("Lump sum for the scope below" + (", installation labor only" if c["pricing_mode"] == "labor_only" else ", labor and materials") + ".", ss["Normal"]))
    s.append(Paragraph("Scope of Work", ss["Heading3"]))
    for sec in c["scope"]:
        s.append(Paragraph(f"<b>{sec['title']}</b>", ss["Normal"]))
        for i in sec["items"]:
            s.append(Paragraph(f"&bull; {i}", ss["Normal"]))
    if c["breakouts"]:
        s.append(Paragraph("Price Breakouts (included in Base Bid, not additive)", ss["Heading3"]))
        for b in c["breakouts"]:
            s.append(Paragraph(f"&bull; Item {b['row_key']}: {b['text']} - {_money(b['amount'])}", ss["Normal"]))
    if c["alternates"]:
        s.append(Paragraph("Alternates", ss["Heading3"]))
        for a in c["alternates"]:
            s.append(Paragraph(f"&bull; {a['name']}: {a['description']} - ADD {_money(a['price'])}", ss["Normal"]))
    s.append(Paragraph("Exclusions", ss["Heading3"]))
    for e in c["exclusions"] or ["None"]:
        s.append(Paragraph(f"&bull; {e}", ss["Normal"]))
    s.append(Paragraph("Clarifications & Qualifications", ss["Heading3"]))
    for e in c["clarifications"] or ["None"]:
        s.append(Paragraph(f"&bull; {e}", ss["Normal"]))
    s.append(Paragraph("Addenda Acknowledged", ss["Heading3"]))
    if c["addenda"]:
        at = Table([["Addendum", "Date", "Document"]] + [[str(a["number"]), a.get("date") or "", a["filename"]] for a in c["addenda"]],
                   colWidths=[70, 120, 290])
        at.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, colors.grey), ("FONT", (0, 0), (-1, 0), "Helvetica-Bold")]))
        s.append(at)
    else:
        s.append(Paragraph("None received.", ss["Normal"]))
    s.append(Paragraph("Terms", ss["Heading3"]))
    for e in c["terms"]:
        s.append(Paragraph(f"&bull; {e}", ss["Normal"]))
    s += [Spacer(1, 24), Paragraph(f"Submitted by: {c['signature']}", ss["Normal"]),
          Paragraph("Signature: ______________________   Date: ____________", ss["Normal"])]
    deco = _draft_canvas(draft)
    doc.build(s, onFirstPage=deco, onLaterPages=deco)
    return buf.getvalue()


def proposal_docx(c: dict, draft: bool) -> bytes:
    import docx
    from docx.shared import Pt, RGBColor

    d = docx.Document()
    if draft:
        p = d.sections[0].header.paragraphs[0]
        r = p.add_run(DRAFT)
        r.bold, r.font.color.rgb = True, RGBColor(0xC0, 0, 0)
    d.add_heading(c["company"], 0)
    if c.get("is_sample"):
        d.add_paragraph("FICTIONAL SAMPLE PROJECT - for demonstration only")
    d.add_heading(f"Subcontract Proposal - {c['trade']}", 1)
    t = d.add_table(rows=0, cols=2)
    t.style = "Table Grid"
    for k, v in [("Project", c["project"]), ("Location", c.get("location") or ""), ("To (GC)", c["gc"]),
                 ("Bid date", c.get("bid_date") or ""), ("Proposal date", c["proposal_date"])]:
        row = t.add_row().cells
        row[0].text, row[1].text = k, v
    p = d.add_paragraph()
    r = p.add_run(f"BASE BID: {_money(c['base_price'])}")
    r.bold, r.font.size = True, Pt(14)
    d.add_paragraph("Lump sum for the scope below" + (", installation labor only." if c["pricing_mode"] == "labor_only" else ", labor and materials."))
    d.add_heading("Scope of Work", 2)
    for sec in c["scope"]:
        d.add_paragraph(sec["title"]).runs[0].bold = True
        for i in sec["items"]:
            d.add_paragraph(i, style="List Bullet")
    if c["breakouts"]:
        d.add_heading("Price Breakouts (included in Base Bid, not additive)", 2)
        for b in c["breakouts"]:
            d.add_paragraph(f"Item {b['row_key']}: {b['text']} - {_money(b['amount'])}", style="List Bullet")
    if c["alternates"]:
        d.add_heading("Alternates", 2)
        for a in c["alternates"]:
            d.add_paragraph(f"{a['name']}: {a['description']} - ADD {_money(a['price'])}", style="List Bullet")
    d.add_heading("Exclusions", 2)
    for e in c["exclusions"] or ["None"]:
        d.add_paragraph(e, style="List Bullet")
    d.add_heading("Clarifications & Qualifications", 2)
    for e in c["clarifications"] or ["None"]:
        d.add_paragraph(e, style="List Bullet")
    d.add_heading("Addenda Acknowledged", 2)
    if c["addenda"]:
        at = d.add_table(rows=1, cols=3)
        at.style = "Table Grid"
        at.rows[0].cells[0].text, at.rows[0].cells[1].text, at.rows[0].cells[2].text = "Addendum", "Date", "Document"
        for a in c["addenda"]:
            row = at.add_row().cells
            row[0].text, row[1].text, row[2].text = str(a["number"]), a.get("date") or "", a["filename"]
    else:
        d.add_paragraph("None received.")
    d.add_heading("Terms", 2)
    for e in c["terms"]:
        d.add_paragraph(e, style="List Bullet")
    d.add_paragraph(f"\nSubmitted by: {c['signature']}")
    d.add_paragraph("Signature: ______________________   Date: ____________")
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def response_schedule_pdf(data: dict, draft: bool) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import landscape, letter
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Table, TableStyle

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=landscape(letter), leftMargin=36, rightMargin=36, topMargin=36, bottomMargin=36)
    ss = getSampleStyleSheet()
    s = [Paragraph(f"Response Schedule - {data['project']}", ss["Title"]),
         Paragraph(f"<font color='#C00000'><b>This is a numbered response schedule keyed to the GC's form "
                   f"'{data['form_filename']}'. The GC's original form still requires completion.</b></font>", ss["Normal"])]
    rows = [["GC ref", "Source", "GC wording", "Response", "Amount", "Notes"]]
    for r in data["rows"]:
        rows.append([r["row_key"], r["source"], Paragraph(r["original_text"][:300], ss["BodyText"]), r["answer"] or "(pending)",
                     _money(r["amount"]) if r["amount"] is not None else "", Paragraph(r["note"] or "", ss["BodyText"])])
    t = Table(rows, colWidths=[45, 80, 300, 80, 70, 150], repeatRows=1)
    t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.4, colors.grey), ("FONT", (0, 0), (-1, 0), "Helvetica-Bold"),
                           ("VALIGN", (0, 0), (-1, -1), "TOP")]))
    s.append(t)
    deco = _draft_canvas(draft)
    doc.build(s, onFirstPage=deco, onLaterPages=deco)
    return buf.getvalue()


def markup_pdf(original: bytes, pages: dict[int, list[dict]], draft: bool, title: str) -> bytes:
    """Overlay takeoff geometry on the original sheets. ``pages`` maps page index
    to shapes {type, points, label, color, deduct}."""
    from pypdf import PdfReader, PdfWriter
    from reportlab.pdfgen import canvas as rl_canvas

    reader = PdfReader(io.BytesIO(original))
    writer = PdfWriter()
    for idx, shapes in sorted(pages.items()):
        writer.add_page(reader.pages[idx])
        page = writer.pages[-1]
        w, h = float(page.mediabox.right), float(page.mediabox.top)
        rot = int(page.get("/Rotate", 0) or 0) % 360
        box = page.cropbox
        cl, cb, W0, H0 = float(box.left), float(box.bottom), float(box.width), float(box.height)
        from ..ingest.readers import display_to_user

        def to_user(x, y):
            ux, uy = display_to_user(x, y, rot, W0, H0)
            return ux + cl, uy + cb
        ob = io.BytesIO()
        cv = rl_canvas.Canvas(ob, pagesize=(w, h))
        palette = {"siding": (0.1, 0.45, 0.85), "trim": (0.9, 0.45, 0.05), "opening": (0.85, 0.1, 0.1)}
        for sh in shapes:
            r, g, b = palette.get(sh["category"], (0.3, 0.6, 0.3))
            cv.setStrokeColorRGB(r, g, b)
            cv.setFillColorRGB(r, g, b, alpha=0.18 if not sh["deduct"] else 0.35)
            cv.setLineWidth(1.6)
            pts = [to_user(x, y) for x, y in sh["points"]]
            if sh["type"] == "area" and len(pts) >= 3:
                path = cv.beginPath()
                path.moveTo(*pts[0])
                for p in pts[1:]:
                    path.lineTo(*p)
                path.close()
                cv.drawPath(path, stroke=1, fill=1)
            elif sh["type"] == "linear":
                for a, b2 in zip(pts, pts[1:]):
                    cv.line(*a, *b2)
            else:
                for p in pts:
                    cv.circle(p[0], p[1], 4, stroke=1, fill=1)
            cv.setFillColorRGB(r * 0.6, g * 0.6, b * 0.6, alpha=1)
            cv.setFont("Helvetica-Bold", 7)
            cx = sum(p[0] for p in pts) / len(pts)
            cy = sum(p[1] for p in pts) / len(pts)
            cv.drawCentredString(cx, cy, sh["label"][:40])
        cv.setFont("Helvetica-Bold", 9)
        cv.setFillColorRGB(0.8, 0, 0)
        tx, ty = to_user(20, 14)
        cv.saveState()
        cv.translate(tx, ty)
        cv.rotate(-rot)
        cv.drawString(0, 0, (DRAFT + " | " if draft else "") + f"Takeoff markup - {title}")
        cv.restoreState()
        cv.save()
        page.merge_page(PdfReader(io.BytesIO(ob.getvalue())).pages[0])
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()
