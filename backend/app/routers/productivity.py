"""Crew productivity library (معدلات الإنتاجية والأطقم): import, browse, trade / equipment day rates,
and crew-based rate build-up for BOQ items."""
from datetime import date, datetime
from decimal import Decimal

from fastapi import APIRouter, Body, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from ..auth import get_current_user, require
from ..db import get_db
from ..models import BoqItem, BuildUpLine, Estimate, ProductivityRate, Resource, User
from ..services import productivity as P
from ..services.estimating import unit_key
from ..services.textnorm import TfIdfIndex, expand_bilingual, normalize
from .common import editable_estimate, get_or_404, row

router = APIRouter(prefix="/api")


def crew_resources(db: Session) -> dict[str, Resource]:
    return {r.code: r for r in db.scalars(select(Resource).where(Resource.code.like("CREW-%") | Resource.code.like("EQ-%"))).all()}


def ensure_resources(db: Session, records: list[dict]) -> int:
    have = crew_resources(db)
    created = 0
    for rec in records:
        for kind, items, k in (("labor", rec["crew"], "trade"), ("equipment", rec["equipment"], "equipment")):
            for it in items:
                code = P.resource_code(kind, it[k])
                if code in have:
                    continue
                r = Resource(code=code, name=P.label(it[k], kind, "ar"), kind=kind, unit="day", price=0, currency="EGP",
                             price_date=date.today(), source="يحدد سعر اليومية / set the day rate",
                             notes=P.label(it[k], kind, "en"))
                db.add(r)
                have[code] = r
                created += 1
    return created


def unit_cost(rec: ProductivityRate, res: dict[str, Resource]) -> tuple[float, float, list[str]]:
    lab = eq = Decimal(0)
    missing = []
    out = Decimal(str(rec.output_per_day))
    for kind, items, k in (("labor", rec.crew, "trade"), ("equipment", rec.equipment, "equipment")):
        for it in items or []:
            r = res.get(P.resource_code(kind, it[k]))
            price = Decimal(str(r.price)) if r else Decimal(0)
            if not price:
                missing.append(it[k])
            c = Decimal(str(it["count"])) / out * price
            if kind == "labor":
                lab += c
            else:
                eq += c
    return float(lab), float(eq), missing


def rec_out(rec: ProductivityRate, res: dict) -> dict:
    d = row(rec)
    lab, eq, missing = unit_cost(rec, res)
    d.update(labour_cost=lab, equipment_cost=eq, unit_cost=lab + eq, missing_rates=missing,
             crew_text=" + ".join(f"{c['count']:g} {P.label(c['trade'], 'labor')}" for c in rec.crew or []),
             crew_text_en=" + ".join(f"{c['count']:g} {P.label(c['trade'], 'labor', 'en')}" for c in rec.crew or []),
             equipment_text=" + ".join(f"{c['count']:g} {P.label(c['equipment'], 'equipment')}" for c in rec.equipment or []),
             equipment_text_en=" + ".join(f"{c['count']:g} {P.label(c['equipment'], 'equipment', 'en')}" for c in rec.equipment or []))
    return d


@router.post("/productivity/import")
async def import_rates(file: UploadFile = File(...), library: str = Form(""), replace: bool = Form(True), region: str = Form(""),
                       db: Session = Depends(get_db), _: User = Depends(require("library.manage"))):
    name = (file.filename or "").lower()
    if not name.endswith((".xls", ".xlsx", ".xlsm")):
        raise HTTPException(422, "Upload the productivity-rate workbook as .xls or .xlsx")
    lib = library.strip() or (file.filename or "Productivity").rsplit(".", 1)[0]
    try:
        parsed = P.parse_workbook(file.filename or "", await file.read(), lib)
    except P.LockedWorkbook as e:
        raise HTTPException(422, str(e))
    if not parsed["records"]:
        raise HTTPException(422, "; ".join(parsed["warnings"]) or "No productivity rows found")
    kept = 0
    if replace:
        # norms the pricing team edited or approved are kept; everything else is replaced by the new file
        keep = db.scalars(select(ProductivityRate).where(ProductivityRate.library == lib,
                                                         (ProductivityRate.edited.is_(True)) | (ProductivityRate.status == "approved"))).all()
        keep_keys = {(normalize(k.activity), normalize(k.sub_activity), normalize(k.unit)) for k in keep}
        kept = len(keep)
        db.execute(delete(ProductivityRate).where(ProductivityRate.library == lib, ProductivityRate.edited.is_(False),
                                                  ProductivityRate.status != "approved"))
    else:
        keep_keys = set()
    for rec in parsed["records"]:
        if (normalize(rec["activity"]), normalize(rec["sub_activity"]), normalize(rec["unit"])) in keep_keys:
            continue
        db.add(ProductivityRate(**rec, status="preliminary"))
    if region.strip():
        _set_library_meta(db, lib, {"region": region.strip()})
    created = ensure_resources(db, parsed["records"])
    db.commit()
    return {"library": lib, "records": len(parsed["records"]), "sheets": parsed["sheets"], "warnings": parsed["warnings"],
            "new_trade_resources": created, "kept_team_edits": kept}


