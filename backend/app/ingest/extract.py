"""Rule-based extraction over located text units.

A *unit* is {"text", "kind", "locator"} where kind/locator follow SourceRef.
All functions here are pure and deterministic so reprocessing the same input
produces identical results (and therefore no duplicate rows).
"""
from __future__ import annotations

import re

from .readers import SHEET_RE

DATE_RE = (r"(?:(?:January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2},?\s+\d{4}"
           r"|\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{2,4})")
TIME_RE = r"(?:\d{1,2}:\d{2}\s*(?:[AaPp]\.?[Mm]\.?)?(?:\s*(?:local time|EST|EDT|ET))?)"
SPEC_RE = r"\b(\d{2}\s\d{2}\s\d{2})\b"
SUPERSEDE_RE = re.compile(
    r"\b(delete[sd]?|replace[sd]?|supersede[sd]?|in (?:its|their) entirety|in lieu of|substitute[sd]?|void)\b", re.I)


def classify_document(filename: str, text: str, file_kind: str) -> tuple[str, str, int | None]:
    t = (text or "")[:6000].upper()
    fn = filename.upper()
    m = re.search(r"ADDENDUM\s*(?:NO\.?|NUMBER|#)?\s*(\d+)", t[:1500]) or re.search(r"ADDENDUM[\s_-]*(?:NO\.?)?[\s_-]*(\d+)", fn)
    if file_kind == "xlsx":
        if "BID FORM" in t or "BID FORM" in fn.replace("_", " ") or "SCOPE SHEET" in t or "SCOPE SHEET" in fn.replace("_", " "):
            return "bid_form", "high", None
        return "bid_form", "low", None
    hdr = re.search(r"^\s*ADDENDUM\s+(?:NO\.?|NUMBER|#)\s*(\d+)", t[:1500], re.M)
    is_sheet = re.search(rf"SHEET\s*(?:NO\.?|NUMBER)?\s*:\s*{SHEET_RE}", t)
    if hdr:
        return "addendum", "high", int(hdr.group(1))
    if is_sheet:
        return "drawings", "high", None
    if m and "ADDENDUM" in fn:
        return "addendum", "medium", int(m.group(1))
    if re.search(r"\bBID FORM\b|\bSCOPE SHEET\b|\bPROPOSAL FORM\b", t[:250]) or "BID_FORM" in fn or "BID FORM" in fn:
        return "bid_form", "high" if re.search(r"\bBID FORM\b", t[:250]) else "medium", None
    if "INVITATION TO BID" in t[:2000]:
        return "invitation_to_bid", "high", None
    if "INSTRUCTIONS TO BIDDERS" in t[:2000] or "BID INSTRUCTIONS" in t[:2000]:
        return "bid_instructions", "high", None
    if "SCOPE OF WORK" in t[:2000] or "SCOPE OF WORK" in fn.replace("_", " "):
        return "scope_of_work", "high", None
    if re.search(r"^\s*SECTION\s+\d{2}\s\d{2}\s\d{2}", t, re.M):
        return "specifications", "high", None
    if re.search(rf"SHEET\s*(?:NO\.?|NUMBER)?\s*:\s*{SHEET_RE}", t) or "DRAWING" in fn or re.search(r"\bSCALE\s*:", t):
        return "drawings", "medium", None
    return "unknown", "low", None


def extract_facts(units: list[dict]) -> list[dict]:
    """Spec sections, alternates, deadlines, acknowledgment requirements,
    precedence rules and attachment references."""
    facts = []
    for i, u in enumerate(units):
        text = u["text"].strip()
        if not text:
            continue
        m = re.match(r"^\s*SECTION\s+(\d{2}\s\d{2}\s\d{2})\s*[-–—:]?\s*(.*)$", text)  # headings are upper-case
        if m:
            facts.append({"kind": "spec_section", "key": m.group(1), "value": {"title": m.group(2).strip()}, "unit": i})
        for m in re.finditer(r"\bALTERNATE\s*(?:NO\.?\s*)?(\d+)\s*[:\-–—]\s*(.+)", text, re.I):
            facts.append({"kind": "alternate", "key": m.group(1), "value": {"description": m.group(2).strip()}, "unit": i})
        if re.search(r"\b(bids?\s+(?:are|is|shall be)?\s*due|bid due|due date|bid date|deadline|received (?:no later than|until|by))\b", text, re.I):
            dm = re.search(DATE_RE, text)
            if dm:
                tm = re.search(TIME_RE, text[dm.end():] + " " + text)
                when = dm.group(0) + (f" {tm.group(0).strip()}" if tm else "")
                facts.append({"kind": "deadline", "key": f"bid_due:{i}", "value": {"when": when, "text": text}, "unit": i})
        if re.search(r"\backnowledg", text, re.I):
            facts.append({"kind": "acknowledgment_requirement", "key": f"ack:{i}", "value": {"text": text}, "unit": i})
        if re.search(r"\b(precedence|shall govern|govern over|supersede)\b", text, re.I) and not re.match(r"^\s*ITEM", text, re.I):
            facts.append({"kind": "precedence_rule", "key": f"prec:{i}", "value": {"text": text}, "unit": i})
        for ref in attachment_references(text):
            facts.append({"kind": "attachment_reference", "key": f"{ref['type']}:{ref['ref']}", "value": ref | {"text": text}, "unit": i})
    return facts


