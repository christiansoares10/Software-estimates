"""Generate the FICTIONAL sample bid package used by the demo and acceptance test.

Everything here is invented: Larkspur Commons Building B, Northfield Builders,
and every name, address and date. Geometry is drawn at 1/8" = 1'-0" (9 pt per
foot) so takeoff measurements are exact and checkable:

  North & South elevations 60' x 20' = 1,200 SF gross each, 10 windows 5'x6' each
  East & West elevations   40' x 20' =   800 SF gross each,  5 windows 5'x8' each
  Net siding = 2 x (1200-300) + 2 x (800-200) = 3,000 SF
  Trim = 4 corners x 20' + frieze N 60' + frieze S 60' + band E 40' = 240 LF

Run:  python sample/generate_sample.py
"""
from __future__ import annotations

import io
from pathlib import Path

from PIL import Image, ImageDraw
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas

OUT = Path(__file__).resolve().parent / "files"
W, H = 1224, 792  # 17 x 11 in, landscape
FT = 9.0  # points per foot at 1/8" = 1'-0"
PROJECT = "LARKSPUR COMMONS BLDG B (FICTIONAL SAMPLE)"

# --- geometry shared with the demo script/tests (top-left origin, PDF points)
NORTH = (100, 120)
SOUTH = (100, 440)
EAST = (100, 120)
WEST = (100, 440)
NS_WIN_FT = [(5, 3), (16, 3), (27, 3), (38, 3), (49, 3), (5, 13), (16, 13), (27, 13), (38, 13), (49, 13)]  # (x ft, y ft from top)
EW_WIN_FT = [(5, 1), (17.5, 1), (30, 1), (10, 11), (25, 11)]


def _tl(c, x, y, text, size=9, bold=False):
    c.setFont("Helvetica-Bold" if bold else "Helvetica", size)
    c.drawString(x, H - y, text)


def _rect(c, x0, y0, w, h, lw=1.2, fill=None):
    c.setLineWidth(lw)
    if fill:
        c.setFillColorRGB(*fill)
    c.rect(x0, H - y0 - h, w, h, stroke=1, fill=1 if fill else 0)
    c.setFillColorRGB(0, 0, 0)


def _line(c, x0, y0, x1, y1, lw=0.8):
    c.setLineWidth(lw)
    c.line(x0, H - y0, x1, H - y1)


def title_block(c, sheet, title, rev="0", date="2026-10-30", scale='1/8" = 1\'-0"', extra=None):
    _rect(c, 880, 640, 330, 140, lw=1.5)
    _tl(c, 890, 660, "NORTHFIELD BUILDERS (FICTIONAL GC) - BID SET", 8)
    _tl(c, 890, 676, f"PROJECT: {PROJECT}", 8)
    _tl(c, 890, 696, f"TITLE: {title}", 9, True)
    _tl(c, 890, 714, f"SCALE: {scale}", 9)
    _tl(c, 890, 730, f"REV: {rev}", 9)
    _tl(c, 990, 730, f"DATE: {date}", 9)
    if extra:
        _tl(c, 890, 746, extra, 8)
    _tl(c, 890, 772, f"SHEET NO: {sheet}", 14, True)
    _rect(c, 12, 12, W - 24, H - 24, lw=2)


def dim(c, x0, x1, y, label):
    _line(c, x0, y, x1, y, 0.6)
    _line(c, x0, y - 5, x0, y + 5, 0.6)
    _line(c, x1, y - 5, x1, y + 5, 0.6)
    c.setFont("Helvetica", 8)
    c.drawCentredString((x0 + x1) / 2, H - y - 10, label)


def vdim(c, x, y0, y1, label):
    _line(c, x, y0, x, y1, 0.6)
    _line(c, x - 5, y0, x + 5, y0, 0.6)
    _line(c, x - 5, y1, x + 5, y1, 0.6)
    c.setFont("Helvetica", 8)
    c.drawString(x + 6, H - (y0 + y1) / 2, label)


