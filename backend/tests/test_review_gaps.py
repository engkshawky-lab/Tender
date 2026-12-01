"""Commercial-review gaps: sample approval in lead time, data-readiness target, pricing-effort KPI,
AI running cost, and the startup schema sync that keeps an older deployed database working."""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, text

from app.main import app
from app.schema_sync import sync
from app.services.ai import record_usage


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


def test_schema_sync_adds_new_columns_to_old_database(tmp_path):
    eng = create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    with eng.begin() as conn:   # a 'tasks' table as created by an older version (no hours column)
        conn.execute(text("CREATE TABLE tasks (id INTEGER PRIMARY KEY, tender_id INTEGER, title VARCHAR(300), step INTEGER, "
                          "assignee_id INTEGER, due_date DATE, status VARCHAR(20))"))
        conn.execute(text("INSERT INTO tasks (tender_id, title, status) VALUES (1, 'old task', 'open')"))
    done = sync(eng)
    assert any("ADD COLUMN hours" in s for s in done)
    assert "hours" in {c["name"] for c in inspect(eng).get_columns("tasks")}
    with eng.connect() as conn:
        assert conn.execute(text("SELECT title FROM tasks")).scalar() == "old task"      # data kept
    assert sync(eng) == []                                                             # idempotent


def test_sample_approval_added_to_lead_time(c, H):
    t = ok(c.post("/api/tenders", headers=H, json={"name": "عينات", "project_type": "building"}))
    it = ok(c.post(f"/api/tenders/{t['id']}/boq/items", headers=H, json={"item_ref": "1", "description": "بورسلين مستورد", "unit": "م2", "quantity": 100}))
    pk = ok(c.post(f"/api/tenders/{t['id']}/packages", headers=H, json={"name": "تشطيبات", "required_on_site_month": 3}))
    ok(c.patch("/api/boq/items", headers=H, json=[{"id": it["id"], "package_id": pk["id"]}]))
    sup = ok(c.post("/api/suppliers", headers=H, json={"name": "مورد بورسلين"}))
    ok(c.post(f"/api/tenders/{t['id']}/quotations", headers=H, json={"package_id": pk["id"], "supplier_id": sup["id"], "lead_time_days": 70,
                                                                    "lines": [{"boq_item_id": it["id"], "unit_rate": 900}]}))
    flags = lambda: ok(c.get(f"/api/packages/{pk['id']}/comparison", headers=H))["quotations"][0]["flags"]  # noqa: E731
    assert not any(f["code"] == "lead_time" for f in flags())                       # 70 days ≤ month 3
    ok(c.patch(f"/api/packages/{pk['id']}", headers=H, json={"sample_required": True, "sample_approval_days": 30}))
    lt = next(f for f in flags() if f["code"] == "lead_time")                         # 70 + 30 > 90
    assert lt["days"] == 100 and lt["sample_days"] == 30


def test_kpis_effort_readiness_and_ai_cost(c, H):
    ok(c.put("/api/settings/data_readiness", headers=H, json={"target_projects": 4, "owner": "م. منى", "due_date": "2027-01-31"}))
    ok(c.put("/api/settings/ai_pricing", headers=H, json={"input_per_mtok_usd": 4, "output_per_mtok_usd": 20}))
    t = ok(c.post("/api/tenders", headers=H, json={"name": "قياس الجهد", "project_type": "building"}))
    for title, h in (("حصر", 6), ("تحليل أسعار", 10.5)):
        x = ok(c.post(f"/api/tenders/{t['id']}/tasks", headers=H, json={"title": title}))
        ok(c.patch(f"/api/tasks/{x['id']}", headers=H, json={"hours": h, "status": "done"}))
    ok(c.patch(f"/api/tenders/{t['id']}", headers=H, json={"status": "submitted"}))
    record_usage("tender_analysis", "claude-opus-5-5", 120_000, 8_000)
    d = ok(c.get("/api/dashboard", headers=H))
    assert d["avg_pricing_hours"] == pytest.approx(16.5) and d["pricing_hours_tenders"] == 1
    assert d["ai_month"]["calls"] >= 1 and d["ai_month"]["cost_usd"] >= (120_000 * 4 + 8_000 * 20) / 1e6 - 1e-9
    r = d["data_readiness"]
    assert r["target"] == 4 and r["owner"] == "م. منى" and r["due_date"] == "2027-01-31" and r["days_left"] is not None
    assert ok(c.get("/api/references/readiness", headers=H))["target"] == 4
