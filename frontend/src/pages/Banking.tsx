import { useState } from 'react'
import { AccountSelect, JournalSelect, PartnerSelect } from '../components/pickers'
import { DataTable, Field, Modal, PageHead, Tabs, useAction } from '../components/ui'
import { get, post } from '../lib/api'
import { useAuth } from '../lib/auth'
import { fmtDate, money, num, today } from '../lib/format'
import { useFetch, useOptions } from '../lib/hooks'
import { useLang } from '../lib/i18n'

export default function Banking() {
  const { can } = useAuth()
  const { t } = useLang()
  const [tab, setTab] = useState('statements')
  const { data, error, reload } = useFetch<any>('/bank-statements/')
  const [open, setOpen] = useState<any>(null)
  const [imp, setImp] = useState(false)
  return (
    <>
      <PageHead title="Bank Reconciliation — التسوية البنكية" sub={t('Import the bank statement, match each line to the books, post bank charges, and prove the balances agree.',
                                                                      'استورد كشف الحساب البنكي، طابق كل سطر مع الدفاتر، رحّل المصاريف البنكية، وأثبت تطابق الأرصدة.')}
        actions={can('banking.statement.manage') && <button className="primary" onClick={() => setImp(true)}>{t('Import statement', 'استيراد كشف حساب')}</button>} />
      {error && <div className="alert bad">{error}</div>}
      <Tabs tabs={[['statements', t('Statements', 'كشوف الحساب')], ['report', t('Reconciliation statement', 'مذكرة التسوية')]]} value={tab} onChange={setTab} />
      {tab === 'statements' ? <div className="card"><DataTable rows={data?.results} onRow={setOpen} empty={t('No statements imported yet.', 'لم تُستورد كشوف حساب بعد.')} cols={[
        { key: 'journal_code', title: t('Bank', 'البنك') }, { key: 'reference', title: t('Reference', 'المرجع') },
        { key: 'period', title: t('Period', 'الفترة'), render: (r) => `${fmtDate(r.date_from)} – ${fmtDate(r.date_to)}` },
        { key: 'opening_balance', title: t('Opening', 'الافتتاحي'), num: true, render: (r) => money(r.opening_balance) },
        { key: 'closing_balance', title: t('Closing', 'الختامي'), num: true, render: (r) => money(r.closing_balance) },
        { key: 'unmatched', title: t('Unmatched', 'غير مطابق'), num: true, render: (r) => r.unmatched ? <span className="badge warn">{r.unmatched}</span> : '✓' },
        { key: 'state', title: t('State', 'الحالة'), render: (r) => <span className={`badge ${r.state === 'reconciled' ? 'ok' : 'warn'}`}>{r.state}</span> }]} /></div>
        : <ReconReport />}
      {imp && <ImportDialog onClose={() => setImp(false)} onDone={(st: any) => { setImp(false); reload(); setOpen(st) }} />}
      {open && <StatementView id={open.id} onClose={() => { setOpen(null); reload() }} />}
    </>
  )
}