def elevation(c, origin, length_ft, wins, win_w, win_h, name, frieze=False, band=False):
    x0, y0 = origin
    _rect(c, x0, y0, length_ft * FT, 20 * FT, lw=1.6)
    for wx, wy in wins:
        _rect(c, x0 + wx * FT, y0 + wy * FT, win_w * FT, win_h * FT, lw=0.9, fill=(0.88, 0.93, 1.0))
    # siding hatch lines (lap siding pattern) - drawn as short strokes so they are not closed rectangles
    for k in range(1, 20, 2):
        _line(c, x0 + 2, y0 + k * FT, x0 + 30, y0 + k * FT, 0.2)
    _tl(c, x0 + length_ft * FT / 2 - 12, y0 + 9 * FT, "FIN-1", 9, True)
    _tl(c, x0 + 4, y0 - 6, "TR-1 CORNER BD", 7)
    if frieze:
        _tl(c, x0 + length_ft * FT / 2 - 30, y0 - 6, "TR-1 FRIEZE BD", 7)
    if band:
        _tl(c, x0 + length_ft * FT / 2 - 30, y0 + 10 * FT - 3, "TR-1 BAND BD", 7)
    dim(c, x0, x0 + length_ft * FT, y0 + 20 * FT + 20, f"{length_ft}'-0\"")
    vdim(c, x0 + length_ft * FT + 20, y0, y0 + 20 * FT, "20'-0\"")
    _tl(c, x0, y0 + 20 * FT + 46, f"{name}   SCALE: 1/8\" = 1'-0\"", 10, True)


def scanned_page_png() -> bytes:
    img = Image.new("L", (1700, 1100), 245)
    d = ImageDraw.Draw(img)
    d.rectangle([40, 40, 1660, 1060], outline=30, width=4)
    d.rectangle([300, 250, 900, 700], outline=40, width=3)
    d.text((320, 270), "TYPICAL WINDOW JAMB DETAIL (SCANNED)", fill=20)
    d.text((1250, 1000), "SHEET NO: A-501", fill=10)
    d.text((1250, 960), "TITLE: TYPICAL DETAILS", fill=10)
    for i in range(0, 1100, 7):  # scanner noise
        d.point((i * 13 % 1700, i), fill=120)
    b = io.BytesIO()
    img.save(b, "PNG")
    return b.getvalue()


