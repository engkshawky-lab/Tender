"""Crew productivity library: import (sections, sub-activities, subtotal rows, duplicated sheets, crew-text
mismatch), trade day rates, crew-based build-up with sub-activity ratios — checked against hand calculation."""
import pytest
from fastapi.testclient import TestClient

from conftest import SAMPLES
from app.main import app
from app.services.productivity import parse_mix, TRADES, EQUIPMENT, parse_workbook


@pytest.fixture(scope="module")
def c():
    with TestClient(app) as client:
        yield client


def ok(r):
    assert r.status_code == 200, r.text
    return r.json()


@pytest.fixture(scope="module")
def H(c):
    t = ok(c.post("/api/auth/login", data={"username": "admin", "password": "admin123"}))["access_token"]
    return {"Authorization": f"Bearer {t}"}


def test_crew_text_parsing_and_aliases():
    assert parse_mix("0.75 Operator    6 Driver  1.5 Helper", TRADES) == [("operator", 0.75, "Operator"), ("driver", 6.0, "Driver"), ("helper", 1.5, "Helper")]
    assert parse_mix("1 Carpenter  18 Helper     6 Mason      1 Steel Fixer", TRADES)[3][0] == "steel_fixer"
    assert parse_mix("2 Technican", TRADES)[0][0] == "technician"                   # typo in source files
    assert [k for k, _, _ in parse_mix(".056 M. Crane  6 D. Truck 1 Bob Cat", EQUIPMENT)] == ["mobile_crane", "dump_truck", "bobcat"]


def test_parse_sample_workbook():
    out = parse_workbook("p.xlsx", (SAMPLES / "productivity_rates_sample.xlsx").read_bytes(), "Sample")
    recs = out["records"]
    assert len(recs) == 9                                    # second sheet repeats the same norms → not duplicated
    assert out["sheets"] == ["TURNER", "UT-Overall"]
    assert {r["section"] for r in recs} == {"SITEWORKS", "SUBSTRUCTURE", "FINISHES"}
    rcc = [r for r in recs if r["activity"] == "RCC For Footings"]
    assert [r["sub_activity"] for r in rcc] == ["Casting", "Formworks", "Rebars", "Deshuttering"]
    assert len({r["group_key"] for r in rcc}) == 1
    termite = next(r for r in recs if r["activity"].startswith("Anti-Termite"))
    assert termite["crew"] == [{"trade": "technician", "count": 1.0}] and termite["warnings"]  # Tot. Man wins, flagged


