import { useState } from 'react'
import { Link } from 'react-router-dom'
import { AccountSelect, CurrencySelect, JournalSelect, UserSelect } from '../components/pickers'
import { DataTable, Field, Modal, PageHead, StateBadge, Tabs, useAction } from '../components/ui'
import { get, patch, post } from '../lib/api'
import { useAuth } from '../lib/auth'
import { fmtDate, label, money, num } from '../lib/format'
import { invalidateOptions, useFetch } from '../lib/hooks'
import { EntryById } from './JournalEntries'

// ------------------------------------------------------------------ approvals
export function Approvals() {
  const [tab, setTab] = useState('mine')
  const { data, error, reload } = useFetch<any>('/approval-requests/', tab === 'mine' ? { mine: 1 } : tab === 'pending' ? { state: 'pending' } : {})
  // Item #10: an approval clearing only unblocks the original Post/Confirm action -- it doesn't
  // re-run it. Without this, a fully-approved document can sit with no GL/stock impact forever
  // if nobody remembers to go open it again. See approvals.services.awaiting_posting.
  const { data: stuck } = useFetch<any[]>('/approval-requests/awaiting_posting/')
  const [cur, setCur] = useState<any>(null)
  const { run } = useAction()
  const decide = async (approve: boolean) => {
    const comment = approve ? (window.prompt('Comment (optional):') ?? '') : window.prompt('Reason for rejection (required):')
    if (!approve && !comment) return
    if (await run(() => post(`/approval-requests/${cur.id}/${approve ? 'approve' : 'reject'}/`, { comment }), approve ? 'Approved' : 'Rejected')) { setCur(null); reload() }
  }
  return (
    <>
      <PageHead title="Approvals" sub="Documents above an approval threshold. You cannot approve what you prepared, and only within your level and limit." />
      {error && <div className="alert bad">{error}</div>}
      {!!stuck?.length && <div className="card">
        <h3>Approved — awaiting posting</h3>
        <p className="muted">These cleared approval but still need Post/Confirm run again to take effect — they have no GL or stock impact yet.</p>
        <ul>{stuck.map((s, i) => <li key={i}>{s.label}{s.route && <> — <Link to={s.route}>open</Link></>}</li>)}</ul>
      </div>}
      <Tabs tabs={[['mine', 'Waiting for me'], ['pending', 'All pending'], ['all', 'History']]} value={tab} onChange={setTab} />
      <div className="card"><DataTable rows={data?.results} onRow={setCur} empty="Nothing waiting." cols={[
        { key: 'created_at', title: 'Requested', render: (r) => fmtDate(r.created_at.slice(0, 10)) }, { key: 'document_type', title: 'Document', render: (r) => label(r.document_type) },
        { key: 'document_label', title: 'Reference' }, { key: 'amount', title: 'Amount (base)', num: true, render: (r) => money(r.amount) }, { key: 'requested_by_name', title: 'By' },
        { key: 'step', title: 'Step', render: (r) => r.state === 'pending' ? `${r.current_step + 1} of ${r.levels.length} · needs level ${r.required_level}` : '' },
        { key: 'state', title: 'State', render: (r) => <StateBadge state={r.state} /> }]} /></div>
      {cur && <Modal title={`${label(cur.document_type)} — ${cur.document_label}`} onClose={() => setCur(null)}
        footer={cur.state === 'pending' && <><button className="danger" onClick={() => decide(false)}>Reject</button><button className="primary" onClick={() => decide(true)}>Approve</button></>}>
        <dl className="kv"><dt>Amount</dt><dd>{money(cur.amount)}</dd><dt>Rule</dt><dd>{cur.rule_name}</dd><dt>Requested by</dt><dd>{cur.requested_by_name}</dd><dt>Chain</dt><dd>{cur.levels.map((l: number) => `L${l}`).join(' → ')}</dd></dl>
        {cur.decisions.map((d: any, i: number) => <div key={i} className={`alert ${d.approved ? 'ok' : 'bad'}`}>Step {d.step + 1}: {d.approved ? 'Approved' : 'Rejected'} by {d.user_name} {d.comment && `— “${d.comment}”`}</div>)}
        <div className="muted">Open the document from its module to review the details before deciding.</div>
      </Modal>}
    </>
  )
}

