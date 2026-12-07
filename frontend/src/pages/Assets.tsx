import { useState } from 'react'
import Attachments from '../components/Attachments'
import { AccountSelect, CostCenterSelect, PartnerSelect, ProductSelect, SimpleSelect, TaxSelect } from '../components/pickers'
import { DataTable, Field, Modal, PageHead, Tabs, useAction } from '../components/ui'
import { patch, post } from '../lib/api'
import { useAuth } from '../lib/auth'
import { fmtDate, label, money, num, today } from '../lib/format'
import { useFetch } from '../lib/hooks'

const STATE_TONE: Record<string, string> = { draft: '', running: 'ok', fully_depreciated: 'info', disposed: 'bad' }
const AUC_STATE_TONE: Record<string, string> = { in_progress: '', capitalized: 'ok' }

export default function Assets() {
  const { can } = useAuth()
  const [tab, setTab] = useState('register')
  const [asOf, setAsOf] = useState(today())
  const reg = useFetch<any>('/assets/register/', { as_of: asOf })
  const regError = reg.error
  const all = useFetch<any>('/assets/', { page_size: 500 })
  const unreg = useFetch<any[]>('/assets/unregistered/')
  const [year, setYear] = useState(new Date().getFullYear())
  const tax = useFetch<any>(tab === 'tax' ? '/assets/tax-depreciation/' : null, { year })
  const aucs = useFetch<any[]>('/assets-under-construction/')
  const unattached = useFetch<any[]>('/assets-under-construction/unattached-wip/')
  const [edit, setEdit] = useState<any>(null)
  const [editAuc, setEditAuc] = useState<any>(null)
  const { run } = useAction()
  const reload = () => { reg.reload(); all.reload(); unreg.reload(); aucs.reload(); unattached.reload() }
  const runDep = async () => {
    const d = window.prompt('Post depreciation up to (YYYY-MM-DD):', today())
    if (d) { const r = await run(() => post('/assets/run-depreciation/', { up_to: d })); if (r) { alert(r.entries.length ? `Posted: ${r.entries.join(', ')}` : 'Nothing to post.'); reload() } }
  }
  return (
    <>
      <PageHead title="Fixed Assets — الأصول الثابتة" sub="Register, monthly depreciation (EAS 10), disposals, and tax depreciation under Income Tax Law 91/2005 art. 25."
        actions={<>{can('assets.depreciation.run') && <button onClick={runDep}>Run depreciation</button>}{can('assets.asset.manage') && <button className="primary" onClick={() => setEdit({})}>+ New asset</button>}</>} />
      {regError && <div className="alert bad">{regError}</div>}
      {unreg.data && unreg.data.length > 0 && <div className="alert warn" style={{ marginBottom: 12 }}>{unreg.data.length} fixed-asset purchase(s) on vendor bills are not in the register yet — see the “Unregistered purchases” tab.</div>}
      {unattached.data && unattached.data.length > 0 && <div className="alert warn" style={{ marginBottom: 12 }}>{unattached.data.length} vendor-bill cost(s) booked to a construction-WIP account have not been attached to a project yet — see the “Unattached WIP costs” tab.</div>}
      <Tabs tabs={[['register', 'Register'], ['all', 'All assets'], ['unreg', 'Unregistered purchases'], ['auc', 'Construction in progress'], ['unattached', 'Unattached WIP costs'], ['tax', 'Tax depreciation']]} value={tab} onChange={setTab} />
      {tab === 'register' && <div className="card">
        <div className="toolbar"><label className="row">As of <input type="date" value={asOf} onChange={(e) => setAsOf(e.target.value)} /></label><span style={{ flex: 1 }} />
          {reg.data && <span className={`badge ${reg.data.reconciled ? 'ok' : 'bad'}`}>{reg.data.reconciled ? '✓ Register agrees with GL' : `✗ GL cost ${money(reg.data.gl_cost)} / accumulated ${money(reg.data.gl_accumulated)}`}</span>}</div>
        <DataTable rows={reg.data?.rows} onRow={(r) => setEdit(all.data?.results.find((a: any) => a.id === r.id))} cols={[
          { key: 'code', title: 'Code', render: (r) => <span className="mono">{r.code}</span> }, { key: 'name', title: 'Asset', render: (r) => <>{r.name} {r.name_ar && <span className="muted">· {r.name_ar}</span>}</> },
          { key: 'category', title: 'Category' }, { key: 'in_service_date', title: 'In service', render: (r) => fmtDate(r.in_service_date) },
          { key: 'custodian', title: 'Custodian / location', render: (r) => [r.custodian, r.location].filter(Boolean).join(' · ') },
          { key: 'cost', title: 'Cost', num: true, render: (r) => money(r.cost) }, { key: 'accumulated', title: 'Accumulated', num: true, render: (r) => money(r.accumulated) },
          { key: 'net_book_value', title: 'Net book value', num: true, render: (r) => <b>{money(r.net_book_value)}</b> }]}
          foot={reg.data && <tr><td colSpan={5}>Total</td><td className="num">{money(reg.data.total_cost)}</td><td className="num">{money(reg.data.total_accumulated)}</td><td className="num">{money(reg.data.total_nbv)}</td></tr>} />
      </div>}
      {tab === 'all' && <div className="card"><DataTable rows={all.data?.results} onRow={setEdit} cols={[
        { key: 'code', title: 'Code' }, { key: 'name', title: 'Asset' }, { key: 'category_name', title: 'Category' },
        { key: 'cost', title: 'Cost', num: true, render: (r) => money(r.cost) }, { key: 'net_book_value', title: 'NBV', num: true, render: (r) => money(r.net_book_value) },
        { key: 'state', title: 'State', render: (r) => <span className={`badge ${STATE_TONE[r.state]}`}>{label(r.state)}</span> }]} /></div>}
      {tab === 'unreg' && <div className="card"><DataTable rows={unreg.data} empty="All capital purchases are registered." cols={[
        { key: 'bill', title: 'Bill' }, { key: 'date', title: 'Date', render: (r) => fmtDate(r.date) }, { key: 'description', title: 'Description' }, { key: 'account', title: 'Account' },
        { key: 'amount', title: 'Amount', num: true, render: (r) => money(r.amount, r.currency) },
        { key: 'x', title: '', render: (r) => can('assets.asset.manage') && <button className="sm primary" onClick={async () => { const a = await run(() => post('/assets/from-bill-line/', { line: r.line }), 'Asset created (draft)'); if (a) { reload(); setEdit(a) } }}>Register asset</button> }]} /></div>}
      {tab === 'auc' && <div className="card">
        <div className="toolbar"><span style={{ flex: 1 }} />{can('assets.asset.manage') && <button className="primary" onClick={() => setEditAuc({})}>+ New construction project</button>}</div>
        <DataTable rows={aucs.data} empty="No construction-in-progress projects yet." onRow={setEditAuc} cols={[
          { key: 'code', title: 'Code', render: (r) => <span className="mono">{r.code}</span> }, { key: 'name', title: 'Project' },
          { key: 'target_category_name', title: 'Will become' }, { key: 'wip_account_label', title: 'WIP account' },
          { key: 'accumulated_cost', title: 'Accumulated cost', num: true, render: (r) => money(r.accumulated_cost) },
          { key: 'state', title: 'State', render: (r) => <span className={`badge ${AUC_STATE_TONE[r.state]}`}>{label(r.state)}{r.capitalized_asset_code && ` → ${r.capitalized_asset_code}`}</span> }]} />
      </div>}
      {tab === 'unattached' && <div className="card"><DataTable rows={unattached.data} empty="No unattached construction costs." cols={[
        { key: 'bill', title: 'Bill' }, { key: 'date', title: 'Date', render: (r) => fmtDate(r.date) }, { key: 'description', title: 'Description' }, { key: 'account', title: 'Account' },
        { key: 'amount', title: 'Amount', num: true, render: (r) => money(r.amount, r.currency) }]} /></div>}
      {tab === 'tax' && <div className="card">
        <div className="toolbar"><label className="row">Tax year <input type="number" style={{ width: 100 }} value={year} onChange={(e) => setYear(Number(e.target.value))} /></label></div>
        <DataTable rows={tax.data?.rows} cols={[{ key: 'category', title: 'Category' }, { key: 'tax_method', title: 'Tax method', render: (r) => label(r.tax_method) }, { key: 'tax_rate_pct', title: 'Rate', num: true, render: (r) => `${num(r.tax_rate_pct)}%` },
          { key: 'accounting_depreciation', title: 'Accounting', num: true, render: (r) => money(r.accounting_depreciation) }, { key: 'tax_depreciation', title: 'Tax', num: true, render: (r) => money(r.tax_depreciation) },
          { key: 'difference', title: 'Tax − accounting', num: true, render: (r) => money(r.difference) }, { key: 'closing_tax_basis', title: 'Closing tax basis', num: true, render: (r) => r.closing_tax_basis ? money(r.closing_tax_basis) : '—' }]} />
        {tax.data && <div className="card-body muted">{tax.data.note}</div>}
      </div>}
      {edit && <AssetForm initial={edit} onClose={() => setEdit(null)} onSaved={() => { setEdit(null); reload() }} />}
      {editAuc && <AucForm initial={editAuc} unattached={unattached.data} reloadUnattached={unattached.reload} onClose={() => setEditAuc(null)} onSaved={() => { setEditAuc(null); reload() }} />}
    </>
  )
}

