import { useState } from "react";
import { api } from "../api";
import { useI18n } from "../i18n";
import { Badge, Card, Empty, Field, FileButton, Modal, NumIn, Select, Stat, Tabs, useAction, useCan, useFmt, useLoad } from "../ui";

function DayRates() {
  const { L, lang } = useI18n();
  const fmt = useFmt();
  const can = useCan();
  const { run } = useAction();
  const [rows, reload] = useLoad<any[]>("/productivity/crew-rates");
  const dis = !can("library.manage");
  const missing = (rows || []).filter((r) => !r.price && r.used_in).length;
  const save = (r: any, price: number | null) => run(async () => { await api.patch(`/resources/${r.id}`, { price: price ?? 0, price_date: new Date().toISOString().slice(0, 10) }); reload(); });
  const table = (kind: string, title: string) => (
    <Card title={title}>
      <table>
        <thead><tr><th>{L("البند", "Item")}</th><th className="n">{L("سعر اليوم", "Day rate")}</th><th>{L("العملة", "Cur")}</th><th>{L("تاريخ السعر", "Price date")}</th><th className="n">{L("مستخدم في", "Used in")}</th></tr></thead>
        <tbody>{(rows || []).filter((r) => r.kind === kind).map((r) => (
          <tr key={r.id} style={{ background: !r.price && r.used_in ? "var(--warn-soft)" : "" }}>
            <td>{lang === "ar" ? r.label_ar : r.label_en} <span className="muted small">{r.code}</span></td>
            <td className="n"><NumIn value={r.price || null} placeholder={L("حدد السعر", "set rate")} disabled={dis} onCommit={(v) => save(r, v)} /></td>
            <td>{r.currency}</td><td className="small">{r.price ? fmt.d(r.price_date) : "—"}</td>
            <td className="n">{r.used_in} {L("معدل", "norms")}</td>
          </tr>))}</tbody>
      </table>
    </Card>
  );
  return (
    <div className="stack">
      {missing > 0 && <div className="alert">{L(`${missing} بند بدون سعر يومية — حدد الأسعار لتظهر تكلفة الطاقم في التحليل`, `${missing} trades / equipment have no day rate — set them so crew costs appear in the build-up`)}</div>}
      <div className="grid2">
        {table("labor", L("يوميات العمالة (لكل فرد في اليوم)", "Labour day rates (per person per day)"))}
        {table("equipment", L("يوميات المعدات (شاملة السائق إن لم يُحسب منفصلًا)", "Equipment day rates"))}
      </div>
    </div>
  );
}

function NormEditor({ rec, onClose, onSaved }: { rec: any; onClose: () => void; onSaved: () => void }) {
  const { L } = useI18n();
  const { run, busy } = useAction();
  const [out, setOut] = useState<number>(rec.output_per_day);
  const [crew, setCrew] = useState<any[]>(rec.crew.map((c: any) => ({ ...c })));
  const [eq, setEq] = useState<any[]>(rec.equipment.map((c: any) => ({ ...c })));
  const [notes, setNotes] = useState(rec.notes || "");
  const save = (status?: string) => run(async () => {
    await api.patch(`/productivity/${rec.id}`, { output_per_day: out, crew, equipment: eq, notes, ...(status ? { status } : {}) });
    onSaved(); onClose();
  }, L("تم حفظ المعدل", "Norm saved"));
  const rows = (items: any[], set: (x: any[]) => void, key: string) => items.map((c, i) => (
    <tr key={i}><td>{c[key]}</td><td><input className="num sm" type="number" step="any" value={c.count}
      onChange={(e) => set(items.map((x, j) => j === i ? { ...x, count: Number(e.target.value) } : x))} /></td></tr>));
  return (
    <Modal title={`${rec.activity}${rec.sub_activity ? ` — ${rec.sub_activity}` : ""}`} onClose={onClose}>
      <div className="stack">
        <p className="muted small">{L("عدّل الإنتاج اليومي والطاقم حسب إنتاجية الأطقم المحلية. أي تعديل يُسجل في سجل التعديلات ويُحتفظ به عند إعادة استيراد الملف، ويحتاج اعتمادًا جديدًا.", "Adjust output and crew to local productivity. Every change is in the audit log, survives a re-import of the file, and needs approving again.")}</p>
        <Field label={`${L("الإنتاج اليومي", "Output per day")} (${rec.unit})`}><input type="number" step="any" value={out} onChange={(e) => setOut(Number(e.target.value))} /></Field>
        <table><thead><tr><th>{L("المهنة", "Trade")}</th><th>{L("العدد", "Count")}</th></tr></thead><tbody>{rows(crew, setCrew, "trade")}</tbody></table>
        {eq.length > 0 && <table><thead><tr><th>{L("المعدة", "Equipment")}</th><th>{L("العدد", "Count")}</th></tr></thead><tbody>{rows(eq, setEq, "equipment")}</tbody></table>}
        <Field label={L("ملاحظات (مصدر التعديل)", "Notes (basis for the change)")}><textarea value={notes} onChange={(e) => setNotes(e.target.value)} /></Field>
        <div className="row gap">
          <button className="primary" disabled={busy || out <= 0} onClick={() => save()}>{L("حفظ كقيمة مبدئية", "Save as preliminary")}</button>
          <button className="ok" disabled={busy || out <= 0} onClick={() => save("approved")}>{L("حفظ واعتماد", "Save & approve")}</button>
        </div>
      </div>
    </Modal>
  );
}

