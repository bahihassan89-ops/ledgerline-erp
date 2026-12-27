import { useEffect, useState } from 'react'
import { CurrencySelect, JournalSelect, PartnerSelect, SalesRepSelect, SimpleSelect } from '../components/pickers'
import { DataTable, Export, Field, Modal, PageHead, StateBadge, useAction } from '../components/ui'
import { list, patch, post } from '../lib/api'
import { useAuth } from '../lib/auth'
import { fmtDate, money, num, today } from '../lib/format'
import { useFetch } from '../lib/hooks'
import { useLang } from '../lib/i18n'

const METHOD_AR: Record<string, string> = { transfer: 'حوالة بنكية', cash: 'نقدي', cheque: 'شيك' }
const CHEQUE_STATE_AR: Record<string, string> = { in_hand: 'في الحيازة', deposited: 'مودع', issued: 'صادر', cleared: 'محصل', endorsed: 'مظهّر', bounced: 'مرتجع' }
const GUARANTEE_STATE_AR: Record<string, string> = { held: 'محتفظ به', returned: 'مرتجع', forfeited: 'مصادر' }

export default function Payments({ direction }: { direction: 'inbound' | 'outbound' }) {
  const inbound = direction === 'inbound'
  const { can } = useAuth()
  const { t, lang } = useLang()
  const [search, setSearch] = useState('')
  const { data, error, reload } = useFetch<any>('/payments/', { direction, search, page_size: 100 })
  const [open, setOpen] = useState<any>(null)
  return (
    <>
      <PageHead title={inbound ? t('Customer Receipts', 'مقبوضات العملاء') : t('Vendor Payments', 'مدفوعات الموردين')} sub={inbound ? t('Money received from customers, applied to their invoices.', 'أموال مستلمة من العملاء، تُطبّق على فواتيرهم.') : t('Money paid to vendors, applied to their bills.', 'أموال مدفوعة للموردين، تُطبّق على فواتيرهم.')}
        actions={can('billing.payment.create') && <button className="primary" onClick={() => setOpen({})}>+ {inbound ? t('New receipt', 'مقبوض جديد') : t('New payment', 'دفعة جديدة')}</button>} />
      {error && <div className="alert bad">{error}</div>}
      <div className="card">
        <div className="toolbar"><input placeholder={t('Search…', 'بحث…')} value={search} onChange={(e) => setSearch(e.target.value)} /></div>
        <DataTable rows={data?.results} onRow={setOpen} cols={[
          { key: 'number', title: t('Number', 'الرقم'), render: (r) => <span className="mono">{r.number || `${t('Draft', 'مسودة')} #${r.id}`}</span> },
          { key: 'date', title: t('Date', 'التاريخ'), render: (r) => fmtDate(r.date) },
          { key: 'partner_name', title: inbound ? t('Customer', 'العميل') : t('Vendor', 'المورد') },
          { key: 'journal_code', title: t('Journal', 'اليومية') },
          { key: 'reference', title: t('Reference', 'المرجع') },
          { key: 'amount', title: t('Amount', 'المبلغ'), num: true, render: (r) => money(r.amount, r.currency) },
          { key: 'amount_unallocated', title: t('Unapplied', 'غير مطبّق'), num: true, render: (r) => r.state === 'posted' && num(r.amount_unallocated) ? <b>{money(r.amount_unallocated)}</b> : '—' },
          { key: 'method', title: t('Method', 'الطريقة'), render: (r) => r.method === 'cheque' ? <span className="badge">{t('Cheque', 'شيك')} {r.cheque_number} · {lang === 'ar' ? (CHEQUE_STATE_AR[r.cheque_state] ?? r.cheque_state?.replace('_', ' ')) : r.cheque_state?.replace('_', ' ')}</span> : (lang === 'ar' ? (METHOD_AR[r.method] ?? r.method) : r.method) },
          { key: 'state', title: t('State', 'الحالة'), render: (r) => <StateBadge state={r.state} /> },
        ]} />
      </div>
      {open && <PaymentEditor direction={direction} pay={open.id ? open : null} onClose={() => setOpen(null)} onChanged={reload} />}
    </>
  )
}

