"""End-to-end acceptance test on the FICTIONAL sample bid package.

Drives the real HTTP API (FastAPI TestClient) and the real background-job
worker, from upload through final sign-off and export, then inspects the
exported files independently. Tests run in file order and share state.
"""
import io
import subprocess
import sys
from decimal import Decimal as D
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import demo_takeoff, jobs
from app.main import app

ROOT = Path(__file__).resolve().parents[2]
SAMPLE = ROOT / "sample" / "files"
S = {}  # shared state between ordered tests


@pytest.fixture(scope="module", autouse=True)
def sample_files():
    if not (SAMPLE / "09_GC_Bid_Form_Rev1_Addendum_02.xlsx").exists():
        subprocess.run([sys.executable, str(ROOT / "sample" / "generate_sample.py")], check=True)


client = TestClient(app)


def login(email, pw):
    r = client.post("/api/login", json={"email": email, "password": pw})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def api(method, path, json=None, h=None, expect=200):
    r = client.request(method, path, json=json, headers=h or S["h"])
    assert r.status_code == expect, f"{method} {path} -> {r.status_code}: {r.text}"
    return r.json() if r.headers.get("content-type", "").startswith("application/json") else r


def upload(name, expect_dup=False):
    with open(SAMPLE / name, "rb") as f:
        r = client.post(f"/api/projects/{S['pid']}/documents", files={"file": (name, f.read())}, headers=S["h"])
    assert r.status_code == 200, r.text
    assert r.json()["duplicate"] is expect_dup
    jobs.run_pending()
    S.setdefault("docs", {})[name] = r.json()["document"]["id"]
    return r.json()["document"]


def scope_rows(form_source="form", current=True):
    forms = api("GET", f"/api/projects/{S['pid']}/scope")["forms"]
    out = {}
    for f in forms:
        if f["source"] == form_source and f["is_current"] == current:
            out.update({r["row_key"]: r for r in f["rows"]})
    return out


def issues(**filt):
    return [i for i in api("GET", f"/api/projects/{S['pid']}/issues") if all(i[k] == v for k, v in filt.items())]


def changes():
    out = {}
    for ins in api("GET", f"/api/projects/{S['pid']}/addenda")["instructions"]:
        for c in ins["changes"]:
            out[(ins["item_identifier"], c["change_type"])] = c
    return out


def est():
    return api("GET", f"/api/projects/{S['pid']}/estimate")


def line(key):
    return next(l for l in est()["lines"] if l["line_key"] == key)


