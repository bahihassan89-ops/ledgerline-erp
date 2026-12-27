import { useState } from 'react'
import { Link } from 'react-router-dom'
import { AccountSelect, CompanySelect, CurrencySelect, JournalSelect, UserSelect } from '../components/pickers'
import { DataTable, Field, Modal, PageHead, StateBadge, Tabs, useAction } from '../components/ui'
import { get, patch, post } from '../lib/api'
import { useAuth } from '../lib/auth'
import { fmtDate, label, money, num } from '../lib/format'
import { invalidateOptions, useFetch } from '../lib/hooks'
import { useLang } from '../lib/i18n'
import { EntryById } from './JournalEntries'

// ------------------------------------------------------------------ approvals
export function Approvals() {
  const { t } = useLang()
  const [tab, setTab] = useState('mine')
  const { data, error, reload } = useFetch<any>('/approval-requests/', tab === 'mine' ? { mine: 1 } : tab === 'pending' ? { state: 'pending' } : {})
  // Item #10: an approval clearing only unblocks the original Post/Confirm action -- it doesn't
  // re-run it. Without this, a fully-approved document can sit with no GL/stock impact forever
  // if nobody remembers to go open it again. See approvals.services.awaiting_posting.
  const { data: stuck } = useFetch<any[]>('/approval-requests/awaiting_posting/')
  const [cur, setCur] = useState<any>(null)
  const { run } = useAction()
  const decide = async (approve: boolean) => {
    const comment = approve ? (window.prompt(t('Comment (optional):', 'تعليق (اختياري):')) ?? '') : window.prompt(t('Reason for rejection (required):', 'سبب الرفض (مطلوب):'))
    if (!approve && !comment) return
    if (await run(() => post(`/approval-requests/${cur.id}/${approve ? 'approve' : 'reject'}/`, { comment }), approve ? t('Approved', 'تم الاعتماد') : t('Rejected', 'تم الرفض'))) { setCur(null); reload() }
  }
  return (
    <>
      <PageHead title={t('Approvals', 'الموافقات')} sub={t('Documents above an approval threshold. You cannot approve what you prepared, and only within your level and limit.',
                                                             'المستندات التي تتجاوز حد الاعتماد. لا يمكنك اعتماد ما قمت بإعداده أنت، وذلك ضمن مستواك وحدك فقط.')} />
      {error && <div className="alert bad">{error}</div>}
      {!!stuck?.length && <div className="card">
        <h3>{t('Approved — awaiting posting', 'معتمد — بانتظار الترحيل')}</h3>
        <p className="muted">{t('These cleared approval but still need Post/Confirm run again to take effect — they have no GL or stock impact yet.',
                                 'تجاوزت هذه المستندات مرحلة الاعتماد لكنها لا تزال بحاجة إلى إعادة تشغيل الترحيل/التأكيد لتصبح نافذة — فلا تأثير لها بعد على الأستاذ العام أو المخزون.')}</p>
        <ul>{stuck.map((s, i) => <li key={i}>{s.label}{s.route && <> — <Link to={s.route}>{t('open', 'فتح')}</Link></>}</li>)}</ul>
      </div>}
      <Tabs tabs={[['mine', t('Waiting for me', 'بانتظاري')], ['pending', t('All pending', 'كل المعلّق')], ['all', t('History', 'السجل')]]} value={tab} onChange={setTab} />
      <div className="card"><DataTable rows={data?.results} onRow={setCur} empty={t('Nothing waiting.', 'لا يوجد شيء بالانتظار.')} cols={[
        { key: 'created_at', title: t('Requested', 'تاريخ الطلب'), render: (r) => fmtDate(r.created_at.slice(0, 10)) }, { key: 'document_type', title: t('Document', 'المستند'), render: (r) => label(r.document_type) },
        { key: 'document_label', title: t('Reference', 'المرجع') }, { key: 'amount', title: t('Amount (base)', 'المبلغ (بالعملة الأساسية)'), num: true, render: (r) => money(r.amount) }, { key: 'requested_by_name', title: t('By', 'بواسطة') },
        { key: 'step', title: t('Step', 'الخطوة'), render: (r) => r.state === 'pending' ? t(`${r.current_step + 1} of ${r.levels.length} · needs level ${r.required_level}`, `${r.current_step + 1} من ${r.levels.length} · يتطلب المستوى ${r.required_level}`) : '' },
        { key: 'state', title: t('State', 'الحالة'), render: (r) => <StateBadge state={r.state} /> }]} /></div>
      {cur && <Modal title={`${label(cur.document_type)} — ${cur.document_label}`} onClose={() => setCur(null)}
        footer={cur.state === 'pending' && <><button className="danger" onClick={() => decide(false)}>{t('Reject', 'رفض')}</button><button className="primary" onClick={() => decide(true)}>{t('Approve', 'اعتماد')}</button></>}>
        <dl className="kv"><dt>{t('Amount', 'المبلغ')}</dt><dd>{money(cur.amount)}</dd><dt>{t('Rule', 'القاعدة')}</dt><dd>{cur.rule_name}</dd><dt>{t('Requested by', 'طلب بواسطة')}</dt><dd>{cur.requested_by_name}</dd><dt>{t('Chain', 'التسلسل')}</dt><dd>{cur.levels.map((l: number) => `L${l}`).join(' → ')}</dd></dl>
        {cur.decisions.map((d: any, i: number) => <div key={i} className={`alert ${d.approved ? 'ok' : 'bad'}`}>{t(`Step ${d.step + 1}: ${d.approved ? 'Approved' : 'Rejected'} by ${d.user_name} ${d.comment ? `— "${d.comment}"` : ''}`,
                                                                                                                                                                                                                 `الخطوة ${d.step + 1}: ${d.approved ? 'تم الاعتماد' : 'تم الرفض'} بواسطة ${d.user_name} ${d.comment ? `— "${d.comment}"` : ''}`)}</div>)}
        <div className="muted">{t('Open the document from its module to review the details before deciding.', 'افتح المستند من وحدته لمراجعة التفاصيل قبل اتخاذ القرار.')}</div>
      </Modal>}
    </>
  )
}

