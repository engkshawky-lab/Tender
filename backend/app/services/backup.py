"""Backups: one zip with every table (JSON) and every uploaded file, written to TP_BACKUP_DIR on a schedule
and on demand; and a restore into an empty database (PostgreSQL or SQLite).

Works the same on SQLite and PostgreSQL, so a backup taken on Railway can be restored on a company server
(and the other way round). Copy backups off the server regularly: a backup on the same disk or provider as the
live system does not protect against losing that provider."""
import base64
import io
import json
import logging
import os
import re
import threading
import time
import zipfile
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from sqlalchemy import Date, DateTime, Numeric, func, select, text
from sqlalchemy.engine import Engine

from .. import models  # noqa: F401 — registers every table on Base.metadata (scripts import this module directly)
from ..config import DATA_DIR, UPLOAD_DIR
from ..db import Base

log = logging.getLogger("backup")
BACKUP_DIR = Path(os.getenv("TP_BACKUP_DIR", DATA_DIR / "backups"))
KEEP = int(os.getenv("TP_BACKUP_KEEP", "14"))
NAME_RE = re.compile(r"^tender-backup-\d{8}-\d{6}\.zip$")
FORMAT = 1


def _plain(v):
    if isinstance(v, Decimal):
        return {"$dec": str(v)}
    if isinstance(v, datetime):
        return {"$dt": v.isoformat()}
    if isinstance(v, date):
        return {"$d": v.isoformat()}
    if isinstance(v, bytes):
        return {"$b64": base64.b64encode(v).decode()}
    return v


def _back(v):
    if isinstance(v, dict) and len(v) == 1:
        k, x = next(iter(v.items()))
        if k == "$dec":
            return Decimal(x)
        if k == "$dt":
            return datetime.fromisoformat(x)
        if k == "$d":
            return date.fromisoformat(x)
        if k == "$b64":
            return base64.b64decode(x)
    return v


def create_backup(engine: Engine, dest_dir: Path | None = None, reason: str = "manual") -> Path:
    dest = Path(dest_dir or BACKUP_DIR)
    dest.mkdir(parents=True, exist_ok=True)
    stamp = datetime.utcnow().strftime("%Y%m%d-%H%M%S")
    path = dest / f"tender-backup-{stamp}.zip"
    counts = {}
    tmp = path.with_suffix(".tmp")
    if not Base.metadata.sorted_tables:
        raise RuntimeError("No tables registered — refusing to write an empty backup")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z, engine.connect() as conn:
        for table in Base.metadata.sorted_tables:
            rows = [{k: _plain(v) for k, v in r._mapping.items()} for r in conn.execute(select(table))]
            counts[table.name] = len(rows)
            z.writestr(f"tables/{table.name}.json", json.dumps(rows, ensure_ascii=False))
        files = 0
        if UPLOAD_DIR.exists():
            for f in UPLOAD_DIR.rglob("*"):
                if f.is_file():
                    z.write(f, f"uploads/{f.relative_to(UPLOAD_DIR).as_posix()}")
                    files += 1
        z.writestr("manifest.json", json.dumps({
            "format": FORMAT, "created_at": datetime.utcnow().isoformat(), "reason": reason,
            "dialect": engine.dialect.name, "upload_dir": str(UPLOAD_DIR), "tables": counts, "files": files,
        }, ensure_ascii=False, indent=2))
    tmp.replace(path)
    prune(dest)
    log.warning("backup written: %s", path)
    return path


def prune(dest: Path, keep: int = KEEP):
    files = sorted(p for p in dest.glob("tender-backup-*.zip") if NAME_RE.match(p.name))
    for old in files[:-keep] if keep > 0 else []:
        old.unlink(missing_ok=True)


def list_backups(dest: Path | None = None) -> list[dict]:
    d = Path(dest or BACKUP_DIR)
    if not d.exists():
        return []
    out = []
    for p in sorted(d.glob("tender-backup-*.zip"), reverse=True):
        if NAME_RE.match(p.name):
            st = p.stat()
            out.append({"name": p.name, "size": st.st_size, "created_at": datetime.utcfromtimestamp(st.st_mtime).isoformat()})
    return out