# --------------------------------------------------------------------------- 1. ingest the original bid package
def test_01_ingest_original_package():
    S["h"] = login("estimator@pinto.example", "pinto-demo")
    p = api("POST", "/api/projects/sample")
    S["pid"] = p["id"]
    r = client.post(f"/api/projects/{S['pid']}/documents", files={"file": ("plans.dwg", b"AC1027")}, headers=S["h"])
    assert r.status_code == 415 and "CAD" in r.json()["detail"]
    for n in ["01_Invitation_to_Bid_and_Instructions.pdf", "02_Drawings_Bid_Set.pdf", "03_Project_Manual_Specifications.pdf",
              "04_GC_Scope_of_Work_Siding.docx", "05_GC_Bid_Form_Siding.xlsx"]:
        upload(n)
    docs = {d["filename"]: d for d in api("GET", f"/api/projects/{S['pid']}/documents")}
    assert all(d["status"] == "processed" for d in docs.values()), [(d["filename"], d["status"], d["processing_notes"]) for d in docs.values()]
    assert all(d["job"]["status"] == "succeeded" and d["job"]["progress"] == 100 for d in docs.values())
    types = {n: d["doc_type"] for n, d in docs.items()}
    assert types["02_Drawings_Bid_Set.pdf"] == "drawings"
    assert types["03_Project_Manual_Specifications.pdf"] == "specifications"
    assert types["04_GC_Scope_of_Work_Siding.docx"] == "scope_of_work"
    assert types["05_GC_Bid_Form_Siding.xlsx"] == "bid_form"
    assert types["01_Invitation_to_Bid_and_Instructions.pdf"] == "invitation_to_bid"
    assert S["docs"] == {n: d["id"] for n, d in docs.items()}

    # duplicate upload is detected, nothing new stored
    upload("02_Drawings_Bid_Set.pdf", expect_dup=True)
    assert len(api("GET", f"/api/projects/{S['pid']}/documents")) == 5

    proj = api("GET", f"/api/projects/{S['pid']}")["project"]
    assert proj["bid_due_at"] == "December 10, 2026 2:00 PM local time"
    sheets = {s["sheet_number"]: s for s in api("GET", f"/api/projects/{S['pid']}/sheets")}
    assert set(sheets) >= {"A-001", "A-201", "A-202", "A-402", "A-601"}
    assert sheets["A-402"]["versions"][0]["scale_text"].startswith("MULTIPLE SCALES")
    assert sheets["A-001"]["versions"][0]["scale_text"] == "NOT TO SCALE"
    # the scanned page is flagged, not silently skipped
    unread = issues(kind="unreadable_page")
    assert len(unread) == 1 and "OCR is not configured" in unread[0]["detail"]

    d = api("GET", f"/api/documents/{S['docs']['01_Invitation_to_Bid_and_Instructions.pdf']}")
    kinds = {(f["kind"], f["key"]) for f in d["facts"]}
    assert ("alternate", "1") in kinds
    assert any(k == "precedence_rule" for k, _ in kinds) and any(k == "acknowledgment_requirement" for k, _ in kinds)
    # every fact points at a stable, openable location
    f = next(f for f in d["facts"] if f["kind"] == "alternate")
    ref = api("GET", f"/api/refs/{f['source_ref_id']}")
    assert ref["kind"] == "pdf_region" and len(ref["locator"]["bbox"]) == 4 and ref["page_id"]

    pages = api("GET", f"/api/documents/{S['docs']['02_Drawings_Bid_Set.pdf']}")["pages"]
    S["a201"] = next(p["id"] for p in pages if p["sheet_number"] == "A-201")
    S["a202"] = next(p["id"] for p in pages if p["sheet_number"] == "A-202")
    S["a402"] = next(p["id"] for p in pages if p["sheet_number"] == "A-402")
    assert client.get(f"/api/pages/{S['a201']}/image", headers=S["h"]).headers["content-type"] == "image/png"

    form = scope_rows()
    assert form["2"]["answer_choices"] == ["Yes", "No"] and form["2"]["response_cell"] == "Bid Form!C7"
    assert form["2"]["response_cell_confirmed"] and form["1"]["row_kind"] == "amount" and form["7"]["row_kind"] == "alternate"
    xref = api("GET", f"/api/refs/{form['2']['source_ref_id']}")
    assert xref["locator"] == {"sheet": "Bid Form", "cell": "B7"}
    narrative = scope_rows("narrative")
    assert "2" in narrative and narrative["10"]["trade_relevant"] is False
    assert api("GET", f"/api/refs/{narrative['2']['source_ref_id']}")["kind"] == "docx_paragraph"


# --------------------------------------------------------------------------- 2. traceable takeoff
def test_02_takeoff():
    # cannot measure on an uncalibrated sheet
    api("POST", f"/api/projects/{S['pid']}/takeoff", {"page_id": S["a201"], "category": "siding", "measure_type": "area",
                                                       "geometry": demo_takeoff.rect(100, 120, 540, 180)}, expect=422)
    # title-block scale must be confirmed before it is relied on
    cal = api("POST", f"/api/pages/{S['a201']}/calibrations", {"method": "title_block"})
    assert cal["confirmed"] is False
    api("POST", f"/api/projects/{S['pid']}/takeoff", {"page_id": S["a201"], "category": "siding", "measure_type": "area",
                                                       "geometry": demo_takeoff.rect(100, 120, 540, 180)}, expect=422)
    api("DELETE", f"/api/calibrations/{cal['id']}")
    # multiple scales on A-402: no single sheet scale is offered
    api("POST", f"/api/pages/{S['a402']}/calibrations", {"method": "title_block"}, expect=422)

    def call(m, p, j):
        return api(m, p, j)
    S["items"] = demo_takeoff.run(call, S["pid"], S["a201"], S["a202"])
    # a corner shown on two elevations cannot be counted twice
    api("POST", f"/api/projects/{S['pid']}/takeoff", {"page_id": S["a202"], "label": "Corner NE again", "dedupe_key": "corner:NE",
                                                       "geometry": [[460, 120], [460, 300]], **demo_takeoff.TRIM}, expect=409)
    # a repeat multiplier needs a reason
    api("POST", f"/api/projects/{S['pid']}/takeoff", {"category": "trim", "measure_type": "count", "quantity": 1, "multiplier": 3,
                                                       "assembly_code": "TRIM-PVC"}, expect=422)
    t = api("GET", f"/api/projects/{S['pid']}/takeoff")
    roll = {g["assembly_code"]: g for g in t["rollup"]}
    assert D(roll["SID-VINYL"]["gross"]) == D("4000.00")
    assert D(roll["SID-VINYL"]["deducts"]) == D("1000.00")
    assert D(roll["SID-VINYL"]["installed"]) == D("3000.00")
    assert D(roll["SID-VINYL"]["purchase"]) == D("3300")
    assert D(roll["TRIM-PVC"]["installed"]) == D("240.00")
    item = next(i for i in t["items"] if i["label"] == "North wall")
    assert item["calibration_id"] and item["page_id"] == S["a201"] and item["sheet"] == "A-201"


