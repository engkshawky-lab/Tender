"""Crew productivity library: import productivity-rate workbooks (.xls / .xlsx) and turn a crew norm into
rate build-up lines — man-days and equipment-days per BOQ unit = crew count × quantity factor ÷ daily output.

Expected layout (AMSC / Turner style, Arabic or English headers also recognised): one header row (optionally
two stacked rows) with Activity ID, Description, Sub-activity, Unit, Qty, Prod. Rate (unit/day), Tot. Man,
Crew Desc. ("2 Carpenter 1 Helper .056 Operator"), Tot. Eqmt, Eqmt Desc. ("0.5 Shovel 4 D. Truck").
Section rows (description only) set the section; rows without an ID but with a unit and rate are
sub-activities of the activity above; subtotal rows are skipped. Same activity on several sheets = one norm."""
import io
import re
from decimal import Decimal

from .textnorm import normalize, to_number

TRADES = {
    "carpenter": ("نجار مسلح", "Carpenter", ["carpenter", "نجار"]),
    "mason": ("بنّاء", "Mason", ["mason", "بناء"]),
    "steel_fixer": ("حداد مسلح", "Steel fixer", ["steel fixer", "steelfixer", "حداد"]),
    "helper": ("عامل مساعد", "Helper", ["helper", "labourer", "laborer", "عامل"]),
    "operator": ("مشغل معدات", "Equipment operator", ["operator", "مشغل"]),
    "driver": ("سائق", "Driver", ["driver", "سائق"]),
    "technician": ("فني", "Technician", ["technician", "technican", "فني"]),
    "painter": ("نقاش", "Painter", ["painter", "نقاش"]),
    "aluminium_tech": ("فني ألوميتال", "Aluminium technician", ["alum. tech", "alum tech", "aluminium tech", "aluminum tech"]),
    "waterproofer": ("فني عزل", "Waterproofer", ["waterproofer", "عزال"]),
    "plumber": ("سباك", "Plumber", ["plumber", "سباك"]),
    "electrician": ("كهربائي", "Electrician", ["electrician", "كهربائي"]),
}
EQUIPMENT = {
    "dozer": ("بلدوزر", "Dozer", ["dozer"]),
    "shovel": ("لودر / شوفل", "Shovel loader", ["shovel", "loader", "لودر"]),
    "dump_truck": ("سيارة قلاب", "Dump truck", ["d. truck", "dump truck", "dump t.", "قلاب"]),
    "b_roller": ("هراس كبير", "Big roller", ["b. roller", "big roller"]),
    "s_roller": ("هراس صغير", "Small roller", ["s. roller", "small roller"]),
    "bobcat": ("بوبكات", "Bobcat", ["bob cat", "b. cat", "bobcat"]),
    "mobile_crane": ("ونش متحرك", "Mobile crane", ["m. crane", "mobile crane"]),
    "tower_crane": ("ونش برجي", "Tower crane", ["t. crane", "tower crane"]),
    "vibrator": ("هزاز خرسانة", "Concrete vibrator", ["vibrator", "هزاز"]),
    "excavator": ("حفار", "Excavator", ["excavator", "حفار"]),
}
TOKEN = re.compile(r"(\d*\.?\d+)\s*([^\d\s][^\d]*?)\s*(?=\d|\.\d|$)")


def _lookup(name: str, table: dict) -> str:
    n = normalize(name).rstrip(".").strip()
    for key, (_ar, _en, aliases) in table.items():
        for a in aliases:
            an = normalize(a).rstrip(".")
            if n == an or n.rstrip("s") == an:
                return key
    for key, (_ar, _en, aliases) in table.items():
        if any(normalize(a).rstrip(".") in n for a in aliases if len(a) > 4):
            return key
    return re.sub(r"[^a-z0-9]+", "_", n).strip("_") or "other"


def parse_mix(text, table: dict) -> list[tuple[str, float, str]]:
    """'0.75 Operator  6 Driver 1.5 Helper' → [(operator, 0.75, 'Operator'), ...]"""
    out = []
    for num, name in TOKEN.findall(str(text or "")):
        name = name.strip()
        if not name:
            continue
        out.append((_lookup(name, table), float(num), name))
    return out


def label(key: str, kind: str, lang: str = "ar") -> str:
    t = (TRADES if kind == "labor" else EQUIPMENT).get(key)
    if not t:
        return key.replace("_", " ").title()
    return t[0] if lang == "ar" else t[1]


# ---------------------------------------------------------------- reading workbooks
def _sheets(filename: str, data: bytes) -> list[tuple[str, list[list]]]:
    if filename.lower().endswith(".xls"):
        import xlrd
        try:
            book = xlrd.open_workbook(file_contents=data)
        except xlrd.biffh.XLRDError as e:
            if "encrypted" not in str(e).lower():
                raise
            book = xlrd.open_workbook(file_contents=_decrypt_default(data))
        return [(sh.name, [sh.row_values(r) for r in range(sh.nrows)]) for sh in book.sheets()]
    from openpyxl import load_workbook
    wb = load_workbook(io.BytesIO(data), data_only=True, read_only=True)
    return [(ws.title, [list(r) for r in ws.iter_rows(values_only=True)]) for ws in wb.worksheets]