def backup_path(name: str) -> Path | None:
    if not NAME_RE.match(name or ""):
        return None
    p = BACKUP_DIR / name
    return p if p.is_file() else None


class RestoreError(RuntimeError):
    pass


def restore_backup(data: bytes, engine: Engine, upload_dir: Path | None = None, allow_non_empty: bool = False) -> dict:
    """Restore a backup zip into an EMPTY database (tables are created if missing). Uploaded files are copied
    to upload_dir and stored file paths are rewritten to the new location."""
    up = Path(upload_dir or UPLOAD_DIR)
    z = zipfile.ZipFile(io.BytesIO(data))
    manifest = json.loads(z.read("manifest.json"))
    if manifest.get("format") != FORMAT:
        raise RestoreError(f"Unsupported backup format {manifest.get('format')}")
    old_up = manifest.get("upload_dir", "")
    Base.metadata.create_all(engine)
    from ..schema_sync import sync
    sync(engine)
    with engine.connect() as conn:
        busy = [t.name for t in Base.metadata.sorted_tables if conn.execute(select(func.count()).select_from(t)).scalar()]
    if busy and not allow_non_empty:
        raise RestoreError("Target database is not empty: " + ", ".join(busy[:6]))
    if not any(n.startswith("tables/") for n in z.namelist()):
        raise RestoreError("The backup contains no tables")
    restored = {}
    with engine.begin() as conn:
        for table in Base.metadata.sorted_tables:
            name = f"tables/{table.name}.json"
            if name not in z.namelist():
                continue
            rows = json.loads(z.read(name))
            cols = {c.name: c for c in table.columns}
            clean = []
            for r in rows:
                row = {}
                for k, v in r.items():
                    if k not in cols:
                        continue  # column dropped in a newer version
                    v = _back(v)
                    t = cols[k].type
                    if isinstance(v, str) and isinstance(t, DateTime):
                        v = datetime.fromisoformat(v)
                    elif isinstance(v, str) and isinstance(t, Date):
                        v = date.fromisoformat(v[:10])
                    elif isinstance(v, (int, float, str)) and isinstance(t, Numeric) and not isinstance(v, bool):
                        v = Decimal(str(v))
                    if k == "storage_path" and isinstance(v, str) and old_up and v.startswith(old_up):
                        v = str(up / Path(v[len(old_up):].lstrip("/\\")))
                    row[k] = v
                clean.append(row)
            if clean:
                conn.execute(table.insert(), clean)
            restored[table.name] = len(clean)
        if engine.dialect.name == "postgresql":
            for table in Base.metadata.sorted_tables:
                pk = list(table.primary_key.columns)
                if len(pk) == 1 and pk[0].name == "id" and restored.get(table.name):
                    conn.execute(text(f"SELECT setval(pg_get_serial_sequence('{table.name}', 'id'), "
                                      f"(SELECT MAX(id) FROM {table.name}))"))
    files = 0
    for n in z.namelist():
        if n.startswith("uploads/") and not n.endswith("/"):
            rel = Path(n[len("uploads/"):])
            if ".." in rel.parts or rel.is_absolute():
                continue
            target = up / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(z.read(n))
            files += 1
    return {"tables": restored, "files": files, "source_created_at": manifest.get("created_at")}


# ---------------------------------------------------------------- schedule
_started = False


def start_scheduler(engine: Engine):
    """Background backup every TP_BACKUP_HOURS (default 24; 0 disables). One backup shortly after start
    if none exists from the last interval."""
    global _started
    hours = float(os.getenv("TP_BACKUP_HOURS", "24"))
    if _started or hours <= 0:
        return
    _started = True

    def loop():
        time.sleep(60)
        while True:
            try:
                last = list_backups()
                age_h = (datetime.utcnow() - datetime.fromisoformat(last[0]["created_at"])).total_seconds() / 3600 if last else None
                if age_h is None or age_h >= hours:
                    create_backup(engine, reason="scheduled")
            except Exception:  # noqa: BLE001 — keep the scheduler alive
                log.exception("scheduled backup failed")
            time.sleep(min(3600, hours * 3600))

    threading.Thread(target=loop, name="backup-scheduler", daemon=True).start()