// ------------------------------------------------------------------ periods
export function Periods() {
  const { can } = useAuth()
  const { t } = useLang()
  const { data, error, reload } = useFetch<any[]>('/fiscal-years/')
  // Item #8 continued: approving a reopen request only flips its own state -- it never reopens
  // the period. Without this list there was no way to find and apply an approved reopen request
  // at all (the same pre-existing gap SettingsChangeRequests below fixes for settings changes);
  // only became load-bearing once CLOSED-period reopening started going through this same flow
  // (FC's 2026-12-16 transaction-test report, item #1).
  const { data: reopens, reload: reloadReopens } = useFetch<any[]>('/fiscal-periods/reopen-requests/')
  const { run, busy } = useAction()
  const [closing, setClosing] = useState<number | null>(null)
  const setState = async (p: any, state: string) => {
    if (state === 'locked' && !window.confirm(t(`Lock ${p.name}? This is permanent: nobody can post into it again.`, `قفل ${p.name}؟ هذا إجراء نهائي: لن يتمكن أحد من الترحيل فيه مرة أخرى.`))) return
    if (await run(() => post(`/fiscal-periods/${p.id}/set_state/`, { state }), `${p.name}: ${state}`)) reload()
  }
  const openYear = async () => { const y = window.prompt(t('Start year of the new fiscal year:', 'سنة بدء السنة المالية الجديدة:'), String(new Date().getFullYear() + 1)); if (y && await run(() => post('/fiscal-years/open/', { start_year: Number(y) }), t('Fiscal year created', 'تم إنشاء السنة المالية'))) reload() }
  // Item #8 (FC's Section 17 item 4 review): year-end close now always opens a maker-checker
  // request instead of posting the closing entry immediately -- close_year's response is
  // {pending_approval, request}, never a closing entry, so there's nothing to show here until a
  // second CFO/CEO-level approver clears it via the Approvals page and someone applies it.
  const closeYear = async (fy: any) => {
    if (!window.confirm(t(`Request year-end closing for ${fy.name}? This needs a second CFO/CEO-level approval before it takes effect.`, `طلب إقفال نهاية السنة لـ ${fy.name}؟ يتطلب هذا موافقة ثانية من مدير مالي/رئيس تنفيذي قبل أن يصبح نافذًا.`))) return
    const reason = window.prompt(t('Reason for year-end close (recorded for audit):', 'سبب إقفال نهاية السنة (يُسجَّل للمراجعة):')) ?? ''
    if (await run(() => post(`/fiscal-years/${fy.id}/close_year/`, { reason }), t('Year-end close requested — pending approval', 'تم طلب إقفال نهاية السنة — بانتظار الاعتماد'))) reload()
  }
  // Item #8 continued: a LOCKED or CLOSED period can no longer be reopened directly (extended to
  // CLOSED periods per FC's 2026-12-16 transaction-test report, item #1) -- this opens the same
  // kind of maker-checker request, applied later once a second approver clears it.
  const requestReopen = async (p: any) => {
    const reason = window.prompt(t(`Reason for reopening ${p.name} (recorded for audit):`, `سبب إعادة فتح ${p.name} (يُسجَّل للمراجعة):`)) ?? ''
    if (await run(() => post(`/fiscal-periods/${p.id}/request-reopen/`, { reason }), t('Reopen requested — pending approval', 'تم طلب إعادة الفتح — بانتظار الاعتماد'))) { reload(); reloadReopens() }
  }
  const applyReopen = async (r: any) => {
    if (!window.confirm(t(`Reopen ${r.period_name} now? This takes effect immediately.`, `إعادة فتح ${r.period_name} الآن؟ سيصبح هذا نافذًا فورًا.`))) return
    if (await run(() => post('/fiscal-periods/apply-reopen/', { request: r.id }), t('Period reopened', 'تمت إعادة فتح الفترة'))) { reload(); reloadReopens() }
  }
  // Item #9 (FC's Section 17 item 4 review continued): holding ledger.period.post_closed is no
  // longer enough on its own to post into a CLOSED period -- a second, CFO/CEO-level approval
  // with a recorded reason is required first. This only opens the request; once a second approver
  // clears it via the Approvals page, the next document posted into this period consumes it.
  const requestClosedPosting = async (p: any) => {
    const reason = window.prompt(t(`Reason for posting into ${p.name} while it's closed (recorded for audit):`, `سبب الترحيل في ${p.name} وهي مغلقة (يُسجَّل للمراجعة):`)) ?? ''
    if (await run(() => post(`/fiscal-periods/${p.id}/request-closed-posting/`, { reason }), t('Posting-override requested — pending approval', 'تم طلب تجاوز الترحيل — بانتظار الاعتماد'))) reload()
  }
  return (
    <>
      <PageHead title={t('Fiscal Years & Periods', 'السنوات والفترات المالية')} sub={t('Open → Closed (only privileged users may post) → Locked (nobody may post, permanent).',
                                                                                        'مفتوحة ← مغلقة (فقط المستخدمون المخوّلون يمكنهم الترحيل) ← مقفلة (لا يمكن لأحد الترحيل، نهائيًا).')} actions={can('ledger.period.manage') && <button className="primary" onClick={openYear}>{t('+ Open fiscal year', '+ فتح سنة مالية')}</button>} />
      {error && <div className="alert bad">{error}</div>}
      <div className="stack">{data?.map((fy) => (
        <div className="card" key={fy.id}>
          <div className="card-head"><h2>{t(`Fiscal year ${fy.name}`, `السنة المالية ${fy.name}`)}</h2><span className="muted">{fmtDate(fy.start_date)} – {fmtDate(fy.end_date)}</span>{fy.closed && <span className="badge ok">{t(`Closed · ${fy.closing_entry_number || 'no P&L'}`, `مغلقة · ${fy.closing_entry_number || 'بدون قيد أرباح وخسائر'}`)}</span>}<span style={{ flex: 1 }} />
            {!fy.closed && can('ledger.year.close') && <button onClick={() => closeYear(fy)}>{t('Year-end close', 'إقفال نهاية السنة')}</button>}
            {fy.closing_entry && <button className="sm" onClick={() => setClosing(fy.closing_entry)}>{t('Closing entry', 'قيد الإقفال')}</button>}</div>
          <DataTable rows={fy.periods} cols={[{ key: 'name', title: t('Period', 'الفترة') }, { key: 'start_date', title: t('From', 'من'), render: (p) => fmtDate(p.start_date) }, { key: 'end_date', title: t('To', 'إلى'), render: (p) => fmtDate(p.end_date) },
            { key: 'state', title: t('State', 'الحالة'), render: (p) => <StateBadge state={p.state} /> },
            { key: 'a', title: '', render: (p) => <div className="row" style={{ justifyContent: 'flex-end' }}>
              {p.state === 'open' && can('ledger.period.close') && <button className="sm" onClick={() => setState(p, 'closed')}>{t('Close', 'إقفال')}</button>}
              {p.state === 'closed' && can('ledger.period.close') && <button className="sm" onClick={() => requestReopen(p)}>{t('Request reopen', 'طلب إعادة فتح')}</button>}
              {p.state === 'closed' && can('ledger.period.post_closed') && <button className="sm" onClick={() => requestClosedPosting(p)}>{t('Request posting override', 'طلب تجاوز الترحيل')}</button>}
              {p.state === 'locked' && can('ledger.period.close') && <button className="sm" onClick={() => requestReopen(p)}>{t('Request reopen', 'طلب إعادة فتح')}</button>}
              {p.state !== 'locked' && can('ledger.period.lock') && <button className="sm danger" onClick={() => setState(p, 'locked')}>{t('Lock', 'قفل')}</button>}</div> }]} />
        </div>))}</div>
      {!!reopens?.length && <div className="stack">
        <h3>{t('Reopen requests', 'طلبات إعادة الفتح')}</h3>
        <DataTable rows={reopens} cols={[
          { key: 'created_at', title: t('Requested', 'تاريخ الطلب'), render: (r) => fmtDate(r.created_at) },
          { key: 'period_name', title: t('Period', 'الفترة') }, { key: 'from_state', title: t('From', 'من') },
          { key: 'reason', title: t('Reason', 'السبب') },
          { key: 'state', title: t('Status', 'الحالة'), render: (r) => <StateBadge state={r.state} /> },
          { key: 'a', title: '', render: (r) => (r.state === 'approved' && can('ledger.period.close'))
            ? <button type="button" className="sm primary" disabled={busy} onClick={() => applyReopen(r)}>{t('Apply', 'تطبيق')}</button> : null },
        ]} />
      </div>}
      {closing && <EntryById id={closing} onClose={() => setClosing(null)} />}
    </>
  )
}

// ------------------------------------------------------------------ settings
export function Settings() {
  const { t } = useLang()
  const [tab, setTab] = useState('company')
  return (
    <>
      <PageHead title={t('Accounting Setup', 'إعدادات الحسابات')} />
      <Tabs tabs={[['company', t('Company', 'الشركة')], ['defaults', t('Default accounts', 'الحسابات الافتراضية')], ['journals', t('Journals', 'دفاتر اليومية')], ['taxes', t('Taxes', 'الضرائب')], ['rates', t('Exchange rates', 'أسعار الصرف')], ['rules', t('Approval rules', 'قواعد الاعتماد')], ['cc', t('Cost centers', 'مراكز التكلفة')], ['proj', t('Projects', 'المشاريع')], ['sector', t('Sectors', 'القطاعات')], ['salesreps', t('Sales representatives', 'مندوبو المبيعات')]]} value={tab} onChange={setTab} />
      {tab === 'company' && <CompanyTab />}{tab === 'defaults' && <DefaultsTab />}{tab === 'journals' && <SimpleCrud path="/journals/" title={t('Journal', 'دفتر')} fields={JOURNAL_FIELDS} />}
      {tab === 'taxes' && <SimpleCrud path="/taxes/" title={t('Tax', 'ضريبة')} fields={TAX_FIELDS} />}{tab === 'rates' && <SimpleCrud path="/exchange-rates/" title={t('Exchange rate', 'سعر صرف')} fields={RATE_FIELDS} />}
      {tab === 'rules' && <SimpleCrud path="/approval-rules/" title={t('Approval rule', 'قاعدة اعتماد')} fields={RULE_FIELDS} />}{tab === 'cc' && <SimpleCrud path="/cost-centers/" title={t('Cost center', 'مركز تكلفة')} fields={[{ k: 'code', l: 'Code', ar: 'الرمز' }, { k: 'name', l: 'Name', ar: 'الاسم' }, { k: 'active', l: 'Active', ar: 'نشط', ty: 'bool' }]} />}
      {tab === 'proj' && <SimpleCrud path="/projects/" title={t('Project', 'مشروع')} fields={[{ k: 'code', l: 'Code', ar: 'الرمز' }, { k: 'name', l: 'Name', ar: 'الاسم' }, { k: 'active', l: 'Active', ar: 'نشط', ty: 'bool' }]} />}
      {tab === 'sector' && <SimpleCrud path="/sectors/" title={t('Sector', 'قطاع')} fields={[{ k: 'code', l: 'Code', ar: 'الرمز' }, { k: 'name', l: 'Name', ar: 'الاسم' }, { k: 'active', l: 'Active', ar: 'نشط', ty: 'bool' }]} />}
      {tab === 'salesreps' && <SimpleCrud path="/sales-reps/" title={t('Sales representative', 'مندوب مبيعات')} fields={[{ k: 'code', l: 'Code', ar: 'الرمز' }, { k: 'name', l: 'Name', ar: 'الاسم' }, { k: 'active', l: 'Active', ar: 'نشط', ty: 'bool' }]} />}
    </>
  )
}

