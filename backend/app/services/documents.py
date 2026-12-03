"""Upload, processing and indexing of bid-package documents."""
from __future__ import annotations

import os

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import config, storage
from ..ingest import extract, readers
from ..models import (
    Document, DocumentFact, DocumentPage, Issue, Project, Sheet, SheetVersion, SourceRef,
)
from ..trades import get_trade
from .tenancy import audit

CONTENT_TYPES = {
    "pdf": "application/pdf",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}


def upload(db: Session, user, project: Project, filename: str, data: bytes, *, is_sample=False,
           doc_type: str | None = None) -> tuple[Document, bool]:
    """Store original bytes and queue processing. Returns (document, duplicate)."""
    from .. import jobs

    filename = os.path.basename(filename or "upload")
    kind, err = readers.detect_kind(filename, data)
    if err:
        raise HTTPException(415, err)
    digest = storage.sha256(data)
    existing = db.execute(select(Document).where(Document.project_id == project.id, Document.sha256 == digest)).scalar_one_or_none()
    if existing:
        return existing, True
    prior = db.execute(select(Document).where(Document.project_id == project.id, Document.filename == filename)
                       .order_by(Document.created_at.desc())).scalars().first()
    key = storage.put(project.company_id, "documents", data, os.path.splitext(filename)[1].lower())
    doc = Document(company_id=project.company_id, project_id=project.id, filename=filename,
                   content_type=CONTENT_TYPES[kind], file_kind=kind, sha256=digest, size=len(data),
                   storage_key=key, uploaded_by=getattr(user, "id", None), is_sample=is_sample,
                   possible_revision_of_id=prior.id if prior else None, status="queued")
    if doc_type:
        doc.doc_type, doc.doc_type_confidence = doc_type, "user"
    db.add(doc)
    db.flush()
    if prior:
        doc.processing_notes = [f"Same filename as an earlier upload with different contents ({prior.id[:8]}). "
                                "Treated as a separate document version; nothing was overwritten."]
    audit(db, project.company_id, "document", doc.id, "uploaded", user_id=getattr(user, "id", None),
          project_id=project.id, after={"filename": filename, "sha256": digest})
    jobs.enqueue(db, project.company_id, "process_document", {"document_id": doc.id}, project_id=project.id)
    return doc, False


# --------------------------------------------------------------------------- helpers
def upsert_ref(db, doc: Document, natural_key: str, kind: str, locator: dict, excerpt: str) -> SourceRef:
    ref = db.execute(select(SourceRef).where(SourceRef.document_id == doc.id, SourceRef.natural_key == natural_key)).scalar_one_or_none()
    if ref is None:
        ref = SourceRef(company_id=doc.company_id, document_id=doc.id, natural_key=natural_key, kind=kind)
        db.add(ref)
    ref.locator, ref.excerpt = locator, excerpt[:2000]
    db.flush()
    return ref


def upsert_issue(db, project_id, company_id, dedupe_key, **fields) -> Issue:
    iss = db.execute(select(Issue).where(Issue.project_id == project_id, Issue.dedupe_key == dedupe_key)).scalar_one_or_none()
    if iss is None:
        iss = Issue(project_id=project_id, company_id=company_id, dedupe_key=dedupe_key, **fields)
        db.add(iss)
    else:
        for k, v in fields.items():
            if k not in ("status", "resolution", "resolved_by", "resolved_at", "resolution_type"):
                setattr(iss, k, v)
    db.flush()
    return iss


