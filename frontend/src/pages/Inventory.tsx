import { useState } from 'react'
import { AccountSelect, PartnerSelect, ProductSelect, SimpleSelect, TaxSelect, WarehouseSelect } from '../components/pickers'
import { DataTable, Export, Field, Modal, PageHead, Tabs, useAction, useToast } from '../components/ui'
import { patch, post } from '../lib/api'
import { useAuth } from '../lib/auth'
import { fmtDate, label, money, num, qty, today, yearStart } from '../lib/format'
import { invalidateOptions, useFetch } from '../lib/hooks'
import { useLang } from '../lib/i18n'

// Mirrors apps.inventory.models.CountRootCause -- keep in sync with the backend choices.
// Item #33: a count adjustment large enough to need approval must also carry a structured,
// reportable root cause, not just a free-text afterthought (same rationale as item #32's
// ReturnReason). Required only once the variance crosses the approval threshold -- enforced
// server-side, since that threshold is a per-company ApprovalRule the frontend doesn't know.
const COUNT_ROOT_CAUSES: [string, string, string][] = [
  ['counting_error', 'Counting / data-entry error', 'خطأ عد / إدخال بيانات'],
  ['theft_shrinkage', 'Theft or shrinkage', 'سرقة أو عجز'],
  ['damage_breakage', 'Damage or breakage', 'تلف أو كسر'],
  ['receiving_error', 'Receiving error (wrong quantity booked in)', 'خطأ استلام (كمية خاطئة تم تسجيلها)'],
  ['system_error', 'System / posting error', 'خطأ نظام / ترحيل'],
  ['expiry_waste', 'Expiry or waste', 'انتهاء صلاحية أو هدر'],
  ['other', 'Other (explain in notes)', 'أخرى (اشرح في الملاحظات)'],
]
const PRODUCT_TYPE_AR: Record<string, string> = { stock: 'مخزون', consumable: 'مستهلك', service: 'خدمة' }
const DIRECTION_AR: Record<string, string> = { in: 'وارد', out: 'صادر' }

export function Products() {
  const { can } = useAuth()
  const { t, lang } = useLang()
  const [search, setSearch] = useState('')
  const { data, error, reload } = useFetch<any>('/products/', { search, page_size: 200 })
  const [edit, setEdit] = useState<any>(null)
  return (
    <>
      <PageHead title={t('Products', 'المنتجات')} sub={t('Stockable products are tracked and valued (FIFO or weighted average, set on the category).', 'تُتابع المنتجات المخزونة وتُقيَّم (FIFO أو المتوسط المرجّح، يُحدَّد في الفئة).')} actions={can('inventory.product.manage') && <button className="primary" onClick={() => setEdit({})}>{t('+ New product', '+ منتج جديد')}</button>} />
      {error && <div className="alert bad">{error}</div>}
      <div className="card">
        <div className="toolbar"><input placeholder={t('Search SKU, name, barcode…', 'ابحث بالرمز، الاسم، الباركود…')} value={search} onChange={(e) => setSearch(e.target.value)} /></div>
        <DataTable rows={data?.results} onRow={setEdit} cols={[
          { key: 'sku', title: t('SKU', 'الرمز'), render: (r) => <span className="mono">{r.sku}</span> }, { key: 'name', title: t('Name', 'الاسم') },
          { key: 'type', title: t('Type', 'النوع'), render: (r) => lang === 'ar' ? (PRODUCT_TYPE_AR[r.type] ?? label(r.type)) : label(r.type) }, { key: 'category_name', title: t('Category', 'الفئة') },
          { key: 'sale_price', title: t('Sale price', 'سعر البيع'), num: true, render: (r) => money(r.sale_price) },
          { key: 'qty_on_hand', title: t('On hand', 'المتاح'), num: true, render: (r) => r.type === 'stock' ? <>{qty(r.qty_on_hand)} {num(r.qty_on_hand) <= num(r.reorder_level) && num(r.reorder_level) > 0 && <span className="badge warn">{t('Reorder', 'إعادة طلب')}</span>}</> : '—' },
          { key: 'average_cost', title: t('Unit cost', 'تكلفة الوحدة'), num: true, render: (r) => r.type === 'stock' ? money(r.average_cost, undefined, 4) : '—' },
        ]} />
      </div>
      {edit && <ProductForm initial={edit} onClose={() => setEdit(null)} onSaved={() => { setEdit(null); invalidateOptions(); reload() }} />}
    </>
  )
}

