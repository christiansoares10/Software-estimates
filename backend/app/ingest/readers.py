"""File readers. Each returns plain data with locations so every extracted
string can be traced back to a page/bbox, sheet/cell or paragraph/table row."""
from __future__ import annotations

import io
import os
import re
import subprocess
import tempfile
import zipfile

SUPPORTED = {
    ".pdf": "pdf",
    ".xlsx": "xlsx",
    ".xlsm": "xlsx",
    ".docx": "docx",
}

UNSUPPORTED_HELP = {
    ".xls": "Legacy .xls workbooks are not supported in this release. Open in Excel and save as .xlsx, then upload.",
    ".doc": "Legacy .doc files are not supported in this release. Save as .docx, then upload.",
    ".dwg": "CAD-native drawings are not supported yet. Ask the GC for PDF sheets or plot to PDF.",
    ".dxf": "CAD-native drawings are not supported yet. Plot to PDF and upload.",
    ".zip": "Upload the files inside the archive individually (PDF, XLSX or DOCX).",
    ".jpg": "Images are not supported as standalone uploads. Combine scans into a PDF and upload.",
    ".jpeg": "Images are not supported as standalone uploads. Combine scans into a PDF and upload.",
    ".png": "Images are not supported as standalone uploads. Combine scans into a PDF and upload.",
    ".tif": "TIFF scans are not supported directly. Convert to PDF and upload.",
    ".tiff": "TIFF scans are not supported directly. Convert to PDF and upload.",
    ".csv": "CSV files carry no layout. Upload the GC's original .xlsx bid form instead.",
}


def detect_kind(filename: str, data: bytes) -> tuple[str | None, str | None]:
    ext = os.path.splitext(filename.lower())[1]
    if ext in SUPPORTED:
        kind = SUPPORTED[ext]
        if kind == "pdf" and not data.startswith(b"%PDF"):
            return None, "File has a .pdf extension but is not a PDF."
        if kind in ("xlsx", "docx") and not zipfile.is_zipfile(io.BytesIO(data)):
            return None, f"File has a .{ext[1:]} extension but is not a valid Office Open XML file."
        return kind, None
    return None, UNSUPPORTED_HELP.get(ext, f"File type '{ext or 'none'}' is not supported. Supported: PDF, XLSX, DOCX.")


# --------------------------------------------------------------------------- PDF
def lines_from_words(words: list[dict]) -> list[dict]:
    """Group words into visual lines with a bounding box."""
    rows: list[list[dict]] = []
    for w in sorted(words, key=lambda w: (round(w["top"] / 3), w["x0"])):
        if rows and abs(rows[-1][0]["top"] - w["top"]) < 3 and w["x0"] - rows[-1][-1]["x1"] < 40:
            rows[-1].append(w)
        else:
            rows.append([w])
    out = []
    for r in rows:
        out.append({
            "text": " ".join(w["t"] for w in r),
            "bbox": [min(w["x0"] for w in r), min(w["top"] for w in r), max(w["x1"] for w in r), max(w["bottom"] for w in r)],
        })
    out.sort(key=lambda l: (l["bbox"][1], l["bbox"][0]))
    return out


def read_pdf(data: bytes) -> list[dict]:
    import pdfplumber

    pages = []
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        for i, p in enumerate(pdf.pages):
            try:
                words = [
                    {"t": w["text"], "x0": round(w["x0"], 2), "top": round(w["top"], 2),
                     "x1": round(w["x1"], 2), "bottom": round(w["bottom"], 2)}
                    for w in p.extract_words(keep_blank_chars=False, use_text_flow=False)
                ]
                text = p.extract_text() or ""
                rects = [
                    [round(r["x0"], 2), round(r["top"], 2), round(r["x1"], 2), round(r["bottom"], 2)]
                    for r in p.rects if (r["x1"] - r["x0"]) > 12 and (r["bottom"] - r["top"]) > 12
                ]
                n_chars, n_images = len(p.chars), len(p.images)
                error = None
            except Exception as e:  # noqa: BLE001 - one bad page must not sink the document
                words, text, rects, n_chars, n_images, error = [], "", [], 0, 0, str(e)
            pages.append({
                "index": i, "width": float(p.width), "height": float(p.height), "words": words, "text": text,
                "rects": rects, "is_scanned": n_chars < 15 and n_images > 0, "error": error,
                "no_text": n_chars < 15,
            })
    return pages


