import { useMemo, useState } from 'react'
import Attachments from '../components/Attachments'
import { AccountSelect, CostCenterSelect, CurrencySelect, JournalSelect, OtherTaxSelect, PartnerSelect, ProductSelect, ProjectSelect, SalesRepSelect, SectorSelect, SimpleSelect, TaxSelect, WhtSelect } from '../components/pickers'
import { DataTable, Field, Modal, PageHead, StateBadge, useAction } from '../components/ui'
import { del, get, post, put } from '../lib/api'
import { useAuth } from '../lib/auth'
import { fmtDate, money, num, today } from '../lib/format'
import { useFetch, useOptions } from '../lib/hooks'
import { useLang } from '../lib/i18n'
import { EntryById } from './JournalEntries'

type Kind = 'invoices' | 'bills'
// Mirrors apps.billing.models.ReturnReason -- keep in sync with the backend choices.
// Item #32 (FC review): returns reached 5.8% of sales in one company (21% in a single month at
// its peak), so every credit/debit note needs a structured, reportable reason -- not a free-text
// afterthought.
const REFUND_REASONS: [string, string, string][] = [
  ['defective', 'Defective / faulty goods', 'بضاعة تالفة / معيبة'],
  ['wrong_item', 'Wrong item shipped / received', 'صنف خاطئ تم شحنه / استلامه'],
  ['excess_quantity', 'Excess quantity delivered', 'كمية زائدة تم تسليمها'],
  ['damaged_in_transit', 'Damaged in transit', 'تلف أثناء النقل'],
  ['quality_issue', 'Quality below specification', 'جودة أقل من المواصفات'],
  ['customer_changed_mind', 'Customer changed mind / no longer needed', 'تغيّر رأي العميل / لم تعد هناك حاجة'],
  ['pricing_dispute', 'Pricing or billing dispute', 'خلاف على السعر أو الفاتورة'],
  ['expired', 'Expired / near-expiry', 'منتهي الصلاحية / قريب من الانتهاء'],
  ['other', 'Other (explain in notes)', 'أخرى (اشرح في الملاحظات)'],
]
const CFG = {
  invoices: { titleEn: 'Customer Invoices', titleAr: 'فواتير العملاء', base: '/invoices/', types: [['out_invoice', 'Invoice', 'فاتورة'], ['out_refund', 'Credit note', 'إشعار دائن']] as [string, string, string][], partner: 'customer' as const, p: 'billing.invoice', scope: 'sale' as const, acc: 'income', whatEn: 'invoice', whatAr: 'فاتورة' },
  bills: { titleEn: 'Vendor Bills', titleAr: 'فواتير الموردين', base: '/bills/', types: [['in_invoice', 'Bill', 'فاتورة'], ['in_refund', 'Debit note', 'إشعار مدين']] as [string, string, string][], partner: 'vendor' as const, p: 'billing.bill', scope: 'purchase' as const, acc: 'expense', whatEn: 'bill', whatAr: 'فاتورة' },
}