const COMPANY_FIELDS: [string, string, string][] = [
  ['name', 'Trading name', 'الاسم التجاري'], ['name_ar', 'الاسم التجاري بالعربية', 'الاسم التجاري بالعربية'], ['legal_name', 'Legal name', 'الاسم القانوني'],
  ['tax_number', 'Tax registration no. (9 digits)', 'الرقم الضريبي (9 أرقام)'], ['registration_number', 'Commercial registration', 'السجل التجاري'],
  ['tax_office', 'Tax office (المأمورية)', 'مأمورية الضرائب'], ['country', 'Country', 'الدولة'],
]
function SettingsChangeRequests() {
  const { t } = useLang()
  const { data, reload } = useFetch<any>('/company/settings-change-requests/')
  const { can } = useAuth()
  const { run, busy } = useAction()
  const rows = Array.isArray(data) ? data : []
  if (!rows.length) return null
  const apply = async (r: any) => {
    if (!window.confirm(t('Apply this approved settings change now? This writes the changes onto the company record.',
                           'تطبيق تغيير الإعدادات المعتمد هذا الآن؟ سيكتب هذا التغييرات على سجل الشركة.'))) return
    if (await run(() => post('/company/apply-settings-change/', { request: r.id }), t('Settings change applied', 'تم تطبيق تغيير الإعدادات'))) reload()
  }
  return <div className="stack">
    <h3>{t('Settings change requests', 'طلبات تغيير الإعدادات')}</h3>
    <DataTable rows={rows} cols={[
      { key: 'created_at', title: t('Requested', 'تاريخ الطلب'), render: (r) => fmtDate(r.created_at) },
      { key: 'reason', title: t('Reason', 'السبب') },
      { key: 'state', title: t('Status', 'الحالة'), render: (r) => <StateBadge state={r.state} /> },
      { key: 'a', title: '', render: (r) => (r.state === 'approved' && can('core.company.manage'))
        ? <button type="button" className="sm primary" disabled={busy} onClick={() => apply(r)}>{t('Apply', 'تطبيق')}</button> : null },
    ]} />
  </div>
}

function DeactivationRequests({ companyId }: { companyId: number }) {
  const { t } = useLang()
  const { can } = useAuth()
  const { run, busy } = useAction()
  // No company-scoped list endpoint exists (company-deactivations/ is the global officers'
  // queue, across every company) -- fetch the full queue and filter client-side to this one.
  const { data, reload } = useFetch<any>('/company-deactivations/', { page_size: 500 })
  const rows = (Array.isArray(data) ? data : data?.results || []).filter((r: any) => r.company === companyId)
  const requestDeactivation = async () => {
    const reason = window.prompt(t(
      'Reason for deactivating this company (recorded for audit; this has no undo once all three sign-offs clear):',
      'سبب إلغاء تفعيل هذه الشركة (يُسجَّل للمراجعة؛ لا يمكن التراجع عنه بعد اكتمال الموافقات الثلاث):'))
    if (!reason) return
    if (await run(() => post('/company-deactivations/', { company: companyId, reason }),
                  t('Deactivation requested — awaiting three sign-offs', 'تم طلب إلغاء التفعيل — بانتظار ثلاث موافقات'))) reload()
  }
  if (!can('core.company.manage') && !rows.length) return null
  return <div className="stack">
    <h3>{t('Deactivation requests', 'طلبات إلغاء التفعيل')}</h3>
    {!!rows.length && <DataTable rows={rows} cols={[
      { key: 'created_at', title: t('Requested', 'تاريخ الطلب'), render: (r: any) => fmtDate(r.created_at) },
      { key: 'reason', title: t('Reason', 'السبب') },
      { key: 'state', title: t('Status', 'الحالة'), render: (r: any) => <StateBadge state={r.state} /> },
      { key: 'signoffs', title: t('Sign-offs', 'الموافقات'), render: (r: any) => `${(r.decisions || []).filter((d: any) => d.approved).length}/3` },
    ]} />}
    {can('core.company.manage') && !rows.some((r: any) => r.state === 'pending') && (
      <div><button type="button" className="danger" disabled={busy} onClick={requestDeactivation}>
        {t('Request company deactivation', 'طلب إلغاء تفعيل الشركة')}</button></div>
    )}
  </div>
}

const B2C_ERECEIPT_OPTIONS: [string, string, string][] = [
  ['unknown', 'Not yet checked', 'لم يُفحص بعد'],
  ['not_applicable', 'Tax registration number is not on an ETA e-receipt taxpayer list', 'الرقم الضريبي غير مدرج ضمن قائمة مكلّفي الإيصال الإلكتروني'],
  ['applicable', 'On an ETA e-receipt taxpayer list — see note for how B2C receipts are issued', 'مدرج ضمن قائمة مكلّفي الإيصال الإلكتروني — راجع الملاحظة لمعرفة كيفية إصدار إيصالات B2C'],
]
function B2CEreceiptPanel({ data, reload }: { data: any; reload: () => void }) {
  const { t } = useLang()
  const { can } = useAuth()
  const { run, busy } = useAction()
  const [status, setStatus] = useState(data.b2c_ereceipt_status)
  const [note, setNote] = useState(data.b2c_ereceipt_note || '')
  const ro = !can('core.company.manage')
  const save = async () => {
    if (await run(() => post('/company/b2c-ereceipt/', { status, note }),
                  t('B2C e-receipt status saved', 'تم حفظ حالة الإيصال الإلكتروني'))) reload()
  }
  return <div className="stack">
    <h3>{t('B2C e-receipts', 'إيصالات B2C الإلكترونية')}</h3>
    <div className="muted">{t('A separate ETA mandate from e-invoicing, for named taxpayers only (see ACCOUNTING_DESIGN.md §13.7). Required before this company can be approved.',
                               'منظومة منفصلة عن الفوترة الإلكترونية لدى مصلحة الضرائب، لمكلّفين محدَّدين فقط. مطلوبة قبل اعتماد هذه الشركة.')}</div>
    <div className="grid form">
      <Field label={t('Status', 'الحالة')}><select value={status} onChange={(e) => setStatus(e.target.value)} disabled={ro}>
        {B2C_ERECEIPT_OPTIONS.map(([k, en, ar]) => <option key={k} value={k}>{t(en, ar)}</option>)}
      </select></Field>
      {data.b2c_ereceipt_checked_by_name && <Field label={t('Last checked', 'آخر فحص')}>
        <input disabled value={`${data.b2c_ereceipt_checked_by_name} · ${fmtDate(data.b2c_ereceipt_checked_at)}`} /></Field>}
    </div>
    {status === 'applicable' && <Field label={t('Note (required)', 'ملاحظة (مطلوبة)')}><textarea rows={2} value={note} onChange={(e) => setNote(e.target.value)} disabled={ro} /></Field>}
    {!ro && <div><button className="primary" disabled={busy} onClick={save}>{t('Save', 'حفظ')}</button></div>}
  </div>
}