function ImportDialog({ onClose, onDone }: any) {
  const { t } = useLang()
  const [f, setF] = useState<any>({ journal: null, opening_balance: '', closing_balance: '', reference: '', csv: '' })
  const { run, busy } = useAction()
  const go = async () => { const r = await run(() => post('/bank-statements/import/', f), t('Statement imported', 'تم استيراد الكشف')); if (r) { await run(() => post(`/bank-statements/${r.id}/auto-match/`)); onDone(r) } }
  return (
    <Modal wide title={t('Import bank statement', 'استيراد كشف حساب بنكي')} onClose={onClose} footer={<><button onClick={onClose}>{t('Cancel', 'إلغاء')}</button><button className="primary" disabled={busy || !f.journal || !f.csv} onClick={go}>{t('Import & auto-match', 'استيراد ومطابقة تلقائية')}</button></>}>
      <div className="grid form">
        <Field label={t('Bank journal', 'دفتر البنك')}><JournalSelect types={['bank']} value={f.journal} onChange={(v) => setF({ ...f, journal: v })} /></Field>
        <Field label={t('Statement reference', 'مرجع الكشف')}><input value={f.reference} onChange={(e) => setF({ ...f, reference: e.target.value })} /></Field>
        <Field label={t('Opening balance (per bank)', 'الرصيد الافتتاحي (حسب البنك)')}><input className="num" value={f.opening_balance} onChange={(e) => setF({ ...f, opening_balance: e.target.value })} /></Field>
        <Field label={t('Closing balance (per bank)', 'الرصيد الختامي (حسب البنك)')}><input className="num" value={f.closing_balance} onChange={(e) => setF({ ...f, closing_balance: e.target.value })} /></Field>
      </div>
      <Field label={t('CSV file', 'ملف CSV')} hint={t("Columns: date, description, reference and either amount (signed) or debit/credit (bank's view). Dates YYYY-MM-DD or DD/MM/YYYY.",
                                                        'الأعمدة: التاريخ، الوصف، المرجع، وإما المبلغ (بعلامة) أو مدين/دائن (منظور البنك). التواريخ بصيغة YYYY-MM-DD أو DD/MM/YYYY.')}>
        <input type="file" accept=".csv,.txt" onChange={async (e) => { const file = e.target.files?.[0]; if (file) setF({ ...f, csv: await file.text() }) }} />
      </Field>
      {f.csv && <pre className="mono" style={{ maxHeight: 160, overflow: 'auto', background: 'var(--surface-2)', padding: 8, borderRadius: 6 }}>{f.csv.split('\n').slice(0, 8).join('\n')}</pre>}
    </Modal>
  )
}