export default function Documents({ kind }: { kind: Kind }) {
  const cfg = CFG[kind]
  const { can } = useAuth()
  const { t } = useLang()
  const [f, setF] = useState({ search: '', state: '', payment_state: '', move_type: '' })
  const { data, error, reload } = useFetch<any>(cfg.base, { ...f, page_size: 100 })
  const balance = useFetch<any>(`${cfg.base}open-balance/`, f)
  const [open, setOpen] = useState<any>(null)
  return (
    <>
      <PageHead title={t(cfg.titleEn, cfg.titleAr)} sub={kind === 'invoices' ? t('Accounts receivable: what customers owe you.', 'الذمم المدينة: ما يدين به العملاء لك.') : t('Accounts payable: what you owe vendors. Bills from purchase orders are matched to receipts (3-way match).', 'الذمم الدائنة: ما تدين به للموردين. تُطابق فواتير أوامر الشراء مع الإيصالات (مطابقة ثلاثية).')}
        actions={can(`${cfg.p}.create`) && <button className="primary" onClick={() => setOpen({ move_type: cfg.types[0][0] })}>{t(`+ New ${cfg.whatEn}`, `+ ${cfg.whatAr} جديدة`)}</button>} />
      {error && <div className="alert bad">{error}</div>}
      <div className="card">
        <div className="toolbar">
          <input placeholder={t('Search number, reference, partner…', 'ابحث بالرقم، المرجع، الطرف…')} value={f.search} onChange={(e) => setF({ ...f, search: e.target.value })} />
          <select value={f.move_type} onChange={(e) => setF({ ...f, move_type: e.target.value })}><option value="">{t('All types', 'كل الأنواع')}</option>{cfg.types.map(([k, en, ar]) => <option key={k} value={k}>{t(en, ar)}</option>)}</select>
          <select value={f.state} onChange={(e) => setF({ ...f, state: e.target.value })}><option value="">{t('All states', 'كل الحالات')}</option><option value="draft">{t('Draft', 'مسودة')}</option><option value="to_approve">{t('Waiting approval', 'بانتظار الاعتماد')}</option><option value="posted">{t('Posted', 'مُرحَّل')}</option><option value="cancelled">{t('Cancelled', 'ملغاة')}</option></select>
          <select value={f.payment_state} onChange={(e) => setF({ ...f, payment_state: e.target.value })}><option value="">{t('Any payment', 'أي حالة دفع')}</option><option value="not_paid">{t('Unpaid', 'غير مدفوعة')}</option><option value="partial">{t('Partially paid', 'مدفوعة جزئيًا')}</option><option value="paid">{t('Paid', 'مدفوعة')}</option></select>
          <span style={{ flex: 1 }} /><span className="muted">{t('Open balance (base):', 'الرصيد المفتوح (الأساسية):')} <b>{money(num(balance.data?.total))}</b></span>
        </div>
        <DataTable rows={data?.results} onRow={setOpen} cols={[
          { key: 'number', title: t('Number', 'الرقم'), render: (r) => <span className="mono">{r.number || t(`Draft #${r.id}`, `مسودة #${r.id}`)}</span> },
          { key: 'type', title: t('Type', 'النوع'), render: (r) => r.move_type.endsWith('refund') ? <span className="badge warn">{t(cfg.types[1][1], cfg.types[1][2])}</span> : t(cfg.types[0][1], cfg.types[0][2]) },
          { key: 'partner_name', title: kind === 'invoices' ? t('Customer', 'العميل') : t('Vendor', 'المورد') },
          { key: 'reference', title: t('Reference', 'المرجع') },
          { key: 'date', title: t('Date', 'التاريخ'), render: (r) => fmtDate(r.date) },
          { key: 'due_date', title: t('Due', 'تاريخ الاستحقاق'), render: (r) => <>{fmtDate(r.due_date)} {r.days_overdue > 0 && <span className="badge bad">{t(`${r.days_overdue}d late`, `متأخر ${r.days_overdue} يوم`)}</span>}</> },
          { key: 'amount_total', title: t('Total', 'الإجمالي'), num: true, render: (r) => money(r.amount_total, r.currency) },
          { key: 'amount_residual', title: t('Amount due', 'المبلغ المستحق'), num: true, render: (r) => r.state === 'posted' ? money(r.amount_residual, r.currency) : '—' },
          { key: 'state', title: t('Status', 'الحالة'), render: (r) => <>{<StateBadge state={r.state} />} {r.state === 'posted' && <StateBadge state={r.payment_state} />}</> },
        ]} />
      </div>
      {open && <DocEditor kind={kind} doc={open.id ? open : null} defaults={open} onClose={() => setOpen(null)} onChanged={reload} />}
    </>
  )
}

type L = { id?: number; product: number | null; description: string; account: number | null; quantity: string; unit_price: string; discount_pct: string; tax: number | null; withholding_tax: number | null; other_tax: number | null; cost_center: number | null; project: number | null; sector: number | null; purchase_line?: number; sales_line?: number }

