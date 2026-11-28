from app.ingest import extract, readers
from app.trades import siding_trim as T


def test_compound_obligations_split():
    obs = T.split_obligations("Furnish and install siding, trim, sealants, and access equipment as required for a complete installation.")
    keys = {(o["verb"], o["category"]) for o in obs}
    assert ("furnish", "siding") in keys and ("install", "siding") in keys
    assert ("furnish", "sealant") in keys and ("install", "access") in keys
    assert len(obs) == 8


def test_instruction_classification():
    i = extract.classify_instruction("Specifications: Delete Section 07 46 33 - Vinyl Siding in its entirety and substitute Section 07 46 46 - Fiber Cement Siding (attached).")
    assert "spec_change" in i["action_types"] and i["explicit_supersession"]
    assert {"type": "spec_section", "ref": "07 46 46"} in i["referenced_attachments"]
    i = extract.classify_instruction("Drawings: Detail 5/A-402 (window head flashing and trim) is revised. See attached revised sheet A-402.")
    assert "replace_sheet" in i["action_types"] and i["referenced_sheets"] == ["A-402"]
    assert {"type": "sheet", "ref": "A-402"} in i["referenced_attachments"]
    i = extract.classify_instruction("Bid date: The bid due date is changed. Bids are now due December 17, 2026 at 2:00 PM local time.")
    assert i["action_types"] == ["deadline_change"] and i["new_deadline"].startswith("December 17, 2026 2:00 PM")
    i = extract.classify_instruction("Clarification: Trim at window heads shall be 5/4 x 4 cellular PVC. Refer to Section 07 46 46.")
    assert i["action_types"] == ["clarification"] and not i["explicit_supersession"]


def test_scales():
    assert abs(readers.feet_per_point_from_scale('1/8" = 1\'-0"') - 1 / 9) < 1e-9
    assert readers.feet_per_point_from_scale("NOT TO SCALE") is None
    assert readers.feet_per_point_from_scale("MULTIPLE SCALES: a; b") is None
    assert abs(readers.feet_per_point_from_scale('1 1/2" = 1\'-0"') - 1 / 108) < 1e-9


def test_unsupported_types_explained():
    k, err = readers.detect_kind("plans.dwg", b"xx")
    assert k is None and "CAD" in err
    k, err = readers.detect_kind("form.xls", b"xx")
    assert "xlsx" in err