// ------------------------------------------------------------------ periods
export function Periods() {
  const { can } = useAuth()
  const { data, error, reload } = useFetch<any[]>('/fiscal-years/')
  const { run } = useAction()
  const [closing, setClosing] = useState<number | null>(null)
  const setState = async (p: any, state: string) => {
    if (state === 'locked' && !window.confirm(`Lock ${p.name}? This is permanent: nobody can post into it again.`)) return
    if (await run(() => post(`/fiscal-periods/${p.id}/set_state/`, { state }), `${p.name}: ${state}`)) reload()
  }
  const openYear = async () => { const y = window.prompt('Start year of the new fiscal year:', String(new Date().getFullYear() + 1)); if (y && await run(() => post('/fiscal-years/open/', { start_year: Number(y) }), 'Fiscal year created')) reload() }
  // Item #8 (FC's Section 17 item 4 review): year-end close now always opens a maker-checker
  // request instead of posting the closing entry immediately -- close_year's response is
  // {pending_approval, request}, never a closing entry, so there's nothing to show here until a
  // second CFO/CEO-level approver clears it via the Approvals page and someone applies it.
  const closeYear = async (fy: any) => {
    if (!window.confirm(`Request year-end closing for ${fy.name}? This needs a second CFO/CEO-level approval before it takes effect.`)) return
    const reason = window.prompt('Reason for year-end close (recorded for audit):') ?? ''
    if (await run(() => post(`/fiscal-years/${fy.id}/close_year/`, { reason }), 'Year-end close requested — pending approval')) reload()
  }
  // Item #8 continued: a LOCKED period can no longer be reopened directly -- this opens the same
  // kind of maker-checker request, applied later once a second approver clears it.
  const requestReopen = async (p: any) => {
    const reason = window.prompt(`Reason for reopening ${p.name} (recorded for audit):`) ?? ''
    if (await run(() => post(`/fiscal-periods/${p.id}/request-reopen/`, { reason }), 'Reopen requested — pending approval')) reload()
  }
  // Item #9 (FC's Section 17 item 4 review continued): holding ledger.period.post_closed is no
  // longer enough on its own to post into a CLOSED period -- a second, CFO/CEO-level approval
  // with a recorded reason is required first. This only opens the request; once a second approver
  // clears it via the Approvals page, the next document posted into this period consumes it.
  const requestClosedPosting = async (p: any) => {
    const reason = window.prompt(`Reason for posting into ${p.name} while it's closed (recorded for audit):`) ?? ''
    if (await run(() => post(`/fiscal-periods/${p.id}/request-closed-posting/`, { reason }), 'Posting-override requested — pending approval')) reload()
  }
  return (
    <>
      <PageHead title="Fiscal Years & Periods" sub="Open → Closed (only privileged users may post) → Locked (nobody may post, permanent)." actions={can('ledger.period.manage') && <button className="primary" onClick={openYear}>+ Open fiscal year</button>} />
      {error && <div className="alert bad">{error}</div>}
      <div className="stack">{data?.map((fy) => (
        <div className="card" key={fy.id}>
          <div className="card-head"><h2>Fiscal year {fy.name}</h2><span className="muted">{fmtDate(fy.start_date)} – {fmtDate(fy.end_date)}</span>{fy.closed && <span className="badge ok">Closed · {fy.closing_entry_number || 'no P&L'}</span>}<span style={{ flex: 1 }} />
            {!fy.closed && can('ledger.year.close') && <button onClick={() => closeYear(fy)}>Year-end close</button>}
            {fy.closing_entry && <button className="sm" onClick={() => setClosing(fy.closing_entry)}>Closing entry</button>}</div>
          <DataTable rows={fy.periods} cols={[{ key: 'name', title: 'Period' }, { key: 'start_date', title: 'From', render: (p) => fmtDate(p.start_date) }, { key: 'end_date', title: 'To', render: (p) => fmtDate(p.end_date) },
            { key: 'state', title: 'State', render: (p) => <StateBadge state={p.state} /> },
            { key: 'a', title: '', render: (p) => <div className="row" style={{ justifyContent: 'flex-end' }}>
              {p.state === 'open' && can('ledger.period.close') && <button className="sm" onClick={() => setState(p, 'closed')}>Close</button>}
              {p.state === 'closed' && can('ledger.period.close') && <button className="sm" onClick={() => setState(p, 'open')}>Reopen</button>}
              {p.state === 'closed' && can('ledger.period.post_closed') && <button className="sm" onClick={() => requestClosedPosting(p)}>Request posting override</button>}
              {p.state === 'locked' && can('ledger.period.close') && <button className="sm" onClick={() => requestReopen(p)}>Request reopen</button>}
              {p.state !== 'locked' && can('ledger.period.lock') && <button className="sm danger" onClick={() => setState(p, 'locked')}>Lock</button>}</div> }]} />
        </div>))}</div>
      {closing && <EntryById id={closing} onClose={() => setClosing(null)} />}
    </>
  )
}

// ------------------------------------------------------------------ settings
export function Settings() {
  const [tab, setTab] = useState('company')
  return (
    <>
      <PageHead title="Accounting Setup" />
      <Tabs tabs={[['company', 'Company'], ['defaults', 'Default accounts'], ['journals', 'Journals'], ['taxes', 'Taxes'], ['rates', 'Exchange rates'], ['rules', 'Approval rules'], ['cc', 'Cost centers'], ['proj', 'Projects']]} value={tab} onChange={setTab} />
      {tab === 'company' && <CompanyTab />}{tab === 'defaults' && <DefaultsTab />}{tab === 'journals' && <SimpleCrud path="/journals/" title="Journal" fields={JOURNAL_FIELDS} />}
      {tab === 'taxes' && <SimpleCrud path="/taxes/" title="Tax" fields={TAX_FIELDS} />}{tab === 'rates' && <SimpleCrud path="/exchange-rates/" title="Exchange rate" fields={RATE_FIELDS} />}
      {tab === 'rules' && <SimpleCrud path="/approval-rules/" title="Approval rule" fields={RULE_FIELDS} />}{tab === 'cc' && <SimpleCrud path="/cost-centers/" title="Cost center" fields={[{ k: 'code', l: 'Code' }, { k: 'name', l: 'Name' }, { k: 'active', l: 'Active', t: 'bool' }]} />}
      {tab === 'proj' && <SimpleCrud path="/projects/" title="Project" fields={[{ k: 'code', l: 'Code' }, { k: 'name', l: 'Name' }, { k: 'active', l: 'Active', t: 'bool' }]} />}
    </>
  )
}