function PaymentEditor({ direction, pay, onClose, onChanged }: any) {
  const inbound = direction === 'inbound'
  const { company, can } = useAuth()
  const { t } = useLang()
  const [p, setP] = useState<any>(pay)
  const [f, setF] = useState<any>(() => ({ partner: p?.partner ?? null, journal: p?.journal ?? null, date: p?.date ?? today(), amount: p ? String(num(p.amount)) : '', currency: p?.currency ?? company?.base_currency, reference: p?.reference ?? '', memo: p?.memo ?? '', sales_rep: p?.sales_rep ?? null, method: p?.method ?? 'transfer', cheque_number: p?.cheque_number ?? '', cheque_bank: p?.cheque_bank ?? '', cheque_due_date: p?.cheque_due_date ?? null }))
  const [open, setOpen] = useState<any[]>([])
  const [alloc, setAlloc] = useState<Record<number, string>>({})
  const { run, busy } = useAction()
  const editable = !p || p.state === 'draft'
  const canAllocate = editable || (p?.state === 'posted' && num(p.amount_unallocated) > 0)

  useEffect(() => {
    // Resetting the allocation list when the partner is cleared, mirroring the fetch below
    // that repopulates it once a partner is chosen again — not a cascading-render pattern.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    if (!f.partner) { setOpen([]); return }
    const base = inbound ? '/invoices/' : '/bills/'
    list(base, { partner: f.partner, state: 'posted', move_type: inbound ? 'out_invoice' : 'in_invoice' })
      .then((xs) => setOpen(xs.filter((x) => num(x.amount_residual) > 0 && x.currency === f.currency)))
  }, [f.partner, f.currency, inbound, p?.state])

  const allocTotal = Object.values(alloc).reduce((s, v) => s + num(v), 0)
  const available = editable ? num(f.amount) : num(p?.amount_unallocated)
  const autoFill = () => {
    let left = available; const a: Record<number, string> = {}
    for (const inv of [...open].sort((x, y) => (x.due_date || '').localeCompare(y.due_date || ''))) {
      if (left <= 0) break
      const take = Math.min(left, num(inv.amount_residual)); a[inv.id] = take.toFixed(2); left -= take
    }
    setAlloc(a)
  }
  const allocations = () => Object.entries(alloc).filter(([, v]) => num(v) > 0).map(([invoice, amount]) => ({ invoice: Number(invoice), amount }))
  const saveAndPost = async () => {
    const body = { ...f, direction }
    const draft = p || await run(() => post('/payments/', body))
    if (!draft) return
    const r = await run(() => post(`/payments/${draft.id}/post/`, { allocations: allocations() }), t('Payment posted', 'تم ترحيل الدفعة'))
    if (r) { setP(r); setAlloc({}); onChanged() }
  }
  const applyMore = async () => {
    const r = await run(() => post(`/payments/${p.id}/allocate/`, { allocations: allocations() }), t('Applied', 'تم التطبيق'))
    if (r) { setP(r); setAlloc({}); onChanged() }
  }
  return (
    <Modal wide onClose={onClose} title={<>{p?.number || (inbound ? t('New customer receipt', 'مقبوض عميل جديد') : t('New vendor payment', 'دفعة مورد جديدة'))} {p && <StateBadge state={p.state} />}</>}
      footer={<>
        {p?.state === 'posted' && !p.allocations.length && can('billing.payment.post') && <button className="danger" onClick={async () => { const reason = window.prompt(t('Reason for cancelling?', 'سبب الإلغاء؟')); if (reason) { const r = await run(() => post(`/payments/${p.id}/cancel/`, { reason }), t('Cancelled', 'تم الإلغاء')); if (r) { setP(r); onChanged() } } }}>{t('Cancel payment', 'إلغاء الدفعة')}</button>}
        <span style={{ flex: 1 }} />
        {editable && can('billing.payment.post') && <button className="primary" disabled={busy || !f.partner || !f.journal || !num(f.amount) || allocTotal > available + 1e-9} onClick={saveAndPost}>{t('Post', 'ترحيل')} {allocTotal ? t('& apply', 'والتطبيق') : ''}</button>}
        {!editable && canAllocate && allocTotal > 0 && <button className="primary" disabled={busy || allocTotal > available + 1e-9} onClick={applyMore}>{t('Apply to invoices', 'تطبيق على الفواتير')}</button>}
      </>}>
      <div className="grid form">
        <Field label={inbound ? t('Customer', 'العميل') : t('Vendor', 'المورد')}><PartnerSelect kind={inbound ? 'customer' : 'vendor'} value={f.partner} onChange={(v) => setF({ ...f, partner: v })} disabled={!editable} /></Field>
        <Field label={t('Bank / cash journal', 'يومية بنك / نقدية')}><JournalSelect types={['bank', 'cash']} value={f.journal} onChange={(v) => setF({ ...f, journal: v })} disabled={!editable} /></Field>
        <Field label={t('Date', 'التاريخ')}><input type="date" value={f.date} onChange={(e) => setF({ ...f, date: e.target.value })} disabled={!editable} /></Field>
        <Field label={t('Amount', 'المبلغ')}><input className="num" value={f.amount} onChange={(e) => setF({ ...f, amount: e.target.value })} disabled={!editable} /></Field>
        <Field label={t('Currency', 'العملة')}><CurrencySelect value={f.currency} onChange={(v) => setF({ ...f, currency: v })} disabled={!editable} /></Field>
        <Field label={t('Bank reference', 'مرجع البنك')}><input value={f.reference} onChange={(e) => setF({ ...f, reference: e.target.value })} disabled={!editable} /></Field>
        {inbound && <Field label={t('Sales representative', 'مندوب المبيعات')}><SalesRepSelect value={f.sales_rep} onChange={(v) => setF({ ...f, sales_rep: v })} disabled={!editable} allowEmpty /></Field>}
        <Field label={t('Method', 'الطريقة')}><select value={f.method} onChange={(e) => setF({ ...f, method: e.target.value })} disabled={!editable}><option value="transfer">{t('Bank transfer', 'حوالة بنكية')}</option><option value="cash">{t('Cash', 'نقدي')}</option><option value="cheque">{t('Cheque', 'شيك')}</option></select></Field>
        {f.method === 'cheque' && <>
          <Field label={t('Cheque number', 'رقم الشيك')}><input value={f.cheque_number} onChange={(e) => setF({ ...f, cheque_number: e.target.value })} disabled={!editable} /></Field>
          <Field label={t('Drawee bank', 'البنك المسحوب عليه')}><input value={f.cheque_bank} onChange={(e) => setF({ ...f, cheque_bank: e.target.value })} disabled={!editable} /></Field>
          <Field label={t('Cheque due date', 'تاريخ استحقاق الشيك')}><input type="date" value={f.cheque_due_date || ''} onChange={(e) => setF({ ...f, cheque_due_date: e.target.value || null })} disabled={!editable} /></Field>
        </>}
      </div>
      {f.method === 'cheque' && <div className="alert info">{inbound ? t('The cheque is held in Notes Receivable (أوراق القبض) until the bank collects it.', 'يُحتفظ بالشيك ضمن أوراق القبض حتى يُحصّله البنك.') : t('The cheque sits in Notes Payable (أوراق الدفع) until the bank pays it.', 'يبقى الشيك ضمن أوراق الدفع حتى يدفعه البنك.')} {p?.cheque_state && <>{t('Current status:', 'الحالة الحالية:')} <b>{CHEQUE_STATE_AR[p.cheque_state] ?? p.cheque_state.replace('_', ' ')}</b>.</>}</div>}
      {p?.allocations?.length > 0 && <div className="card"><div className="card-head"><h3>{t('Applied to', 'مطبّق على')}</h3></div>
        <DataTable rows={p.allocations} cols={[{ key: 'invoice_number', title: t('Document', 'المستند') }, { key: 'date', title: t('Date', 'التاريخ'), render: (a) => fmtDate(a.date) }, { key: 'fx_entry_number', title: t('FX entry', 'قيد الصرف'), render: (a) => a.fx_entry_number || '—' }, { key: 'amount', title: t('Amount', 'المبلغ'), num: true, render: (a) => money(a.amount) },
          { key: 'x', title: '', render: (a) => can('billing.payment.post') && <button className="sm ghost" onClick={async () => { if (window.confirm(t('Remove this allocation?', 'إزالة هذا التطبيق؟'))) { const r = await run(() => post(`/payments/${p.id}/unallocate/`, { allocation: a.id }), t('Allocation removed', 'تمت إزالة التطبيق')); if (r) { setP(r); onChanged() } } }}>{t('Remove', 'إزالة')}</button> }]} /></div>}
      {canAllocate && f.partner && <div className="card">
        <div className="card-head"><h3>{inbound ? t('Open invoices', 'الفواتير المفتوحة') : t('Open bills', 'الفواتير المفتوحة')}</h3><span style={{ flex: 1 }} /><span className="muted">{t('Available', 'المتاح')} {money(available)} · {t('Applying', 'يتم تطبيق')} {money(allocTotal)}</span><button className="sm" onClick={autoFill}>{t('Auto-apply oldest first', 'تطبيق تلقائي للأقدم أولاً')}</button></div>
        <DataTable rows={open} empty={t('No open documents in this currency.', 'لا توجد مستندات مفتوحة بهذه العملة.')} cols={[
          { key: 'number', title: t('Number', 'الرقم') }, { key: 'date', title: t('Date', 'التاريخ'), render: (r) => fmtDate(r.date) }, { key: 'due_date', title: t('Due', 'الاستحقاق'), render: (r) => fmtDate(r.due_date) },
          { key: 'amount_total', title: t('Total', 'الإجمالي'), num: true, render: (r) => money(r.amount_total) }, { key: 'amount_residual', title: t('Open', 'المفتوح'), num: true, render: (r) => money(r.amount_residual) },
          { key: 'apply', title: t('Apply', 'تطبيق'), num: true, render: (r) => <input className="num" style={{ width: 120 }} value={alloc[r.id] ?? ''} onChange={(e) => setAlloc({ ...alloc, [r.id]: e.target.value })} /> }]} />
      </div>}
    </Modal>
  )
}