function LibraryMeta({ lib, onChanged }: { lib: any; onChanged: () => void }) {
  const { L } = useI18n();
  const fmt = useFmt();
  const can = useCan();
  const { run } = useAction();
  const [region, setRegion] = useState(lib.region || "");
  const [note, setNote] = useState("");
  const put = (body: any, msg: string) => run(async () => { await api.put(`/productivity/libraries/${encodeURIComponent(lib.library)}`, body); onChanged(); }, msg);
  return (
    <div className="row gap wrap" style={{ padding: "8px 0", borderBottom: "1px solid var(--line)" }}>
      <b>{lib.library}</b>
      <Badge>{lib.records} {L("معدل", "norms")}</Badge>
      <Badge tone={lib.approved === lib.records ? "ok" : "warn"}>{lib.approved} {L("معتمد", "approved")} · {lib.records - lib.approved} {L("مبدئي", "preliminary")}</Badge>
      {can("library.manage") ? <>
        <input placeholder={L("مصدر البيانات / البلد", "Data origin / country")} value={region} onChange={(e) => setRegion(e.target.value)} onBlur={() => region !== (lib.region || "") && put({ region }, L("تم الحفظ", "Saved"))} />
        {lib.usage_rights_confirmed_by
          ? <span className="small">✓ {L("حق الاستخدام مؤكد", "Usage rights confirmed")}: {lib.usage_rights_confirmed_by} · {fmt.d(lib.usage_rights_confirmed_at)} <button className="sm ghost" onClick={() => put({ revoke_usage_rights: true }, L("تم الإلغاء", "Removed"))}>✕</button></span>
          : <><input className="grow" placeholder={L("أساس حق استخدام الملف (ترخيص، ملكية…)", "Basis for using the file (licence, ownership…)")} value={note} onChange={(e) => setNote(e.target.value)} />
            <button className="sm primary" disabled={!note} onClick={() => put({ confirm_usage_rights: true, note }, L("تم تأكيد حق الاستخدام", "Usage rights confirmed"))}>{L("تأكيد حق الاستخدام", "Confirm usage rights")}</button></>}
      </> : <span className="small muted">{lib.region}{lib.usage_rights_confirmed_by ? ` · ✓ ${L("حق الاستخدام مؤكد", "usage rights confirmed")}` : ""}</span>}
    </div>
  );
}

