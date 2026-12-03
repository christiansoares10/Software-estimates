# Pinto Estimating

Construction bid-estimating application for subcontractors. The first trade is **siding and exterior trim**. It is built for Pinto Construction Group and designed to be licensed to other subcontractors later. Each company has its own projects, rates, users, templates and exports.

Core workflow:

**GC bid package → document & addendum review → traceable takeoff → internal estimate → proposal → completed GC scope sheet → estimator approval.**

Every number and scope answer links back to its source: a page and bounding box, a sheet and cell, or a paragraph or table row. Each one can be corrected with an audited reason, and the app shows which downstream outputs went stale as a result.

## Stack

| Layer | Choice |
|---|---|
| API | Python 3.11+, FastAPI, SQLAlchemy 2, Alembic |
| Database | PostgreSQL (tested on 16) |
| Jobs | Postgres-backed queue (`SELECT … FOR UPDATE SKIP LOCKED`) with progress, retries and readable failure messages; run with `python -m app.worker` |
| Documents | pdfplumber (text and word boxes), pypdfium2 (page rendering), openpyxl (XLSX), python-docx (DOCX), reportlab and pypdf (PDF output and markups) |
| Frontend | No-build vanilla JS single-page app served by the API (`frontend/`) |
| File storage | Content-addressed files on disk under `var/storage/<company>/…`. Original bytes stay out of the database. Swap in an object store for hosted use. |

The repository started empty, so I chose a single Python stack. All document processing is Python, and one language keeps a local install simple.

## Setup and run

**macOS (simplest):** install Homebrew, then double-click `scripts/mac_instalar.command` once. After that, double-click `scripts/mac_abrir.command` each time you want to use the app; it opens http://localhost:8000 in the browser.

**Moving to another Mac:** on the old Mac run `bash scripts/mac_backup.command` (creates `pinto-backup-….tar.gz` on the Desktop); install on the new Mac, copy the backup to its Desktop and run `bash scripts/mac_restaurar.command`.

**Linux / advanced:**

```bash
scripts/setup.sh      # pip install, create Postgres role/DBs (estimating, estimating_test), migrate, seed, generate sample files
scripts/dev.sh        # API on http://localhost:8000 plus one background worker
scripts/test.sh       # unit tests + end-to-end acceptance test
```

Configuration is through environment variables: `DATABASE_URL` (default `postgresql+psycopg://estim:estim@localhost:5432/estimating`), `STORAGE_DIR`, `TESSERACT_CMD`, `JOB_MAX_ATTEMPTS`.

Demo logins (seeded):
- `admin@pinto.example` / `pinto-admin` (Pinto company administrator: manages users)
- `estimator@pinto.example` / `pinto-demo` (Pinto estimator)
- `viewer@pinto.example` / `pinto-demo` (read-only)
- `estimator@bayline.example` / `bayline-demo` (**Bayline Exteriors**, a fictional second tenant used to prove isolation)

## Running the sample bid (upload → export)

Every sample document is **fictional**: Larkspur Commons Building B and Northfield Builders are invented. `sample/generate_sample.py` writes the files to `sample/files/`. The app never shows seeded results. Each sample file goes through the same upload and processing pipeline as a user file.

**In the UI**
1. Sign in as the Pinto estimator, then click **New FICTIONAL sample project**.
2. On **Overview**, upload stage 1: ITB, drawings, specs, GC scope DOCX and GC bid form XLSX. Job progress is shown live.
3. On **Drawings & takeoff**, open A-201:
   - Calibrate by clicking both ends of the 60'-0" dimension and entering `60`.
   - Measure the walls (Area), the windows (Area with "Opening deduct"), and the corners, frieze and band (Linear, with an element key such as `corner:NE`).
   - Repeat on A-202 using the 40'-0" dimension.
4. On **Estimate**, click **Sync lines from takeoff**. Add the lift, foreman and Alternate 1 lines, approve the lines, then approve the estimate.
5. Upload **Addendum 1**. Review **Addenda / revision impact**:
   - Accept the material change.
   - Decide the ambiguous clarification.
   - The revised A-402 shows as **blocked**.