export function Cheques() {
  const { can } = useAuth()
  const { t, lang, dir } = useLang()
  const [direction, setDirection] = useState('inbound')
  const [state, setState] = useState('')
  const { data, error, reload } = useFetch<any>('/payments/cheques/', { direction, state })
  const { run } = useAction()
  const [endorsing, setEndorsing] = useState<any>(null)
  const act = async (id: number, path: string, body: any, msg: string) => { if (await run(() => post(`/payments/${id}/${path}/`, body), msg)) reload() }
  const total = (data?.rows || []).filter((r: any) => ['in_hand', 'deposited', 'issued'].includes(r.state)).reduce((s: number, r: any) => s + num(r.amount), 0)
  const exportCols = [
    { key: 'due_date', title: t('Due date', 'تاريخ الاستحقاق') }, { key: 'cheque_number', title: t('Cheque no.', 'رقم الشيك') }, { key: 'bank', title: t('Bank', 'البنك') },
    { key: 'partner', title: direction === 'inbound' ? t('Customer', 'العميل') : t('Vendor', 'المورد') }, { key: 'number', title: t('Payment', 'الدفعة') },
    { key: 'amount', title: t('Amount', 'المبلغ') }, { key: 'currency', title: t('Currency', 'العملة') }, { key: 'state', title: t('Status', 'الحالة') },
  ]
  void dir
  return (
    <>
      <PageHead title={direction === 'inbound' ? t('Cheques Received', 'الشيكات المستلمة') + ' — حافظة أوراق القبض' : t('Cheques Issued', 'الشيكات الصادرة') + ' — أوراق الدفع'} sub={t('Post-dated cheques stay in the notes account until the bank clears them. A bounced cheque reopens the invoices it paid.', 'تبقى الشيكات المؤجلة ضمن حساب أوراق القبض/الدفع حتى يُحصّلها البنك. الشيك المرتجع يعيد فتح الفواتير التي سُدِّدت به.')} />
      {error && <div className="alert bad">{error}</div>}
      <div className="card">
        <div className="toolbar">
          <select value={direction} onChange={(e) => setDirection(e.target.value)}><option value="inbound">{t('Received from customers', 'مستلمة من العملاء')}</option><option value="outbound">{t('Issued to vendors', 'صادرة للموردين')}</option></select>
          <select value={state} onChange={(e) => setState(e.target.value)}><option value="">{t('All states', 'جميع الحالات')}</option>{['in_hand', 'deposited', 'issued', 'cleared', 'endorsed', 'bounced'].map((x) => <option key={x} value={x}>{lang === 'ar' ? CHEQUE_STATE_AR[x] : x.replace('_', ' ')}</option>)}</select>
          <span style={{ flex: 1 }} /><span className="muted">{t('Outstanding:', 'المستحق:')} <b>{money(total)}</b></span>
          <Export name={`cheques-${direction}`} rows={data?.rows || []} cols={exportCols} />
        </div>
        <DataTable rows={data?.rows} empty={t('No cheques.', 'لا توجد شيكات.')} cols={[
          { key: 'due_date', title: t('Due date', 'تاريخ الاستحقاق'), render: (r) => <>{fmtDate(r.due_date)} {r.overdue && <span className="badge bad">{t('past due', 'متأخر')}</span>}</> },
          { key: 'cheque_number', title: t('Cheque no.', 'رقم الشيك'), render: (r) => <span className="mono">{r.cheque_number}</span> }, { key: 'bank', title: t('Bank', 'البنك') },
          { key: 'partner', title: direction === 'inbound' ? t('Customer', 'العميل') : t('Vendor', 'المورد'), render: (r) => <>{r.partner}{r.state === 'endorsed' && r.endorsed_to && <div className="muted" style={{ fontSize: 11 }}>{dir === 'rtl' ? '← ' : '→ '}{t('endorsed to', 'مظهّر إلى')} {r.endorsed_to}</div>}</> },
          { key: 'number', title: t('Payment', 'الدفعة') },
          { key: 'amount', title: t('Amount', 'المبلغ'), num: true, render: (r) => money(r.amount, r.currency) },
          { key: 'state', title: t('Status', 'الحالة'), render: (r) => <span className={`badge ${r.state === 'cleared' || r.state === 'endorsed' ? 'ok' : r.state === 'bounced' ? 'bad' : 'warn'}`}>{lang === 'ar' ? CHEQUE_STATE_AR[r.state] : r.state?.replace('_', ' ')}</span> },
          { key: 'a', title: '', render: (r) => can('billing.cheque.manage') && <div className="row" style={{ justifyContent: 'flex-end' }}>
            {r.state === 'in_hand' && <button className="sm" onClick={() => act(r.id, 'cheque-deposit', {}, t('Deposited', 'تم الإيداع'))}>{t('Deposit', 'إيداع')}</button>}
            {['in_hand', 'deposited', 'issued'].includes(r.state) && <button className="sm" onClick={() => { const d = window.prompt(t('Clearing date (YYYY-MM-DD):', 'تاريخ التحصيل (YYYY-MM-DD):'), today()); if (d) act(r.id, 'cheque-clear', { date: d }, t('Cleared — moved to bank', 'تم التحصيل — انتقل إلى البنك')) }}>{t('Cleared', 'محصّل')}</button>}
            {direction === 'inbound' && ['in_hand', 'deposited'].includes(r.state) && <button className="sm" onClick={() => setEndorsing(r)}>{t('Endorse', 'تظهير')}</button>}
            {['in_hand', 'deposited', 'issued'].includes(r.state) && <button className="sm danger" onClick={() => {
              const reason = window.prompt(direction === 'inbound' ? t('Bounce reason (e.g. insufficient funds):', 'سبب الارتجاع (مثل عدم كفاية الرصيد):') : t('Reason for stopping the cheque:', 'سبب إيقاف الشيك:'))
              if (!reason) return
              const feeStr = window.prompt(t('Bank fee charged for this bounce, if any (leave blank for none):', 'رسوم البنك على الارتجاع، إن وجدت (اتركها فارغة إن لم توجد):'))
              act(r.id, 'cheque-bounce', { reason, fee: feeStr ? feeStr.trim() : undefined }, t('Reversed', 'تم العكس'))
            }}>{direction === 'inbound' ? t('Bounced', 'مرتجع') : t('Stop / cancel', 'إيقاف / إلغاء')}</button>}
          </div> },
        ]} />
      </div>
      {endorsing && <EndorseModal cheque={endorsing} onClose={() => setEndorsing(null)} onDone={() => { setEndorsing(null); reload() }} />}
    </>
  )
}