def drawings(path, a402_only_rev1=False):
    c = canvas.Canvas(str(path), pagesize=(W, H))
    if a402_only_rev1:
        a402(c, rev="1", date="2026-11-18", note="ISSUED WITH ADDENDUM NO. 1 - REVISED DETAIL 5")
        c.save()
        return
    # A-001
    _tl(c, 80, 100, "LARKSPUR COMMONS - BUILDING B", 26, True)
    _tl(c, 80, 130, "FICTIONAL SAMPLE PROJECT FOR SOFTWARE DEMONSTRATION. NOT A REAL BUILDING.", 11)
    _tl(c, 80, 180, "SHEET INDEX", 12, True)
    for i, (s, t) in enumerate([("A-001", "COVER & SHEET INDEX"), ("A-201", "EXTERIOR ELEVATIONS - NORTH & SOUTH"),
                                ("A-202", "EXTERIOR ELEVATIONS - EAST & WEST"), ("A-402", "WALL SECTIONS & DETAILS"),
                                ("A-501", "TYPICAL DETAILS"), ("A-601", "EXTERIOR FINISH SCHEDULE")]):
        _tl(c, 90, 205 + i * 18, f"{s}    {t}", 10)
    title_block(c, "A-001", "COVER & SHEET INDEX", scale="NOT TO SCALE")
    c.showPage()
    # A-201
    elevation(c, NORTH, 60, NS_WIN_FT, 5, 6, "1  NORTH ELEVATION", frieze=True)
    elevation(c, SOUTH, 60, NS_WIN_FT, 5, 6, "2  SOUTH ELEVATION", frieze=True)
    _tl(c, 760, 140, "NOTES:", 9, True)
    _tl(c, 760, 156, "1. SEE A-601 FOR FINISH SCHEDULE (FIN-1, TR-1).", 8)
    _tl(c, 760, 170, "2. CORNER BOARDS OCCUR AT ALL FOUR BUILDING CORNERS.", 8)
    _tl(c, 760, 184, "   EACH CORNER IS SHOWN ON TWO ELEVATIONS.", 8)
    title_block(c, "A-201", "EXTERIOR ELEVATIONS - NORTH & SOUTH")
    c.showPage()
    # A-202
    elevation(c, EAST, 40, EW_WIN_FT, 5, 8, "3  EAST ELEVATION", band=True)
    elevation(c, WEST, 40, EW_WIN_FT, 5, 8, "4  WEST ELEVATION")
    title_block(c, "A-202", "EXTERIOR ELEVATIONS - EAST & WEST")
    c.showPage()
    # A-402 rev 0
    a402(c, rev="0", date="2026-10-30")
    c.showPage()
    # A-501 scanned (image only, no text layer)
    from reportlab.lib.utils import ImageReader
    c.drawImage(ImageReader(io.BytesIO(scanned_page_png())), 0, 0, W, H)
    c.showPage()
    # A-601 finish schedule
    _tl(c, 80, 90, "EXTERIOR FINISH SCHEDULE", 16, True)
    rows = [("TAG", "MATERIAL", "SPEC SECTION", "REMARKS"),
            ("FIN-1", "VINYL LAP SIDING, 7\" EXPOSURE", "07 46 33", "ALL ELEVATIONS"),
            ("TR-1", "CELLULAR PVC TRIM 5/4 x 6", "07 46 33", "CORNERS, FRIEZE, BAND"),
            ("SL-1", "EXTERIOR JOINT SEALANT", "07 92 00", "AT ALL OPENINGS")]
    for i, r in enumerate(rows):
        for j, v in enumerate(r):
            _tl(c, 80 + j * 230, 130 + i * 22, v, 10, i == 0)
    title_block(c, "A-601", "EXTERIOR FINISH SCHEDULE", scale="NOT TO SCALE")
    c.showPage()
    c.save()


def a402(c, rev, date, note=None):
    # two viewports at different scales on one sheet
    _rect(c, 60, 80, 420, 420)
    _tl(c, 70, 100, "5  WINDOW HEAD FLASHING & TRIM", 10, True)
    _tl(c, 70, 114, "SCALE: 1 1/2\" = 1'-0\"", 9)
    _rect(c, 140, 200, 216, 27)  # 2'-0" x 3" at 1-1/2" scale (108 pt/ft)
    _tl(c, 140, 245, "5/4 x 4 HEAD TRIM" if rev == "1" else "1x4 HEAD TRIM", 8)
    _tl(c, 140, 260, "METAL DRIP CAP W/ END DAMS" if rev == "1" else "METAL DRIP CAP", 8)
    _rect(c, 520, 80, 340, 420)
    _tl(c, 530, 100, "3  TYPICAL WALL SECTION", 10, True)
    _tl(c, 530, 114, "SCALE: 3/4\" = 1'-0\"", 9)
    _rect(c, 600, 140, 54, 324)  # 6" x 6'-0" at 3/4" scale (54 pt/ft)
    title_block(c, "A-402", "WALL SECTIONS & DETAILS", rev=rev, date=date, scale="AS NOTED", extra=note)


def simple_pdf(path, pages: list[list[str]], letter_size=True):
    c = canvas.Canvas(str(path), pagesize=letter)
    lw, lh = letter
    for lines in pages:
        y = 60
        for ln in lines:
            bold = ln.startswith("**")
            ln = ln.strip("*")
            c.setFont("Helvetica-Bold" if bold else "Helvetica", 10)
            for chunk in _wrap(ln, 95):
                c.drawString(54, lh - y, chunk)
                y += 14
        c.showPage()
    c.save()


def _wrap(s, n):
    if not s:
        return [""]
    words, out, cur = s.split(), [], ""
    for w in words:
        if len(cur) + len(w) + 1 > n:
            out.append(cur)
            cur = w
        else:
            cur = (cur + " " + w).strip()
    out.append(cur)
    return out