function StatementView({ id, onClose }: { id: number; onClose: () => void }) {
  const { can } = useAuth()
  const { t } = useLang()
  const { data: st, setData, reload } = useFetch<any>(`/bank-statements/${id}/`)
  const [cands, setCands] = useState<any[] | null>(null)
  const [line, setLine] = useState<any>(null)
  const [mode, setMode] = useState<'match' | 'entry' | null>(null)
  const [entry, setEntry] = useState<any>({ account: null, partner: null, description: '' })
  const { run } = useAction()
  const edit = can('banking.statement.manage') && st?.state === 'open'
  const openMatch = async (l: any) => { setLine(l); setMode('match'); setCands(await get(`/bank-statements/${id}/candidates/`)) }
  const doMatch = async (jl: number) => { const r = await run(() => post(`/bank-statements/${id}/match/`, { line: line.id, journal_line: jl }), t('Matched', 'تمت المطابقة')); if (r) { setData(r); setMode(null) } }
  const doEntry = async () => { const r = await run(() => post(`/bank-statements/${id}/create-entry/`, { line: line.id, ...entry }), t('Entry posted and matched', 'تم ترحيل القيد ومطابقته')); if (r) { setData(r); setMode(null) } }
  if (!st) return null
  return (
    <Modal wide title={t(`${st.journal_code} statement ${fmtDate(st.date_from)} – ${fmtDate(st.date_to)}`, `كشف ${st.journal_code} ${fmtDate(st.date_from)} – ${fmtDate(st.date_to)}`)} onClose={onClose}
      footer={edit && <><button onClick={async () => { const r = await run(() => post(`/bank-statements/${id}/auto-match/`)); if (r) setData(r.statement) }}>{t('Auto-match', 'مطابقة تلقائية')}</button>
        <button className="primary" disabled={st.unmatched > 0} onClick={async () => { if (await run(() => post(`/bank-statements/${id}/close/`), t('Statement reconciled', 'تمت تسوية الكشف'))) reload() }}>{t('Mark reconciled', 'وضع علامة مُسوّى')}</button></>}>
      <div className="row"><span>{t('Opening', 'الافتتاحي')} <b>{money(st.opening_balance)}</b></span><span>{t('Closing', 'الختامي')} <b>{money(st.closing_balance)}</b></span><span style={{ flex: 1 }} /><span className={`badge ${st.unmatched ? 'warn' : 'ok'}`}>{st.unmatched ? t(`${st.unmatched} to match`, `${st.unmatched} بانتظار المطابقة`) : t('All matched', 'الكل مطابَق')}</span></div>
      <DataTable rows={st.lines} cols={[
        { key: 'date', title: t('Date', 'التاريخ'), render: (l) => fmtDate(l.date) }, { key: 'description', title: t('Description', 'الوصف') }, { key: 'reference', title: t('Ref', 'المرجع') },
        { key: 'amount', title: t('Amount', 'المبلغ'), num: true, render: (l) => <span style={{ color: num(l.amount) < 0 ? 'var(--bad)' : undefined }}>{money(l.amount)}</span> },
        { key: 'm', title: t('Matched to', 'مطابَق مع'), render: (l) => l.matched_entry ? <span className="badge ok">{l.matched_entry} · {l.matched_by}</span> : <span className="badge warn">{t('unmatched', 'غير مطابَق')}</span> },
        { key: 'a', title: '', render: (l) => edit && (l.matched_line ? <button className="sm ghost" onClick={async () => { const r = await run(() => post(`/bank-statements/${id}/unmatch/`, { line: l.id })); if (r) setData(r) }}>{t('Unmatch', 'إلغاء المطابقة')}</button>
          : <div className="row"><button className="sm" onClick={() => openMatch(l)}>{t('Match…', 'مطابقة…')}</button><button className="sm" onClick={() => { setLine(l); setMode('entry'); setEntry({ account: null, partner: null, description: l.description }) }}>{t('Create entry', 'إنشاء قيد')}</button></div>) }]} />
      {mode === 'match' && <Modal wide title={t(`Match ${money(line.amount)} — ${line.description}`, `مطابقة ${money(line.amount)} — ${line.description}`)} onClose={() => setMode(null)}>
        <DataTable rows={cands?.filter((c) => Math.abs(num(c.amount) - num(line.amount)) < 0.005)} empty={t('No unmatched book entry with this exact amount. Post the missing receipt/payment, or create an entry for bank charges.',
                                                                                                             'لا يوجد قيد دفتري غير مطابَق بهذا المبلغ تمامًا. رحّل الإيصال/الدفعة المفقودة، أو أنشئ قيدًا للمصاريف البنكية.')}
          cols={[{ key: 'date', title: t('Date', 'التاريخ'), render: (c) => fmtDate(c.date) }, { key: 'number', title: t('Entry', 'القيد') }, { key: 'reference', title: t('Reference', 'المرجع') }, { key: 'partner', title: t('Partner', 'الطرف') }, { key: 'amount', title: t('Amount', 'المبلغ'), num: true, render: (c) => money(c.amount) }, { key: 'x', title: '', render: (c) => <button className="sm primary" onClick={() => doMatch(c.id)}>{t('Match', 'مطابقة')}</button> }]} />
      </Modal>}
      {mode === 'entry' && <Modal title={t('Post entry for statement line', 'ترحيل قيد لسطر الكشف')} onClose={() => setMode(null)} footer={<button className="primary" disabled={!entry.account} onClick={doEntry}>{t('Post & match', 'ترحيل ومطابقة')}</button>}>
        <div className="muted">{fmtDate(line.date)} · {line.description} · <b>{money(line.amount)}</b></div>
        <Field label={t('Counter account', 'الحساب المقابل')} hint={t('e.g. Bank charges, Interest income, or a receivable/payable for direct debits', 'مثل المصاريف البنكية، إيرادات الفوائد، أو ذمة مدينة/دائنة للخصم المباشر')}><AccountSelect value={entry.account} onChange={(v) => setEntry({ ...entry, account: v })} /></Field>
        <Field label={t('Partner (only for receivable/payable)', 'الطرف (فقط للذمم المدينة/الدائنة)')}><PartnerSelect allowEmpty value={entry.partner} onChange={(v) => setEntry({ ...entry, partner: v })} /></Field>
        <Field label={t('Description', 'الوصف')}><input value={entry.description} onChange={(e) => setEntry({ ...entry, description: e.target.value })} /></Field>
      </Modal>}
    </Modal>
  )
}