function CompanyTab() {
  const { t } = useLang()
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
    const reason = window.prompt(t('Reason for this settings change (recorded for audit):', 'سبب تغيير الإعدادات هذا (يُسجَّل للمراجعة):')) ?? ''
    if (await run(() => patch('/company/current/', { ...data, reason }), t('Settings change requested — pending approval', 'تم طلب تغيير الإعدادات — بانتظار الاعتماد'))) reload()
  }
  return <div className="card card-body stack">
    <div className="grid form">
      {COMPANY_FIELDS.map(([k, en, ar]) => <Field key={k} label={t(en, ar)}><input value={data[k] || ''} onChange={(e) => set(k, e.target.value)} disabled={ro} /></Field>)}
      <Field label={t('Base currency', 'العملة الأساسية')} hint={t('Fixed at company creation', 'ثابتة عند إنشاء الشركة')}><input value={data.base_currency} disabled /></Field>
      <Field label={t('Books locked up to', 'الدفاتر مقفلة حتى')} hint={t('No posting on or before this date', 'لا يمكن الترحيل في هذا التاريخ أو قبله')}><input type="date" value={data.lock_date || ''} onChange={(e) => set('lock_date', e.target.value || null)} disabled={ro} /></Field>
      <Field label={t('Bill price tolerance %', 'نسبة تحمل سعر الفاتورة %')} hint={t('3-way match: allowed excess over PO price', 'المطابقة الثلاثية: الزيادة المسموحة عن سعر أمر الشراء')}><input className="num" value={data.bill_price_tolerance_pct} onChange={(e) => set('bill_price_tolerance_pct', e.target.value)} disabled={ro} /></Field>
      {/* FC's 2026-12-23 round-5 addendum, item #9: a blanket switch for every expense-class
          account, instead of flipping Account.requires_cost_center on each one individually. */}
      <Field label={t('Expense lines', 'بنود المصروفات')}><label className="check"><input type="checkbox" checked={!!data.require_cost_center_on_expenses} onChange={(e) => set('require_cost_center_on_expenses', e.target.checked)} disabled={ro} />{t('Require a cost center on every expense account', 'يتطلب مركز تكلفة على كل حساب مصروفات')}</label></Field>
    </div>
    <Field label={t('Address', 'العنوان')}><textarea rows={2} value={data.address} onChange={(e) => set('address', e.target.value)} disabled={ro} /></Field>
    <h3>{t('Group / consolidation', 'المجموعة / التجميع')}</h3>
    <div className="muted">{t('Set a parent company to make this a subsidiary in a group, for consolidated reporting (Group Reports). "Full" rolls this company fully into its parent\'s consolidated statements; "Equity method" and "Not consolidated" exclude it.',
                               'حدّد شركة أم لجعل هذه الشركة تابعة في مجموعة، لأغراض التقارير الموحَّدة (تقارير المجموعة). "تجميع كامل" يُدمج هذه الشركة بالكامل في القوائم الموحَّدة للشركة الأم؛ "طريقة حقوق الملكية" و"غير مجمّعة" يستثنيانها.')}</div>
    <div className="grid form">
      <Field label={t('Parent company', 'الشركة الأم')}><CompanySelect value={data.parent} onChange={(v) => set('parent', v)} disabled={ro} allowEmpty /></Field>
      <Field label={t('Ownership %', 'نسبة الملكية %')} hint={t('Required when a parent company is set', 'مطلوبة عند تحديد شركة أم')}><input className="num" value={data.ownership_pct ?? ''} onChange={(e) => set('ownership_pct', e.target.value || null)} disabled={ro} /></Field>
      <Field label={t('Consolidation method', 'طريقة التجميع')}><select value={data.consolidation_method} onChange={(e) => set('consolidation_method', e.target.value)} disabled={ro}>
        <option value="full">{t('Full consolidation', 'تجميع كامل')}</option>
        <option value="equity">{t('Equity method', 'طريقة حقوق الملكية')}</option>
        <option value="none">{t('Not consolidated', 'غير مجمّعة')}</option>
      </select></Field>
    </div>
    {!ro && <div><button className="primary" disabled={busy} onClick={save}>{t('Save', 'حفظ')}</button></div>}
    <B2CEreceiptPanel data={data} reload={reload} />
    <SettingsChangeRequests />
    <DeactivationRequests companyId={data.id} />
  </div>
}

const DEFAULTS: [string, string, string, (a: any) => boolean][] = [
  ['receivable_account', 'Accounts receivable', 'حسابات المدينين', (a) => a.account_type === 'receivable'], ['payable_account', 'Accounts payable', 'حسابات الدائنين', (a) => a.account_type === 'payable'],
  ['grni_account', 'Goods received not invoiced', 'بضاعة مستلمة لم ترد فواتيرها', (a) => a.account_type === 'grni'], ['price_variance_account', 'Purchase price variance', 'فرق سعر الشراء', (a) => a.account_class === 'expense'],
  ['inventory_adjustment_account', 'Inventory adjustments', 'تسويات المخزون', (a) => a.account_class === 'expense'], ['fx_gain_account', 'Realised FX gain', 'أرباح صرف عملة محققة', (a) => a.account_class === 'income'],
  ['fx_loss_account', 'Realised FX loss', 'خسائر صرف عملة محققة', (a) => a.account_class === 'expense'], ['retained_earnings_account', 'Retained earnings', 'الأرباح المحتجزة', (a) => a.account_type === 'retained_earnings'],
  ['bad_debt_expense_account', 'Bad debt expense (invoice write-offs)', 'مصروف الديون المعدومة (كتابة الفواتير كخسارة)', (a) => a.account_class === 'expense'],
  ['salaries_expense_account', 'Salaries and wages expense', 'مصروف الأجور والمرتبات', (a) => a.account_class === 'expense'],
  ['social_insurance_expense_account', 'Social insurance expense (employer share)', 'مصروف التأمينات الاجتماعية (حصة صاحب العمل)', (a) => a.account_class === 'expense'],
  ['social_insurance_payable_account', 'Social insurance payable', 'التأمينات الاجتماعية المستحقة', (a) => a.account_class === 'liability'],
  ['payroll_tax_payable_account', 'Payroll income tax payable', 'ضريبة كسب العمل المستحقة', (a) => a.account_class === 'liability'],
  ['accrued_salaries_account', 'Accrued salaries / net pay', 'الأجور والمرتبات المستحقة / صافي الراتب', (a) => a.account_class === 'liability'],
]
const JOURNAL_DEFAULTS: [string, string, string][] = [['sales_journal', 'Sales journal', 'دفتر المبيعات'], ['purchase_journal', 'Purchase journal', 'دفتر المشتريات'], ['inventory_journal', 'Inventory journal', 'دفتر المخزون'],
  ['opening_journal', 'Opening balances journal', 'دفتر الأرصدة الافتتاحية'], ['depreciation_journal', 'Depreciation journal', 'دفتر الإهلاك'], ['general_journal', 'General journal', 'دفتر اليومية العامة'], ['closing_journal', 'Closing journal', 'دفتر الإقفال']]
// Expected Credit Loss provisioning rates (%) applied to each AR aging bucket -- see
// apps.billing.services.ecl_aged_receivables / apps.ledger.models.AccountingSettings. FC to
// confirm actual rates; they default to 0% (no provision) until set here.
const ECL_RATES: [string, string, string][] = [['ecl_rate_current', 'Current', 'جارٍ'], ['ecl_rate_1_30', '1–30 days', '1–30 يومًا'], ['ecl_rate_31_60', '31–60 days', '31–60 يومًا'], ['ecl_rate_61_90', '61–90 days', '61–90 يومًا'], ['ecl_rate_over_90', 'Over 90 days', 'أكثر من 90 يومًا']]
function DefaultsTab() {
  const { t } = useLang()
  const { data, setData } = useFetch<any>('/accounting-settings/')
  const { run, busy } = useAction()
  if (!data) return null
  return <div className="card card-body stack">
    <div className="grid form">{DEFAULTS.map(([k, en, ar, f]) => <Field key={k} label={t(en, ar)}><AccountSelect value={data[k]} onChange={(v) => setData({ ...data, [k]: v })} filter={f} /></Field>)}
      {JOURNAL_DEFAULTS.map(([k, en, ar]) => <Field key={k} label={t(en, ar)}><JournalSelect value={data[k]} onChange={(v) => setData({ ...data, [k]: v })} /></Field>)}</div>
    <h3>{t('Expected Credit Loss (bad-debt) provision rates', 'معدلات مخصص خسائر الائتمان المتوقعة (الديون المعدومة)')}</h3>
    <div className="muted">{t('Applied to each AR aging bucket on the "ECL aged receivables" report. Leave at 0% if you don\'t provision for bad debts.',
                               'تُطبَّق على كل فئة عمرية للمدينين في تقرير "أعمار الذمم - خسائر الائتمان المتوقعة". اتركها عند 0% إذا كنت لا تُكوّن مخصصًا للديون المعدومة.')}</div>
    <div className="grid form">{ECL_RATES.map(([k, en, ar]) => <Field key={k} label={`${t(en, ar)} %`}><input className="num" value={data[k] ?? ''} onChange={(e) => setData({ ...data, [k]: e.target.value })} /></Field>)}</div>
    <h3>{t('Payroll import (employer social insurance)', 'استيراد الرواتب (التأمينات الاجتماعية — حصة صاحب العمل)')}</h3>
    <div className="muted">{t('The employer\'s own statutory social-insurance contribution rate, applied to gross pay by the Payroll import (Imports & Go-Live → Payroll). A company-specific, legally set figure — leave at 0% until Finance confirms it; nothing is guessed here.',
                               'نسبة مساهمة صاحب العمل القانونية في التأمينات الاجتماعية، تُطبَّق على الراتب الإجمالي عبر استيراد الرواتب (ترحيل الأرصدة ← الرواتب). رقم خاص بالشركة ومحدد قانونًا — اتركه عند 0% حتى يؤكده قسم المالية؛ لا يُخمَّن هنا.')}</div>
    <div className="grid form"><Field label={t('Employer social insurance %', 'نسبة التأمينات الاجتماعية — صاحب العمل %')}><input className="num" value={data.employer_social_insurance_pct ?? ''} onChange={(e) => setData({ ...data, employer_social_insurance_pct: e.target.value })} /></Field></div>
    <h3>{t('Bank overdraft control', 'ضبط السحب على المكشوف البنكي')}</h3>
    <div className="muted">{t('When a payment or cheque clearing would run a bank/cash account further below zero than its own overdraft facility (set per account in the Chart of Accounts). "Allow" (default) keeps today\'s behaviour with no check at all.',
                               'عندما تؤدي دفعة أو تسوية شيك إلى تجاوز حساب بنك/نقدية سقف تسهيل السحب على المكشوف الخاص به (المحدد لكل حساب في دليل الحسابات). "سماح" (الافتراضي) يحافظ على السلوك الحالي بدون أي فحص.')}</div>
    <div className="grid form">
      <Field label={t('Policy', 'السياسة')}><select value={data.overdraft_policy} onChange={(e) => setData({ ...data, overdraft_policy: e.target.value })}>
        <option value="allow">{t('Allow (no check)', 'سماح (بدون فحص)')}</option><option value="warn">{t('Warn (post, but record it for review)', 'تحذير (يُرحَّل، ولكن يُسجَّل للمراجعة)')}</option><option value="block">{t('Block (unless a Financial Controller or above posts it)', 'منع (إلا إذا رحّله مراقب مالي أو أعلى)')}</option>
      </select></Field>
    </div>
    <h3>{t('Imprest / petty-cash controls', 'ضوابط السلفة المستديمة / النثرية')}</h3>
    <div className="muted">{t('Each custodian\'s own float ceiling and account are set on their journal (Settings → Journals). The company-wide ceiling and per-custodian account uniqueness below are always enforced; the single-payment cap and top-up ceiling at posting time follow the policy below ("Allow", the default, keeps today\'s behaviour with no check at all).',
                               'يتم تحديد سقف ومبلغ سلفة كل أمين صندوق وحسابه على دفتره الخاص (الإعدادات ← دفاتر اليومية). يتم دائمًا تطبيق السقف على مستوى الشركة وتفرّد الحساب لكل أمين صندوق أدناه؛ تتبع السقف الفردي للدفعة وسقف إعادة التعبئة عند الترحيل السياسة أدناه ("سماح"، الافتراضي، يحافظ على السلوك الحالي بدون أي فحص).')}</div>
    <div className="grid form">
      <Field label={t('Company-wide ceiling (total of every custodian\'s float)', 'السقف على مستوى الشركة (إجمالي سلف جميع أمناء الصناديق)')}><input className="num" value={data.imprest_company_ceiling ?? ''} onChange={(e) => setData({ ...data, imprest_company_ceiling: e.target.value })} /></Field>
      <Field label={t('Single cash payment cap', 'سقف الدفعة النقدية الواحدة')}><input className="num" value={data.imprest_single_payment_cap ?? ''} onChange={(e) => setData({ ...data, imprest_single_payment_cap: e.target.value })} /></Field>
      <Field label={t('Policy', 'السياسة')}><select value={data.imprest_policy} onChange={(e) => setData({ ...data, imprest_policy: e.target.value })}>
        <option value="allow">{t('Allow (no check)', 'سماح (بدون فحص)')}</option><option value="warn">{t('Warn (post, but record it for review)', 'تحذير (يُرحَّل، ولكن يُسجَّل للمراجعة)')}</option><option value="block">{t('Block (unless a Financial Controller or above posts it)', 'منع (إلا إذا رحّله مراقب مالي أو أعلى)')}</option>
      </select></Field>
    </div>
    <div><button className="primary" disabled={busy} onClick={() => run(() => patch('/accounting-settings/', data), t('Saved', 'تم الحفظ'))}>{t('Save', 'حفظ')}</button></div>
  </div>
}