def itb(path):
    simple_pdf(path, [[
        "**INVITATION TO BID",
        "**NORTHFIELD BUILDERS (FICTIONAL GENERAL CONTRACTOR)",
        "Project: Larkspur Commons Building B - FICTIONAL SAMPLE PROJECT",
        "Trade: Exterior Siding and Trim",
        "",
        "Bids are due December 10, 2026 at 2:00 PM local time, by email to the fictional GC estimating department.",
        "",
        "**INSTRUCTIONS TO BIDDERS",
        "1. Bid documents: Drawings A-001 through A-601, Project Manual Sections 07 25 00, 07 46 33 and 07 92 00, the",
        "GC Scope of Work for Siding, and the GC Subcontractor Bid Form.",
        "2. Bidders shall acknowledge receipt of all addenda on the bid form. Bids that fail to acknowledge addenda may be rejected.",
        "3. Order of precedence: Addenda shall govern over the Drawings and Specifications only to the extent an addendum",
        "expressly deletes, replaces or supersedes a provision. Where an addendum does not expressly state supersession,",
        "bidders shall submit an RFI. Later issue dates alone do not establish precedence.",
        "4. Bidders shall complete the GC bid form in its original format. Do not alter the form.",
        "5. ALTERNATE NO. 1: Provide rainscreen furring strips behind all lap siding (state ADD amount).",
        "6. Questions shall be submitted in writing no later than December 3, 2026.",
    ]])


def specs(path):
    simple_pdf(path, [
        ["**SECTION 07 46 33 - VINYL SIDING", "PART 1 - GENERAL", "1.1 Work includes vinyl lap siding, cellular PVC trim and accessories.",
         "1.2 Submittals: product data, samples, installation instructions.", "PART 2 - PRODUCTS",
         "2.1 Vinyl lap siding: 0.044 in. thickness, 7 in. exposure, color as selected (FIN-1).",
         "2.2 Trim: cellular PVC, 5/4 x 6 corner boards and frieze; window head trim 1x4 cellular PVC (TR-1).",
         "PART 3 - EXECUTION", "3.1 Install per manufacturer's instructions over weather-resistive barrier by others.",
         "3.2 Provide mockup panel 8 ft x 8 ft for Architect review.", "END OF SECTION"],
        ["**SECTION 07 92 00 - JOINT SEALANTS", "2.1 Exterior sealant at perimeter of all openings in siding (SL-1).",
         "3.1 Install sealant after siding and trim are complete.", "END OF SECTION"],
        ["**SECTION 07 25 00 - WEATHER BARRIERS", "1.1 Weather-resistive barrier furnished and installed by the General Contractor.",
         "END OF SECTION"],
    ])


def addendum1(path):
    simple_pdf(path, [
        ["**ADDENDUM NO. 1", "Project: Larkspur Commons Building B (FICTIONAL SAMPLE)", "Date: November 18, 2026",
         "This addendum forms part of the bid documents. Bidders shall acknowledge receipt on the bid form.", "",
         "ITEM 1-1: Specifications: Delete Section 07 46 33 - Vinyl Siding in its entirety and substitute Section 07 46 46 -",
         "Fiber Cement Siding (attached). Siding areas and layout on the drawings are unchanged.",
         "ITEM 1-2: Drawings: Detail 5/A-402 (window head flashing and trim) is revised. See attached revised sheet A-402.",
         "ITEM 1-3: Clarification: Trim at window heads shall be 5/4 x 4 cellular PVC. Refer to Section 07 46 46.",
         "ITEM 1-4: Roofing: Roof membrane shall be 60 mil TPO. No change to roofing scope boundaries.",
         "END OF ADDENDUM"],
        ["**SECTION 07 46 46 - FIBER CEMENT SIDING", "PART 1 - GENERAL",
         "1.1 Work includes fiber cement lap siding, fiber cement trim and accessories.",
         "PART 2 - PRODUCTS", "2.1 Fiber cement lap siding: 5/16 in. thick, 7 in. exposure, factory primed (FIN-1).",
         "2.2 Window head trim: 1x4 fiber cement trim with metal drip cap.",
         "2.3 Fasteners: corrosion-resistant siding nails per manufacturer.",
         "PART 3 - EXECUTION", "3.1 Install per manufacturer's instructions; blind nail, maintain 1/8 in. butt joint gaps.",
         "END OF SECTION"],
    ])