# --------------------------------------------------------------------------- 3. estimate
def test_03_estimate_original():
    e = api("POST", f"/api/projects/{S['pid']}/estimate/sync")
    assert e["report"]["unpriced"] == []
    sid = line("labor:SID-VINYL")
    assert D(sid["quantity"]) == D("3000") and D(sid["productivity"]) == D("10") and sid["productivity_basis"] == "person_hour"
    assert D(sid["labor_rate"]) == D("62.50")
    assert D(sid["person_hours"]) == D("300.00") and D(sid["cost"]) == D("18750.00")
    mat = line("material:SID-VINYL")
    assert D(mat["purchase_quantity"]) == D("3300") and D(mat["quantity"]) == D("3000")
    assert mat["furnished_by"] == "gc" and D(mat["cost"]) == D("0.00")  # labor-only: context, not charged
    # re-sync never duplicates lines
    n = len(est()["lines"])
    api("POST", f"/api/projects/{S['pid']}/estimate/sync")
    assert len(est()["lines"]) == n
    for body in [
        {"cost_type": "equipment", "scope_category": "access", "description": "60 ft articulating boom lift", "quantity": 4, "unit": "WK", "unit_cost": 1450, "line_key": "equipment:lift"},
        {"cost_type": "supervision", "scope_category": "supervision", "description": "Working foreman (non-installing time)", "quantity": 40, "unit": "HR", "unit_cost": 75, "line_key": "supervision:foreman"},
        {"cost_type": "labor", "bid_part": "alternate:1", "scope_category": "siding", "description": "Alternate No. 1: install rainscreen furring strips",
         "quantity": 3000, "unit": "SF", "productivity": 40, "productivity_basis": "person_hour", "labor_rate": "62.50", "line_key": "labor:alt1-furring"},
    ]:
        api("POST", f"/api/projects/{S['pid']}/estimate/lines", body)
    api("POST", f"/api/projects/{S['pid']}/estimate/lines", {"cost_type": "equipment", "description": "dup", "line_key": "equipment:lift"}, expect=409)
    e = est()
    # cannot approve with unapproved lines
    api("POST", f"/api/estimates/{e['estimate']['id']}/approve", expect=409)
    for l in e["lines"]:
        api("PATCH", f"/api/estimate-lines/{l['id']}", {"status": "approved"})
    e = api("POST", f"/api/estimates/{e['estimate']['id']}/approve")
    base = e["estimate"]["totals"]["parts"]["base"]
    assert D(base["labor"]) == D("20625.00")  # 18,750 siding + 1,875 trim
    assert D(base["price"]) == D("38079")
    assert D(e["estimate"]["totals"]["parts"]["alternate:1"]["price"]) == D("6066")
    S["est_v1"] = e["estimate"]["id"]
    S["proposal_v1"] = api("POST", f"/api/projects/{S['pid']}/proposal/draft")["id"]


# --------------------------------------------------------------------------- 4. furnish vs install conflict
def test_04_furnish_install_conflict():
    r2 = scope_rows()["2"]
    assert r2["proposed_answer"] is None and r2["answer_status"] == "pending"
    cov = {(o["verb"], o["category"]): o["covered"] for o in r2["obligations"]}
    assert cov[("install", "siding")] is True and cov[("furnish", "siding")] is False
    assert cov[("install", "access")] is True and cov[("install", "sealant")] is False
    dec = [i for i in issues(kind="compound_answer", status="open") if i["related_id"] == r2["id"]]
    assert dec and dec[0]["category"] == "decision" and "Not included" in dec[0]["suggestion"]
    # an estimator cannot push an unsupported Yes through either
    api("POST", f"/api/scope-rows/{r2['id']}/approve", {"answer": "Yes"}, expect=409)
    # or invent an answer the GC form does not offer
    api("POST", f"/api/scope-rows/{r2['id']}/approve", {"answer": "Yes - labor only"}, expect=422)
    # lifts row is genuinely covered by the priced lift
    r3 = scope_rows()["3"]
    assert r3["proposed_answer"] == "Yes" and r3["answer_status"] == "drafted"
    # base bid amount drafted from the approved estimate, never from a blank
    assert D(scope_rows()["1"]["proposed_amount"]) == D("38079")