function EndorseModal({ cheque, onClose, onDone }: any) {
  const { t } = useLang()
  const [toPartner, setToPartner] = useState<any>(null)
  const [date, setDate] = useState(today())
  const { run, busy } = useAction()
  const confirm = async () => {
    const r = await run(() => post(`/payments/${cheque.id}/cheque-endorse/`, { to_partner: toPartner, date }), t('Endorsed', 'تم التظهير'))
    if (r) onDone()
  }
  return (
    <Modal onClose={onClose} title={`${t('Endorse cheque', 'تظهير شيك')} ${cheque.cheque_number}`}
      footer={<button className="primary" disabled={busy || !toPartner} onClick={confirm}>{t('Endorse', 'تظهير')}</button>}>
      <div className="alert info">{t("Signs this cheque over to settle a payable instead of depositing it — the notes receivable moves straight to the vendor's payable, with no cash movement.", 'يحوّل هذا الشيك لتسوية مستحق للمورد بدلاً من إيداعه — تنتقل أوراق القبض مباشرة إلى حساب مستحقات المورد، دون أي حركة نقدية.')}</div>
      <div className="grid form">
        <Field label={t('Endorse to vendor', 'تظهير إلى مورد')}><PartnerSelect kind="vendor" value={toPartner} onChange={setToPartner} /></Field>
        <Field label={t('Date', 'التاريخ')}><input type="date" value={date} onChange={(e) => setDate(e.target.value)} /></Field>
      </div>
    </Modal>
  )
}