def units_for_document(db, doc: Document) -> list[dict]:
    """Rebuild located text units from stored page data (deterministic)."""
    pages = db.execute(select(DocumentPage).where(DocumentPage.document_id == doc.id).order_by(DocumentPage.page_index)).scalars().all()
    units = []
    if doc.file_kind == "pdf":
        for p in pages:
            for li, line in enumerate(readers.lines_from_words(p.words or [])):
                units.append({"text": line["text"], "kind": "pdf_region",
                              "locator": {"page": p.page_index, "bbox": line["bbox"]}, "nk": f"p{p.page_index}:l{li}"})
    elif doc.file_kind == "xlsx":
        data = readers.read_xlsx(storage.get(doc.storage_key))
        for sh in data:
            for c in sh["cells"]:
                if not c["is_formula"]:
                    units.append({"text": c["value"], "kind": "xlsx_cell",
                                  "locator": {"sheet": sh["name"], "cell": c["cell"]}, "nk": f"{sh['name']}!{c['cell']}"})
    elif doc.file_kind == "docx":
        data = readers.read_docx(storage.get(doc.storage_key))
        for p in data["paragraphs"]:
            if p["text"].strip():
                units.append({"text": p["text"], "kind": "docx_paragraph", "locator": {"paragraph": p["index"]},
                              "nk": f"para:{p['index']}"})
        for t in data["tables"]:
            for r in t["rows"]:
                units.append({"text": " | ".join(r["cells"]), "kind": "docx_table_row",
                              "locator": {"table": t["index"], "row": r["index"]}, "nk": f"t{t['index']}:r{r['index']}"})
    return units


def ref_for_unit(db, doc, unit) -> SourceRef:
    return upsert_ref(db, doc, unit["nk"], unit["kind"], unit["locator"], unit["text"])


def ref_for_units(db, doc, units: list[dict], natural_key: str, text: str) -> SourceRef:
    """A single reference spanning several lines (e.g. a multi-line addendum item)."""
    first = units[0]
    if first["kind"] == "pdf_region":
        same_page = [u for u in units if u["locator"]["page"] == first["locator"]["page"]]
        bb = [min(u["locator"]["bbox"][0] for u in same_page), min(u["locator"]["bbox"][1] for u in same_page),
              max(u["locator"]["bbox"][2] for u in same_page), max(u["locator"]["bbox"][3] for u in same_page)]
        loc = {"page": first["locator"]["page"], "bbox": bb}
    else:
        loc = dict(first["locator"])
    return upsert_ref(db, doc, natural_key, first["kind"], loc, text)


