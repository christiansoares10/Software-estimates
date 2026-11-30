"""Second trade: finish carpentry. Proves the trade plug-in model end to end
on a FICTIONAL GC scope sheet in a common real-world layout."""
import subprocess
import sys
from decimal import Decimal as D
from pathlib import Path

from fastapi.testclient import TestClient

from app import jobs
from app.main import app

ROOT = Path(__file__).resolve().parents[2]
client = TestClient(app)


def call(hd, m, p, j=None, expect=200):
    r = client.request(m, p, json=j, headers=hd)
    assert r.status_code == expect, f"{m} {p} -> {r.status_code} {r.text}"
    return r.json()


def test_finish_carpentry_project():
    f = ROOT / "sample/files/13_Finish_Carpentry_Scope_Sheet.xlsx"
    if not f.exists():
        subprocess.run([sys.executable, str(ROOT / "sample/generate_sample.py")], check=True)
    hd = {"Authorization": "Bearer " + client.post("/api/login", json={"email": "estimator@pinto.example", "password": "pinto-demo"}).json()["token"]}
    assert {t["code"] for t in call(hd, "GET", "/api/trades")} == {"siding_trim", "finish_carpentry"}
    call(hd, "POST", "/api/projects", {"name": "x", "trade_code": "plumbing"}, expect=422)
    p = call(hd, "POST", "/api/projects", {"name": "Finish test (FICTIONAL)", "trade_code": "siding_trim"})
    r = client.post(f"/api/projects/{p['id']}/documents", files={"file": (f.name, f.read_bytes())}, headers=hd)
    assert r.status_code == 200
    jobs.run_pending()
    # switching the project's trade re-reads the GC scope documents
    call(hd, "PATCH", f"/api/projects/{p['id']}", {"trade_code": "finish_carpentry"})
    jobs.run_pending()
    form = next(x for x in call(hd, "GET", f"/api/projects/{p['id']}/scope")["forms"] if x["source"] == "form")
    rows = {r["original_text"]: r for r in form["rows"]}
    assert rows["TRIM"]["row_kind"] == "header" and rows["DOORS"]["row_kind"] == "header"
    bc = rows["Furnish and install base and casing"]
    assert bc["trade_relevant"] and bc["answer_choices"] == ["Y", "N"] and bc["response_cell"] == "Scope!B5" and bc["response_cell_confirmed"]
    assert {(o["verb"], o["category"]) for o in bc["obligations"]} == {("furnish", "base"), ("install", "base"), ("furnish", "casing"), ("install", "casing")}
    assert rows["Install owner-furnished prehung doors"]["categories"][0] == "doors"
    assert rows["Lump sum base bid"]["row_kind"] == "amount" and rows["Lump sum base bid"]["amount_cell"] == "Scope!C14"

    t = call(hd, "GET", f"/api/projects/{p['id']}/takeoff")
    assert "base" in t["categories"] and {a["code"] for a in t["assemblies"]} >= {"FC-BASE", "FC-DOOR"}
    assert not any(a["code"].startswith("SID") for a in t["assemblies"])  # only this trade's assemblies
    call(hd, "POST", f"/api/projects/{p['id']}/takeoff", {"label": "Base, all units", "category": "base", "measure_type": "linear",
                                                         "assembly_code": "FC-BASE", "quantity": 1000, "override_reason": "From unit plans"})
    call(hd, "POST", f"/api/projects/{p['id']}/takeoff", {"label": "Prehung doors", "category": "doors", "measure_type": "count",
                                                         "assembly_code": "FC-DOOR", "quantity": 40, "override_reason": "Door schedule"})
    e = call(hd, "POST", f"/api/projects/{p['id']}/estimate/sync")
    lines = {l["line_key"]: l for l in e["lines"]}
    # 1,000 LF / 25 LF per person-hour = 40 PH; 40 doors / 0.5 per person-hour = 80 PH
    assert D(lines["labor:FC-BASE"]["person_hours"]) == D("40.00") and D(lines["labor:FC-DOOR"]["person_hours"]) == D("80.00")
    assert lines["labor:FC-BASE"]["unit"] == "LF" and lines["labor:FC-DOOR"]["unit"] == "EA"
    for l in e["lines"]:
        call(hd, "PATCH", f"/api/estimate-lines/{l['id']}", {"status": "approved"})
    call(hd, "POST", f"/api/estimates/{e['estimate']['id']}/approve")
    form = next(x for x in call(hd, "GET", f"/api/projects/{p['id']}/scope")["forms"] if x["source"] == "form")
    rows = {r["original_text"]: r for r in form["rows"]}
    bc = rows["Furnish and install base and casing"]
    cov = {(o["verb"], o["category"]): o["covered"] for o in bc["obligations"]}
    assert cov[("install", "base")] is True and cov[("furnish", "base")] is False and cov[("install", "casing")] is False
    assert bc["proposed_answer"] is None  # not an unsupported "Y"
    prop = call(hd, "POST", f"/api/projects/{p['id']}/proposal/draft")
    titles = {s["title"] for s in prop["content"]["scope"]}
    assert {"Base", "Doors"} <= titles and prop["content"]["trade"] == "Finish Carpentry"
