import { useState } from "react";
import { api } from "../api";
import { useI18n } from "../i18n";
import { Badge, Card, Empty, useAction, useCan, useFmt, useLoad } from "../ui";

/** Go-live readiness: what must be true before real tender data is entered, plus backups. */
export function ReadinessBanner() {
  const { L } = useI18n();
  const [r] = useLoad<any>("/admin/readiness");
  if (!r || r.ready) return null;
  return (
    <div className="alert err">
      <b>{L("المنصة غير جاهزة لإدخال بيانات مناقصات حقيقية", "Not ready for real tender data yet")}</b> — {r.passed} / {r.required} {L("شروط مكتملة", "conditions met")}.{" "}
      <a href="/settings#operations">{L("قائمة الجاهزية", "Readiness checklist")}</a>
    </div>
  );
}

export default function Operations() {
  const { L, lang } = useI18n();
  const fmt = useFmt();
  const can = useCan();
  const { run, busy } = useAction();
  const [r, reload] = useLoad<any>("/admin/readiness");
  const [bk, reloadBk] = useLoad<any>(can("settings.manage") ? "/admin/backups" : null);
  const [note, setNote] = useState<Record<string, string>>({});
  const manual = ["repo_private", "ai_data_terms", "offsite_backup"];
  const confirm = (key: string, revoke = false) => run(async () => { await api.put(`/admin/readiness/${key}`, revoke ? { revoke: true } : { note: note[key] || "" }); reload(); },
    revoke ? L("تم إلغاء التأكيد", "Confirmation removed") : L("تم التأكيد", "Confirmed"));
  const size = (b: number) => b > 1e6 ? `${(b / 1e6).toFixed(1)} MB` : `${Math.round(b / 1e3)} KB`;
  return (
    <div className="stack">
      {r && (
        <Card title={L("جاهزية التشغيل الفعلي", "Go-live readiness")} actions={<Badge tone={r.ready ? "ok" : "err"}>{r.ready ? L("جاهزة", "Ready") : `${r.passed} / ${r.required}`}</Badge>}>
          <p className="muted small">{L("لا تُدخل بيانات مناقصات حقيقية قبل اكتمال الشروط الإلزامية. الشروط التلقائية يفحصها النظام؛ الشروط اليدوية يؤكدها المسؤول مع ملاحظة بالدليل.", "Do not enter real tender data until every required condition is met. Automatic conditions are checked by the system; manual ones are confirmed by an administrator with a note on the evidence.")}</p>
          <table><tbody>{r.checks.map((c: any) => (
            <tr key={c.key}>
              <td style={{ width: 34 }}>{c.ok ? <Badge tone="ok">✓</Badge> : <Badge tone={c.required ? "err" : "warn"}>✗</Badge>}</td>
              <td><b>{lang === "ar" ? c.label_ar : c.label_en}</b> {!c.required && <span className="muted small">({L("اختياري", "optional")})</span>}
                {c.detail && <div className="small muted">{c.detail}</div>}</td>
              <td style={{ minWidth: 280 }}>{manual.includes(c.key) && can("settings.manage") && (c.ok
                ? <button className="sm" onClick={() => confirm(c.key, true)}>{L("إلغاء التأكيد", "Remove")}</button>
                : <div className="row gap"><input className="grow" placeholder={L("ملاحظة: ما الذي تم تأكيده وأين الدليل", "Note: what was confirmed and where the evidence is")}
                    value={note[c.key] || ""} onChange={(e) => setNote({ ...note, [c.key]: e.target.value })} />
                  <button className="sm primary" disabled={!note[c.key] || busy} onClick={() => confirm(c.key)}>{L("تأكيد", "Confirm")}</button></div>)}</td>
            </tr>))}</tbody></table>
        </Card>
      )}
      {can("settings.manage") && bk && (
        <Card title={L("النسخ الاحتياطي", "Backups")} actions={<button className="primary" disabled={busy} onClick={() => run(async () => { await api.post("/admin/backups"); reloadBk(); reload(); }, L("تم إنشاء نسخة احتياطية", "Backup created"))}>{L("نسخة احتياطية الآن", "Back up now")}</button>}>
          <p className="muted small">{L(`نسخة تلقائية يومية لكل الجداول والملفات المرفوعة، ويُحتفظ بآخر ${bk.keep} نسخة في: `, `Automatic daily backup of all tables and uploaded files; the last ${bk.keep} are kept in: `)}<span className="ltr">{bk.dir}</span>.
            {" "}{L("نزّل نسخة دوريًا واحفظها خارج الخادم — النسخة على نفس الخادم لا تحمي من فقده.", "Download a copy regularly and keep it off the server — a backup on the same server does not protect against losing it.")}</p>
          {!bk.backups.length ? <Empty>{L("لا توجد نسخ بعد", "No backups yet")}</Empty> : (
            <table><thead><tr><th>{L("النسخة", "Backup")}</th><th>{L("التاريخ", "Date")}</th><th className="n">{L("الحجم", "Size")}</th><th /></tr></thead>
              <tbody>{bk.backups.map((b: any) => (
                <tr key={b.name}><td className="small">{b.name}</td><td>{fmt.d(b.created_at)} {b.created_at.slice(11, 16)} UTC</td><td className="n">{size(b.size)}</td>
                  <td><button className="sm" onClick={() => run(() => api.download(`/admin/backups/${b.name}`, b.name))}>{L("تنزيل", "Download")}</button></td></tr>))}</tbody></table>
          )}
          <p className="muted small">{L("الاسترجاع يتم على قاعدة بيانات فارغة بالأمر: ", "Restore into an empty database with: ")}<code className="ltr">python scripts/restore_backup.py tender-backup-….zip</code></p>
        </Card>
      )}
    </div>
  );
}
