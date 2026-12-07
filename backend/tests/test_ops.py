"""Go-live readiness, backups (create → restore into an empty database with files), and productivity norms
that the pricing team edits / approves and that survive a re-import."""
import io
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select

from conftest import SAMPLES
from app.db import engine
from app.main import app
from app.models import Document, Tender, User
from app.services.backup import RestoreError, create_backup, restore_backup


@pytest.fixture(scope="module")
def c():
    with TestClient(app) as client:
        yield client


def ok(r):
    assert r.status_code == 200, r.text
    return r.json()


def login(c, u, p):
    return {"Authorization": "Bearer " + ok(c.post("/api/auth/login", data={"username": u, "password": p}))["access_token"]}


def test_backup_and_restore_round_trip(c, tmp_path):
    A = login(c, "admin", "admin123")
    t = ok(c.post("/api/tenders", headers=A, json={"name": "نسخ احتياطي", "project_type": "building"}))
    with open(SAMPLES / "particular_conditions_ar.docx", "rb") as f:
        doc = ok(c.post(f"/api/tenders/{t['id']}/documents", headers=A, files={"file": ("شروط.docx", f)}))
    path = create_backup(engine, tmp_path / "bk", reason="test")
    z = zipfile.ZipFile(path)
    assert "manifest.json" in z.namelist() and any(n.startswith("uploads/") for n in z.namelist())

    new_db = create_engine(f"sqlite:///{tmp_path / 'restored.db'}")
    up = tmp_path / "uploads2"
    out = restore_backup(path.read_bytes(), new_db, upload_dir=up)
    assert out["tables"]["tenders"] >= 1 and out["files"] >= 1
    with new_db.connect() as conn:
        n_src = engine.connect().execute(select(func.count()).select_from(Tender.__table__)).scalar()
        assert conn.execute(select(func.count()).select_from(Tender.__table__)).scalar() == n_src
        sp = conn.execute(select(Document.__table__.c.storage_path).where(Document.__table__.c.id == doc["id"])).scalar()
        assert sp.startswith(str(up)) and Path(sp).read_bytes()[:2] == b"PK"      # file restored, path rewritten
        assert conn.execute(select(func.count()).select_from(User.__table__)).scalar() >= 1
    with pytest.raises(RestoreError):                                          # never over an existing database
        restore_backup(path.read_bytes(), new_db, upload_dir=up)


def test_readiness_checklist_and_confirmations(c):
    A = login(c, "admin", "admin123")
    r = ok(c.get("/api/admin/readiness", headers=A))
    chk = {x["key"]: x for x in r["checks"]}
    assert not r["ready"]
    assert not chk["database"]["ok"]                    # tests run on SQLite
    assert not chk["passwords"]["ok"] and "admin" in chk["passwords"]["detail"]
    ok(c.post("/api/admin/backups", headers=A))
    names = ok(c.get("/api/admin/backups", headers=A))["backups"]
    assert names and ok(c.get("/api/admin/readiness", headers=A))["checks"][2]["ok"]
    dl = c.get(f"/api/admin/backups/{names[0]['name']}", headers=A)
    assert dl.status_code == 200 and zipfile.ZipFile(io.BytesIO(dl.content)).read("manifest.json")
    assert c.get("/api/admin/backups/..%2F..%2Fetc%2Fpasswd", headers=A).status_code == 404
    assert c.put("/api/admin/readiness/repo_private", headers=A, json={}).status_code == 422      # evidence note required
    r = ok(c.put("/api/admin/readiness/repo_private", headers=A, json={"note": "Private under company org"}))
    assert next(x for x in r["checks"] if x["key"] == "repo_private")["ok"]
    ok(c.post("/api/users", headers=A, json={"username": "est_ops", "password": "pass1234", "roles": ["estimator"]}))
    E = login(c, "est_ops", "pass1234")
    assert c.put("/api/admin/readiness/ai_data_terms", headers=E, json={"note": "x"}).status_code == 403
    assert c.post("/api/admin/backups", headers=E).status_code == 403
    # changing the default admin password clears that check
    ok(c.post("/api/auth/password", headers=A, json={"old": "admin123", "new": "Str0ng-pass"}))
    r = ok(c.get("/api/admin/readiness", headers=login(c, "admin", "Str0ng-pass")))
    assert next(x for x in r["checks"] if x["key"] == "passwords")["ok"]
    ok(c.post("/api/auth/password", headers=login(c, "admin", "Str0ng-pass"), json={"old": "Str0ng-pass", "new": "admin123"}))


def test_norms_preliminary_edit_approve_and_reimport(c):
    A = login(c, "admin", "admin123")
    with open(SAMPLES / "productivity_rates_sample.xlsx", "rb") as f:
        ok(c.post("/api/productivity/import", headers=A, files={"file": ("p.xlsx", f)}, data={"library": "Ops lib", "region": "خارج مصر"}))
    items = ok(c.get("/api/productivity?library=Ops lib", headers=A))["items"]
    assert all(x["status"] == "preliminary" for x in items)
    plaster = next(x for x in items if x["activity"] == "Internal Plaster")
    e = ok(c.patch(f"/api/productivity/{plaster['id']}", headers=A, json={"output_per_day": 20, "crew": [{"trade": "mason", "count": 1}, {"trade": "helper", "count": 1}]}))
    assert e["edited"] and e["output_per_day"] == 20 and e["status"] == "preliminary"
    paint = next(x for x in items if x["activity"].startswith("Emulsion"))
    a = ok(c.patch(f"/api/productivity/{paint['id']}", headers=A, json={"status": "approved"}))
    assert a["status"] == "approved" and a["approved_by"]
    assert c.patch(f"/api/productivity/{paint['id']}", headers=A, json={"output_per_day": 0}).status_code == 422
    # re-import: team edits and approvals are kept, the rest is replaced
    with open(SAMPLES / "productivity_rates_sample.xlsx", "rb") as f:
        r = ok(c.post("/api/productivity/import", headers=A, files={"file": ("p.xlsx", f)}, data={"library": "Ops lib"}))
    assert r["kept_team_edits"] == 2
    items2 = ok(c.get("/api/productivity?library=Ops lib", headers=A))["items"]
    assert len(items2) == len(items)
    p2 = next(x for x in items2 if x["activity"] == "Internal Plaster")
    assert p2["output_per_day"] == 20 and p2["edited"]
    assert next(x for x in items2 if x["activity"].startswith("Emulsion"))["status"] == "approved"
    # usage rights need a note; the library shows region and who confirmed
    assert c.put("/api/productivity/libraries/Ops lib", headers=A, json={"confirm_usage_rights": True}).status_code == 422
    libs = ok(c.put("/api/productivity/libraries/Ops lib", headers=A, json={"confirm_usage_rights": True, "note": "Licensed copy"}))
    lib = next(x for x in libs if x["library"] == "Ops lib")
    assert lib["region"] == "خارج مصر" and lib["usage_rights_confirmed_by"] and lib["approved"] == 1


def test_backup_module_registers_tables_when_imported_alone():
    """Regression: the restore script imports only the backup module — every table must still be known."""
    import subprocess
    import sys
    code = "from app.services.backup import Base; import sys; sys.exit(0 if len(Base.metadata.sorted_tables) > 20 else 1)"
    assert subprocess.run([sys.executable, "-c", code], cwd=Path(__file__).resolve().parents[1]).returncode == 0