# --------------------------------------------------------------------------- 5. addendum 1
def test_05_addendum_1():
    upload("06_Addendum_01.pdf")
    add = api("GET", f"/api/projects/{S['pid']}/addenda")
    ins = {i["item_identifier"]: i for i in add["instructions"]}
    assert set(ins) == {"1-1", "1-2", "1-3", "1-4"}
    assert ins["1-4"]["trade_relevant"] is False
    assert ins["1-1"]["explicit_supersession"] and "spec_change" in ins["1-1"]["action_types"]
    assert ins["1-2"]["referenced_sheets"] == ["A-402"]
    ref = api("GET", f"/api/refs/{ins['1-2']['source_ref_id']}")
    assert "A-402" in ref["excerpt"] and ref["locator"]["page"] == 0

    missing = issues(kind="missing_attachment", status="open")
    assert len(missing) == 1 and missing[0]["severity"] == "blocking" and "A-402" in missing[0]["title"]
    S["missing_issue"] = missing[0]["id"]
    # final approval of the affected scope is blocked
    r2 = scope_rows()["2"]
    r = client.post(f"/api/scope-rows/{r2['id']}/approve", json={"answer": "No"}, headers=S["h"])
    assert r.status_code == 409 and "A-402" in r.json()["detail"]
    # a vague resolution is not an authorized resolution
    api("POST", f"/api/issues/{S['missing_issue']}/resolve", {"resolution": "ok"}, expect=422)

    ch = changes()
    mat = ch[("1-1", "change_material")]
    assert mat["params"]["from_assembly"] == "SID-VINYL" and mat["params"]["to_assembly"] == "SID-FC"
    lab = mat["impact"]["labor"]
    assert D(lab["quantity"]) == D("3000")
    assert D(lab["person_hours_before"]) == D("300.00") and D(lab["person_hours_after"]) == D("400.00")
    assert D(lab["labor_cost_before"]) == D("18750.00") and D(lab["labor_cost_after"]) == D("25000.00")
    assert D(lab["labor_cost_delta"]) == D("6250.00")
    assert mat["impact"]["takeoff"][0]["quantity_before"] == mat["impact"]["takeoff"][0]["quantity_after"]
    assert any(r["row_key"] == "2" for r in mat["impact"]["gc_rows"])
    assert ch[("1-2", "replace_sheet")]["status"] == "blocked"
    api("POST", f"/api/changes/{ch[('1-2', 'replace_sheet')]['id']}/decide", {"accept": True, "reason": "try"}, expect=409)
    amb = [i for i in issues(kind="precedence_ambiguous") if i["related_id"] == ins["1-3"]["id"]]
    assert amb and len(amb[0]["source_ref_ids"]) >= 2  # side-by-side excerpts
    assert "1x4 fiber cement" in amb[0]["detail"].lower() and "5/4 x 4" in amb[0]["detail"]
    # reason is required
    api("POST", f"/api/changes/{mat['id']}/decide", {"accept": True, "reason": ""}, expect=422)
    api("POST", f"/api/changes/{mat['id']}/decide", {"accept": True, "reason": "Fiber cement per Add 1; company rate 7.5 SF/PH approved"})

    e = est()
    assert e["estimate"]["version_no"] == 2 and e["estimate"]["status"] == "draft"
    fc = line("labor:SID-FC")
    assert D(fc["person_hours"]) == D("400.00") and D(fc["cost"]) == D("25000.00") and fc["status"] == "approved"
    assert not any(l["line_key"] == "labor:SID-VINYL" for l in e["lines"])
    # prior estimate preserved unchanged
    v1 = api("GET", f"/api/estimates/{S['est_v1']}")
    assert v1["estimate"]["status"] == "superseded"
    assert D(next(l for l in v1["lines"] if l["line_key"] == "labor:SID-VINYL")["cost"]) == D("18750.00")
    # prior takeoff preserved, new version current, quantity unchanged
    t = api("GET", f"/api/projects/{S['pid']}/takeoff")
    olds = [i for i in t["items"] if i["label"] == "North wall"]
    assert len(olds) == 2 and sum(1 for i in olds if i["is_current"]) == 1
    assert D({g["assembly_code"]: g for g in t["rollup"]}["SID-FC"]["installed"]) == D("3000.00")
    # downstream marked stale
    assert api("GET", f"/api/projects/{S['pid']}/proposal")["stale"] is True

    # ambiguous clarification -> estimator decision with reason
    api("POST", f"/api/changes/{ch[('1-3', 'clarification')]['id']}/decide",
        {"accept": True, "reason": "Follow 07 46 46 (1x4 fiber cement); qualification added; RFI-03 sent to GC"})
    api("POST", f"/api/changes/{ch[('1-4', 'clarification')]['id']}/decide", {"accept": False, "reason": "Roofing; not our trade"})
    e = api("POST", f"/api/estimates/{e['estimate']['id']}/approve")
    assert D(e["estimate"]["totals"]["parts"]["base"]["price"]) == D("46168")
    prop = api("POST", f"/api/projects/{S['pid']}/proposal/draft")
    assert prop["stale"] is False and prop["content"]["base_price"] == "46168"
    assert any("fiber cement" in i for s in prop["content"]["scope"] for i in s["items"])
    r2 = scope_rows()["2"]
    assert any("labor:SID-FC" in (o.get("basis") or "") for o in r2["obligations"])
    assert D(scope_rows()["1"]["proposed_amount"]) == D("46168")


