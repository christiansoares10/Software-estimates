"""Finish carpentry (interior trim, doors, millwork installation)."""
from . import common

CODE = "finish_carpentry"
NAME = "Finish Carpentry"

CATEGORIES = {
    "base": ["base", "baseboard", "base board", "base trim", "shoe mold"],
    "casing": ["casing", "door trim", "window trim", "jamb extension", "extension jamb"],
    "crown": ["crown", "cornice"],
    "chair_rail": ["chair rail", "picture rail"],
    "paneling": ["wainscot", "paneling", "panelling", "wall panel", "beadboard"],
    "doors": ["door", "doors", "prehung", "pre-hung", "slab", "bifold", "bi-fold", "pocket door", "barn door", "08 14"],
    "hardware": ["hardware", "lockset", "hinge", "door stop", "08 71"],
    "windows": ["window stool", "stool", "apron", "sill"],
    "closets": ["closet", "shelf", "shelving", "rod", "wire shelving", "pantry"],
    "stairs": ["stair", "tread", "riser", "handrail", "balust", "newel", "guardrail", "railing"],
    "millwork": ["millwork", "built-in", "built in", "06 20", "06 22", "finish carpentry", "interior trim", "casework"],
    "cabinets": ["cabinet", "vanity", "vanities", "06 41", "countertop"],
    "accessories": ["toilet accessor", "grab bar", "mirror", "10 28", "corner guard"],
    "blocking": ["blocking", "backing"],
    "protection": ["protect", "protection"],
    "cleanup": ["cleanup", "clean up", "clean-up", "debris", "disposal", "dumpster"],
    "submittals": ["submittal", "shop drawing", "samples"],
    "mockup": ["mockup", "mock-up"],
    "punch": ["punch"],
    "access": ["lift", "scaffold", "staging", "hoist"],
    "phasing": ["phasing", "phase", "mobilization", "remobiliz"],
    "materials_by_others": ["owner-furnished", "owner furnished", "gc-furnished", "furnished by owner", "ofci"],
    "administrative": ["addend", "acknowledg", "bid bond", "insurance certificate"],
    "supervision": ["supervision", "foreman", "superintend"],
    "warranty": ["warranty"],
}
RELEVANCE = [w for ws in CATEGORIES.values() for w in ws] + ["carpentry", "trim", "interior"]
MATERIAL_CATS = {"base", "casing", "crown", "chair_rail", "paneling", "doors", "hardware", "windows", "closets", "stairs",
                 "millwork", "cabinets", "accessories"}
SECTION_TITLES = {"base": "Base", "casing": "Door & Window Casing", "crown": "Crown", "chair_rail": "Chair Rail",
                  "paneling": "Paneling / Wainscot", "doors": "Doors", "hardware": "Door Hardware", "windows": "Window Stools & Aprons",
                  "closets": "Closet Shelving", "stairs": "Stairs & Railings", "millwork": "Millwork", "cabinets": "Cabinets & Vanities",
                  "accessories": "Accessories", "blocking": "Blocking", "cleanup": "Cleanup", "supervision": "Supervision",
                  "access": "Access", "other": "General"}
TAKEOFF_CATEGORIES = ["base", "casing", "crown", "chair_rail", "paneling", "doors", "hardware", "windows", "closets", "stairs",
                      "millwork", "cabinets", "accessories", "blocking", "other"]
DEFAULT_SCOPE_SECTIONS = ["base", "casing", "doors", "hardware", "closets", "millwork"]

# Generic starter values (NOT measured company data). Each company must edit them.
STARTER_CREWS = [("FC", "Finish carpenter (per person) - EDIT ME", 2, "45.00", "0.30")]
STARTER_RATES = [
    ("FC-BASE", "baseboard", "LF", "25", "person_hour", "FC", "0.10", "0", ["baseboard", "base"]),
    ("FC-CASING", "door & window casing", "LF", "20", "person_hour", "FC", "0.10", "0", ["casing"]),
    ("FC-CROWN", "crown molding", "LF", "12", "person_hour", "FC", "0.15", "0", ["crown"]),
    ("FC-DOOR", "prehung interior door, install", "EA", "0.5", "person_hour", "FC", "0", "0", ["prehung", "door"]),
    ("FC-HDW", "door hardware set, install", "EA", "2", "person_hour", "FC", "0", "0", ["hardware", "lockset"]),
    ("FC-STOOL", "window stool & apron", "EA", "1.5", "person_hour", "FC", "0.05", "0", ["stool", "apron"]),
    ("FC-SHELF", "closet shelf & rod", "LF", "10", "person_hour", "FC", "0.05", "0", ["shelf", "shelving", "closet"]),
    ("FC-PANEL", "wainscot / wall paneling", "SF", "15", "person_hour", "FC", "0.10", "0", ["wainscot", "paneling"]),
    ("FC-RAIL", "handrail", "LF", "6", "person_hour", "FC", "0.05", "0", ["handrail", "railing"]),
]
STARTER_EQUIPMENT = []


def categorize(text):
    return common.categorize(text, CATEGORIES)


def is_relevant(text):
    return common.is_relevant(text, RELEVANCE)


def split_obligations(text):
    return common.split_obligations(text, CATEGORIES)


def assembly_for_material(material_text, rates):
    return common.assembly_for_material(material_text, rates, CODE)
