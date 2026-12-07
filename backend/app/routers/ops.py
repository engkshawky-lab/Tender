"""Operations: go-live readiness checklist (what must be true before real tender data is entered),
manual confirmations, and backups (list / create / download)."""
import os
from datetime import datetime

from fastapi import APIRouter, Body, Depends, HTTPException
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..auth import get_current_user, require, verify_password
from ..config import DATA_DIR
from ..db import engine, get_db
from ..models import Setting, User
from ..services import ai, backup
from ..services.estimating import get_setting

router = APIRouter(prefix="/api/admin")

MANUAL = {
    "repo_private": ("مستودع الكود خاص ومملوك لحساب الشركة على GitHub", "Code repository is private and owned by the company GitHub account"),
    "ai_data_terms": ("تأكيد كتابي من مزود الذكاء الاصطناعي بعدم التدريب على بيانات الشركة", "Written confirmation from the AI provider that company data is not used for training"),
    "offsite_backup": ("نسخة احتياطية تُحفظ خارج الخادم بشكل دوري (مسؤول محدد)", "Backups are copied off the server regularly (named owner)"),
}


def readiness(db: Session) -> dict:
    checks = []

    def add(key, ok, ar, en, detail="", required=True):
        checks.append({"key": key, "ok": bool(ok), "label_ar": ar, "label_en": en, "detail": detail, "required": required})

    dialect = engine.dialect.name
    add("database", dialect == "postgresql", "قاعدة بيانات PostgreSQL دائمة", "Persistent PostgreSQL database",
        dialect if dialect != "sqlite" else "SQLite (ملف محلي — يُفقد عند التحديث إن لم يكن على مساحة دائمة)")
    persistent = os.path.ismount(DATA_DIR) or os.getenv("TP_STORAGE_PERSISTENT") == "1"
    add("storage", persistent, "مساحة تخزين دائمة للملفات المرفوعة", "Persistent storage for uploaded files", str(DATA_DIR))
    last = backup.list_backups()
    age_h = (datetime.utcnow() - datetime.fromisoformat(last[0]["created_at"])).total_seconds() / 3600 if last else None
    add("backup", age_h is not None and age_h <= 26, "نسخة احتياطية خلال آخر 24 ساعة", "A backup within the last 24 hours",
        (f"{last[0]['name']} · {age_h:.1f} h" if last else "لا توجد نسخ / none"))
    candidates = {"admin123", os.getenv("TP_ADMIN_PASSWORD", "admin123")}
    admins = [u for u in db.scalars(select(User).where(User.is_active.is_(True))).all() if "admin" in (u.roles or [])]
    default_pw = [u.username for u in admins if any(verify_password(pw, u.password_hash) for pw in candidates)]
    add("passwords", not default_pw, "لا يوجد مستخدم بكلمة المرور الافتراضية", "No user still has the default password", ", ".join(default_pw))
    add("secret", bool(os.getenv("TP_SECRET_KEY")) or persistent, "مفتاح تسجيل الدخول ثابت", "Stable login signing key",
        "TP_SECRET_KEY" if os.getenv("TP_SECRET_KEY") else "ملف على مساحة التخزين")
    add("ai", ai.ai_available(), "الذكاء الاصطناعي مفعّل (ANTHROPIC_API_KEY)", "AI enabled (ANTHROPIC_API_KEY)", ai.engine_name(), required=False)
    conf = get_setting(db, "go_live") or {}
    for key, (ar, en) in MANUAL.items():
        c = conf.get(key) or {}
        add(key, bool(c.get("by")), ar, en, f"{c.get('by', '')} · {c.get('at', '')[:10]} {c.get('note', '')}".strip(" ·") if c else "",
            required=key != "offsite_backup")
    req = [c for c in checks if c["required"]]
    return {"ready": all(c["ok"] for c in req), "passed": sum(c["ok"] for c in req), "required": len(req), "checks": checks}


@router.get("/readiness")
def get_readiness(db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    return readiness(db)


@router.put("/readiness/{key}")
def confirm(key: str, data: dict = Body(default={}), db: Session = Depends(get_db), u: User = Depends(require("settings.manage"))):
    if key not in MANUAL:
        raise HTTPException(404, "Unknown confirmation")
    s = db.get(Setting, "go_live") or Setting(key="go_live", value={})
    val = dict(s.value or {})
    if data.get("revoke"):
        val.pop(key, None)
    else:
        if not (data.get("note") or "").strip():
            raise HTTPException(422, "Add a note: what was confirmed and where the evidence is")
        val[key] = {"by": u.full_name or u.username, "at": datetime.utcnow().isoformat(), "note": data["note"].strip()[:500]}
    s.value = val
    db.add(s)
    db.commit()
    return readiness(db)


@router.get("/backups")
def backups(_: User = Depends(require("settings.manage"))):
    return {"dir": str(backup.BACKUP_DIR), "keep": backup.KEEP, "backups": backup.list_backups()}


@router.post("/backups")
def make_backup(_: User = Depends(require("settings.manage"))):
    p = backup.create_backup(engine, reason="manual")
    return {"name": p.name, "size": p.stat().st_size}


@router.get("/backups/{name}")
def download_backup(name: str, _: User = Depends(require("settings.manage"))):
    p = backup.backup_path(name)
    if not p:
        raise HTTPException(404, "Backup not found")
    return FileResponse(p, filename=p.name, media_type="application/zip")