def render_pdf_page(data: bytes, index: int, scale: float) -> bytes:
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(data)
    try:
        img = pdf[index].render(scale=scale).to_pil()
        buf = io.BytesIO()
        img.save(buf, format="PNG", optimize=True)
        return buf.getvalue()
    finally:
        pdf.close()


def ocr_png(png: bytes, scale: float, cmd: str = "tesseract") -> list[dict]:
    """Run tesseract (if installed) and return words in PDF point coordinates."""
    with tempfile.TemporaryDirectory() as d:
        src = os.path.join(d, "p.png")
        open(src, "wb").write(png)
        out = subprocess.run([cmd, src, "stdout", "tsv"], capture_output=True, text=True, timeout=180)
        if out.returncode != 0:
            raise RuntimeError(out.stderr[:300])
    words = []
    for line in out.stdout.splitlines()[1:]:
        f = line.split("\t")
        if len(f) == 12 and f[11].strip() and float(f[10]) > 30:
            x, y, w, h = (int(v) / scale for v in f[6:10])
            words.append({"t": f[11], "x0": x, "top": y, "x1": x + w, "bottom": y + h, "conf": float(f[10])})
    return words


# --------------------------------------------------------------------------- XLSX
def read_xlsx(data: bytes) -> list[dict]:
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(data), data_only=False)
    sheets = []
    for si, ws in enumerate(wb.worksheets):
        cells = []
        for row in ws.iter_rows():
            for c in row:
                if c.value is not None and str(c.value).strip() != "":
                    cells.append({"cell": c.coordinate, "row": c.row, "col": c.column, "value": str(c.value),
                                  "is_formula": isinstance(c.value, str) and c.value.startswith("="),
                                  "locked": bool(c.protection.locked)})
        validations = []
        for dv in ws.data_validations.dataValidation:
            choices = []
            if dv.type == "list" and dv.formula1:
                f = dv.formula1.strip('"')
                if not f.startswith("=") and "!" not in f and "$" not in f:
                    choices = [x.strip() for x in f.split(",")]
            validations.append({"ranges": str(dv.sqref), "type": dv.type, "choices": choices})
        sheets.append({
            "index": si, "name": ws.title, "cells": cells, "validations": validations,
            "merged": [str(m) for m in ws.merged_cells.ranges], "protected": bool(ws.protection.sheet),
            "text": "\n".join(c["value"] for c in cells if not c["is_formula"]),
            "max_row": ws.max_row, "max_col": ws.max_column,
        })
    return sheets


# --------------------------------------------------------------------------- DOCX
def read_docx(data: bytes) -> dict:
    import docx

    d = docx.Document(io.BytesIO(data))
    paragraphs = [{"index": i, "text": p.text, "style": p.style.name if p.style is not None else ""}
                  for i, p in enumerate(d.paragraphs)]
    tables = []
    for ti, t in enumerate(d.tables):
        rows = []
        for ri, r in enumerate(t.rows):
            rows.append({"index": ri, "cells": [c.text for c in r.cells]})
        tables.append({"index": ti, "rows": rows})
    text = "\n".join(p["text"] for p in paragraphs)
    for t in tables:
        text += "\n" + "\n".join(" | ".join(r["cells"]) for r in t["rows"])
    return {"paragraphs": paragraphs, "tables": tables, "text": text}


# --------------------------------------------------------------------------- title block
SHEET_RE = r"[A-Z]{1,2}-?\d{1,3}(?:\.\d{1,2})?"