type FieldDef = { k: string; l: string; ar: string; ty?: 'bool' | 'num' | 'date' | 'account' | 'currency' | 'select' | 'levels' | 'user'; opts?: [string, string, string][]; f?: (a: any) => boolean; show?: (r: any) => any }
const JOURNAL_FIELDS: FieldDef[] = [{ k: 'code', l: 'Code', ar: 'الرمز' }, { k: 'name', l: 'Name', ar: 'الاسم' }, { k: 'type', l: 'Type', ar: 'النوع', ty: 'select', opts: [['general', 'General', 'عام'], ['bank', 'Bank', 'بنك'], ['cash', 'Cash', 'نقدية'], ['sale', 'Sales', 'مبيعات'], ['purchase', 'Purchases', 'مشتريات'], ['inventory', 'Inventory', 'مخزون']] },
  { k: 'default_account', l: 'Bank / cash account', ar: 'حساب البنك / النقدية', ty: 'account', f: (a) => ['bank', 'cash'].includes(a.account_type) }, { k: 'currency', l: 'Currency (optional)', ar: 'العملة (اختياري)', ty: 'currency' }, { k: 'allow_manual', l: 'Allow manual entries', ar: 'السماح بالقيود اليدوية', ty: 'bool' },
  { k: 'is_imprest', l: 'Imprest / petty-cash fund', ar: 'صندوق السلفة المستديمة / النثرية', ty: 'bool' }, { k: 'imprest_amount', l: 'Float amount / ceiling', ar: 'مبلغ السلفة / السقف', ty: 'num' },
  { k: 'custodian', l: 'Custodian', ar: 'أمين الصندوق', ty: 'user' }, { k: 'active', l: 'Active', ar: 'نشط', ty: 'bool' }]
const TAX_FIELDS: FieldDef[] = [{ k: 'code', l: 'Code', ar: 'الرمز' }, { k: 'name', l: 'Name', ar: 'الاسم' }, { k: 'name_ar', l: 'الاسم بالعربية', ar: 'الاسم بالعربية' }, { k: 'scope', l: 'Scope', ar: 'النطاق', ty: 'select', opts: [['sale', 'Sales', 'مبيعات'], ['purchase', 'Purchases', 'مشتريات']] },
  { k: 'kind', l: 'Kind', ar: 'النوع', ty: 'select', opts: [['vat', 'VAT (added)', 'ضريبة قيمة مضافة (تُضاف)'], ['withholding', 'Withholding (deducted)', 'ضريبة خصم وإضافة (تُخصم)'], ['other', 'Other ETA tax (added) — table/entertainment/stamp', 'ضريبة أخرى - جدول (تُضاف) — ملاهي/دمغة وغيرها']] }, { k: 'rate', l: 'Rate %', ar: 'النسبة %', ty: 'num' },
  { k: 'eta_type', l: 'ETA tax type (T1, T4, T2, T3…)', ar: 'نوع الضريبة لدى مصلحة الضرائب (T1، T4، T2، T3…)' }, { k: 'eta_subtype', l: 'ETA sub-type (V009, W004…)', ar: 'النوع الفرعي لدى مصلحة الضرائب (V009، W004…)' }, { k: 'min_base', l: 'Withholding from amount (EGP)', ar: 'الخصم من مبلغ (جنيه مصري)', ty: 'num' },
  { k: 'price_include', l: 'Prices include tax', ar: 'الأسعار شاملة الضريبة', ty: 'bool' },
  { k: 'account', l: 'Tax account', ar: 'حساب الضريبة', ty: 'account', f: (a) => ['tax_input', 'tax_output', 'wht_payable', 'wht_receivable', 'other_tax_input', 'other_tax_output'].includes(a.account_type) },
  { k: 'active', l: 'Active', ar: 'نشط', ty: 'bool' }]
const RATE_FIELDS: FieldDef[] = [{ k: 'currency', l: 'Currency', ar: 'العملة', ty: 'currency' }, { k: 'date', l: 'Effective date', ar: 'تاريخ السريان', ty: 'date' }, { k: 'rate', l: '1 unit = ? base currency', ar: 'الوحدة الواحدة = ؟ من العملة الأساسية', ty: 'num' }]
const RULE_FIELDS: FieldDef[] = [{ k: 'name', l: 'Name', ar: 'الاسم' }, { k: 'document_type', l: 'Document', ar: 'المستند', ty: 'select', opts: [['purchase_order', 'Purchase order', 'أمر شراء'], ['sales_order', 'Sales order', 'أمر بيع'], ['vendor_bill', 'Vendor bill', 'فاتورة مورد'], ['customer_invoice', 'Customer invoice', 'فاتورة عميل'], ['payment', 'Payment', 'دفعة'], ['journal_entry', 'Manual journal entry', 'قيد يومية يدوي'], ['recurring_entry', 'Recurring entry', 'قيد متكرر'], ['reversal', 'Reversal', 'قيد عكسي']] },
  { k: 'min_amount', l: 'From amount (base)', ar: 'من مبلغ (بالعملة الأساسية)', ty: 'num' }, { k: 'approver_levels', l: 'Approver levels in order', ar: 'مستويات المعتمدين بالترتيب', ty: 'levels', show: (r) => r.approver_levels.map((l: number) => `L${l}`).join(' → ') }, { k: 'active', l: 'Active', ar: 'نشط', ty: 'bool' }]

