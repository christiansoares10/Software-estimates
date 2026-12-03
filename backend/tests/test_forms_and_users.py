"""GC bid forms in DOCX, fillable PDF and flat PDF; company user management;
tenant onboarding. Uses the FICTIONAL alternative-format sample forms."""
import io
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import jobs
from app.main import app

ROOT = Path(__file__).resolve().parents[2]
SAMPLE = ROOT / "sample" / "files"
client = TestClient(app)


@pytest.fixture(scope="module", autouse=True)
def files():
    if not (SAMPLE / "12_Alt_GC_Bid_Form_Flat.pdf").exists():
        subprocess.run([sys.executable, str(ROOT / "sample" / "generate_sample.py")], check=True)


def login(email, pw):
    r = client.post("/api/login", json={"email": email, "password": pw})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def call(h, method, path, json=None, expect=200):
    r = client.request(method, path, json=json, headers=h)
    assert r.status_code == expect, f"{method} {path} -> {r.status_code}: {r.text}"
    return r.json() if r.headers.get("content-type", "").startswith("application/json") else r


def project_with_form(h, filename):
    p = call(h, "POST", "/api/projects", {"name": f"Form test {filename} (FICTIONAL)", "gc_name": "Northfield (fictional)"})
    with open(SAMPLE / filename, "rb") as f:
        r = client.post(f"/api/projects/{p['id']}/documents", files={"file": (filename, f.read())}, headers=h)
    assert r.status_code == 200, r.text
    jobs.run_pending()
    doc = call(h, "GET", f"/api/projects/{p['id']}/documents")[0]
    assert doc["status"] == "processed" and doc["doc_type"] == "bid_form", doc
    # a priced lift gives the form something real to answer from
    call(h, "POST", f"/api/projects/{p['id']}/estimate/lines", {"cost_type": "equipment", "scope_category": "access",
                                                                "description": "Boom lift", "quantity": 4, "unit": "WK",
                                                                "unit_cost": 1450, "line_key": "equipment:lift", "status": "approved"})
    e = call(h, "GET", f"/api/projects/{p['id']}/estimate")
    call(h, "POST", f"/api/estimates/{e['estimate']['id']}/approve")
    return p["id"]


def rows(h, pid):
    forms = call(h, "GET", f"/api/projects/{pid}/scope")["forms"]
    f = next(f for f in forms if f["source"] == "form")
    return f, {r["row_key"]: r for r in f["rows"]}


def answer(h, pid):
    f, rs = rows(h, pid)
    assert rs["2"]["proposed_answer"] is None and rs["2"]["answer_status"] == "pending"  # no unsupported Yes
    assert rs["3"]["proposed_answer"] == "Yes"
    assert rs["1"]["proposed_amount"] == "7506.00"
    call(h, "POST", f"/api/scope-rows/{rs['1']['id']}/approve", {"amount": rs["1"]["proposed_amount"]})
    call(h, "POST", f"/api/scope-rows/{rs['3']['id']}/approve", {"answer": "Yes"})
    call(h, "POST", f"/api/scope-rows/{rs['2']['id']}/approve", {"answer": "No", "note": "Installation labor only; materials by others"})
    pkg = call(h, "POST", f"/api/projects/{pid}/packages", {"final": False})
    gc = next(x for x in pkg["files"] if x["kind"] in ("gc_form", "gc_response_schedule"))
    return f, gc, client.get(f"/api/exports/{gc['id']}/download", headers=h).content


def test_docx_table_form_filled_in_place():
    h = login("estimator@pinto.example", "pinto-demo")
    pid = project_with_form(h, "10_Alt_GC_Bid_Form_Word.docx")
    f, rs = rows(h, pid)
    assert f["format"] == "docx"
    assert rs["2"]["answer_choices"] == ["Yes", "No"] and rs["2"]["response_cell"] == "T0R2C2" and rs["2"]["response_cell_confirmed"]
    assert rs["1"]["amount_cell"] == "T0R1C3"
    ref = call(h, "GET", f"/api/refs/{rs['2']['source_ref_id']}")
    assert ref["kind"] == "docx_table_row" and ref["locator"] == {"table": 0, "row": 2}
    prev = call(h, "GET", f"/api/projects/{pid}/scope/preview")
    assert prev["format"] == "docx" and prev["tables"]
    f, gc, data = answer(h, pid)
    import docx
    t = docx.Document(io.BytesIO(data)).tables[0]
    assert t.rows[1].cells[3].text == "7,506"
    assert t.rows[2].cells[2].text.replace(" ", "") == "☐Yes☒No" and "materials by others" in t.rows[2].cells[4].text
    assert t.rows[3].cells[2].text.replace(" ", "") == "☒Yes☐No"
    assert t.rows[4].cells[2].text.replace(" ", "") == "☐Yes☐No"  # unanswered row left blank, not guessed