6. Upload the late **A-402 attachment** and accept the sheet replacement.
7. Upload **Addendum 2**, then **Bid Form Rev 1**. Accept the new deadline, the form replacement and the lift requirement.
8. Approve the new estimate version. On **GC scope & bid form**, set dispositions for the obligations that aren't covered, then approve each row. Use **Preview completed GC form** to check the result.
9. Draft and approve the **Proposal**.
10. On **Reconcile & export**, run the checks, generate a draft package, then sign off the final package. Download the files and send them yourself; nothing is sent automatically.

**Scripted alternative:** with `scripts/dev.sh` running, `python scripts/demo_walkthrough.py` runs steps 1–7 through the public API and produces a draft package. It stops before scope answers and final sign-off, which are the estimator's decisions. Takeoff items it creates are tagged `scripted demo` in the UI.

## GC bid form formats

| GC supplies | What the app does |
|---|---|
| **XLSX** | Detects the rows, Yes/No validations and answer cells. Writes only approved answers into confirmed cells of a copy. Formulas, merged cells, validations and print setup are preserved |
| **DOCX with a table** (Item / Description / Response / Amount / Comments) | Fills cells in place, keeping the GC's font. Printed check boxes `☐ Yes ☐ No` become `☒` on the approved choice. Choices implied only by a header ("Yes/No") need cell-mapping approval |
| **Fillable PDF** (AcroForm) | Links each field to the printed row level with it on the left, then fills the fields in a copy |
| **Flat PDF** or unsupported format | Generates a numbered **Response Schedule** stating that the GC's original form still has to be completed |

The sample files `10_…docx`, `11_…Fillable.pdf` and `12_…Flat.pdf` show each format. Use them in a separate project.

## Users and new companies (licensing)

- **Users:** under **Rates & settings → Users**, an `admin` creates users (admin / estimator / viewer), changes roles, resets passwords and deactivates users. Deactivating or resetting a password signs the user out immediately. A company must always keep at least one active admin.
- **New licensed company:**
  ```bash
  cd backend && python -m app.admin create-company --name "Acme Siding" --slug acme \
      --admin-email owner@acme.example --admin-name "Owner" --password '...' --starter-rates
  ```
  The company starts with no projects and either an empty rate library or a **generic** starter library marked "replace with your own". It never receives another company's rates.

## Acceptance test (what it proves)

`backend/tests/test_acceptance.py` drives the real HTTP API and the real job worker against PostgreSQL, then opens the exported files independently. The current result is **25 passed**: 6 calc, 4 extraction, 11 acceptance steps, and 4 tests for DOCX/PDF forms, users and onboarding (`test_forms_and_users.py`).

| Requirement | Verified |
|---|---|
| Original takeoff | 3,000 SF net (4,000 gross − 1,000 openings), 240 LF trim, 10% waste → **3,300 SF purchase vs 3,000 SF installed** |
| Original productivity | 10 SF/person-hr at $62.50 → **300 person-hrs, $18,750** siding labor |
| Addendum 1 (text-only spec change) | Area unchanged, 7.5 SF/PH → **400 person-hrs, $25,000, +$6,250**. Shown in the revision impact row, the estimate (new version; v1 preserved), the proposal draft (fiber cement scope; old draft marked stale) and the relevant scope-sheet rows |
| Furnish vs install conflict | GC row 2 split into 8 obligations. No Yes is drafted and a compound-answer decision is opened. An estimator "Yes" is refused as unsupported, and an answer not on the GC's form is refused |
| Addendum 2 | Obsolete form preserved and marked superseded. New breakout row 3a and changed row 8 flagged. Deadline updated to Dec 17. Lift requirement mapped to the existing lift line (same line count, same base price). Breakout of $7,506 is marked *included in* the base, needs disclosure approval, and must equal the estimate-derived value |
| Missing attachment | "See attached revised A-402" with no A-402 opens a blocking issue. Affected rows can't be approved, a final package is refused, and a vague resolution is rejected. The issue resolves automatically when the attachment is uploaded |
| Second company | Bayline gets 404 on Pinto's project, documents, page images, estimate, export downloads and line edits. Its settings show only its own rates |
| Manual correction plus reprocessing | Override with a required reason survives two reprocesses and a duplicate upload. Rollup shows 3,050 SF (not doubled). Re-syncing never duplicates lines. The submitted estimate stays locked and a new draft version is created |
| Exports | GC XLSX (Rev 1 form, never the obsolete one) keeps its formulas, merged cells, Yes/No validations and print setup, with answers written only to confirmed cells. Proposal PDF and DOCX show base $46,168, breakout and alternate amounts, and the addenda acknowledged, with no margin, markup, burden, wage, rate, productivity or overhead. The internal workbook reconciles to the same base |

