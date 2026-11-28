"""Scripted walkthrough of the FICTIONAL sample bid against a running server.

    scripts/dev.sh            # in one terminal
    python scripts/demo_walkthrough.py [--base http://localhost:8000] [--stop-at addendum1|addendum2|draft|final]

Everything goes through the public API exactly as the UI would. Takeoff items
created here are tagged 'scripted_demo'. The script stops before final
sign-off unless --stop-at final is given, so an estimator can finish in the UI.
"""
import argparse
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app import demo_takeoff  # noqa: E402

p = argparse.ArgumentParser()
p.add_argument("--base", default="http://localhost:8000")
p.add_argument("--stop-at", default="draft", choices=["original", "addendum1", "addendum2", "draft", "final"])
a = p.parse_args()
c = httpx.Client(base_url=a.base, timeout=120)
tok = c.post("/api/login", json={"email": "estimator@pinto.example", "password": "pinto-demo"}).json()["token"]
c.headers["Authorization"] = f"Bearer {tok}"


def call(m, path, j=None):
    r = c.request(m, path, json=j)
    if r.status_code >= 400:
        raise SystemExit(f"{m} {path} -> {r.status_code} {r.text}")
    return r.json()


def upload(pid, name):
    r = call("POST", f"/api/projects/{pid}/sample-upload", {"filename": name})
    print(f"  uploaded {name}{' (duplicate)' if r['duplicate'] else ''}")
    while True:
        jobs = call("GET", f"/api/projects/{pid}/jobs")
        if not any(j["status"] in ("queued", "running") for j in jobs):
            failed = [j for j in jobs if j["status"] == "failed"]
            if failed:
                raise SystemExit(f"processing failed: {failed[0]['message']}")
            return
        time.sleep(0.5)


def decide_all(pid, accept_types, reason):
    for ins in call("GET", f"/api/projects/{pid}/addenda")["instructions"]:
        for ch in ins["changes"]:
            if ch["status"] == "pending":
                ok = ins["trade_relevant"] and ch["change_type"] in accept_types
                call("POST", f"/api/changes/{ch['id']}/decide", {"accept": ok, "reason": reason if ok else "Not applicable to our trade"})
                print(f"  {'accepted' if ok else 'rejected'}: {ins['item_identifier']} {ch['title']}")


proj = call("POST", "/api/projects/sample")
pid = proj["id"]
print(f"Created FICTIONAL sample project {pid}")
for n in ["01_Invitation_to_Bid_and_Instructions.pdf", "02_Drawings_Bid_Set.pdf", "03_Project_Manual_Specifications.pdf",
          "04_GC_Scope_of_Work_Siding.docx", "05_GC_Bid_Form_Siding.xlsx"]:
    upload(pid, n)
pages = {}
for d in call("GET", f"/api/projects/{pid}/documents"):
    if d["doc_type"] == "drawings":
        for pg in call("GET", f"/api/documents/{d['id']}")["pages"]:
            pages[pg["sheet_number"]] = pg["id"]
demo_takeoff.run(call, pid, pages["A-201"], pages["A-202"])
call("POST", f"/api/projects/{pid}/estimate/sync")
for body in [{"cost_type": "equipment", "scope_category": "access", "description": "60 ft articulating boom lift", "quantity": 4, "unit": "WK", "unit_cost": 1450, "line_key": "equipment:lift"},
             {"cost_type": "supervision", "scope_category": "supervision", "description": "Working foreman (non-installing time)", "quantity": 40, "unit": "HR", "unit_cost": 75, "line_key": "supervision:foreman"},
             {"cost_type": "labor", "bid_part": "alternate:1", "scope_category": "siding", "description": "Alternate No. 1: install rainscreen furring strips", "quantity": 3000, "unit": "SF", "productivity": 40, "productivity_basis": "person_hour", "labor_rate": "62.50", "line_key": "labor:alt1-furring"}]:
    call("POST", f"/api/projects/{pid}/estimate/lines", body)
e = call("GET", f"/api/projects/{pid}/estimate")
for l in e["lines"]:
    call("PATCH", f"/api/estimate-lines/{l['id']}", {"status": "approved"})
e = call("POST", f"/api/estimates/{e['estimate']['id']}/approve")
print(f"Estimate v1 approved: base ${e['estimate']['totals']['parts']['base']['price']}")
call("POST", f"/api/projects/{pid}/proposal/draft")
if a.stop_at == "original":
    raise SystemExit(f"Open {a.base} and select the sample project.")
upload(pid, "06_Addendum_01.pdf")
decide_all(pid, {"change_material", "clarification"}, "Scripted demo: accepted per addendum")
if a.stop_at == "addendum1":
    raise SystemExit(f"Stopped after Addendum 1. Open {a.base}.")
upload(pid, "07_A-402_Rev1_Addendum1_Attachment.pdf")
decide_all(pid, {"replace_sheet"}, "Revised sheet received")
upload(pid, "08_Addendum_02.pdf")
upload(pid, "09_GC_Bid_Form_Rev1_Addendum_02.xlsx")
decide_all(pid, {"set_deadline", "replace_bid_form", "add_requirement"}, "Per Addendum 2")
e = call("GET", f"/api/projects/{pid}/estimate")
e = call("POST", f"/api/estimates/{e['estimate']['id']}/approve")
print(f"Estimate v{e['estimate']['version_no']} approved: base ${e['estimate']['totals']['parts']['base']['price']}")
call("POST", f"/api/projects/{pid}/proposal/draft")
if a.stop_at == "addendum2":
    raise SystemExit(f"Stopped after Addendum 2 (scope answers still need review). Open {a.base}.")
pkg = call("POST", f"/api/projects/{pid}/packages", {"final": False})
print(f"Draft package: {len(pkg['files'])} files (open 'Reconcile & export' to download).")
if a.stop_at == "final":
    print("Final sign-off requires the estimator to answer every GC row; run the acceptance test to see the full path:")
    print("  scripts/test.sh -k acceptance")
print(f"Done. Open {a.base} and select '{proj['name']}'. Remaining estimator work is listed under Issues and Reconcile.")