class LockedWorkbook(ValueError):
    pass


def _decrypt_default(data: bytes) -> bytes:
    """Workbooks 'protected' with Excel's built-in default key (write-protected / structure-locked files)
    are stored encrypted with the well-known password 'VelvetSweatshop'. Real passwords are not guessed."""
    import msoffcrypto
    try:
        f = msoffcrypto.OfficeFile(io.BytesIO(data))
        f.load_key(password="VelvetSweatshop")
        out = io.BytesIO()
        f.decrypt(out)
        return out.getvalue()
    except Exception as e:  # noqa: BLE001
        raise LockedWorkbook("The workbook is password-protected — save an unprotected copy and import that") from e


HEAD = {
    "code": [r"\bid\b", r"code", r"كود", r"رقم"],
    "desc": [r"description", r"الوصف", r"البيان", r"النشاط"],
    "sub": [r"\bsub\b", r"sub.?activity", r"فرعي"],
    "unit": [r"^unit", r"الوحد"],
    "qty": [r"^qty", r"quantity", r"الكمي"],
    "rate": [r"prod", r"unit/day", r"الانتاجي", r"معدل"],
    "man": [r"tot\.? ?man\b(?!.*day)", r"اجمالي العمال"],
    "crew": [r"crew", r"الطاقم", r"العماله"],
    "eq_total": [r"tot\.? ?eqmt(?!.*day)", r"اجمالي المعدات"],
    "eq": [r"eqmt desc", r"equipment desc", r"وصف المعدات", r"المعدات"],
}


def _cell(v) -> str:
    return "" if v is None else str(v).strip()


def _detect(rows: list[list]):
    for r in range(min(len(rows), 30)):
        width = max(len(rows[r]), len(rows[r + 1]) if r + 1 < len(rows) else 0)
        combo = []
        for c in range(width):
            a = _cell(rows[r][c]) if c < len(rows[r]) else ""
            b = _cell(rows[r + 1][c]) if r + 1 < len(rows) and c < len(rows[r + 1]) else ""
            combo.append(normalize(f"{a} {b}"))
        cols: dict[str, int] = {}
        for c, txt in enumerate(combo):
            if not txt:
                continue
            for field in ("crew", "eq", "eq_total", "rate", "man", "qty", "unit", "sub", "desc", "code"):
                if field in cols:
                    continue
                if any(re.search(p, txt) for p in HEAD[field]):
                    if field == "code" and ("description" in txt or "sub" in txt):
                        continue
                    if field == "desc" and re.search(r"\bsub\b", txt):
                        continue
                    cols[field] = c
                    break
        if {"desc", "unit", "rate", "crew"} <= set(cols):
            second = r + 1 < len(rows) and not any(isinstance(v, (int, float)) for v in rows[r + 1][:10])
            return (r + 2 if second else r + 1), cols
    return None, {}


def parse_workbook(filename: str, data: bytes, library: str) -> dict:
    records, warnings, seen = [], [], set()
    sheets_used = []
    for sheet, rows in _sheets(filename, data):
        start, cols = _detect(rows)
        if start is None:
            continue
        sheets_used.append(sheet)
        get = lambda row, f: row[cols[f]] if f in cols and cols[f] < len(row) else None  # noqa: E731
        section, group = "", None
        for i in range(start, len(rows)):
            row = rows[i]
            code, desc, sub, unit = _cell(get(row, "code")), _cell(get(row, "desc")), _cell(get(row, "sub")), _cell(get(row, "unit"))
            rate = to_number(get(row, "rate"))
            if not unit and not rate:
                if desc and not code and not any(isinstance(v, (int, float)) and v for v in row):
                    section = desc
                continue
            if code or (desc and not group):
                group = {"code": code, "activity": desc or code, "section": section}
            elif desc and group and desc != group["activity"]:
                group = {"code": code, "activity": desc, "section": section}
            if not group or not unit or not rate or rate <= 0:
                continue
            crew = parse_mix(get(row, "crew"), TRADES)
            equip = parse_mix(get(row, "eq"), EQUIPMENT)
            w = []
            man = to_number(get(row, "man"))
            if man and crew and abs(sum(c for _, c, _ in crew) - man) > 0.01:
                if len(crew) == 1:
                    w.append(f"Crew text says {crew[0][1]:g} {crew[0][2]} but Tot. Man = {man:g}; used {man:g}")
                    crew = [(crew[0][0], man, crew[0][2])]
                else:
                    w.append(f"Crew text total {sum(c for _, c, _ in crew):g} ≠ Tot. Man {man:g}; crew text kept")
            eqt = to_number(get(row, "eq_total"))
            if eqt and equip and abs(sum(c for _, c, _ in equip) - eqt) > 0.01:
                w.append(f"Equipment text total {sum(c for _, c, _ in equip):g} ≠ Tot. Eqmt {eqt:g}")
            if not crew and not equip:
                w.append("No crew or equipment found")
            key = (normalize(group["activity"]), normalize(sub), normalize(unit), round(rate, 6),
                   tuple(sorted((k, round(c, 4)) for k, c, _ in crew)))
            if key in seen:
                continue
            seen.add(key)
            gk = f"{library}|{group['code'] or group['activity']}"
            records.append({
                "library": library, "code": group["code"], "group_key": gk, "seq": len(records),
                "section": group["section"], "activity": group["activity"], "sub_activity": sub, "unit": unit,
                "output_per_day": round(rate, 6), "source_qty": to_number(get(row, "qty")),
                "crew": [{"trade": k, "count": c} for k, c, _ in crew],
                "equipment": [{"equipment": k, "count": c} for k, c, _ in equip], "warnings": w,
            })
            if w:
                warnings.append(f"{sheet}!{i + 1} {group['code']} {sub}: " + "; ".join(w))
    if not sheets_used:
        warnings.append("No productivity table found (need Description, Unit, Prod. Rate and Crew columns)")
    return {"records": records, "sheets": sheets_used, "warnings": warnings}


