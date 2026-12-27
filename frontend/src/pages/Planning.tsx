import { useEffect, useMemo, useState } from 'react'
import { AccountSelect, CostCenterSelect, JournalSelect, SectorSelect } from '../components/pickers'
import { DataTable, Field, Modal, PageHead, Tabs, useAction } from '../components/ui'
import { get, patch, post, put } from '../lib/api'
import { useAuth } from '../lib/auth'
import { fmtDate, money, num, today } from '../lib/format'
import { useFetch, useOptions } from '../lib/hooks'
import { useLang } from '../lib/i18n'

export function Budgets() {
  const { can } = useAuth()
  const { t } = useLang()
  const { data: budgets, error, reload } = useFetch<any[]>('/budgets/')
  const { data: years } = useFetch<any[]>('/fiscal-years/')
  const [sel, setSel] = useState<number | null>(null)
  const [tab, setTab] = useState('report')
  const b = budgets?.find((x) => x.id === (sel ?? budgets?.[0]?.id))
  const { run } = useAction()
  const create = async () => {
    const name = window.prompt(t('Budget name:', 'اسم الموازنة:')); if (!name || !years?.length) return
    const r = await run(() => post('/budgets/', { name, fiscal_year: years[0].id }), t('Budget created', 'تم إنشاء الموازنة')); if (r) { reload(); setSel(r.id); setTab('edit') }
  }
  return (
    <>
      <PageHead title={t('Budgets', 'الموازنة التقديرية') + ' — الموازنة التقديرية'} sub={t('Monthly budget per account; compare with actual results at any time.', 'موازنة شهرية لكل حساب؛ قارنها بالنتائج الفعلية في أي وقت.')} actions={can('planning.budget.manage') && <button className="primary" onClick={create}>+ {t('New budget', 'موازنة جديدة')}</button>} />
      {error && <div className="alert bad">{error}</div>}
      {!b ? <div className="empty">{t('No budget yet.', 'لا توجد موازنة بعد.')}</div> : <>
        <div className="row" style={{ marginBottom: 12 }}><select style={{ width: 'auto' }} value={b.id} onChange={(e) => setSel(Number(e.target.value))}>{budgets!.map((x) => <option key={x.id} value={x.id}>{x.name} · {x.fiscal_year_name}</option>)}</select>
          <span className={`badge ${b.state === 'approved' ? 'ok' : ''}`}>{b.state}</span>
          {b.state === 'draft' && can('planning.budget.manage') && <button className="sm" onClick={async () => { if (window.confirm(t('Approve and freeze this budget?', 'الموافقة على هذه الموازنة وتجميدها؟')) && await run(() => post(`/budgets/${b.id}/approve/`), t('Approved', 'تمت الموافقة'))) reload() }}>{t('Approve', 'موافقة')}</button>}</div>
        <Tabs tabs={[['report', t('Budget vs actual', 'الموازنة مقابل الفعلي')], ['edit', t('Budget lines', 'بنود الموازنة')]]} value={tab} onChange={setTab} />
        {tab === 'report' ? <BudgetReport budget={b} /> : <BudgetGrid budget={b} years={years || []} readOnly={b.state !== 'draft' || !can('planning.budget.manage')} />}
      </>}
    </>
  )
}

