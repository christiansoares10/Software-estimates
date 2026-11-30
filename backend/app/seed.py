"""Seed tenants, users and company rate libraries. Rates are company data,
not sample results; they are what an estimator would configure in Settings."""
from decimal import Decimal as D

from sqlalchemy import select

from .models import Company, Crew, EquipmentRate, ProductionRate, User
from .services.tenancy import hash_password

PINTO = {
    "name": "Pinto Construction Group", "slug": "pinto",
    "users": [("admin@pinto.example", "Pinto Admin", "admin", "pinto-admin"),
              ("estimator@pinto.example", "Pinto Estimator", "estimator", "pinto-demo"),
              ("viewer@pinto.example", "Pinto Viewer", "viewer", "pinto-demo")],
    "overhead": D("0.10"), "margin": D("0.15"),
    "crews": [("SID", "Siding installer (per person)", 3, D("50.00"), D("0.25"))],
    "rates": [
        ("SID-VINYL", "vinyl lap siding", "SF", D("10"), "person_hour", "SID", D("0.10"), D("2.10"), ["vinyl"]),
        ("SID-FC", "fiber cement lap siding", "SF", D("7.5"), "person_hour", "SID", D("0.10"), D("3.40"), ["fiber cement"]),
        ("TRIM-PVC", "cellular PVC exterior trim", "LF", D("8"), "person_hour", "SID", D("0.05"), D("4.25"), ["pvc", "trim"]),
        ("TRIM-FC", "fiber cement exterior trim", "LF", D("6"), "person_hour", "SID", D("0.05"), D("3.10"), ["fiber cement trim"]),
    ],
    "equipment": [("BOOM-60", "60 ft articulating boom lift", "WK", D("1450.00"), ["lift", "boom", "aerial", "access equipment"])],
}
BAYLINE = {
    "name": "Bayline Exteriors (fictional second tenant)", "slug": "bayline",
    "users": [("estimator@bayline.example", "Bayline Estimator", "estimator", "bayline-demo")],
    "overhead": D("0.12"), "margin": D("0.20"),
    "crews": [("CREW4", "Four-person siding crew", 4, D("44.00"), D("0.30"))],
    "rates": [("SID-VINYL", "vinyl siding", "SF", D("200"), "crew_hour", "CREW4", D("0.08"), D("1.95"), ["vinyl"])],
    "equipment": [],
}


def seed_company(db, spec) -> Company:
    co = db.execute(select(Company).where(Company.slug == spec["slug"])).scalar_one_or_none()
    if co is None:
        co = Company(name=spec["name"], slug=spec["slug"], overhead_pct=spec["overhead"], target_margin_pct=spec["margin"])
        db.add(co)
        db.flush()
    for email, name, role, pw in spec["users"]:
        if not db.execute(select(User).where(User.email == email)).scalar_one_or_none():
            db.add(User(company_id=co.id, email=email, name=name, role=role, password_hash=hash_password(pw)))
    for code, name, size, wage, burden in spec["crews"]:
        if not db.execute(select(Crew).where(Crew.company_id == co.id, Crew.code == code)).scalar_one_or_none():
            db.add(Crew(company_id=co.id, code=code, name=name, size=size, base_wage=wage, burden_pct=burden))
    for code, desc, unit, rate, basis, crew, waste, mat, kw in spec["rates"]:
        if not db.execute(select(ProductionRate).where(ProductionRate.company_id == co.id, ProductionRate.assembly_code == code)).scalar_one_or_none():
            db.add(ProductionRate(company_id=co.id, trade_code="siding_trim", assembly_code=code, description=desc, unit=unit,
                                  rate=rate, basis=basis, crew_code=crew, waste_pct=waste, material_unit_cost=mat, material_keywords=kw))
    for code, desc, unit, rate, kw in spec["equipment"]:
        if not db.execute(select(EquipmentRate).where(EquipmentRate.company_id == co.id, EquipmentRate.code == code)).scalar_one_or_none():
            db.add(EquipmentRate(company_id=co.id, code=code, description=desc, unit=unit, rate=rate, keywords=kw))
    db.flush()
    return co


def seed_trade_starters(db, co, trade):
    """Generic starter values for a trade the company has not configured yet."""
    if db.execute(select(ProductionRate).where(ProductionRate.company_id == co.id, ProductionRate.trade_code == trade.CODE)).first():
        return
    for code, name, size, wage, burden in trade.STARTER_CREWS:
        if not db.execute(select(Crew).where(Crew.company_id == co.id, Crew.code == code)).scalar_one_or_none():
            db.add(Crew(company_id=co.id, code=code, name=name, size=size, base_wage=D(wage), burden_pct=D(burden)))
    for code, desc, unit, rate, basis, crew, waste, mat, kw in trade.STARTER_RATES:
        if not db.execute(select(ProductionRate).where(ProductionRate.company_id == co.id, ProductionRate.assembly_code == code)).scalar_one_or_none():
            db.add(ProductionRate(company_id=co.id, trade_code=trade.CODE, assembly_code=code, description=desc, unit=unit, rate=D(rate),
                                  basis=basis, crew_code=crew, waste_pct=D(waste), material_unit_cost=D(mat), material_keywords=kw,
                                  notes="Generic starter value - replace with your own"))
    db.flush()


def seed(db):
    from .trades import finish_carpentry
    pinto = seed_company(db, PINTO)
    seed_trade_starters(db, pinto, finish_carpentry)
    seed_company(db, BAYLINE)
    db.commit()


if __name__ == "__main__":
    from .db import SessionLocal
    with SessionLocal() as s:
        seed(s)
    print("Seeded Pinto Construction Group and Bayline Exteriors (fictional).")
