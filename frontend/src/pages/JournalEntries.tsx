import { useMemo, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import Attachments from '../components/Attachments'
import { AccountSelect, CostCenterSelect, CurrencySelect, JournalSelect, PartnerSelect, ProjectSelect, SectorSelect } from '../components/pickers'
import { DataTable, Field, Modal, PageHead, StateBadge, useAction, useToast } from '../components/ui'
import { del, post, put } from '../lib/api'
import { useAuth } from '../lib/auth'
import { fmtDate, label, money, num, today } from '../lib/format'
import { useFetch, useOptions } from '../lib/hooks'
import { useLang } from '../lib/i18n'

export default function JournalEntries() {
  const [sp, setSp] = useSearchParams()
  const { t, dir } = useLang()
  const [q, setQ] = useState('')
  const state = sp.get('state') || ''
  const [page, setPage] = useState(1)
  const { data, error, reload } = useFetch<any>('/journal-entries/', { state, search: q, page, page_size: 50 })
  const [open, setOpen] = useState<any>(null)
  const { can, company } = useAuth()
  return (
    <>
      <PageHead title={t('Journal Entries', 'قيود اليومية')} sub={t('Every posting in the general ledger. Posted entries are permanent; corrections are made by reversal.',
                                                                      'كل ترحيل في الأستاذ العام. القيود المُرحَّلة نهائية؛ تُصحَّح عن طريق العكس.')}
        actions={can('ledger.entry.create') && <button className="primary" onClick={() => setOpen({})}>{t('+ New journal entry', '+ قيد يومية جديد')}</button>} />
      {error && <div className="alert bad">{error}</div>}
      <div className="card">
        <div className="toolbar">
          <input placeholder={t('Search number, reference, narration…', 'ابحث بالرقم، المرجع، البيان…')} value={q} onChange={(e) => { setQ(e.target.value); setPage(1) }} />
          <select value={state} onChange={(e) => { setSp(e.target.value ? { state: e.target.value } : {}); setPage(1) }}>
            <option value="">{t('All states', 'كل الحالات')}</option><option value="draft">{t('Draft', 'مسودة')}</option><option value="to_approve">{t('Waiting approval', 'بانتظار الاعتماد')}</option><option value="approved">{t('Approved', 'معتمد')}</option><option value="posted">{t('Posted', 'مُرحَّل')}</option>
          </select>
          <span className="muted">{t(`${data?.count ?? 0} entries`, `${data?.count ?? 0} قيد`)}</span>
        </div>
        <DataTable rows={data?.results} onRow={(r) => setOpen(r)} cols={[
          { key: 'date', title: t('Date', 'التاريخ'), render: (r) => fmtDate(r.date) },
          { key: 'number', title: t('Number', 'الرقم'), render: (r) => <span className="mono">{r.number || '—'}</span> },
          { key: 'journal_code', title: t('Journal', 'الدفتر') },
          { key: 'reference', title: t('Reference', 'المرجع') },
          { key: 'narration', title: t('Narration', 'البيان'), render: (r) => <span title={r.narration}>{r.narration?.slice(0, 60)}</span> },
          { key: 'source_type', title: t('Source', 'المصدر'), render: (r) => r.source_type ? <span className="badge">{label(r.source_type)}</span> : <span className="muted">{t('Manual', 'يدوي')}</span> },
          { key: 'total', title: t(`Amount (${company?.base_currency})`, `المبلغ (${company?.base_currency})`), num: true, render: (r) => money(r.state === 'posted' ? r.total_debit : r.lines.reduce((s: number, l: any) => s + num(l.debit), 0)) },
          { key: 'state', title: t('State', 'الحالة'), render: (r) => <>{<StateBadge state={r.state} />} {r.reversed_by && <span className="badge warn">{t('Reversed', 'معكوس')}</span>} {r.reversal_of && <span className="badge">{t('Reversal', 'عكس')}</span>}</> },
        ]} />
        {data && data.count > 50 && <div className="toolbar" style={{ borderTop: '1px solid var(--border)', borderBottom: 0 }}>
          <button disabled={!data.previous} onClick={() => setPage(page - 1)}>{dir === 'rtl' ? t('← Prev', 'التالي →') : t('← Prev', '← السابق')}</button><span>{t(`Page ${page}`, `صفحة ${page}`)}</span><button disabled={!data.next} onClick={() => setPage(page + 1)}>{dir === 'rtl' ? t('Next →', '← السابق') : t('Next →', 'التالي →')}</button></div>}
      </div>
      {open && <EntryEditor entry={open.id ? open : null} onClose={() => setOpen(null)} onChanged={() => { reload() }} />}
    </>
  )
}

type Line = { account: number | null; partner: number | null; description: string; debit: string; credit: string; cost_center: number | null; project: number | null; sector: number | null }
const blank = (): Line => ({ account: null, partner: null, description: '', debit: '', credit: '', cost_center: null, project: null, sector: null })

export function EntryEditor({ entry, onClose, onChanged }: { entry: any; onClose: () => void; onChanged: () => void }) {
  const { can, company, me } = useAuth()
  const { t } = useLang()
  const [e, setE] = useState<any>(entry)
  const editable = !e || (e.state === 'draft' && !e.source_type)
  const [h, setH] = useState<any>(() => ({ journal: e?.journal ?? null, date: e?.date ?? today(), reference: e?.reference ?? '', narration: e?.narration ?? '', currency: e?.currency ?? company?.base_currency, rate: e && e.currency !== company?.base_currency ? e.rate : '', auto_reverse_date: e?.auto_reverse_date ?? null }))
  const [lines, setLines] = useState<Line[]>(() => e ? e.lines.map((l: any) => ({ account: l.account, partner: l.partner, description: l.description, cost_center: l.cost_center, project: l.project, sector: l.sector,
    debit: num(l.debit) ? String(num(e.currency === company?.base_currency ? l.debit : l.amount_currency)) : '', credit: num(l.credit) ? String(Math.abs(num(e.currency === company?.base_currency ? l.credit : l.amount_currency))) : '' })) : [blank(), blank()])
  const accounts = useOptions<any>('/accounts/')
  const accById = useMemo(() => Object.fromEntries(accounts.map((a) => [a.id, a])), [accounts])
  const { run, busy } = useAction()
  const toast = useToast()
  const totD = lines.reduce((s, l) => s + num(l.debit), 0)
  const totC = lines.reduce((s, l) => s + num(l.credit), 0)
  const diff = Math.round((totD - totC) * 10000) / 10000
  const setLine = (i: number, k: keyof Line, v: any) => setLines((ls) => ls.map((l, j) => j === i ? { ...l, [k]: v, ...(k === 'debit' && v ? { credit: '' } : {}), ...(k === 'credit' && v ? { debit: '' } : {}) } : l))
  const suggest = async (i: number) => {
    const l = lines[i]
    if (!l.description.trim()) return
    const r = await run(() => post('/ai/suggest-coding/', { description: l.description, partner_id: l.partner }))
    if (r?.account_id) setLines((ls) => ls.map((x, j) => j === i ? { ...x, account: r.account_id, cost_center: r.cost_center_id ?? x.cost_center } : x))
  }
  const foreign = h.currency && h.currency !== company?.base_currency

  const body = () => ({ ...h, rate: foreign && h.rate ? h.rate : undefined, lines: lines.filter((l) => l.account && (num(l.debit) || num(l.credit))).map((l) => ({ ...l, debit: l.debit || '0', credit: l.credit || '0' })) })
  const save = async () => {
    const r = await run(() => e ? put(`/journal-entries/${e.id}/`, body()) : post('/journal-entries/', body()), t('Draft saved', 'تم حفظ المسودة'))
    if (r) {
      setE(r); onChanged()
      // FC's 2026-12-20 transaction-test report, round 4, "Checks at entry": warn right away about
      // a control-account or closed/locked-period problem, instead of only at submission.
      for (const w of r.warnings || []) toast(w, 'warn')
    }
    return r
  }
  const doPost = async () => {
    const saved = editable ? await save() : e
    if (!saved) return
    // FC's 2026-12-16 transaction-test report, open item #6: this used to always toast "Posted",
    // even when the entry actually went to "to_approve" -- say which one really happened.
    const r = await run(() => post(`/journal-entries/${saved.id}/post/`))
    if (r) { setE(r); onChanged(); toast(r.state === 'to_approve' ? t('Sent for approval', 'أُرسل للاعتماد') : t('Posted', 'مُرحَّل'), 'ok') }
  }
  const reverse = async () => {
    const reason = window.prompt(t('Reason for reversal (recorded in the audit trail):', 'سبب العكس (يُسجَّل في سجل المراجعة):'))
    if (!reason) return
    // FC's 2026-12-23 round-5 addendum, new finding #1: this used to always toast "Reversal
    // posted", even when the reversal actually only went to "to_approve" -- same fix as doPost's
    // item #6 above.
    const r = await run(() => post(`/journal-entries/${e.id}/reverse/`, { reason }))
    if (r) { onChanged(); setE(r); toast(r.state === 'to_approve' ? t('Sent for approval', 'أُرسل للاعتماد') : t('Reversal posted', 'تم ترحيل العكس'), 'ok') }
  }
  const remove = async () => { if (window.confirm(t('Delete this draft?', 'حذف هذه المسودة؟')) && await run(() => del(`/journal-entries/${e.id}/`), t('Draft deleted', 'تم حذف المسودة')) !== undefined) { onChanged(); onClose() } }
  // FC's 2026-12-16 transaction-test report, item #2/#3: the only way to clear an entry that was
  // approved but can never post (e.g. on a tax control account, or dated into a closed period
  // with no override) -- see services.cancel_entry.
  const cancel = async () => {
    const reason = window.prompt(t('Reason for cancelling (recorded in the audit trail):', 'سبب الإلغاء (يُسجَّل في سجل المراجعة):'))
    if (!reason) return
    const r = await run(() => post(`/journal-entries/${e.id}/cancel/`, { reason }), t('Entry cancelled', 'تم إلغاء القيد'))
    if (r) { onChanged(); setE(r) }
  }
  // FC's 2026-12-16 transaction-test report, open item #8: let the preparer pull their own entry
  // back for editing if they spot a mistake before anyone has decided it, instead of needing a
  // level-3+ user to cancel it outright.
  const withdraw = async () => {
    if (!window.confirm(t('Withdraw this entry back to draft so you can fix it?', 'سحب هذا القيد إلى مسودة لتعديله؟'))) return
    const r = await run(() => post(`/journal-entries/${e.id}/withdraw/`), t('Withdrawn to draft', 'تم سحبه إلى مسودة'))
    if (r) { onChanged(); setE(r) }
  }

  return (
    <Modal wide title={<>{e?.number || (e ? t(`Draft entry #${e.id}`, `مسودة قيد #${e.id}`) : t('New journal entry', 'قيد يومية جديد'))} {e && <StateBadge state={e.state} />}</>} onClose={onClose}
      footer={<>
        {e && editable && can('ledger.entry.create') && <button className="danger" onClick={remove}>{t('Delete draft', 'حذف المسودة')}</button>}
        {e?.state === 'to_approve' && e.created_by === me?.id && <button onClick={withdraw}>{t('Withdraw to draft', 'سحب إلى مسودة')}</button>}
        {(e?.state === 'to_approve' || e?.state === 'approved') && can('ledger.entry.create') && <button className="danger" onClick={cancel}>{t('Cancel entry', 'إلغاء القيد')}</button>}
        <span style={{ flex: 1 }} />
        {e?.state === 'posted' && !e.reversed_by && !e.reversal_of && !e.source_type && can('ledger.entry.reverse') && <button onClick={reverse}>{t('Reverse entry', 'عكس القيد')}</button>}
        {editable && can('ledger.entry.create') && <button disabled={busy} onClick={save}>{t('Save draft', 'حفظ كمسودة')}</button>}
        {(editable || e?.state === 'approved') && can('ledger.entry.post') && <button className="primary" disabled={busy || (editable && (diff !== 0 || totD === 0))} onClick={doPost}>{t('Post entry', 'ترحيل القيد')}</button>}
      </>}>
      {e?.state === 'to_approve' && <div className="alert warn">{t('This entry exceeds an approval threshold and is waiting in the Approvals inbox.', 'يتجاوز هذا القيد حد الاعتماد وهو بانتظار في صندوق الموافقات.')}</div>}
      {e?.source_type && <div className="alert info">{t(`Generated automatically by a ${label(e.source_type)} — change the source document instead.`, `تم إنشاؤه تلقائيًا بواسطة ${label(e.source_type)} — عدِّل المستند المصدر بدلًا من ذلك.`)}</div>}
      {e?.reversal_of_number && <div className="alert info">{t(`This is the reversal of ${e.reversal_of_number}.`, `هذا هو عكس ${e.reversal_of_number}.`)}</div>}
      {e?.reversed_by && <div className="alert warn">{t(`Reversed by ${e.reversed_by.number}.`, `تم عكسه بواسطة ${e.reversed_by.number}.`)}</div>}
      {e?.id && <Attachments type="ledger.journalentry" id={e.id} canEdit={can('ledger.entry.create')} />}
      <div className="grid form">
        <Field label={t('Journal', 'الدفتر')}><JournalSelect types={['general', 'bank', 'cash']} value={h.journal} onChange={(v) => setH({ ...h, journal: v })} disabled={!editable} /></Field>
        <Field label={t('Date', 'التاريخ')}><input type="date" value={h.date} onChange={(ev) => setH({ ...h, date: ev.target.value })} disabled={!editable} /></Field>
        <Field label={t('Currency', 'العملة')}><CurrencySelect value={h.currency} onChange={(v) => setH({ ...h, currency: v })} disabled={!editable} /></Field>
        {foreign && <Field label={t(`Rate (1 ${h.currency} = ? ${company?.base_currency})`, `سعر الصرف (1 ${h.currency} = ؟ ${company?.base_currency})`)} hint={t('Leave empty to use the rate table', 'اتركه فارغًا لاستخدام جدول أسعار الصرف')}><input className="num" value={h.rate} onChange={(ev) => setH({ ...h, rate: ev.target.value })} disabled={!editable} /></Field>}
        <Field label={t('Reference', 'المرجع')}><input value={h.reference} onChange={(ev) => setH({ ...h, reference: ev.target.value })} disabled={!editable} /></Field>
        <Field label={t('Auto-reverse on', 'عكس تلقائي في')} hint={t('Accruals: reversal posted automatically', 'المستحقات: يُرحَّل العكس تلقائيًا')}><input type="date" value={h.auto_reverse_date || ''} onChange={(ev) => setH({ ...h, auto_reverse_date: ev.target.value || null })} disabled={!editable} /></Field>
      </div>
      <Field label={t('Narration (explain the entry for auditors)', 'البيان (اشرح القيد للمراجعين)')}><textarea rows={2} value={h.narration} onChange={(ev) => setH({ ...h, narration: ev.target.value })} disabled={!editable} /></Field>
      <div className="card">
        <div className="table-wrap">
          <table className="data lines">
            <thead><tr><th style={{ width: '26%' }}>{t('Account', 'الحساب')}</th><th>{t('Partner', 'الطرف')}</th><th>{t('Description', 'الوصف')}</th><th>{t('Cost center', 'مركز التكلفة')}</th><th>{t('Project', 'المشروع')}</th><th>{t('Sector', 'القطاع')}</th><th className="num">{t('Debit', 'مدين')}</th><th className="num">{t('Credit', 'دائن')}</th><th /></tr></thead>
            <tbody>{lines.map((l, i) => {
              const a = l.account ? accById[l.account] : null
              return (
                <tr key={i}>
                  <td><AccountSelect value={l.account} onChange={(v) => setLine(i, 'account', v)} disabled={!editable} /></td>
                  <td>{(a?.reconcilable || a?.is_intercompany || l.partner) ? <PartnerSelect value={l.partner} onChange={(v) => setLine(i, 'partner', v)} disabled={!editable} allowEmpty /> : <span className="muted">—</span>}</td>
                  <td><div className="row"><input value={l.description} onChange={(ev) => setLine(i, 'description', ev.target.value)} disabled={!editable} />
                    {editable && can('ai.suggestion.use') && <button type="button" className="sm" disabled={busy || !l.description.trim()} title={t('Suggest account from this description', 'اقترح حسابًا من هذا الوصف')} onClick={() => suggest(i)}>✨</button>}</div></td>
                  <td><CostCenterSelect value={l.cost_center} onChange={(v) => setLine(i, 'cost_center', v)} disabled={!editable} /></td>
                  <td><ProjectSelect value={l.project} onChange={(v) => setLine(i, 'project', v)} disabled={!editable} /></td>
                  <td><SectorSelect value={l.sector} onChange={(v) => setLine(i, 'sector', v)} disabled={!editable} /></td>
                  <td className="num"><input className="num" inputMode="decimal" value={l.debit} onChange={(ev) => setLine(i, 'debit', ev.target.value.replace(/[^\d.]/g, ''))} disabled={!editable} /></td>
                  <td className="num"><input className="num" inputMode="decimal" value={l.credit} onChange={(ev) => setLine(i, 'credit', ev.target.value.replace(/[^\d.]/g, ''))} disabled={!editable} /></td>
                  <td>{editable && lines.length > 2 && <button className="sm ghost" onClick={() => setLines(lines.filter((_, j) => j !== i))} aria-label={t('Remove line', 'حذف السطر')}>✕</button>}</td>
                </tr>)
            })}</tbody>
          </table>
        </div>
        <div className="balance-bar">
          {editable && <button className="sm" style={{ marginInlineEnd: 'auto' }} onClick={() => setLines([...lines, blank()])}>{t('+ Add line', '+ إضافة سطر')}</button>}
          <span>{t('Total debit', 'إجمالي المدين')} <b>{money(totD)}</b></span><span>{t('Total credit', 'إجمالي الدائن')} <b>{money(totC)}</b></span>
          <span className={diff === 0 && totD ? 'ok' : 'bad'}>{diff === 0 && totD ? t('✓ Balanced', '✓ متوازن') : t(`Out of balance ${money(diff)}`, `غير متوازن ${money(diff)}`)}</span>
        </div>
      </div>
      {e && <div className="kv">
        <dt>{t('Prepared by', 'أعدَّه')}</dt><dd>{e.created_by_name}</dd>
        {/* FC's 2026-12-16 transaction-test report, open item #12: show the approver here instead
            of making reviewers open the audit trail to see who approved. */}
        {e.approved_by_name && <><dt>{t('Approved by', 'اعتمده')}</dt><dd>{e.approved_by_name} · {new Date(e.approved_at).toLocaleString()}</dd></>}
        {e.state === 'posted' && <dt>{t('Posted by', 'رحَّله')}</dt>}
        {e.state === 'posted' && <dd>{e.posted_by_name} · {new Date(e.posted_at).toLocaleString()}</dd>}
        {e.state === 'posted' && foreign && <><dt>{t('Base amount', 'المبلغ بالعملة الأساسية')}</dt><dd>{t(`${money(e.total_debit, company?.base_currency)} at rate ${num(e.rate)}`, `${money(e.total_debit, company?.base_currency)} بسعر صرف ${num(e.rate)}`)}</dd></>}
      </div>}
    </Modal>
  )
}

export function EntryById({ id, onClose }: { id: number; onClose: () => void }) {
  const { data } = useFetch<any>(`/journal-entries/${id}/`)
  return data ? <EntryEditor entry={data} onClose={onClose} onChanged={() => {}} /> : null
}