export function DocEditor({ kind, doc, defaults, onClose, onChanged }: { kind: Kind; doc: any; defaults?: any; onClose: () => void; onChanged: () => void }) {
  const cfg = CFG[kind]
  const { can, company } = useAuth()
  const { t, lang } = useLang()
  const [d, setD] = useState<any>(doc)
  const editable = !d || d.state === 'draft'
  const [h, setH] = useState<any>(() => ({ move_type: d?.move_type ?? defaults?.move_type ?? cfg.types[0][0], partner: d?.partner ?? null, date: d?.date ?? today(), due_date: d?.due_date ?? '', payment_term: d?.payment_term ?? null, currency: d?.currency ?? company?.base_currency, reference: d?.reference ?? '', sales_rep: d?.sales_rep ?? null, notes: d?.notes ?? '' }))
  const [lines, setLines] = useState<L[]>(() => d ? d.lines.map((l: any) => ({ ...l, quantity: String(num(l.quantity)), unit_price: String(num(l.unit_price)), discount_pct: String(num(l.discount_pct)) })) : [])
  const products = useOptions<any>('/products/', { active: true })
  const cats = useOptions<any>('/product-categories/')
  const taxes = useOptions<any>('/taxes/')
  const [showEntry, setShowEntry] = useState(false)
  const [pay, setPay] = useState(false)
  const [refund, setRefund] = useState(false)
  const [email, setEmail] = useState(false)
  const [writeOff, setWriteOff] = useState(false)
  const { run, busy } = useAction()
  const pById = useMemo(() => Object.fromEntries(products.map((p) => [p.id, p])), [products])
  const partners = useOptions<any>('/partners/', { active: true })
  const partnerWht = partners.find((x) => x.id === h.partner)?.withholding_tax ?? null
  const tById = useMemo(() => Object.fromEntries(taxes.map((tx) => [tx.id, tx])), [taxes])

  const calc = (l: L) => {
    const gross = num(l.quantity) * num(l.unit_price) * (1 - num(l.discount_pct) / 100)
    const tx = l.tax ? tById[l.tax] : null
    const r = tx ? num(tx.rate) / 100 : 0
    const sub = tx?.price_include ? gross / (1 + r) : gross
    const w = l.withholding_tax ? tById[l.withholding_tax] : null
    const o = l.other_tax ? tById[l.other_tax] : null
    return { sub, tax: tx?.price_include ? gross - sub : sub * r, wht: w ? sub * num(w.rate) / 100 : 0, other: o ? sub * num(o.rate) / 100 : 0 }
  }
  const raw = lines.reduce((s, l) => { const c = calc(l); return { sub: s.sub + c.sub, tax: s.tax + c.tax, wht: s.wht + c.wht, other: s.other + c.other } }, { sub: 0, tax: 0, wht: 0, other: 0 })
  // withholding only applies from the code's minimum base (e.g. EGP 300 per document)
  const whtMin = Math.max(0, ...lines.map((l) => (l.withholding_tax ? num(tById[l.withholding_tax]?.min_base) : 0)))
  const totals = { ...raw, wht: raw.sub >= whtMin ? raw.wht : 0 }
  const setLine = (i: number, patch: Partial<L>) => setLines((ls) => ls.map((l, j) => (j === i ? { ...l, ...patch } : l)))
  const pickProduct = (i: number, id: number | null) => {
    const p = id ? pById[id] : null
    if (!p) return setLine(i, { product: null })
    const cat = cats.find((c) => c.id === p.category)
    // Stock products on a bill only ever reach the GL through a PO line matched to a goods receipt
    // (apps.purchasing.services.create_bill()) -- a manually-typed bill line for a stock product has
    // no way to move stock quantity, so the product picker below excludes them for unlinked bill
    // lines and this branch is unreachable for 'bills'.
    const account = kind === 'invoices' ? (p.income_account || cat?.income_account) : (p.expense_account || cat?.expense_account)
    setLine(i, { product: id, description: p.name, account: account ?? null, unit_price: String(num(kind === 'invoices' ? p.sale_price : p.purchase_price)), tax: (kind === 'invoices' ? p.sale_tax : p.purchase_tax) ?? null, withholding_tax: partnerWht })
  }
  const body = () => ({ ...h, due_date: h.due_date || null, lines: lines.map((l) => ({ id: l.id, product: l.product, description: l.description || '-', account: l.account, quantity: l.quantity || '0', unit_price: l.unit_price || '0', discount_pct: l.discount_pct || '0', tax: l.tax, withholding_tax: l.withholding_tax, other_tax: l.other_tax, cost_center: l.cost_center, project: l.project, sector: l.sector })) })
  const save = async () => { const r = await run(() => (d ? put(`${cfg.base}${d.id}/`, body()) : post(cfg.base, body())), t('Saved', 'تم الحفظ')); if (r) { setD(r); onChanged() }; return r }
  const doPost = async () => {
    const saved = editable ? await save() : d
    if (!saved) return
    const r = await run(() => post(`${cfg.base}${saved.id}/post/`), undefined)
    if (r) { setD(r); onChanged() }
  }
  const act = async (path: string, msg: string, payload?: any) => { const r = await run(() => post(`${cfg.base}${d.id}/${path}/`, payload), msg); if (r) { onChanged(); setD(r) } }
  const isRefund = h.move_type.endsWith('refund')
  const refundLabel = lang === 'ar' ? cfg.types[1][2] : cfg.types[1][1]
  const whatLabel = lang === 'ar' ? cfg.whatAr : cfg.whatEn
  const modalTitle = d?.number || (d ? (lang === 'ar' ? `مسودة #${d.id}` : `Draft #${d.id}`) : (lang === 'ar' ? `${isRefund ? refundLabel : whatLabel} جديد` : `New ${isRefund ? refundLabel.toLowerCase() : whatLabel}`))
  return (
    <Modal wide onClose={onClose} title={<>{modalTitle} {d && <StateBadge state={d.state} />} {d?.state === 'posted' && <StateBadge state={d.payment_state} />}</>}
      footer={<>
        {d && editable && can(`${cfg.p}.create`) && <button className="danger" onClick={async () => { if (window.confirm(t('Delete this draft?', 'حذف هذه المسودة؟')) && await run(() => del(`${cfg.base}${d.id}/`)) !== undefined) { onChanged(); onClose() } }}>{t('Delete', 'حذف')}</button>}
        {d?.journal_entry && <button onClick={() => setShowEntry(true)}>{t('View journal entry', 'عرض قيد اليومية')}</button>}
        <span style={{ flex: 1 }} />
        {d && <button onClick={() => window.open(`/print/${kind}/${d.id}`, '_blank')}>{t('Print', 'طباعة')}</button>}
        {d?.state === 'posted' && can(`${cfg.p}.email`) && <button onClick={() => setEmail(true)}>{t('Send by email', 'إرسال بالبريد الإلكتروني')}</button>}
        {d?.state === 'posted' && can(`${cfg.p}.cancel`) && !d.move_type.endsWith('refund') && <button onClick={() => setRefund(true)}>{t(`Create ${cfg.types[1][1].toLowerCase()}`, `إنشاء ${cfg.types[1][2]}`)}</button>}
        {kind === 'invoices' && d?.state === 'posted' && d.move_type === 'out_invoice' && can(`${cfg.p}.create`) && <button onClick={() => act('debit-note', t('Debit note draft created', 'تم إنشاء مسودة الإشعار المدين'), { reason: window.prompt(t('Reason for the debit note?', 'سبب الإشعار المدين؟')) || '' })}>{t('Debit note', 'إشعار مدين')}</button>}
        {d && d.state !== 'cancelled' && can(`${cfg.p}.cancel`) && (d.state !== 'posted' || num(d.amount_residual) === num(d.amount_total)) && <button className="danger" onClick={() => { const r = window.prompt(t('Reason for cancelling (audit trail):', 'سبب الإلغاء (للتدقيق):')); if (r) act('cancel', t('Cancelled', 'ملغى'), { reason: r }) }}>{t('Cancel', 'إلغاء')}</button>}
        {d?.state === 'posted' && num(d.amount_residual) > 0 && can('billing.payment.post') && <button onClick={() => setPay(true)}>{isRefund ? t('Issue refund', 'صرف مرتجع') : t('Register payment', 'تسجيل دفعة')}</button>}
        {kind === 'invoices' && d?.state === 'posted' && d.move_type === 'out_invoice' && num(d.amount_residual) > 0 && can(`${cfg.p}.write_off`) && <button className="danger" onClick={() => setWriteOff(true)}>{t('Write off', 'كتابة كخسارة')}</button>}
        {editable && can(`${cfg.p}.create`) && <button disabled={busy} onClick={save}>{t('Save draft', 'حفظ كمسودة')}</button>}
        {(editable || d?.state === 'approved') && can(`${cfg.p}.post`) && <button className="primary" disabled={busy || !lines.length || lines.some((l) => !l.tax)} onClick={doPost} title={lines.some((l) => !l.tax) ? t('Every line needs a VAT code -- use the zero-rated/exempt code if none applies.', 'كل سطر يحتاج إلى كود ضريبة قيمة مضافة -- استخدم كود الصفر/المعفى إذا لم تنطبق أي ضريبة.') : undefined}>{t('Post', 'ترحيل')}</button>}
      </>}>
      {d?.state === 'to_approve' && <div className="alert warn">{t('Waiting for approval — see the Approvals inbox. It can be posted once approved.', 'بانتظار الاعتماد — راجع صندوق الموافقات. يمكن ترحيله بعد اعتماده.')}</div>}
      {d?.eta && <EtaPanel doc={d} onChanged={(x: any) => { setD(x); onChanged() }} />}
      {d?.return_to_stock && <div className="alert info">{t('Goods return: stock moves are created when this note is posted.', 'مرتجع بضاعة: تُنشأ حركات المخزون عند ترحيل هذا الإشعار.')}</div>}
      {d?.state === 'approved' && <div className="alert info">{t('Approved. Ready to post.', 'معتمد. جاهز للترحيل.')}</div>}
      {d?.origin_number && <div className="alert info">{t(`${isRefund ? cfg.types[1][1] : 'Document'} against ${d.origin_number}`, `${isRefund ? cfg.types[1][2] : 'مستند'} على ${d.origin_number}`)}</div>}
      <div className="grid form">
        {!d && <Field label={t('Type', 'النوع')}><select value={h.move_type} onChange={(e) => setH({ ...h, move_type: e.target.value })}>{cfg.types.map(([k, en, ar]) => <option key={k} value={k}>{t(en, ar)}</option>)}</select></Field>}
        <Field label={kind === 'invoices' ? t('Customer', 'العميل') : t('Vendor', 'المورد')}><PartnerSelect kind={cfg.partner} value={h.partner} onChange={(v) => setH({ ...h, partner: v })} disabled={!editable} /></Field>
        <Field label={kind === 'invoices' ? t('Invoice date', 'تاريخ الفاتورة') : t('Bill date', 'تاريخ فاتورة المورد')}><input type="date" value={h.date} onChange={(e) => setH({ ...h, date: e.target.value })} disabled={!editable} /></Field>
        <Field label={t('Payment terms', 'شروط الدفع')}><SimpleSelect path="/payment-terms/" labelOf={(x) => x.name} value={h.payment_term} onChange={(v) => setH({ ...h, payment_term: v })} disabled={!editable} /></Field>
        <Field label={t('Due date', 'تاريخ الاستحقاق')} hint={t('Empty = from payment terms', 'فارغ = من شروط الدفع')}><input type="date" value={h.due_date || ''} onChange={(e) => setH({ ...h, due_date: e.target.value })} disabled={!editable} /></Field>
        <Field label={t('Currency', 'العملة')}><CurrencySelect value={h.currency} onChange={(v) => setH({ ...h, currency: v })} disabled={!editable} /></Field>
        <Field label={kind === 'bills' ? t("Vendor's bill number", 'رقم فاتورة المورد') : t('Customer reference / PO', 'مرجع العميل / أمر الشراء')}><input value={h.reference} onChange={(e) => setH({ ...h, reference: e.target.value })} disabled={!editable} /></Field>
        {kind === 'invoices' && <Field label={t('Sales representative', 'مندوب المبيعات')}><SalesRepSelect value={h.sales_rep} onChange={(v) => setH({ ...h, sales_rep: v })} disabled={!editable} allowEmpty /></Field>}
      </div>
      <div className="card">
        <div className="table-wrap"><table className="data lines">
          <thead><tr><th style={{ width: '15%' }}>{t('Product', 'المنتج')}</th><th>{t('Description', 'الوصف')}</th><th style={{ width: '15%' }}>{t('Account', 'الحساب')}</th><th className="num" style={{ width: 75 }}>{t('Qty', 'الكمية')}</th><th className="num" style={{ width: 100 }}>{t('Unit price', 'سعر الوحدة')}</th><th className="num" style={{ width: 65 }}>{t('Disc %', 'الخصم %')}</th><th style={{ width: 120 }} title={t('Required on every line -- use the zero-rated/exempt code if no VAT applies', 'مطلوب في كل سطر -- استخدم كود الصفر/المعفى إذا لم تنطبق ضريبة قيمة مضافة')}>{t('VAT *', 'ض.ق.م *')}</th><th style={{ width: 120 }}>{t('Withholding', 'الخصم والإضافة')}</th><th style={{ width: 120 }} title={t('Table/entertainment/stamp, etc. -- flat %, confirm with the tax advisor before relying on this for excise', 'جدول/ملاهي/دمغة وغيرها -- نسبة ثابتة، تأكد مع المستشار الضريبي قبل الاعتماد عليها لضريبة الاستهلاك')}>{t('Other tax', 'ضريبة أخرى')}</th><th style={{ width: 100 }}>{t('Cost center', 'مركز التكلفة')}</th><th style={{ width: 100 }}>{t('Project', 'المشروع')}</th><th style={{ width: 100 }}>{t('Sector', 'القطاع')}</th><th className="num">{t('Subtotal', 'الإجمالي الفرعي')}</th><th /></tr></thead>
          <tbody>{lines.map((l, i) => (
            <tr key={i}>
              <td><ProductSelect value={l.product} onChange={(v) => pickProduct(i, v)} disabled={!editable || !!l.purchase_line || !!l.sales_line}
                filter={kind === 'bills' && !l.purchase_line ? (p) => p.type !== 'stock' : undefined} /></td>
              <td><input value={l.description} onChange={(e) => setLine(i, { description: e.target.value })} disabled={!editable} /></td>
              <td><AccountSelect value={l.account} onChange={(v) => setLine(i, { account: v })} disabled={!editable || !!l.purchase_line} filter={(a) => !a.reconcilable} /></td>
              <td><input className="num" value={l.quantity} onChange={(e) => setLine(i, { quantity: e.target.value })} disabled={!editable} /></td>
              <td><input className="num" value={l.unit_price} onChange={(e) => setLine(i, { unit_price: e.target.value })} disabled={!editable} /></td>
              <td><input className="num" value={l.discount_pct} onChange={(e) => setLine(i, { discount_pct: e.target.value })} disabled={!editable} /></td>
              <td className={`tax-required${!l.tax ? ' tax-missing' : ''}`}><TaxSelect scope={cfg.scope} value={l.tax} onChange={(v) => setLine(i, { tax: v })} disabled={!editable} /></td>
              <td><WhtSelect scope={cfg.scope} value={l.withholding_tax} onChange={(v) => setLine(i, { withholding_tax: v })} disabled={!editable} /></td>
              <td><OtherTaxSelect scope={cfg.scope} value={l.other_tax} onChange={(v) => setLine(i, { other_tax: v })} disabled={!editable} /></td>
              <td><CostCenterSelect value={l.cost_center} onChange={(v) => setLine(i, { cost_center: v })} disabled={!editable} /></td>
              <td><ProjectSelect value={l.project} onChange={(v) => setLine(i, { project: v })} disabled={!editable} /></td>
              <td><SectorSelect value={l.sector} onChange={(v) => setLine(i, { sector: v })} disabled={!editable} /></td>
              <td className="num">{money(calc(l).sub)}</td>
              <td>{editable && <button className="sm ghost" onClick={() => setLines(lines.filter((_, j) => j !== i))}>✕</button>}</td>
            </tr>))}
          </tbody>
        </table></div>
        <div className="balance-bar">
          {editable && <button className="sm" style={{ marginInlineEnd: 'auto' }} onClick={() => setLines([...lines, { product: null, description: '', account: null, quantity: '1', unit_price: '0', discount_pct: '0', tax: null, withholding_tax: partnerWht, other_tax: null, cost_center: null, project: null, sector: null }])}>{t('+ Add line', '+ إضافة سطر')}</button>}
          <span>{t('Untaxed', 'غير خاضع')} <b>{money(totals.sub)}</b></span><span>{t('VAT', 'ض.ق.م')} <b>{money(totals.tax)}</b></span>
          {totals.other > 0 && <span>{t('Other tax', 'ضريبة أخرى')} <b>{money(totals.other)}</b></span>}
          {totals.wht > 0 && <span>{t('Withholding', 'الخصم والإضافة')} <b>({money(totals.wht)})</b></span>}
          <span>{kind === 'invoices' ? t('Due from customer', 'مستحق من العميل') : t('Payable to vendor', 'مستحق للمورد')} <b>{money(totals.sub + totals.tax + totals.other - totals.wht, h.currency)}</b></span>
          {d?.state === 'posted' && <span className="bad">{t(`Due ${money(d.amount_residual, d.currency)}`, `مستحق ${money(d.amount_residual, d.currency)}`)}</span>}
        </div>
      </div>
      <Field label={t('Notes', 'ملاحظات')}><textarea rows={2} value={h.notes} onChange={(e) => setH({ ...h, notes: e.target.value })} disabled={!editable} /></Field>
      {d?.allocations?.length > 0 && <div className="card"><div className="card-head"><h3>{t('Payments & credits applied', 'المدفوعات والمرتجعات المطبّقة')}</h3></div>
        <DataTable rows={d.allocations} cols={[
          { key: 'date', title: t('Date', 'التاريخ'), render: (a) => fmtDate(a.date) },
          { key: 'src', title: t('Source', 'المصدر'), render: (a) => a.payment_number || a.credit_note_number || a.invoice_number },
          { key: 'fx', title: t('FX difference', 'فرق الصرف'), render: (a) => a.fx_entry_number || '—' },
          { key: 'amount', title: t('Amount', 'المبلغ'), num: true, render: (a) => money(a.amount) }]} /></div>}
      {d?.state === 'posted' && h.currency !== company?.base_currency && <div className="muted">{t(`Booked at rate ${num(d.rate)} → ${money(d.amount_total_base, company?.base_currency)}`, `مُسجَّل بسعر صرف ${num(d.rate)} ← ${money(d.amount_total_base, company?.base_currency)}`)}</div>}
      {d?.id && <Attachments type="billing.invoice" id={d.id} canEdit={can(`${cfg.p}.create`)} />}
      {showEntry && <EntryById id={d.journal_entry} onClose={() => setShowEntry(false)} />}
      {pay && <RegisterPayment base={cfg.base} doc={d} onClose={() => setPay(false)} onDone={(inv: any) => { setPay(false); setD(inv); onChanged() }} />}
      {writeOff && <WriteOffDialog base={cfg.base} doc={d} onClose={() => setWriteOff(false)} onDone={(inv: any) => { setWriteOff(false); setD(inv); onChanged() }} />}
      {refund && <RefundDialog base={cfg.base} doc={d} label={refundLabel} onClose={() => setRefund(false)} onDone={(r: any) => { setRefund(false); onChanged(); setD(r) }} />}
      {email && <SendInvoiceEmailDialog base={cfg.base} doc={d} onClose={() => setEmail(false)} />}
    </Modal>
  )
}