function BudgetReport({ budget }: any) {
  const { t } = useLang()
  const fy = useFetch<any[]>('/fiscal-years/').data?.find((y) => y.id === budget.fiscal_year)
  const [from, setFrom] = useState<string>('')
  const [to, setTo] = useState<string>('')
  const [costCenter, setCostCenter] = useState<number | null>(null)
  const [sector, setSector] = useState<number | null>(null)
  const { data, error } = useFetch<any>(`/budgets/${budget.id}/report/`,
    { date_from: from || undefined, date_to: to || undefined, cost_center: costCenter || undefined, sector: sector || undefined })
  return (
    <div className="card">
      {error && <div className="alert bad">{error}</div>}
      <div className="toolbar">
        <select value={from} onChange={(e) => setFrom(e.target.value)}><option value="">{t('From start of year', 'من بداية السنة')}</option>{fy?.periods.map((p: any) => <option key={p.id} value={p.start_date}>{t('From', 'من')} {p.name}</option>)}</select>
        <select value={to} onChange={(e) => setTo(e.target.value)}><option value="">{t('To end of year', 'إلى نهاية السنة')}</option>{fy?.periods.map((p: any) => <option key={p.id} value={p.end_date}>{t('To', 'إلى')} {p.name}</option>)}</select>
        <div style={{ width: 200 }}><CostCenterSelect value={costCenter} onChange={setCostCenter} allowEmpty placeholder={t('All cost centers', 'كل مراكز التكلفة')} /></div>
        <div style={{ width: 180 }}><SectorSelect value={sector} onChange={setSector} allowEmpty placeholder={t('All sectors', 'كل القطاعات')} /></div>
        {data && <><span style={{ flex: 1 }} /><span>{t('Income:', 'الدخل:')} {t('budget', 'الموازنة')} {money(data.income.budget)} / {t('actual', 'الفعلي')} {money(data.income.actual)}</span><span>{t('Expense:', 'المصروف:')} {t('budget', 'الموازنة')} {money(data.expense.budget)} / {t('actual', 'الفعلي')} {money(data.expense.actual)}</span></>}
      </div>
      <DataTable rows={data?.rows} cols={[{ key: 'code', title: t('Account', 'الحساب'), render: (r) => <><span className="mono">{r.code}</span> {r.name}</> },
        { key: 'budget', title: t('Budget', 'الموازنة'), num: true, render: (r) => money(r.budget) }, { key: 'actual', title: t('Actual', 'الفعلي'), num: true, render: (r) => money(r.actual) },
        { key: 'variance', title: t('Variance', 'الانحراف'), num: true, render: (r) => <span style={{ color: r.favourable ? 'var(--ok)' : 'var(--bad)' }}>{money(r.variance)}</span> },
        { key: 'variance_pct', title: '%', num: true, render: (r) => r.variance_pct ? `${r.variance_pct}%` : '—' }]} />
    </div>
  )
}

type BudgetRow = { account: number; cost_center: number | null; sector: number | null; periods: Record<number, string> }
const rowKey = (account: number, cc: number | null, sector: number | null) => `${account}|${cc ?? ''}|${sector ?? ''}`

