import { useState } from "react";
import { api } from "../api";
import { useI18n } from "../i18n";
import { Badge, Card, Empty, Field, FileButton, NumIn, Select, Stat, Tabs, useAction, useCan, useFmt, useLoad } from "../ui";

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

function Library() {
  const { L, lang } = useI18n();
  const fmt = useFmt();
  const [f, setF] = useState({ q: "", section: "", unit: "", library: "" });
  const qs = Object.entries(f).filter(([, v]) => v).map(([k, v]) => `${k}=${encodeURIComponent(v)}`).join("&");
  const [data] = useLoad<any>(`/productivity?limit=500${qs ? `&${qs}` : ""}`);
  const [libs] = useLoad<any[]>("/productivity/libraries");
  return (
    <Card title={L("معدلات الإنتاجية", "Productivity norms")}>
      <div className="row gap wrap" style={{ marginBottom: 10 }}>
        <input className="grow" placeholder={L("بحث: خرسانة، بياض، Formwork…", "Search: concrete, plaster, formwork…")} value={f.q} onChange={(e) => setF({ ...f, q: e.target.value })} />
        <Select value={f.library} onChange={(v) => setF({ ...f, library: v })} options={[["", L("كل المكتبات", "All libraries")], ...(libs || []).map((l) => [l.library, `${l.library} (${l.records})`] as [string, string])]} />
        <Select value={f.section} onChange={(v) => setF({ ...f, section: v })} options={[["", L("كل الأقسام", "All sections")], ...(data?.sections || []).map((s: string) => [s, s] as [string, string])]} />
        <input className="num sm" placeholder={L("الوحدة", "Unit")} value={f.unit} onChange={(e) => setF({ ...f, unit: e.target.value })} />
      </div>
      {!data?.items.length ? <Empty>{L("لا معدلات — استورد ملف معدلات الإنتاجية", "No norms — import a productivity workbook")}</Empty> : (
        <div className="tbl-wrap" style={{ maxHeight: "65vh" }}><table>
          <thead><tr><th>{L("الكود", "Code")}</th><th>{L("النشاط", "Activity")}</th><th>{L("الوحدة", "Unit")}</th><th className="n">{L("الإنتاج/يوم", "Output/day")}</th>
            <th>{L("الطاقم", "Crew")}</th><th>{L("المعدات", "Equipment")}</th><th className="n">{L("عمالة/وحدة", "Labour/unit")}</th><th className="n">{L("معدات/وحدة", "Equip./unit")}</th><th className="n">{L("الإجمالي/وحدة", "Total/unit")}</th></tr></thead>
          <tbody>{data.items.map((r: any) => (
            <tr key={r.id}>
              <td className="small">{r.code}<div className="muted">{r.section}</div></td>
              <td>{r.activity}{r.sub_activity && <> — <b>{r.sub_activity}</b></>}{r.warnings?.length > 0 && <div><Badge tone="warn" >{r.warnings[0]}</Badge></div>}</td>
              <td>{r.unit}</td><td className="n">{fmt.n(r.output_per_day, r.output_per_day < 10 ? 2 : 0)}</td>
              <td className="small">{lang === "ar" ? r.crew_text : r.crew_text_en}</td>
              <td className="small">{lang === "ar" ? r.equipment_text : r.equipment_text_en}</td>
              <td className="n">{fmt.n(r.labour_cost)}</td><td className="n">{fmt.n(r.equipment_cost)}</td>
              <td className="n"><b>{fmt.n(r.unit_cost)}</b>{r.missing_rates.length > 0 && <div><Badge tone="warn">{L("أسعار ناقصة", "rates missing")}</Badge></div>}</td>
            </tr>))}</tbody>
        </table></div>
      )}
      {data && data.total > data.items.length && <p className="muted small">{data.items.length} / {data.total}</p>}
    </Card>
  );
}

export default function Productivity() {
  const { L } = useI18n();
  const can = useCan();
  const { run, busy } = useAction();
  const [tab, setTab] = useState("library");
  const [libName, setLibName] = useState("");
  const [libs, reloadLibs] = useLoad<any[]>("/productivity/libraries");
  const [last, setLast] = useState<any>(null);
  const [n, setN] = useState(0);
  const total = (libs || []).reduce((s, l) => s + l.records, 0);
  const upload = (file: File) => run(async () => {
    const r = await api.upload("/productivity/import", file, { library: libName });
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
            <FileButton className="primary" disabled={busy} label={L("اختيار الملف واستيراده", "Choose file & import")} accept=".xls,.xlsx,.xlsm" onFile={upload} />
          </div>
          <p className="muted small">{L("الأعمدة المطلوبة: الوصف، النشاط الفرعي، الوحدة، معدل الإنتاج (وحدة/يوم)، وصف الطاقم، وصف المعدات. الأقسام والأنشطة الفرعية وصفوف الإجمالي تُفهم تلقائيًا، والتكرار بين الشيتات يُدمج. إعادة استيراد نفس المكتبة تستبدلها وتحتفظ بأسعار اليوميات.", "Needs description, sub-activity, unit, production rate (unit/day), crew and equipment descriptions. Sections, sub-activities and subtotal rows are understood; duplicates across sheets are merged. Re-importing a library replaces it and keeps day rates.")}</p>
          {last && <div className="alert info">{L("تم", "Imported")} {last.records} {L("معدل من", "norms from")} {last.sheets.join("، ")}{last.new_trade_resources ? ` · ${last.new_trade_resources} ${L("بند يومية جديد — حدد أسعارها", "new trades / equipment — set their day rates")}` : ""}
            {last.warnings.map((w: string, i: number) => <div key={i} className="small">⚠ {w}</div>)}</div>}
        </Card>
      )}
      <Tabs tabs={[{ key: "library", label: L("المعدلات", "Norms") }, { key: "rates", label: L("أسعار اليوميات", "Day rates") }]} active={tab} onChange={setTab} />
      {tab === "library" ? <Library key={n} /> : <DayRates key={n} />}
    </div>
  );
}
