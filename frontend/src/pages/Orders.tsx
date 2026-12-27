import { useMemo, useState } from 'react'
import { CurrencySelect, PartnerSelect, ProductSelect, SalesRepSelect, SimpleSelect, TaxSelect, WarehouseSelect } from '../components/pickers'
import { DataTable, Field, Modal, PageHead, StateBadge, useAction } from '../components/ui'
import { del, post, put } from '../lib/api'
import { useAuth } from '../lib/auth'
import { fmtDate, money, num, qty, today } from '../lib/format'
import { useFetch, useOptions } from '../lib/hooks'
import { useLang } from '../lib/i18n'
import { DocEditor } from './Documents'

type Kind = 'sales' | 'purchase'
const CFG = {
  sales: { titleEn: 'Sales Orders', titleAr: 'أوامر البيع', base: '/sales-orders/', p: 'sales.order', partner: 'customer' as const, scope: 'sale' as const, docEn: 'quotation', docAr: 'عرض سعر', move: 'deliver', moveLabelEn: 'Deliver', moveLabelAr: 'تسليم', done: 'qty_delivered', inv: 'create-invoice', invLabelEn: 'Create invoice', invLabelAr: 'إنشاء فاتورة', invPerm: 'billing.invoice.create', invKind: 'invoices' as const, ref: 'customer_reference', price: 'sale_price', tax: 'sale_tax' },
  purchase: { titleEn: 'Purchase Orders', titleAr: 'أوامر الشراء', base: '/purchase-orders/', p: 'purchasing.order', partner: 'vendor' as const, scope: 'purchase' as const, docEn: 'RFQ', docAr: 'طلب عرض سعر', move: 'receive', moveLabelEn: 'Receive goods', moveLabelAr: 'استلام البضاعة', done: 'qty_received', inv: 'create-bill', invLabelEn: 'Create vendor bill', invLabelAr: 'إنشاء فاتورة مورد', invPerm: 'billing.bill.create', invKind: 'bills' as const, ref: 'vendor_reference', price: 'purchase_price', tax: 'purchase_tax' },
}
const STATE_AR: Record<string, string> = { draft: 'مسودة', to_approve: 'بانتظار الاعتماد', approved: 'معتمد', confirmed: 'مؤكد', done: 'منتهٍ', cancelled: 'ملغى' }

export default function Orders({ kind }: { kind: Kind }) {
  const cfg = CFG[kind]
  const { can } = useAuth()
  const { t, lang } = useLang()
  const [f, setF] = useState({ search: '', state: '' })
  const { data, error, reload } = useFetch<any>(cfg.base, { ...f, page_size: 100 })
  const [open, setOpen] = useState<any>(null)
  return (
    <>
      <PageHead title={t(cfg.titleEn, cfg.titleAr)} sub={kind === 'sales' ? t('Quotation → confirmed order (credit check & approval) → delivery → invoice.', 'عرض سعر ← أمر مؤكد (فحص ائتماني واعتماد) ← تسليم ← فاتورة.') : t('RFQ → approved order → goods receipt → vendor bill (3-way match).', 'طلب عرض سعر ← أمر معتمد ← إيصال استلام البضاعة ← فاتورة مورد (مطابقة ثلاثية).')}
        actions={can(`${cfg.p}.create`) && <button className="primary" onClick={() => setOpen({})}>{t(`+ New ${cfg.docEn}`, `+ ${cfg.docAr} جديد`)}</button>} />
      {error && <div className="alert bad">{error}</div>}
      <div className="card">
        <div className="toolbar">
          <input placeholder={t('Search…', 'ابحث…')} value={f.search} onChange={(e) => setF({ ...f, search: e.target.value })} />
          <select value={f.state} onChange={(e) => setF({ ...f, state: e.target.value })}><option value="">{t('All states', 'كل الحالات')}</option>{['draft', 'to_approve', 'approved', 'confirmed', 'done', 'cancelled'].map((s) => <option key={s} value={s}>{lang === 'ar' ? STATE_AR[s] : s.replace('_', ' ')}</option>)}</select>
        </div>
        <DataTable rows={data?.results} onRow={setOpen} cols={[
          { key: 'number', title: t('Number', 'الرقم'), render: (r) => <span className="mono">{r.number || t(`${cfg.docEn} #${r.id}`, `${cfg.docAr} #${r.id}`)}</span> },
          { key: 'date', title: t('Date', 'التاريخ'), render: (r) => fmtDate(r.date) },
          { key: 'partner_name', title: kind === 'sales' ? t('Customer', 'العميل') : t('Vendor', 'المورد') },
          { key: 'progress', title: kind === 'sales' ? t('Delivered / invoiced', 'مُسلَّم / مُفوتَر') : t('Received / billed', 'مُستلَم / مُفوتَر'), render: (r) => {
            const q = r.lines.reduce((s: number, l: any) => s + num(l.quantity), 0)
            const m = r.lines.reduce((s: number, l: any) => s + num(l[cfg.done]), 0)
            const b = r.lines.reduce((s: number, l: any) => s + num(kind === 'sales' ? l.qty_invoiced : l.qty_billed), 0)
            return <span className="muted">{q ? Math.round((m / q) * 100) : 0}% / {q ? Math.round((b / q) * 100) : 0}%</span>
          } },
          { key: 'amount_total', title: t('Total', 'الإجمالي'), num: true, render: (r) => money(r.amount_total, r.currency) },
          { key: 'state', title: t('State', 'الحالة'), render: (r) => <StateBadge state={r.state === 'draft' ? 'draft' : r.state} /> },
        ]} />
      </div>
      {open && <OrderEditor kind={kind} order={open.id ? open : null} onClose={() => setOpen(null)} onChanged={reload} />}
    </>
  )
}