export function ChequeInstalmentPlans() {
  const { can, company } = useAuth()
  const { t, lang } = useLang()
  const { data, error, reload } = useFetch<any[]>('/cheque-instalment-plans/')
  const [edit, setEdit] = useState<any>(null)
  const { run } = useAction()
  const generate = async (plan: any) => {
    if (!window.confirm(t(`Generate ${plan.number_of_instalments} post-dated cheques for "${plan.description || plan.partner_name}"? This books every cheque immediately.`, `إصدار ${plan.number_of_instalments} شيكات مؤجلة لـ "${plan.description || plan.partner_name}"؟ سيتم تسجيل كل شيك فوراً.`))) return
    const bank = window.prompt(t('Drawee bank for these cheques (optional):', 'البنك المسحوب عليه لهذه الشيكات (اختياري):'), '') || ''
    if (await run(() => post(`/cheque-instalment-plans/${plan.id}/generate/`, { cheque_bank: bank }), t('Cheques generated', 'تم إصدار الشيكات'))) reload()
  }
  const exportCols = [
    { key: 'direction', title: t('Direction', 'الاتجاه') }, { key: 'partner_name', title: t('Partner', 'الطرف') }, { key: 'description', title: t('Description', 'الوصف') },
    { key: 'total_amount', title: t('Total', 'الإجمالي') }, { key: 'currency', title: t('Currency', 'العملة') }, { key: 'first_due_date', title: t('First due', 'أول استحقاق') },
    { key: 'number_of_instalments', title: t('Instalments', 'الدفعات') }, { key: 'frequency_months', title: t('Frequency (months)', 'التكرار (أشهر)') },
    { key: 'cheque_count', title: t('Cheques', 'الشيكات') }, { key: 'state', title: t('State', 'الحالة') },
  ]
  return (
    <>
      <PageHead title={t('Post-Dated Cheque Instalment Plans', 'خطط الشيكات المؤجلة بالتقسيط')} sub={t('Real-estate style schedules: split a sale or purchase into equal post-dated cheques, due month by month. Generating a plan books every cheque at once; each is then deposited/cleared/bounced individually as its due date arrives.', 'جداول على طراز العقارات: تقسيم عملية بيع أو شراء إلى شيكات مؤجلة متساوية، تستحق شهرياً. إصدار الخطة يسجل كل شيك دفعة واحدة؛ ثم يُودَع/يُحصَّل/يُرتجع كل شيك على حدة عند استحقاقه.')}
        actions={<>{can('billing.payment.create') && <button className="primary" onClick={() => setEdit({ direction: 'inbound', partner: null, journal: null, invoice: null, description: '', currency: company?.base_currency, total_amount: '', first_due_date: today(), number_of_instalments: 6, frequency_months: 1 })}>+ {t('New plan', 'خطة جديدة')}</button>}<Export name="cheque-instalment-plans" rows={data || []} cols={exportCols} /></>} />
      {error && <div className="alert bad">{error}</div>}
      <div className="card">
        <DataTable rows={data} onRow={(r) => r.state === 'draft' && setEdit(r)} cols={[
          { key: 'direction', title: t('Direction', 'الاتجاه'), render: (r) => r.direction === 'inbound' ? t('Receipt', 'مقبوض') : t('Payment', 'دفعة') },
          { key: 'partner_name', title: t('Partner', 'الطرف') },
          { key: 'description', title: t('Description', 'الوصف') },
          { key: 'total_amount', title: t('Total', 'الإجمالي'), num: true, render: (r) => money(r.total_amount, r.currency) },
          { key: 'first_due_date', title: t('First due', 'أول استحقاق'), render: (r) => fmtDate(r.first_due_date) },
          { key: 'number_of_instalments', title: t('Instalments', 'الدفعات'), num: true, render: (r) => lang === 'ar' ? `${r.number_of_instalments} × كل ${r.frequency_months} شهر` : `${r.number_of_instalments} × every ${r.frequency_months}mo` },
          { key: 'cheque_count', title: t('Cheques', 'الشيكات'), num: true },
          { key: 'state', title: '', render: (r) => <StateBadge state={r.state} /> },
          { key: 'a', title: '', render: (r) => r.state === 'draft' && can('billing.cheque.manage') && <button className="sm primary" onClick={(e) => { e.stopPropagation(); generate(r) }}>{t('Generate', 'إصدار')}</button> },
        ]} />
      </div>
      {edit && <ChequeInstalmentPlanForm initial={edit} onClose={() => { setEdit(null); reload() }} />}
    </>
  )
}

