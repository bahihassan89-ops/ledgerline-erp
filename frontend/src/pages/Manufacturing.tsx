import { useState } from 'react'
import { CostCenterSelect, ProductSelect, SimpleSelect, WarehouseSelect } from '../components/pickers'
import { DataTable, Field, Modal, PageHead, Tabs, useAction } from '../components/ui'
import { del, patch, post, put } from '../lib/api'
import { useAuth } from '../lib/auth'
import { fmtDate, label, money, num, qty, today } from '../lib/format'
import { invalidateOptions, useFetch, useOptions } from '../lib/hooks'
import { useLang } from '../lib/i18n'

const TONE: Record<string, string> = { draft: '', confirmed: 'info', in_progress: 'warn', done: 'ok', cancelled: 'bad' }
const STATE_AR: Record<string, string> = { draft: 'مسودة', confirmed: 'مؤكد', in_progress: 'قيد التنفيذ', done: 'منتهٍ', cancelled: 'ملغى' }

export default function Manufacturing() {
  const { can } = useAuth()
  const { t, lang } = useLang()
  const [tab, setTab] = useState('orders')
  const mos = useFetch<any>('/manufacturing-orders/', { page_size: 200 })
  const boms = useFetch<any[]>('/boms/')
  const wcs = useFetch<any[]>('/work-centers/')
  const wip = useFetch<any>('/manufacturing-orders/wip/')
  const [mo, setMo] = useState<any>(null)
  const [bom, setBom] = useState<any>(null)
  const [wc, setWc] = useState<any>(null)
  const reload = () => { mos.reload(); boms.reload(); wcs.reload(); wip.reload(); invalidateOptions() }
  const stateLabel = (s: string) => (lang === 'ar' ? (STATE_AR[s] ?? label(s)) : label(s))
  return (
    <>
      <PageHead title="Production — الإنتاج" sub={t('Actual absorption costing: components at FIFO/average cost + labour and overhead at work-center rates → work in progress → finished goods.',
                                                       'تكلفة استيعاب فعلية: المكونات بتكلفة FIFO/المتوسط + العمالة والأعباء بمعدلات مراكز العمل ← إنتاج تحت التشغيل ← بضاعة تامة.')}
        actions={can('manufacturing.order.manage') && tab === 'orders' ? <button className="primary" onClick={() => setMo({})}>{t('+ Manufacturing order', '+ أمر إنتاج')}</button>
          : can('manufacturing.bom.manage') && tab === 'boms' ? <button className="primary" onClick={() => setBom({})}>{t('+ Bill of materials', '+ قائمة مكونات')}</button>
            : can('manufacturing.bom.manage') && tab === 'wc' ? <button className="primary" onClick={() => setWc({})}>{t('+ Work center', '+ مركز عمل')}</button> : null} />
      <Tabs tabs={[['orders', t('Manufacturing orders', 'أوامر الإنتاج')], ['boms', t('Bills of materials', 'قوائم المكونات')], ['wc', t('Work centers', 'مراكز العمل')], ['wip', t('Work in progress', 'الإنتاج تحت التشغيل')]]} value={tab} onChange={setTab} />
      {tab === 'orders' && <div className="card"><DataTable rows={mos.data?.results} onRow={setMo} empty={t('No manufacturing orders.', 'لا توجد أوامر إنتاج.')} cols={[
        { key: 'number', title: t('Number', 'الرقم'), render: (r) => <span className="mono">{r.number || t(`Draft #${r.id}`, `مسودة #${r.id}`)}</span> }, { key: 'product_name', title: t('Product', 'المنتج') },
        { key: 'quantity', title: t('Qty', 'الكمية'), num: true, render: (r) => `${qty(r.produced_qty)} / ${qty(r.quantity)}` }, { key: 'planned_date', title: t('Planned', 'مخطَّط'), render: (r) => fmtDate(r.planned_date) },
        { key: 'cost', title: t('Actual cost', 'التكلفة الفعلية'), num: true, render: (r) => money(num(r.material_cost) + num(r.labour_cost) + num(r.overhead_cost)) },
        { key: 'wip_balance', title: t('In WIP', 'تحت التشغيل'), num: true, render: (r) => money(r.wip_balance) },
        { key: 'state', title: t('State', 'الحالة'), render: (r) => <span className={`badge ${TONE[r.state]}`}>{stateLabel(r.state)}</span> }]} /></div>}
      {tab === 'boms' && <div className="card"><DataTable rows={boms.data} onRow={setBom} cols={[
        { key: 'code', title: t('BOM', 'قائمة المكونات') }, { key: 'product_name', title: t('Product', 'المنتج') }, { key: 'quantity', title: t('Output qty', 'كمية المخرجات'), num: true, render: (r) => qty(r.quantity) },
        { key: 'components', title: t('Components', 'المكونات'), num: true, render: (r) => r.components.length }, { key: 'operations', title: t('Operations', 'العمليات'), num: true, render: (r) => r.operations.length },
        { key: 'cost', title: t('Planned unit cost', 'تكلفة الوحدة المخططة'), num: true, render: (r) => money(r.planned_unit_cost.total) }, { key: 'active', title: '', render: (r) => r.active ? '' : <span className="badge">{t('inactive', 'غير نشطة')}</span> }]} /></div>}
      {tab === 'wc' && <div className="card"><DataTable rows={wcs.data} onRow={setWc} cols={[{ key: 'code', title: t('Code', 'الرمز') }, { key: 'name', title: t('Name', 'الاسم') },
        { key: 'labour_rate', title: t('Labour / hour', 'العمالة / ساعة'), num: true, render: (r) => money(r.labour_rate) }, { key: 'overhead_rate', title: t('Overhead / hour', 'الأعباء / ساعة'), num: true, render: (r) => money(r.overhead_rate) }]} /></div>}
      {tab === 'wip' && wip.data && <div className="card">
        <div className="toolbar"><span className={`badge ${wip.data.reconciled ? 'ok' : 'bad'}`}>{wip.data.reconciled ? t('✓ WIP agrees with GL', '✓ الإنتاج تحت التشغيل متطابق مع الأستاذ العام') : t(`✗ GL shows ${money(wip.data.general_ledger)}`, `✗ الأستاذ العام يُظهر ${money(wip.data.general_ledger)}`)}</span><span style={{ flex: 1 }} />{t('Total WIP', 'إجمالي تحت التشغيل')} <b>{money(wip.data.total)}</b></div>
        <DataTable rows={wip.data.rows} empty={t('No open orders.', 'لا توجد أوامر مفتوحة.')} cols={[{ key: 'number', title: t('Order', 'الأمر') }, { key: 'product', title: t('Product', 'المنتج') }, { key: 'quantity', title: t('Qty', 'الكمية'), num: true }, { key: 'produced', title: t('Produced', 'المنتَج'), num: true }, { key: 'wip', title: t('WIP', 'تحت التشغيل'), num: true, render: (r) => money(r.wip) }]} />
      </div>}
      {mo && <MoEditor initial={mo} onClose={() => { setMo(null); reload() }} />}
      {bom && <BomEditor initial={bom} onClose={() => { setBom(null); reload() }} />}
      {wc && <WcEditor initial={wc} onClose={() => { setWc(null); reload() }} />}
    </>
  )
}