# --------------------------------------------------------------------------- 6. late attachment
def test_06_missing_attachment_supplied():
    r = client.post(f"/api/projects/{S['pid']}/packages", json={"final": True, "signoff_statement": "x"}, headers=S["h"])
    assert r.status_code == 409
    failed = {c["key"] for c in r.json()["detail"]["failed_checks"]}
    assert "no_blocking_issues" in failed
    upload("07_A-402_Rev1_Addendum1_Attachment.pdf")
    iss = next(i for i in issues(kind="missing_attachment") if i["id"] == S["missing_issue"])
    assert iss["status"] == "resolved" and iss["resolution_type"] == "attachment_received"
    ch = changes()[("1-2", "replace_sheet")]
    assert ch["status"] == "pending" and "rev 1" in ch["revised_condition"]
    api("POST", f"/api/changes/{ch['id']}/decide", {"accept": True, "reason": "Rev 1 received; detail 5 head trim noted, no quantity change"})
    a402 = next(s for s in api("GET", f"/api/projects/{S['pid']}/sheets") if s["sheet_number"] == "A-402")
    st = {v["revision"]: v["status"] for v in a402["versions"]}
    assert st == {"0": "superseded", "1": "current"}


# --------------------------------------------------------------------------- 7. addendum 2
def test_07_addendum_2():
    before = est()
    upload("08_Addendum_02.pdf")
    ch = changes()
    assert ch[("2-2", "replace_bid_form")]["status"] == "blocked"  # revised form not yet received
    assert any("bid form" in i["title"].lower() for i in issues(kind="missing_attachment", status="open"))
    upload("09_GC_Bid_Form_Rev1_Addendum_02.xlsx")
    ch = changes()
    form_ch = ch[("2-2", "replace_bid_form")]
    assert form_ch["status"] == "pending"
    counts = form_ch["impact"]["counts"]
    assert counts["added"] == 1 and counts["changed"] == 1
    # deadline: administrative update only
    dl = ch[("2-1", "set_deadline")]
    assert dl["impact"]["administrative"] and dl["original_condition"] == "December 10, 2026 2:00 PM local time"
    api("POST", f"/api/changes/{dl['id']}/decide", {"accept": True, "reason": "Per Addendum 2"})
    assert api("GET", f"/api/projects/{S['pid']}")["project"]["bid_due_at"] == "December 17, 2026 2:00 PM local time"
    api("POST", f"/api/changes/{form_ch['id']}/decide", {"accept": True, "reason": "Rev 1 form governs per Addendum 2 item 2-2"})
    forms = api("GET", f"/api/projects/{S['pid']}/scope")["forms"]
    bid_forms = {f["filename"]: f for f in forms if f["source"] == "form"}
    old, new = bid_forms["05_GC_Bid_Form_Siding.xlsx"], bid_forms["09_GC_Bid_Form_Rev1_Addendum_02.xlsx"]
    assert old["status"] == "superseded" and not old["is_current"] and old["rows"]  # preserved
    assert new["is_current"]
    rows = {r["row_key"]: r for r in new["rows"]}
    assert rows["3a"]["change_flag"] == "added" and rows["8"]["change_flag"] == "changed"
    assert rows["3"]["change_flag"] == "unchanged" and rows["3"]["proposed_answer"] == "Yes"  # carried over as draft
    assert any(i["related_id"] == rows["3a"]["id"] for i in issues(kind="form_row_changed"))
    # lift requirement maps to the existing lift line - no new cost, no double count
    req = ch[("2-3", "add_requirement")]
    assert req["params"]["existing_line_keys"] == ["equipment:lift"]
    api("POST", f"/api/changes/{req['id']}/decide", {"accept": True, "reason": "Lift already carried"})
    after = est()
    assert len(after["lines"]) == len(before["lines"])
    assert after["estimate"]["totals"]["parts"]["base"]["price"] == before["estimate"]["totals"]["parts"]["base"]["price"]
    brk = scope_rows()["3a"]
    assert brk["row_kind"] == "breakout" and brk["included_in_base"]
    assert D(brk["proposed_amount"]) == D("7506")  # 5,800 x 1.10 / 0.85, included in (not added to) base
    api("POST", f"/api/scope-rows/{brk['id']}/approve", {"amount": brk["proposed_amount"]}, expect=409)  # disclosure approval needed
    api("POST", f"/api/scope-rows/{brk['id']}/approve", {"amount": "9999"}, expect=409)  # must come from the estimate
    api("POST", f"/api/scope-rows/{brk['id']}/approve", {"amount": brk["proposed_amount"], "approve_disclosure": True,
                                                         "reason": "GC requested breakout in Add 2"})