type L = { id?: number; product: number | null; description: string; quantity: string; unit_price: string; discount_pct: string; tax: number | null; [k: string]: any }

function OrderEditor({ kind, order, onClose, onChanged }: { kind: Kind; order: any; onClose: () => void; onChanged: () => void }) {
  const cfg = CFG[kind]
  const { can, company } = useAuth()
  const { t, lang } = useLang()
  const [o, setO] = useState<any>(order)
  const editable = !o || o.state === 'draft'
  const warehouses = useOptions<any>('/warehouses/')
  const [h, setH] = useState<any>(() => ({ partner: o?.partner ?? null, date: o?.date ?? today(), currency: o?.currency ?? company?.base_currency, warehouse: o?.warehouse ?? null, payment_term: o?.payment_term ?? null, [cfg.ref]: o?.[cfg.ref] ?? '', sales_rep: o?.sales_rep ?? null, notes: o?.notes ?? '' }))
  const [lines, setLines] = useState<L[]>(() => o ? o.lines.map((l: any) => ({ ...l, quantity: String(num(l.quantity)), unit_price: String(num(l.unit_price)), discount_pct: String(num(l.discount_pct)) })) : [])
  const products = useOptions<any>('/products/', { active: true })
  const taxes = useOptions<any>('/taxes/')
  const pById = useMemo(() => Object.fromEntries(products.map((p) => [p.id, p])), [products])
  const tById = useMemo(() => Object.fromEntries(taxes.map((tx) => [tx.id, tx])), [taxes])
  const [move, setMove] = useState(false)
  const [invoice, setInvoice] = useState<any>(null)
  const { run, busy } = useAction()
  const wh = h.warehouse ?? warehouses[0]?.id
  const moveLabel = lang === 'ar' ? cfg.moveLabelAr : cfg.moveLabelEn
  const invLabel = lang === 'ar' ? cfg.invLabelAr : cfg.invLabelEn
  const calc = (l: L) => { const g = num(l.quantity) * num(l.unit_price) * (1 - num(l.discount_pct) / 100); const tx = l.tax ? tById[l.tax] : null; const r = tx ? num(tx.rate) / 100 : 0; return tx?.price_include ? { sub: g / (1 + r), tax: g - g / (1 + r) } : { sub: g, tax: g * r } }
  const tot = lines.reduce((s, l) => { const c = calc(l); return { sub: s.sub + c.sub, tax: s.tax + c.tax } }, { sub: 0, tax: 0 })
  const setLine = (i: number, p: Partial<L>) => setLines((ls) => ls.map((l, j) => (j === i ? { ...l, ...p } : l)))
  const pick = (i: number, id: number | null) => { const p = id ? pById[id] : null; setLine(i, p ? { product: id, description: p.name, unit_price: String(num(p[cfg.price])), tax: p[cfg.tax] ?? null } : { product: null }) }
  const body = () => ({ ...h, warehouse: wh, lines: lines.map((l) => ({ product: l.product, description: l.description, quantity: l.quantity || '0', unit_price: l.unit_price || '0', discount_pct: l.discount_pct || '0', tax: l.tax })) })
  const save = async () => { const r = await run(() => (o ? put(`${cfg.base}${o.id}/`, body()) : post(cfg.base, body())), t('Saved', 'تم الحفظ')); if (r) { setO(r); onChanged() } return r }
  const confirm = async () => { const s = editable ? await save() : o; if (!s) return; const r = await run(() => post(`${cfg.base}${s.id}/confirm/`)); if (r) { setO(r); onChanged() } }
  const makeInvoice = async () => { const r = await run(() => post(`${cfg.base}${o.id}/${cfg.inv}/`, {}), t('Draft created', 'تم إنشاء مسودة')); if (r) setInvoice(r) }
  const outstandingMove = o?.lines?.some((l: any) => num(l.quantity) > num(l[cfg.done]))
  return (
    <Modal wide onClose={onClose} title={<>{o?.number || (o ? t(`${cfg.docEn} #${o.id}`, `${cfg.docAr} #${o.id}`) : t(`New ${cfg.docEn}`, `${cfg.docAr} جديد`))} {o && <StateBadge state={o.state} />}</>}
      footer={<>
        {o && editable && can(`${cfg.p}.create`) && <button className="danger" onClick={async () => { if (window.confirm(t('Delete?', 'حذف؟')) && await run(() => del(`${cfg.base}${o.id}/`)) !== undefined) { onChanged(); onClose() } }}>{t('Delete', 'حذف')}</button>}
        {o && ['draft', 'approved', 'confirmed', 'to_approve'].includes(o.state) && can(`${cfg.p}.cancel`) && <button className="danger" onClick={async () => { if (!window.confirm(t(`Cancel this ${cfg.docEn}?`, `إلغاء ${cfg.docAr} هذا؟`))) return; const r = await run(() => post(`${cfg.base}${o.id}/cancel/`, {}), t('Cancelled', 'ملغى')); if (r) { setO(r); onChanged() } }}>{t('Cancel order', 'إلغاء الأمر')}</button>}
        <span style={{ flex: 1 }} />
        {o?.state === 'confirmed' && outstandingMove && can('inventory.stock.move') && <button onClick={() => setMove(true)}>{moveLabel}</button>}
        {o?.state === 'confirmed' && can(cfg.invPerm) && <button onClick={makeInvoice}>{invLabel}</button>}
        {editable && can(`${cfg.p}.create`) && <button disabled={busy} onClick={save}>{t('Save', 'حفظ')}</button>}
        {(editable || o?.state === 'approved') && can(`${cfg.p}.confirm`) && <button className="primary" disabled={busy || !lines.length} onClick={confirm}>{t('Confirm order', 'تأكيد الأمر')}</button>}
      </>}>
      {o?.state === 'to_approve' && <div className="alert warn">{t('Above an approval threshold — waiting in the Approvals inbox.', 'يتجاوز حد الاعتماد — بانتظار في صندوق الموافقات.')}</div>}
      <div className="grid form">
        <Field label={kind === 'sales' ? t('Customer', 'العميل') : t('Vendor', 'المورد')}><PartnerSelect kind={cfg.partner} value={h.partner} onChange={(v) => setH({ ...h, partner: v })} disabled={!editable} /></Field>
        <Field label={t('Order date', 'تاريخ الأمر')}><input type="date" value={h.date} onChange={(e) => setH({ ...h, date: e.target.value })} disabled={!editable} /></Field>
        <Field label={t('Warehouse', 'المستودع')}><WarehouseSelect value={wh} onChange={(v) => setH({ ...h, warehouse: v })} disabled={!editable} /></Field>
        <Field label={t('Currency', 'العملة')}><CurrencySelect value={h.currency} onChange={(v) => setH({ ...h, currency: v })} disabled={!editable} /></Field>
        <Field label={t('Payment terms', 'شروط الدفع')}><SimpleSelect path="/payment-terms/" labelOf={(x) => x.name} value={h.payment_term} onChange={(v) => setH({ ...h, payment_term: v })} disabled={!editable} /></Field>
        <Field label={kind === 'sales' ? t('Customer PO / reference', 'أمر شراء العميل / المرجع') : t('Vendor quote reference', 'مرجع عرض سعر المورد')}><input value={h[cfg.ref]} onChange={(e) => setH({ ...h, [cfg.ref]: e.target.value })} disabled={!editable} /></Field>
        {kind === 'sales' && <Field label={t('Sales representative', 'مندوب المبيعات')}><SalesRepSelect value={h.sales_rep} onChange={(v) => setH({ ...h, sales_rep: v })} disabled={!editable} allowEmpty /></Field>}
      </div>
      <div className="card">
        <div className="table-wrap"><table className="data lines">
          <thead><tr><th style={{ width: '22%' }}>{t('Product', 'المنتج')}</th><th>{t('Description', 'الوصف')}</th><th className="num" style={{ width: 90 }}>{t('Qty', 'الكمية')}</th><th className="num" style={{ width: 120 }}>{t('Unit price', 'سعر الوحدة')}</th><th className="num" style={{ width: 70 }}>{t('Disc %', 'الخصم %')}</th><th style={{ width: 150 }}>{t('Tax', 'الضريبة')}</th><th className="num">{t('Subtotal', 'الإجمالي الفرعي')}</th>{o && o.state !== 'draft' && <><th className="num">{kind === 'sales' ? t('Delivered', 'مُسلَّم') : t('Received', 'مُستلَم')}</th><th className="num">{kind === 'sales' ? t('Invoiced', 'مُفوتَر') : t('Billed', 'مُفوتَر')}</th></>}<th /></tr></thead>
          <tbody>{lines.map((l, i) => (
            <tr key={i}>
              <td><ProductSelect value={l.product} onChange={(v) => pick(i, v)} disabled={!editable} /></td>
              <td><input value={l.description} onChange={(e) => setLine(i, { description: e.target.value })} disabled={!editable} /></td>
              <td><input className="num" value={l.quantity} onChange={(e) => setLine(i, { quantity: e.target.value })} disabled={!editable} /></td>
              <td><input className="num" value={l.unit_price} onChange={(e) => setLine(i, { unit_price: e.target.value })} disabled={!editable} /></td>
              <td><input className="num" value={l.discount_pct} onChange={(e) => setLine(i, { discount_pct: e.target.value })} disabled={!editable} /></td>
              <td><TaxSelect scope={cfg.scope} value={l.tax} onChange={(v) => setLine(i, { tax: v })} disabled={!editable} /></td>
              <td className="num">{money(calc(l).sub)}</td>
              {o && o.state !== 'draft' && <><td className="num">{qty(l[cfg.done])}</td><td className="num">{qty(kind === 'sales' ? l.qty_invoiced : l.qty_billed)}</td></>}
              <td>{editable && <button className="sm ghost" onClick={() => setLines(lines.filter((_, j) => j !== i))}>✕</button>}</td>
            </tr>))}</tbody>
        </table></div>
        <div className="balance-bar">
          {editable && <button className="sm" style={{ marginInlineEnd: 'auto' }} onClick={() => setLines([...lines, { product: null, description: '', quantity: '1', unit_price: '0', discount_pct: '0', tax: null }])}>{t('+ Add line', '+ إضافة سطر')}</button>}
          <span>{t('Untaxed', 'غير خاضع')} <b>{money(tot.sub)}</b></span><span>{t('Tax', 'الضريبة')} <b>{money(tot.tax)}</b></span><span>{t('Total', 'الإجمالي')} <b>{money(tot.sub + tot.tax, h.currency)}</b></span>
        </div>
      </div>
      {move && <MoveDialog kind={kind} order={o} onClose={() => setMove(false)} onDone={(no: any) => { setMove(false); setO(no); setLines(no.lines.map((l: any) => ({ ...l, quantity: String(num(l.quantity)), unit_price: String(num(l.unit_price)), discount_pct: String(num(l.discount_pct)) }))); onChanged() }} />}
      {invoice && <DocEditor kind={cfg.invKind} doc={invoice} onClose={() => setInvoice(null)} onChanged={onChanged} />}
    </Modal>
  )
}

