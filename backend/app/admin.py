"""Tenant onboarding for licensed subcontractors.

    python -m app.admin create-company --name "Acme Siding" --slug acme \\
        --admin-email owner@acme.example --admin-name "Acme Owner" --password '...' [--starter-rates]

Each company starts with no projects and either an empty rate library or the
generic starter library (never another company's rates).
"""
import argparse
from decimal import Decimal as D

from sqlalchemy import select

from .db import SessionLocal
from .models import Company, Crew, EquipmentRate, ProductionRate, User
from .services.tenancy import hash_password
from .trades import TRADES


def create_company(db, name, slug, admin_email, admin_name, password, starter_rates=False) -> Company:
    if db.execute(select(Company).where(Company.slug == slug)).scalar_one_or_none():
        raise ValueError(f"company slug {slug!r} already exists")
    if db.execute(select(User).where(User.email == admin_email.lower())).scalar_one_or_none():
        raise ValueError(f"user {admin_email} already exists")
    if len(password) < 10:
        raise ValueError("password must be at least 10 characters")
    co = Company(name=name, slug=slug)
    db.add(co)
    db.flush()
    db.add(User(company_id=co.id, email=admin_email.lower(), name=admin_name, role="admin", password_hash=hash_password(password)))
    if starter_rates:
        for trade in TRADES.values():
            for code, cname, size, wage, burden in trade.STARTER_CREWS:
                db.add(Crew(company_id=co.id, code=code, name=cname, size=size, base_wage=D(wage), burden_pct=D(burden)))
            for code, desc, unit, rate, basis, crew, waste, mat, kw in trade.STARTER_RATES:
                db.add(ProductionRate(company_id=co.id, trade_code=trade.CODE, assembly_code=code, description=desc, unit=unit,
                                      rate=D(rate), basis=basis, crew_code=crew, waste_pct=D(waste), material_unit_cost=D(mat),
                                      material_keywords=kw, notes="Generic starter value - replace with your own"))
            for code, desc, unit, rate, kw in trade.STARTER_EQUIPMENT:
                db.add(EquipmentRate(company_id=co.id, code=code, description=desc, unit=unit, rate=D(rate), keywords=kw))
    db.flush()
    return co


def main():
    p = argparse.ArgumentParser()
    sp = p.add_subparsers(dest="cmd", required=True)
    c = sp.add_parser("create-company")
    for a in ("--name", "--slug", "--admin-email", "--admin-name", "--password"):
        c.add_argument(a, required=True)
    c.add_argument("--starter-rates", action="store_true")
    a = p.parse_args()
    with SessionLocal() as db:
        co = create_company(db, a.name, a.slug, a.admin_email, a.admin_name, a.password, a.starter_rates)
        db.commit()
        print(f"Created company {co.name} ({co.id}); admin {a.admin_email}")


if __name__ == "__main__":
    main()