function AssetForm({ initial, onClose, onSaved }: any) {
  const { can } = useAuth()
  const [f, setF] = useState<any>({ code: '', name: '', name_ar: '', category: null, serial_number: '', location: '', custodian: '', cost_center: null, acquisition_date: today(), in_service_date: today(), depreciation_start: null, cost: '', salvage_value: '0', opening_accumulated: '0', useful_life_months: '', method: 'straight_line', declining_rate: '0', notes: '', state: 'draft', vat_suspended_amount: '0', vat_suspension_date: null, vat_suspension_expiry: null, ...initial })
  const sched = useFetch<any[]>(f.id && f.state !== 'draft' ? `/assets/${f.id}/schedule/` : null)
  const [disp, setDisp] = useState(false)
  const { run, busy } = useAction()
  const set = (k: string, v: any) => setF({ ...f, [k]: v })
  const draft = f.state === 'draft'
  const save = async () => {
    const { id, accumulated, net_book_value, category_name, bill_number, state, ...b } = f; void accumulated; void net_book_value; void category_name; void bill_number; void state
    if (!b.useful_life_months) delete b.useful_life_months
    const r = await run(() => (id ? patch(`/assets/${id}/`, b) : post('/assets/', b)), 'Saved'); if (r) setF(r); return r
  }
  const confirm = async () => { const s = draft ? await save() : f; if (!s) return; const r = await run(() => post(`/assets/${s.id}/confirm/`), 'Asset in service; schedule created'); if (r) onSaved() }
  return (
    <Modal wide title={f.id ? `${f.code} ${f.name}` : 'New fixed asset'} onClose={onClose}
      footer={<>{f.id && ['running', 'fully_depreciated'].includes(f.state) && can('assets.asset.dispose') && <button className="danger" onClick={() => setDisp(true)}>Dispose / sell</button>}<span style={{ flex: 1 }} />
        {can('assets.asset.manage') && <button disabled={busy} onClick={async () => { if (await save()) onSaved() }}>Save</button>}
        {draft && can('assets.asset.manage') && <button className="primary" disabled={busy} onClick={confirm}>Confirm (start depreciation)</button>}</>}>
      {f.bill_number && <div className="alert info">Purchased on vendor bill {f.bill_number}.</div>}
      <div className="grid form">
        <Field label="Code"><input className="mono" value={f.code} onChange={(e) => set('code', e.target.value)} /></Field>
        <Field label="Name"><input value={f.name} onChange={(e) => set('name', e.target.value)} /></Field>
        <Field label="الاسم بالعربية"><input dir="rtl" value={f.name_ar} onChange={(e) => set('name_ar', e.target.value)} /></Field>
        <Field label="Category"><SimpleSelect allowEmpty={false} path="/asset-categories/" labelOf={(c) => `${c.name} — ${c.useful_life_months} months, tax ${num(c.tax_rate_pct)}%`} value={f.category} onChange={(v) => set('category', v)} disabled={!draft} /></Field>
        <Field label="Serial number"><input value={f.serial_number} onChange={(e) => set('serial_number', e.target.value)} /></Field>
        <Field label="Location"><input value={f.location} onChange={(e) => set('location', e.target.value)} /></Field>
        <Field label="Custodian (العهدة)"><input value={f.custodian} onChange={(e) => set('custodian', e.target.value)} /></Field>
        <Field label="Cost center"><CostCenterSelect value={f.cost_center} onChange={(v) => set('cost_center', v)} /></Field>
        <Field label="Acquisition date"><input type="date" value={f.acquisition_date} onChange={(e) => set('acquisition_date', e.target.value)} disabled={!draft} /></Field>
        <Field label="In-service date"><input type="date" value={f.in_service_date} onChange={(e) => set('in_service_date', e.target.value)} disabled={!draft} /></Field>
        <Field label="Cost (base currency)"><input className="num" value={f.cost} onChange={(e) => set('cost', e.target.value)} disabled={!draft} /></Field>
        <Field label="Salvage value"><input className="num" value={f.salvage_value} onChange={(e) => set('salvage_value', e.target.value)} disabled={!draft} /></Field>
        <Field label="Useful life (months)" hint="Empty = category default"><input className="num" value={f.useful_life_months} onChange={(e) => set('useful_life_months', e.target.value)} disabled={!draft} /></Field>
        <Field label="Method"><select value={f.method} onChange={(e) => set('method', e.target.value)} disabled={!draft}><option value="straight_line">Straight line</option><option value="declining_balance">Declining balance</option></select></Field>
        {f.method === 'declining_balance' && <Field label="Annual rate %"><input className="num" value={f.declining_rate} onChange={(e) => set('declining_rate', e.target.value)} disabled={!draft} /></Field>}
      </div>
      <details><summary className="muted">Go-live: asset already partly depreciated in the previous system</summary>
        <div className="grid form" style={{ marginTop: 10 }}>
          <Field label="Accumulated depreciation before go-live"><input className="num" value={f.opening_accumulated} onChange={(e) => set('opening_accumulated', e.target.value)} disabled={!draft} /></Field>
          <Field label="First month to depreciate here"><input type="date" value={f.depreciation_start || ''} onChange={(e) => set('depreciation_start', e.target.value || null)} disabled={!draft} /></Field>
        </div></details>
      <details><summary className="muted">VAT suspension (Law 149/2026 — qualifying production machinery, equipment, medical devices)</summary>
        <div className="grid form" style={{ marginTop: 10 }}>
          <Field label="VAT suspended" hint="0 = ordinary VAT treatment, not suspended"><input className="num" value={f.vat_suspended_amount} onChange={(e) => set('vat_suspended_amount', e.target.value)} /></Field>
          <Field label="Suspension date"><input type="date" value={f.vat_suspension_date || ''} onChange={(e) => set('vat_suspension_date', e.target.value || null)} /></Field>
          <Field label="Extended until" hint="One year from the suspension date, extendable up to three"><input type="date" value={f.vat_suspension_expiry || ''} onChange={(e) => set('vat_suspension_expiry', e.target.value || null)} /></Field>
        </div>
        {num(f.vat_suspended_amount) > 0 && <div className="alert warn">Disposing of this asset within five years of its acquisition date claws the suspended VAT back — a Financial Controller must confirm that disposal.</div>}
        </details>
      {sched.data && <div className="card"><div className="card-head"><h3>Depreciation schedule</h3><span className="muted">NBV {money(f.net_book_value)}</span></div>
        <div style={{ maxHeight: 260, overflow: 'auto' }}><DataTable rows={sched.data} cols={[{ key: 'date', title: 'Month', render: (l) => fmtDate(l.date) }, { key: 'amount', title: 'Depreciation', num: true, render: (l) => money(l.amount) }, { key: 'posted', title: 'Status', render: (l) => l.posted ? <span className="badge ok">{l.entry_number}</span> : <span className="badge">planned</span> }]} /></div></div>}
      {f.id && <Attachments type="assets.asset" id={f.id} canEdit={can('assets.asset.manage')} />}
      {disp && <DisposeDialog asset={f} onClose={() => setDisp(false)} onDone={() => { setDisp(false); onSaved() }} />}
    </Modal>
  )
}