function ProductForm({ initial, onClose, onSaved }: any) {
  const { t } = useLang()
  const [f, setF] = useState<any>({ sku: '', name: '', name_ar: '', barcode: '', type: 'stock', category: null, uom: 'Unit', sale_price: '0', purchase_price: '0', sale_tax: null, purchase_tax: null, income_account: null, expense_account: null, reorder_level: '0', active: true, eta_item_type: 'EGS', eta_item_code: '', eta_unit_type: 'EA', ...initial })
  const { run, busy } = useAction()
  const set = (k: string, v: any) => setF({ ...f, [k]: v })
  const save = async () => { const { id, qty_on_hand, average_cost, category_name, ...b } = f; void qty_on_hand; void average_cost; void category_name; const r = await run(() => (id ? patch(`/products/${id}/`, b) : post('/products/', b)), t('Saved', 'تم الحفظ')); if (r) onSaved() }
  return (
    <Modal title={f.id ? f.name : t('New product', 'منتج جديد')} onClose={onClose} footer={<><button onClick={onClose}>{t('Cancel', 'إلغاء')}</button><button className="primary" disabled={busy} onClick={save}>{t('Save', 'حفظ')}</button></>}>
      <div className="grid form">
        <Field label={t('SKU', 'الرمز')}><input className="mono" value={f.sku} onChange={(e) => set('sku', e.target.value)} /></Field>
        <Field label={t('Barcode', 'الباركود')}><input value={f.barcode} onChange={(e) => set('barcode', e.target.value)} /></Field>
      </div>
      <Field label={t('Name', 'الاسم')}><input value={f.name} onChange={(e) => set('name', e.target.value)} /></Field>
      <Field label="الاسم بالعربية"><input dir="rtl" value={f.name_ar} onChange={(e) => set('name_ar', e.target.value)} /></Field>
      <div className="grid form">
        <Field label={t('ETA item type', 'نوع الصنف لدى مصلحة الضرائب')}><select value={f.eta_item_type} onChange={(e) => set('eta_item_type', e.target.value)}><option value="EGS">{t('EGS (internal code)', 'EGS (كود داخلي)')}</option><option value="GS1">{t('GS1 (barcode)', 'GS1 (باركود)')}</option></select></Field>
        <Field label={t('ETA item code', 'كود الصنف لدى مصلحة الضرائب')} hint={t('As registered on the ETA portal', 'كما هو مسجَّل في بوابة مصلحة الضرائب')}><input className="mono" value={f.eta_item_code} onChange={(e) => set('eta_item_code', e.target.value)} /></Field>
        <Field label={t('ETA unit', 'وحدة مصلحة الضرائب')} hint="EA, KGM, LTR, MTR, BOX…"><input value={f.eta_unit_type} onChange={(e) => set('eta_unit_type', e.target.value)} /></Field>
        <Field label={t('Type', 'النوع')}><select value={f.type} onChange={(e) => set('type', e.target.value)}><option value="stock">{t('Stockable', 'مخزون')}</option><option value="consumable">{t('Consumable', 'مستهلك')}</option><option value="service">{t('Service', 'خدمة')}</option></select></Field>
        <Field label={t('Category', 'الفئة')} hint={t('Sets costing method and GL accounts', 'يحدد طريقة التكلفة وحسابات الأستاذ العام')}><SimpleSelect allowEmpty={false} path="/product-categories/" labelOf={(c) => `${c.name} (${c.cost_method})`} value={f.category} onChange={(v) => set('category', v)} /></Field>
        <Field label={t('Unit of measure', 'وحدة القياس')}><input value={f.uom} onChange={(e) => set('uom', e.target.value)} /></Field>
        <Field label={t('Sale price', 'سعر البيع')}><input className="num" value={f.sale_price} onChange={(e) => set('sale_price', e.target.value)} /></Field>
        <Field label={t('Purchase price', 'سعر الشراء')}><input className="num" value={f.purchase_price} onChange={(e) => set('purchase_price', e.target.value)} /></Field>
        <Field label={t('Reorder level', 'مستوى إعادة الطلب')}><input className="num" value={f.reorder_level} onChange={(e) => set('reorder_level', e.target.value)} /></Field>
        <Field label={t('Sales tax', 'ضريبة المبيعات')}><TaxSelect scope="sale" value={f.sale_tax} onChange={(v) => set('sale_tax', v)} /></Field>
        <Field label={t('Purchase tax', 'ضريبة المشتريات')}><TaxSelect scope="purchase" value={f.purchase_tax} onChange={(v) => set('purchase_tax', v)} /></Field>
        <Field label={t('Income account (override)', 'حساب الإيراد (تجاوز)')}><AccountSelect allowEmpty value={f.income_account} onChange={(v) => set('income_account', v)} filter={(a) => a.account_class === 'income'} /></Field>
        <Field label={t('Expense account (override)', 'حساب المصروف (تجاوز)')}><AccountSelect allowEmpty value={f.expense_account} onChange={(v) => set('expense_account', v)} filter={(a) => a.account_class === 'expense'} /></Field>
      </div>
      <label className="check"><input type="checkbox" checked={f.active} onChange={(e) => set('active', e.target.checked)} />{t('Active', 'نشط')}</label>
    </Modal>
  )
}