def attachment_references(text: str) -> list[dict]:
    out = []
    for m in re.finditer(rf"\battached\s+(?:revised\s+|reissued\s+)?(?:drawing\s+|sheet\s+)?({SHEET_RE})\b", text, re.I):
        out.append({"type": "sheet", "ref": m.group(1).upper()})
    for m in re.finditer(rf"\b(?:revised|reissued)\s+(?:drawing\s+|sheet\s+)?({SHEET_RE})\b[^.]*\battached\b", text, re.I):
        out.append({"type": "sheet", "ref": m.group(1).upper()})
    for m in re.finditer(r"\battached\s+(?:revised\s+)?Section\s+(\d{2}\s\d{2}\s\d{2})", text, re.I):
        out.append({"type": "spec_section", "ref": m.group(1)})
    for m in re.finditer(r"Section\s+(\d{2}\s\d{2}\s\d{2})(?:(?!Section)[^.])*\(attached\)", text, re.I):
        out.append({"type": "spec_section", "ref": m.group(1)})
    if re.search(r"\b(attached|enclosed)\b[^.]*\bbid form\b|\bbid form\b[^.]*\b(attached|enclosed)\b", text, re.I):
        out.append({"type": "bid_form", "ref": "bid_form"})
    seen, uniq = set(), []
    for r in out:
        k = (r["type"], r["ref"])
        if k not in seen:
            seen.add(k)
            uniq.append(r)
    return uniq


ITEM_RE = re.compile(r"^\s*(?:ITEM\s+(?:NO\.?\s*)?)?((?:[A-Z]?\d+)[-.]\d+)\s*[:.)\-–]\s*(.*)$", re.I)


def extract_addendum_items(units: list[dict]) -> list[dict]:
    """Split an addendum into separately identified items. Continuation lines
    are attached to the open item; headers before the first item are skipped."""
    items: list[dict] = []
    cur = None
    for i, u in enumerate(units):
        t = u["text"].strip()
        if not t:
            continue
        m = ITEM_RE.match(t)
        if m and re.match(r"^\s*ITEM", t, re.I) or (m and re.match(r"^\s*\d+-\d+\s*[:.)]", t)):
            cur = {"item_identifier": m.group(1), "lines": [m.group(2)], "units": [i]}
            items.append(cur)
        elif cur is not None:
            if re.match(r"^\s*(END OF ADDENDUM|ATTACHMENTS?\s*:)", t, re.I) or re.match(r"^\s*SECTION\s+\d{2}\s\d{2}\s\d{2}", t):
                cur = None
                continue
            cur["lines"].append(t)
            cur["units"].append(i)
    for it in items:
        it["text"] = " ".join(x for x in it["lines"] if x).strip()
    return items


def classify_instruction(text: str) -> dict:
    t = text
    low = t.lower()
    sheets = sorted(set(m.upper() for m in re.findall(rf"\b({SHEET_RE})\b", t) if re.match(r"^[A-Z]", m)))
    sheets = [s for s in sheets if "-" in s or re.match(r"^[A-Z]{1,2}\d{3}$", s)]
    specs = sorted(set(re.findall(SPEC_RE, t)))
    actions = []
    if re.search(r"\b(bid date|due date|bids? (?:are|is|shall be) (?:now )?due|bid deadline|deadline)\b", low):
        actions.append("deadline_change")
    if re.search(r"\bbid form\b", low) and re.search(r"\b(replace|revised|attached|substitute|supersede)", low):
        actions.append("replace_bid_form")
    if sheets and re.search(r"\b(replace|reissued|revised sheet|revised drawing|attached revised)\b", low):
        actions.append("replace_sheet")
    if re.search(r"\bdetail\b", low) and re.search(r"\brevis", low):
        actions.append("revise_detail")
    if specs and re.search(r"\b(delete|replace|substitute|revise|add|modify|in lieu of)", low):
        actions.append("spec_change")
    if re.search(r"\balternate\b", low) and re.search(r"\b(add|new|introduce|provide)\b", low):
        actions.append("add_alternate")
    if re.search(r"\b(shall|must|is required to)\s+(carry|include|provide|furnish)\b", low) or \
            (re.search(r"\b(break ?out|breakout)\b", low) and "replace_bid_form" not in actions):
        actions.append("add_requirement")
    if re.search(r"\bclarif", low) or not actions:
        actions.append("clarification")
    dm = re.search(DATE_RE, t) if "deadline_change" in actions else None
    tm = re.search(TIME_RE, t[dm.end():]) if dm else None
    return {
        "action_types": actions,
        "referenced_sheets": sheets,
        "referenced_specs": specs,
        "referenced_attachments": attachment_references(t),
        "new_deadline": (dm.group(0) + (f" {tm.group(0).strip()}" if tm else "")) if dm else None,
        "requires_acknowledgment": bool(re.search(r"\backnowledg", low)),
        "explicit_supersession": bool(SUPERSEDE_RE.search(t)),
    }


def material_from_spec_title(title: str) -> str:
    return re.sub(r"\s+", " ", title or "").strip().title()