function CompanyTab() {
  const { data, setData, reload } = useFetch<any>('/company/current/')
  const { run, busy } = useAction()
  const { can } = useAuth()
  if (!data) return null
  const set = (k: string, v: any) => setData({ ...data, [k]: v })
  const ro = !can('core.company.manage')
  // Item #8 (FC's Section 3 and Section 17 item 4 review): EVERY field here now goes through a
  // mandatory second, CFO/CEO-level approval -- the PATCH no longer applies immediately, so
  // re-fetch the real (still-unapplied) company record afterwards instead of leaving the form
  // showing the pending edit as if it had already taken effect.
  const save = async () => {
    const reason = window.prompt('Reason for this settings change (recorded for audit):') ?? ''
    if (await run(() => patch('/company/current/', { ...data, reason }), 'Settings change requested — pending approval')) reload()
  }
  return <div className="card card-body stack">
    <div className="grid form">
      {[['name', 'Trading name'], ['name_ar', 'الاسم التجاري بالعربية'], ['legal_name', 'Legal name'], ['tax_number', 'Tax registration no. (9 digits)'], ['registration_number', 'Commercial registration'], ['tax_office', 'Tax office (المأمورية)'], ['country', 'Country']].map(([k, l]) => <Field key={k} label={l}><input value={data[k] || ''} onChange={(e) => set(k, e.target.value)} disabled={ro} /></Field>)}
      <Field label="Base currency" hint="Fixed at company creation"><input value={data.base_currency} disabled /></Field>
      <Field label="Books locked up to" hint="No posting on or before this date"><input type="date" value={data.lock_date || ''} onChange={(e) => set('lock_date', e.target.value || null)} disabled={ro} /></Field>
      <Field label="Bill price tolerance %" hint="3-way match: allowed excess over PO price"><input className="num" value={data.bill_price_tolerance_pct} onChange={(e) => set('bill_price_tolerance_pct', e.target.value)} disabled={ro} /></Field>
    </div>
    <Field label="Address"><textarea rows={2} value={data.address} onChange={(e) => set('address', e.target.value)} disabled={ro} /></Field>
    {!ro && <div><button className="primary" disabled={busy} onClick={save}>Save</button></div>}
  </div>
}

const DEFAULTS: [string, string, (a: any) => boolean][] = [
  ['receivable_account', 'Accounts receivable', (a) => a.account_type === 'receivable'], ['payable_account', 'Accounts payable', (a) => a.account_type === 'payable'],
  ['grni_account', 'Goods received not invoiced', (a) => a.account_type === 'grni'], ['price_variance_account', 'Purchase price variance', (a) => a.account_class === 'expense'],
  ['inventory_adjustment_account', 'Inventory adjustments', (a) => a.account_class === 'expense'], ['fx_gain_account', 'Realised FX gain', (a) => a.account_class === 'income'],
  ['fx_loss_account', 'Realised FX loss', (a) => a.account_class === 'expense'], ['retained_earnings_account', 'Retained earnings', (a) => a.account_type === 'retained_earnings'],
]
const JOURNAL_DEFAULTS: [string, string][] = [['sales_journal', 'Sales journal'], ['purchase_journal', 'Purchase journal'], ['inventory_journal', 'Inventory journal'],
  ['opening_journal', 'Opening balances journal'], ['depreciation_journal', 'Depreciation journal'], ['general_journal', 'General journal'], ['closing_journal', 'Closing journal']]
// Expected Credit Loss provisioning rates (%) applied to each AR aging bucket -- see
// apps.billing.services.ecl_aged_receivables / apps.ledger.models.AccountingSettings. FC to
// confirm actual rates; they default to 0% (no provision) until set here.
const ECL_RATES: [string, string][] = [['ecl_rate_current', 'Current'], ['ecl_rate_1_30', '1–30 days'], ['ecl_rate_31_60', '31–60 days'], ['ecl_rate_61_90', '61–90 days'], ['ecl_rate_over_90', 'Over 90 days']]
function DefaultsTab() {
  const { data, setData } = useFetch<any>('/accounting-settings/')
  const { run, busy } = useAction()
  if (!data) return null
  return <div className="card card-body stack">
    <div className="grid form">{DEFAULTS.map(([k, l, f]) => <Field key={k} label={l}><AccountSelect value={data[k]} onChange={(v) => setData({ ...data, [k]: v })} filter={f} /></Field>)}
      {JOURNAL_DEFAULTS.map(([k, l]) => <Field key={k} label={l}><JournalSelect value={data[k]} onChange={(v) => setData({ ...data, [k]: v })} /></Field>)}</div>
    <h3>Expected Credit Loss (bad-debt) provision rates</h3>
    <div className="muted">Applied to each AR aging bucket on the "ECL aged receivables" report. Leave at 0% if you don't provision for bad debts.</div>
    <div className="grid form">{ECL_RATES.map(([k, l]) => <Field key={k} label={`${l} %`}><input className="num" value={data[k] ?? ''} onChange={(e) => setData({ ...data, [k]: e.target.value })} /></Field>)}</div>
    <h3>Bank overdraft control</h3>
    <div className="muted">When a payment or cheque clearing would run a bank/cash account further below zero than its own overdraft facility (set per account in the Chart of Accounts). "Allow" (default) keeps today's behaviour with no check at all.</div>
    <div className="grid form">
      <Field label="Policy"><select value={data.overdraft_policy} onChange={(e) => setData({ ...data, overdraft_policy: e.target.value })}>
        <option value="allow">Allow (no check)</option><option value="warn">Warn (post, but record it for review)</option><option value="block">Block (unless a Financial Controller or above posts it)</option>
      </select></Field>
    </div>
    <h3>Imprest / petty-cash controls</h3>
    <div className="muted">Each custodian's own float ceiling and account are set on their journal (Settings → Journals). The company-wide ceiling and per-custodian account uniqueness below are always enforced; the single-payment cap and top-up ceiling at posting time follow the policy below ("Allow", the default, keeps today's behaviour with no check at all).</div>
    <div className="grid form">
      <Field label="Company-wide ceiling (total of every custodian's float)"><input className="num" value={data.imprest_company_ceiling ?? ''} onChange={(e) => setData({ ...data, imprest_company_ceiling: e.target.value })} /></Field>
      <Field label="Single cash payment cap"><input className="num" value={data.imprest_single_payment_cap ?? ''} onChange={(e) => setData({ ...data, imprest_single_payment_cap: e.target.value })} /></Field>
      <Field label="Policy"><select value={data.imprest_policy} onChange={(e) => setData({ ...data, imprest_policy: e.target.value })}>
        <option value="allow">Allow (no check)</option><option value="warn">Warn (post, but record it for review)</option><option value="block">Block (unless a Financial Controller or above posts it)</option>
      </select></Field>
    </div>
    <div><button className="primary" disabled={busy} onClick={() => run(() => patch('/accounting-settings/', data), 'Saved')}>Save</button></div>
  </div>
}