function WcEditor({ initial, onClose }: any) {
  const { t } = useLang()
  const [f, setF] = useState<any>({ code: '', name: '', labour_rate: '0', overhead_rate: '0', cost_center: null, active: true, ...initial })
  const { run, busy } = useAction()
  const save = async () => { const { id, ...b } = f; if (await run(() => (id ? patch(`/work-centers/${id}/`, b) : post('/work-centers/', b)), t('Saved', 'تم الحفظ'))) onClose() }
  return (
    <Modal title={f.id ? f.name : t('New work center', 'مركز عمل جديد')} onClose={onClose} footer={<button className="primary" disabled={busy} onClick={save}>{t('Save', 'حفظ')}</button>}>
      <div className="grid form"><Field label={t('Code', 'الرمز')}><input value={f.code} onChange={(e) => setF({ ...f, code: e.target.value })} /></Field><Field label={t('Name', 'الاسم')}><input value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></Field>
        <Field label={t('Direct labour cost per hour', 'تكلفة العمالة المباشرة لكل ساعة')}><input className="num" value={f.labour_rate} onChange={(e) => setF({ ...f, labour_rate: e.target.value })} /></Field>
        <Field label={t('Overhead absorbed per hour', 'الأعباء المُستوعبة لكل ساعة')} hint={t('Budgeted factory overhead ÷ budgeted hours', 'الأعباء الصناعية المخططة ÷ الساعات المخططة')}><input className="num" value={f.overhead_rate} onChange={(e) => setF({ ...f, overhead_rate: e.target.value })} /></Field>
        <Field label={t('Cost center', 'مركز التكلفة')}><CostCenterSelect value={f.cost_center} onChange={(v) => setF({ ...f, cost_center: v })} /></Field></div>
    </Modal>
  )
}