function ChequeInstalmentPlanForm({ initial, onClose }: any) {
  const { t } = useLang()
  const [f, setF] = useState<any>(initial)
  const { run, busy } = useAction()
  const invoicePath = f.direction === 'inbound' ? '/invoices/' : '/bills/'
  const editable = !f.id || f.state === 'draft'
  const save = async () => {
    const { id, partner_name, journal_code, invoice_number, cheque_count, state, ...b } = f
    void partner_name; void journal_code; void invoice_number; void cheque_count; void state
    if (await run(() => (id ? patch(`/cheque-instalment-plans/${id}/`, b) : post('/cheque-instalment-plans/', b)), t('Saved', 'تم الحفظ'))) onClose()
  }
  return (
    <Modal wide title={f.id ? (f.description || `${t('Plan', 'خطة')} #${f.id}`) : t('New instalment plan', 'خطة تقسيط جديدة')} onClose={onClose}
      footer={editable && <button className="primary" disabled={busy || !f.partner || !f.journal || !num(f.total_amount) || !f.number_of_instalments} onClick={save}>{t('Save', 'حفظ')}</button>}>
      <div className="grid form">
        <Field label={t('Direction', 'الاتجاه')}><select value={f.direction} onChange={(e) => setF({ ...f, direction: e.target.value, invoice: null })} disabled={!editable}><option value="inbound">{t('Receipt from customer', 'مقبوض من عميل')}</option><option value="outbound">{t('Payment to vendor', 'دفعة لمورد')}</option></select></Field>
        <Field label={f.direction === 'inbound' ? t('Customer', 'العميل') : t('Vendor', 'المورد')}><PartnerSelect kind={f.direction === 'inbound' ? 'customer' : 'vendor'} value={f.partner} onChange={(v) => setF({ ...f, partner: v, invoice: null })} disabled={!editable} /></Field>
        <Field label={t('Bank / cash journal', 'يومية بنك / نقدية')}><JournalSelect types={['bank', 'cash']} value={f.journal} onChange={(v) => setF({ ...f, journal: v })} disabled={!editable} /></Field>
        <Field label={t('Linked invoice (optional)', 'فاتورة مرتبطة (اختياري)')}><SimpleSelect path={invoicePath} query={{ partner: f.partner || undefined, state: 'posted' }} value={f.invoice} onChange={(v) => setF({ ...f, invoice: v })} labelOf={(x: any) => `${x.number} — ${money(x.amount_residual)} ${t('open', 'مفتوح')}`} disabled={!editable} /></Field>
        <Field label={t('Description', 'الوصف')}><input value={f.description} onChange={(e) => setF({ ...f, description: e.target.value })} disabled={!editable} /></Field>
        <Field label={t('Currency', 'العملة')}><CurrencySelect value={f.currency} onChange={(v) => setF({ ...f, currency: v })} disabled={!editable} /></Field>
        <Field label={t('Total amount', 'المبلغ الإجمالي')}><input className="num" value={f.total_amount} onChange={(e) => setF({ ...f, total_amount: e.target.value })} disabled={!editable} /></Field>
        <Field label={t('First instalment due', 'استحقاق أول دفعة')}><input type="date" value={f.first_due_date} onChange={(e) => setF({ ...f, first_due_date: e.target.value })} disabled={!editable} /></Field>
        <Field label={t('Number of instalments', 'عدد الدفعات')}><input className="num" value={f.number_of_instalments} onChange={(e) => setF({ ...f, number_of_instalments: Number(e.target.value) || '' })} disabled={!editable} /></Field>
        <Field label={t('Months between instalments', 'عدد الأشهر بين الدفعات')}><input className="num" value={f.frequency_months} onChange={(e) => setF({ ...f, frequency_months: Number(e.target.value) || 1 })} disabled={!editable} /></Field>
      </div>
      {!editable && <div className="alert info">{t('This plan has already been generated; its cheques are managed individually on the Cheques page.', 'تم إصدار هذه الخطة بالفعل؛ تُدار شيكاتها بشكل فردي من صفحة الشيكات.')}</div>}
    </Modal>
  )
}