function BudgetGrid({ budget, years, readOnly }: any) {
  const { t } = useLang()
  const fy = years.find((y: any) => y.id === budget.fiscal_year)
  const periods = fy?.periods || []
  const accounts = useOptions<any>('/accounts/', { active: true })
  const [rows, setRows] = useState<Record<string, BudgetRow>>({})
  const [add, setAdd] = useState<number | null>(null)
  const [addCC, setAddCC] = useState<number | null>(null)
  const [addSector, setAddSector] = useState<number | null>(null)
  const { run, busy } = useAction()
  useEffect(() => {
    get<any[]>(`/budgets/${budget.id}/lines/`).then((lines) => {
      const g: Record<string, BudgetRow> = {}
      lines.forEach((l) => {
        const k = rowKey(l.account, l.cost_center, l.sector)
        const row = g[k] ||= { account: l.account, cost_center: l.cost_center, sector: l.sector, periods: {} }
        row.periods[l.period] = String(num(l.amount))
      })
      setRows(g)
    })
  }, [budget.id])
  const accById = useMemo(() => Object.fromEntries(accounts.map((a) => [a.id, a])), [accounts])
  const save = () => run(() => put(`/budgets/${budget.id}/lines/`, { lines: Object.values(rows).flatMap((r) => Object.entries(r.periods).map(([p, v]) =>
    ({ account: r.account, cost_center: r.cost_center, sector: r.sector, period: Number(p), amount: v || '0' }))) }), t('Budget saved', 'تم حفظ الموازنة'))
  const fill = (k: string) => { const v = window.prompt(t('Amount per month:', 'المبلغ شهرياً:')); if (v) setRows({ ...rows, [k]: { ...rows[k], periods: Object.fromEntries(periods.map((p: any) => [p.id, v])) } }) }
  // Splitting an annual total evenly (e.g. 4,000,000 / 12) in floating point and rounding each
  // month to 2dp independently loses pennies off the total (333,333.33 × 12 = 3,999,999.96, or
  // worse with more decimals kept). Do the division in integer cents and dump the remainder into
  // the last period, so the twelve months always foot exactly back to the amount entered.
  const spread = (k: string) => {
    const v = window.prompt(t('Annual total — split evenly across the year, remainder in the last period:', 'الإجمالي السنوي — يُقسَّم بالتساوي على السنة، والباقي في الفترة الأخيرة:'))
    const total = v ? num(v) : 0
    if (!total || !periods.length) return
    const n = periods.length
    const totalCents = Math.round(total * 100)
    const base = Math.trunc(totalCents / n)
    const remainder = totalCents - base * n
    setRows({ ...rows, [k]: { ...rows[k], periods: Object.fromEntries(periods.map((p: any, i: number) =>
      [p.id, ((i === n - 1 ? base + remainder : base) / 100).toFixed(2)])) } })
  }
  const addRow = () => {
    if (!add) return
    const k = rowKey(add, addCC, addSector)
    setRows({ ...rows, [k]: rows[k] || { account: add, cost_center: addCC, sector: addSector, periods: {} } })
    setAdd(null); setAddCC(null); setAddSector(null)
  }
  return (
    <div className="card">
      {!readOnly && <div className="toolbar">
        <div style={{ width: 280 }}><AccountSelect value={add} onChange={setAdd} filter={(a) => ['income', 'expense'].includes(a.account_class)} placeholder={t('Add account…', 'إضافة حساب…')} /></div>
        <div style={{ width: 170 }}><CostCenterSelect value={addCC} onChange={setAddCC} allowEmpty placeholder={t('Cost center (optional)', 'مركز التكلفة (اختياري)')} /></div>
        <div style={{ width: 150 }}><SectorSelect value={addSector} onChange={setAddSector} allowEmpty placeholder={t('Sector (optional)', 'القطاع (اختياري)')} /></div>
        <button className="sm" disabled={!add} onClick={addRow}>{t('Add row', 'إضافة صف')}</button><span style={{ flex: 1 }} /><button className="primary" disabled={busy} onClick={save}>{t('Save budget', 'حفظ الموازنة')}</button></div>}
      <div className="table-wrap"><table className="data lines">
        <thead><tr><th>{t('Account', 'الحساب')}</th><th>{t('Cost center', 'مركز التكلفة')}</th><th>{t('Sector', 'القطاع')}</th>{periods.map((p: any) => <th key={p.id} className="num">{p.name.split(' ')[0]}</th>)}<th className="num">{t('Year', 'السنة')}</th><th /></tr></thead>
        <tbody>{Object.entries(rows).map(([k, r]) => (
          <tr key={k}><td style={{ whiteSpace: 'nowrap' }}>{accById[r.account] ? `${accById[r.account].code} ${accById[r.account].name}` : r.account}</td>
            <td>{readOnly ? <CostCenterSelect value={r.cost_center} onChange={() => {}} disabled allowEmpty /> : <CostCenterSelect value={r.cost_center} onChange={(cc) => { const nk = rowKey(r.account, cc, r.sector); const rest = { ...rows }; delete rest[k]; setRows({ ...rest, [nk]: { ...r, cost_center: cc } }) }} allowEmpty />}</td>
            <td>{readOnly ? <SectorSelect value={r.sector} onChange={() => {}} disabled allowEmpty /> : <SectorSelect value={r.sector} onChange={(s) => { const nk = rowKey(r.account, r.cost_center, s); const rest = { ...rows }; delete rest[k]; setRows({ ...rest, [nk]: { ...r, sector: s } }) }} allowEmpty />}</td>
            {periods.map((p: any) => <td key={p.id}><input className="num" style={{ width: 90 }} disabled={readOnly} value={r.periods[p.id] ?? ''} onChange={(e) => setRows({ ...rows, [k]: { ...r, periods: { ...r.periods, [p.id]: e.target.value } } })} /></td>)}
            <td className="num"><b>{money(Object.values(r.periods).reduce((s, v) => s + num(v), 0))}</b></td>
            <td>{!readOnly && <><button className="sm ghost" onClick={() => fill(k)}>{t('Fill', 'تعبئة')}</button><button className="sm ghost" onClick={() => spread(k)}>{t('Spread', 'توزيع')}</button></>}</td></tr>))}</tbody>
      </table></div>
    </div>
  )
}