type FieldDef = { k: string; l: string; t?: 'bool' | 'num' | 'date' | 'account' | 'currency' | 'select' | 'levels' | 'user'; opts?: [string, string][]; f?: (a: any) => boolean; show?: (r: any) => any }
const JOURNAL_FIELDS: FieldDef[] = [{ k: 'code', l: 'Code' }, { k: 'name', l: 'Name' }, { k: 'type', l: 'Type', t: 'select', opts: [['general', 'General'], ['bank', 'Bank'], ['cash', 'Cash'], ['sale', 'Sales'], ['purchase', 'Purchases'], ['inventory', 'Inventory']] },
  { k: 'default_account', l: 'Bank / cash account', t: 'account', f: (a) => ['bank', 'cash'].includes(a.account_type) }, { k: 'currency', l: 'Currency (optional)', t: 'currency' }, { k: 'allow_manual', l: 'Allow manual entries', t: 'bool' },
  { k: 'is_imprest', l: 'Imprest / petty-cash fund', t: 'bool' }, { k: 'imprest_amount', l: 'Float amount / ceiling', t: 'num' },
  { k: 'custodian', l: 'Custodian', t: 'user' }, { k: 'active', l: 'Active', t: 'bool' }]
const TAX_FIELDS: FieldDef[] = [{ k: 'code', l: 'Code' }, { k: 'name', l: 'Name' }, { k: 'name_ar', l: 'الاسم بالعربية' }, { k: 'scope', l: 'Scope', t: 'select', opts: [['sale', 'Sales'], ['purchase', 'Purchases']] },
  { k: 'kind', l: 'Kind', t: 'select', opts: [['vat', 'VAT (added)'], ['withholding', 'Withholding (deducted)'], ['other', 'Other ETA tax (added) — table/entertainment/stamp']] }, { k: 'rate', l: 'Rate %', t: 'num' },
  { k: 'eta_type', l: 'ETA tax type (T1, T4, T2, T3…)' }, { k: 'eta_subtype', l: 'ETA sub-type (V009, W004…)' }, { k: 'min_base', l: 'Withholding from amount (EGP)', t: 'num' },
  { k: 'price_include', l: 'Prices include tax', t: 'bool' },
  { k: 'account', l: 'Tax account', t: 'account', f: (a) => ['tax_input', 'tax_output', 'wht_payable', 'wht_receivable', 'other_tax_input', 'other_tax_output'].includes(a.account_type) },
  { k: 'active', l: 'Active', t: 'bool' }]
const RATE_FIELDS: FieldDef[] = [{ k: 'currency', l: 'Currency', t: 'currency' }, { k: 'date', l: 'Effective date', t: 'date' }, { k: 'rate', l: '1 unit = ? base currency', t: 'num' }]
const RULE_FIELDS: FieldDef[] = [{ k: 'name', l: 'Name' }, { k: 'document_type', l: 'Document', t: 'select', opts: [['purchase_order', 'Purchase order'], ['sales_order', 'Sales order'], ['vendor_bill', 'Vendor bill'], ['customer_invoice', 'Customer invoice'], ['payment', 'Payment'], ['journal_entry', 'Manual journal entry']] },
  { k: 'min_amount', l: 'From amount (base)', t: 'num' }, { k: 'approver_levels', l: 'Approver levels in order', t: 'levels', show: (r) => r.approver_levels.map((l: number) => `L${l}`).join(' → ') }, { k: 'active', l: 'Active', t: 'bool' }]

