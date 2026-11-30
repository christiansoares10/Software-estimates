"""Company rate configuration: SF/LF/EA/HR units, per-person vs per-crew basis,
crews, and time-based labor lines."""
from decimal import Decimal as D

from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def h():
    r = client.post("/api/login", json={"email": "estimator@pinto.example", "password": "pinto-demo"})
    return {"Authorization": f"Bearer {r.json()['token']}"}


def call(hd, m, p, j=None, expect=200):
    r = client.request(m, p, json=j, headers=hd)
    assert r.status_code == expect, f"{m} {p} -> {r.status_code} {r.text}"
    return r.json()


def test_crews_rates_and_hour_based_labor():
    hd = h()
    crew = call(hd, "POST", "/api/settings/crews", {"code": "crew4", "name": "Four-person crew", "size": 4, "base_wage": "40", "burden_pct": "0.25"})
    assert crew["code"] == "CREW4"
    call(hd, "POST", "/api/settings/crews", {"code": "CREW4", "base_wage": "1", "burden_pct": "0"}, expect=409)
    call(hd, "POST", "/api/settings/crews", {"code": "BAD", "base_wage": "40", "burden_pct": "25"}, expect=422)  # 25 is not 25%
    call(hd, "POST", "/api/settings/rates", {"assembly_code": "PANEL", "description": "panel siding", "unit": "SQM", "rate": 5, "crew_code": "CREW4"}, expect=422)
    call(hd, "POST", "/api/settings/rates", {"assembly_code": "PANEL", "description": "panel siding", "unit": "SF", "rate": 5, "crew_code": "NOPE"}, expect=422)
    r = call(hd, "POST", "/api/settings/rates", {"assembly_code": "panel", "description": "panel siding", "unit": "SF", "rate": 200,
                                                 "basis": "crew_hour", "crew_code": "CREW4", "waste_pct": "0.08", "material_keywords": "panel, nichiha"})
    assert r["assembly_code"] == "PANEL" and r["basis"] == "crew_hour" and r["material_keywords"] == ["panel", "nichiha"]
    call(hd, "PATCH", f"/api/settings/rates/{r['id']}", {"rate": 0}, expect=422)
    call(hd, "PATCH", f"/api/settings/rates/{r['id']}", {"waste_pct": 10}, expect=422)

    p = call(hd, "POST", "/api/projects", {"name": "Rates test (FICTIONAL)"})
    # 2,000 SF at 200 SF per crew-hour with 4 people = 10 crew-hours = 40 person-hours x $50 = $2,000
    call(hd, "POST", f"/api/projects/{p['id']}/estimate/lines", {"cost_type": "labor", "scope_category": "siding", "description": "Panel siding",
                                                                 "quantity": 2000, "unit": "SF", "productivity": 200, "productivity_basis": "crew_hour",
                                                                 "crew_code": "CREW4", "line_key": "labor:panel"})
    # time-based: 16 hours of cleanup with the Pinto crew ($62.50) = $1,000
    call(hd, "POST", f"/api/projects/{p['id']}/estimate/lines", {"cost_type": "labor", "scope_category": "cleanup", "description": "Daily cleanup",
                                                                 "quantity": 16, "unit": "HR", "crew_code": "SID", "line_key": "labor:cleanup"})
    call(hd, "POST", f"/api/projects/{p['id']}/estimate/lines", {"cost_type": "labor", "description": "no rate", "quantity": 5, "unit": "SF",
                                                                 "productivity": 5, "line_key": "labor:x"}, expect=422)
    call(hd, "POST", f"/api/projects/{p['id']}/estimate/lines", {"cost_type": "labor", "description": "no productivity", "quantity": 5, "unit": "SF",
                                                                 "crew_code": "SID", "line_key": "labor:y"}, expect=422)
    lines = {l["line_key"]: l for l in call(hd, "GET", f"/api/projects/{p['id']}/estimate")["lines"]}
    assert D(lines["labor:panel"]["person_hours"]) == D("40.00") and D(lines["labor:panel"]["cost"]) == D("2000.00")
    assert D(lines["labor:cleanup"]["person_hours"]) == D("16.00") and D(lines["labor:cleanup"]["cost"]) == D("1000.00")