export function Stock() {
  const { can } = useAuth()
  const { t, lang } = useLang()
  const [tab, setTab] = useState('levels')
  const levels = useFetch<any>('/stock-levels/', { page_size: 500 })
  const levelsError = levels.error
  const moves = useFetch<any>('/stock-moves/', { page_size: 200 })
  const warehouses = useFetch<any>('/warehouses/')
  const consignment = useFetch<any>('/reports/consignment-stock/')
  const [stmtFrom, setStmtFrom] = useState(yearStart())
  const [stmtTo, setStmtTo] = useState(today())
  const statement = useFetch<any>('/reports/consignment-statement/', { date_from: stmtFrom, date_to: stmtTo })
  const [op, setOp] = useState<string | null>(null)
  const [whEdit, setWhEdit] = useState<any>(null)
  const reload = () => { levels.reload(); moves.reload(); warehouses.reload(); consignment.reload(); statement.reload() }
  return (
    <>
      <PageHead title={t('Stock & Moves', 'المخزون والحركات')} sub={t('Every movement posts to the general ledger at cost.', 'تُرحَّل كل حركة إلى الأستاذ العام بالتكلفة.')}
        actions={<>{can('inventory.stock.adjust') && <><button onClick={() => setOp('opening')}>{t('Opening stock', 'مخزون افتتاحي')}</button><button onClick={() => setOp('adjust')}>{t('Count adjustment', 'تسوية جرد')}</button></>}{can('inventory.stock.move') && <button onClick={() => setOp('transfer')}>{t('Transfer', 'تحويل')}</button>}{can('inventory.stock.move') && <><button onClick={() => setOp('consignment-receive')}>{t('Consignment in', 'أمانة واردة')}</button><button onClick={() => setOp('consignment-return')}>{t('Consignment out', 'أمانة صادرة')}</button></>}</>} />
      {levelsError && <div className="alert bad">{levelsError}</div>}
      <Tabs tabs={[['levels', t('Stock on hand', 'المخزون المتاح')], ['moves', t('Movements', 'الحركات')], ['warehouses', t('Warehouses', 'المستودعات')], ['consignment', t('Consignment', 'الأمانة')]]} value={tab} onChange={setTab} />
      <div className="card">
        {tab === 'levels' && <DataTable rows={levels.data?.results} cols={[{ key: 'product_sku', title: t('SKU', 'الرمز') }, { key: 'product_name', title: t('Product', 'المنتج') }, { key: 'warehouse_code', title: t('Warehouse', 'المستودع') }, { key: 'quantity', title: t('On hand', 'المتاح'), num: true, render: (r) => qty(r.quantity) }]} />}
        {tab === 'moves' && <DataTable rows={moves.data?.results} cols={[
            { key: 'date', title: t('Date', 'التاريخ'), render: (r) => fmtDate(r.date) }, { key: 'number', title: t('Number', 'الرقم'), render: (r) => <span className="mono">{r.number}</span> },
            { key: 'move_type', title: t('Type', 'النوع'), render: (r) => label(r.move_type) }, { key: 'product_sku', title: t('Product', 'المنتج') }, { key: 'warehouse_code', title: t('WH', 'المستودع') },
            { key: 'quantity', title: t('Qty', 'الكمية'), num: true, render: (r) => qty(r.quantity) }, { key: 'unit_cost', title: t('Unit cost', 'تكلفة الوحدة'), num: true, render: (r) => money(r.unit_cost, undefined, 4) },
            { key: 'value', title: t('Value', 'القيمة'), num: true, render: (r) => money(r.value) }, { key: 'reference', title: t('Reference', 'المرجع') }, { key: 'entry_number', title: t('GL entry', 'قيد الأستاذ'), render: (r) => <span className="mono">{r.entry_number || '—'}</span> }]} />}
        {tab === 'warehouses' && <>
          {can('inventory.product.manage') && <div className="toolbar"><button className="primary" onClick={() => setWhEdit({})}>{t('+ New warehouse', '+ مستودع جديد')}</button></div>}
          <DataTable rows={warehouses.data} onRow={can('inventory.product.manage') ? setWhEdit : undefined} cols={[
            { key: 'code', title: t('Code', 'الرمز'), render: (r) => <span className="mono">{r.code}</span> }, { key: 'name', title: t('Name', 'الاسم') },
            { key: 'is_consignment', title: t('Consignment', 'الأمانة'), render: (r) => r.is_consignment ? `${lang === 'ar' ? (DIRECTION_AR[r.consignment_direction] ?? label(r.consignment_direction)) : label(r.consignment_direction)} · ${r.consignment_partner_name || '—'}` : '—' },
            { key: 'active', title: t('Active', 'نشط'), render: (r) => r.active ? t('Yes', 'نعم') : t('No', 'لا') }]} />
        </>}
        {tab === 'consignment' && <>
          <div className="alert info">{t("Consignment-in stock belongs to the partner, not us -- it is tracked by quantity only and never valued or posted to the GL. The sale or settlement with the consignor is booked separately through a normal invoice or vendor bill. Consignment-out stock (ours, held at a partner's site) is valued and posted exactly like any other warehouse -- use Transfer to move it there.",
                                     'مخزون الأمانة الواردة يخص الطرف الآخر، لا نحن -- يُتابَع بالكمية فقط ولا يُقيَّم أو يُرحَّل إلى الأستاذ العام. يُسجَّل البيع أو التسوية مع المؤمِّن بشكل منفصل عبر فاتورة أو فاتورة مورد عادية. مخزون الأمانة الصادرة (ملكنا، موجود في موقع الطرف الآخر) يُقيَّم ويُرحَّل كأي مستودع آخر -- استخدم "تحويل" لنقله إلى هناك.')}</div>
          <div className="toolbar"><span style={{ flex: 1 }} /><Export name="consignment-stock" rows={consignment.data || []} cols={[
            { key: 'warehouse', title: t('Warehouse', 'المستودع') }, { key: 'direction', title: t('Direction', 'الاتجاه') }, { key: 'partner', title: t('Partner', 'الطرف') },
            { key: 'product', title: t('SKU', 'الرمز') }, { key: 'product_name', title: t('Product', 'المنتج') }, { key: 'quantity', title: t('Qty on hand', 'الكمية المتاحة') }]} /></div>
          <DataTable rows={consignment.data} cols={[
            { key: 'warehouse', title: t('Warehouse', 'المستودع') }, { key: 'direction', title: t('Direction', 'الاتجاه'), render: (r) => lang === 'ar' ? (DIRECTION_AR[r.direction] ?? label(r.direction)) : label(r.direction) },
            { key: 'partner', title: t('Partner', 'الطرف') }, { key: 'product', title: t('SKU', 'الرمز') }, { key: 'product_name', title: t('Product', 'المنتج') },
            { key: 'quantity', title: t('Qty on hand', 'الكمية المتاحة'), num: true, render: (r) => qty(r.quantity) }]} />

          <h3 style={{ marginTop: 24 }}>{t('Reconciliation statement', 'كشف التسوية الدورية')}</h3>
          <p className="muted">{t('Opening balance, what moved in/out, and the resulting closing balance for each consignment warehouse over the period.', 'الرصيد الافتتاحي، ما تحرك وارداً/صادراً، والرصيد الختامي الناتج لكل مستودع أمانة خلال الفترة.')}</p>
          <div className="toolbar">
            <label className="row">{t('From', 'من')} <input type="date" value={stmtFrom} onChange={(e) => setStmtFrom(e.target.value)} /></label>
            <label className="row">{t('To', 'إلى')} <input type="date" value={stmtTo} onChange={(e) => setStmtTo(e.target.value)} /></label>
            <span style={{ flex: 1 }} /><Export name="consignment-statement" rows={statement.data || []} cols={[
              { key: 'warehouse', title: t('Warehouse', 'المستودع') }, { key: 'direction', title: t('Direction', 'الاتجاه') }, { key: 'partner', title: t('Partner', 'الطرف') },
              { key: 'product', title: t('SKU', 'الرمز') }, { key: 'product_name', title: t('Product', 'المنتج') }, { key: 'opening_qty', title: t('Opening', 'افتتاحي') },
              { key: 'received_qty', title: t('Received', 'وارد') }, { key: 'returned_or_sold_qty', title: t('Returned/sold', 'مرتجع/مباع') }, { key: 'closing_qty', title: t('Closing', 'ختامي') }]} />
          </div>
          {statement.error && <div className="alert bad">{statement.error}</div>}
          <DataTable rows={statement.data} cols={[
            { key: 'warehouse', title: t('Warehouse', 'المستودع') }, { key: 'direction', title: t('Direction', 'الاتجاه'), render: (r) => lang === 'ar' ? (DIRECTION_AR[r.direction] ?? label(r.direction)) : label(r.direction) },
            { key: 'partner', title: t('Partner', 'الطرف') }, { key: 'product', title: t('SKU', 'الرمز') }, { key: 'product_name', title: t('Product', 'المنتج') },
            { key: 'opening_qty', title: t('Opening', 'افتتاحي'), num: true, render: (r) => qty(r.opening_qty) },
            { key: 'received_qty', title: t('Received', 'وارد'), num: true, render: (r) => qty(r.received_qty) },
            { key: 'returned_or_sold_qty', title: t('Returned/sold', 'مرتجع/مباع'), num: true, render: (r) => qty(r.returned_or_sold_qty) },
            { key: 'closing_qty', title: t('Closing', 'ختامي'), num: true, render: (r) => qty(r.closing_qty) }]} />
        </>}
      </div>
      {op && <StockOp op={op} onClose={() => setOp(null)} onDone={() => { setOp(null); reload() }} />}
      {whEdit && <WarehouseForm initial={whEdit} onClose={() => setWhEdit(null)} onSaved={() => { setWhEdit(null); invalidateOptions(); reload() }} />}
    </>
  )
}