function SendInvoiceEmailDialog({ base, doc, onClose }: any) {
  const { t } = useLang()
  const [f, setF] = useState({ to: '', cc: '', subject: '', message: '' })
  const { run, busy } = useAction()
  const go = async () => {
    const list = (s: string) => s.split(',').map((x) => x.trim()).filter(Boolean)
    const payload: any = { message: f.message }
    if (f.to.trim()) payload.to = list(f.to)
    if (f.cc.trim()) payload.cc = list(f.cc)
    if (f.subject.trim()) payload.subject = f.subject
    const r = await run(() => post(`${base}${doc.id}/email/`, payload), t('Queued for sending', 'في طابور الإرسال'))
    if (r) onClose()
  }
  return (
    <Modal title={t(`Send by email — ${doc.number}`, `إرسال بالبريد الإلكتروني — ${doc.number}`)} onClose={onClose}
      footer={<><button onClick={onClose}>{t('Cancel', 'إلغاء')}</button><button className="primary" disabled={busy} onClick={go}>{t('Send', 'إرسال')}</button></>}>
      <Field label={t('To', 'إلى')} hint={t('Comma-separated. Leave blank to use the email on file for this partner.', 'مفصولة بفواصل. اتركها فارغة لاستخدام البريد الإلكتروني المسجل لهذا الشريك.')}>
        <input value={f.to} onChange={(e) => setF({ ...f, to: e.target.value })} />
      </Field>
      <Field label={t('Cc', 'نسخة')}><input value={f.cc} onChange={(e) => setF({ ...f, cc: e.target.value })} /></Field>
      <Field label={t('Subject', 'الموضوع')} hint={t('Leave blank for the default subject.', 'اتركه فارغًا للموضوع الافتراضي.')}>
        <input value={f.subject} onChange={(e) => setF({ ...f, subject: e.target.value })} />
      </Field>
      <Field label={t('Message', 'الرسالة')}><textarea rows={3} value={f.message} onChange={(e) => setF({ ...f, message: e.target.value })} /></Field>
    </Modal>
  )
}

