"""Siding and exterior trim."""
import re

CODE = "siding_trim"
NAME = "Siding & Exterior Trim"

# Scope categories with the words that indicate them. Order matters for display.
CATEGORIES = {
    "siding": ["siding", "lap siding", "panel siding", "cladding", "fiber cement", "vinyl siding", "07 46"],
    "trim": ["trim", "corner board", "frieze", "fascia", "soffit", "band board", "casing"],
    "sealant": ["sealant", "caulk", "07 92"],
    "wrb": ["weather barrier", "weather-resistive", "house wrap", "housewrap", "wrb"],
    "flashing": ["flashing", "drip cap", "head flashing"],
    "access": ["lift", "access equipment", "staging", "scaffold", "aerial", "boom", "hoisting", "hoist"],
    "cleanup": ["cleanup", "clean up", "clean-up", "debris", "disposal", "dumpster"],
    "protection": ["protect", "protection"],
    "mockup": ["mockup", "mock-up"],
    "submittals": ["submittal", "shop drawing", "samples"],
    "phasing": ["phasing", "phase", "mobilization", "remobiliz"],
    "materials_by_others": ["owner-furnished", "owner furnished", "gc-furnished", "furnished by owner", "ofci"],
    "warranty": ["warranty"],
    "supervision": ["supervision", "foreman", "superintend"],
    "administrative": ["addend", "acknowledg", "bid bond", "insurance certificate"],
}

# Words that make a clause relevant to this trade at all.
RELEVANCE = [w for ws in CATEGORIES.values() for w in ws] + ["exterior"]
NOT_RELEVANT = ["roofing", "membrane roof", "plumbing", "electrical", "concrete", "masonry", "drywall"]

VERBS = {"furnish": ["furnish", "provide", "supply"], "install": ["install", "erect", "apply"]}

# Generic starter library for a newly licensed company. Deliberately NOT any
# customer's rates; every company is expected to replace these with its own.
STARTER_CREWS = [("INST", "Installer (per person) - EDIT ME", 2, "40.00", "0.30")]
STARTER_RATES = [
    ("SID-VINYL", "vinyl lap siding", "SF", "9", "person_hour", "INST", "0.10", "0", ["vinyl"]),
    ("SID-FC", "fiber cement lap siding", "SF", "6", "person_hour", "INST", "0.10", "0", ["fiber cement"]),
    ("TRIM-PVC", "cellular PVC exterior trim", "LF", "7", "person_hour", "INST", "0.05", "0", ["pvc", "trim"]),
]
STARTER_EQUIPMENT = [("LIFT", "Boom lift - EDIT ME", "WK", "0.00", ["lift", "boom", "aerial"])]

MATERIAL_CATS = {"siding", "trim", "sealant", "wrb", "flashing"}
SECTION_TITLES = {"siding": "Siding", "trim": "Exterior Trim", "sealant": "Sealants", "wrb": "Weather-Resistive Barrier",
                  "flashing": "Flashing", "access": "Access Equipment", "cleanup": "Cleanup & Disposal", "supervision": "Supervision",
                  "other": "General"}
TAKEOFF_CATEGORIES = ["siding", "trim", "opening", "count", "other"]

DEFAULT_SCOPE_SECTIONS = ["siding", "trim", "sealant", "wrb", "flashing", "access", "cleanup"]


def categorize(text: str) -> list[str]:
    t = text.lower()
    return [c for c, words in CATEGORIES.items() if any(w in t for w in words)]


def is_relevant(text: str) -> bool:
    t = text.lower()
    if any(w in t for w in RELEVANCE):
        return True
    return False


def split_obligations(text: str) -> list[dict]:
    """Split a compound requirement into individual verb/object obligations.
    "Furnish and install siding, trim, sealants, and access equipment" ->
    furnish siding, install siding, furnish trim, ... ."""
    t = text.strip()
    low = t.lower()
    verbs = [v for v, words in VERBS.items() if any(re.search(rf"\b{w}(?:es|s|ed|ing)?\b", low) for w in words)]
    # objects: take the clause after the last verb word, split on commas / "and"
    m = None
    for w in sum(VERBS.values(), []):
        for mm in re.finditer(rf"\b{w}(?:es|s|ed|ing)?\b", low):
            if m is None or mm.end() > m.end():
                m = mm
    tail = t[m.end():] if m else t
    tail = re.split(r"[.;:(]", tail)[0]
    parts = [p.strip(" ,") for p in re.split(r",|\band\b|\bincluding\b", tail, flags=re.I)]
    objs = []
    for p in parts:
        p = re.sub(r"^(all|the|any|required)\s+", "", p.strip(), flags=re.I).strip()
        if len(p) >= 3:
            objs.append(p)
    if not objs:
        objs = [t]
    if not verbs:
        verbs = ["provide"]
    out = []
    for o in objs:
        cats = categorize(o) or ["other"]
        for v in verbs:
            out.append({"key": f"{v}:{o.lower()}", "verb": v, "object": o, "category": cats[0]})
    return out


def assembly_for_material(material_text: str, rates: list) -> str | None:
    """Pick an assembly of this trade whose keywords appear in the description."""
    from . import common
    return common.assembly_for_material(material_text, rates, CODE)