def test_fillable_pdf_form_fields_filled():
    h = login("estimator@pinto.example", "pinto-demo")
    pid = project_with_form(h, "11_Alt_GC_Bid_Form_Fillable.pdf")
    f, rs = rows(h, pid)
    assert f["format"] == "pdf_fillable"
    assert rs["2"]["response_cell"] == "pdf:item2_response" and rs["2"]["answer_choices"] == ["Yes", "No"]
    assert rs["1"]["amount_cell"] == "pdf:item1_amount" and rs["2"]["notes_cell"] == "pdf:item2_comments"
    assert rs["5"]["row_kind"] == "alternate"
    f, gc, data = answer(h, pid)
    from app.ingest.readers import read_pdf_fields
    vals = {x["name"]: x["value"] for x in read_pdf_fields(data)}
    assert vals["item1_amount"] == "7,506" and vals["item3_response"] == "Yes" and vals["item2_response"] == "No"
    assert vals["item2_comments"].startswith("Installation labor only")
    assert vals["item4_response"].strip() == ""  # not approved -> untouched


def test_flat_pdf_gets_labelled_response_schedule():
    h = login("estimator@pinto.example", "pinto-demo")
    pid = project_with_form(h, "12_Alt_GC_Bid_Form_Flat.pdf")
    f, rs = rows(h, pid)
    assert f["format"] == "pdf_flat" and set(rs) >= {"1", "2", "3", "4", "5"}
    assert call(h, "GET", f"/api/projects/{pid}/scope/preview")["message"].startswith("Flat or unsupported form")
    call(h, "POST", f"/api/scope-rows/{rs['1']['id']}/approve", {"amount": rs["1"]["proposed_amount"]})
    pkg = call(h, "POST", f"/api/projects/{pid}/packages", {"final": False})
    gc = next(x for x in pkg["files"] if x["kind"] == "gc_response_schedule")
    import pdfplumber
    text = "".join(p.extract_text() for p in pdfplumber.open(io.BytesIO(client.get(f"/api/exports/{gc['id']}/download", headers=h).content)).pages)
    assert "still requires completion" in text and "$7,506" in text


def test_user_management_and_isolation():
    adm = login("admin@pinto.example", "pinto-admin")
    est = login("estimator@pinto.example", "pinto-demo")
    call(est, "GET", "/api/users", expect=403)
    u = call(adm, "POST", "/api/users", {"email": "new.estimator@pinto.example", "name": "New Est", "role": "estimator", "password": "short"}, expect=422)
    u = call(adm, "POST", "/api/users", {"email": "new.estimator@pinto.example", "name": "New Est", "role": "estimator", "password": "long-enough-pw"})
    call(adm, "POST", "/api/users", {"email": "new.estimator@pinto.example", "role": "estimator", "password": "long-enough-pw"}, expect=409)
    nh = login("new.estimator@pinto.example", "long-enough-pw")
    assert call(nh, "GET", "/api/me")["company"]["slug"] == "pinto"
    call(adm, "PATCH", f"/api/users/{u['id']}", {"active": False})
    assert client.get("/api/me", headers=nh).status_code == 401  # existing session revoked
    assert client.post("/api/login", json={"email": "new.estimator@pinto.example", "password": "long-enough-pw"}).status_code == 401
    me = call(adm, "GET", "/api/me")["user"]
    call(adm, "PATCH", f"/api/users/{me['id']}", {"role": "estimator"}, expect=409)  # last admin
    # another company's admin cannot see or touch Pinto users
    from app.admin import create_company
    from app.db import SessionLocal
    with SessionLocal() as db:
        co = create_company(db, "Harbor Trim Co (fictional)", "harbor", "owner@harbor.example", "Harbor Owner", "harbor-secret-1", starter_rates=True)
        db.commit()
        with pytest.raises(ValueError):
            create_company(db, "Dup", "harbor", "x@harbor.example", "x", "harbor-secret-1")
    hb = login("owner@harbor.example", "harbor-secret-1")
    assert {x["email"] for x in call(hb, "GET", "/api/users")} == {"owner@harbor.example"}
    call(hb, "PATCH", f"/api/users/{u['id']}", {"active": True}, expect=404)
    s = call(hb, "GET", "/api/settings")
    codes = {r["assembly_code"] for r in s["rates"]}
    assert {"SID-VINYL", "SID-FC", "TRIM-PVC", "FC-BASE", "FC-DOOR"} <= codes  # starter rates for every trade
    assert all("starter" in r["notes"] for r in s["rates"])
    assert all(r["rate"] != "10.0000" for r in s["rates"] if r["assembly_code"] == "SID-VINYL")  # not Pinto's rate
    assert call(hb, "GET", "/api/projects") == []