function AucForm({ initial, unattached, reloadUnattached, onClose, onSaved }: any) {
  const { can } = useAuth()
  const [f, setF] = useState<any>({ code: '', name: '', name_ar: '', wip_account: null, target_category: null, cost_center: null, start_date: today(), notes: '', state: 'in_progress', ...initial })
  const costLines = useFetch<any[]>(f.id ? `/assets-under-construction/${f.id}/cost-lines/` : null)
  const [capDate, setCapDate] = useState(today())
  const [capCode, setCapCode] = useState('')
  const { run, busy } = useAction()
  const set = (k: string, v: any) => setF({ ...f, [k]: v })
  const inProgress = f.state === 'in_progress'
  const matching = (unattached || []).filter((l: any) => !f.wip_account || l.account_id === f.wip_account)
  const save = async () => {
    const { id, accumulated_cost, target_category_name, wip_account_label, capitalized_asset_code, state, ...b } = f
    void accumulated_cost; void target_category_name; void wip_account_label; void capitalized_asset_code; void state
    const r = await run(() => (id ? patch(`/assets-under-construction/${id}/`, b) : post('/assets-under-construction/', b)), 'Saved'); if (r) setF(r); return r
  }
  const attach = async (line: number) => { const r = await run(() => post(`/assets-under-construction/${f.id}/attach-cost/`, { line }), 'Attached'); if (r) { setF(r); costLines.reload(); reloadUnattached() } }
  const capitalize = async () => {
    const r = await run(() => post(`/assets-under-construction/${f.id}/capitalize/`, { date: capDate, code: capCode || undefined }), 'Capitalized — the asset is now in the fixed-asset register')
    if (r) onSaved()
  }
  return (
    <Modal wide title={f.id ? `${f.code} ${f.name}` : 'New construction project'} onClose={onClose}
      footer={<>{can('assets.asset.manage') && inProgress && <button disabled={busy} onClick={async () => { await save() }}>Save</button>}<span style={{ flex: 1 }} /></>}>
      {!inProgress && <div className="alert ok">Capitalized on {fmtDate(f.capitalized_date)} as asset {f.capitalized_asset_code}.</div>}
      <div className="grid form">
        <Field label="Code"><input className="mono" value={f.code} onChange={(e) => set('code', e.target.value)} disabled={!inProgress} /></Field>
        <Field label="Name"><input value={f.name} onChange={(e) => set('name', e.target.value)} disabled={!inProgress} /></Field>
        <Field label="الاسم بالعربية"><input dir="rtl" value={f.name_ar} onChange={(e) => set('name_ar', e.target.value)} disabled={!inProgress} /></Field>
        <Field label="WIP account" hint="Where vendor bills for this project are booked"><AccountSelect value={f.wip_account} onChange={(v) => set('wip_account', v)} filter={(a) => a.account_type === 'capital_wip'} disabled={!inProgress} /></Field>
        <Field label="Will become" hint="Fixed-asset category once capitalized"><SimpleSelect allowEmpty={false} path="/asset-categories/" labelOf={(c: any) => c.name} value={f.target_category} onChange={(v) => set('target_category', v)} disabled={!inProgress} /></Field>
        <Field label="Cost center"><CostCenterSelect value={f.cost_center} onChange={(v) => set('cost_center', v)} /></Field>
        <Field label="Start date"><input type="date" value={f.start_date} onChange={(e) => set('start_date', e.target.value)} disabled={!inProgress} /></Field>
      </div>
      <Field label="Notes"><textarea rows={2} value={f.notes} onChange={(e) => set('notes', e.target.value)} /></Field>
      {f.id && <div className="card" style={{ marginTop: 10 }}>
        <div className="card-head"><h3>Costs attached</h3><span className="muted">Accumulated {money(f.accumulated_cost)}</span></div>
        <DataTable rows={costLines.data} empty="No costs attached yet." cols={[
          { key: 'bill', title: 'Bill' }, { key: 'date', title: 'Date', render: (l) => fmtDate(l.date) }, { key: 'description', title: 'Description' },
          { key: 'amount', title: 'Amount', num: true, render: (l) => money(l.amount, l.currency) }]} />
        {inProgress && can('assets.asset.manage') && matching.length > 0 && <div className="card-body">
          <div className="muted" style={{ marginBottom: 6 }}>Unattached bill costs on this WIP account:</div>
          <DataTable rows={matching} cols={[
            { key: 'bill', title: 'Bill' }, { key: 'description', title: 'Description' },
            { key: 'amount', title: 'Amount', num: true, render: (l: any) => money(l.amount, l.currency) },
            { key: 'x', title: '', render: (l: any) => <button className="sm primary" onClick={() => attach(l.line)}>Attach</button> }]} />
        </div>}
      </div>}
      {f.id && inProgress && can('assets.asset.manage') && <div className="card" style={{ marginTop: 10 }}>
        <div className="card-head"><h3>Capitalize</h3></div>
        <div className="card-body">
          <div className="grid form">
            <Field label="In-service date"><input type="date" value={capDate} onChange={(e) => setCapDate(e.target.value)} /></Field>
            <Field label="Asset code" hint="Empty = auto-numbered"><input className="mono" value={capCode} onChange={(e) => setCapCode(e.target.value)} /></Field>
          </div>
          <button className="primary" disabled={busy || num(f.accumulated_cost) <= 0} onClick={capitalize}>Capitalize to fixed asset</button>
        </div>
      </div>}
    </Modal>
  )
}