export function Recurring() {
  const { can } = useAuth()
  const { t } = useLang()
  const { data, error, reload } = useFetch<any[]>('/recurring-entries/')
  const [edit, setEdit] = useState<any>(null)
  const { run } = useAction()
  return (
    <>
      <PageHead title={t('Recurring Entries', 'القيود المتكررة') + ' — القيود المتكررة'} sub={t('Rent, amortisation of prepayments, standing accruals. Generated automatically every day by the scheduler, or on demand.', 'الإيجار، إطفاء المصروفات المقدمة، المستحقات الدائمة. تُنشأ تلقائياً كل يوم بواسطة المُجدوِل، أو عند الطلب.')}
        actions={can('planning.recurring.manage') && <><button onClick={async () => { const r = await run(() => post('/recurring-entries/run-due/', {})); if (r) { alert(r.created.length ? `${t('Created:', 'تم إنشاء:')} ${r.created.join(', ')}` : t('Nothing due.', 'لا يوجد ما يستحق.')); reload() } }}>{t('Generate due now', 'إنشاء المستحق الآن')}</button>
          <button className="primary" onClick={() => setEdit({ name: '', journal: null, narration: '', frequency: 'monthly', next_date: today(), end_date: null, auto_post: false, auto_reverse_days: null, active: true, lines: [{ account: null, debit: '', credit: '' }, { account: null, debit: '', credit: '' }] })}>+ {t('New template', 'قالب جديد')}</button></>} />
      {error && <div className="alert bad">{error}</div>}
      <div className="card"><DataTable rows={data} onRow={setEdit} cols={[{ key: 'name', title: t('Name', 'الاسم') }, { key: 'journal_code', title: t('Journal', 'اليومية') }, { key: 'frequency', title: t('Frequency', 'التكرار') },
        { key: 'next_date', title: t('Next', 'التالي'), render: (r) => fmtDate(r.next_date) }, { key: 'end_date', title: t('Until', 'حتى'), render: (r) => fmtDate(r.end_date) },
        { key: 'amount', title: t('Amount', 'المبلغ'), num: true, render: (r) => money(r.lines.reduce((s: number, l: any) => s + num(l.debit), 0)) },
        { key: 'auto_post', title: t('Mode', 'الوضع'), render: (r) => <>{r.auto_post ? t('Auto-post', 'ترحيل تلقائي') : t('Draft', 'مسودة')}{r.auto_reverse_days ? ` · ${t(`reverses after ${r.auto_reverse_days}d`, `يُعكس بعد ${r.auto_reverse_days} يوم`)}` : ''}</> },
        { key: 'active', title: '', render: (r) => r.active ? <span className="badge ok">{t('active', 'نشط')}</span> : <span className="badge">{t('ended', 'منتهٍ')}</span> }]} /></div>
      {edit && <RecurringForm initial={edit} onClose={() => { setEdit(null); reload() }} />}
    </>
  )
}