function RefundDialog({ base, doc, label, onClose, onDone }: any) {
  const { t, lang } = useLang()
  const [f, setF] = useState({ reason_code: '', reason: '', return_to_stock: false })
  const { run, busy } = useAction()
  const needsReason = f.reason_code === 'other'
  const go = async () => { const r = await run(() => post(`${base}${doc.id}/refund/`, f), lang === 'ar' ? `تم إنشاء مسودة ${label}` : `${label} draft created`); if (r) onDone(r) }
  return (
    <Modal title={t(`Create ${label} — ${doc.number}`, `إنشاء ${label} — ${doc.number}`)} onClose={onClose}
      footer={<><button onClick={onClose}>{t('Cancel', 'إلغاء')}</button><button className="primary" disabled={busy || !f.reason_code || (needsReason && !f.reason.trim())} onClick={go}>{t('Create draft', 'إنشاء مسودة')}</button></>}>
      <Field label={t('Reason', 'السبب')} hint={t('Required -- lets returns be analysed and policed, not just explained after the fact.', 'مطلوب -- يسمح بتحليل المرتجعات وضبطها، لا مجرد تفسيرها بعد وقوعها.')}>
        <select value={f.reason_code} onChange={(e) => setF({ ...f, reason_code: e.target.value })}>
          <option value="">{t('Select a reason…', 'اختر سببًا…')}</option>
          {REFUND_REASONS.map(([k, en, ar]) => <option key={k} value={k}>{t(en, ar)}</option>)}
        </select>
      </Field>
      <Field label={needsReason ? t('Explain (required)', 'اشرح (مطلوب)') : t('Notes (optional)', 'ملاحظات (اختياري)')}>
        <textarea rows={2} value={f.reason} onChange={(e) => setF({ ...f, reason: e.target.value })} />
      </Field>
      <Field label={t('Goods physically returned to stock?', 'هل تم إرجاع البضاعة فعليًا للمخزون؟')}>
        <label className="row"><input type="checkbox" checked={f.return_to_stock} onChange={(e) => setF({ ...f, return_to_stock: e.target.checked })} /> {t('Create stock moves when posted (leave unchecked for price/allowance only)', 'إنشاء حركات مخزون عند الترحيل (اتركها غير مُفعّلة إذا كان الأمر مجرد خصم سعر)')}</label>
      </Field>
    </Modal>
  )
}