function SimpleCrud({ path, title, fields }: { path: string; title: string; fields: FieldDef[] }) {
  const { data, reload } = useFetch<any>(path, { page_size: 500 })
  const rows = Array.isArray(data) ? data : data?.results
  const [edit, setEdit] = useState<any>(null)
  const { run, busy } = useAction()
  const save = async () => {
    const { id, ...b } = edit
    if (typeof b.approver_levels === 'string') b.approver_levels = b.approver_levels.split(/[ ,>→]+/).filter(Boolean).map(Number)
    if (await run(() => (id ? patch(`${path}${id}/`, b) : post(path, b)), 'Saved')) { setEdit(null); invalidateOptions(); reload() }
  }
  const render = (f: FieldDef, r: any) => f.show ? f.show(r) : f.t === 'bool' ? (r[f.k] ? '✓' : '') : f.t === 'num' ? num(r[f.k]).toLocaleString() : f.t === 'select' ? f.opts?.find(([k]) => k === r[f.k])?.[1] : f.t === 'account' ? (r[f.k] ?? '') : r[f.k]
  return <div className="card">
    <div className="toolbar"><span style={{ flex: 1 }} /><button className="primary" onClick={() => setEdit(Object.fromEntries(fields.map((f) => [f.k, f.t === 'bool' ? true : f.t === 'levels' ? '4' : null])))}>+ New {title.toLowerCase()}</button></div>
    <DataTable rows={rows} onRow={(r) => setEdit({ ...r, approver_levels: r.approver_levels?.join(', ') })} cols={fields.filter((f) => f.t !== 'account' && f.t !== 'user').map((f) => ({ key: f.k, title: f.l, render: (r: any) => render(f, r) }))} />
    {edit && <Modal title={edit.id ? `Edit ${title.toLowerCase()}` : `New ${title.toLowerCase()}`} onClose={() => setEdit(null)} footer={<><button onClick={() => setEdit(null)}>Cancel</button><button className="primary" disabled={busy} onClick={save}>Save</button></>}>
      {fields.map((f) => {
        const v = edit[f.k]; const set = (x: any) => setEdit({ ...edit, [f.k]: x })
        if (f.t === 'bool') return <label key={f.k} className="check"><input type="checkbox" checked={!!v} onChange={(e) => set(e.target.checked)} />{f.l}</label>
        return <Field key={f.k} label={f.l} hint={f.t === 'levels' ? 'e.g. "4" or "4, 5" (Controller then CFO)' : undefined}>
          {f.t === 'select' ? <select value={v ?? ''} onChange={(e) => set(e.target.value)}><option value="">Select…</option>{f.opts!.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select>
            : f.t === 'account' ? <AccountSelect allowEmpty value={v} onChange={set} filter={f.f} />
              : f.t === 'user' ? <UserSelect allowEmpty value={v} onChange={set} />
              : f.t === 'currency' ? <CurrencySelect allowEmpty value={v} onChange={set} />
                : <input type={f.t === 'date' ? 'date' : 'text'} className={f.t === 'num' ? 'num' : ''} value={v ?? ''} onChange={(e) => set(e.target.value)} />}
        </Field>
      })}
    </Modal>}
  </div>
}

// ------------------------------------------------------------------ users & roles
export function Users() {
  const { can, canGlobal, me } = useAuth()
  const [tab, setTab] = useState('users')
  const users = useFetch<any>('/users/', { page_size: 500 })
  const roles = useFetch<any[]>('/roles/')
  const perms = useFetch<any[]>('/permissions/')
  // Global (cross-company) roles -- CEO / Central Controller / Central Accounting Manager. Only
  // fetched for someone who can actually grant them, matching the backend's own restriction
  // (UserSerializer.validate_global_role_ids: CEO-only, strictly more sensitive than a company role).
  const globalRoles = useFetch<any[]>(canGlobal('company.activate') ? '/global-roles/' : null)
  const [u, setU] = useState<any>(null)
  const [r, setR] = useState<any>(null)
  const { run, busy } = useAction()
  const saveUser = async () => {
    const { id, roles: _r, global_roles: _gr, locked, mfa_enabled, last_login, membership_active, is_active, ...b } = u
    void _r; void _gr; void locked; void mfa_enabled; void last_login; void membership_active; void is_active
    if (!b.password) delete b.password
    if (await run(() => (id ? patch(`/users/${id}/`, b) : post('/users/', b)), 'User saved')) { setU(null); users.reload() }
  }
  const saveRole = async () => { const { id, ...b } = r; if (await run(() => (id ? patch(`/roles/${id}/`, b) : post('/roles/', b)), 'Role saved')) { setR(null); roles.reload() } }
  const act = async (id: number, a: string, msg: string) => { if (window.confirm(`${msg}?`) && await run(() => post(`/users/${id}/${a}/`), 'Done')) users.reload() }
  const modules = Array.from(new Set((perms.data || []).map((p) => p.module)))
  return (
    <>
      <PageHead title="Users & Roles" sub="Roles carry a managerial level (0–5), an approval limit and fine-grained permissions. You can only grant rights you hold yourself."
        actions={can('iam.user.manage') && (tab === 'users' ? <button className="primary" onClick={() => setU({ username: '', email: '', first_name: '', last_name: '', role_ids: [], global_role_ids: [], password: '' })}>+ New user</button> : can('iam.role.manage') && <button className="primary" onClick={() => setR({ name: '', level: 1, permissions: [], approval_limit: '0', active: true, is_business_approver: false })}>+ New role</button>)} />
      <Tabs tabs={[['users', 'Users'], ['roles', 'Roles & permissions']]} value={tab} onChange={setTab} />
      {tab === 'users' ? <div className="card"><DataTable rows={users.data?.results} onRow={(x) => can('iam.user.manage') && setU({ ...x, role_ids: x.roles.map((y: any) => y.id), global_role_ids: x.global_roles.map((y: any) => y.id), password: '' })} cols={[
        { key: 'username', title: 'Username' }, { key: 'name', title: 'Name', render: (x) => `${x.first_name} ${x.last_name}` }, { key: 'email', title: 'Email' },
        { key: 'roles', title: 'Roles', render: (x) => <>{x.roles.map((y: any) => <span key={y.id} className="badge" style={{ marginRight: 4 }}>{y.name}</span>)}{x.global_roles.map((y: any) => <span key={`g${y.id}`} className="badge warn" style={{ marginRight: 4 }} title="Global (cross-company) role">{y.name}</span>)}</> },
        { key: 'mfa', title: 'MFA', render: (x) => x.mfa_enabled ? <span className="badge ok">On</span> : <span className="badge">Off</span> },
        { key: 'st', title: 'Status', render: (x) => <>{!x.membership_active && <span className="badge bad">Removed from company</span>} {!x.is_active && <span className="badge bad">Disabled</span>} {x.locked && <span className="badge bad">Locked</span>}</> },
        { key: 'last_login', title: 'Last login', render: (x) => x.last_login ? new Date(x.last_login).toLocaleString() : '—' },
        { key: 'a', title: '', render: (x) => can('iam.user.manage') && x.id !== me?.id && <div className="row" onClick={(e) => e.stopPropagation()}>{x.locked && <button className="sm" onClick={() => act(x.id, 'unlock', 'Unlock this account')}>Unlock</button>}{x.mfa_enabled && <button className="sm" onClick={() => act(x.id, 'reset_mfa', 'Reset MFA (user must re-enrol)')}>Reset MFA</button>}{x.membership_active ? <button className="sm danger" onClick={() => act(x.id, 'deactivate', `Remove ${x.username} from this company? They keep their account and access to any other company they're staffed on`)}>Remove</button> : <button className="sm" onClick={() => act(x.id, 'reactivate', `Restore ${x.username} to this company, with the roles they had before`)}>Restore</button>}</div> }]} /></div>
        : <div className="card"><DataTable rows={roles.data} onRow={(x) => can('iam.role.manage') && setR({ ...x })} cols={[{ key: 'name', title: 'Role', render: (x) => <>{x.name} {x.is_business_approver && <span className="badge warn" title="Approval-only, outside the accounting ladder">Business approver</span>}</> }, { key: 'level', title: 'Level', render: (x) => `L${x.level}` },
          { key: 'approval_limit', title: 'Approval limit', num: true, render: (x) => x.approval_limit === null ? 'Unlimited' : money(x.approval_limit) }, { key: 'n', title: 'Permissions', num: true, render: (x) => x.permissions.length }, { key: 'description', title: 'Description' }]} /></div>}
      {u && <Modal title={u.id ? u.username : 'New user'} onClose={() => setU(null)} footer={<><button onClick={() => setU(null)}>Cancel</button><button className="primary" disabled={busy} onClick={saveUser}>Save</button></>}>
        <div className="grid form">{[['username', 'Username'], ['email', 'Email'], ['first_name', 'First name'], ['last_name', 'Last name']].map(([k, l]) => <Field key={k} label={l}><input value={u[k]} onChange={(e) => setU({ ...u, [k]: e.target.value })} disabled={k === 'username' && !!u.id} /></Field>)}</div>
        <Field label={u.id ? 'Reset password (leave empty to keep)' : 'Initial password'} hint="User must change it at first login."><input type="password" autoComplete="new-password" value={u.password} onChange={(e) => setU({ ...u, password: e.target.value })} /></Field>
        <Field label="Roles in this company">{roles.data?.map((x) => <label key={x.id} className="check"><input type="checkbox" checked={u.role_ids.includes(x.id)} onChange={(e) => setU({ ...u, role_ids: e.target.checked ? [...u.role_ids, x.id] : u.role_ids.filter((i: number) => i !== x.id) })} />{x.name} <span className="muted">L{x.level}</span></label>)}</Field>
        {canGlobal('company.activate') && <Field label="Global roles (cross-company authority)" hint="CEO-only. Spans every company -- e.g. final approval to activate a new company, or viewing the team-activity portal across all companies.">
          {globalRoles.data?.map((x) => <label key={x.id} className="check"><input type="checkbox" checked={u.global_role_ids.includes(x.id)} onChange={(e) => setU({ ...u, global_role_ids: e.target.checked ? [...u.global_role_ids, x.id] : u.global_role_ids.filter((i: number) => i !== x.id) })} />{x.name} <span className="muted">L{x.level}</span></label>)}
        </Field>}
        {u.id && !u.membership_active && <div className="alert warn">Removed from this company. Use the Restore button on the list to bring them back instead of editing roles here.</div>}
      </Modal>}
      {r && <Modal wide title={r.id ? r.name : 'New role'} onClose={() => setR(null)} footer={<><button onClick={() => setR(null)}>Cancel</button><button className="primary" disabled={busy} onClick={saveRole}>Save</button></>}>
        <div className="grid form"><Field label="Name"><input value={r.name} onChange={(e) => setR({ ...r, name: e.target.value })} /></Field>
          <Field label="Managerial level" hint={r.is_business_approver ? 'Business-approver tiers (6-10), separate from the 0-5 accounting ladder' : 'Used by approval rules'}>
            <select value={r.level} onChange={(e) => setR({ ...r, level: Number(e.target.value) })}>{(r.is_business_approver ? [6, 7, 8, 9, 10] : [0, 1, 2, 3, 4, 5]).map((l) => <option key={l} value={l}>L{l}</option>)}</select></Field>
          <Field label="Approval limit" hint="Empty = unlimited"><input className="num" value={r.approval_limit ?? ''} onChange={(e) => setR({ ...r, approval_limit: e.target.value === '' ? null : e.target.value })} /></Field></div>
        <Field label="Description"><input value={r.description || ''} onChange={(e) => setR({ ...r, description: e.target.value })} /></Field>
        <label className="check"><input type="checkbox" checked={r.is_business_approver} onChange={(e) => {
          const isBa = e.target.checked
          setR({ ...r, is_business_approver: isBa,
            level: isBa ? (r.level > 5 ? r.level : 6) : (r.level > 5 ? 1 : r.level),
            permissions: isBa ? r.permissions.filter((c: string) => c === 'approvals.request.decide' || c === 'approvals.request.view') : r.permissions })
        }} />Business approver <span className="muted">— approval-only role outside the accounting ladder (company CEO/partner); set per company</span></label>
        {r.is_business_approver
          ? <div className="card card-body"><h3 style={{ marginBottom: 8 }}>Approvals</h3>
            {perms.data!.filter((p) => p.code === 'approvals.request.decide' || p.code === 'approvals.request.view').map((p) => <label key={p.code} className="check" style={{ marginBottom: 4 }}><input type="checkbox" checked={r.permissions.includes(p.code)} onChange={(e) => setR({ ...r, permissions: e.target.checked ? [...r.permissions, p.code] : r.permissions.filter((c: string) => c !== p.code) })} />{p.description} <span className="mono muted" style={{ fontSize: 11 }}>{p.code}</span></label>)}
          </div>
          : <div className="grid two">{modules.map((m) => <div key={m} className="card card-body"><h3 style={{ marginBottom: 8 }}>{label(m)}</h3>
            {perms.data!.filter((p) => p.module === m).map((p) => <label key={p.code} className="check" style={{ marginBottom: 4 }}><input type="checkbox" checked={r.permissions.includes(p.code)} onChange={(e) => setR({ ...r, permissions: e.target.checked ? [...r.permissions, p.code] : r.permissions.filter((c: string) => c !== p.code) })} />{p.description} <span className="mono muted" style={{ fontSize: 11 }}>{p.code}</span></label>)}</div>)}</div>}
      </Modal>}
    </>
  )
}

// ------------------------------------------------------------------ integrations
export function Integrations() {
  const { can } = useAuth()
  const keys = useFetch<any>(can('integrations.apikey.manage') ? '/api-keys/' : null)
  const hooks = useFetch<any>(can('integrations.webhook.manage') ? '/webhooks/' : null)
  const deliveries = useFetch<any>(can('integrations.webhook.manage') ? '/webhook-deliveries/' : null)
  const events = useFetch<string[]>(can('integrations.webhook.manage') ? '/webhooks/events/' : null)
  const perms = useFetch<any[]>('/permissions/')
  const [k, setK] = useState<any>(null)
  const [h, setH] = useState<any>(null)
  const [secret, setSecret] = useState<any>(null)
  const { run, busy } = useAction()
  const saveKey = async () => { const r = await run(() => post('/api-keys/', k)); if (r) { setK(null); setSecret({ title: 'API key created', value: r.key, note: r.warning }); keys.reload() } }
  const saveHook = async () => { const r = await run(() => (h.id ? patch(`/webhooks/${h.id}/`, h) : post('/webhooks/', h))); if (r) { setH(null); if (r.secret) setSecret({ title: 'Webhook signing secret', value: r.secret, note: r.warning }); hooks.reload() } }
  return (
    <>
      <PageHead title="Integrations" sub={<>Connect other apps through the REST API (<a href="/api/docs/" target="_blank" rel="noreferrer">interactive API docs</a>) and signed webhooks.</>} />
      <div className="stack">
        {can('integrations.apikey.manage') && <div className="card"><div className="card-head"><h2>API keys</h2><span className="muted">A key acts as you, limited to its scopes.</span><span style={{ flex: 1 }} /><button className="primary" onClick={() => setK({ name: '', scopes: [], allowed_ips: [], expires_at: null })}>+ New key</button></div>
          <DataTable rows={keys.data?.results} cols={[{ key: 'name', title: 'Name' }, { key: 'prefix', title: 'Prefix', render: (x) => <span className="mono">{x.prefix}…</span> }, { key: 'owner_name', title: 'Owner' }, { key: 'scopes', title: 'Scopes', render: (x) => x.scopes.length },
            { key: 'last_used_at', title: 'Last used', render: (x) => x.last_used_at ? new Date(x.last_used_at).toLocaleString() : 'never' }, { key: 'active', title: 'Status', render: (x) => x.active ? <span className="badge ok">Active</span> : <span className="badge bad">Revoked</span> },
            { key: 'a', title: '', render: (x) => x.active && <button className="sm danger" onClick={async () => { if (window.confirm('Revoke this key?') && await run(() => patch(`/api-keys/${x.id}/`, { active: false }), 'Revoked')) keys.reload() }}>Revoke</button> }]} /></div>}
        {can('integrations.webhook.manage') && <div className="card"><div className="card-head"><h2>Webhooks</h2><span className="muted">HTTPS POST with HMAC-SHA256 signature on business events.</span><span style={{ flex: 1 }} /><button className="primary" onClick={() => setH({ name: '', url: 'https://', events: [], active: true })}>+ New webhook</button></div>
          <DataTable rows={hooks.data?.results} onRow={setH} cols={[{ key: 'name', title: 'Name' }, { key: 'url', title: 'URL', render: (x) => <span className="mono">{x.url}</span> }, { key: 'events', title: 'Events', render: (x) => x.events.join(', ') }, { key: 'active', title: '', render: (x) => x.active ? <span className="badge ok">Active</span> : <span className="badge">Paused</span> }]} />
          <div className="card-head" style={{ borderTop: '1px solid var(--border)' }}><h3>Recent deliveries</h3></div>
          <DataTable rows={deliveries.data?.results?.slice(0, 20)} cols={[{ key: 'created_at', title: 'Time', render: (x) => new Date(x.created_at).toLocaleString() }, { key: 'event', title: 'Event' }, { key: 'status', title: 'Status', render: (x) => <StateBadge state={x.status} /> }, { key: 'attempts', title: 'Attempts', num: true }, { key: 'last_status_code', title: 'HTTP' }, { key: 'last_error', title: 'Error' }]} /></div>}
      </div>
      {k && <Modal wide title="New API key" onClose={() => setK(null)} footer={<><button onClick={() => setK(null)}>Cancel</button><button className="primary" disabled={busy || !k.name || !k.scopes.length} onClick={saveKey}>Create key</button></>}>
        <div className="grid form"><Field label="Name (which app uses it)"><input value={k.name} onChange={(e) => setK({ ...k, name: e.target.value })} /></Field>
          <Field label="Expires"><input type="date" value={k.expires_at?.slice(0, 10) || ''} onChange={(e) => setK({ ...k, expires_at: e.target.value ? `${e.target.value}T23:59:59Z` : null })} /></Field>
          <Field label="Allowed IPs" hint="Comma-separated; empty = any"><input value={k.allowed_ips.join(', ')} onChange={(e) => setK({ ...k, allowed_ips: e.target.value.split(',').map((s) => s.trim()).filter(Boolean) })} /></Field></div>
        <Field label="Scopes (least privilege)"><div className="grid two">{perms.data?.map((p) => <label key={p.code} className="check"><input type="checkbox" checked={k.scopes.includes(p.code)} onChange={(e) => setK({ ...k, scopes: e.target.checked ? [...k.scopes, p.code] : k.scopes.filter((c: string) => c !== p.code) })} />{p.description}</label>)}</div></Field>
      </Modal>}
      {h && <Modal title={h.id ? h.name : 'New webhook'} onClose={() => setH(null)} footer={<><button onClick={() => setH(null)}>Cancel</button><button className="primary" disabled={busy} onClick={saveHook}>Save</button></>}>
        <Field label="Name"><input value={h.name} onChange={(e) => setH({ ...h, name: e.target.value })} /></Field>
        <Field label="Endpoint URL (HTTPS)"><input value={h.url} onChange={(e) => setH({ ...h, url: e.target.value })} /></Field>
        <Field label="Events">{events.data?.map((ev) => <label key={ev} className="check"><input type="checkbox" checked={h.events.includes(ev)} onChange={(e) => setH({ ...h, events: e.target.checked ? [...h.events, ev] : h.events.filter((x: string) => x !== ev) })} /><span className="mono">{ev}</span></label>)}</Field>
        <label className="check"><input type="checkbox" checked={h.active} onChange={(e) => setH({ ...h, active: e.target.checked })} />Active</label>
      </Modal>}
      {secret && <Modal title={secret.title} onClose={() => setSecret(null)} footer={<button className="primary" onClick={() => setSecret(null)}>I have stored it</button>}>
        <div className="alert warn">{secret.note}</div><input className="mono" readOnly value={secret.value} onFocus={(e) => e.target.select()} />
      </Modal>}
    </>
  )
}

// ------------------------------------------------------------------ audit
export function Audit() {
  const [search, setSearch] = useState('')
  const [page, setPage] = useState(1)
  const { data, error } = useFetch<any>('/audit-log/', { search, page, page_size: 100 })
  const [verify, setVerify] = useState<any>(null)
  const [row, setRow] = useState<any>(null)
  return (
    <>
      <PageHead title="Audit Trail" sub="Append-only and hash-chained: every record includes the hash of the previous one, so any alteration is detectable."
        actions={<button onClick={async () => setVerify(await get('/audit-log/verify/'))}>Verify integrity</button>} />
      {error && <div className="alert bad">{error}</div>}
      {verify && <div className={`alert ${verify.intact ? 'ok' : 'bad'}`} style={{ marginBottom: 12 }}>{verify.intact ? `✓ Chain intact — ${verify.entries} records verified.` : `✗ Chain broken at record #${verify.first_broken_id}. Investigate immediately.`}</div>}
      <div className="card">
        <div className="toolbar"><input placeholder="Search user, action, object…" value={search} onChange={(e) => { setSearch(e.target.value); setPage(1) }} /><span style={{ flex: 1 }} /><button disabled={!data?.previous} onClick={() => setPage(page - 1)}>←</button><span>Page {page}</span><button disabled={!data?.next} onClick={() => setPage(page + 1)}>→</button></div>
        <DataTable rows={data?.results} onRow={setRow} cols={[{ key: 'at', title: 'Time', render: (x) => new Date(x.at).toLocaleString() }, { key: 'actor_label', title: 'User' }, { key: 'action', title: 'Action', render: (x) => <span className="badge">{x.action}</span> },
          { key: 'object_type', title: 'Object', render: (x) => <span className="mono">{x.object_type}</span> }, { key: 'object_repr', title: 'Record' }, { key: 'ip', title: 'IP' }]} />
      </div>
      {row && <Modal wide title={`${row.action} · ${row.object_repr}`} onClose={() => setRow(null)}>
        <dl className="kv"><dt>When</dt><dd>{new Date(row.at).toLocaleString()}</dd><dt>Who</dt><dd>{row.actor_label}</dd><dt>IP</dt><dd>{row.ip}</dd><dt>Request</dt><dd className="mono">{row.request_id}</dd><dt>Hash</dt><dd className="mono" style={{ wordBreak: 'break-all' }}>{row.hash}</dd></dl>
        <pre className="mono" style={{ background: 'var(--surface-2)', padding: 12, borderRadius: 8, overflow: 'auto', maxHeight: 400 }}>{JSON.stringify(row.changes, null, 2)}</pre>
      </Modal>}
    </>
  )
}