# --------------------------------------------------------------------------- 8. complete scope and approvals
def test_08_estimator_review_and_final_package():
    rows = scope_rows()
    r2 = rows["2"]
    for o in r2["obligations"]:
        if o["covered"] is not True:
            api("POST", f"/api/scope-rows/{r2['id']}/disposition", {"obligation_key": o["key"], "disposition": "by_others",
                                                                   "reason": "Labor-only bid; materials and sealants by others"})
    r2 = scope_rows()["2"]
    assert r2["proposed_answer"] is None and r2["answer_status"] == "pending"  # still no accurate Yes/No
    api("POST", f"/api/scope-rows/{r2['id']}/approve", {"answer": "No", "note": r2["proposed_note"],
                                                        "reason": "Install-only; qualification stated in comments"})
    for key, reason in [("4", "Cleanup carried in overhead"), ("5", "One mockup panel in overhead"), ("6", "Submittals in overhead")]:
        r = scope_rows()[key]
        for o in r["obligations"]:
            if o["covered"] is not True:
                api("POST", f"/api/scope-rows/{r['id']}/disposition", {"obligation_key": o["key"], "disposition": "included", "reason": reason})
    for key, r in scope_rows().items():
        if r["answer_status"] == "approved" or not r["trade_relevant"] or r["row_kind"] == "header":
            continue
        body = {"reason": "Reviewed"}
        if r["response_type"] == "choice":
            assert r["proposed_answer"] == "Yes", (key, r["answer_basis"])
            body["answer"] = r["proposed_answer"]
        if r["response_type"] == "amount":
            body["amount"] = r["proposed_amount"]
        api("POST", f"/api/scope-rows/{r['id']}/approve", body)
    rows = scope_rows()
    assert rows["8"]["proposed_answer"] == "Yes" and "Acknowledging addenda 1, 2" in rows["8"]["answer_basis"]
    assert D(rows["7"]["proposed_amount"]) == D("6066")

    narrative = scope_rows("narrative")
    for key, r in narrative.items():
        if not r["trade_relevant"]:
            continue
        for o in r["obligations"]:
            if o["covered"] is not True:
                disp = "by_others" if o["category"] in ("other", "sealant") or o["verb"] == "furnish" else "included"
                api("POST", f"/api/scope-rows/{r['id']}/disposition", {"obligation_key": o["key"], "disposition": disp,
                                                                      "reason": "Estimator review of GC narrative"})
        api("POST", f"/api/scope-rows/{r['id']}/approve", {"reason": "Reviewed"})

    prop = api("POST", f"/api/projects/{S['pid']}/proposal/draft")
    api("POST", f"/api/proposals/{prop['id']}/approve")
    checks = {c["key"]: c for c in api("GET", f"/api/projects/{S['pid']}/reconcile")}
    bad = {k: c["message"] for k, c in checks.items() if not c["ok"]}
    assert not bad, bad
    # draft export is allowed and visibly labelled
    d = api("POST", f"/api/projects/{S['pid']}/packages", {"final": False})
    assert all(f["filename"].startswith("DRAFT_") for f in d["files"])
    api("POST", f"/api/projects/{S['pid']}/packages", {"final": True, "signoff_statement": ""}, expect=422)
    viewer = login("viewer@pinto.example", "pinto-demo")
    api("POST", f"/api/projects/{S['pid']}/packages", {"final": True, "signoff_statement": "x"}, h=viewer, expect=403)
    pkg = api("POST", f"/api/projects/{S['pid']}/packages",
              {"final": True, "signoff_statement": "Reviewed all scope, addenda 1-2 and pricing. Approved for submission."})
    assert pkg["status"] == "final" and pkg["signed_off_by"]
    S["files"] = {f["kind"]: f for f in pkg["files"]}
    assert {"internal_estimate", "takeoff_workbook", "markup", "proposal_pdf", "proposal_docx", "gc_form", "issues",
            "revision_impact"} <= set(S["files"])
    # submitted versions are immutable
    e = est()
    assert e["estimate"]["status"] == "submitted"
    api("PATCH", f"/api/estimate-lines/{e['lines'][0]['id']}", {"quantity": 1, "reason": "x"}, expect=409)
    # the bid is never sent automatically
    assert api("GET", f"/api/projects/{S['pid']}")["project"]["status"] == "ready_to_submit"