def addendum2(path):
    simple_pdf(path, [[
        "**ADDENDUM NO. 2", "Project: Larkspur Commons Building B (FICTIONAL SAMPLE)", "Date: November 24, 2026",
        "This addendum forms part of the bid documents. Bidders shall acknowledge receipt on the bid form.", "",
        "ITEM 2-1: Bid date: The bid due date is changed. Bids are now due December 17, 2026 at 2:00 PM local time.",
        "ITEM 2-2: Bid Form: The Subcontractor Bid Form is replaced in its entirety by the attached Bid Form Rev 1, which adds a",
        "breakout for lift and access equipment. Bids on the superseded form will not be accepted.",
        "ITEM 2-3: The siding subcontractor shall carry all aerial lifts required for the exterior siding work.",
        "END OF ADDENDUM",
    ]])


def bid_form(path, rev1=False):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.worksheet.datavalidation import DataValidation

    wb = Workbook()
    ws = wb.active
    ws.title = "Bid Form"
    ws.merge_cells("A1:E1")
    ws["A1"] = "NORTHFIELD BUILDERS (FICTIONAL) - SUBCONTRACTOR BID FORM"
    ws["A1"].font = Font(bold=True, size=14)
    ws["A1"].alignment = Alignment(horizontal="center")
    ws.merge_cells("A2:E2")
    ws["A2"] = "Project: Larkspur Commons Building B (FICTIONAL SAMPLE)   Trade: Siding & Exterior Trim" + \
               ("   - BID FORM REV 1 issued with Addendum No. 2" if rev1 else "")
    ws["A3"] = "Bidder:"
    ws.merge_cells("B3:E3")
    hdr = ["Item", "Description", "Response (Yes/No)", "Amount ($)", "Comments / Qualifications"]
    thin = Side(style="thin", color="888888")
    for i, h in enumerate(hdr, 1):
        cell = ws.cell(5, i, h)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="44546A")
        cell.alignment = Alignment(wrap_text=True)
    rows = [("1", "Base Bid - Lump sum for all work of this trade", None),
            ("2", "Furnish and install siding, trim, sealants, and access equipment", "yn"),
            ("3", "Include all lifts, staging and hoisting required for the work", "yn")]
    if rev1:
        rows.append(("3a", "Breakout: lift and access equipment (included in Base Bid)", None))
    rows += [("4", "Daily cleanup and removal of debris to GC dumpster", "yn"),
             ("5", "Provide mockup panel as specified", "yn"),
             ("6", "Include submittals and samples as specified", "yn"),
             ("7", "Alternate No. 1 - Rainscreen furring strips behind siding (ADD)", None),
             ("8", "Acknowledge receipt of Addenda No. 1 and No. 2" if rev1 else "Acknowledge receipt of all addenda", "yn")]
    dv = DataValidation(type="list", formula1='"Yes,No"', allow_blank=True)
    ws.add_data_validation(dv)
    r = 6
    base_row = alt_row = None
    for key, desc, kind in rows:
        ws.cell(r, 1, key)
        ws.cell(r, 2, desc).alignment = Alignment(wrap_text=True)
        if kind == "yn":
            dv.add(f"C{r}")
            ws.cell(r, 4).fill = PatternFill("solid", fgColor="D9D9D9")
        else:
            ws.cell(r, 3).fill = PatternFill("solid", fgColor="D9D9D9")
            ws.cell(r, 4).number_format = '"$"#,##0'
        if key == "1":
            base_row = r
        if key == "7":
            alt_row = r
        for col in range(1, 6):
            ws.cell(r, col).border = Border(top=thin, bottom=thin, left=thin, right=thin)
        r += 1
    r += 1
    ws.cell(r, 2, "Total of Base Bid + Alternate No. 1 (reference only)").font = Font(bold=True)
    ws.cell(r, 4, f"=D{base_row}+D{alt_row}").number_format = '"$"#,##0'
    ws.cell(r + 1, 2, "Number of Yes responses")
    ws.cell(r + 1, 4, f'=COUNTIF(C6:C{r - 2},"Yes")')
    ws.column_dimensions["A"].width = 7
    ws.column_dimensions["B"].width = 60
    ws.column_dimensions["C"].width = 18
    ws.column_dimensions["D"].width = 16
    ws.column_dimensions["E"].width = 45
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth = 1
    ws.print_area = f"A1:E{r + 1}"
    ws.print_title_rows = "5:5"
    wb.save(path)