function WriteOffDialog({ base, doc, onClose, onDone }: any) {
  const { t } = useLang()
  const [f, setF] = useState({ amount: String(num(doc.amount_residual)), reason: '' })
  const { run, busy } = useAction()
  const go = async () => { const r = await run(() => post(`${base}${doc.id}/write-off/`, f), t('Invoice written off as bad debt', 'تمت كتابة الفاتورة كخسارة (دين معدوم)')); if (r) onDone(r.invoice) }
  return (
    <Modal title={`${t('Write off', 'كتابة كخسارة')} — ${doc.number}`} onClose={onClose} footer={<><button onClick={onClose}>{t('Cancel', 'إلغاء')}</button><button className="primary" disabled={busy} onClick={go}>{t('Write off', 'كتابة كخسارة')}</button></>}>
      <div className="alert warn">{t('Posts a bad-debt expense and settles this amount of the invoice. This cannot be undone.', 'يُسجّل مصروف ديون معدومة ويُسوّي هذا المبلغ من الفاتورة. لا يمكن التراجع عن هذا الإجراء.')}</div>
      <Field label={t(`Amount (${doc.currency})`, `المبلغ (${doc.currency})`)}><input className="num" value={f.amount} onChange={(e) => setF({ ...f, amount: e.target.value })} /></Field>
      <Field label={t('Reason', 'السبب')}><textarea rows={2} value={f.reason} onChange={(e) => setF({ ...f, reason: e.target.value })} /></Field>
    </Modal>
  )
}

