"""HTTP API + static frontend. Run: uvicorn app.main:app --reload"""
from __future__ import annotations

import io
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from fastapi import Body, Depends, FastAPI, File, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import calc, config, storage
from .db import SessionLocal
from .exports.builders import fill_gc_xlsx
from .models import (
    AddendumInstruction, AuditLog, Calibration, Company, Crew, Document, DocumentFact, DocumentPage, EquipmentRate,
    Estimate, EstimateLine, ExportFile, Issue, Job, ProductionRate, Project, Proposal, ScopeForm, ScopeRow, Sheet,
    SheetVersion, SourceRef, SubmissionPackage, SuggestedChange, TakeoffItem, User,
)
from .services import addenda as add_svc
from .services import documents as doc_svc
from .services import estimate as est_svc
from .services import package as pkg_svc
from .services import proposal as prop_svc
from .services import reconcile as rec_svc
from .services import scope as scope_svc
from .services import takeoff as tk_svc
from .services.tenancy import audit, create_session, get_owned, user_for_token, verify_password

APP_VERSION = "2026.11.30-finish-carpentry"
app = FastAPI(title="Pinto Estimating", version=APP_VERSION)
FRONTEND = Path(__file__).resolve().parents[2] / "frontend"
SAMPLE_DIR = Path(__file__).resolve().parents[2] / "sample" / "files"


# --------------------------------------------------------------------------- plumbing
def get_db():
    db = SessionLocal()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def current_user(authorization: str = Header(default=""), db: Session = Depends(get_db)) -> User:
    token = authorization.removeprefix("Bearer ").strip()
    u = user_for_token(db, token) if token else None
    if u is None:
        raise HTTPException(401, "Sign in required")
    return u


def admin(user: User = Depends(current_user)) -> User:
    if user.role != "admin":
        raise HTTPException(403, "Company administrator only")
    return user


def editor(user: User = Depends(current_user)) -> User:
    if user.role not in ("estimator", "admin"):
        raise HTTPException(403, "Read-only user")
    return user


def ser(obj, exclude=()):
    if obj is None:
        return None
    out = {}
    for c in obj.__table__.columns:
        if c.name in exclude:
            continue
        v = getattr(obj, c.name)
        if isinstance(v, Decimal):
            v = str(v)
        elif isinstance(v, datetime):
            v = v.isoformat()
        out[c.name] = calc.jsonable(v)
    return out


def project_of(db, pid, user) -> Project:
    return get_owned(db, Project, pid, user)


# --------------------------------------------------------------------------- auth
@app.post("/api/login")
def login(body: dict = Body(...), db: Session = Depends(get_db)):
    u = db.execute(select(User).where(User.email == body.get("email", "").lower())).scalar_one_or_none()
    if not u or not u.active or not verify_password(body.get("password", ""), u.password_hash):
        raise HTTPException(401, "Invalid email or password")
    return {"token": create_session(db, u), "user": ser(u, ("password_hash",))}


@app.get("/api/me")
def me(user: User = Depends(current_user), db: Session = Depends(get_db)):
    co = db.get(Company, user.company_id)
    return {"user": ser(user, ("password_hash",)), "company": ser(co)}


@app.get("/api/trades")
def trades(user: User = Depends(current_user)):
    from .trades import TRADES
    return [{"code": t.CODE, "name": t.NAME, "takeoff_categories": t.TAKEOFF_CATEGORIES,
             "scope_categories": list(t.CATEGORIES)} for t in TRADES.values()]


@app.get("/api/capabilities")
def capabilities():
    return config.capabilities()