def parse_title_block(text: str, words: list[dict], width: float, height: float) -> dict:
    out = {"sheet_number": None, "sheet_title": None, "revision": None, "issue_date": None,
           "scale_text": None, "confidence": "low"}
    m = re.search(rf"SHEET\s*(?:NO\.?|NUMBER|#)?\s*[:]\s*({SHEET_RE})\b", text, re.I)
    if m:
        out["sheet_number"], out["confidence"] = m.group(1).upper(), "high"
    else:
        # fallback: sheet-number-shaped tokens in the bottom-right corner
        cands = [w for w in words if re.fullmatch(SHEET_RE, w["t"]) and w["x0"] > width * 0.7 and w["top"] > height * 0.7]
        if cands:
            big = max(cands, key=lambda w: w["bottom"] - w["top"])
            out["sheet_number"], out["confidence"] = big["t"], "medium"
    m = re.search(r"(?:SHEET\s+)?TITLE\s*:\s*(.+)", text, re.I)
    if m:
        out["sheet_title"] = m.group(1).strip()[:200]
    m = re.search(r"\bREV(?:ISION)?\.?\s*(?:NO\.?)?\s*:\s*([A-Za-z0-9]+)", text, re.I)
    if m:
        out["revision"] = m.group(1)
    m = re.search(r"\b(?:ISSUE\s*DATE|DATE|ISSUED)\s*:\s*(\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{2,4})", text, re.I)
    if m:
        out["issue_date"] = m.group(1)
    scales = []
    for m in re.finditer(r"SCALE\s*:\s*(.+?)(?=\s+SCALE\s*:|\s{3,}|\n|$)", text, re.I):
        s = re.sub(r"\s+", " ", m.group(1).strip())[:40]
        if s.upper() not in ("AS NOTED", "AS SHOWN") and s not in scales:
            scales.append(s)
    if len(scales) == 1:
        out["scale_text"] = scales[0]
    elif len(scales) > 1:
        out["scale_text"] = "MULTIPLE SCALES: " + "; ".join(scales)
    elif re.search(r"\b(NOT TO SCALE|N\.?T\.?S\.?)\b", text):
        out["scale_text"] = "NOT TO SCALE"
    return out


def feet_per_point_from_scale(scale_text: str | None) -> float | None:
    """Architectural scale like 1/8" = 1'-0"  -> feet per PDF point (1pt = 1/72 in)."""
    if not scale_text or re.search(r"NOT TO SCALE|N\.?T\.?S|MULTIPLE", scale_text, re.I):
        return None
    m = re.search(r"(?:(\d+)\s+)?(\d+)\s*/\s*(\d+)\s*\"?\s*=\s*1'\s*-?\s*0?\"?", scale_text)
    if m:
        inches_per_foot = int(m.group(1) or 0) + int(m.group(2)) / int(m.group(3))
        return 1.0 / (inches_per_foot * 72.0)
    m = re.search(r"(\d+(?:\.\d+)?)\s*\"\s*=\s*1'", scale_text)
    if m:
        return 1.0 / (float(m.group(1)) * 72.0)
    m = re.search(r"1\s*\"\s*=\s*(\d+)\s*'", scale_text)
    if m:
        return int(m.group(1)) / 72.0
    return None


# --------------------------------------------------------------------------- fillable PDF forms
def read_pdf_fields(data: bytes) -> list[dict]:
    """AcroForm widgets with page, bbox (top-left origin, points), type and options."""
    from pypdf import PdfReader
    from pypdf.generic import NameObject

    reader = PdfReader(io.BytesIO(data))
    if "/AcroForm" not in reader.trailer["/Root"]:
        return []
    out = []
    for pi, page in enumerate(reader.pages):
        h = float(page.mediabox.height)
        for a in page.get("/Annots") or []:
            w = a.get_object()
            if w.get("/Subtype") != "/Widget":
                continue
            field = w if "/T" in w else w.get("/Parent", w).get_object()
            name = field.get("/T")
            if not name:
                continue
            ft = field.get("/FT") or w.get("/FT")
            x0, y0, x1, y1 = (float(v) for v in w["/Rect"])
            opts = []
            if ft == "/Ch":
                for o in field.get("/Opt") or []:
                    o = o.get_object() if hasattr(o, "get_object") else o
                    opts.append(str(o[1] if isinstance(o, list) else o))
            elif ft == "/Btn":
                ap = (w.get("/AP") or {}).get("/N") or {}
                opts = [str(k)[1:] for k in ap.keys() if k != NameObject("/Off")]
            out.append({"name": str(name), "type": {"/Tx": "text", "/Ch": "choice", "/Btn": "button"}.get(ft, "text"),
                        "options": [o for o in opts if o.strip()], "page": pi,
                        "bbox": [round(x0, 2), round(h - y1, 2), round(x1, 2), round(h - y0, 2)],
                        "value": str(field.get("/V") or "")})
    return out


# --------------------------------------------------------------------------- fast, page-at-a-time PDF reading
def _to_display(x, y, rot, W0, H0):
    """Unrotated user space (origin bottom-left) -> displayed page space (origin
    top-left, as rendered and as shown in the viewer)."""
    if rot == 90:
        return y, x
    if rot == 180:
        return W0 - x, y
    if rot == 270:
        return H0 - y, W0 - x
    return x, H0 - y