function DisposeDialog({ asset, onClose, onDone }: any) {
  const [f, setF] = useState<any>({ date: today(), proceeds: '0', proceeds_account: null, reason: '' })
  // Item #15 -- selling a fixed asset needs output VAT and an e-invoice like any other sale, not
  // just a cash-proceeds journal line. "Sell to a customer" drafts a normal customer invoice
  // against this asset first; disposal only finalises (removes the asset, books gain/loss) once
  // that invoice is posted, so the maker-checker/ETA flow on the invoice runs normally in between.
  const [inv, setInv] = useState<any>({ partner: null, product: null, tax: null, proceeds: '0' })
  const [sell, setSell] = useState(false)
  const { run, busy } = useAction()
  const invoiced = !!asset.sale_invoice
  const invoicePosted = asset.sale_invoice_state === 'posted'
  const createInvoice = async () => {
    const r = await run(() => post(`/assets/${asset.id}/disposal-invoice/`, { date: f.date, ...inv }),
      'Disposal invoice drafted — post it from Customer Invoices, then come back here to dispose.')
    if (r) onDone()
  }
  const disposeNow = async () => {
    const payload = invoiced ? { date: f.date, reason: f.reason } : f
    if (await run(() => post(`/assets/${asset.id}/dispose/`, payload), 'Disposal posted')) onDone()
  }
  return (
    <Modal title={`Dispose ${asset.code}`} onClose={onClose}
      footer={invoiced
        ? <button className="primary danger" disabled={busy || !invoicePosted} onClick={disposeNow}>Post disposal</button>
        : sell
          ? <button className="primary" disabled={busy || !inv.partner || !inv.product || !inv.tax || !num(inv.proceeds)} onClick={createInvoice}>Create disposal invoice</button>
          : <button className="primary danger" disabled={busy} onClick={disposeNow}>Post disposal</button>}>
      <div className="alert info">Depreciation is posted up to the disposal date first. Gain or loss = proceeds − net book value.</div>
      <Field label="Disposal date"><input type="date" value={f.date} onChange={(e) => setF({ ...f, date: e.target.value })} /></Field>
      {invoiced ? (
        invoicePosted
          ? <div className="alert ok">Disposal invoice {asset.sale_invoice_number} is posted — proceeds are read from it.</div>
          : <div className="alert warn">Disposal invoice {asset.sale_invoice_number} is {label(asset.sale_invoice_state)}. Post it from Customer Invoices first, then come back here to dispose.</div>
      ) : (
        <>
          <label className="row" style={{ margin: '8px 0' }}>
            <input type="checkbox" checked={sell} onChange={(e) => setSell(e.target.checked)} /> Sell to a customer (charge output VAT, e-invoice)
          </label>
          {sell ? (
            <>
              <Field label="Customer"><PartnerSelect kind="customer" value={inv.partner} onChange={(v) => setInv({ ...inv, partner: v })} /></Field>
              <Field label="Product" hint="Needs its own ETA item code."><ProductSelect value={inv.product} onChange={(v) => setInv({ ...inv, product: v })} filter={(p) => !!p.eta_item_code} /></Field>
              <Field label="VAT code"><TaxSelect scope="sale" value={inv.tax} onChange={(v) => setInv({ ...inv, tax: v })} /></Field>
              <Field label="Sale price (excl. VAT)"><input className="num" value={inv.proceeds} onChange={(e) => setInv({ ...inv, proceeds: e.target.value })} /></Field>
            </>
          ) : (
            <>
              <Field label="Sale proceeds (0 = scrapped)"><input className="num" value={f.proceeds} onChange={(e) => setF({ ...f, proceeds: e.target.value })} /></Field>
              {num(f.proceeds) > 0 && <Field label="Proceeds received into"><AccountSelect value={f.proceeds_account} onChange={(v) => setF({ ...f, proceeds_account: v })} filter={(a) => ['bank', 'cash', 'current_asset'].includes(a.account_type)} /></Field>}
            </>
          )}
        </>
      )}
      <Field label="Reason / buyer"><input value={f.reason} onChange={(e) => setF({ ...f, reason: e.target.value })} /></Field>
    </Modal>
  )
}
