from .db import SessionLocal
from .jobs import UserFacingError, handler
from .models import Document
from .services import documents


@handler("process_document")
def process_document(job_id, payload, progress):
    with SessionLocal() as db:
        doc = db.get(Document, payload["document_id"])
        if doc is None:
            raise UserFacingError("Document no longer exists.")
        doc.status = "processing"
        db.commit()
        try:
            documents.process(db, doc, progress)
            db.commit()
        except Exception as e:
            db.rollback()
            d = db.get(Document, payload["document_id"])
            d.status = "failed"
            d.processing_notes = (d.processing_notes or []) + [f"Processing failed: {type(e).__name__}: {e}"]
            db.commit()
            raise