# --------------------------------------------------------------------------- processing
def process(db: Session, doc: Document, progress=lambda p, m: None):
    project = db.get(Project, doc.project_id)
    notes = [n for n in (doc.processing_notes or []) if n.startswith("Same filename")]
    progress(5, f"Reading {doc.file_kind.upper()}")
    data = storage.get(doc.storage_key) if doc.file_kind != "pdf" else None

    if doc.file_kind == "pdf":
        path = storage.path(doc.storage_key)
        total = readers.pdf_page_count(path)
        doc.page_count = total
        for p in readers.iter_pdf_pages(path):
            progress(5 + int(55 * (p["index"] + 1) / max(1, total)), f"Page {p['index'] + 1} of {total}")
            row = db.execute(select(DocumentPage).where(DocumentPage.document_id == doc.id,
                                                        DocumentPage.page_index == p["index"])).scalar_one_or_none()
            if row is None:
                row = DocumentPage(company_id=doc.company_id, document_id=doc.id, page_index=p["index"])
                db.add(row)
            # Page images are rendered on first view (see /api/pages/{id}/image), not here,
            # so large drawing sets process quickly. Scanned pages are rendered now for OCR.
            png = readers.render_pdf_page_path(path, p["index"], config.RENDER_DPI_SCALE) if p["no_text"] and config.ocr_available() else None
            if png:
                row.render_key = storage.put(doc.company_id, "renders", png, ".png")
            row.width, row.height = p["width"], p["height"]
            row.words, row.text = p["words"], p["text"]
            row.rects = []  # computed on demand for assisted takeoff
            row.is_scanned, row.unreadable = p["is_scanned"], False
            row.ocr_status = "not_needed"
            if p["error"]:
                row.unreadable = True
                notes.append(f"Page {p['index'] + 1}: could not be parsed ({p['error'][:120]}).")
            elif p["no_text"]:
                if config.ocr_available():
                    try:
                        row.words = readers.ocr_png(png, config.RENDER_DPI_SCALE, os.environ.get("TESSERACT_CMD", "tesseract"))
                        row.text = " ".join(w["t"] for w in row.words)
                        row.ocr_status = "done"
                        upsert_issue(db, project.id, doc.company_id, f"ocr:{row.id}", kind="uncertain_extraction",
                                     severity="warning", title=f"{doc.filename} p.{p['index'] + 1}: text came from OCR",
                                     detail="Verify OCR text against the image before relying on it.",
                                     related_type="page", related_id=row.id)
                    except Exception as e:  # noqa: BLE001
                        row.ocr_status, row.unreadable = "failed", True
                        notes.append(f"Page {p['index'] + 1}: OCR failed ({e}).")
                else:
                    row.ocr_status, row.unreadable = "unavailable", True
            db.flush()
            tb = readers.parse_title_block(row.text, row.words, row.width, row.height)
            row.sheet_number, row.sheet_title, row.revision = tb["sheet_number"], tb["sheet_title"], tb["revision"]
            row.issue_date, row.scale_text, row.index_confidence = tb["issue_date"], tb["scale_text"], tb["confidence"]
            row.is_typical_detail = bool(row.sheet_title and "TYPICAL" in row.sheet_title.upper())
            if row.unreadable:
                upsert_issue(db, project.id, doc.company_id, f"unreadable:{row.id}", kind="unreadable_page",
                             severity="warning",
                             title=f"{doc.filename} page {p['index'] + 1} has no readable text",
                             detail=("Scanned page; OCR is not configured on this install. Review the page image manually "
                                     "and trace any scope by hand." if row.ocr_status == "unavailable" else
                                     "Page could not be read. Review the page image manually."),
                             related_type="page", related_id=row.id)
    elif doc.file_kind == "xlsx":
        sheets = readers.read_xlsx(data)
        doc.page_count = len(sheets)
        for sh in sheets:
            row = db.execute(select(DocumentPage).where(DocumentPage.document_id == doc.id,
                                                        DocumentPage.page_index == sh["index"])).scalar_one_or_none()
            if row is None:
                row = DocumentPage(company_id=doc.company_id, document_id=doc.id, page_index=sh["index"])
                db.add(row)
            row.label, row.text = sh["name"], sh["text"]
            row.words = []
            if sh["protected"]:
                notes.append(f"Sheet '{sh['name']}' is protected; response cells will need mapping approval.")
        db.flush()
    elif doc.file_kind == "docx":
        d = readers.read_docx(data)
        doc.page_count = 1
        row = db.execute(select(DocumentPage).where(DocumentPage.document_id == doc.id, DocumentPage.page_index == 0)).scalar_one_or_none()
        if row is None:
            row = DocumentPage(company_id=doc.company_id, document_id=doc.id, page_index=0, label="Document")
            db.add(row)
        row.text = d["text"]
        db.flush()

    progress(65, "Indexing")
    full_text = "\n".join(p.text for p in db.execute(select(DocumentPage).where(DocumentPage.document_id == doc.id)
                                                       .order_by(DocumentPage.page_index)).scalars())
    if doc.doc_type_confidence != "user":
        dt, conf, add_no = extract.classify_document(doc.filename, full_text, doc.file_kind)
        doc.doc_type, doc.doc_type_confidence = dt, conf
        if add_no is not None:
            doc.addendum_number = add_no
        if conf == "low":
            upsert_issue(db, project.id, doc.company_id, f"doctype:{doc.id}", kind="uncertain_extraction",
                         severity="warning", title=f"Document type of {doc.filename} is uncertain",
                         detail=f"Classified as '{dt}' with low confidence. Set the type on the Documents screen.",
                         related_type="document", related_id=doc.id)
    elif doc.doc_type == "addendum" and doc.addendum_number is None:
        _, _, add_no = extract.classify_document(doc.filename, full_text, doc.file_kind)
        doc.addendum_number = add_no

    units = units_for_document(db, doc)
    # sheet index
    if doc.file_kind == "pdf":
        for p in db.execute(select(DocumentPage).where(DocumentPage.document_id == doc.id)).scalars():
            if doc.doc_type in ("drawings", "addendum") and p.sheet_number:
                _index_sheet(db, project, doc, p)
            elif doc.doc_type == "drawings" and not p.unreadable:
                upsert_issue(db, project.id, doc.company_id, f"nosheet:{p.id}", kind="uncertain_extraction",
                             severity="warning", title=f"{doc.filename} page {p.page_index + 1}: sheet number not found",
                             detail="Enter the sheet number manually so addenda can be matched to it.",
                             related_type="page", related_id=p.id)
            if doc.doc_type == "drawings" and p.sheet_number and p.index_confidence != "high":
                upsert_issue(db, project.id, doc.company_id, f"sheetconf:{p.id}", kind="uncertain_extraction",
                             severity="info", title=f"Sheet {p.sheet_number} identified from title-block position only",
                             detail="Confirm the sheet number.", related_type="page", related_id=p.id)

    progress(75, "Extracting facts")
    for f in extract.extract_facts(units):
        ref = ref_for_unit(db, doc, units[f["unit"]])
        fact = db.execute(select(DocumentFact).where(DocumentFact.document_id == doc.id, DocumentFact.kind == f["kind"],
                                                     DocumentFact.key == f["key"])).scalar_one_or_none()
        if fact is None:
            fact = DocumentFact(company_id=doc.company_id, project_id=project.id, document_id=doc.id,
                                kind=f["kind"], key=f["key"])
            db.add(fact)
        fact.value, fact.source_ref_id = f["value"], ref.id
    db.flush()

    # original bid deadline comes from the ITB / instructions (never from an addendum here)
    if doc.doc_type in ("invitation_to_bid", "bid_instructions") and not project.bid_due_at:
        dl = db.execute(select(DocumentFact).where(DocumentFact.document_id == doc.id, DocumentFact.kind == "deadline")).scalars().first()
        if dl:
            project.bid_due_at, project.bid_due_source_ref_id = dl.value["when"], dl.source_ref_id
            project.bid_due_history = (project.bid_due_history or []) + [
                {"when": dl.value["when"], "source_ref_id": dl.source_ref_id, "by": "document", "document": doc.filename}]

    progress(85, "Addenda and scope")
    from . import addenda, scope
    if doc.doc_type == "addendum":
        addenda.extract_instructions(db, project, doc, units)
    if doc.doc_type in ("bid_form", "scope_of_work"):
        scope.import_form(db, project, doc, units)

    doc.processing_notes = notes
    doc.status = "processed"
    db.flush()
    progress(95, "Re-evaluating project")
    addenda.refresh_project(db, project)
    progress(100, "Processed")


