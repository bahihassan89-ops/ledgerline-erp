import { useState } from 'react'
import { DataTable, Field, Modal, PageHead, StateBadge, useAction } from '../components/ui'
import { get, post } from '../lib/api'
import { useAuth } from '../lib/auth'
import { fmtDate, label } from '../lib/format'
import { useFetch } from '../lib/hooks'
import { useLang } from '../lib/i18n'

// Maps a required-seat key (apps.core.models.CompanyDeactivationRequest.REQUIRED_ROLES) to the
// GlobalRole name a user must hold (in me.global_role_names) to decide that seat.
const DEACTIVATION_ROLE_NAMES: Record<string, [string, string]> = {
  financial_controller: ['Central Financial Controller', 'مراقب مالي مركزي'],
  accounting_manager: ['Central Accounting Manager', 'مدير حسابات مركزي'],
  ceo: ['CEO', 'الرئيس التنفيذي'],
}

const COMPANY_TYPES: [string, string, string][] = [
  ['manufacturing', 'Manufacturing', 'صناعة'], ['trading', 'Trading', 'تجارة'], ['services', 'Services', 'خدمات'],
  ['agriculture', 'Agriculture', 'زراعة'], ['other', 'Other', 'أخرى'],
]
const STEPS: [string, string, string][] = [['basic', 'Basic info', 'معلومات أساسية'], ['modules', 'Modules', 'الوحدات'], ['team', 'Team & approval limits', 'الفريق وحدود الاعتماد'], ['review', 'Review & submit', 'مراجعة وإرسال']]
const B2C_ERECEIPT_OPTIONS: [string, string, string][] = [
  ['unknown', 'Not yet checked', 'لم يُفحص بعد'],
  ['not_applicable', 'Tax registration number is not on an ETA e-receipt taxpayer list', 'الرقم الضريبي غير مدرج ضمن قائمة مكلّفي الإيصال الإلكتروني'],
  ['applicable', 'On an ETA e-receipt taxpayer list — see note for how B2C receipts are issued', 'مدرج ضمن قائمة مكلّفي الإيصال الإلكتروني — راجع الملاحظة لمعرفة كيفية إصدار إيصالات B2C'],
]

function blankForm() {
  return { name: '', name_ar: '', code: '', company_type: 'trading', country: '', currency: '', vat: '', fy_start_month: 1, year: new Date().getFullYear() }
}
function blankEmp() {
  return { username: '', email: '', first_name: '', last_name: '', password: '', role_ids: [] as number[] }
}

