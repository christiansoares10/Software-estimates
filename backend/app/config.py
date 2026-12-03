"""Runtime configuration. All values come from environment variables so the
same code runs locally, in tests, and in a hosted multi-tenant deployment."""
import os
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

DATABASE_URL = os.environ.get(
    "DATABASE_URL", "postgresql+psycopg://estim:estim@localhost:5432/estimating"
)
# Large source documents and generated exports live on disk (or an object
# store in production), never in the database. Keys are content-addressed.
STORAGE_DIR = Path(os.environ.get("STORAGE_DIR", ROOT / "var" / "storage"))
RENDER_DPI_SCALE = float(os.environ.get("RENDER_SCALE", "1.5"))
JOB_MAX_ATTEMPTS = int(os.environ.get("JOB_MAX_ATTEMPTS", "3"))
SESSION_HOURS = int(os.environ.get("SESSION_HOURS", "12"))


def ocr_available() -> bool:
    return shutil.which(os.environ.get("TESSERACT_CMD", "tesseract")) is not None


def ai_available() -> bool:
    return bool(os.environ.get("ANTHROPIC_API_KEY"))


def capabilities() -> dict:
    """What recognition features are operational in this install. The UI shows
    this so nobody mistakes a disabled feature for a processed result."""
    return {
        "pdf_text_extraction": {"operational": True, "detail": "Native PDF text with word bounding boxes (pdfplumber)."},
        "sheet_index": {"operational": True, "detail": "Rule-based title-block reading; uncertain results are flagged."},
        "addendum_instruction_extraction": {"operational": True, "detail": "Rule-based item splitting and classification; every suggestion requires estimator review."},
        "xlsx_bid_forms": {"operational": True, "detail": "Rows, validations, response-cell detection; unconfirmed cells need mapping approval."},
        "docx_scope": {"operational": True, "detail": "Paragraph and table-row extraction."},
        "assisted_geometry": {"operational": True, "detail": "Detects closed rectangles in vector PDF drawings as candidate areas. Not available on scanned pages."},
        "ocr": {"operational": ocr_available(), "detail": "Requires the tesseract binary on PATH (TESSERACT_CMD). Without it, scanned pages are flagged unreadable for manual review."},
        "ai_classification": {"operational": False, "detail": "Not configured in this release. Set ANTHROPIC_API_KEY and enable a provider adapter to add AI-suggested classifications; calculations never depend on it."},
    }