def test_import_rates_and_crew_build_up(c, H):
    with open(SAMPLES / "productivity_rates_sample.xlsx", "rb") as f:
        r = ok(c.post("/api/productivity/import", headers=H, files={"file": ("rates.xlsx", f)}, data={"library": "AMSC sample"}))
    assert r["records"] == 9 and len(r["warnings"]) == 1
    rates = {x["code"]: x for x in ok(c.get("/api/productivity/crew-rates", headers=H))}
    assert len(rates) >= 8                     # every trade / equipment in the file has a day-rate resource
    assert rates["CREW-HELPER"]["price"] == 0 and rates["CREW-HELPER"]["unit"] == "day"
    day = {"CREW-CARPENTER": 900, "CREW-HELPER": 450, "CREW-MASON": 800, "CREW-STEEL_FIXER": 850, "CREW-OPERATOR": 700,
           "EQ-VIBRATOR": 300, "EQ-MOBILE_CRANE": 6000}
    for code, price in day.items():
        ok(c.patch(f"/api/resources/{rates[code]['id']}", headers=H, json={"price": price}))
    # re-import replaces the library and keeps the day rates
    with open(SAMPLES / "productivity_rates_sample.xlsx", "rb") as f:
        assert ok(c.post("/api/productivity/import", headers=H, files={"file": ("rates.xlsx", f)}, data={"library": "AMSC sample"}))["new_trade_resources"] == 0
    lib = ok(c.get("/api/productivity?q=plaster", headers=H))
    plaster = lib["items"][0]
    assert plaster["activity"] == "Internal Plaster" and plaster["labour_cost"] == pytest.approx((800 + 2 * 450) / 25)

    t = ok(c.post("/api/tenders", headers=H, json={"name": "إنتاجية", "project_type": "building"}))
    it = ok(c.post(f"/api/tenders/{t['id']}/boq/items", headers=H, json={"item_ref": "1", "description": "RCC for footings", "unit": "م3", "quantity": 100}))
    e = ok(c.post(f"/api/tenders/{t['id']}/estimates", headers=H, json={}))
    cand = ok(c.get(f"/api/estimates/{e['id']}/items/{it['id']}/productivity", headers=H))
    g = cand["groups"][0]
    assert g["activity"] == "RCC For Footings"
    f = {x["sub_activity"]: x["default_factor"] for x in g["records"]}
    assert f == {"Casting": 1.0, "Formworks": 4.0, "Rebars": 180.0, "Deshuttering": 4.0}   # from source quantities
    factors = {str(x["id"]): x["default_factor"] for x in g["records"]}
    dry = ok(c.post(f"/api/estimates/{e['id']}/items/{it['id']}/from-productivity", headers=H, json={"factors": factors, "dry_run": True}))
    lines = {l["description"]: l for l in dry["lines"]}
    carp = 1 / 180 + 2 * 4 / 12 + 2 * 4 / 35
    helper = 18 / 180 + 1 * 4 / 12 + 1 * 180 / 250 + 1 * 4 / 35
    crane = 0.056 * 4 / 12 + 0.056 * 180 / 250 + 0.056 * 4 / 35
    assert lines["نجار مسلح"]["coefficient"] == pytest.approx(carp, abs=1e-6)
    assert lines["عامل مساعد"]["coefficient"] == pytest.approx(helper, abs=1e-6)
    assert lines["ونش متحرك"]["coefficient"] == pytest.approx(crane, abs=1e-6) and lines["ونش متحرك"]["kind"] == "equipment"
    expected = (carp * 900 + helper * 450 + 6 / 180 * 800 + (1 / 180 + 180 / 250) * 850 + crane * 700 + 0.5 / 180 * 300 + crane * 6000)
    assert dry["unit_cost"] == pytest.approx(expected, abs=1e-5) and not dry["missing_rates"]
    assert not ok(c.get(f"/api/estimates/{e['id']}/lines", headers=H))           # dry run saved nothing
    ok(c.post(f"/api/estimates/{e['id']}/items/{it['id']}/from-productivity", headers=H, json={"factors": factors}))
    calc = ok(c.get(f"/api/estimates/{e['id']}/calc", headers=H))
    row = next(x for x in calc["items"] if x["id"] == it["id"])
    assert row["direct_rate"] == pytest.approx(expected, abs=0.01)
    assert row["by_kind"]["labor"] > 0 and row["by_kind"]["equipment"] > 0

    # Arabic BOQ wording finds the English norm (bilingual glossary)
    it_ar = ok(c.post(f"/api/tenders/{t['id']}/boq/items", headers=H, json={"item_ref": "1/ب", "description": "بالمتر المكعب توريد وصب خرسانة مسلحة للقواعد", "unit": "م3", "quantity": 50}))
    assert ok(c.get(f"/api/estimates/{e['id']}/items/{it_ar['id']}/productivity", headers=H))["groups"][0]["activity"] == "RCC For Footings"
    it_pl = ok(c.post(f"/api/tenders/{t['id']}/boq/items", headers=H, json={"item_ref": "1/ج", "description": "بالمتر المربع بياض داخلي", "unit": "م2", "quantity": 50}))
    assert ok(c.get(f"/api/estimates/{e['id']}/items/{it_pl['id']}/productivity", headers=H))["groups"][0]["activity"] == "Internal Plaster"

    # a crew whose day rate is not set → flagged before approval
    it2 = ok(c.post(f"/api/tenders/{t['id']}/boq/items", headers=H, json={"item_ref": "2", "description": "Anti-termite treatment under footings", "unit": "م2", "quantity": 500}))
    g2 = ok(c.get(f"/api/estimates/{e['id']}/items/{it2['id']}/productivity", headers=H))["groups"][0]
    assert g2["activity"].startswith("Anti-Termite") and g2["missing_rates"]
    ok(c.post(f"/api/estimates/{e['id']}/items/{it2['id']}/from-productivity", headers=H, json={"factors": {str(g2["records"][0]["id"]): 1}}))
    checks = ok(c.get(f"/api/estimates/{e['id']}/checks", headers=H))
    assert any(x["code"] == "zero_price_line" and x["item_id"] == it2["id"] for x in checks)
    assert c.post(f"/api/estimates/{e['id']}/items/{it2['id']}/from-productivity", headers=H, json={"factors": {}}).status_code == 422
