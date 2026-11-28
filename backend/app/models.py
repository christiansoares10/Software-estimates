"""Data model.

Every tenant-owned row carries ``company_id``. API code never loads a row by id
alone; it goes through ``services.tenancy.get_owned`` which adds the company
filter, so one subcontractor can never read another's drawings, rates or
exports. Trade-specific behaviour lives in ``app/trades`` and is selected by
``trade_code`` so new trades plug in without schema changes.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import (
    JSON, Boolean, DateTime, ForeignKey, Integer, Numeric, String, Text, UniqueConstraint, Index,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


def uid() -> str:
    return uuid.uuid4().hex


def now() -> datetime:
    return datetime.now(timezone.utc)


Money = Numeric(14, 2)
Qty = Numeric(14, 4)


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)


# --------------------------------------------------------------------------- tenancy
class Company(Base, TimestampMixin):
    __tablename__ = "companies"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    name: Mapped[str] = mapped_column(String(200))
    slug: Mapped[str] = mapped_column(String(80), unique=True)
    # Pricing policy. Margin is profit / price; markup would be profit / cost.
    overhead_pct: Mapped[Decimal] = mapped_column(Numeric(6, 4), default=Decimal("0.10"))
    target_margin_pct: Mapped[Decimal] = mapped_column(Numeric(6, 4), default=Decimal("0.15"))
    proposal_template: Mapped[dict] = mapped_column(JSON, default=dict)


class User(Base, TimestampMixin):
    __tablename__ = "users"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    company_id: Mapped[str] = mapped_column(ForeignKey("companies.id"), index=True)
    email: Mapped[str] = mapped_column(String(200), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    role: Mapped[str] = mapped_column(String(30), default="estimator")  # admin | estimator | viewer
    password_hash: Mapped[str] = mapped_column(String(300))
    active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    company: Mapped[Company] = relationship()


class AuthSession(Base):
    __tablename__ = "auth_sessions"
    token: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


# --------------------------------------------------------------------------- company rate library
class Crew(Base, TimestampMixin):
    __tablename__ = "crews"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    company_id: Mapped[str] = mapped_column(ForeignKey("companies.id"), index=True)
    code: Mapped[str] = mapped_column(String(40))
    name: Mapped[str] = mapped_column(String(200))
    size: Mapped[int] = mapped_column(Integer, default=1)
    base_wage: Mapped[Decimal] = mapped_column(Money)          # $/person-hour before burden
    burden_pct: Mapped[Decimal] = mapped_column(Numeric(6, 4))  # payroll taxes, insurance, benefits
    overtime_factor: Mapped[Decimal] = mapped_column(Numeric(6, 4), default=Decimal("1.5"))
    __table_args__ = (UniqueConstraint("company_id", "code"),)


class ProductionRate(Base, TimestampMixin):
    """Company-specific productivity for an assembly. ``basis`` makes the unit
    explicit: units per person-hour vs units per crew-hour."""
    __tablename__ = "production_rates"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    company_id: Mapped[str] = mapped_column(ForeignKey("companies.id"), index=True)
    trade_code: Mapped[str] = mapped_column(String(40))
    assembly_code: Mapped[str] = mapped_column(String(60))
    description: Mapped[str] = mapped_column(String(300))
    unit: Mapped[str] = mapped_column(String(10))  # SF | LF | EA
    rate: Mapped[Decimal] = mapped_column(Qty)
    basis: Mapped[str] = mapped_column(String(20), default="person_hour")  # person_hour | crew_hour
    crew_code: Mapped[str] = mapped_column(String(40))
    waste_pct: Mapped[Decimal] = mapped_column(Numeric(6, 4), default=Decimal("0"))
    material_unit_cost: Mapped[Decimal] = mapped_column(Money, default=Decimal("0"))
    material_keywords: Mapped[list] = mapped_column(JSON, default=list)  # e.g. ["fiber cement"]
    notes: Mapped[str] = mapped_column(Text, default="")
    __table_args__ = (UniqueConstraint("company_id", "assembly_code"),)


class EquipmentRate(Base, TimestampMixin):
    __tablename__ = "equipment_rates"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    company_id: Mapped[str] = mapped_column(ForeignKey("companies.id"), index=True)
    code: Mapped[str] = mapped_column(String(40))
    description: Mapped[str] = mapped_column(String(300))
    unit: Mapped[str] = mapped_column(String(10), default="WK")
    rate: Mapped[Decimal] = mapped_column(Money)
    keywords: Mapped[list] = mapped_column(JSON, default=list)
    __table_args__ = (UniqueConstraint("company_id", "code"),)


# --------------------------------------------------------------------------- projects & documents
class Project(Base, TimestampMixin):
    __tablename__ = "projects"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    company_id: Mapped[str] = mapped_column(ForeignKey("companies.id"), index=True)
    name: Mapped[str] = mapped_column(String(300))
    gc_name: Mapped[str] = mapped_column(String(300), default="")
    location: Mapped[str] = mapped_column(String(300), default="")
    trade_code: Mapped[str] = mapped_column(String(40), default="siding_trim")
    pricing_mode: Mapped[str] = mapped_column(String(30), default="labor_only")  # labor_only | labor_materials
    bid_due_at: Mapped[str | None] = mapped_column(String(60), nullable=True)
    bid_due_source_ref_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    bid_due_history: Mapped[list] = mapped_column(JSON, default=list)
    is_sample: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(30), default="open")


class Document(Base, TimestampMixin):
    """Immutable original bytes. A document id is a stable *document version*:
    a revised file is a new Document, never an overwrite."""
    __tablename__ = "documents"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    company_id: Mapped[str] = mapped_column(ForeignKey("companies.id"), index=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    filename: Mapped[str] = mapped_column(String(400))
    content_type: Mapped[str] = mapped_column(String(100))
    file_kind: Mapped[str] = mapped_column(String(10))  # pdf | xlsx | docx
    sha256: Mapped[str] = mapped_column(String(64))
    size: Mapped[int] = mapped_column(Integer)
    storage_key: Mapped[str] = mapped_column(String(300))
    doc_type: Mapped[str] = mapped_column(String(40), default="unknown")
    # drawings | specifications | invitation_to_bid | bid_instructions | scope_of_work | addendum | bid_form | unknown
    doc_type_confidence: Mapped[str] = mapped_column(String(10), default="low")
    addendum_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(30), default="uploaded")
    page_count: Mapped[int] = mapped_column(Integer, default=0)
    uploaded_by: Mapped[str | None] = mapped_column(String(32), nullable=True)
    possible_revision_of_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    processing_notes: Mapped[list] = mapped_column(JSON, default=list)
    is_sample: Mapped[bool] = mapped_column(Boolean, default=False)
    reviewed: Mapped[bool] = mapped_column(Boolean, default=False)
    reviewed_by: Mapped[str | None] = mapped_column(String(32), nullable=True)
    __table_args__ = (UniqueConstraint("project_id", "sha256", name="uq_doc_project_sha"),)


class DocumentPage(Base):
    __tablename__ = "document_pages"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    company_id: Mapped[str] = mapped_column(ForeignKey("companies.id"), index=True)
    document_id: Mapped[str] = mapped_column(ForeignKey("documents.id"), index=True)
    page_index: Mapped[int] = mapped_column(Integer)  # 0-based; for xlsx: sheet index
    label: Mapped[str] = mapped_column(String(200), default="")  # xlsx sheet name / docx "body"
    width: Mapped[float] = mapped_column(Numeric(10, 2), default=0)
    height: Mapped[float] = mapped_column(Numeric(10, 2), default=0)
    rotation: Mapped[int] = mapped_column(Integer, default=0)  # viewer rotation chosen by estimator
    text: Mapped[str] = mapped_column(Text, default="")
    words: Mapped[list] = mapped_column(JSON, default=list)  # [{t, x0, top, x1, bottom}]
    rects: Mapped[list] = mapped_column(JSON, default=list)  # vector rectangles for assisted takeoff
    is_scanned: Mapped[bool] = mapped_column(Boolean, default=False)
    ocr_status: Mapped[str] = mapped_column(String(30), default="not_needed")  # not_needed|done|unavailable|failed
    unreadable: Mapped[bool] = mapped_column(Boolean, default=False)
    sheet_number: Mapped[str | None] = mapped_column(String(40), nullable=True)
    sheet_title: Mapped[str | None] = mapped_column(String(300), nullable=True)
    revision: Mapped[str | None] = mapped_column(String(40), nullable=True)
    issue_date: Mapped[str | None] = mapped_column(String(40), nullable=True)
    scale_text: Mapped[str | None] = mapped_column(String(80), nullable=True)
    is_typical_detail: Mapped[bool] = mapped_column(Boolean, default=False)
    index_confidence: Mapped[str] = mapped_column(String(10), default="low")
    render_key: Mapped[str | None] = mapped_column(String(300), nullable=True)
    __table_args__ = (UniqueConstraint("document_id", "page_index"),)


class SourceRef(Base):
    """A stable pointer into an immutable document version.
    locator: pdf -> {page, bbox:[x0,top,x1,bottom]}; xlsx -> {sheet, cell};
             docx -> {paragraph} or {table, row}."""
    __tablename__ = "source_refs"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    company_id: Mapped[str] = mapped_column(ForeignKey("companies.id"), index=True)
    document_id: Mapped[str] = mapped_column(ForeignKey("documents.id"), index=True)
    kind: Mapped[str] = mapped_column(String(20))  # pdf_region | xlsx_cell | docx_paragraph | docx_table_row
    locator: Mapped[dict] = mapped_column(JSON)
    excerpt: Mapped[str] = mapped_column(Text, default="")
    natural_key: Mapped[str] = mapped_column(String(300))
    __table_args__ = (UniqueConstraint("document_id", "natural_key"),)


class DocumentFact(Base, TimestampMixin):
    """Indexed facts: spec sections, alternates, deadlines, attachment references,
    acknowledgment requirements, precedence rules."""
    __tablename__ = "document_facts"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    company_id: Mapped[str] = mapped_column(ForeignKey("companies.id"), index=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    document_id: Mapped[str] = mapped_column(ForeignKey("documents.id"), index=True)
    kind: Mapped[str] = mapped_column(String(40))
    key: Mapped[str] = mapped_column(String(200))
    value: Mapped[dict] = mapped_column(JSON, default=dict)
    source_ref_id: Mapped[str | None] = mapped_column(ForeignKey("source_refs.id"), nullable=True)
    confidence: Mapped[str] = mapped_column(String(10), default="medium")
    __table_args__ = (UniqueConstraint("document_id", "kind", "key"),)


class Sheet(Base):
    """A logical drawing sheet (e.g. A-402) with its version history."""
    __tablename__ = "sheets"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    company_id: Mapped[str] = mapped_column(ForeignKey("companies.id"), index=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    sheet_number: Mapped[str] = mapped_column(String(40))
    title: Mapped[str] = mapped_column(String(300), default="")
    __table_args__ = (UniqueConstraint("project_id", "sheet_number"),)


class SheetVersion(Base, TimestampMixin):
    __tablename__ = "sheet_versions"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    company_id: Mapped[str] = mapped_column(ForeignKey("companies.id"), index=True)
    sheet_id: Mapped[str] = mapped_column(ForeignKey("sheets.id"), index=True)
    page_id: Mapped[str] = mapped_column(ForeignKey("document_pages.id"), unique=True)
    revision: Mapped[str | None] = mapped_column(String(40), nullable=True)
    issue_date: Mapped[str | None] = mapped_column(String(40), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="current")  # current | superseded | pending_review
    superseded_by_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    introduced_by_instruction_id: Mapped[str | None] = mapped_column(String(32), nullable=True)


# --------------------------------------------------------------------------- addenda
class AddendumInstruction(Base, TimestampMixin):
    __tablename__ = "addendum_instructions"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    company_id: Mapped[str] = mapped_column(ForeignKey("companies.id"), index=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    document_id: Mapped[str] = mapped_column(ForeignKey("documents.id"), index=True)
    addendum_number: Mapped[int] = mapped_column(Integer)
    item_identifier: Mapped[str] = mapped_column(String(40))
    action_types: Mapped[list] = mapped_column(JSON, default=list)
    text: Mapped[str] = mapped_column(Text)
    source_ref_id: Mapped[str] = mapped_column(ForeignKey("source_refs.id"))
    affected_trade: Mapped[str | None] = mapped_column(String(40), nullable=True)
    trade_relevant: Mapped[bool] = mapped_column(Boolean, default=True)
    referenced_sheets: Mapped[list] = mapped_column(JSON, default=list)
    referenced_specs: Mapped[list] = mapped_column(JSON, default=list)
    referenced_attachments: Mapped[list] = mapped_column(JSON, default=list)
    new_deadline: Mapped[str | None] = mapped_column(String(60), nullable=True)
    requires_acknowledgment: Mapped[bool] = mapped_column(Boolean, default=False)
    explicit_supersession: Mapped[bool] = mapped_column(Boolean, default=False)
    precedence_basis: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(30), default="pending_review")
    __table_args__ = (UniqueConstraint("document_id", "item_identifier"),)


class SuggestedChange(Base, TimestampMixin):
    """One row on the revision impact screen."""
    __tablename__ = "suggested_changes"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    company_id: Mapped[str] = mapped_column(ForeignKey("companies.id"), index=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    instruction_id: Mapped[str] = mapped_column(ForeignKey("addendum_instructions.id"), index=True)
    change_key: Mapped[str] = mapped_column(String(80))
    change_type: Mapped[str] = mapped_column(String(40))
    # change_material | set_deadline | replace_sheet | replace_bid_form | add_requirement | clarification | add_alternate
    title: Mapped[str] = mapped_column(String(400))
    original_condition: Mapped[str] = mapped_column(Text, default="")
    revised_condition: Mapped[str] = mapped_column(Text, default="")
    params: Mapped[dict] = mapped_column(JSON, default=dict)
    source_ref_ids: Mapped[list] = mapped_column(JSON, default=list)
    impact: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(20), default="pending")  # pending | accepted | rejected | blocked
    decision_reason: Mapped[str] = mapped_column(Text, default="")
    reviewer_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    open_questions: Mapped[list] = mapped_column(JSON, default=list)
    __table_args__ = (UniqueConstraint("instruction_id", "change_key"),)


# --------------------------------------------------------------------------- issues, decisions, RFIs
class Issue(Base, TimestampMixin):
    """Flags, estimator decisions and RFIs in one queue. ``blocking`` issues
    prevent final approval of the scope they are attached to."""
    __tablename__ = "issues"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    company_id: Mapped[str] = mapped_column(ForeignKey("companies.id"), index=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    kind: Mapped[str] = mapped_column(String(40))
    # unreadable_page | missing_attachment | uncertain_extraction | scale_uncertain | precedence_ambiguous |
    # scope_gap | compound_answer | mismatch | unpriced_row | undispositioned_cost | decision | rfi | form_row_changed
    category: Mapped[str] = mapped_column(String(20), default="flag")  # flag | decision | rfi
    severity: Mapped[str] = mapped_column(String(20), default="warning")  # info | warning | blocking
    title: Mapped[str] = mapped_column(String(400))
    detail: Mapped[str] = mapped_column(Text, default="")
    source_ref_ids: Mapped[list] = mapped_column(JSON, default=list)
    affected_scope_keywords: Mapped[list] = mapped_column(JSON, default=list)
    related_type: Mapped[str | None] = mapped_column(String(40), nullable=True)
    related_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    dedupe_key: Mapped[str] = mapped_column(String(300))
    status: Mapped[str] = mapped_column(String(20), default="open")  # open | resolved
    resolution: Mapped[str] = mapped_column(Text, default="")
    resolution_type: Mapped[str | None] = mapped_column(String(40), nullable=True)
    resolved_by: Mapped[str | None] = mapped_column(String(32), nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    suggestion: Mapped[str] = mapped_column(Text, default="")
    __table_args__ = (UniqueConstraint("project_id", "dedupe_key"),)


# --------------------------------------------------------------------------- takeoff
class Calibration(Base, TimestampMixin):
    __tablename__ = "calibrations"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    company_id: Mapped[str] = mapped_column(ForeignKey("companies.id"), index=True)
    page_id: Mapped[str] = mapped_column(ForeignKey("document_pages.id"), index=True)
    name: Mapped[str] = mapped_column(String(120), default="Sheet")
    viewport_bbox: Mapped[list | None] = mapped_column(JSON, nullable=True)  # null = whole sheet
    method: Mapped[str] = mapped_column(String(30))  # known_dimension | title_block
    p1: Mapped[list | None] = mapped_column(JSON, nullable=True)
    p2: Mapped[list | None] = mapped_column(JSON, nullable=True)
    real_length_ft: Mapped[Decimal | None] = mapped_column(Qty, nullable=True)
    feet_per_point: Mapped[Decimal] = mapped_column(Numeric(18, 10))
    confidence: Mapped[str] = mapped_column(String(10), default="high")
    confirmed: Mapped[bool] = mapped_column(Boolean, default=False)
    confirmed_by: Mapped[str | None] = mapped_column(String(32), nullable=True)


class TakeoffItem(Base, TimestampMixin):
    __tablename__ = "takeoff_items"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    company_id: Mapped[str] = mapped_column(ForeignKey("companies.id"), index=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    trade_code: Mapped[str] = mapped_column(String(40), default="siding_trim")
    building: Mapped[str] = mapped_column(String(80), default="")
    elevation: Mapped[str] = mapped_column(String(80), default="")
    level: Mapped[str] = mapped_column(String(80), default="")
    category: Mapped[str] = mapped_column(String(30))  # siding | trim | opening | count | other
    assembly_code: Mapped[str] = mapped_column(String(60), default="")
    material: Mapped[str] = mapped_column(String(200), default="")
    measure_type: Mapped[str] = mapped_column(String(10))  # area | linear | count
    unit: Mapped[str] = mapped_column(String(10))
    page_id: Mapped[str | None] = mapped_column(ForeignKey("document_pages.id"), nullable=True)
    calibration_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    geometry: Mapped[list] = mapped_column(JSON, default=list)  # [[x,y],...] in PDF points
    parent_id: Mapped[str | None] = mapped_column(String(32), nullable=True)  # opening deducts from parent
    deduct: Mapped[bool] = mapped_column(Boolean, default=False)
    multiplier: Mapped[Decimal] = mapped_column(Qty, default=Decimal("1"))
    multiplier_reason: Mapped[str] = mapped_column(String(300), default="")
    measured_quantity: Mapped[Decimal] = mapped_column(Qty, default=Decimal("0"))
    override_quantity: Mapped[Decimal | None] = mapped_column(Qty, nullable=True)
    override_reason: Mapped[str] = mapped_column(Text, default="")
    waste_pct: Mapped[Decimal | None] = mapped_column(Numeric(6, 4), nullable=True)
    dedupe_key: Mapped[str | None] = mapped_column(String(120), nullable=True)
    source: Mapped[str] = mapped_column(String(20), default="manual")  # manual | assisted | scripted_demo
    scope_refs: Mapped[list] = mapped_column(JSON, default=list)  # source_ref ids: finish tag, schedule, spec
    label: Mapped[str] = mapped_column(String(200), default="")
    is_current: Mapped[bool] = mapped_column(Boolean, default=True)
    superseded_by_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    revised_by_change_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="draft")  # draft | approved
    __table_args__ = (Index("ix_takeoff_current", "project_id", "is_current"),)


# --------------------------------------------------------------------------- estimate
class Estimate(Base, TimestampMixin):
    __tablename__ = "estimates"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    company_id: Mapped[str] = mapped_column(ForeignKey("companies.id"), index=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    version_no: Mapped[int] = mapped_column(Integer)
    parent_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="draft")  # draft | approved | submitted | superseded
    pricing_mode: Mapped[str] = mapped_column(String(30))
    overhead_pct: Mapped[Decimal] = mapped_column(Numeric(6, 4))
    margin_pct: Mapped[Decimal] = mapped_column(Numeric(6, 4))
    reason: Mapped[str] = mapped_column(Text, default="")
    totals: Mapped[dict] = mapped_column(JSON, default=dict)
    stale: Mapped[bool] = mapped_column(Boolean, default=False)
    stale_reason: Mapped[str] = mapped_column(Text, default="")
    approved_by: Mapped[str | None] = mapped_column(String(32), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    __table_args__ = (UniqueConstraint("project_id", "version_no"),)


class EstimateLine(Base, TimestampMixin):
    __tablename__ = "estimate_lines"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    company_id: Mapped[str] = mapped_column(ForeignKey("companies.id"), index=True)
    estimate_id: Mapped[str] = mapped_column(ForeignKey("estimates.id"), index=True)
    line_key: Mapped[str] = mapped_column(String(120))
    sort: Mapped[int] = mapped_column(Integer, default=0)
    bid_part: Mapped[str] = mapped_column(String(40), default="base")  # base | alternate:N | allowance:X | unit_price:X
    cost_type: Mapped[str] = mapped_column(String(20))  # labor | material | equipment | supervision | other
    scope_category: Mapped[str] = mapped_column(String(40), default="")  # siding | trim | access | sealant ...
    description: Mapped[str] = mapped_column(String(400))
    assembly_code: Mapped[str | None] = mapped_column(String(60), nullable=True)
    takeoff_item_ids: Mapped[list] = mapped_column(JSON, default=list)
    quantity: Mapped[Decimal] = mapped_column(Qty, default=Decimal("0"))
    unit: Mapped[str] = mapped_column(String(10), default="")
    productivity: Mapped[Decimal | None] = mapped_column(Qty, nullable=True)
    productivity_basis: Mapped[str | None] = mapped_column(String(20), nullable=True)
    crew_size: Mapped[int | None] = mapped_column(Integer, nullable=True)
    labor_rate: Mapped[Decimal | None] = mapped_column(Money, nullable=True)  # burdened $/person-hour
    person_hours: Mapped[Decimal] = mapped_column(Qty, default=Decimal("0"))
    unit_cost: Mapped[Decimal | None] = mapped_column(Money, nullable=True)
    purchase_quantity: Mapped[Decimal | None] = mapped_column(Qty, nullable=True)
    furnished_by: Mapped[str] = mapped_column(String(20), default="sub")  # sub | gc | owner
    cost: Mapped[Decimal] = mapped_column(Money, default=Decimal("0"))
    assumptions: Mapped[dict] = mapped_column(JSON, default=dict)
    manual_overrides: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(20), default="proposed")  # proposed | approved
    __table_args__ = (UniqueConstraint("estimate_id", "line_key"),)


# --------------------------------------------------------------------------- GC scope & bid form
class ScopeForm(Base, TimestampMixin):
    __tablename__ = "scope_forms"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    company_id: Mapped[str] = mapped_column(ForeignKey("companies.id"), index=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    document_id: Mapped[str] = mapped_column(ForeignKey("documents.id"), unique=True)
    source: Mapped[str] = mapped_column(String(20))  # narrative | form
    format: Mapped[str] = mapped_column(String(20))  # xlsx | docx | pdf_fillable | pdf_flat
    version_no: Mapped[int] = mapped_column(Integer, default=1)
    is_current: Mapped[bool] = mapped_column(Boolean, default=True)
    status: Mapped[str] = mapped_column(String(30), default="current")  # current | pending_replacement | superseded
    superseded_by_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    replaced_by_instruction_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    response_mapping_confirmed: Mapped[bool] = mapped_column(Boolean, default=False)


class ScopeRow(Base, TimestampMixin):
    __tablename__ = "scope_rows"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    company_id: Mapped[str] = mapped_column(ForeignKey("companies.id"), index=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    form_id: Mapped[str] = mapped_column(ForeignKey("scope_forms.id"), index=True)
    row_key: Mapped[str] = mapped_column(String(60))
    order_index: Mapped[int] = mapped_column(Integer)
    row_kind: Mapped[str] = mapped_column(String(30), default="clause")
    # clause | question | amount | alternate | allowance | unit_price | breakout | header
    original_text: Mapped[str] = mapped_column(Text)
    source_ref_id: Mapped[str | None] = mapped_column(ForeignKey("source_refs.id"), nullable=True)
    response_type: Mapped[str | None] = mapped_column(String(30), nullable=True)  # choice | amount | text | none
    answer_choices: Mapped[list] = mapped_column(JSON, default=list)
    response_cell: Mapped[str | None] = mapped_column(String(40), nullable=True)  # "Sheet!C7"
    response_cell_confirmed: Mapped[bool] = mapped_column(Boolean, default=False)
    amount_cell: Mapped[str | None] = mapped_column(String(40), nullable=True)
    notes_cell: Mapped[str | None] = mapped_column(String(40), nullable=True)
    trade_relevant: Mapped[bool] = mapped_column(Boolean, default=True)
    categories: Mapped[list] = mapped_column(JSON, default=list)
    obligations: Mapped[list] = mapped_column(JSON, default=list)
    # [{key, verb, object, category, covered, basis, estimate_line_ids}]
    internal_status: Mapped[str] = mapped_column(String(30), default="clarification_required")
    # included | excluded | by_others | alternate | allowance | not_applicable | partial | clarification_required
    internal_status_source: Mapped[str] = mapped_column(String(20), default="suggested")  # suggested | estimator
    linked_clause_ids: Mapped[list] = mapped_column(JSON, default=list)
    linked_takeoff_ids: Mapped[list] = mapped_column(JSON, default=list)
    linked_estimate_line_keys: Mapped[list] = mapped_column(JSON, default=list)
    linked_instruction_ids: Mapped[list] = mapped_column(JSON, default=list)
    proposal_section: Mapped[str | None] = mapped_column(String(80), nullable=True)
    proposed_answer: Mapped[str | None] = mapped_column(Text, nullable=True)
    proposed_amount: Mapped[Decimal | None] = mapped_column(Money, nullable=True)
    proposed_note: Mapped[str] = mapped_column(Text, default="")
    answer_basis: Mapped[str] = mapped_column(Text, default="")
    answer_status: Mapped[str] = mapped_column(String(20), default="pending")  # pending | drafted | needs_review | approved
    reviewer_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    stale: Mapped[bool] = mapped_column(Boolean, default=False)
    stale_reason: Mapped[str] = mapped_column(Text, default="")
    change_flag: Mapped[str | None] = mapped_column(String(20), nullable=True)  # added | deleted | changed | unchanged
    carried_from_row_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    included_in_base: Mapped[bool] = mapped_column(Boolean, default=False)  # breakouts
    disclosure_approved: Mapped[bool] = mapped_column(Boolean, default=False)
    __table_args__ = (UniqueConstraint("form_id", "row_key"),)


# --------------------------------------------------------------------------- proposal & package
class Proposal(Base, TimestampMixin):
    __tablename__ = "proposals"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    company_id: Mapped[str] = mapped_column(ForeignKey("companies.id"), index=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    estimate_id: Mapped[str] = mapped_column(ForeignKey("estimates.id"))
    version_no: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20), default="draft")  # draft | approved | submitted | superseded
    content: Mapped[dict] = mapped_column(JSON, default=dict)
    stale: Mapped[bool] = mapped_column(Boolean, default=False)
    stale_reason: Mapped[str] = mapped_column(Text, default="")
    approved_by: Mapped[str | None] = mapped_column(String(32), nullable=True)
    __table_args__ = (UniqueConstraint("project_id", "version_no"),)


class ExportFile(Base, TimestampMixin):
    __tablename__ = "export_files"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    company_id: Mapped[str] = mapped_column(ForeignKey("companies.id"), index=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    package_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    kind: Mapped[str] = mapped_column(String(40))
    audience: Mapped[str] = mapped_column(String(20))  # internal | client
    filename: Mapped[str] = mapped_column(String(300))
    storage_key: Mapped[str] = mapped_column(String(300))
    is_draft: Mapped[bool] = mapped_column(Boolean, default=True)
    sha256: Mapped[str] = mapped_column(String(64))


class SubmissionPackage(Base, TimestampMixin):
    __tablename__ = "submission_packages"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    company_id: Mapped[str] = mapped_column(ForeignKey("companies.id"), index=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    status: Mapped[str] = mapped_column(String(20))  # draft | final
    estimate_id: Mapped[str] = mapped_column(String(32))
    proposal_id: Mapped[str] = mapped_column(String(32))
    form_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    signed_off_by: Mapped[str | None] = mapped_column(String(32), nullable=True)
    signed_off_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    signoff_statement: Mapped[str] = mapped_column(Text, default="")
    checks: Mapped[dict] = mapped_column(JSON, default=dict)


# --------------------------------------------------------------------------- jobs & audit
class Job(Base, TimestampMixin):
    __tablename__ = "jobs"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    company_id: Mapped[str] = mapped_column(ForeignKey("companies.id"), index=True)
    project_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    kind: Mapped[str] = mapped_column(String(40))
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(20), default="queued")  # queued | running | succeeded | failed
    progress: Mapped[int] = mapped_column(Integer, default=0)
    message: Mapped[str] = mapped_column(Text, default="Queued")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3)
    error: Mapped[str] = mapped_column(Text, default="")


class AuditLog(Base):
    __tablename__ = "audit_log"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    company_id: Mapped[str] = mapped_column(ForeignKey("companies.id"), index=True)
    project_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    user_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    entity: Mapped[str] = mapped_column(String(40))
    entity_id: Mapped[str] = mapped_column(String(32))
    action: Mapped[str] = mapped_column(String(60))
    before: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    after: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    reason: Mapped[str] = mapped_column(Text, default="")
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