function BomEditor({ initial, onClose }: any) {
  const { t } = useLang()
  const [f, setF] = useState<any>({ code: '', product: null, quantity: '1', active: true, notes: '', components: [], operations: [], ...initial })
  const wcs = useOptions<any>('/work-centers/')
  const { run, busy } = useAction()
  const save = async () => {
    const { id, product_name, planned_unit_cost, ...b } = f; void product_name; void planned_unit_cost
    b.components = b.components.map(({ product_sku, ...c }: any) => { void product_sku; return c })
    if (await run(() => (id ? put(`/boms/${id}/`, b) : post('/boms/', b)), t('Saved', 'تم الحفظ'))) onClose()
  }
  const setC = (i: number, p: any) => setF({ ...f, components: f.components.map((c: any, j: number) => (j === i ? { ...c, ...p } : c)) })
  const setO = (i: number, p: any) => setF({ ...f, operations: f.operations.map((c: any, j: number) => (j === i ? { ...c, ...p } : c)) })
  return (
    <Modal wide title={f.id ? t(`BOM ${f.code}`, `قائمة مكونات ${f.code}`) : t('New bill of materials', 'قائمة مكونات جديدة')} onClose={onClose} footer={<button className="primary" disabled={busy} onClick={save}>{t('Save', 'حفظ')}</button>}>
      <div className="grid form"><Field label={t('BOM code', 'رمز قائمة المكونات')}><input value={f.code} onChange={(e) => setF({ ...f, code: e.target.value })} /></Field>
        <Field label={t('Finished product', 'المنتج التام')}><ProductSelect value={f.product} onChange={(v) => setF({ ...f, product: v })} /></Field>
        <Field label={t('Output quantity', 'كمية المخرجات')}><input className="num" value={f.quantity} onChange={(e) => setF({ ...f, quantity: e.target.value })} /></Field></div>
      {f.planned_unit_cost && <div className="muted">{t(`Planned unit cost: material ${money(f.planned_unit_cost.material)} + conversion ${money(f.planned_unit_cost.conversion)} = `, `تكلفة الوحدة المخططة: المواد ${money(f.planned_unit_cost.material)} + التحويل ${money(f.planned_unit_cost.conversion)} = `)}<b>{money(f.planned_unit_cost.total)}</b></div>}
      <div className="card"><div className="card-head"><h3>{t('Components', 'المكونات')}</h3><span style={{ flex: 1 }} /><button className="sm" onClick={() => setF({ ...f, components: [...f.components, { product: null, quantity: '1', scrap_pct: '0' }] })}>{t('+ Component', '+ مكوّن')}</button></div>
        <table className="data lines"><thead><tr><th>{t('Component', 'المكوّن')}</th><th className="num">{t('Qty per output', 'الكمية لكل وحدة مخرجة')}</th><th className="num">{t('Expected loss %', 'نسبة الفقد المتوقعة %')}</th><th /></tr></thead>
          <tbody>{f.components.map((c: any, i: number) => <tr key={i}><td><ProductSelect value={c.product} onChange={(v) => setC(i, { product: v })} /></td><td><input className="num" value={c.quantity} onChange={(e) => setC(i, { quantity: e.target.value })} /></td><td><input className="num" value={c.scrap_pct} onChange={(e) => setC(i, { scrap_pct: e.target.value })} /></td><td><button className="sm ghost" onClick={() => setF({ ...f, components: f.components.filter((_: any, j: number) => j !== i) })}>✕</button></td></tr>)}</tbody></table></div>
      <div className="card"><div className="card-head"><h3>{t('Operations', 'العمليات')}</h3><span style={{ flex: 1 }} /><button className="sm" onClick={() => setF({ ...f, operations: [...f.operations, { sequence: (f.operations.length + 1) * 10, name: '', work_center: wcs[0]?.id, minutes: '0' }] })}>{t('+ Operation', '+ عملية')}</button></div>
        <table className="data lines"><thead><tr><th>{t('Operation', 'العملية')}</th><th>{t('Work center', 'مركز العمل')}</th><th className="num">{t('Minutes per output', 'الدقائق لكل وحدة مخرجة')}</th><th /></tr></thead>
          <tbody>{f.operations.map((o: any, i: number) => <tr key={i}><td><input value={o.name} onChange={(e) => setO(i, { name: e.target.value })} /></td>
            <td><select value={o.work_center ?? ''} onChange={(e) => setO(i, { work_center: Number(e.target.value) })}>{wcs.map((w) => <option key={w.id} value={w.id}>{w.code} {w.name}</option>)}</select></td>
            <td><input className="num" value={o.minutes} onChange={(e) => setO(i, { minutes: e.target.value })} /></td><td><button className="sm ghost" onClick={() => setF({ ...f, operations: f.operations.filter((_: any, j: number) => j !== i) })}>✕</button></td></tr>)}</tbody></table></div>
    </Modal>
  )
}