function WarehouseForm({ initial, onClose, onSaved }: any) {
  const { t } = useLang()
  const [f, setF] = useState<any>({ code: '', name: '', address: '', active: true, is_consignment: false, consignment_direction: '', consignment_partner: null, ...initial })
  const { run, busy } = useAction()
  const set = (k: string, v: any) => setF({ ...f, [k]: v })
  const save = async () => {
    const { id, consignment_partner_name, ...b } = f; void consignment_partner_name
    if (!b.is_consignment) { b.consignment_direction = ''; b.consignment_partner = null }
    const r = await run(() => (id ? patch(`/warehouses/${id}/`, b) : post('/warehouses/', b)), t('Saved', 'تم الحفظ'))
    if (r) onSaved()
  }
  return (
    <Modal title={f.id ? f.name : t('New warehouse', 'مستودع جديد')} onClose={onClose} footer={<><button onClick={onClose}>{t('Cancel', 'إلغاء')}</button><button className="primary" disabled={busy} onClick={save}>{t('Save', 'حفظ')}</button></>}>
      <div className="grid form">
        <Field label={t('Code', 'الرمز')}><input className="mono" value={f.code} onChange={(e) => set('code', e.target.value)} /></Field>
        <Field label={t('Name', 'الاسم')}><input value={f.name} onChange={(e) => set('name', e.target.value)} /></Field>
      </div>
      <Field label={t('Address', 'العنوان')}><input value={f.address} onChange={(e) => set('address', e.target.value)} /></Field>
      <label className="check"><input type="checkbox" checked={f.active} onChange={(e) => set('active', e.target.checked)} />{t('Active', 'نشط')}</label>
      <label className="check"><input type="checkbox" checked={f.is_consignment} onChange={(e) => set('is_consignment', e.target.checked)} />{t('Consignment warehouse', 'مستودع أمانة')}</label>
      {f.is_consignment && <div className="grid form">
        <Field label={t('Direction', 'الاتجاه')} hint={t("'In' = a partner's goods held here, we don't own them. 'Out' = our own goods held at the partner's site.", '"وارد" = بضاعة طرف آخر محفوظة هنا، لا نملكها. "صادر" = بضاعتنا محفوظة في موقع الطرف الآخر.')}>
          <select value={f.consignment_direction} onChange={(e) => set('consignment_direction', e.target.value)}>
            <option value="">{t('Select…', 'اختر…')}</option>
            <option value="in">{t('In — held here, owned by the partner', 'وارد — محفوظ هنا، مملوك للطرف الآخر')}</option>
            <option value="out">{t('Out — held by the partner, owned by us', 'صادر — محفوظ عند الطرف الآخر، مملوك لنا')}</option>
          </select>
        </Field>
        <Field label={t('Partner', 'الطرف')}><PartnerSelect value={f.consignment_partner} onChange={(v) => set('consignment_partner', v)} /></Field>
      </div>}
    </Modal>
  )
}