def _index_sheet(db, project, doc, page: DocumentPage):
    sh = db.execute(select(Sheet).where(Sheet.project_id == project.id, Sheet.sheet_number == page.sheet_number)).scalar_one_or_none()
    if sh is None:
        sh = Sheet(company_id=project.company_id, project_id=project.id, sheet_number=page.sheet_number,
                   title=page.sheet_title or "")
        db.add(sh)
        db.flush()
    sv = db.execute(select(SheetVersion).where(SheetVersion.page_id == page.id)).scalar_one_or_none()
    if sv is not None and sv.sheet_id != sh.id:
        # the page was indexed under another sheet number (e.g. corrected by the estimator): move it
        old_sheet = sv.sheet_id
        others = db.execute(select(SheetVersion).where(SheetVersion.sheet_id == sh.id)).scalars().all()
        sv.sheet_id, sv.status = sh.id, ("current" if not others else "pending_review")
        db.flush()
        remaining = db.execute(select(SheetVersion).where(SheetVersion.sheet_id == old_sheet).order_by(SheetVersion.created_at)).scalars().all()
        if not remaining:
            db.delete(db.get(Sheet, old_sheet))
        elif not any(v.status == "current" for v in remaining):
            remaining[0].status = "current"
        db.flush()
    if sv is None:
        existing = db.execute(select(SheetVersion).where(SheetVersion.sheet_id == sh.id)).scalars().all()
        # A second version of a sheet never silently becomes current: it waits for
        # an explicit addendum instruction (or estimator decision) to supersede.
        status = "current" if not existing else "pending_review"
        sv = SheetVersion(company_id=project.company_id, sheet_id=sh.id, page_id=page.id, status=status)
        db.add(sv)
    sv.revision, sv.issue_date = page.revision, page.issue_date
    db.flush()


def trade_for(project):
    return get_trade(project.trade_code)