function Library() {
  const { L, lang } = useI18n();
  const fmt = useFmt();
  const [f, setF] = useState({ q: "", section: "", unit: "", library: "" });
  const qs = Object.entries(f).filter(([, v]) => v).map(([k, v]) => `${k}=${encodeURIComponent(v)}`).join("&");
  const [data, reload] = useLoad<any>(`/productivity?limit=500${qs ? `&${qs}` : ""}`);
  const [libs, reloadLibs] = useLoad<any[]>("/productivity/libraries");
  const [editing, setEditing] = useState<any>(null);
  const can = useCan();
  const { run } = useAction();
  const approve = (r: any) => run(async () => { await api.patch(`/productivity/${r.id}`, { status: "approved" }); reload(); reloadLibs(); }, L("تم الاعتماد", "Approved"));
  return (
    <Card title={L("معدلات الإنتاجية", "Productivity norms")}>
      <div className="alert" style={{ marginBottom: 10 }}>{L("المعدلات المستوردة قيم مبدئية حتى يراجعها فريق التسعير ويعتمدها، خاصة المعدلات المبنية على بيانات خارج مصر.", "Imported norms are preliminary until the pricing team reviews and approves them, especially norms based on data from outside Egypt.")}</div>
      {(libs || []).map((l) => <LibraryMeta key={l.library} lib={l} onChanged={reloadLibs} />)}
      <div className="row gap wrap" style={{ margin: "10px 0" }}>
        <input className="grow" placeholder={L("بحث: خرسانة، بياض، Formwork…", "Search: concrete, plaster, formwork…")} value={f.q} onChange={(e) => setF({ ...f, q: e.target.value })} />
        <Select value={f.library} onChange={(v) => setF({ ...f, library: v })} options={[["", L("كل المكتبات", "All libraries")], ...(libs || []).map((l) => [l.library, `${l.library} (${l.records})`] as [string, string])]} />
        <Select value={f.section} onChange={(v) => setF({ ...f, section: v })} options={[["", L("كل الأقسام", "All sections")], ...(data?.sections || []).map((s: string) => [s, s] as [string, string])]} />
        <input className="num sm" placeholder={L("الوحدة", "Unit")} value={f.unit} onChange={(e) => setF({ ...f, unit: e.target.value })} />
      </div>
      {!data?.items.length ? <Empty>{L("لا معدلات — استورد ملف معدلات الإنتاجية", "No norms — import a productivity workbook")}</Empty> : (
        <div className="tbl-wrap" style={{ maxHeight: "65vh" }}><table>
          <thead><tr><th>{L("الكود", "Code")}</th><th>{L("النشاط", "Activity")}</th><th>{L("الوحدة", "Unit")}</th><th className="n">{L("الإنتاج/يوم", "Output/day")}</th>
            <th>{L("الطاقم", "Crew")}</th><th>{L("المعدات", "Equipment")}</th><th className="n">{L("عمالة/وحدة", "Labour/unit")}</th><th className="n">{L("معدات/وحدة", "Equip./unit")}</th><th className="n">{L("الإجمالي/وحدة", "Total/unit")}</th><th>{L("الحالة", "Status")}</th></tr></thead>
          <tbody>{data.items.map((r: any) => (
            <tr key={r.id}>
              <td className="small">{r.code}<div className="muted">{r.section}</div></td>
              <td>{r.activity}{r.sub_activity && <> — <b>{r.sub_activity}</b></>}{r.warnings?.length > 0 && <div><Badge tone="warn" >{r.warnings[0]}</Badge></div>}</td>
              <td>{r.unit}</td><td className="n">{fmt.n(r.output_per_day, r.output_per_day < 10 ? 2 : 0)}</td>
              <td className="small">{lang === "ar" ? r.crew_text : r.crew_text_en}</td>
              <td className="small">{lang === "ar" ? r.equipment_text : r.equipment_text_en}</td>
              <td className="n">{fmt.n(r.labour_cost)}</td><td className="n">{fmt.n(r.equipment_cost)}</td>
              <td className="n"><b>{fmt.n(r.unit_cost)}</b>{r.missing_rates.length > 0 && <div><Badge tone="warn">{L("أسعار ناقصة", "rates missing")}</Badge></div>}</td>
              <td>{r.status === "approved" ? <Badge tone="ok" >{L("معتمد", "Approved")}</Badge> : <Badge tone="warn">{L("مبدئي", "Preliminary")}</Badge>}
                {r.edited && <div className="small muted">{L("معدّل محليًا", "locally edited")}</div>}
                {can("library.manage") && <div className="row gap" style={{ marginTop: 4 }}>
                  <button className="sm" onClick={() => setEditing(r)}>{L("تعديل", "Edit")}</button>
                  {r.status !== "approved" && <button className="sm ok" onClick={() => approve(r)}>{L("اعتماد", "Approve")}</button>}</div>}</td>
            </tr>))}</tbody>
        </table></div>
      )}
      {data && data.total > data.items.length && <p className="muted small">{data.items.length} / {data.total}</p>}
      {editing && <NormEditor rec={editing} onClose={() => setEditing(null)} onSaved={() => { reload(); reloadLibs(); }} />}
    </Card>
  );
}