# --------------------------------------------------------------------------- projects
@app.get("/api/projects")
def list_projects(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return [ser(p) for p in db.execute(select(Project).where(Project.company_id == user.company_id).order_by(Project.created_at.desc())).scalars()]


@app.post("/api/projects")
def create_project(body: dict = Body(...), user: User = Depends(editor), db: Session = Depends(get_db)):
    from .trades import TRADES
    if body.get("trade_code", "siding_trim") not in TRADES:
        raise HTTPException(422, "Unknown trade")
    if not (body.get("name") or "").strip():
        raise HTTPException(422, "Project name is required")
    p = Project(company_id=user.company_id, name=body["name"], gc_name=body.get("gc_name", ""), location=body.get("location", ""),
                pricing_mode=body.get("pricing_mode", "labor_only"), trade_code=body.get("trade_code", "siding_trim"))
    db.add(p)
    db.flush()
    return ser(p)


@app.patch("/api/projects/{pid}")
def update_project(pid: str, body: dict = Body(...), user: User = Depends(editor), db: Session = Depends(get_db)):
    from . import jobs
    from .trades import TRADES
    p = project_of(db, pid, user)
    for k in ("name", "gc_name", "location", "pricing_mode"):
        if k in body:
            setattr(p, k, body[k])
    if "trade_code" in body and body["trade_code"] != p.trade_code:
        if body["trade_code"] not in TRADES:
            raise HTTPException(422, "Unknown trade")
        before = p.trade_code
        p.trade_code = body["trade_code"]
        audit(db, p.company_id, "project", p.id, "trade_changed", user_id=user.id, project_id=p.id,
              before={"trade": before}, after={"trade": p.trade_code})
        # scope relevance, categories and obligations depend on the trade: re-read the GC scope documents
        for d in db.execute(select(Document).where(Document.project_id == p.id, Document.doc_type.in_(["bid_form", "scope_of_work", "addendum"]))).scalars():
            jobs.enqueue(db, d.company_id, "process_document", {"document_id": d.id}, project_id=p.id)
    return ser(p)


@app.get("/api/projects/{pid}")
def get_project(pid: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    p = project_of(db, pid, user)
    est = est_svc.current(db, p.id)
    prop = prop_svc.current(db, p.id)
    issues = db.execute(select(Issue).where(Issue.project_id == p.id, Issue.status == "open")).scalars().all()
    docs = db.execute(select(Document).where(Document.project_id == p.id)).scalars().all()
    changes = db.execute(select(SuggestedChange).where(SuggestedChange.project_id == p.id)).scalars().all()
    rows = []
    for f in scope_svc.current_forms(db, p.id):
        rows += scope_svc._rows(db, f.id)
    rel = [r for r in rows if r.trade_relevant and r.row_kind != "header"]
    return {
        "project": ser(p),
        "workflow": {
            "documents": {"count": len(docs), "processing": sum(1 for d in docs if d.status in ("queued", "processing")),
                          "failed": sum(1 for d in docs if d.status == "failed")},
            "addenda": {"changes": len(changes), "pending": sum(1 for c in changes if c.status in ("pending", "blocked"))},
            "takeoff": {"items": len(tk_svc.current_items(db, p.id))},
            "estimate": {"version": est.version_no if est else None, "status": est.status if est else None,
                         "base_price": str(est_svc.base_price(est)) if est and est_svc.base_price(est) is not None else None},
            "proposal": {"version": prop.version_no if prop else None, "status": prop.status if prop else None, "stale": prop.stale if prop else None},
            "scope": {"rows": len(rel), "approved": sum(1 for r in rel if r.answer_status == "approved"),
                      "stale": sum(1 for r in rel if r.stale)},
            "issues": {"open": len(issues), "blocking": sum(1 for i in issues if i.severity == "blocking")},
        },
    }


@app.get("/api/projects/{pid}/audit")
def project_audit(pid: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    p = project_of(db, pid, user)
    return [ser(a) for a in db.execute(select(AuditLog).where(AuditLog.project_id == p.id).order_by(AuditLog.at.desc()).limit(300)).scalars()]


# --------------------------------------------------------------------------- sample
@app.get("/api/sample/files")
def sample_files(user: User = Depends(current_user)):
    from .sample_manifest import MANIFEST
    return [m | {"available": (SAMPLE_DIR / m["filename"]).exists()} for m in MANIFEST]


@app.post("/api/projects/sample")
def create_sample(user: User = Depends(editor), db: Session = Depends(get_db)):
    p = Project(company_id=user.company_id, name="Larkspur Commons Building B (FICTIONAL SAMPLE)",
                gc_name="Northfield Builders (fictional GC)", location="Fictional address, Massachusetts",
                pricing_mode="labor_only", is_sample=True)
    db.add(p)
    db.flush()
    return ser(p)


@app.post("/api/projects/{pid}/sample-upload")
def sample_upload(pid: str, body: dict = Body(...), user: User = Depends(editor), db: Session = Depends(get_db)):
    """Uploads a file from the fictional sample package through the normal
    pipeline. It is processed exactly like a user upload."""
    p = project_of(db, pid, user)
    name = Path(body["filename"]).name
    path = SAMPLE_DIR / name
    if not path.exists():
        raise HTTPException(404, "Sample file missing; run `python sample/generate_sample.py`.")
    doc, dup = doc_svc.upload(db, user, p, name, path.read_bytes(), is_sample=True)
    return {"document": ser(doc), "duplicate": dup}


# --------------------------------------------------------------------------- documents
@app.post("/api/projects/{pid}/documents")
async def upload_document(pid: str, file: UploadFile = File(...), user: User = Depends(editor), db: Session = Depends(get_db)):
    p = project_of(db, pid, user)
    data = await file.read()
    doc, dup = doc_svc.upload(db, user, p, file.filename, data)
    return {"document": ser(doc), "duplicate": dup,
            "message": f"Duplicate of an existing upload ({doc.filename}); nothing new was stored." if dup else "Queued for processing"}


@app.get("/api/projects/{pid}/documents")
def list_documents(pid: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    p = project_of(db, pid, user)
    out = []
    for d in db.execute(select(Document).where(Document.project_id == p.id).order_by(Document.created_at)).scalars():
        job = db.execute(select(Job).where(Job.payload["document_id"].as_string() == d.id).order_by(Job.created_at.desc())).scalars().first()
        out.append(ser(d) | {"job": ser(job) if job else None})
    return out


@app.get("/api/documents/{did}")
def get_document(did: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    d = get_owned(db, Document, did, user)
    pages = db.execute(select(DocumentPage).where(DocumentPage.document_id == d.id).order_by(DocumentPage.page_index)).scalars().all()
    facts = db.execute(select(DocumentFact).where(DocumentFact.document_id == d.id)).scalars().all()
    return {"document": ser(d), "pages": [ser(pg, ("words", "rects", "text")) | {"text_preview": (pg.text or "")[:400]} for pg in pages],
            "facts": [ser(f) for f in facts]}


@app.patch("/api/documents/{did}")
def patch_document(did: str, body: dict = Body(...), user: User = Depends(editor), db: Session = Depends(get_db)):
    d = get_owned(db, Document, did, user)
    reprocess = False
    if "doc_type" in body:
        d.doc_type, d.doc_type_confidence, reprocess = body["doc_type"], "user", True
    if "addendum_number" in body:
        d.addendum_number, reprocess = body["addendum_number"], True
    if "reviewed" in body:
        d.reviewed, d.reviewed_by = bool(body["reviewed"]), user.id
    if reprocess:
        from . import jobs
        jobs.enqueue(db, d.company_id, "process_document", {"document_id": d.id}, project_id=d.project_id)
    return ser(d)


@app.post("/api/documents/{did}/reprocess")
def reprocess(did: str, user: User = Depends(editor), db: Session = Depends(get_db)):
    from . import jobs
    d = get_owned(db, Document, did, user)
    j = jobs.enqueue(db, d.company_id, "process_document", {"document_id": d.id}, project_id=d.project_id)
    return ser(j)


@app.get("/api/documents/{did}/file")
def document_file(did: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    d = get_owned(db, Document, did, user)
    return Response(storage.get(d.storage_key), media_type=d.content_type,
                    headers={"Content-Disposition": f'inline; filename="{d.filename}"'})


@app.get("/api/documents/{did}/sheet/{sheet}")
def xlsx_sheet(did: str, sheet: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    d = get_owned(db, Document, did, user)
    return _grid(storage.get(d.storage_key), sheet, set())


@app.get("/api/documents/{did}/docx")
def docx_view(did: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    from .ingest.readers import read_docx
    d = get_owned(db, Document, did, user)
    return read_docx(storage.get(d.storage_key))


@app.get("/api/pages/{pid}")
def get_page(pid: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    pg = get_owned(db, DocumentPage, pid, user)
    d = db.get(Document, pg.document_id)
    sv = db.execute(select(SheetVersion).where(SheetVersion.page_id == pg.id)).scalar_one_or_none()
    cals = db.execute(select(Calibration).where(Calibration.page_id == pg.id)).scalars().all()
    items = db.execute(select(TakeoffItem).where(TakeoffItem.page_id == pg.id, TakeoffItem.is_current.is_(True))).scalars().all()
    siblings = db.execute(select(DocumentPage.id, DocumentPage.page_index, DocumentPage.sheet_number)
                          .where(DocumentPage.document_id == d.id).order_by(DocumentPage.page_index)).all()
    return {"page": ser(pg, ("rects", "words")), "document": ser(d), "sheet_version": ser(sv), "calibrations": [ser(c) for c in cals],
            "items": [ser(i) | {"effective_quantity": str(tk_svc.effective_qty(i))} for i in items],
            "siblings": [{"id": s[0], "index": s[1], "sheet_number": s[2]} for s in siblings]}


@app.patch("/api/pages/{pid}")
def patch_page(pid: str, body: dict = Body(...), user: User = Depends(editor), db: Session = Depends(get_db)):
    pg = get_owned(db, DocumentPage, pid, user)
    if "rotation" in body:
        pg.rotation = int(body["rotation"]) % 360
    for k in ("sheet_number", "sheet_title", "revision", "issue_date", "scale_text"):
        if k in body:
            setattr(pg, k, body[k])
            pg.index_confidence = "user"
    if "is_typical_detail" in body:
        pg.is_typical_detail = bool(body["is_typical_detail"])
    if "sheet_number" in body:
        d = db.get(Document, pg.document_id)
        doc_svc._index_sheet(db, db.get(Project, d.project_id), d, pg)
    return ser(pg, ("words", "rects"))


@app.get("/api/pages/{pid}/image")
def page_image(pid: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    pg = get_owned(db, DocumentPage, pid, user)
    if not pg.render_key:
        d = db.get(Document, pg.document_id)
        if d.file_kind != "pdf":
            raise HTTPException(404, "No image for this page")
        from .ingest.readers import render_pdf_page_path
        png = render_pdf_page_path(storage.path(d.storage_key), pg.page_index, config.RENDER_DPI_SCALE)
        pg.render_key = storage.put(pg.company_id, "renders", png, ".png")  # rendered once, then cached
    return Response(storage.get(pg.render_key), media_type="image/png", headers={"Cache-Control": "private, max-age=3600"})


@app.get("/api/refs/{rid}")
def get_ref(rid: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    r = get_owned(db, SourceRef, rid, user)
    d = db.get(Document, r.document_id)
    page_id = None
    if "page" in r.locator:
        page_id = db.execute(select(DocumentPage.id).where(DocumentPage.document_id == d.id,
                                                           DocumentPage.page_index == r.locator["page"])).scalar()
    return ser(r) | {"document": ser(d), "page_id": page_id, "label": pkg_svc._ref_label(db, r.id)}


@app.get("/api/jobs/{jid}")
def get_job(jid: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return ser(get_owned(db, Job, jid, user), ("error",))


@app.get("/api/projects/{pid}/jobs")
def project_jobs(pid: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    p = project_of(db, pid, user)
    return [ser(j, ("error",)) for j in db.execute(select(Job).where(Job.project_id == p.id).order_by(Job.created_at.desc()).limit(50)).scalars()]


@app.get("/api/projects/{pid}/sheets")
def project_sheets(pid: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    p = project_of(db, pid, user)
    out = []
    for s in db.execute(select(Sheet).where(Sheet.project_id == p.id).order_by(Sheet.sheet_number)).scalars():
        vs = db.execute(select(SheetVersion).where(SheetVersion.sheet_id == s.id).order_by(SheetVersion.created_at)).scalars().all()
        versions = []
        for v in vs:
            pg = db.get(DocumentPage, v.page_id)
            versions.append(ser(v) | {"document": db.get(Document, pg.document_id).filename, "page_index": pg.page_index,
                                      "scale_text": pg.scale_text, "unreadable": pg.unreadable, "title": pg.sheet_title})
        out.append(ser(s) | {"versions": versions})
    return out


# --------------------------------------------------------------------------- takeoff
@app.post("/api/pages/{pid}/calibrations")
def add_calibration(pid: str, body: dict = Body(...), user: User = Depends(editor), db: Session = Depends(get_db)):
    pg = get_owned(db, DocumentPage, pid, user)
    if body.get("method") == "title_block":
        return ser(tk_svc.suggest_from_title_block(db, pg))
    cal, warning = tk_svc.calibrate_known_dimension(db, user, pg, body["p1"], body["p2"], body["real_length_ft"],
                                                    body.get("name", "Sheet"), body.get("viewport_bbox"))
    return ser(cal) | {"warning": warning}


@app.post("/api/calibrations/{cid}/confirm")
def confirm_calibration(cid: str, user: User = Depends(editor), db: Session = Depends(get_db)):
    c = get_owned(db, Calibration, cid, user)
    c.confirmed, c.confirmed_by = True, user.id
    audit(db, c.company_id, "calibration", c.id, "confirmed", user_id=user.id)
    return ser(c)


@app.delete("/api/calibrations/{cid}")
def delete_calibration(cid: str, user: User = Depends(editor), db: Session = Depends(get_db)):
    c = get_owned(db, Calibration, cid, user)
    if db.execute(select(TakeoffItem).where(TakeoffItem.calibration_id == c.id, TakeoffItem.is_current.is_(True))).first():
        raise HTTPException(409, "Measurements depend on this calibration.")
    db.delete(c)
    return {"ok": True}


@app.get("/api/pages/{pid}/candidates")
def geometry_candidates(pid: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Assisted recognition: closed rectangles in vector drawings."""
    pg = get_owned(db, DocumentPage, pid, user)
    if pg.is_scanned:
        return {"operational": False, "reason": "Scanned page: geometry recognition needs vector content.", "candidates": []}
    cals = [c for c in db.execute(select(Calibration).where(Calibration.page_id == pg.id, Calibration.confirmed.is_(True))).scalars()]
    fpp = calc.dec(cals[0].feet_per_point) if cals else None
    out = []
    if not pg.rects:
        from .ingest.readers import pdf_page_rects
        d = db.get(Document, pg.document_id)
        pg.rects = pdf_page_rects(storage.path(d.storage_key), pg.page_index) if d.file_kind == "pdf" else []
    for x0, y0, x1, y1 in pg.rects or []:
        if (x1 - x0) > pg.width * 0.9:
            continue  # page border / title block frame
        pts = [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]
        out.append({"points": pts, "sf": str(tk_svc.measure(pts, "area", fpp)) if fpp else None})
    return {"operational": True, "candidates": out, "note": "Candidates are suggestions. Click one to use it as an area; nothing is counted until saved."}


@app.get("/api/projects/{pid}/takeoff")
def get_takeoff(pid: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    p = project_of(db, pid, user)
    items = db.execute(select(TakeoffItem).where(TakeoffItem.project_id == p.id).order_by(TakeoffItem.created_at)).scalars().all()
    pages = {pg.id: pg for pg in db.execute(select(DocumentPage).where(DocumentPage.id.in_([i.page_id for i in items if i.page_id]))).scalars()}
    groups = tk_svc.rollup(db, p)
    rates = db.execute(select(ProductionRate).where(ProductionRate.company_id == p.company_id,
                                                    ProductionRate.trade_code == p.trade_code)).scalars().all()
    from .trades import get_trade
    return {"categories": get_trade(p.trade_code).TAKEOFF_CATEGORIES, "items": [ser(i) | {"effective_quantity": str(tk_svc.effective_qty(i)),
                                "sheet": pages[i.page_id].sheet_number if i.page_id in pages else None} for i in items],
            "rollup": [calc.jsonable(g) for g in groups.values()],
            "assemblies": [{"code": r.assembly_code, "description": r.description, "unit": r.unit} for r in rates]}


@app.post("/api/projects/{pid}/takeoff")
def add_takeoff(pid: str, body: dict = Body(...), user: User = Depends(editor), db: Session = Depends(get_db)):
    p = project_of(db, pid, user)
    item = tk_svc.create_item(db, user, p, body, source=body.get("source", "manual") if body.get("source") in ("manual", "assisted", "scripted_demo") else "manual")
    return ser(item) | {"effective_quantity": str(tk_svc.effective_qty(item))}


@app.patch("/api/takeoff/{tid}")
def patch_takeoff(tid: str, body: dict = Body(...), user: User = Depends(editor), db: Session = Depends(get_db)):
    it = get_owned(db, TakeoffItem, tid, user)
    if not it.is_current:
        raise HTTPException(409, "This item was superseded; edit the current version.")
    if "override_quantity" in body:
        tk_svc.override_quantity(db, user, it, body["override_quantity"], body.get("reason", ""))
    for k in ("label", "building", "elevation", "level", "material", "assembly_code"):
        if k in body:
            before = getattr(it, k)
            setattr(it, k, body[k])
            audit(db, it.company_id, "takeoff_item", it.id, f"set_{k}", user_id=user.id, project_id=it.project_id,
                  before={k: before}, after={k: body[k]}, reason=body.get("reason", ""))
    if "waste_pct" in body:
        it.waste_pct = calc.dec(body["waste_pct"])
    return ser(it) | {"effective_quantity": str(tk_svc.effective_qty(it))}


@app.delete("/api/takeoff/{tid}")
def delete_takeoff(tid: str, reason: str = "", user: User = Depends(editor), db: Session = Depends(get_db)):
    it = get_owned(db, TakeoffItem, tid, user)
    it.is_current = False
    audit(db, it.company_id, "takeoff_item", it.id, "removed", user_id=user.id, project_id=it.project_id, reason=reason)
    return {"ok": True}


# --------------------------------------------------------------------------- estimate
def _estimate_payload(db, p):
    est = est_svc.current(db, p.id)
    versions = db.execute(select(Estimate).where(Estimate.project_id == p.id).order_by(Estimate.version_no)).scalars().all()
    if not est:
        return {"estimate": None, "lines": [], "versions": []}
    return {"estimate": ser(est), "lines": [calc.jsonable(est_svc.line_dict(l)) | {"id": l.id} for l in est_svc.lines(db, est.id)],
            "versions": [{"id": v.id, "version_no": v.version_no, "status": v.status, "reason": v.reason,
                          "base_price": (v.totals or {}).get("parts", {}).get("base", {}).get("price")} for v in versions]}


@app.get("/api/projects/{pid}/estimate")
def get_estimate(pid: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return _estimate_payload(db, project_of(db, pid, user))


@app.get("/api/estimates/{eid}")
def get_estimate_version(eid: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    est = get_owned(db, Estimate, eid, user)
    return {"estimate": ser(est), "lines": [calc.jsonable(est_svc.line_dict(l)) for l in est_svc.lines(db, est.id)]}


@app.post("/api/projects/{pid}/estimate/sync")
def sync_estimate(pid: str, user: User = Depends(editor), db: Session = Depends(get_db)):
    p = project_of(db, pid, user)
    est = est_svc.ensure_draft(db, user, p, "Synced from takeoff")
    report = est_svc.sync_from_takeoff(db, user, p, est)
    scope_svc.draft_all(db, p)
    return _estimate_payload(db, p) | {"report": report}


@app.post("/api/projects/{pid}/estimate/lines")
def add_line(pid: str, body: dict = Body(...), user: User = Depends(editor), db: Session = Depends(get_db)):
    p = project_of(db, pid, user)
    est = est_svc.ensure_draft(db, user, p, body.get("reason", "Manual line added"))
    est_svc.add_manual_line(db, user, est, body)
    return _estimate_payload(db, p)


@app.patch("/api/estimate-lines/{lid}")
def patch_line(lid: str, body: dict = Body(...), user: User = Depends(editor), db: Session = Depends(get_db)):
    l = get_owned(db, EstimateLine, lid, user)
    est = db.get(Estimate, l.estimate_id)
    est_svc.update_line(db, user, l, body, body.get("reason", ""))
    p = db.get(Project, est.project_id)
    return _estimate_payload(db, p)


@app.delete("/api/estimate-lines/{lid}")
def delete_line(lid: str, user: User = Depends(editor), db: Session = Depends(get_db)):
    l = get_owned(db, EstimateLine, lid, user)
    est = db.get(Estimate, l.estimate_id)
    if est.status != "draft":
        raise HTTPException(409, "Locked estimate version.")
    db.delete(l)
    db.flush()
    est_svc.recalc(db, est)
    return {"ok": True}


@app.post("/api/projects/{pid}/estimate/new-version")
def new_version(pid: str, body: dict = Body(default={}), user: User = Depends(editor), db: Session = Depends(get_db)):
    p = project_of(db, pid, user)
    est_svc.ensure_draft(db, user, p, body.get("reason", "Revision"))
    return _estimate_payload(db, p)


@app.post("/api/estimates/{eid}/approve")
def approve_estimate(eid: str, user: User = Depends(editor), db: Session = Depends(get_db)):
    est = get_owned(db, Estimate, eid, user)
    est_svc.approve(db, user, est)
    p = db.get(Project, est.project_id)
    for pr in db.execute(select(Proposal).where(Proposal.project_id == p.id, Proposal.status.in_(["draft", "approved"]))).scalars():
        if pr.estimate_id != est.id:
            pr.stale, pr.stale_reason = True, f"Estimate v{est.version_no} approved; proposal built from an older version"
    scope_svc.draft_all(db, p)
    return _estimate_payload(db, p)


# --------------------------------------------------------------------------- addenda
@app.get("/api/projects/{pid}/addenda")
def get_addenda(pid: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    p = project_of(db, pid, user)
    out = []
    for ins in add_svc.instructions(db, p.id):
        chs = db.execute(select(SuggestedChange).where(SuggestedChange.instruction_id == ins.id)).scalars().all()
        reviewers = {u.id: u.name for u in db.execute(select(User).where(User.company_id == p.company_id)).scalars()}
        out.append(ser(ins) | {"document": db.get(Document, ins.document_id).filename,
                               "changes": [ser(c) | {"reviewer": reviewers.get(c.reviewer_id)} for c in chs]})
    issues = db.execute(select(Issue).where(Issue.project_id == p.id, Issue.related_type == "instruction")).scalars().all()
    return {"instructions": out, "issues": [ser(i) for i in issues], "acknowledgments": add_svc.acknowledgment_list(db, p)}


@app.post("/api/changes/{cid}/decide")
def decide_change(cid: str, body: dict = Body(...), user: User = Depends(editor), db: Session = Depends(get_db)):
    ch = get_owned(db, SuggestedChange, cid, user)
    add_svc.decide(db, user, ch, bool(body.get("accept")), body.get("reason", ""), body.get("params"))
    return ser(ch)


@app.get("/api/projects/{pid}/acknowledgments")
def acks(pid: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return add_svc.acknowledgment_list(db, project_of(db, pid, user))


# --------------------------------------------------------------------------- scope
@app.get("/api/projects/{pid}/scope")
def get_scope(pid: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    p = project_of(db, pid, user)
    forms = db.execute(select(ScopeForm).where(ScopeForm.project_id == p.id).order_by(ScopeForm.source, ScopeForm.version_no)).scalars().all()
    return {"forms": [ser(f) | {"filename": db.get(Document, f.document_id).filename,
                                "rows": [ser(r) for r in scope_svc._rows(db, f.id)]} for f in forms]}


@app.post("/api/projects/{pid}/scope/redraft")
def redraft(pid: str, user: User = Depends(editor), db: Session = Depends(get_db)):
    p = project_of(db, pid, user)
    scope_svc.draft_all(db, p)
    return {"ok": True}


@app.post("/api/scope-rows/{rid}/approve")
def approve_row(rid: str, body: dict = Body(...), user: User = Depends(editor), db: Session = Depends(get_db)):
    r = get_owned(db, ScopeRow, rid, user)
    scope_svc.approve_row(db, user, r, answer=body.get("answer"), amount=body.get("amount"), note=body.get("note"),
                          internal_status=body.get("internal_status"), approve_disclosure=bool(body.get("approve_disclosure")),
                          reason=body.get("reason", ""))
    return ser(r)


@app.post("/api/scope-rows/{rid}/unapprove")
def unapprove_row(rid: str, user: User = Depends(editor), db: Session = Depends(get_db)):
    r = get_owned(db, ScopeRow, rid, user)
    r.answer_status = "needs_review"
    return ser(r)


@app.post("/api/scope-rows/{rid}/disposition")
def disposition(rid: str, body: dict = Body(...), user: User = Depends(editor), db: Session = Depends(get_db)):
    r = get_owned(db, ScopeRow, rid, user)
    scope_svc.set_disposition(db, user, r, body["obligation_key"], body["disposition"], body.get("reason", ""))
    scope_svc.draft_row(db, r, scope_svc.Ctx(db, db.get(Project, r.project_id)), db.get(Project, r.project_id))
    return ser(r)


@app.post("/api/scope-rows/{rid}/mapping")
def mapping(rid: str, body: dict = Body(default={}), user: User = Depends(editor), db: Session = Depends(get_db)):
    r = get_owned(db, ScopeRow, rid, user)
    scope_svc.confirm_mapping(db, user, r, body.get("cell"))
    return ser(r)


def _grid(data: bytes, sheet: str | None, written: set, limit_rows=80, limit_cols=12):
    from openpyxl import load_workbook
    wb = load_workbook(io.BytesIO(data))
    ws = wb[sheet] if sheet else wb.worksheets[0]
    merged = [str(m) for m in ws.merged_cells.ranges]
    rows = []
    for r in range(1, min(ws.max_row, limit_rows) + 1):
        row = []
        for c in range(1, min(ws.max_column, limit_cols) + 1):
            cell = ws.cell(r, c)
            v = cell.value
            row.append({"v": "" if v is None else str(v), "ref": cell.coordinate, "bold": bool(cell.font and cell.font.b),
                        "written": f"{ws.title}!{cell.coordinate}" in written,
                        "formula": isinstance(v, str) and v.startswith("=")})
        rows.append(row)
    return {"sheets": wb.sheetnames, "sheet": ws.title, "rows": rows, "merged": merged,
            "validations": [{"sqref": str(dv.sqref), "formula1": dv.formula1} for dv in ws.data_validations.dataValidation],
            "print_area": ws.print_area, "orientation": ws.page_setup.orientation, "header": ws.oddHeader.center.text}


@app.get("/api/projects/{pid}/scope/preview")
def form_preview(pid: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """The actual completed GC form (draft copy) rendered as a grid."""
    p = project_of(db, pid, user)
    form = scope_svc.current_bid_form(db, p.id)
    if not form:
        raise HTTPException(404, "No current bid form")
    d = db.get(Document, form.document_id)
    writes, skipped = pkg_svc._gc_form_writes(db, form, False)
    if form.format == "docx":
        from .exports.builders import fill_gc_docx
        from .ingest.readers import read_docx
        filled = read_docx(fill_gc_docx(storage.get(d.storage_key), writes, draft=True))
        return {"format": "docx", "filename": d.filename, "writes": writes, "skipped": skipped, "tables": filled["tables"],
                "written": [w["cell"] for w in writes]}
    if form.format == "pdf_fillable":
        from .exports.builders import fill_gc_pdf
        from .ingest.readers import read_pdf_fields
        fields = read_pdf_fields(fill_gc_pdf(storage.get(d.storage_key), writes, draft=True))
        return {"format": "pdf_fillable", "filename": d.filename, "writes": writes, "skipped": skipped, "fields": fields}
    if form.format != "xlsx":
        return {"format": form.format, "writes": writes, "skipped": skipped,
                "message": "Flat or unsupported form: a numbered response schedule keyed to the GC's rows will be generated. "
                           "The GC's original form still requires completion."}
    filled = fill_gc_xlsx(storage.get(d.storage_key), writes, draft=True)
    return {"format": "xlsx", "filename": d.filename, "writes": writes, "skipped": skipped,
            **_grid(filled, None, {w["cell"] for w in writes})}


# --------------------------------------------------------------------------- issues
@app.get("/api/projects/{pid}/issues")
def get_issues(pid: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    p = project_of(db, pid, user)
    order = {"blocking": 0, "warning": 1, "info": 2}
    iss = db.execute(select(Issue).where(Issue.project_id == p.id)).scalars().all()
    iss.sort(key=lambda i: (i.status != "open", order.get(i.severity, 3), i.created_at))
    return [ser(i) for i in iss]


@app.post("/api/projects/{pid}/issues")
def create_issue(pid: str, body: dict = Body(...), user: User = Depends(editor), db: Session = Depends(get_db)):
    p = project_of(db, pid, user)
    i = doc_svc.upsert_issue(db, p.id, p.company_id, f"manual:{datetime.now(timezone.utc).timestamp()}",
                             kind=body.get("category", "rfi"), category=body.get("category", "rfi"), severity=body.get("severity", "warning"),
                             title=body["title"], detail=body.get("detail", ""), source_ref_ids=body.get("source_ref_ids", []),
                             related_type=body.get("related_type"), related_id=body.get("related_id"),
                             affected_scope_keywords=body.get("affected_scope_keywords", []))
    return ser(i)


@app.post("/api/issues/{iid}/resolve")
def resolve_issue(iid: str, body: dict = Body(...), user: User = Depends(editor), db: Session = Depends(get_db)):
    i = get_owned(db, Issue, iid, user)
    reason = (body.get("resolution") or "").strip()
    if i.severity == "blocking" and len(reason) < 15:
        raise HTTPException(422, "Blocking items need a documented, authorized resolution (who authorized it, when, and how).")
    if not reason:
        raise HTTPException(422, "Resolution text is required.")
    i.status, i.resolution, i.resolution_type = "resolved", reason, body.get("resolution_type", "estimator_decision")
    i.resolved_by, i.resolved_at = user.id, datetime.now(timezone.utc)
    audit(db, i.company_id, "issue", i.id, "resolved", user_id=user.id, project_id=i.project_id, reason=reason)
    p = db.get(Project, i.project_id)
    add_svc.refresh_project(db, p)
    return ser(i)


@app.post("/api/issues/{iid}/rfi")
def to_rfi(iid: str, user: User = Depends(editor), db: Session = Depends(get_db)):
    i = get_owned(db, Issue, iid, user)
    i.category = "rfi"
    return ser(i)


# --------------------------------------------------------------------------- proposal / reconcile / package
@app.get("/api/projects/{pid}/proposal")
def get_proposal(pid: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    p = project_of(db, pid, user)
    pr = prop_svc.current(db, p.id)
    return ser(pr) if pr else None


@app.post("/api/projects/{pid}/proposal/draft")
def draft_proposal(pid: str, user: User = Depends(editor), db: Session = Depends(get_db)):
    return ser(prop_svc.draft(db, user, project_of(db, pid, user)))


@app.post("/api/proposals/{prid}/approve")
def approve_proposal(prid: str, user: User = Depends(editor), db: Session = Depends(get_db)):
    pr = get_owned(db, Proposal, prid, user)
    prop_svc.approve(db, user, pr)
    return ser(pr)


@app.get("/api/projects/{pid}/reconcile")
def reconcile(pid: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return rec_svc.run(db, project_of(db, pid, user))


@app.post("/api/projects/{pid}/packages")
def make_package(pid: str, body: dict = Body(default={}), user: User = Depends(editor), db: Session = Depends(get_db)):
    p = project_of(db, pid, user)
    pkg = pkg_svc.build(db, user, p, bool(body.get("final")), body.get("signoff_statement", ""))
    files = db.execute(select(ExportFile).where(ExportFile.package_id == pkg.id)).scalars().all()
    return ser(pkg) | {"files": [ser(f) for f in files]}


@app.get("/api/projects/{pid}/packages")
def list_packages(pid: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    p = project_of(db, pid, user)
    out = []
    for pkg in db.execute(select(SubmissionPackage).where(SubmissionPackage.project_id == p.id).order_by(SubmissionPackage.created_at.desc())).scalars():
        files = db.execute(select(ExportFile).where(ExportFile.package_id == pkg.id)).scalars().all()
        out.append(ser(pkg) | {"files": [ser(f) for f in files]})
    return out


@app.get("/api/exports/{fid}/download")
def download_export(fid: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    f = get_owned(db, ExportFile, fid, user)
    mt = {"pdf": "application/pdf", "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
          "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}[f.filename.rsplit(".", 1)[1]]
    return Response(storage.get(f.storage_key), media_type=mt, headers={"Content-Disposition": f'attachment; filename="{f.filename}"'})


# --------------------------------------------------------------------------- settings
@app.get("/api/settings")
def get_settings(user: User = Depends(current_user), db: Session = Depends(get_db)):
    co = db.get(Company, user.company_id)
    crews = db.execute(select(Crew).where(Crew.company_id == co.id)).scalars().all()
    return {"company": ser(co),
            "crews": [ser(c) | {"burdened_rate": str(calc.burdened_rate(c.base_wage, c.burden_pct))} for c in crews],
            "rates": [ser(r) for r in db.execute(select(ProductionRate).where(ProductionRate.company_id == co.id)).scalars()],
            "equipment": [ser(e) for e in db.execute(select(EquipmentRate).where(EquipmentRate.company_id == co.id)).scalars()]}


@app.patch("/api/settings/company")
def patch_company(body: dict = Body(...), user: User = Depends(editor), db: Session = Depends(get_db)):
    co = db.get(Company, user.company_id)
    for k in ("overhead_pct", "target_margin_pct"):
        if k in body:
            setattr(co, k, calc.dec(body[k]))
    if "proposal_template" in body:
        co.proposal_template = body["proposal_template"]
    return ser(co)


UNITS = ("SF", "LF", "EA", "HR")
BASES = ("person_hour", "crew_hour")


def _rate_fields(db, user, body, r=None):
    """Validate and apply production-rate fields. Units and basis are explicit:
    e.g. 10 SF per person-hour, or 200 SF per crew-hour with a 4-person crew."""
    out = {}
    if "unit" in body:
        if body["unit"] not in UNITS:
            raise HTTPException(422, f"Unit must be one of {UNITS}")
        out["unit"] = body["unit"]
    if "basis" in body:
        if body["basis"] not in BASES:
            raise HTTPException(422, "Basis must be person_hour (per person) or crew_hour (per crew)")
        out["basis"] = body["basis"]
    if "crew_code" in body:
        if not db.execute(select(Crew).where(Crew.company_id == user.company_id, Crew.code == body["crew_code"])).scalar_one_or_none():
            raise HTTPException(422, f"Crew '{body['crew_code']}' does not exist. Create the crew first.")
        out["crew_code"] = body["crew_code"]
    for k in ("rate", "waste_pct", "material_unit_cost"):
        if k in body and body[k] not in (None, ""):
            v = calc.dec(body[k])
            if k == "rate" and v <= 0:
                raise HTTPException(422, "Productivity must be greater than zero")
            if k == "waste_pct" and not (0 <= v < 1):
                raise HTTPException(422, "Waste is a fraction: 0.10 = 10%")
            out[k] = v
    if "description" in body:
        out["description"] = body["description"]
    if "material_keywords" in body:
        kw = body["material_keywords"]
        out["material_keywords"] = [x.strip().lower() for x in (kw.split(",") if isinstance(kw, str) else kw) if x.strip()]
    if "notes" in body:
        out["notes"] = body["notes"]
    return out


@app.patch("/api/settings/rates/{rid}")
def patch_rate(rid: str, body: dict = Body(...), user: User = Depends(editor), db: Session = Depends(get_db)):
    r = get_owned(db, ProductionRate, rid, user)
    before = ser(r)
    for k, v in _rate_fields(db, user, body, r).items():
        setattr(r, k, v)
    audit(db, user.company_id, "production_rate", r.id, "updated", user_id=user.id, before=before, after=ser(r),
          reason=body.get("reason", ""))
    return ser(r)


@app.post("/api/settings/rates")
def add_rate(body: dict = Body(...), user: User = Depends(editor), db: Session = Depends(get_db)):
    code = (body.get("assembly_code") or "").strip().upper()
    if not code or not body.get("description") or not body.get("unit") or not body.get("rate") or not body.get("crew_code"):
        raise HTTPException(422, "Code, description, unit, productivity and crew are required")
    if db.execute(select(ProductionRate).where(ProductionRate.company_id == user.company_id, ProductionRate.assembly_code == code)).scalar_one_or_none():
        raise HTTPException(409, f"Assembly code {code} already exists")
    f = _rate_fields(db, user, {"basis": "person_hour", **body})
    r = ProductionRate(company_id=user.company_id, trade_code=body.get("trade_code", "siding_trim"), assembly_code=code,
                       **({"waste_pct": calc.dec(0), "material_unit_cost": calc.dec(0), "material_keywords": []} | f))
    db.add(r)
    db.flush()
    audit(db, user.company_id, "production_rate", r.id, "created", user_id=user.id, after=ser(r))
    return ser(r)


def _crew_fields(body):
    out = {}
    for k in ("base_wage", "burden_pct", "overtime_factor"):
        if k in body and body[k] not in (None, ""):
            v = calc.dec(body[k])
            if v < 0 or (k == "burden_pct" and v >= 3):
                raise HTTPException(422, f"Invalid {k}: burden is a fraction (0.25 = 25%)")
            out[k] = v
    if "size" in body:
        if int(body["size"]) < 1:
            raise HTTPException(422, "Crew size must be at least 1")
        out["size"] = int(body["size"])
    if "name" in body:
        out["name"] = body["name"]
    return out


@app.post("/api/settings/crews")
def add_crew(body: dict = Body(...), user: User = Depends(editor), db: Session = Depends(get_db)):
    code = (body.get("code") or "").strip().upper()
    if not code or body.get("base_wage") in (None, "") or body.get("burden_pct") in (None, ""):
        raise HTTPException(422, "Code, base wage and burden are required")
    if db.execute(select(Crew).where(Crew.company_id == user.company_id, Crew.code == code)).scalar_one_or_none():
        raise HTTPException(409, f"Crew code {code} already exists")
    c = Crew(company_id=user.company_id, code=code, **({"name": code, "size": 1} | _crew_fields(body)))
    db.add(c)
    db.flush()
    audit(db, user.company_id, "crew", c.id, "created", user_id=user.id, after=ser(c))
    return ser(c)


@app.patch("/api/settings/crews/{cid}")
def patch_crew(cid: str, body: dict = Body(...), user: User = Depends(editor), db: Session = Depends(get_db)):
    c = get_owned(db, Crew, cid, user)
    before = ser(c)
    for k, v in _crew_fields(body).items():
        setattr(c, k, v)
    audit(db, user.company_id, "crew", c.id, "updated", user_id=user.id, before=before, after=ser(c))
    return ser(c)


# --------------------------------------------------------------------------- users (company admin)
ROLES = ("admin", "estimator", "viewer")


@app.get("/api/users")
def list_users(user: User = Depends(admin), db: Session = Depends(get_db)):
    return [ser(u, ("password_hash",)) for u in db.execute(select(User).where(User.company_id == user.company_id).order_by(User.email)).scalars()]


@app.post("/api/users")
def create_user(body: dict = Body(...), user: User = Depends(admin), db: Session = Depends(get_db)):
    from .services.tenancy import hash_password
    email = (body.get("email") or "").strip().lower()
    if "@" not in email:
        raise HTTPException(422, "Valid email required")
    if body.get("role") not in ROLES:
        raise HTTPException(422, f"role must be one of {ROLES}")
    if len(body.get("password") or "") < 10:
        raise HTTPException(422, "Password must be at least 10 characters")
    if db.execute(select(User).where(User.email == email)).scalar_one_or_none():
        raise HTTPException(409, "A user with this email already exists")
    u = User(company_id=user.company_id, email=email, name=body.get("name") or email, role=body["role"],
             password_hash=hash_password(body["password"]))
    db.add(u)
    db.flush()
    audit(db, user.company_id, "user", u.id, "created", user_id=user.id, after={"email": email, "role": u.role})
    return ser(u, ("password_hash",))


@app.patch("/api/users/{uid}")
def update_user(uid: str, body: dict = Body(...), user: User = Depends(admin), db: Session = Depends(get_db)):
    from .models import AuthSession
    from .services.tenancy import hash_password
    u = get_owned(db, User, uid, user)
    before = {"role": u.role, "active": u.active}
    if "role" in body:
        if body["role"] not in ROLES:
            raise HTTPException(422, f"role must be one of {ROLES}")
        u.role = body["role"]
    if "active" in body:
        u.active = bool(body["active"])
    if "name" in body:
        u.name = body["name"]
    if body.get("password"):
        if len(body["password"]) < 10:
            raise HTTPException(422, "Password must be at least 10 characters")
        u.password_hash = hash_password(body["password"])
    admins = db.execute(select(User).where(User.company_id == user.company_id, User.role == "admin", User.active.is_(True))).scalars().all()
    if not admins:
        raise HTTPException(409, "A company must keep at least one active administrator.")
    if not u.active or body.get("password"):
        for s in db.execute(select(AuthSession).where(AuthSession.user_id == u.id)).scalars():
            db.delete(s)  # sign the user out everywhere
    audit(db, user.company_id, "user", u.id, "updated", user_id=user.id, before=before, after={"role": u.role, "active": u.active})
    return ser(u, ("password_hash",))


@app.exception_handler(HTTPException)
async def http_exc(request, exc: HTTPException):
    return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)


@app.get("/")
def index():
    """Serve the page with versioned asset URLs so a browser never keeps an
    old copy of the app after an update."""
    from fastapi.responses import HTMLResponse
    html = (FRONTEND / "index.html").read_text()
    for name in ("app.js", "styles.css"):
        v = int((FRONTEND / name).stat().st_mtime)
        html = html.replace(f"/static/{name}", f"/static/{name}?v={v}")
    return HTMLResponse(html, headers={"Cache-Control": "no-cache, no-store, must-revalidate"})


@app.get("/api/version")
def version():
    return {"version": APP_VERSION}


app.mount("/static", StaticFiles(directory=FRONTEND), name="static")