function MoEditor({ initial, onClose }: any) {
  const { can } = useAuth()
  const { t, lang } = useLang()
  const [m, setM] = useState<any>(initial.id ? initial : { product: null, bom: null, quantity: '1', warehouse: null, planned_date: today(), notes: '' })
  const [dlg, setDlg] = useState<'consume' | 'ops' | 'produce' | null>(null)
  const costs = useFetch<any>(m.id && m.state !== 'draft' ? `/manufacturing-orders/${m.id}/costs/` : null, undefined, [m.state, m.wip_balance])
  const { run, busy } = useAction()
  const draft = !m.id || m.state === 'draft'
  const open = ['confirmed', 'in_progress'].includes(m.state)
  const stateLabel = (s: string) => (lang === 'ar' ? (STATE_AR[s] ?? label(s)) : label(s))
  const act = async (path: string, body?: any, msg?: string) => { const r = await run(() => post(`/manufacturing-orders/${m.id}/${path}/`, body), msg); if (r) { setM(r); setDlg(null) } }
  const save = async () => { const { id, components, operations, product_name, ...b } = m; void components; void operations; void product_name; const r = await run(() => (id ? patch(`/manufacturing-orders/${id}/`, b) : post('/manufacturing-orders/', b)), t('Saved', 'تم الحفظ')); if (r) setM(r); return r }
  return (
    <Modal wide onClose={onClose} title={<>{m.number || t('New manufacturing order', 'أمر إنتاج جديد')} {m.state && <span className={`badge ${TONE[m.state]}`}>{stateLabel(m.state)}</span>}</>}
      footer={can('manufacturing.order.manage') && <>{m.id && draft && <button className="danger" onClick={async () => { if (await run(() => del(`/manufacturing-orders/${m.id}/`)) !== undefined) onClose() }}>{t('Delete', 'حذف')}</button>}
        {open && !num(m.material_cost) && !num(m.labour_cost) && <button className="danger" onClick={() => { if (window.confirm(t('Cancel this manufacturing order?', 'إلغاء أمر الإنتاج هذا؟'))) act('cancel', {}, t('Cancelled', 'ملغى')) }}>{t('Cancel', 'إلغاء')}</button>}<span style={{ flex: 1 }} />
        {draft && <><button disabled={busy} onClick={save}>{t('Save', 'حفظ')}</button><button className="primary" disabled={busy} onClick={async () => { const s = await save(); if (s) { const r = await run(() => post(`/manufacturing-orders/${s.id}/confirm/`), t('Confirmed', 'تم التأكيد')); if (r) setM(r) } }}>{t('Confirm', 'تأكيد')}</button></>}
        {open && <><button onClick={() => setDlg('consume')}>{t('Issue components', 'صرف المكونات')}</button><button onClick={() => setDlg('ops')}>{t('Record labour hours', 'تسجيل ساعات العمل')}</button><button className="primary" onClick={() => setDlg('produce')}>{t('Produce', 'إنتاج')}</button></>}</>}>
      <div className="grid form">
        <Field label={t('Product', 'المنتج')}><ProductSelect value={m.product} onChange={(v) => setM({ ...m, product: v, bom: null })} disabled={!draft} /></Field>
        <Field label={t('Bill of materials', 'قائمة المكونات')}><SimpleSelect allowEmpty={false} path="/boms/" labelOf={(b) => `${b.code} — ${b.product_name}`} value={m.bom} onChange={(v) => setM({ ...m, bom: v })} disabled={!draft} /></Field>
        <Field label={t('Quantity to produce', 'الكمية المطلوب إنتاجها')}><input className="num" value={m.quantity} onChange={(e) => setM({ ...m, quantity: e.target.value })} disabled={!draft} /></Field>
        <Field label={t('Warehouse', 'المستودع')}><WarehouseSelect value={m.warehouse} onChange={(v) => setM({ ...m, warehouse: v })} disabled={!draft} /></Field>
        <Field label={t('Planned date', 'التاريخ المخطَّط')}><input type="date" value={m.planned_date} onChange={(e) => setM({ ...m, planned_date: e.target.value })} disabled={!draft} /></Field>
      </div>
      {m.components?.length > 0 && <div className="grid two">
        <div className="card"><div className="card-head"><h3>{t('Components', 'المكونات')}</h3></div><DataTable rows={m.components} cols={[{ key: 'product_sku', title: t('Item', 'الصنف') }, { key: 'planned_qty', title: t('Planned', 'المخطَّط'), num: true, render: (c) => qty(c.planned_qty) }, { key: 'consumed_qty', title: t('Issued', 'المصروف'), num: true, render: (c) => qty(c.consumed_qty) }, { key: 'consumed_value', title: t('Cost', 'التكلفة'), num: true, render: (c) => money(c.consumed_value) }]} /></div>
        <div className="card"><div className="card-head"><h3>{t('Operations', 'العمليات')}</h3></div><DataTable rows={m.operations} cols={[{ key: 'name', title: t('Operation', 'العملية') }, { key: 'work_center_code', title: t('WC', 'مركز العمل') }, { key: 'planned_minutes', title: t('Plan min', 'الدقائق المخططة'), num: true, render: (o) => num(o.planned_minutes) }, { key: 'actual_minutes', title: t('Actual min', 'الدقائق الفعلية'), num: true, render: (o) => num(o.actual_minutes) }, { key: 'c', title: t('Cost', 'التكلفة'), num: true, render: (o) => money(num(o.labour_cost) + num(o.overhead_cost)) }]} /></div>
      </div>}
      {costs.data && <div className="card card-body"><div className="grid kpi">
        <div><div className="kpi-label">{t('Planned cost', 'التكلفة المخططة')}</div><div className="kpi-value">{money(costs.data.planned.total)}</div></div>
        <div><div className="kpi-label">{t('Actual cost', 'التكلفة الفعلية')}</div><div className="kpi-value">{money(costs.data.actual.total)}</div><div className="kpi-foot">{t('Material', 'المواد')} {money(costs.data.actual.material)} · {t('Labour', 'العمالة')} {money(costs.data.actual.labour)} · {t('Overhead', 'الأعباء')} {money(costs.data.actual.overhead)}</div></div>
        <div><div className="kpi-label">{t('Finished goods value', 'قيمة البضاعة التامة')}</div><div className="kpi-value">{money(costs.data.output_value)}</div><div className="kpi-foot">{t('Unit cost', 'تكلفة الوحدة')} {costs.data.actual_unit_cost ? money(costs.data.actual_unit_cost) : '—'} · {t('Scrap', 'الهدر')} {money(costs.data.scrap_value)}</div></div>
        <div><div className="kpi-label">{t('Still in WIP', 'لا يزال تحت التشغيل')}</div><div className="kpi-value">{money(costs.data.wip_balance)}</div>{costs.data.variance && <div className="kpi-foot">{t('Variance vs plan', 'الانحراف عن المخطط')} {money(costs.data.variance)}</div>}</div>
      </div></div>}
      {dlg === 'consume' && <QtyDialog title={t('Issue components to WIP', 'صرف المكونات إلى تحت التشغيل')} rows={m.components.map((c: any) => ({ id: c.id, label: `${c.product_sku} ${c.product_name}`, value: String(Math.max(0, num(c.planned_qty) - num(c.consumed_qty))) }))} onClose={() => setDlg(null)} onOk={(v: any, date: string) => act('consume', { quantities: v, date }, t('Components issued', 'تم صرف المكونات'))} />}
      {dlg === 'ops' && <QtyDialog title={t('Record actual minutes worked', 'تسجيل الدقائق الفعلية المنجزة')} rows={m.operations.map((o: any) => ({ id: o.id, label: `${o.name} (${o.work_center_code})`, value: String(Math.max(0, num(o.planned_minutes) - num(o.actual_minutes))) }))} onClose={() => setDlg(null)} onOk={(v: any, date: string) => act('record-operations', { minutes: v, date }, t('Labour & overhead absorbed', 'تم استيعاب العمالة والأعباء'))} />}
      {dlg === 'produce' && <ProduceDialog mo={m} onClose={() => setDlg(null)} onOk={(b: any) => act('produce', b, t('Finished goods received', 'تم استلام البضاعة التامة'))} />}
    </Modal>
  )
}