def scope_docx(path):
    import docx

    d = docx.Document()
    d.add_heading("SCOPE OF WORK - EXTERIOR SIDING AND TRIM", 0)
    d.add_paragraph("Northfield Builders (fictional GC) - Larkspur Commons Building B (FICTIONAL SAMPLE PROJECT)")
    clauses = [
        ("1.", "Subcontractor shall perform the work of Sections 07 46 33 and 07 92 00 as shown on the drawings."),
        ("2.", "Furnish and install siding, trim, sealants, and access equipment as required for a complete installation."),
        ("3.", "Provide all lifts, staging and hoisting required for the work."),
        ("4.", "Provide full-time foreman supervision on site while work is in progress."),
        ("5.", "Daily cleanup of siding debris to GC-provided dumpster."),
        ("6.", "Protection of adjacent windows and finishes from damage caused by this work."),
        ("7.", "Provide mockup panel at a location selected by the Architect."),
        ("8.", "Submittals: product data and samples per the specifications."),
        ("9.", "Weather-resistive barrier is installed by others (Section 07 25 00 by GC); siding subcontractor shall coordinate."),
        ("10.", "Roofing membrane is by the roofing contractor."),
    ]
    for n, t in clauses:
        d.add_paragraph(f"{n} {t}")
    d.add_paragraph("a. Subcontractor shall maintain manufacturer-required clearances at the base of the wall.")
    d.save(path)


FORM_ROWS = [("1", "Base Bid - Lump sum for all work of this trade", "amt"),
             ("2", "Furnish and install siding, trim, sealants, and access equipment", "yn"),
             ("3", "Include all lifts, staging and hoisting required for the work", "yn"),
             ("4", "Acknowledge receipt of all addenda", "yn"),
             ("5", "Alternate No. 1 - Rainscreen furring strips behind siding (ADD)", "amt")]


def bid_form_docx(path):
    """GC bid form as a Word table with printed check boxes."""
    import docx

    d = docx.Document()
    d.add_heading("SUBCONTRACTOR BID FORM - SIDING (WORD FORMAT)", 1)
    d.add_paragraph("Northfield Builders (fictional GC) - Larkspur Commons Building B (FICTIONAL SAMPLE)")
    t = d.add_table(rows=1, cols=5)
    t.style = "Table Grid"
    for c, v in zip(t.rows[0].cells, ["Item", "Description", "Response", "Amount ($)", "Comments"]):
        c.text = v
    for key, desc, kind in FORM_ROWS:
        cells = t.add_row().cells
        cells[0].text, cells[1].text = key, desc
        cells[2].text = "☐ Yes   ☐ No" if kind == "yn" else "-"
    d.add_paragraph("Signature: ____________________")
    d.save(path)