def _set_library_meta(db: Session, lib: str, values: dict):
    from ..models import Setting
    s = db.get(Setting, "productivity_libraries") or Setting(key="productivity_libraries", value={})
    meta = dict(s.value or {})
    meta[lib] = {**meta.get(lib, {}), **values}
    s.value = meta
    db.add(s)


@router.put("/productivity/libraries/{lib}")
def library_meta(lib: str, data: dict = Body(...), db: Session = Depends(get_db), u: User = Depends(require("library.manage"))):
    """Record where the norms come from (region) and who confirmed the company may use the file."""
    vals = {}
    if "region" in data:
        vals["region"] = str(data["region"])[:120]
    if data.get("confirm_usage_rights"):
        if not (data.get("note") or "").strip():
            raise HTTPException(422, "Add a note: on what basis the file may be used")
        vals.update(usage_rights_confirmed_by=u.full_name or u.username, usage_rights_confirmed_at=datetime.utcnow().isoformat(),
                    usage_rights_note=data["note"].strip()[:500])
    if data.get("revoke_usage_rights"):
        vals.update(usage_rights_confirmed_by="", usage_rights_confirmed_at="", usage_rights_note="")
    _set_library_meta(db, lib, vals)
    db.commit()
    return libraries(db, u)


NORM_FIELDS = ("output_per_day", "crew", "equipment", "notes")


@router.patch("/productivity/{rid}")
def edit_norm(rid: int, data: dict = Body(...), db: Session = Depends(get_db), u: User = Depends(require("library.manage"))):
    """The pricing team adjusts a norm to local productivity (output, crew, equipment) or approves it.
    Every change is in the audit log; edited norms survive a re-import of the source file."""
    rec = get_or_404(db, ProductivityRate, rid)
    changed = False
    if "output_per_day" in data:
        v = float(data["output_per_day"] or 0)
        if v <= 0:
            raise HTTPException(422, "Output per day must be greater than zero")
        rec.output_per_day = v
        changed = True
    for key, field in (("crew", "trade"), ("equipment", "equipment")):
        if key in data:
            items = []
            for it in data[key] or []:
                c = float(it.get("count") or 0)
                if c < 0:
                    raise HTTPException(422, "Counts cannot be negative")
                if c > 0 and it.get(field):
                    items.append({field: str(it[field]), "count": c})
            setattr(rec, key, items)
            changed = True
    if "notes" in data:
        rec.notes = str(data["notes"] or "")[:1000]
    if changed:
        rec.edited = True
        if rec.status == "approved" and not data.get("status"):
            rec.status = "preliminary"   # a changed norm needs approving again
            rec.approved_by, rec.approved_at = "", None
    if data.get("status") in ("approved", "preliminary"):
        rec.status = data["status"]
        rec.approved_by = (u.full_name or u.username) if rec.status == "approved" else ""
        rec.approved_at = datetime.utcnow() if rec.status == "approved" else None
    if changed:
        ensure_resources(db, [{"crew": rec.crew, "equipment": rec.equipment}])
    db.commit()
    return rec_out(rec, crew_resources(db))