function RecurringForm({ initial, onClose }: any) {
  const { t } = useLang()
  const [f, setF] = useState<any>(initial)
  const { run, busy } = useAction()
  const setL = (i: number, p: any) => setF({ ...f, lines: f.lines.map((l: any, j: number) => (j === i ? { ...l, ...p } : l)) })
  const d = f.lines.reduce((s: number, l: any) => s + num(l.debit), 0), c = f.lines.reduce((s: number, l: any) => s + num(l.credit), 0)
  const save = async () => { const { id, journal_code, last_entry_number, last_entry, ...b } = f; void journal_code; void last_entry_number; void last_entry; if (await run(() => (id ? patch(`/recurring-entries/${id}/`, b) : post('/recurring-entries/', b)), t('Saved', 'تم الحفظ'))) onClose() }
  return (
    <Modal wide title={f.id ? f.name : t('New recurring entry', 'قيد متكرر جديد')} onClose={onClose} footer={<button className="primary" disabled={busy || d !== c || !d} onClick={save}>{t('Save', 'حفظ')}</button>}>
      <div className="grid form"><Field label={t('Name', 'الاسم')}><input value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></Field>
        <Field label={t('Journal', 'اليومية')}><JournalSelect types={['general', 'bank', 'cash']} value={f.journal} onChange={(v) => setF({ ...f, journal: v })} /></Field>
        <Field label={t('Frequency', 'التكرار')}><select value={f.frequency} onChange={(e) => setF({ ...f, frequency: e.target.value })}><option value="monthly">{t('Monthly', 'شهري')}</option><option value="quarterly">{t('Quarterly', 'ربع سنوي')}</option><option value="yearly">{t('Yearly', 'سنوي')}</option></select></Field>
        <Field label={t('Next date', 'التاريخ التالي')}><input type="date" value={f.next_date} onChange={(e) => setF({ ...f, next_date: e.target.value })} /></Field>
        <Field label={t('End date (optional)', 'تاريخ الانتهاء (اختياري)')}><input type="date" value={f.end_date || ''} onChange={(e) => setF({ ...f, end_date: e.target.value || null })} /></Field>
        <Field label={t('Auto-reverse after (days)', 'عكس تلقائي بعد (أيام)')} hint={t('For accruals; empty = no reversal', 'للمستحقات؛ فارغ = بدون عكس')}><input className="num" value={f.auto_reverse_days ?? ''} onChange={(e) => setF({ ...f, auto_reverse_days: e.target.value ? Number(e.target.value) : null })} /></Field></div>
      <Field label={t('Narration', 'البيان')}><input value={f.narration} onChange={(e) => setF({ ...f, narration: e.target.value })} /></Field>
      <label className="check"><input type="checkbox" checked={f.auto_post} onChange={(e) => setF({ ...f, auto_post: e.target.checked })} />{t('Post automatically (otherwise drafts are created for review)', 'ترحيل تلقائي (وإلا تُنشأ مسودات للمراجعة)')}</label>
      <label className="check"><input type="checkbox" checked={f.active} onChange={(e) => setF({ ...f, active: e.target.checked })} />{t('Active', 'نشط')}</label>
      <table className="data lines"><thead><tr><th>{t('Account', 'الحساب')}</th><th>{t('Description', 'الوصف')}</th><th className="num">{t('Debit', 'مدين')}</th><th className="num">{t('Credit', 'دائن')}</th><th /></tr></thead>
        <tbody>{f.lines.map((l: any, i: number) => <tr key={i}><td><AccountSelect value={l.account} onChange={(v) => setL(i, { account: v })} /></td><td><input value={l.description || ''} onChange={(e) => setL(i, { description: e.target.value })} /></td>
          <td><input className="num" value={l.debit || ''} onChange={(e) => setL(i, { debit: e.target.value, credit: '' })} /></td><td><input className="num" value={l.credit || ''} onChange={(e) => setL(i, { credit: e.target.value, debit: '' })} /></td>
          <td>{f.lines.length > 2 && <button className="sm ghost" onClick={() => setF({ ...f, lines: f.lines.filter((_: any, j: number) => j !== i) })}>✕</button>}</td></tr>)}</tbody></table>
      <div className="balance-bar"><button className="sm" style={{ marginInlineEnd: 'auto' }} onClick={() => setF({ ...f, lines: [...f.lines, { account: null, debit: '', credit: '' }] })}>+ {t('Line', 'سطر')}</button>
        <span>{t('Debit', 'مدين')} {money(d)}</span><span>{t('Credit', 'دائن')} {money(c)}</span><span className={d === c && d ? 'ok' : 'bad'}>{d === c && d ? `✓ ${t('Balanced', 'متوازن')}` : t('Not balanced', 'غير متوازن')}</span></div>
    </Modal>
  )
}