function ReconReport() {
  const { t } = useLang()
  const journals = useOptions<any>('/journals/', { type: 'bank' })
  const [j, setJ] = useState<number | null>(null)
  const [asOf, setAsOf] = useState(today())
  const jid = j ?? journals[0]?.id
  const { data: r } = useFetch<any>(jid ? '/bank-statements/reconciliation/' : null, { journal: jid, as_of: asOf })
  const rows = (items: any[]) => <DataTable rows={items} empty={t('None.', 'لا يوجد.')} cols={[{ key: 'date', title: t('Date', 'التاريخ'), render: (x) => fmtDate(x.date) }, { key: 'number', title: t('Entry', 'القيد') }, { key: 'partner', title: t('Partner', 'الطرف') }, { key: 'description', title: t('Description', 'الوصف') }, { key: 'amount', title: t('Amount', 'المبلغ'), num: true, render: (x) => money(x.amount) }]} />
  return (
    <div className="card">
      <div className="toolbar"><JournalSelect types={['bank']} value={jid} onChange={setJ} /><label className="row">{t('As of', 'بتاريخ')} <input type="date" value={asOf} onChange={(e) => setAsOf(e.target.value)} /></label><span style={{ flex: 1 }} /><button onClick={() => window.print()}>{t('Print', 'طباعة')}</button></div>
      {r && <div className="card-body stack">
        <div className="row"><h2>{r.account}</h2><span className={`badge ${r.reconciled ? 'ok' : 'bad'}`}>{r.reconciled ? t('✓ Reconciled', '✓ مُسوّى') : t(`✗ Difference ${money(r.difference)}`, `✗ الفرق ${money(r.difference)}`)}</span>
          {r.start_agrees === false && <span className="badge warn">{t(`First statement opening (${money(r.first_statement_opening)}) ≠ books at start (${money(r.book_balance_at_start)})`, `افتتاحي أول كشف (${money(r.first_statement_opening)}) ≠ الدفاتر في البداية (${money(r.book_balance_at_start)})`)}</span>}</div>
        <table className="data"><tbody>
          <tr><td>{t('Balance per bank statement', 'الرصيد حسب كشف الحساب البنكي')} {r.statement_date && `(${fmtDate(r.statement_date)})`}</td><td className="num"><b>{money(r.balance_per_bank)}</b></td></tr>
          <tr><td>{t('Add: deposits in transit (in books, not yet on statement)', 'إضافة: ودائع في الطريق (في الدفاتر، ولم تظهر بالكشف بعد)')}</td><td className="num">{money(r.outstanding_receipts_total)}</td></tr>
          <tr><td>{t('Less: outstanding payments / unpresented cheques', 'خصم: دفعات معلّقة / شيكات غير مقدَّمة')}</td><td className="num">({money(r.outstanding_payments_total)})</td></tr>
          <tr className="group"><td>{t('Adjusted bank balance', 'الرصيد البنكي المعدَّل')}</td><td className="num">{money(r.adjusted_bank_balance)}</td></tr>
          <tr><td>{t('Balance per books', 'الرصيد حسب الدفاتر')}</td><td className="num"><b>{money(r.balance_per_books)}</b></td></tr>
          <tr><td>{t('Add/(less): statement items not yet booked', 'إضافة/(خصم): عناصر الكشف التي لم تُسجَّل بعد')}</td><td className="num">{money(r.statement_items_not_in_books)}</td></tr>
          <tr className="group"><td>{t('Adjusted book balance', 'الرصيد الدفتري المعدَّل')}</td><td className="num">{money(r.adjusted_book_balance)}</td></tr>
        </tbody></table>
        <h3>{t('Deposits in transit', 'ودائع في الطريق')}</h3>{rows(r.outstanding_receipts)}
        <h3>{t('Outstanding payments', 'دفعات معلّقة')}</h3>{rows(r.outstanding_payments)}
      </div>}
    </div>
  )
}