@router.get("/productivity/libraries")
def libraries(db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    from ..services.estimating import get_setting
    meta = get_setting(db, "productivity_libraries") or {}
    rows = db.execute(select(ProductivityRate.library, func.count(ProductivityRate.id), func.max(ProductivityRate.created_at))
                      .group_by(ProductivityRate.library)).all()
    approved = dict(db.execute(select(ProductivityRate.library, func.count(ProductivityRate.id))
                               .where(ProductivityRate.status == "approved").group_by(ProductivityRate.library)).all())
    return [{"library": l, "records": n, "approved": approved.get(l, 0), "imported_at": d.isoformat() if d else None,
             **(meta.get(l) or {})} for l, n, d in rows]


@router.get("/productivity")
def search(q: str = "", unit: str = "", section: str = "", library: str = "", limit: int = 200,
           db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    stmt = select(ProductivityRate).order_by(ProductivityRate.library, ProductivityRate.seq)
    if library:
        stmt = stmt.where(ProductivityRate.library == library)
    if section:
        stmt = stmt.where(ProductivityRate.section == section)
    recs = db.scalars(stmt).all()
    if unit:
        recs = [r for r in recs if unit_key(r.unit) == unit_key(unit)]
    if q:
        idx = TfIdfIndex([(i, f"{r.activity} {r.sub_activity}") for i, r in enumerate(recs)])
        recs = [recs[i] for _, i in idx.search(expand_bilingual(q), k=limit, min_score=0.05)]
    res = crew_resources(db)
    return {"total": len(recs), "sections": sorted({r.section for r in recs if r.section}),
            "items": [rec_out(r, res) for r in recs[:min(limit, 1000)]]}


@router.get("/productivity/crew-rates")
def crew_rates(db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    """Day rates of every trade and equipment used by the productivity library (Resource codes CREW-* / EQ-*)."""
    used: dict[str, int] = {}
    for rec in db.scalars(select(ProductivityRate)).all():
        for kind, items, k in (("labor", rec.crew, "trade"), ("equipment", rec.equipment, "equipment")):
            for it in items or []:
                code = P.resource_code(kind, it[k])
                used[code] = used.get(code, 0) + 1
    out = []
    for r in crew_resources(db).values():
        key = r.code.split("-", 1)[1].lower()
        out.append({**row(r), "label_ar": P.label(key, r.kind, "ar"), "label_en": P.label(key, r.kind, "en"),
                    "used_in": used.get(r.code, 0)})
    return sorted(out, key=lambda x: (x["kind"] != "labor", -x["used_in"]))


@router.get("/estimates/{eid}/items/{iid}/productivity")
def item_candidates(eid: int, iid: int, q: str = "", db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    """Closest crew norms for a BOQ item, grouped by activity, with default quantity factors per sub-activity."""
    it = get_or_404(db, BoqItem, iid)
    recs = db.scalars(select(ProductivityRate)).all()
    if not recs:
        return {"groups": [], "empty_library": True}
    idx = TfIdfIndex([(i, f"{r.activity} {r.activity} {r.sub_activity}") for i, r in enumerate(recs)])
    hits = idx.search(expand_bilingual(q or it.description), k=60, min_score=0.05)
    by_group: dict[str, list] = {}
    score: dict[str, float] = {}
    for s, i in hits:
        g = recs[i].group_key
        score[g] = max(score.get(g, 0), s + (0.05 if unit_key(recs[i].unit) == unit_key(it.unit) else 0))
    res = crew_resources(db)
    groups = []
    for g in sorted(score, key=lambda k: -score[k])[:6]:
        members = sorted([r for r in recs if r.group_key == g], key=lambda r: r.seq)
        factors = P.default_factors(members, it.unit, unit_key)
        prev = P.build_lines([(m, factors[m.id]) for m in members], res)
        groups.append({"group_key": g, "library": members[0].library, "code": members[0].code, "activity": members[0].activity,
                       "section": members[0].section, "score": round(score[g], 3),
                       "records": [{**rec_out(m, res), "default_factor": factors[m.id]} for m in members],
                       "preview_unit_cost": prev["unit_cost"], "missing_rates": prev["missing_rates"]})
    return {"groups": groups, "item": {"id": it.id, "unit": it.unit, "description": it.description}}


@router.post("/estimates/{eid}/items/{iid}/from-productivity")
def add_crew(eid: int, iid: int, data: dict = Body(...), db: Session = Depends(get_db), _: User = Depends(require("pricing.edit"))):
    """data: {factors: {record_id: qty of that sub-activity per BOQ unit}, dry_run: bool}.
    Adds one labour / equipment line per trade with coefficient = Σ count × factor ÷ daily output (days per BOQ unit)."""
    est = get_or_404(db, Estimate, eid)
    if not data.get("dry_run"):
        editable_estimate(est)
    it = get_or_404(db, BoqItem, iid)
    pairs = []
    for rid, f in (data.get("factors") or {}).items():
        rec = get_or_404(db, ProductivityRate, int(rid))
        try:
            fv = float(f or 0)
        except (TypeError, ValueError):
            raise HTTPException(422, f"Invalid factor for record {rid}")
        if fv < 0:
            raise HTTPException(422, "Factors cannot be negative")
        pairs.append((rec, fv))
    if not any(f for _, f in pairs):
        raise HTTPException(422, "Choose at least one sub-activity with a quantity factor")
    part = "apply" if it.scope in ("apply", "supply_apply") else "supply"
    out = P.build_lines(pairs, crew_resources(db), part="apply" if part == "apply" else "supply_apply")
    if data.get("dry_run"):
        return out
    for ln in out["lines"]:
        db.add(BuildUpLine(estimate_id=eid, boq_item_id=iid, kind=ln["kind"], part=ln["part"], description=ln["description"][:300],
                           resource_id=ln["resource_id"], unit="day", coefficient=ln["coefficient"], unit_price=ln["unit_price"],
                           currency=ln["currency"], waste_pct=0, source="library", source_ref=ln["source_ref"][:300],
                           price_date=date.fromisoformat(ln["price_date"]) if ln["price_date"] else date.today(), approved=True))
    db.commit()
    return {**out, "added": len(out["lines"])}