def bid_form_pdf(path, fillable=True):
    """GC bid form as a PDF; fillable (AcroForm) or flat."""
    c = canvas.Canvas(str(path), pagesize=letter)
    lw, lh = letter
    c.setFont("Helvetica-Bold", 13)
    c.drawString(54, lh - 60, "SUBCONTRACTOR BID FORM - SIDING" + (" (FILLABLE)" if fillable else ""))
    c.setFont("Helvetica", 9)
    c.drawString(54, lh - 76, "Northfield Builders (fictional GC) - Larkspur Commons Building B (FICTIONAL SAMPLE)")
    y = lh - 120
    for key, desc, kind in FORM_ROWS:
        c.setFont("Helvetica", 9)
        c.drawString(54, y, f"{key}. {desc}")
        if fillable:
            if kind == "yn":
                c.acroForm.choice(name=f"item{key}_response", options=[" ", "Yes", "No"], value=" ", fieldFlags="combo", x=400, y=y - 4, width=60, height=14, fontSize=8)
            else:
                c.acroForm.textfield(name=f"item{key}_amount", x=400, y=y - 4, width=80, height=14, fontSize=8, borderWidth=1)
            c.acroForm.textfield(name=f"item{key}_comments", x=486, y=y - 4, width=90, height=14, fontSize=7, borderWidth=1)
        else:
            c.drawString(400, y, "Yes / No ____" if kind == "yn" else "$ __________")
        y -= 28
    c.drawString(54, y - 20, "Signature: ____________________")
    c.save()


def finish_scope_sheet(path):
    """FICTIONAL finish-carpentry scope sheet in a common GC layout: no item
    numbers, bold section titles, an Included (Y/N) column and a Cost column."""
    from openpyxl import Workbook
    from openpyxl.styles import Font
    from openpyxl.worksheet.datavalidation import DataValidation

    wb = Workbook()
    ws = wb.active
    ws.title = "Scope"
    ws["A1"] = "LARKSPUR COMMONS BLDG B (FICTIONAL) - FINISH CARPENTRY SCOPE SHEET"
    ws["A1"].font = Font(bold=True, size=13)
    for i, h in enumerate(["Scope Item", "Included (Y/N)", "Cost", "Notes"], 1):
        ws.cell(3, i, h).font = Font(bold=True)
    dv = DataValidation(type="list", formula1='"Y,N"', allow_blank=True)
    ws.add_data_validation(dv)
    rows = [("TRIM", None), ("Furnish and install base and casing", "yn"), ("Install crown at units", "yn"),
            ("DOORS", None), ("Install owner-furnished prehung doors", "yn"), ("Install door hardware", "yn"),
            ("CLOSETS", None), ("Closet shelf and rod", "yn"), ("GENERAL", None), ("Daily cleanup", "yn"),
            ("Lump sum base bid", "amt")]
    r = 4
    for text, kind in rows:
        c = ws.cell(r, 1, text)
        if kind is None:
            c.font = Font(bold=True)
        elif kind == "yn":
            dv.add(f"B{r}")
        r += 1
    ws.column_dimensions["A"].width = 50
    wb.save(path)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    itb(OUT / "01_Invitation_to_Bid_and_Instructions.pdf")
    drawings(OUT / "02_Drawings_Bid_Set.pdf")
    specs(OUT / "03_Project_Manual_Specifications.pdf")
    scope_docx(OUT / "04_GC_Scope_of_Work_Siding.docx")
    bid_form(OUT / "05_GC_Bid_Form_Siding.xlsx")
    addendum1(OUT / "06_Addendum_01.pdf")
    drawings(OUT / "07_A-402_Rev1_Addendum1_Attachment.pdf", a402_only_rev1=True)
    addendum2(OUT / "08_Addendum_02.pdf")
    bid_form(OUT / "09_GC_Bid_Form_Rev1_Addendum_02.xlsx", rev1=True)
    bid_form_docx(OUT / "10_Alt_GC_Bid_Form_Word.docx")
    bid_form_pdf(OUT / "11_Alt_GC_Bid_Form_Fillable.pdf", fillable=True)
    bid_form_pdf(OUT / "12_Alt_GC_Bid_Form_Flat.pdf", fillable=False)
    finish_scope_sheet(OUT / "13_Finish_Carpentry_Scope_Sheet.xlsx")
    print(f"Wrote fictional sample package to {OUT}")


if __name__ == "__main__":
    main()