# --------------------------------------------------------------------------- 9. verify exports independently
def _download(kind):
    r = client.get(f"/api/exports/{S['files'][kind]['id']}/download", headers=S["h"])
    assert r.status_code == 200
    return r.content


def test_09_exports_verified_independently():
    from openpyxl import load_workbook
    import docx
    import pdfplumber

    gc = load_workbook(io.BytesIO(_download("gc_form")))
    ws = gc["Bid Form"]
    assert S["files"]["gc_form"]["filename"].endswith("09_GC_Bid_Form_Rev1_Addendum_02.xlsx")  # never the obsolete form
    assert "Addendum No. 2" in ws["A2"].value
    keys = {str(ws.cell(r, 1).value): r for r in range(6, 20) if ws.cell(r, 1).value}
    assert ws.cell(keys["1"], 4).value == 46168
    assert ws.cell(keys["3a"], 4).value == 7506
    assert ws.cell(keys["7"], 4).value == 6066
    assert ws.cell(keys["2"], 3).value == "No" and "by others" in ws.cell(keys["2"], 5).value
    assert ws.cell(keys["3"], 3).value == "Yes"
    formulas = [c.value for row in ws.iter_rows() for c in row if isinstance(c.value, str) and c.value.startswith("=")]
    assert f"=D{keys['1']}+D{keys['7']}" in formulas and any(f.startswith("=COUNTIF(") for f in formulas)
    assert "A1:E1" in [str(m) for m in ws.merged_cells.ranges]
    assert ws.data_validations.dataValidation and ws.data_validations.dataValidation[0].formula1 == '"Yes,No"'
    assert ws.page_setup.orientation == "landscape" and ws.print_area
    assert ws.oddHeader.center.text in (None, "")  # final: no draft header
    # the breakout is informational: formula total is base + alternate, not base + breakout
    assert 46168 + 6066 == ws.cell(keys["1"], 4).value + ws.cell(keys["7"], 4).value

    pdf_text = "\n".join(p.extract_text() or "" for p in pdfplumber.open(io.BytesIO(_download("proposal_pdf"))).pages)
    d = docx.Document(io.BytesIO(_download("proposal_docx")))
    docx_text = "\n".join(p.text for p in d.paragraphs) + "\n".join(c.text for t in d.tables for r in t.rows for c in r.cells)
    for text in (pdf_text, docx_text):
        assert "BASE BID: $46,168" in text
        assert "$7,506" in text and "$6,066" in text
        assert "Addendum" in text and "06_Addendum_01.pdf" in text and "08_Addendum_02.pdf" in text
        assert "December 17, 2026" in text
        assert "DRAFT" not in text
        low = text.lower()
        for secret in ("margin", "markup", "burden", "wage", "62.5", "person-hour", "person_hour", "overhead", "productivity", "38,079"):
            assert secret not in low, secret
    gc_text = " ".join(str(c.value) for row in ws.iter_rows() for c in row if c.value is not None).lower()
    for secret in ("margin", "burden", "wage", "62.5", "productivity"):
        assert secret not in gc_text

    internal = load_workbook(io.BytesIO(_download("internal_estimate")))
    summary = internal["Summary"]
    base_row = next(r for r in summary.iter_rows(min_row=7) if r[0].value == "base")
    assert base_row[10].value == 46168.0
    assert "CONFIDENTIAL" in summary["A3"].value
    tk = load_workbook(io.BytesIO(_download("takeoff_workbook")))
    roll = {r[0].value: r for r in tk["Rollup"].iter_rows(min_row=5)}
    assert roll["SID-FC"][5].value == 3000.0 and roll["SID-FC"][7].value == 3300.0
    assert pdfplumber.open(io.BytesIO(_download("markup"))).pages