function SimpleCrud({ path, title, fields }: { path: string; title: string; fields: FieldDef[] }) {
  const { t } = useLang()
  const { data, reload } = useFetch<any>(path, { page_size: 500 })
  const rows = Array.isArray(data) ? data : data?.results
  const [edit, setEdit] = useState<any>(null)
  const { run, busy } = useAction()
  const save = async () => {
    const { id, ...b } = edit
    if (typeof b.approver_levels === 'string') b.approver_levels = b.approver_levels.split(/[ ,>→]+/).filter(Boolean).map(Number)
    if (await run(() => (id ? patch(`${path}${id}/`, b) : post(path, b)), t('Saved', 'تم الحفظ'))) { setEdit(null); invalidateOptions(); reload() }
  }
  const render = (f: FieldDef, r: any) => f.show ? f.show(r) : f.ty === 'bool' ? (r[f.k] ? '✓' : '') : f.ty === 'num' ? num(r[f.k]).toLocaleString() : f.ty === 'select' ? t(f.opts?.find(([k]) => k === r[f.k])?.[1] || '', f.opts?.find(([k]) => k === r[f.k])?.[2] || '') : f.ty === 'account' ? (r[f.k] ?? '') : r[f.k]
  return <div className="card">
    <div className="toolbar"><span style={{ flex: 1 }} /><button className="primary" onClick={() => setEdit(Object.fromEntries(fields.map((f) => [f.k, f.ty === 'bool' ? true : f.ty === 'levels' ? '4' : null])))}>{t(`+ New ${title.toLowerCase()}`, `+ ${title} جديد`)}</button></div>
    <DataTable rows={rows} onRow={(r) => setEdit({ ...r, approver_levels: r.approver_levels?.join(', ') })} cols={fields.filter((f) => f.ty !== 'account' && f.ty !== 'user').map((f) => ({ key: f.k, title: t(f.l, f.ar), render: (r: any) => render(f, r) }))} />
    {edit && <Modal title={edit.id ? t(`Edit ${title.toLowerCase()}`, `تعديل ${title}`) : t(`New ${title.toLowerCase()}`, `${title} جديد`)} onClose={() => setEdit(null)} footer={<><button onClick={() => setEdit(null)}>{t('Cancel', 'إلغاء')}</button><button className="primary" disabled={busy} onClick={save}>{t('Save', 'حفظ')}</button></>}>
      {fields.map((f) => {
        const v = edit[f.k]; const set = (x: any) => setEdit({ ...edit, [f.k]: x })
        if (f.ty === 'bool') return <label key={f.k} className="check"><input type="checkbox" checked={!!v} onChange={(e) => set(e.target.checked)} />{t(f.l, f.ar)}</label>
        return <Field key={f.k} label={t(f.l, f.ar)} hint={f.ty === 'levels' ? t('e.g. "4" or "4, 5" (Controller then CFO)', 'مثال: "4" أو "4, 5" (مراقب ثم مدير مالي)') : undefined}>
          {f.ty === 'select' ? <select value={v ?? ''} onChange={(e) => set(e.target.value)}><option value="">{t('Select…', 'اختر…')}</option>{f.opts!.map(([k, en, ar]) => <option key={k} value={k}>{t(en, ar)}</option>)}</select>
            : f.ty === 'account' ? <AccountSelect allowEmpty value={v} onChange={set} filter={f.f} />
              : f.ty === 'user' ? <UserSelect allowEmpty value={v} onChange={set} />
              : f.ty === 'currency' ? <CurrencySelect allowEmpty value={v} onChange={set} />
                : <input type={f.ty === 'date' ? 'date' : 'text'} className={f.ty === 'num' ? 'num' : ''} value={v ?? ''} onChange={(e) => set(e.target.value)} />}
        </Field>
      })}
    </Modal>}
  </div>
}