function QtyDialog({ title, rows, onClose, onOk }: any) {
  const { t } = useLang()
  const [v, setV] = useState<Record<number, string>>(Object.fromEntries(rows.map((r: any) => [r.id, r.value])))
  const [date, setDate] = useState(today())
  return (
    <Modal title={title} onClose={onClose} footer={<button className="primary" onClick={() => onOk(v, date)}>{t('Post', 'ترحيل')}</button>}>
      <Field label={t('Date', 'التاريخ')}><input type="date" value={date} onChange={(e) => setDate(e.target.value)} /></Field>
      <table className="data"><tbody>{rows.map((r: any) => <tr key={r.id}><td>{r.label}</td><td className="num"><input className="num" style={{ width: 120 }} value={v[r.id]} onChange={(e) => setV({ ...v, [r.id]: e.target.value })} /></td></tr>)}</tbody></table>
    </Modal>
  )
}

function ProduceDialog({ mo, onClose, onOk }: any) {
  const { t } = useLang()
  const left = num(mo.quantity) - num(mo.produced_qty) - num(mo.scrapped_qty)
  const [f, setF] = useState<any>({ quantity: String(left), scrap_quantity: '0', finish: true, date: today() })
  return (
    <Modal title={t('Produce finished goods', 'إنتاج بضاعة تامة')} onClose={onClose} footer={<button className="primary" onClick={() => onOk(f)}>{t('Post', 'ترحيل')}</button>}>
      <div className="grid form"><Field label={t('Good quantity', 'الكمية السليمة')}><input className="num" value={f.quantity} onChange={(e) => setF({ ...f, quantity: e.target.value })} /></Field>
        <Field label={t('Scrapped quantity', 'الكمية المهدرة')}><input className="num" value={f.scrap_quantity} onChange={(e) => setF({ ...f, scrap_quantity: e.target.value })} /></Field>
        <Field label={t('Date', 'التاريخ')}><input type="date" value={f.date} onChange={(e) => setF({ ...f, date: e.target.value })} /></Field></div>
      <label className="check"><input type="checkbox" checked={f.finish} onChange={(e) => setF({ ...f, finish: e.target.checked })} />{t('Finish the order (all remaining WIP goes into these goods / scrap)', 'إنهاء الأمر (كل ما تبقى تحت التشغيل يذهب إلى هذه البضاعة / الهدر)')}</label>
      <div className="muted">{t(`WIP now: ${money(mo.wip_balance)}. Finished goods are valued at actual cost; scrap is expensed to "Production scrap and variances".`,
                                  `تحت التشغيل الآن: ${money(mo.wip_balance)}. تُقيَّم البضاعة التامة بالتكلفة الفعلية؛ يُحمَّل الهدر على "هدر الإنتاج والانحرافات".`)}</div>
    </Modal>
  )
}