## What is operational vs. needs configuration

The **Recognition features** panel on the Projects page reports this live.

- **Operational:**
  - Native PDF text with word boxes; drawing sheet index from title blocks (uncertain results are flagged).
  - Detection of multiple scales and of NOT TO SCALE sheets.
  - Rule-based extraction of addendum items, actions, supersession language, referenced sheets/specs/attachments, deadlines and alternates.
  - XLSX bid-form row, validation and response-cell detection; DOCX paragraph and table-row extraction.
  - Assisted takeoff: suggests closed vector rectangles as candidate areas. Nothing is saved unless the estimator picks a candidate.
- **Requires configuration:**
  - **OCR** needs the `tesseract` binary. Without it, scanned pages are flagged *unreadable* for manual review (the sample's A-501 shows this).
  - **AI classification** isn't wired up. Calculations, quantities and money never depend on AI; they are deterministic `Decimal` code in `backend/app/calc.py`.

## Design notes

- **Tenancy:** every row carries `company_id`, and `get_owned()` scopes every lookup. Storage paths are partitioned by company.
- **New trades:** add a module in `backend/app/trades/` (scope vocabulary, obligation parsing, assembly matching) and production rates. No schema change is needed.
- **Immutability:**
  - Documents are immutable versions.
  - Addendum-driven takeoff changes are copy-on-write.
  - Estimate and proposal versions are copy-on-write once approved, and frozen once submitted.
  - Superseded sheets and forms are kept.
  - All corrections go to `audit_log` with a reason.
- **Precedence:** never inferred from upload order or dates.
  - Changes are suggested only from explicit supersession language or clear administrative instructions.
  - A second version of a sheet or form waits as `pending_review` until an addendum instruction is accepted.
  - Anything else opens a side-by-side estimator decision.
- **Money:**
  - Only approved estimate lines carry money.
  - Base bid, alternates, allowances and unit prices are separate bid parts.
  - Margin = profit ÷ price. Markup is shown alongside for reference.
  - In labor-only mode, materials appear with purchase quantities but are charged at $0.

## Known limits (first release)

- **Uploads:** PDF, XLSX/XLSM and DOCX only. `.xls`, `.doc`, CAD, images, ZIP and CSV are rejected at upload with instructions.
- **Drawings:**
  - Measurement needs a calibrated sheet or viewport. A title-block scale must be confirmed before use.
  - Assisted recognition finds rectangles in vector PDFs only.
  - Curved or irregular shapes are traced manually as polygons.
- **XLSX forms:**
  - The header row must contain a *Description* column plus a Response/Yes-No and/or Amount column.
  - Writes go to a copy through openpyxl, which keeps formulas, merges, validations, styles and print setup but drops embedded images, charts and VBA.
  - Protected sheets are never written; their mapping must be approved.
  - Formula results aren't recalculated until the file is opened in Excel.
- **DOCX forms:** only forms laid out as a table with a Description column plus a Response and/or Amount column are filled. Narrative DOCX scopes are analysed for coverage but not filled in.
- **PDF forms:** a field must sit on the same line as its printed row, to the right of it; anything else stays unconfirmed. Text, combo/list and checkbox fields are supported. Radio groups with several pages per field and XFA forms are not. Field appearances are regenerated by the PDF viewer (`NeedAppearances`).
- **Extraction:** rule-based and tuned on conventional addendum and title-block wording ("ITEM 1-1:", "SHEET NO:"). Unusual layouts are flagged for manual entry rather than guessed.
- **Deferred:** AR measurement, live supplier pricing, CAD import, accounting integrations, billing and a hosted object store.