function StockOp({ op, onClose, onDone }: any) {
  const { t, lang } = useLang()
  const isConsignment = op === 'consignment-receive' || op === 'consignment-return'
  const [f, setF] = useState<any>({ product: null, warehouse: null, date: today(), quantity: '', counted_qty: '', unit_cost: '', to_warehouse: null, counter_account: null, partner: null, reason: '', root_cause_code: '' })
  const { run, busy } = useAction()
  const toast = useToast()
  const set = (k: string, v: any) => setF({ ...f, [k]: v })
  const go = async () => {
    const b = Object.fromEntries(Object.entries(f).filter(([, v]) => v !== '' && v !== null))
    const r = await run(() => post(`/stock-moves/${op}/`, b))
    if (r) {
      if (r.pending_approval) toast(t('Submitted for approval', 'تم الإرسال للاعتماد'), 'ok')
      else toast(t('Done', 'تم'), 'ok')
      onDone()
    }
  }
  const title = (lang === 'ar'
    ? { opening: 'مخزون افتتاحي', adjust: 'تسوية جرد مخزون', transfer: 'تحويل بين مستودعات', 'consignment-receive': 'أمانة واردة — استلام بضاعة', 'consignment-return': 'أمانة واردة — بضاعة مباعة/مرتجعة' }
    : { opening: 'Opening stock', adjust: 'Inventory count adjustment', transfer: 'Warehouse transfer', 'consignment-receive': 'Consignment in — goods received', 'consignment-return': 'Consignment in — goods sold/returned' })[op as string]
  return (
    <Modal title={title} onClose={onClose} footer={<><button onClick={onClose}>{t('Cancel', 'إلغاء')}</button><button className="primary" disabled={busy} onClick={go}>{t('Validate', 'تأكيد')}</button></>}>
      {isConsignment && <div className="alert info">{t('Quantity only — this never affects valuation or the general ledger, since the goods belong to the partner, not us.', 'بالكمية فقط — لا يؤثر هذا على التقييم أو الأستاذ العام، لأن البضاعة تخص الطرف الآخر، لا نحن.')}</div>}
      <Field label={t('Product', 'المنتج')}><ProductSelect value={f.product} onChange={(v) => set('product', v)} /></Field>
      <div className="grid form">
        {isConsignment
          ? <Field label={t('Consignment warehouse', 'مستودع الأمانة')}><SimpleSelect allowEmpty={false} path="/warehouses/" query={{ is_consignment: true, consignment_direction: 'in' }} labelOf={(w: any) => `${w.code} · ${w.name}`} value={f.warehouse} onChange={(v) => set('warehouse', v)} /></Field>
          : <Field label={op === 'transfer' ? t('From warehouse', 'من مستودع') : t('Warehouse', 'المستودع')}><WarehouseSelect value={f.warehouse} onChange={(v) => set('warehouse', v)} /></Field>}
        {op === 'transfer' && <Field label={t('To warehouse', 'إلى مستودع')}><WarehouseSelect value={f.to_warehouse} onChange={(v) => set('to_warehouse', v)} /></Field>}
        <Field label={t('Date', 'التاريخ')}><input type="date" value={f.date} onChange={(e) => set('date', e.target.value)} /></Field>
        {op === 'adjust' ? <Field label={t('Counted quantity', 'الكمية المجرودة')} hint={t('The system posts the difference', 'يُرحِّل النظام الفرق')}><input className="num" value={f.counted_qty} onChange={(e) => set('counted_qty', e.target.value)} /></Field>
          : <Field label={t('Quantity', 'الكمية')}><input className="num" value={f.quantity} onChange={(e) => set('quantity', e.target.value)} /></Field>}
        {op !== 'transfer' && !isConsignment && <Field label={t('Unit cost', 'تكلفة الوحدة')} hint={op === 'adjust' ? t('Gains only; empty = current average', 'للزيادة فقط؛ فارغ = المتوسط الحالي') : undefined}><input className="num" value={f.unit_cost} onChange={(e) => set('unit_cost', e.target.value)} /></Field>}
        {isConsignment && <Field label={t('Partner', 'الطرف')} hint={t("Defaults to the warehouse's consignment partner", 'الافتراضي هو طرف الأمانة الخاص بالمستودع')}><PartnerSelect allowEmpty value={f.partner} onChange={(v) => set('partner', v)} /></Field>}
      </div>
      {op === 'opening' && <Field label={t('Offset account', 'الحساب المقابل')} hint={t('Usually Opening Balance Equity', 'عادة حقوق ملكية الأرصدة الافتتاحية')}><AccountSelect value={f.counter_account} onChange={(v) => set('counter_account', v)} filter={(a) => a.account_class === 'equity'} /></Field>}
      {op === 'adjust' && <Field label={t('Root cause', 'السبب الجذري')} hint={t('Required if this variance is large enough to need approval', 'مطلوب إذا كان هذا الفرق كبيرًا بما يحتاج اعتمادًا')}>
        <select value={f.root_cause_code} onChange={(e) => set('root_cause_code', e.target.value)}>
          <option value="">{t('Select if known…', 'اختر إذا كان معروفًا…')}</option>
          {COUNT_ROOT_CAUSES.map(([k, en, ar]) => <option key={k} value={k}>{t(en, ar)}</option>)}
        </select>
      </Field>}
      <Field label={op === 'adjust' && f.root_cause_code === 'other' ? t('Explain (required)', 'اشرح (مطلوب)') : t('Reason / reference', 'السبب / المرجع')}><input value={f.reason} onChange={(e) => set('reason', e.target.value)} /></Field>
    </Modal>
  )
}