# ---------------------------------------------------------------- crew → build-up lines
def resource_code(kind: str, key: str) -> str:
    return f"{'CREW' if kind == 'labor' else 'EQ'}-{key.upper()}"


def default_factors(group: list, boq_unit: str, unit_key) -> dict[int, float]:
    """Quantity of each sub-activity per BOQ unit: from the source project's quantities
    (e.g. 976 m² formwork / 244 m³ concrete = 4 m²/m³); 1 for the sub-activity in the BOQ unit."""
    main = next((r for r in group if unit_key(r.unit) == unit_key(boq_unit)), group[0])
    out = {}
    for r in group:
        if r.id == main.id:
            out[r.id] = 1.0
        elif r.source_qty and main.source_qty:
            out[r.id] = float(r.source_qty) / float(main.source_qty)
        else:
            out[r.id] = 1.0 if unit_key(r.unit) == unit_key(main.unit) else 0.0
    return out


def build_lines(records_with_factor: list, resources: dict, part: str = "apply") -> dict:
    """records_with_factor: [(ProductivityRate, factor)]. resources: {code: Resource}.
    Returns merged lines (one per trade / equipment) plus the per-sub-activity breakdown."""
    merged: dict[str, dict] = {}
    breakdown = []
    for rec, factor in records_with_factor:
        if not factor:
            continue
        out = Decimal(str(rec.output_per_day))
        f = Decimal(str(factor))
        sub_cost = Decimal(0)
        for kind, items, keyname in (("labor", rec.crew, "trade"), ("equipment", rec.equipment, "equipment")):
            for it in items or []:
                code = resource_code(kind, it[keyname])
                res = resources.get(code)
                coef = Decimal(str(it["count"])) * f / out           # crew-days (or equipment-days) per BOQ unit
                price = Decimal(str(res.price)) if res else Decimal(0)
                sub_cost += coef * price
                m = merged.setdefault(code, {"kind": kind, "part": part, "resource_id": res.id if res else None,
                                             "description": res.name if res else label(it[keyname], kind),
                                             "unit": "day", "coefficient": Decimal(0), "unit_price": price,
                                             "currency": res.currency if res else "EGP", "waste_pct": 0,
                                             "source": "library", "refs": [],
                                             "price_date": res.price_date.isoformat() if res and res.price_date else None})
                m["coefficient"] += coef
                ref = f"{rec.code or rec.activity[:30]} {rec.sub_activity}".strip()
                if ref not in m["refs"]:
                    m["refs"].append(ref)
        breakdown.append({"id": rec.id, "activity": rec.activity, "sub_activity": rec.sub_activity, "unit": rec.unit,
                          "output_per_day": float(rec.output_per_day), "factor": float(factor), "unit_cost": float(sub_cost)})
    lines = []
    for m in merged.values():
        refs = m.pop("refs")
        m["source_ref"] = f"{lib_of(records_with_factor)}: " + ", ".join(refs)
        m["coefficient"] = float(round(m["coefficient"], 10))
        m["unit_price"] = float(m["unit_price"])
        lines.append(m)
    total = sum(Decimal(str(l["coefficient"])) * Decimal(str(l["unit_price"])) for l in lines)
    return {"lines": lines, "breakdown": breakdown, "unit_cost": float(total),
            "missing_rates": sorted({l["description"] for l in lines if not l["unit_price"]})}


def lib_of(pairs) -> str:
    return pairs[0][0].library if pairs else ""
