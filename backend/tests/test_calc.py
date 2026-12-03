from decimal import Decimal as D

import pytest

from app import calc


def test_purchase_vs_installed():
    assert calc.purchase_quantity(D("3000"), D("0.10")) == D("3300")
    assert calc.purchase_quantity(D("240"), D("0.05")) == D("252")
    assert calc.purchase_quantity(D("100.2"), D("0")) == D("101")  # rounds up to whole purchase units


def test_person_hour_vs_crew_hour():
    assert calc.person_hours(3000, 10, "person_hour") == D("300.00")
    # 200 SF per crew-hour with a 4-person crew = 15 crew-hours = 60 person-hours
    assert calc.person_hours(3000, 200, "crew_hour", 4) == D("60.00")
    with pytest.raises(ValueError):
        calc.person_hours(1, 0)


def test_labor_cost_and_burden():
    assert calc.burdened_rate(D("50"), D("0.25")) == D("62.50")
    assert calc.labor_cost(calc.person_hours(3000, 10), D("62.50")) == D("18750.00")
    assert calc.labor_cost(calc.person_hours(3000, D("7.5")), D("62.50")) == D("25000.00")


def test_margin_is_not_markup():
    price = calc.price_from_margin(D("85"), D("0.15"))
    assert price == D("100")
    assert calc.markup_from_margin(D("0.15")).quantize(D("0.0001")) == D("0.1765")


def test_labor_only_material_not_charged():
    l = {"cost_type": "material", "quantity": D("3000"), "purchase_quantity": D("3300"), "unit_cost": D("3.40"),
         "furnished_by": "gc", "status": "approved"}
    assert calc.compute_line(l, "labor_only")["cost"] == D("0.00")
    assert calc.compute_line({**l, "furnished_by": "sub"}, "labor_materials")["cost"] == D("11220.00")


def test_bid_parts_kept_separate():
    lines = [
        {"cost_type": "labor", "quantity": 3000, "productivity": 10, "labor_rate": D("62.50"), "status": "approved", "bid_part": "base"},
        {"cost_type": "labor", "quantity": 3000, "productivity": 40, "labor_rate": D("62.50"), "status": "approved", "bid_part": "alternate:1"},
        {"cost_type": "equipment", "quantity": 4, "unit_cost": 1450, "status": "proposed", "bid_part": "base"},
    ]
    s = calc.summarize(lines, "labor_only", D("0.10"), D("0.15"))
    assert s["parts"]["base"]["labor"] == D("18750.00")
    assert s["parts"]["base"]["equipment"] == D("0.00")  # unapproved line carries no money
    assert s["parts"]["alternate:1"]["labor"] == D("4687.50")
    assert s["parts"]["base"]["price"] == D("24265")  # 18750 * 1.1 / 0.85 = 24264.71