def display_to_user(x, y, rot, W0, H0):
    """Inverse of _to_display: used to draw markups onto the original sheet."""
    if rot == 90:
        return y, x
    if rot == 180:
        return W0 - x, y
    if rot == 270:
        return W0 - y, H0 - x
    return x, H0 - y


def pdf_page_count(path) -> int:
    import pypdfium2 as pdfium
    pdf = pdfium.PdfDocument(str(path))
    try:
        return len(pdf)
    finally:
        pdf.close()


def iter_pdf_pages(path):
    """Yield one page at a time using PDFium (C library): words with boxes in
    displayed coordinates, text, scanned-page detection. Fast enough for
    multi-hundred-page drawing sets; nothing is rendered here."""
    import pypdfium2 as pdfium
    import pypdfium2.raw as pdfium_c

    pdf = pdfium.PdfDocument(str(path))
    try:
        for i in range(len(pdf)):
            try:
                page = pdf[i]
                rot = page.get_rotation() % 360
                l, b, r, t = page.get_cropbox()
                W0, H0 = r - l, t - b
                W, H = (H0, W0) if rot in (90, 270) else (W0, H0)
                tp = page.get_textpage()
                n = tp.count_chars()
                text = tp.get_text_range() if n else ""
                if len(text) != n:
                    text = "".join(tp.get_text_range(k, 1) for k in range(n))
                words, cur = [], None
                for k, ch in enumerate(text):
                    if ch.isspace():
                        cur = None
                        continue
                    x0, y0, x1, y1 = tp.get_charbox(k, loose=True)
                    (ax, ay), (bx, by) = _to_display(x0 - l, y0 - b, rot, W0, H0), _to_display(x1 - l, y1 - b, rot, W0, H0)
                    box = [min(ax, bx), min(ay, by), max(ax, bx), max(ay, by)]
                    # join characters that touch the current word in reading order (works for
                    # horizontal text and for text on rotated sheets)
                    dx = max(0.0, box[0] - cur["x1"], cur["x0"] - box[2]) if cur else 99
                    dy = max(0.0, box[1] - cur["bottom"], cur["top"] - box[3]) if cur else 99
                    if cur is not None and dx < 3 and dy < 3:
                        cur["t"] += ch
                        cur["x0"], cur["top"] = min(cur["x0"], box[0]), min(cur["top"], box[1])
                        cur["x1"], cur["bottom"] = max(cur["x1"], box[2]), max(cur["bottom"], box[3])
                    else:
                        cur = {"t": ch, "x0": box[0], "top": box[1], "x1": box[2], "bottom": box[3]}
                        words.append(cur)
                for w in words:
                    for k2 in ("x0", "top", "x1", "bottom"):
                        w[k2] = round(w[k2], 2)
                n_img = 0
                if n < 15:
                    n_img = sum(1 for _ in page.get_objects(filter=(pdfium_c.FPDF_PAGEOBJ_IMAGE,), max_depth=2))
                yield {"index": i, "width": float(W), "height": float(H), "rotation_native": rot, "words": words,
                       "text": text.replace("\r\n", "\n").replace("\r", "\n"), "rects": None,
                       "is_scanned": n < 15 and n_img > 0, "no_text": n < 15, "error": None}
                tp.close()
                page.close()
            except Exception as e:  # noqa: BLE001 - one bad page must not sink the set
                yield {"index": i, "width": 0.0, "height": 0.0, "rotation_native": 0, "words": [], "text": "", "rects": None,
                       "is_scanned": False, "no_text": True, "error": str(e)}
    finally:
        pdf.close()


def render_pdf_page_path(path, index: int, scale: float) -> bytes:
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(str(path))
    try:
        img = pdf[index].render(scale=scale).to_pil()
        buf = io.BytesIO()
        img.save(buf, format="PNG", compress_level=3)
        return buf.getvalue()
    finally:
        pdf.close()


def pdf_page_rects(path, index: int) -> list:
    """Closed rectangles on one page (for assisted takeoff), on demand."""
    import pdfplumber

    with pdfplumber.open(str(path), pages=[index + 1]) as pdf:
        p = pdf.pages[0]
        if (p.rotation or 0) % 360:
            return []
        return [[round(r["x0"], 2), round(r["top"], 2), round(r["x1"], 2), round(r["bottom"], 2)]
                for r in p.rects if (r["x1"] - r["x0"]) > 12 and (r["bottom"] - r["top"]) > 12]