# --------------------------------------------------------------------------- 10. tenant isolation
def test_10_second_company_isolated():
    other = login("estimator@bayline.example", "bayline-demo")
    assert all(p["id"] != S["pid"] for p in api("GET", "/api/projects", h=other))
    for path in [f"/api/projects/{S['pid']}", f"/api/projects/{S['pid']}/estimate", f"/api/projects/{S['pid']}/takeoff",
                 f"/api/documents/{S['docs']['02_Drawings_Bid_Set.pdf']}", f"/api/documents/{S['docs']['02_Drawings_Bid_Set.pdf']}/file",
                 f"/api/pages/{S['a201']}/image", f"/api/exports/{S['files']['internal_estimate']['id']}/download",
                 f"/api/estimates/{S['est_v1']}"]:
        assert client.get(path, headers=other).status_code == 404, path
    line_id = est()["lines"][0]["id"]
    assert client.patch(f"/api/estimate-lines/{line_id}", json={"quantity": 1}, headers=other).status_code == 404
    assert client.post(f"/api/projects/{S['pid']}/documents", files={"file": ("x.pdf", b"%PDF-1.4")}, headers=other).status_code == 404
    rates = api("GET", "/api/settings", h=other)["rates"]
    assert {r["assembly_code"] for r in rates} == {"SID-VINYL"} and rates[0]["basis"] == "crew_hour"
    assert client.get("/api/projects").status_code == 401


# --------------------------------------------------------------------------- 11. manual correction survives reprocessing
def test_11_manual_correction_and_reprocessing():
    t = api("GET", f"/api/projects/{S['pid']}/takeoff")
    north = next(i for i in t["items"] if i["label"] == "North wall" and i["is_current"])
    api("PATCH", f"/api/takeoff/{north['id']}", {"override_quantity": 1250}, expect=422)  # reason required
    api("PATCH", f"/api/takeoff/{north['id']}", {"override_quantity": 1250, "reason": "Field-verified bump-out adds 50 SF"})
    counts = lambda: (len(api("GET", f"/api/projects/{S['pid']}/takeoff")["items"]),  # noqa: E731
                      len(api("GET", f"/api/projects/{S['pid']}/addenda")["instructions"]),
                      len(api("GET", f"/api/documents/{S['docs']['02_Drawings_Bid_Set.pdf']}")["facts"]),
                      len(issues()))
    before = counts()
    for _ in range(2):  # same input processed twice more
        api("POST", f"/api/documents/{S['docs']['02_Drawings_Bid_Set.pdf']}/reprocess")
        api("POST", f"/api/documents/{S['docs']['06_Addendum_01.pdf']}/reprocess")
        jobs.run_pending()
        upload("02_Drawings_Bid_Set.pdf", expect_dup=True)
    assert counts() == before
    t = api("GET", f"/api/projects/{S['pid']}/takeoff")
    north = next(i for i in t["items"] if i["id"] == north["id"])
    assert D(north["override_quantity"]) == D("1250") and north["override_reason"]
    roll = {g["assembly_code"]: g for g in t["rollup"]}
    assert D(roll["SID-FC"]["installed"]) == D("3050.00")  # once, not doubled
    for _ in range(2):
        e = api("POST", f"/api/projects/{S['pid']}/estimate/sync")
    assert e["estimate"]["version_no"] == 3  # submitted v2 untouched; new draft
    keys = [l["line_key"] for l in e["lines"]]
    assert len(keys) == len(set(keys))
    assert D(line("labor:SID-FC")["quantity"]) == D("3050.00")
    audit = api("GET", f"/api/projects/{S['pid']}/audit")
    assert any(a["action"] == "quantity_override" and a["reason"] == "Field-verified bump-out adds 50 SF" for a in audit)
