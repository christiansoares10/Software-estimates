"""Shared trade logic. A trade module supplies vocabulary; these functions
apply it. Every trade must define: CODE, NAME, CATEGORIES, RELEVANCE,
MATERIAL_CATS, SECTION_TITLES, TAKEOFF_CATEGORIES, DEFAULT_SCOPE_SECTIONS,
STARTER_CREWS, STARTER_RATES, STARTER_EQUIPMENT, plus categorize(),
is_relevant(), split_obligations() and assembly_for_material()."""
import re

VERBS = {"furnish": ["furnish", "provide", "supply"], "install": ["install", "erect", "apply", "hang"]}


def categorize(text: str, categories: dict) -> list[str]:
    t = (text or "").lower()
    return [c for c, words in categories.items() if any(w in t for w in words)]


def is_relevant(text: str, relevance: list, not_relevant: list = ()) -> bool:
    t = (text or "").lower()
    return any(w in t for w in relevance)


def split_obligations(text: str, categories: dict) -> list[dict]:
    """Split a compound requirement into individual verb/object obligations.
    "Furnish and install base, casing and doors" -> furnish base, install base, ..."""
    t = text.strip()
    low = t.lower()

    def verb_re(w):
        return rf"\b{w}(?:es|s|ed|ing)?\b"
    verbs = [v for v, words in VERBS.items() if any(re.search(verb_re(w), low) for w in words)]
    m = None
    for w in sum(VERBS.values(), []):
        for mm in re.finditer(verb_re(w), low):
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
        cats = categorize(o, categories) or ["other"]
        for v in verbs:
            out.append({"key": f"{v}:{o.lower()}", "verb": v, "object": o, "category": cats[0]})
    return out


def assembly_for_material(material_text: str, rates: list, trade_code: str | None = None) -> str | None:
    t = (material_text or "").lower()
    best = None
    for r in rates:
        if trade_code and getattr(r, "trade_code", trade_code) != trade_code:
            continue
        for kw in r.material_keywords or []:
            if kw.lower() in t and (best is None or len(kw) > best[0]):
                best = (len(kw), r.assembly_code)
    return best[1] if best else None