export default function Productivity() {
  const { L } = useI18n();
  const can = useCan();
  const { run, busy } = useAction();
  const [tab, setTab] = useState("library");
  const [libName, setLibName] = useState("");
  const [region, setRegion] = useState("");
  const [libs, reloadLibs] = useLoad<any[]>("/productivity/libraries");
  const [last, setLast] = useState<any>(null);
  const [n, setN] = useState(0);
  const total = (libs || []).reduce((s, l) => s + l.records, 0);
  const upload = (file: File) => run(async () => {
    const r = await api.upload("/productivity/import", file, { library: libName, region });
    setLast(r); reloadLibs(); setN((x) => x + 1);
    return r;
  }, L("تم استيراد معدلات الإنتاجية", "Productivity norms imported"));
  return (
    <div className="stack">
      <div className="page-h"><div><h1>{L("معدلات الإنتاجية والأطقم", "Productivity & crews")}</h1>
        <div className="sub">{L("تحليل البند بالطاقم: أيام العمل لكل وحدة = عدد الطاقم × كمية النشاط ÷ الإنتاج اليومي، × سعر اليومية", "Crew-based build-up: crew-days per unit = crew size × activity quantity ÷ daily output, × day rate")}</div></div></div>
      <div className="grid4">
        <Stat label={L("المعدلات", "Norms")} value={total} tone="hl" />
        <Stat label={L("المكتبات", "Libraries")} value={(libs || []).length} sub={(libs || []).map((l) => l.library).join(" · ")} />
      </div>
      {can("library.manage") && (
        <Card title={L("استيراد ملف معدلات إنتاجية (xls / xlsx)", "Import a productivity workbook (xls / xlsx)")}>
          <div className="row gap wrap">
            <Field label={L("اسم المكتبة / المصدر", "Library / source name")}><input value={libName} placeholder="AMSC — Turner" onChange={(e) => setLibName(e.target.value)} /></Field>
            <Field label={L("مصدر البيانات / البلد", "Data origin / country")}><input value={region} placeholder={L("مثال: خارج مصر", "e.g. outside Egypt")} onChange={(e) => setRegion(e.target.value)} /></Field>
            <FileButton className="primary" disabled={busy} label={L("اختيار الملف واستيراده", "Choose file & import")} accept=".xls,.xlsx,.xlsm" onFile={upload} />
          </div>
          <p className="muted small">{L("الأعمدة المطلوبة: الوصف، النشاط الفرعي، الوحدة، معدل الإنتاج (وحدة/يوم)، وصف الطاقم، وصف المعدات. الأقسام والأنشطة الفرعية وصفوف الإجمالي تُفهم تلقائيًا، والتكرار بين الشيتات يُدمج. إعادة استيراد نفس المكتبة تستبدلها وتحتفظ بأسعار اليوميات.", "Needs description, sub-activity, unit, production rate (unit/day), crew and equipment descriptions. Sections, sub-activities and subtotal rows are understood; duplicates across sheets are merged. Re-importing a library replaces it and keeps day rates.")}</p>
          {last && <div className="alert info">{L("تم", "Imported")} {last.records} {L("معدل من", "norms from")} {last.sheets.join("، ")}{last.new_trade_resources ? ` · ${last.new_trade_resources} ${L("بند يومية جديد — حدد أسعارها", "new trades / equipment — set their day rates")}` : ""}{last.kept_team_edits ? ` · ${last.kept_team_edits} ${L("معدل معدّل أو معتمد من الفريق لم يُستبدل", "team-edited or approved norms kept")}` : ""}
            {last.warnings.map((w: string, i: number) => <div key={i} className="small">⚠ {w}</div>)}</div>}
        </Card>
      )}
      <Tabs tabs={[{ key: "library", label: L("المعدلات", "Norms") }, { key: "rates", label: L("أسعار اليوميات", "Day rates") }]} active={tab} onChange={setTab} />
      {tab === "library" ? <Library key={n} /> : <DayRates key={n} />}
    </div>
  );
}