// ------------------------------------------------------------------ users & roles
export function Users() {
  const { can, canGlobal, me } = useAuth()
  const { t } = useLang()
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
    if (await run(() => (id ? patch(`/users/${id}/`, b) : post('/users/', b)), t('User saved', 'تم حفظ المستخدم'))) { setU(null); users.reload() }
  }
  const saveRole = async () => { const { id, ...b } = r; if (await run(() => (id ? patch(`/roles/${id}/`, b) : post('/roles/', b)), t('Role saved', 'تم حفظ الدور'))) { setR(null); roles.reload() } }
  const act = async (id: number, a: string, msg: string) => { if (window.confirm(`${msg}?`) && await run(() => post(`/users/${id}/${a}/`), t('Done', 'تم'))) users.reload() }
  const modules = Array.from(new Set((perms.data || []).map((p) => p.module)))
  return (
    <>
      <PageHead title={t('Users & Roles', 'المستخدمون والأدوار')} sub={t('Roles carry a managerial level (0–5), an approval limit and fine-grained permissions. You can only grant rights you hold yourself.',
                                                                         'تحمل الأدوار مستوى إداريًا (0–5)، وحد اعتماد، وصلاحيات دقيقة. لا يمكنك منح صلاحيات لا تملكها أنت نفسك.')}
        actions={can('iam.user.manage') && (tab === 'users' ? <button className="primary" onClick={() => setU({ username: '', email: '', first_name: '', last_name: '', role_ids: [], global_role_ids: [], password: '' })}>{t('+ New user', '+ مستخدم جديد')}</button> : can('iam.role.manage') && <button className="primary" onClick={() => setR({ name: '', level: 1, permissions: [], approval_limit: '0', active: true, is_business_approver: false })}>{t('+ New role', '+ دور جديد')}</button>)} />
      <Tabs tabs={[['users', t('Users', 'المستخدمون')], ['roles', t('Roles & permissions', 'الأدوار والصلاحيات')]]} value={tab} onChange={setTab} />
      {tab === 'users' ? <div className="card"><DataTable rows={users.data?.results} onRow={(x) => can('iam.user.manage') && setU({ ...x, role_ids: x.roles.map((y: any) => y.id), global_role_ids: x.global_roles.map((y: any) => y.id), password: '' })} cols={[
        { key: 'username', title: t('Username', 'اسم المستخدم') }, { key: 'name', title: t('Name', 'الاسم'), render: (x) => `${x.first_name} ${x.last_name}` }, { key: 'email', title: t('Email', 'البريد الإلكتروني') },
        { key: 'roles', title: t('Roles', 'الأدوار'), render: (x) => <>{x.roles.map((y: any) => <span key={y.id} className="badge" style={{ marginInlineEnd: 4 }}>{y.name}</span>)}{x.global_roles.map((y: any) => <span key={`g${y.id}`} className="badge warn" style={{ marginInlineEnd: 4 }} title={t('Global (cross-company) role', 'دور عام (عبر الشركات)')}>{y.name}</span>)}</> },
        { key: 'mfa', title: t('MFA', 'المصادقة الثنائية'), render: (x) => x.mfa_enabled ? <span className="badge ok">{t('On', 'مفعّلة')}</span> : <span className="badge">{t('Off', 'غير مفعّلة')}</span> },
        { key: 'st', title: t('Status', 'الحالة'), render: (x) => <>{!x.membership_active && <span className="badge bad">{t('Removed from company', 'محذوف من الشركة')}</span>} {!x.is_active && <span className="badge bad">{t('Disabled', 'معطل')}</span>} {x.locked && <span className="badge bad">{t('Locked', 'مقفل')}</span>}</> },
        { key: 'last_login', title: t('Last login', 'آخر تسجيل دخول'), render: (x) => x.last_login ? new Date(x.last_login).toLocaleString() : '—' },
        { key: 'a', title: '', render: (x) => can('iam.user.manage') && x.id !== me?.id && <div className="row" onClick={(e) => e.stopPropagation()}>{x.locked && <button className="sm" onClick={() => act(x.id, 'unlock', t('Unlock this account', 'إلغاء قفل هذا الحساب'))}>{t('Unlock', 'إلغاء القفل')}</button>}{x.mfa_enabled && <button className="sm" onClick={() => act(x.id, 'reset_mfa', t('Reset MFA (user must re-enrol)', 'إعادة ضبط المصادقة الثنائية (يجب على المستخدم إعادة التسجيل)'))}>{t('Reset MFA', 'إعادة ضبط المصادقة الثنائية')}</button>}{x.membership_active ? <button className="sm danger" onClick={() => act(x.id, 'deactivate', t(`Remove ${x.username} from this company? They keep their account and access to any other company they're staffed on`, `إزالة ${x.username} من هذه الشركة؟ يحتفظ بحسابه وبإمكانية الوصول إلى أي شركة أخرى يعمل بها`))}>{t('Remove', 'إزالة')}</button> : <button className="sm" onClick={() => act(x.id, 'reactivate', t(`Restore ${x.username} to this company, with the roles they had before`, `استعادة ${x.username} إلى هذه الشركة، بالأدوار التي كانت له من قبل`))}>{t('Restore', 'استعادة')}</button>}</div> }]} /></div>
        : <div className="card"><DataTable rows={roles.data} onRow={(x) => can('iam.role.manage') && setR({ ...x })} cols={[{ key: 'name', title: t('Role', 'الدور'), render: (x) => <>{x.name} {x.is_business_approver && <span className="badge warn" title={t('Approval-only, outside the accounting ladder', 'اعتماد فقط، خارج السلم المحاسبي')}>{t('Business approver', 'معتمد تجاري')}</span>}</> }, { key: 'level', title: t('Level', 'المستوى'), render: (x) => `L${x.level}` },
          { key: 'approval_limit', title: t('Approval limit', 'حد الاعتماد'), num: true, render: (x) => x.approval_limit === null ? t('Unlimited', 'غير محدود') : money(x.approval_limit) }, { key: 'n', title: t('Permissions', 'الصلاحيات'), num: true, render: (x) => x.permissions.length }, { key: 'description', title: t('Description', 'الوصف') }]} /></div>}
      {u && <Modal title={u.id ? u.username : t('New user', 'مستخدم جديد')} onClose={() => setU(null)} footer={<><button onClick={() => setU(null)}>{t('Cancel', 'إلغاء')}</button><button className="primary" disabled={busy} onClick={saveUser}>{t('Save', 'حفظ')}</button></>}>
        <div className="grid form">{[['username', t('Username', 'اسم المستخدم')], ['email', t('Email', 'البريد الإلكتروني')], ['first_name', t('First name', 'الاسم الأول')], ['last_name', t('Last name', 'اسم العائلة')]].map(([k, l]) => <Field key={k} label={l}><input value={u[k]} onChange={(e) => setU({ ...u, [k]: e.target.value })} disabled={k === 'username' && !!u.id} /></Field>)}</div>
        <Field label={u.id ? t('Reset password (leave empty to keep)', 'إعادة ضبط كلمة المرور (اتركها فارغة للاحتفاظ بها)') : t('Initial password', 'كلمة المرور الأولية')} hint={t('User must change it at first login.', 'يجب على المستخدم تغييرها عند أول تسجيل دخول.')}><input type="password" autoComplete="new-password" value={u.password} onChange={(e) => setU({ ...u, password: e.target.value })} /></Field>
        <Field label={t('Roles in this company', 'الأدوار في هذه الشركة')}>{roles.data?.map((x) => <label key={x.id} className="check"><input type="checkbox" checked={u.role_ids.includes(x.id)} onChange={(e) => setU({ ...u, role_ids: e.target.checked ? [...u.role_ids, x.id] : u.role_ids.filter((i: number) => i !== x.id) })} />{x.name} <span className="muted">L{x.level}</span></label>)}</Field>
        {canGlobal('company.activate') && <Field label={t('Global roles (cross-company authority)', 'أدوار عامة (صلاحية عبر الشركات)')} hint={t('CEO-only. Spans every company -- e.g. final approval to activate a new company, or viewing the team-activity portal across all companies.',
                                                                                                                                                                                                 'للرئيس التنفيذي فقط. تشمل كل الشركات — مثل الاعتماد النهائي لتفعيل شركة جديدة، أو عرض بوابة نشاط الفريق عبر كل الشركات.')}>
          {globalRoles.data?.map((x) => <label key={x.id} className="check"><input type="checkbox" checked={u.global_role_ids.includes(x.id)} onChange={(e) => setU({ ...u, global_role_ids: e.target.checked ? [...u.global_role_ids, x.id] : u.global_role_ids.filter((i: number) => i !== x.id) })} />{x.name} <span className="muted">L{x.level}</span></label>)}
        </Field>}
        {u.id && !u.membership_active && <div className="alert warn">{t('Removed from this company. Use the Restore button on the list to bring them back instead of editing roles here.', 'محذوف من هذه الشركة. استخدم زر "استعادة" في القائمة لإرجاعه بدلاً من تعديل الأدوار هنا.')}</div>}
      </Modal>}
      {r && <Modal wide title={r.id ? r.name : t('New role', 'دور جديد')} onClose={() => setR(null)} footer={<><button onClick={() => setR(null)}>{t('Cancel', 'إلغاء')}</button><button className="primary" disabled={busy} onClick={saveRole}>{t('Save', 'حفظ')}</button></>}>
        <div className="grid form"><Field label={t('Name', 'الاسم')}><input value={r.name} onChange={(e) => setR({ ...r, name: e.target.value })} /></Field>
          <Field label={t('Managerial level', 'المستوى الإداري')} hint={r.is_business_approver ? t('Business-approver tiers (6-10), separate from the 0-5 accounting ladder', 'مستويات المعتمد التجاري (6-10)، منفصلة عن السلم المحاسبي 0-5') : t('Used by approval rules', 'تُستخدم في قواعد الاعتماد')}>
            <select value={r.level} onChange={(e) => setR({ ...r, level: Number(e.target.value) })}>{(r.is_business_approver ? [6, 7, 8, 9, 10] : [0, 1, 2, 3, 4, 5]).map((l) => <option key={l} value={l}>L{l}</option>)}</select></Field>
          <Field label={t('Approval limit', 'حد الاعتماد')} hint={t('Empty = unlimited', 'فارغ = غير محدود')}><input className="num" value={r.approval_limit ?? ''} onChange={(e) => setR({ ...r, approval_limit: e.target.value === '' ? null : e.target.value })} /></Field></div>
        <Field label={t('Description', 'الوصف')}><input value={r.description || ''} onChange={(e) => setR({ ...r, description: e.target.value })} /></Field>
        <label className="check"><input type="checkbox" checked={r.is_business_approver} onChange={(e) => {
          const isBa = e.target.checked
          setR({ ...r, is_business_approver: isBa,
            level: isBa ? (r.level > 5 ? r.level : 6) : (r.level > 5 ? 1 : r.level),
            permissions: isBa ? r.permissions.filter((c: string) => c === 'approvals.request.decide' || c === 'approvals.request.view') : r.permissions })
        }} />{t('Business approver', 'معتمد تجاري')} <span className="muted">{t('— approval-only role outside the accounting ladder (company CEO/partner); set per company', '— دور للاعتماد فقط خارج السلم المحاسبي (رئيس تنفيذي/شريك في الشركة)؛ يُحدَّد لكل شركة')}</span></label>
        {r.is_business_approver
          ? <div className="card card-body"><h3 style={{ marginBottom: 8 }}>{t('Approvals', 'الموافقات')}</h3>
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
  const { t } = useLang()
  const keys = useFetch<any>(can('integrations.apikey.manage') ? '/api-keys/' : null)
  const hooks = useFetch<any>(can('integrations.webhook.manage') ? '/webhooks/' : null)
  const deliveries = useFetch<any>(can('integrations.webhook.manage') ? '/webhook-deliveries/' : null)
  const events = useFetch<string[]>(can('integrations.webhook.manage') ? '/webhooks/events/' : null)
  const perms = useFetch<any[]>('/permissions/')
  const [k, setK] = useState<any>(null)
  const [h, setH] = useState<any>(null)
  const [secret, setSecret] = useState<any>(null)
  const { run, busy } = useAction()
  const saveKey = async () => { const r = await run(() => post('/api-keys/', k)); if (r) { setK(null); setSecret({ title: t('API key created', 'تم إنشاء مفتاح API'), value: r.key, note: r.warning }); keys.reload() } }
  const saveHook = async () => { const r = await run(() => (h.id ? patch(`/webhooks/${h.id}/`, h) : post('/webhooks/', h))); if (r) { setH(null); if (r.secret) setSecret({ title: t('Webhook signing secret', 'سر توقيع الـ Webhook'), value: r.secret, note: r.warning }); hooks.reload() } }
  return (
    <>
      <PageHead title={t('Integrations', 'التكاملات')} sub={<>{t('Connect other apps through the REST API (', 'ربط تطبيقات أخرى عبر REST API (')}<a href="/api/docs/" target="_blank" rel="noreferrer">{t('interactive API docs', 'وثائق API التفاعلية')}</a>{t(') and signed webhooks.', ') وwebhooks موقّعة.')}</>} />
      <div className="stack">
        {can('integrations.apikey.manage') && <div className="card"><div className="card-head"><h2>{t('API keys', 'مفاتيح API')}</h2><span className="muted">{t('A key acts as you, limited to its scopes.', 'يعمل المفتاح نيابة عنك، محدودًا بنطاقاته.')}</span><span style={{ flex: 1 }} /><button className="primary" onClick={() => setK({ name: '', scopes: [], allowed_ips: [], expires_at: null })}>{t('+ New key', '+ مفتاح جديد')}</button></div>
          <DataTable rows={keys.data?.results} cols={[{ key: 'name', title: t('Name', 'الاسم') }, { key: 'prefix', title: t('Prefix', 'البداية'), render: (x) => <span className="mono">{x.prefix}…</span> }, { key: 'owner_name', title: t('Owner', 'المالك') }, { key: 'scopes', title: t('Scopes', 'النطاقات'), render: (x) => x.scopes.length },
            { key: 'last_used_at', title: t('Last used', 'آخر استخدام'), render: (x) => x.last_used_at ? new Date(x.last_used_at).toLocaleString() : t('never', 'أبدًا') }, { key: 'active', title: t('Status', 'الحالة'), render: (x) => x.active ? <span className="badge ok">{t('Active', 'نشط')}</span> : <span className="badge bad">{t('Revoked', 'مُلغى')}</span> },
            { key: 'a', title: '', render: (x) => x.active && <button className="sm danger" onClick={async () => { if (window.confirm(t('Revoke this key?', 'إلغاء هذا المفتاح؟')) && await run(() => patch(`/api-keys/${x.id}/`, { active: false }), t('Revoked', 'تم الإلغاء'))) keys.reload() }}>{t('Revoke', 'إلغاء')}</button> }]} /></div>}
        {can('integrations.webhook.manage') && <div className="card"><div className="card-head"><h2>{t('Webhooks', 'Webhooks')}</h2><span className="muted">{t('HTTPS POST with HMAC-SHA256 signature on business events.', 'طلب HTTPS POST بتوقيع HMAC-SHA256 عند الأحداث التجارية.')}</span><span style={{ flex: 1 }} /><button className="primary" onClick={() => setH({ name: '', url: 'https://', events: [], active: true })}>{t('+ New webhook', '+ Webhook جديد')}</button></div>
          <DataTable rows={hooks.data?.results} onRow={setH} cols={[{ key: 'name', title: t('Name', 'الاسم') }, { key: 'url', title: 'URL', render: (x) => <span className="mono">{x.url}</span> }, { key: 'events', title: t('Events', 'الأحداث'), render: (x) => x.events.join(', ') }, { key: 'active', title: '', render: (x) => x.active ? <span className="badge ok">{t('Active', 'نشط')}</span> : <span className="badge">{t('Paused', 'متوقف')}</span> }]} />
          <div className="card-head" style={{ borderTop: '1px solid var(--border)' }}><h3>{t('Recent deliveries', 'التسليمات الأخيرة')}</h3></div>
          <DataTable rows={deliveries.data?.results?.slice(0, 20)} cols={[{ key: 'created_at', title: t('Time', 'الوقت'), render: (x) => new Date(x.created_at).toLocaleString() }, { key: 'event', title: t('Event', 'الحدث') }, { key: 'status', title: t('Status', 'الحالة'), render: (x) => <StateBadge state={x.status} /> }, { key: 'attempts', title: t('Attempts', 'المحاولات'), num: true }, { key: 'last_status_code', title: 'HTTP' }, { key: 'last_error', title: t('Error', 'الخطأ') }]} /></div>}
      </div>
      {k && <Modal wide title={t('New API key', 'مفتاح API جديد')} onClose={() => setK(null)} footer={<><button onClick={() => setK(null)}>{t('Cancel', 'إلغاء')}</button><button className="primary" disabled={busy || !k.name || !k.scopes.length} onClick={saveKey}>{t('Create key', 'إنشاء مفتاح')}</button></>}>
        <div className="grid form"><Field label={t('Name (which app uses it)', 'الاسم (أي تطبيق يستخدمه)')}><input value={k.name} onChange={(e) => setK({ ...k, name: e.target.value })} /></Field>
          <Field label={t('Expires', 'تنتهي صلاحيته')}><input type="date" value={k.expires_at?.slice(0, 10) || ''} onChange={(e) => setK({ ...k, expires_at: e.target.value ? `${e.target.value}T23:59:59Z` : null })} /></Field>
          <Field label={t('Allowed IPs', 'عناوين IP المسموحة')} hint={t('Comma-separated; empty = any', 'مفصولة بفواصل؛ فارغ = أي عنوان')}><input value={k.allowed_ips.join(', ')} onChange={(e) => setK({ ...k, allowed_ips: e.target.value.split(',').map((s) => s.trim()).filter(Boolean) })} /></Field></div>
        <Field label={t('Scopes (least privilege)', 'النطاقات (أقل صلاحية ممكنة)')}><div className="grid two">{perms.data?.map((p) => <label key={p.code} className="check"><input type="checkbox" checked={k.scopes.includes(p.code)} onChange={(e) => setK({ ...k, scopes: e.target.checked ? [...k.scopes, p.code] : k.scopes.filter((c: string) => c !== p.code) })} />{p.description}</label>)}</div></Field>
      </Modal>}
      {h && <Modal title={h.id ? h.name : t('New webhook', 'Webhook جديد')} onClose={() => setH(null)} footer={<><button onClick={() => setH(null)}>{t('Cancel', 'إلغاء')}</button><button className="primary" disabled={busy} onClick={saveHook}>{t('Save', 'حفظ')}</button></>}>
        <Field label={t('Name', 'الاسم')}><input value={h.name} onChange={(e) => setH({ ...h, name: e.target.value })} /></Field>
        <Field label={t('Endpoint URL (HTTPS)', 'رابط النهاية (HTTPS)')}><input value={h.url} onChange={(e) => setH({ ...h, url: e.target.value })} /></Field>
        <Field label={t('Events', 'الأحداث')}>{events.data?.map((ev) => <label key={ev} className="check"><input type="checkbox" checked={h.events.includes(ev)} onChange={(e) => setH({ ...h, events: e.target.checked ? [...h.events, ev] : h.events.filter((x: string) => x !== ev) })} /><span className="mono">{ev}</span></label>)}</Field>
        <label className="check"><input type="checkbox" checked={h.active} onChange={(e) => setH({ ...h, active: e.target.checked })} />{t('Active', 'نشط')}</label>
      </Modal>}
      {secret && <Modal title={secret.title} onClose={() => setSecret(null)} footer={<button className="primary" onClick={() => setSecret(null)}>{t('I have stored it', 'لقد قمت بحفظه')}</button>}>
        <div className="alert warn">{secret.note}</div><input className="mono" readOnly value={secret.value} onFocus={(e) => e.target.select()} />
      </Modal>}
    </>
  )
}

// ------------------------------------------------------------------ audit
export function Audit() {
  const { t, dir } = useLang()
  const [search, setSearch] = useState('')
  const [page, setPage] = useState(1)
  const { data, error } = useFetch<any>('/audit-log/', { search, page, page_size: 100 })
  const [verify, setVerify] = useState<any>(null)
  const [row, setRow] = useState<any>(null)
  return (
    <>
      <PageHead title={t('Audit Trail', 'سجل المراجعة')} sub={t('Append-only and hash-chained: every record includes the hash of the previous one, so any alteration is detectable.',
                                                                  'إلحاق فقط ومتسلسل التجزئة: يتضمن كل سجل تجزئة السجل السابق له، لذا يمكن اكتشاف أي تغيير.')}
        actions={<button onClick={async () => setVerify(await get('/audit-log/verify/'))}>{t('Verify integrity', 'التحقق من السلامة')}</button>} />
      {error && <div className="alert bad">{error}</div>}
      {verify && <div className={`alert ${verify.intact ? 'ok' : 'bad'}`} style={{ marginBottom: 12 }}>{verify.intact ? t(`✓ Chain intact — ${verify.entries} records verified.`, `✓ السلسلة سليمة — تم التحقق من ${verify.entries} سجلًا.`) : t(`✗ Chain broken at record #${verify.first_broken_id}. Investigate immediately.`, `✗ السلسلة مكسورة عند السجل رقم ${verify.first_broken_id}. حقّق في الأمر فورًا.`)}</div>}
      <div className="card">
        <div className="toolbar"><input placeholder={t('Search user, action, object…', 'ابحث عن مستخدم، إجراء، عنصر…')} value={search} onChange={(e) => { setSearch(e.target.value); setPage(1) }} /><span style={{ flex: 1 }} /><button disabled={!data?.previous} onClick={() => setPage(page - 1)}>{dir === 'rtl' ? '→' : '←'}</button><span>{t(`Page ${page}`, `صفحة ${page}`)}</span><button disabled={!data?.next} onClick={() => setPage(page + 1)}>{dir === 'rtl' ? '←' : '→'}</button></div>
        <DataTable rows={data?.results} onRow={setRow} cols={[{ key: 'at', title: t('Time', 'الوقت'), render: (x) => new Date(x.at).toLocaleString() }, { key: 'actor_label', title: t('User', 'المستخدم') }, { key: 'action', title: t('Action', 'الإجراء'), render: (x) => <span className="badge">{x.action}</span> },
          { key: 'object_type', title: t('Object', 'العنصر'), render: (x) => <span className="mono">{x.object_type}</span> }, { key: 'object_repr', title: t('Record', 'السجل') }, { key: 'ip', title: 'IP' }]} />
      </div>
      {row && <Modal wide title={`${row.action} · ${row.object_repr}`} onClose={() => setRow(null)}>
        <dl className="kv"><dt>{t('When', 'الوقت')}</dt><dd>{new Date(row.at).toLocaleString()}</dd><dt>{t('Who', 'من')}</dt><dd>{row.actor_label}</dd><dt>IP</dt><dd>{row.ip}</dd><dt>{t('Request', 'الطلب')}</dt><dd className="mono">{row.request_id}</dd><dt>{t('Hash', 'التجزئة')}</dt><dd className="mono" style={{ wordBreak: 'break-all' }}>{row.hash}</dd></dl>
        <pre className="mono" style={{ background: 'var(--surface-2)', padding: 12, borderRadius: 8, overflow: 'auto', maxHeight: 400 }}>{JSON.stringify(row.changes, null, 2)}</pre>
      </Modal>}
    </>
  )
}