function RegisterPayment({ base, doc, onClose, onDone }: any) {
  const { t } = useLang()
  const isRefund = doc.move_type.endsWith('refund')
  const [f, setF] = useState({ journal: null as number | null, amount: String(num(doc.amount_residual)), date: today(), reference: '' })
  const { run, busy } = useAction()
  const go = async () => { const r = await run(() => post(`${base}${doc.id}/register-payment/`, f), isRefund ? t('Refund posted and applied', 'تم ترحيل المرتجع وتطبيقه') : t('Payment posted and applied', 'تم ترحيل الدفعة وتطبيقها')); if (r) onDone(r.invoice) }
  return (
    <Modal title={`${isRefund ? t('Issue refund', 'صرف مرتجع') : t('Register payment', 'تسجيل دفعة')} — ${doc.number}`} onClose={onClose} footer={<><button onClick={onClose}>{t('Cancel', 'إلغاء')}</button><button className="primary" disabled={busy || !f.journal} onClick={go}>{isRefund ? t('Issue refund', 'صرف مرتجع') : t('Post payment', 'ترحيل الدفعة')}</button></>}>
      <Field label={t('Bank / cash journal', 'دفتر البنك / النقدية')}><JournalSelect types={['bank', 'cash']} value={f.journal} onChange={(v) => setF({ ...f, journal: v })} /></Field>
      <div className="grid form">
        <Field label={t(`Amount (${doc.currency})`, `المبلغ (${doc.currency})`)}><input className="num" value={f.amount} onChange={(e) => setF({ ...f, amount: e.target.value })} /></Field>
        <Field label={isRefund ? t('Refund date', 'تاريخ المرتجع') : t('Payment date', 'تاريخ الدفعة')}><input type="date" value={f.date} onChange={(e) => setF({ ...f, date: e.target.value })} /></Field>
      </div>
      <Field label={t('Bank reference / cheque no.', 'مرجع البنك / رقم الشيك')}><input value={f.reference} onChange={(e) => setF({ ...f, reference: e.target.value })} /></Field>
      <div className="muted">{t('Foreign-currency differences are posted automatically to realised FX gain/loss.', 'تُرحَّل فروق العملة الأجنبية تلقائيًا إلى أرباح/خسائر الصرف المحققة.')}</div>
    </Modal>
  )
}