export function LandedCosts() {
  const { can } = useAuth()
  const { t } = useLang()
  const { data, error, reload } = useFetch<any>('/landed-costs/')
  const receipts = useFetch<any>('/stock-moves/', { move_type: 'receipt', page_size: 200 })
  const [edit, setEdit] = useState<any>(null)
  const { run, busy } = useAction()
  const save = async (postIt: boolean) => {
    const { id, number, state, journal_entry, entry_number, ...b } = edit; void number; void state; void journal_entry; void entry_number
    const r = await run(() => (id ? patch(`/landed-costs/${id}/`, b) : post('/landed-costs/', b)))
    if (r && postIt) await run(() => post(`/landed-costs/${r.id}/post/`), t('Landed cost allocated', 'تم توزيع تكلفة الاستيراد'))
    if (r) { setEdit(null); reload() }
  }
  return (
    <>
      <PageHead title="Landed Costs — تكاليف الاستيراد" sub={t("Customs duties, freight, clearance and insurance added to the cost of received goods. Book the service bills to 'Landed Costs Clearing' first.",
                                                                "الرسوم الجمركية والشحن والتخليص والتأمين المضافة إلى تكلفة البضائع المستلمة. سجّل فواتير الخدمة في 'تسوية تكاليف الاستيراد' أولًا.")}
        actions={can('inventory.landed_cost.manage') && <button className="primary" onClick={() => setEdit({ date: today(), description: '', amount: '', allocation: 'value', counter_account: null, moves: [] })}>{t('+ New landed cost', '+ تكلفة استيراد جديدة')}</button>} />
      {error && <div className="alert bad">{error}</div>}
      <div className="card"><DataTable rows={data?.results} onRow={(r) => r.state === 'draft' && setEdit(r)} cols={[{ key: 'number', title: t('Number', 'الرقم'), render: (r) => r.number || t('Draft', 'مسودة') }, { key: 'date', title: t('Date', 'التاريخ'), render: (r) => fmtDate(r.date) },
        { key: 'description', title: t('Description', 'الوصف') }, { key: 'amount', title: t('Amount', 'المبلغ'), num: true, render: (r) => money(r.amount) }, { key: 'moves', title: t('Receipts', 'الإيصالات'), num: true, render: (r) => r.moves.length },
        { key: 'entry_number', title: t('Entry', 'القيد') }, { key: 'state', title: t('State', 'الحالة'), render: (r) => <span className={`badge ${r.state === 'posted' ? 'ok' : ''}`}>{r.state}</span> }]} /></div>
      {edit && <Modal wide title={t('Landed cost', 'تكلفة الاستيراد')} onClose={() => setEdit(null)} footer={<><button disabled={busy} onClick={() => save(false)}>{t('Save draft', 'حفظ كمسودة')}</button><button className="primary" disabled={busy || !edit.moves.length || !num(edit.amount)} onClick={() => save(true)}>{t('Allocate & post', 'توزيع وترحيل')}</button></>}>
        <div className="grid form"><Field label={t('Date', 'التاريخ')}><input type="date" value={edit.date} onChange={(e) => setEdit({ ...edit, date: e.target.value })} /></Field>
          <Field label={t('Amount (base currency, excl. VAT)', 'المبلغ (بالعملة الأساسية، قبل الضريبة)')}><input className="num" value={edit.amount} onChange={(e) => setEdit({ ...edit, amount: e.target.value })} /></Field>
          <Field label={t('Allocate', 'التوزيع')}><select value={edit.allocation} onChange={(e) => setEdit({ ...edit, allocation: e.target.value })}><option value="value">{t('By value', 'بالقيمة')}</option><option value="quantity">{t('By quantity', 'بالكمية')}</option></select></Field>
          <Field label={t('Credit account', 'الحساب الدائن')} hint={t('Default: Landed Costs Clearing', 'الافتراضي: تسوية تكاليف الاستيراد')}><AccountSelect allowEmpty value={edit.counter_account} onChange={(v) => setEdit({ ...edit, counter_account: v })} /></Field></div>
        <Field label={t('Description', 'الوصف')}><input value={edit.description} onChange={(e) => setEdit({ ...edit, description: e.target.value })} /></Field>
        <Field label={t('Receipts the cost relates to', 'الإيصالات المرتبطة بهذه التكلفة')}><div style={{ maxHeight: 240, overflow: 'auto' }}>{receipts.data?.results.map((m: any) => <label key={m.id} className="check"><input type="checkbox" checked={edit.moves.includes(m.id)} onChange={(e) => setEdit({ ...edit, moves: e.target.checked ? [...edit.moves, m.id] : edit.moves.filter((x: number) => x !== m.id) })} />{fmtDate(m.date)} · {m.number} · {m.product_sku} × {qty(m.quantity)} · {money(m.value)} · {m.reference}</label>)}</div></Field>
      </Modal>}
    </>
  )
}