// ------------------------------------------------------------------ provisioning wizard
export function CompanyProvisioning() {
  const { t } = useLang()
  const { data, error, reload } = useFetch<any>('/company-provisioning/', { page_size: 500 })
  const rows = Array.isArray(data) ? data : data?.results
  const registry = useFetch<any[]>('/company-provisioning/module-registry/')
  const [wiz, setWiz] = useState<any>(null) // { company, step, form, modules }
  const [view, setView] = useState<any>(null)
  const { run, busy } = useAction()

  const startNew = () => setWiz({ company: null, step: 'basic', form: blankForm(), modules: null })
  const openRow = (c: any) => {
    if (c.state === 'pending_approval') { setView(c); return }
    setWiz({ company: c, step: 'modules', form: null, modules: null })
    get(`/company-provisioning/${c.id}/modules/`).then((m) => setWiz((w: any) => ({ ...w, modules: m })))
  }

  const createDraft = async () => {
    const body = { ...wiz.form, vat: wiz.form.vat === '' ? null : wiz.form.vat, currency: wiz.form.currency || null }
    const r = await run(() => post('/company-provisioning/', body), t('Draft company created', 'تم إنشاء مسودة الشركة'))
    if (r) { reload(); const m = await get(`/company-provisioning/${r.id}/modules/`); setWiz({ company: r, step: 'modules', form: null, modules: m }) }
  }
  const saveModules = async () => {
    const codes = wiz.modules.filter((m: any) => m.enabled).map((m: any) => m.module_code)
    const r = await run(() => post(`/company-provisioning/${wiz.company.id}/modules/`, { module_codes: codes }), t('Modules saved', 'تم حفظ الوحدات'))
    if (r) {
      const [employees, roles] = await Promise.all([
        get(`/company-provisioning/${wiz.company.id}/employees/`),
        get(`/company-provisioning/${wiz.company.id}/roles/`),
      ])
      setWiz({ ...wiz, modules: r, employees, roles, newEmp: blankEmp(), step: 'team' })
    }
  }
  const addEmployee = async () => {
    const r = await run(() => post(`/company-provisioning/${wiz.company.id}/employees/`, wiz.newEmp), t('Employee added', 'تمت إضافة الموظف'))
    if (r) setWiz({ ...wiz, employees: r, newEmp: blankEmp() })
  }
  const setRoleLimit = (id: number, value: string) =>
    setWiz({ ...wiz, roles: wiz.roles.map((r: any) => r.id === id ? { ...r, approval_limit: value === '' ? null : value } : r) })
  const saveRoleLimit = async (role: any) => {
    const r = await run(() => post(`/company-provisioning/${wiz.company.id}/roles/`, { role_id: role.id, approval_limit: role.approval_limit }), t('Approval limit saved', 'تم حفظ حد الاعتماد'))
    if (r) setWiz({ ...wiz, roles: r })
  }
  const submit = async () => {
    const r = await run(() => post(`/company-provisioning/${wiz.company.id}/submit/`), t('Submitted for CEO approval', 'تم الإرسال لاعتماد الرئيس التنفيذي'))
    if (r) { setWiz(null); reload() }
  }
  const saveB2c = async () => {
    const r = await run(() => post(`/company-provisioning/${wiz.company.id}/b2c-ereceipt/`, wiz.b2c), t('B2C e-receipt status saved', 'تم حفظ حالة الإيصال الإلكتروني'))
    if (r) setWiz({ ...wiz, company: r, b2c: { status: r.b2c_ereceipt_status, note: r.b2c_ereceipt_note || '' } })
  }
  const toggleModule = (code: string) => setWiz({ ...wiz, modules: wiz.modules.map((m: any) => m.module_code === code ? { ...m, enabled: !m.enabled } : m) })

  return (
    <>
      <PageHead title={t('Company Provisioning', 'تهيئة الشركات')} sub={t('Configure a new company draft — chart of accounts, modules and team — then submit it for CEO approval before it goes live.',
                                                                            'جهّز مسودة شركة جديدة — دليل الحسابات، الوحدات، والفريق — ثم أرسلها لاعتماد الرئيس التنفيذي قبل تفعيلها.')}
        actions={<button className="primary" onClick={startNew}>{t('+ New company', '+ شركة جديدة')}</button>} />
      {error && <div className="alert bad">{error}</div>}
      <div className="card"><DataTable rows={rows} onRow={openRow} empty={t('No companies in progress.', 'لا توجد شركات قيد التهيئة.')} cols={[
        { key: 'name', title: t('Name', 'الاسم') }, { key: 'code', title: t('Code', 'الرمز'), render: (r) => <span className="mono">{r.code}</span> },
        { key: 'company_type', title: t('Type', 'النوع'), render: (r) => label(r.company_type) }, { key: 'country', title: t('Country', 'الدولة') },
        { key: 'state', title: t('State', 'الحالة'), render: (r) => <StateBadge state={r.state} /> },
        { key: 'created_at', title: t('Created', 'تاريخ الإنشاء'), render: (r) => fmtDate(r.created_at.slice(0, 10)) },
      ]} /></div>

      {wiz && (
        <Modal wide title={wiz.company ? wiz.company.name : t('New company', 'شركة جديدة')} onClose={() => setWiz(null)}
          footer={<>
            <button onClick={() => setWiz(null)}>{t('Cancel', 'إلغاء')}</button>
            {wiz.step === 'basic' && <button className="primary" disabled={busy || !wiz.form.name || !wiz.form.code} onClick={createDraft}>{t('Create draft', 'إنشاء مسودة')}</button>}
            {wiz.step === 'modules' && wiz.modules && <button className="primary" disabled={busy} onClick={saveModules}>{t('Save & continue', 'حفظ واستمرار')}</button>}
            {wiz.step === 'team' && <button className="primary" disabled={busy} onClick={() => setWiz({ ...wiz, step: 'review', b2c: { status: wiz.company.b2c_ereceipt_status, note: wiz.company.b2c_ereceipt_note || '' } })}>{t('Continue', 'استمرار')}</button>}
            {wiz.step === 'review' && <button className="primary" disabled={busy || wiz.b2c?.status === 'unknown'} onClick={submit}>{t('Submit for CEO approval', 'إرسال لاعتماد الرئيس التنفيذي')}</button>}
          </>}>
          <div className="tabs" style={{ marginBottom: 12 }}>{STEPS.map(([k, en, ar]) => <button key={k} className={wiz.step === k ? 'on' : ''} disabled>{t(en, ar)}</button>)}</div>

          {wiz.step === 'basic' && <div className="grid form">
            <Field label={t('Trading name', 'الاسم التجاري')}><input value={wiz.form.name} onChange={(e) => setWiz({ ...wiz, form: { ...wiz.form, name: e.target.value } })} /></Field>
            <Field label="الاسم التجاري بالعربية"><input value={wiz.form.name_ar} onChange={(e) => setWiz({ ...wiz, form: { ...wiz.form, name_ar: e.target.value } })} /></Field>
            <Field label={t('Code', 'الرمز')} hint={t('Short, unique, used in record numbering', 'قصير وفريد، يُستخدم في ترقيم السجلات')}><input value={wiz.form.code} onChange={(e) => setWiz({ ...wiz, form: { ...wiz.form, code: e.target.value } })} /></Field>
            <Field label={t('Company type', 'نوع الشركة')}><select value={wiz.form.company_type} onChange={(e) => setWiz({ ...wiz, form: { ...wiz.form, company_type: e.target.value } })}>{COMPANY_TYPES.map(([k, en, ar]) => <option key={k} value={k}>{t(en, ar)}</option>)}</select></Field>
            <Field label={t('Country (ISO 2-letter)', 'الدولة (رمز ISO من حرفين)')}><input value={wiz.form.country} onChange={(e) => setWiz({ ...wiz, form: { ...wiz.form, country: e.target.value.toUpperCase() } })} /></Field>
            <Field label={t('Base currency', 'العملة الأساسية')} hint={t('Defaults to EGP for Egypt, else USD', 'الافتراضي جنيه مصري لمصر، وإلا دولار أمريكي')}><input value={wiz.form.currency} onChange={(e) => setWiz({ ...wiz, form: { ...wiz.form, currency: e.target.value.toUpperCase() } })} /></Field>
            <Field label={t('VAT rate %', 'نسبة ضريبة القيمة المضافة %')} hint={t('Defaults to 14% for Egypt, else 15%', 'الافتراضي 14% لمصر، وإلا 15%')}><input className="num" value={wiz.form.vat} onChange={(e) => setWiz({ ...wiz, form: { ...wiz.form, vat: e.target.value } })} /></Field>
            <Field label={t('Fiscal year start month', 'شهر بدء السنة المالية')}><select value={wiz.form.fy_start_month} onChange={(e) => setWiz({ ...wiz, form: { ...wiz.form, fy_start_month: Number(e.target.value) } })}>{Array.from({ length: 12 }, (_, i) => i + 1).map((m) => <option key={m} value={m}>{m}</option>)}</select></Field>
            <Field label={t('First fiscal year', 'أول سنة مالية')}><input className="num" value={wiz.form.year} onChange={(e) => setWiz({ ...wiz, form: { ...wiz.form, year: Number(e.target.value) } })} /></Field>
          </div>}

          {wiz.step === 'modules' && (!wiz.modules ? <div className="empty">{t('Loading…', 'جارٍ التحميل…')}</div> : <div className="grid two">
            {wiz.modules.map((m: any) => <label key={m.module_code} className="check"><input type="checkbox" checked={m.enabled} onChange={() => toggleModule(m.module_code)} />{m.description || label(m.module_code)} <span className="mono muted" style={{ fontSize: 11 }}>{m.module_code}</span></label>)}
            {!registry.data && <div className="muted">{t('Loading module catalog…', 'جارٍ تحميل كتالوج الوحدات…')}</div>}
          </div>)}

          {wiz.step === 'team' && <div className="stack">
            <div>
              <h4>{t('Roles & approval limits', 'الأدوار وحدود الاعتماد')}</h4>
              <table className="data">
                <thead><tr><th>{t('Role', 'الدور')}</th><th>{t('Level', 'المستوى')}</th><th>{t('Approval limit', 'حد الاعتماد')}</th><th></th></tr></thead>
                <tbody>
                  {(wiz.roles || []).map((r: any) => (
                    <tr key={r.id}>
                      <td>{r.name}</td>
                      <td>L{r.level}</td>
                      <td><input className="num" placeholder={t('Unlimited', 'غير محدود')} value={r.approval_limit ?? ''} onChange={(e) => setRoleLimit(r.id, e.target.value)} /></td>
                      <td><button disabled={busy} onClick={() => saveRoleLimit(r)}>{t('Save', 'حفظ')}</button></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div>
              <h4>{t(`Team (${(wiz.employees || []).length})`, `الفريق (${(wiz.employees || []).length})`)}</h4>
              <table className="data">
                <thead><tr><th>{t('Username', 'اسم المستخدم')}</th><th>{t('Name', 'الاسم')}</th><th>{t('Email', 'البريد الإلكتروني')}</th><th>{t('Roles', 'الأدوار')}</th></tr></thead>
                <tbody>
                  {(wiz.employees || []).map((e: any) => (
                    <tr key={e.id}>
                      <td className="mono">{e.username}</td>
                      <td>{[e.first_name, e.last_name].filter(Boolean).join(' ')}</td>
                      <td>{e.email}</td>
                      <td>{(e.roles || []).map((x: any) => x.name).join(', ')}</td>
                    </tr>
                  ))}
                  {(wiz.employees || []).length === 0 && <tr><td colSpan={4} className="muted">{t('No one staffed yet.', 'لا يوجد أحد مُعيَّن بعد.')}</td></tr>}
                </tbody>
              </table>
            </div>
            <div>
              <h4>{t('Add an employee', 'إضافة موظف')}</h4>
              <div className="grid form">
                <Field label={t('Username', 'اسم المستخدم')}><input value={wiz.newEmp.username} onChange={(e) => setWiz({ ...wiz, newEmp: { ...wiz.newEmp, username: e.target.value } })} /></Field>
                <Field label={t('Email', 'البريد الإلكتروني')}><input value={wiz.newEmp.email} onChange={(e) => setWiz({ ...wiz, newEmp: { ...wiz.newEmp, email: e.target.value } })} /></Field>
                <Field label={t('First name', 'الاسم الأول')}><input value={wiz.newEmp.first_name} onChange={(e) => setWiz({ ...wiz, newEmp: { ...wiz.newEmp, first_name: e.target.value } })} /></Field>
                <Field label={t('Last name', 'اسم العائلة')}><input value={wiz.newEmp.last_name} onChange={(e) => setWiz({ ...wiz, newEmp: { ...wiz.newEmp, last_name: e.target.value } })} /></Field>
                <Field label={t('Password', 'كلمة المرور')}><input type="password" value={wiz.newEmp.password} onChange={(e) => setWiz({ ...wiz, newEmp: { ...wiz.newEmp, password: e.target.value } })} /></Field>
              </div>
              <Field label={t('Roles', 'الأدوار')}>{(wiz.roles || []).map((r: any) => (
                <label key={r.id} className="check">
                  <input type="checkbox" checked={wiz.newEmp.role_ids.includes(r.id)}
                    onChange={(e) => setWiz({ ...wiz, newEmp: { ...wiz.newEmp, role_ids: e.target.checked ? [...wiz.newEmp.role_ids, r.id] : wiz.newEmp.role_ids.filter((i: number) => i !== r.id) } })} />
                  {r.name} <span className="muted">L{r.level}</span>
                </label>
              ))}</Field>
              <button className="primary" disabled={busy || !wiz.newEmp.username || !wiz.newEmp.password} onClick={addEmployee}>{t('+ Add employee', '+ إضافة موظف')}</button>
            </div>
          </div>}

          {wiz.step === 'review' && <div className="stack">
            <div className="alert warn">{t('Once submitted, this company waits for CEO approval before it becomes active and usable.', 'بعد الإرسال، تنتظر هذه الشركة اعتماد الرئيس التنفيذي قبل أن تصبح فعّالة وقابلة للاستخدام.')}</div>
            <dl className="kv">
              <dt>{t('Name', 'الاسم')}</dt><dd>{wiz.company.name}</dd>
              <dt>{t('Code', 'الرمز')}</dt><dd className="mono">{wiz.company.code}</dd>
              <dt>{t('Type', 'النوع')}</dt><dd>{label(wiz.company.company_type)}</dd>
              <dt>{t('Enabled modules', 'الوحدات المفعَّلة')}</dt><dd>{(wiz.modules || []).filter((m: any) => m.enabled).map((m: any) => m.description || label(m.module_code)).join(', ')}</dd>
              <dt>{t('Team', 'الفريق')}</dt><dd>{t(`${(wiz.employees || []).length} employee(s) staffed`, `${(wiz.employees || []).length} موظف معيَّن`)}</dd>
            </dl>
            <h4>{t('B2C e-receipts', 'إيصالات B2C الإلكترونية')}</h4>
            <div className="muted">{t('A separate ETA mandate from e-invoicing, for named taxpayers only (see ACCOUNTING_DESIGN.md §13.7). Required before the CEO can approve this company.',
                                       'منظومة منفصلة عن الفوترة الإلكترونية لدى مصلحة الضرائب، لمكلّفين محدَّدين فقط. مطلوبة قبل أن يتمكن الرئيس التنفيذي من اعتماد هذه الشركة.')}</div>
            <div className="grid form">
              <Field label={t('Status', 'الحالة')}><select value={wiz.b2c.status} onChange={(e) => setWiz({ ...wiz, b2c: { ...wiz.b2c, status: e.target.value } })}>
                {B2C_ERECEIPT_OPTIONS.map(([k, en, ar]) => <option key={k} value={k}>{t(en, ar)}</option>)}
              </select></Field>
            </div>
            {wiz.b2c.status === 'applicable' && <Field label={t('Note (required)', 'ملاحظة (مطلوبة)')}><textarea rows={2} value={wiz.b2c.note} onChange={(e) => setWiz({ ...wiz, b2c: { ...wiz.b2c, note: e.target.value } })} /></Field>}
            <div><button className="sm" disabled={busy} onClick={saveB2c}>{t('Save', 'حفظ')}</button></div>
          </div>}
        </Modal>
      )}

      {view && <Modal title={view.name} onClose={() => setView(null)}>
        <dl className="kv">
          <dt>{t('Code', 'الرمز')}</dt><dd className="mono">{view.code}</dd>
          <dt>{t('Type', 'النوع')}</dt><dd>{label(view.company_type)}</dd>
          <dt>{t('State', 'الحالة')}</dt><dd><StateBadge state={view.state} /></dd>
          <dt>{t('Submitted', 'تاريخ الإرسال')}</dt><dd>{view.submitted_at ? new Date(view.submitted_at).toLocaleString() : '—'}</dd>
        </dl>
        <div className="muted">{t('Waiting for CEO approval — see the Company Approvals queue.', 'بانتظار اعتماد الرئيس التنفيذي — راجع قائمة اعتمادات الشركات.')}</div>
      </Modal>}
    </>
  )
}

// ------------------------------------------------------------------ CEO approval queue
export function CompanyApprovals() {
  const { t } = useLang()
  const { data, error, reload } = useFetch<any>('/company-approvals/', { page_size: 500 })
  const rows = Array.isArray(data) ? data : data?.results
  const [cur, setCur] = useState<any>(null)
  const { run, busy } = useAction()

  const approve = async () => { if (await run(() => post(`/company-approvals/${cur.id}/approve/`), t(`${cur.name} activated`, `تم تفعيل ${cur.name}`))) { setCur(null); reload() } }
  const reject = async () => {
    const reason = window.prompt(t('Reason for rejection (sent back to the preparer):', 'سبب الرفض (يُرسَل مرة أخرى إلى من أعدّها):'))
    if (!reason) return
    if (await run(() => post(`/company-approvals/${cur.id}/reject/`, { reason }), t(`${cur.name} rejected`, `تم رفض ${cur.name}`))) { setCur(null); reload() }
  }

  return (
    <>
      <PageHead title={t('Company Approvals', 'اعتمادات الشركات')} sub={t('Companies fully configured and submitted by a Controller, waiting for final CEO sign-off before they go live.',
                                                                           'شركات تمت تهيئتها بالكامل وأرسلها مراقب مالي، بانتظار الموافقة النهائية من الرئيس التنفيذي قبل تفعيلها.')} />
      {error && <div className="alert bad">{error}</div>}
      <div className="card"><DataTable rows={rows} onRow={setCur} empty={t('Nothing waiting for approval.', 'لا يوجد شيء بانتظار الاعتماد.')} cols={[
        { key: 'name', title: t('Name', 'الاسم') }, { key: 'code', title: t('Code', 'الرمز'), render: (r) => <span className="mono">{r.code}</span> },
        { key: 'company_type', title: t('Type', 'النوع'), render: (r) => label(r.company_type) }, { key: 'country', title: t('Country', 'الدولة') },
        { key: 'submitted_at', title: t('Submitted', 'تاريخ الإرسال'), render: (r) => r.submitted_at ? new Date(r.submitted_at).toLocaleString() : '—' },
      ]} /></div>
      {cur && <Modal title={cur.name} onClose={() => setCur(null)}
        footer={<><button className="danger" disabled={busy} onClick={reject}>{t('Reject', 'رفض')}</button>
          <button className="primary" disabled={busy || cur.b2c_ereceipt_status === 'unknown'} onClick={approve}>{t('Approve & activate', 'اعتماد وتفعيل')}</button></>}>
        <dl className="kv">
          <dt>{t('Code', 'الرمز')}</dt><dd className="mono">{cur.code}</dd>
          <dt>{t('Legal name', 'الاسم القانوني')}</dt><dd>{cur.legal_name}</dd>
          <dt>{t('Type', 'النوع')}</dt><dd>{label(cur.company_type)}</dd>
          <dt>{t('Country', 'الدولة')}</dt><dd>{cur.country}</dd>
          <dt>{t('Base currency', 'العملة الأساسية')}</dt><dd>{cur.base_currency}</dd>
          <dt>{t('Submitted', 'تاريخ الإرسال')}</dt><dd>{cur.submitted_at ? new Date(cur.submitted_at).toLocaleString() : '—'}</dd>
          <dt>{t('B2C e-receipts', 'إيصالات B2C الإلكترونية')}</dt>
          <dd>{cur.b2c_ereceipt_status === 'unknown'
            ? <span className="bad">{t('Not yet checked by the preparer', 'لم يفحصها من أعدّها بعد')}</span>
            : t(B2C_ERECEIPT_OPTIONS.find(([k]) => k === cur.b2c_ereceipt_status)?.[1] || cur.b2c_ereceipt_status,
                B2C_ERECEIPT_OPTIONS.find(([k]) => k === cur.b2c_ereceipt_status)?.[2] || cur.b2c_ereceipt_status)}</dd>
        </dl>
      </Modal>}
    </>
  )
}

// ------------------------------------------------------------------ company deactivation (three-way sign-off)
export function CompanyDeactivations() {
  const { t } = useLang()
  const { me } = useAuth()
  const { data, error, reload } = useFetch<any>('/company-deactivations/', { page_size: 500 })
  const rows = Array.isArray(data) ? data : data?.results
  const [cur, setCur] = useState<any>(null)
  const { run, busy } = useAction()

  const myKeys = Object.keys(DEACTIVATION_ROLE_NAMES).filter((k) => me?.global_role_names?.includes(DEACTIVATION_ROLE_NAMES[k][0]))
  const decidedRoles = (r: any) => (r.decisions || []).map((d: any) => d.role)
  const availableFor = (r: any) => myKeys.filter((k) => r.state === 'pending' && r.created_by !== me?.id && !decidedRoles(r).includes(k))

  const decide = async (role: string, approve: boolean) => {
    let comment = ''
    if (!approve) {
      comment = window.prompt(t('Reason for rejecting (required):', 'سبب الرفض (مطلوب):')) || ''
      if (!comment) return
    }
    if (await run(() => post(`/company-deactivations/${cur.id}/decide/`, { role, approve, comment }),
                  approve ? t('Sign-off recorded', 'تم تسجيل الموافقة') : t('Deactivation rejected', 'تم رفض إلغاء التفعيل'))) {
      setCur(null); reload()
    }
  }

  return (
    <>
      <PageHead title={t('Company Deactivations', 'إلغاء تفعيل الشركات')}
        sub={t('Deactivating a company has no undo -- it needs sign-off from three DISTINCT people, one holding each of the Central Financial Controller, Central Accounting Manager and CEO global roles.',
               'إلغاء تفعيل الشركة لا يمكن التراجع عنه -- يتطلب موافقة ثلاثة أشخاص مختلفين، كل منهم يحمل أحد الأدوار العامة: مراقب مالي مركزي، مدير حسابات مركزي، والرئيس التنفيذي.')} />
      {error && <div className="alert bad">{error}</div>}
      <div className="card"><DataTable rows={rows} onRow={setCur} empty={t('No deactivation requests.', 'لا توجد طلبات إلغاء تفعيل.')} cols={[
        { key: 'company_name', title: t('Company', 'الشركة') },
        { key: 'reason', title: t('Reason', 'السبب') },
        { key: 'state', title: t('Status', 'الحالة'), render: (r) => <StateBadge state={r.state} /> },
        { key: 'signoffs', title: t('Sign-offs', 'الموافقات'), render: (r) => `${(r.decisions || []).filter((d: any) => d.approved).length}/3` },
        { key: 'created_at', title: t('Requested', 'تاريخ الطلب'), render: (r) => fmtDate(r.created_at) },
      ]} /></div>
      {cur && <Modal title={cur.company_name} onClose={() => setCur(null)}
        footer={<>{availableFor(cur).map((k) => <span key={k} className="row" style={{ gap: 8 }}>
          <button className="danger" disabled={busy} onClick={() => decide(k, false)}>{t('Reject', 'رفض')}</button>
          <button className="primary" disabled={busy} onClick={() => decide(k, true)}>
            {t(`Approve as ${DEACTIVATION_ROLE_NAMES[k][0]}`, `اعتماد بصفة ${DEACTIVATION_ROLE_NAMES[k][1]}`)}
          </button>
        </span>)}</>}>
        <dl className="kv">
          <dt>{t('Reason', 'السبب')}</dt><dd>{cur.reason}</dd>
          <dt>{t('Requested', 'تاريخ الطلب')}</dt><dd>{fmtDate(cur.created_at)}</dd>
          <dt>{t('Status', 'الحالة')}</dt><dd><StateBadge state={cur.state} /></dd>
        </dl>
        <h3>{t('Sign-offs', 'الموافقات')}</h3>
        <ul>
          {Object.entries(DEACTIVATION_ROLE_NAMES).map(([k, [en, ar]]) => {
            const d = (cur.decisions || []).find((x: any) => x.role === k)
            return <li key={k}>{t(en, ar)}: {d ? (d.approved ? t('Approved', 'معتمد') : `${t('Rejected', 'مرفوض')} — ${d.comment}`) : t('Pending', 'بانتظار')}</li>
          })}
        </ul>
      </Modal>}
    </>
  )
}