const ETA_TONE: Record<string, string> = { valid: 'ok', submitted: 'info', pending: 'warn', invalid: 'bad', rejected: 'bad', failed: 'bad', cancel_requested: 'warn', cancelled: '' }
const ETA_STATE_AR: Record<string, string> = { valid: 'سارية', submitted: 'مُرسلة', pending: 'معلّقة', invalid: 'غير سارية', rejected: 'مرفوضة', failed: 'فشلت', cancel_requested: 'طلب إلغاء', cancelled: 'ملغاة' }
function EtaPanel({ doc, onChanged }: { doc: any; onChanged: (d: any) => void }) {
  const { can } = useAuth()
  const { t, lang } = useLang()
  const { run } = useAction()
  const e = doc.eta
  const reload = async () => onChanged(await get(`/invoices/${doc.id}/`))
  const act = async (path: string, body?: any, msg?: string) => { if (await run(() => post(`/eta-documents/${e.id}/${path}/`, body), msg)) reload() }
  return (
    <div className={`alert ${ETA_TONE[e.state] === 'bad' ? 'bad' : ETA_TONE[e.state] === 'ok' ? 'ok' : 'info'}`}>
      <div className="row"><b>{t('ETA e-invoice:', 'الفاتورة الإلكترونية (ETA):')}</b> <span className={`badge ${ETA_TONE[e.state]}`}>{lang === 'ar' ? (ETA_STATE_AR[e.state] ?? e.state) : e.state.replace('_', ' ')}</span>
        {e.uuid && <span className="mono" style={{ fontSize: 11 }}>UUID {e.uuid}</span>}<span style={{ flex: 1 }} />
        {e.url && <a href={e.url} target="_blank" rel="noreferrer">{t('Open on ETA portal ↗', 'فتح في بوابة مصلحة الضرائب ↗')}</a>}
        {['submitted', 'cancel_requested'].includes(e.state) && <button className="sm" onClick={() => act('refresh', undefined, t('Status refreshed', 'تم تحديث الحالة'))}>{t('Refresh status', 'تحديث الحالة')}</button>}
        {['invalid', 'rejected', 'failed'].includes(e.state) && can('einvoice.document.submit') && <button className="sm" onClick={() => act('resubmit', undefined, t('Resubmitted', 'تمت إعادة الإرسال'))}>{t('Fix data & resubmit', 'تصحيح البيانات وإعادة الإرسال')}</button>}
        {e.state === 'valid' && can('einvoice.document.cancel') && <button className="sm danger" onClick={() => { const reason = window.prompt(t('Cancellation reason (sent to ETA):', 'سبب الإلغاء (يُرسَل إلى مصلحة الضرائب):')); if (reason) act('cancel', { reason }, t('Cancellation requested', 'تم طلب الإلغاء')) }}>{t('Cancel on ETA', 'إلغاء في مصلحة الضرائب')}</button>}
      </div>
      {e.errors?.length > 0 && <pre className="mono" style={{ whiteSpace: 'pre-wrap', margin: '8px 0 0' }}>{JSON.stringify(e.errors, null, 1)}</pre>}
    </div>
  )
}