function MoveDialog({ kind, order, onClose, onDone }: any) {
  const { t, lang } = useLang()
  const cfg = CFG[kind as Kind]
  const moveLabel = lang === 'ar' ? cfg.moveLabelAr : cfg.moveLabelEn
  const [q, setQ] = useState<Record<number, string>>(() => Object.fromEntries(order.lines.map((l: any) => [l.id, String(num(l.quantity) - num(l[cfg.done]))])))
  const [date, setDate] = useState(today())
  const { run, busy } = useAction()
  const go = async () => { const r = await run(() => post(`${cfg.base}${order.id}/${cfg.move}/`, { quantities: q, date }), kind === 'sales' ? t('Delivered — cost of goods sold posted', 'تم التسليم — تم ترحيل تكلفة البضاعة المباعة') : t('Received — inventory and GRNI posted', 'تم الاستلام — تم ترحيل المخزون والبضاعة المستلمة غير المفوترة')); if (r) onDone(r.order) }
  return (
    <Modal title={moveLabel} onClose={onClose} footer={<><button onClick={onClose}>{t('Cancel', 'إلغاء')}</button><button className="primary" disabled={busy} onClick={go}>{t('Validate', 'تأكيد')}</button></>}>
      <Field label={t('Date', 'التاريخ')}><input type="date" value={date} onChange={(e) => setDate(e.target.value)} /></Field>
      <table className="data"><thead><tr><th>{t('Product', 'المنتج')}</th><th className="num">{t('Outstanding', 'المتبقي')}</th><th className="num">{t('Quantity now', 'الكمية الآن')}</th></tr></thead>
        <tbody>{order.lines.map((l: any) => <tr key={l.id}><td>{l.product_sku} {l.description}</td><td className="num">{qty(num(l.quantity) - num(l[cfg.done]))}</td><td className="num"><input className="num" style={{ width: 100 }} value={q[l.id] ?? ''} onChange={(e) => setQ({ ...q, [l.id]: e.target.value })} /></td></tr>)}</tbody></table>
    </Modal>
  )
}