export function GuaranteeCheques() {
  const { can, company } = useAuth()
  const { t, lang } = useLang()
  const [direction, setDirection] = useState('')
  const [state, setState] = useState('')
  const { data, error, reload } = useFetch<any[]>('/guarantee-cheques/', { direction: direction || undefined, state: state || undefined })
  const [edit, setEdit] = useState<any>(null)
  const { run } = useAction()
  const act = async (id: number, path: string, body: any, msg: string) => { if (await run(() => post(`/guarantee-cheques/${id}/${path}/`, body), msg)) reload() }
  const exportCols = [
    { key: 'direction', title: t('Direction', 'الاتجاه') }, { key: 'partner_name', title: t('Partner', 'الطرف') }, { key: 'cheque_number', title: t('Cheque no.', 'رقم الشيك') },
    { key: 'bank', title: t('Bank', 'البنك') }, { key: 'amount', title: t('Amount', 'المبلغ') }, { key: 'currency', title: t('Currency', 'العملة') },
    { key: 'due_date', title: t('Due / expiry', 'الاستحقاق / الانتهاء') }, { key: 'reason', title: t('Reason', 'السبب') }, { key: 'state', title: t('Status', 'الحالة') },
  ]
  return (
    <>
      <PageHead title={t('Guarantee Cheques', 'شيكات الضمان') + ' — شيكات ضمان'} sub={t('Tender / performance-guarantee cheques held purely as collateral. These never touch the general ledger — they stay off balance sheet until returned or forfeited.', 'شيكات ضمان مزايدة / حسن تنفيذ تُحتفظ بها كضمان فقط. لا تؤثر أبداً على دفتر الأستاذ العام — تبقى خارج الميزانية حتى تُرد أو تُصادر.')}
        actions={can('billing.cheque.manage') && <button className="primary" onClick={() => setEdit({ direction: 'held_from_customer', partner: null, cheque_number: '', bank: '', amount: '', currency: company?.base_currency, due_date: null, reason: '', received_date: today(), notes: '' })}>+ {t('New guarantee cheque', 'شيك ضمان جديد')}</button>} />
      {error && <div className="alert bad">{error}</div>}
      <div className="card">
        <div className="toolbar">
          <select value={direction} onChange={(e) => setDirection(e.target.value)}><option value="">{t('All directions', 'جميع الاتجاهات')}</option><option value="held_from_customer">{t('Held from customer', 'محتفظ به من عميل')}</option><option value="given_to_supplier">{t('Given to supplier', 'مُسلَّم لمورد')}</option></select>
          <select value={state} onChange={(e) => setState(e.target.value)}><option value="">{t('All states', 'جميع الحالات')}</option><option value="held">{t('Held', 'محتفظ به')}</option><option value="returned">{t('Returned', 'مرتجع')}</option><option value="forfeited">{t('Forfeited', 'مصادر')}</option></select>
          <span style={{ flex: 1 }} /><Export name="guarantee-cheques" rows={data || []} cols={exportCols} />
        </div>
        <DataTable rows={data} onRow={(r) => r.state === 'held' && setEdit(r)} cols={[
          { key: 'direction', title: t('Direction', 'الاتجاه'), render: (r) => r.direction === 'held_from_customer' ? t('Held from customer', 'محتفظ به من عميل') : t('Given to supplier', 'مُسلَّم لمورد') },
          { key: 'partner_name', title: t('Partner', 'الطرف') },
          { key: 'cheque_number', title: t('Cheque no.', 'رقم الشيك'), render: (r) => <span className="mono">{r.cheque_number}</span> }, { key: 'bank', title: t('Bank', 'البنك') },
          { key: 'amount', title: t('Amount', 'المبلغ'), num: true, render: (r) => money(r.amount, r.currency) },
          { key: 'due_date', title: t('Due / expiry', 'الاستحقاق / الانتهاء'), render: (r) => fmtDate(r.due_date) },
          { key: 'reason', title: t('Reason', 'السبب') },
          { key: 'state', title: t('Status', 'الحالة'), render: (r) => <span className={`badge ${r.state === 'returned' ? 'ok' : r.state === 'forfeited' ? 'bad' : 'warn'}`}>{lang === 'ar' ? GUARANTEE_STATE_AR[r.state] : r.state}</span> },
          { key: 'a', title: '', render: (r) => r.state === 'held' && can('billing.cheque.manage') && <div className="row" style={{ justifyContent: 'flex-end' }}>
            <button className="sm" onClick={(e) => { e.stopPropagation(); const d = window.prompt(t('Return date (YYYY-MM-DD):', 'تاريخ الرد (YYYY-MM-DD):'), today()); if (d) act(r.id, 'return', { date: d }, t('Returned', 'تم الرد')) }}>{t('Return', 'رد')}</button>
            <button className="sm danger" onClick={(e) => { e.stopPropagation(); const notes = window.prompt(t('Forfeiture notes (book the actual cash collection/payment separately):', 'ملاحظات المصادرة (سجّل التحصيل/الدفع النقدي الفعلي بشكل منفصل):')); if (notes !== null) act(r.id, 'forfeit', { notes }, t('Forfeited', 'تمت المصادرة')) }}>{t('Forfeit', 'مصادرة')}</button>
          </div> },
        ]} />
      </div>
      {edit && <GuaranteeChequeForm initial={edit} onClose={() => { setEdit(null); reload() }} />}
    </>
  )
}

function GuaranteeChequeForm({ initial, onClose }: any) {
  const { t } = useLang()
  const [f, setF] = useState<any>(initial)
  const { run, busy } = useAction()
  const editable = !f.id || f.state === 'held'
  const save = async () => {
    const { id, partner_name, state, returned_date, ...b } = f
    void partner_name; void state; void returned_date
    if (await run(() => (id ? patch(`/guarantee-cheques/${id}/`, b) : post('/guarantee-cheques/', b)), t('Saved', 'تم الحفظ'))) onClose()
  }
  return (
    <Modal title={f.id ? `${t('Guarantee cheque', 'شيك ضمان')} ${f.cheque_number}` : t('New guarantee cheque', 'شيك ضمان جديد')} onClose={onClose}
      footer={editable && <button className="primary" disabled={busy || !f.partner || !f.cheque_number || !num(f.amount)} onClick={save}>{t('Save', 'حفظ')}</button>}>
      <div className="grid form">
        <Field label={t('Direction', 'الاتجاه')}><select value={f.direction} onChange={(e) => setF({ ...f, direction: e.target.value })} disabled={!editable}><option value="held_from_customer">{t('Held from customer', 'محتفظ به من عميل')}</option><option value="given_to_supplier">{t('Given to supplier', 'مُسلَّم لمورد')}</option></select></Field>
        <Field label={t('Partner', 'الطرف')}><PartnerSelect kind={f.direction === 'held_from_customer' ? 'customer' : 'vendor'} value={f.partner} onChange={(v) => setF({ ...f, partner: v })} disabled={!editable} /></Field>
        <Field label={t('Cheque number', 'رقم الشيك')}><input value={f.cheque_number} onChange={(e) => setF({ ...f, cheque_number: e.target.value })} disabled={!editable} /></Field>
        <Field label={t('Drawee bank', 'البنك المسحوب عليه')}><input value={f.bank} onChange={(e) => setF({ ...f, bank: e.target.value })} disabled={!editable} /></Field>
        <Field label={t('Amount', 'المبلغ')}><input className="num" value={f.amount} onChange={(e) => setF({ ...f, amount: e.target.value })} disabled={!editable} /></Field>
        <Field label={t('Currency', 'العملة')}><CurrencySelect value={f.currency} onChange={(v) => setF({ ...f, currency: v })} disabled={!editable} /></Field>
        <Field label={t('Received date', 'تاريخ الاستلام')}><input type="date" value={f.received_date} onChange={(e) => setF({ ...f, received_date: e.target.value })} disabled={!editable} /></Field>
        <Field label={t('Due / expiry date (optional)', 'تاريخ الاستحقاق / الانتهاء (اختياري)')}><input type="date" value={f.due_date || ''} onChange={(e) => setF({ ...f, due_date: e.target.value || null })} disabled={!editable} /></Field>
        <Field label={t('Reason', 'السبب')}><input value={f.reason} onChange={(e) => setF({ ...f, reason: e.target.value })} disabled={!editable} placeholder={t('e.g. tender guarantee for contract X', 'مثل: ضمان مزايدة للعقد X')} /></Field>
      </div>
      <Field label={t('Notes', 'ملاحظات')}><input value={f.notes} onChange={(e) => setF({ ...f, notes: e.target.value })} disabled={!editable} /></Field>
      <div className="alert info">{t('This never creates a journal entry — it only tracks custody until the cheque is returned or forfeited.', 'لا يُنشئ هذا أي قيد محاسبي — يتتبع فقط العهدة حتى يُرد الشيك أو يُصادر.')}</div>
    </Modal>
  )
}
