import { useState } from 'react'
import Attachments from '../components/Attachments'
import { AccountSelect, CostCenterSelect, PartnerSelect, ProductSelect, SimpleSelect, TaxSelect } from '../components/pickers'
import { DataTable, Field, Modal, PageHead, Tabs, useAction } from '../components/ui'
import { patch, post } from '../lib/api'
import { useAuth } from '../lib/auth'
import { fmtDate, label, money, num, today } from '../lib/format'
import { useFetch } from '../lib/hooks'
import { useLang } from '../lib/i18n'

const STATE_TONE: Record<string, string> = { draft: '', running: 'ok', fully_depreciated: 'info', disposed: 'bad' }
const AUC_STATE_TONE: Record<string, string> = { in_progress: '', capitalized: 'ok' }
const STATE_AR: Record<string, string> = { draft: 'مسودة', running: 'نشطة', fully_depreciated: 'مستهلكة بالكامل', disposed: 'مستبعدة' }
const AUC_STATE_AR: Record<string, string> = { in_progress: 'قيد التنفيذ', capitalized: 'مرسملة' }
const METHOD_AR: Record<string, string> = { straight_line: 'القسط الثابت', declining_balance: 'القسط المتناقص' }

export default function Assets() {
  const { can } = useAuth()
  const { t, lang } = useLang()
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
  const stateLabel = (s: string, m: Record<string, string>) => (lang === 'ar' ? (m[s] ?? label(s)) : label(s))
  const runDep = async () => {
    const d = window.prompt(t('Post depreciation up to (YYYY-MM-DD):', 'ترحيل الإهلاك حتى (YYYY-MM-DD):'), today())
    if (d) { const r = await run(() => post('/assets/run-depreciation/', { up_to: d })); if (r) { alert(r.entries.length ? t(`Posted: ${r.entries.join(', ')}`, `تم الترحيل: ${r.entries.join(', ')}`) : t('Nothing to post.', 'لا يوجد ما يُرحَّل.')); reload() } }
  }
  return (
    <>
      <PageHead title="Fixed Assets — الأصول الثابتة" sub={t('Register, monthly depreciation (EAS 10), disposals, and tax depreciation under Income Tax Law 91/2005 art. 25.',
                                                              'السجل، الإهلاك الشهري (معيار المحاسبة المصري 10)، الاستبعادات، والإهلاك الضريبي بموجب المادة 25 من قانون الضريبة على الدخل 91/2005.')}
        actions={<>{can('assets.depreciation.run') && <button onClick={runDep}>{t('Run depreciation', 'تشغيل الإهلاك')}</button>}{can('assets.asset.manage') && <button className="primary" onClick={() => setEdit({})}>{t('+ New asset', '+ أصل جديد')}</button>}</>} />
      {regError && <div className="alert bad">{regError}</div>}
      {unreg.data && unreg.data.length > 0 && <div className="alert warn" style={{ marginBottom: 12 }}>{t(`${unreg.data.length} fixed-asset purchase(s) on vendor bills are not in the register yet — see the "Unregistered purchases" tab.`,
                                                                                                                                                                                                                `${unreg.data.length} من مشتريات الأصول الثابتة على فواتير موردين ليست في السجل بعد — راجع تبويب "مشتريات غير مسجّلة".`)}</div>}
      {unattached.data && unattached.data.length > 0 && <div className="alert warn" style={{ marginBottom: 12 }}>{t(`${unattached.data.length} vendor-bill cost(s) booked to a construction-WIP account have not been attached to a project yet — see the "Unattached WIP costs" tab.`,
                                                                                                                                                                                                                      `${unattached.data.length} من تكاليف فواتير الموردين المُسجَّلة على حساب مشروعات تحت التنفيذ لم تُربط بمشروع بعد — راجع تبويب "تكاليف تحت التنفيذ غير مربوطة".`)}</div>}
      <Tabs tabs={[['register', t('Register', 'السجل')], ['all', t('All assets', 'كل الأصول')], ['unreg', t('Unregistered purchases', 'مشتريات غير مسجّلة')], ['auc', t('Construction in progress', 'مشروعات تحت التنفيذ')], ['unattached', t('Unattached WIP costs', 'تكاليف تحت التنفيذ غير مربوطة')], ['tax', t('Tax depreciation', 'الإهلاك الضريبي')]]} value={tab} onChange={setTab} />
      {tab === 'register' && <div className="card">
        <div className="toolbar"><label className="row">{t('As of', 'بتاريخ')} <input type="date" value={asOf} onChange={(e) => setAsOf(e.target.value)} /></label><span style={{ flex: 1 }} />
          {reg.data && <span className={`badge ${reg.data.reconciled ? 'ok' : 'bad'}`}>{reg.data.reconciled ? t('✓ Register agrees with GL', '✓ السجل متطابق مع الأستاذ العام') : t(`✗ GL cost ${money(reg.data.gl_cost)} / accumulated ${money(reg.data.gl_accumulated)}`, `✗ تكلفة الأستاذ العام ${money(reg.data.gl_cost)} / المجمع ${money(reg.data.gl_accumulated)}`)}</span>}</div>
        <DataTable rows={reg.data?.rows} onRow={(r) => setEdit(all.data?.results.find((a: any) => a.id === r.id))} cols={[
          { key: 'code', title: t('Code', 'الرمز'), render: (r) => <span className="mono">{r.code}</span> }, { key: 'name', title: t('Asset', 'الأصل'), render: (r) => <>{r.name} {r.name_ar && <span className="muted">· {r.name_ar}</span>}</> },
          { key: 'category', title: t('Category', 'الفئة') }, { key: 'in_service_date', title: t('In service', 'بدء الخدمة'), render: (r) => fmtDate(r.in_service_date) },
          { key: 'custodian', title: t('Custodian / location', 'العهدة / الموقع'), render: (r) => [r.custodian, r.location].filter(Boolean).join(' · ') },
          { key: 'cost', title: t('Cost', 'التكلفة'), num: true, render: (r) => money(r.cost) }, { key: 'accumulated', title: t('Accumulated', 'المجمع'), num: true, render: (r) => money(r.accumulated) },
          { key: 'net_book_value', title: t('Net book value', 'صافي القيمة الدفترية'), num: true, render: (r) => <b>{money(r.net_book_value)}</b> }]}
          foot={reg.data && <tr><td colSpan={5}>{t('Total', 'الإجمالي')}</td><td className="num">{money(reg.data.total_cost)}</td><td className="num">{money(reg.data.total_accumulated)}</td><td className="num">{money(reg.data.total_nbv)}</td></tr>} />
      </div>}
      {tab === 'all' && <div className="card"><DataTable rows={all.data?.results} onRow={setEdit} cols={[
        { key: 'code', title: t('Code', 'الرمز') }, { key: 'name', title: t('Asset', 'الأصل') }, { key: 'category_name', title: t('Category', 'الفئة') },
        { key: 'cost', title: t('Cost', 'التكلفة'), num: true, render: (r) => money(r.cost) }, { key: 'net_book_value', title: t('NBV', 'صافي القيمة الدفترية'), num: true, render: (r) => money(r.net_book_value) },
        { key: 'state', title: t('State', 'الحالة'), render: (r) => <span className={`badge ${STATE_TONE[r.state]}`}>{stateLabel(r.state, STATE_AR)}</span> }]} /></div>}
      {tab === 'unreg' && <div className="card"><DataTable rows={unreg.data} empty={t('All capital purchases are registered.', 'كل المشتريات الرأسمالية مسجَّلة.')} cols={[
        { key: 'bill', title: t('Bill', 'الفاتورة') }, { key: 'date', title: t('Date', 'التاريخ'), render: (r) => fmtDate(r.date) }, { key: 'description', title: t('Description', 'الوصف') }, { key: 'account', title: t('Account', 'الحساب') },
        { key: 'amount', title: t('Amount', 'المبلغ'), num: true, render: (r) => money(r.amount, r.currency) },
        { key: 'x', title: '', render: (r) => can('assets.asset.manage') && <button className="sm primary" onClick={async () => { const a = await run(() => post('/assets/from-bill-line/', { line: r.line }), t('Asset created (draft)', 'تم إنشاء الأصل (مسودة)')); if (a) { reload(); setEdit(a) } }}>{t('Register asset', 'تسجيل الأصل')}</button> }]} /></div>}
      {tab === 'auc' && <div className="card">
        <div className="toolbar"><span style={{ flex: 1 }} />{can('assets.asset.manage') && <button className="primary" onClick={() => setEditAuc({})}>{t('+ New construction project', '+ مشروع تحت التنفيذ جديد')}</button>}</div>
        <DataTable rows={aucs.data} empty={t('No construction-in-progress projects yet.', 'لا توجد مشروعات تحت التنفيذ بعد.')} onRow={setEditAuc} cols={[
          { key: 'code', title: t('Code', 'الرمز'), render: (r) => <span className="mono">{r.code}</span> }, { key: 'name', title: t('Project', 'المشروع') },
          { key: 'target_category_name', title: t('Will become', 'سيصبح') }, { key: 'wip_account_label', title: t('WIP account', 'حساب تحت التنفيذ') },
          { key: 'accumulated_cost', title: t('Accumulated cost', 'التكلفة المتراكمة'), num: true, render: (r) => money(r.accumulated_cost) },
          { key: 'state', title: t('State', 'الحالة'), render: (r) => <span className={`badge ${AUC_STATE_TONE[r.state]}`}>{stateLabel(r.state, AUC_STATE_AR)}{r.capitalized_asset_code && ` → ${r.capitalized_asset_code}`}</span> }]} />
      </div>}
      {tab === 'unattached' && <div className="card"><DataTable rows={unattached.data} empty={t('No unattached construction costs.', 'لا توجد تكاليف تحت التنفيذ غير مربوطة.')} cols={[
        { key: 'bill', title: t('Bill', 'الفاتورة') }, { key: 'date', title: t('Date', 'التاريخ'), render: (r) => fmtDate(r.date) }, { key: 'description', title: t('Description', 'الوصف') }, { key: 'account', title: t('Account', 'الحساب') },
        { key: 'amount', title: t('Amount', 'المبلغ'), num: true, render: (r) => money(r.amount, r.currency) }]} /></div>}
      {tab === 'tax' && <div className="card">
        <div className="toolbar"><label className="row">{t('Tax year', 'السنة الضريبية')} <input type="number" style={{ width: 100 }} value={year} onChange={(e) => setYear(Number(e.target.value))} /></label></div>
        <DataTable rows={tax.data?.rows} cols={[{ key: 'category', title: t('Category', 'الفئة') }, { key: 'tax_method', title: t('Tax method', 'طريقة الإهلاك الضريبي'), render: (r) => stateLabel(r.tax_method, METHOD_AR) }, { key: 'tax_rate_pct', title: t('Rate', 'النسبة'), num: true, render: (r) => `${num(r.tax_rate_pct)}%` },
          { key: 'accounting_depreciation', title: t('Accounting', 'المحاسبي'), num: true, render: (r) => money(r.accounting_depreciation) }, { key: 'tax_depreciation', title: t('Tax', 'الضريبي'), num: true, render: (r) => money(r.tax_depreciation) },
          { key: 'difference', title: t('Tax − accounting', 'الضريبي − المحاسبي'), num: true, render: (r) => money(r.difference) }, { key: 'closing_tax_basis', title: t('Closing tax basis', 'الأساس الضريبي الختامي'), num: true, render: (r) => r.closing_tax_basis ? money(r.closing_tax_basis) : '—' }]} />
        {tax.data && <div className="card-body muted">{tax.data.note}</div>}
      </div>}
      {edit && <AssetForm initial={edit} onClose={() => setEdit(null)} onSaved={() => { setEdit(null); reload() }} />}
      {editAuc && <AucForm initial={editAuc} unattached={unattached.data} reloadUnattached={unattached.reload} onClose={() => setEditAuc(null)} onSaved={() => { setEditAuc(null); reload() }} />}
    </>
  )
}

function AssetForm({ initial, onClose, onSaved }: any) {
  const { can } = useAuth()
  const { t } = useLang()
  const [f, setF] = useState<any>({ code: '', name: '', name_ar: '', category: null, serial_number: '', location: '', custodian: '', cost_center: null, acquisition_date: today(), in_service_date: today(), depreciation_start: null, cost: '', salvage_value: '0', opening_accumulated: '0', useful_life_months: '', method: 'straight_line', declining_rate: '0', notes: '', state: 'draft', vat_suspended_amount: '0', vat_suspension_date: null, vat_suspension_expiry: null, ...initial })
  const sched = useFetch<any[]>(f.id && f.state !== 'draft' ? `/assets/${f.id}/schedule/` : null)
  const [disp, setDisp] = useState(false)
  const { run, busy } = useAction()
  const set = (k: string, v: any) => setF({ ...f, [k]: v })
  const draft = f.state === 'draft'
  const save = async () => {
    const { id, accumulated, net_book_value, category_name, bill_number, state, ...b } = f; void accumulated; void net_book_value; void category_name; void bill_number; void state
    if (!b.useful_life_months) delete b.useful_life_months
    const r = await run(() => (id ? patch(`/assets/${id}/`, b) : post('/assets/', b)), t('Saved', 'تم الحفظ')); if (r) setF(r); return r
  }
  const confirm = async () => { const s = draft ? await save() : f; if (!s) return; const r = await run(() => post(`/assets/${s.id}/confirm/`), t('Asset in service; schedule created', 'الأصل في الخدمة؛ تم إنشاء جدول الإهلاك')); if (r) onSaved() }
  return (
    <Modal wide title={f.id ? `${f.code} ${f.name}` : t('New fixed asset', 'أصل ثابت جديد')} onClose={onClose}
      footer={<>{f.id && ['running', 'fully_depreciated'].includes(f.state) && can('assets.asset.dispose') && <button className="danger" onClick={() => setDisp(true)}>{t('Dispose / sell', 'استبعاد / بيع')}</button>}<span style={{ flex: 1 }} />
        {can('assets.asset.manage') && <button disabled={busy} onClick={async () => { if (await save()) onSaved() }}>{t('Save', 'حفظ')}</button>}
        {draft && can('assets.asset.manage') && <button className="primary" disabled={busy} onClick={confirm}>{t('Confirm (start depreciation)', 'تأكيد (بدء الإهلاك)')}</button>}</>}>
      {f.bill_number && <div className="alert info">{t(`Purchased on vendor bill ${f.bill_number}.`, `تم الشراء ضمن فاتورة المورد ${f.bill_number}.`)}</div>}
      <div className="grid form">
        <Field label={t('Code', 'الرمز')}><input className="mono" value={f.code} onChange={(e) => set('code', e.target.value)} /></Field>
        <Field label={t('Name', 'الاسم')}><input value={f.name} onChange={(e) => set('name', e.target.value)} /></Field>
        <Field label="الاسم بالعربية"><input dir="rtl" value={f.name_ar} onChange={(e) => set('name_ar', e.target.value)} /></Field>
        <Field label={t('Category', 'الفئة')}><SimpleSelect allowEmpty={false} path="/asset-categories/" labelOf={(c) => `${c.name} — ${c.useful_life_months} ${t('months', 'شهرًا')}, ${t('tax', 'ضريبة')} ${num(c.tax_rate_pct)}%`} value={f.category} onChange={(v) => set('category', v)} disabled={!draft} /></Field>
        <Field label={t('Serial number', 'الرقم التسلسلي')}><input value={f.serial_number} onChange={(e) => set('serial_number', e.target.value)} /></Field>
        <Field label={t('Location', 'الموقع')}><input value={f.location} onChange={(e) => set('location', e.target.value)} /></Field>
        <Field label="Custodian (العهدة)"><input value={f.custodian} onChange={(e) => set('custodian', e.target.value)} /></Field>
        <Field label={t('Cost center', 'مركز التكلفة')}><CostCenterSelect value={f.cost_center} onChange={(v) => set('cost_center', v)} /></Field>
        <Field label={t('Acquisition date', 'تاريخ الاستحواذ')}><input type="date" value={f.acquisition_date} onChange={(e) => set('acquisition_date', e.target.value)} disabled={!draft} /></Field>
        <Field label={t('In-service date', 'تاريخ بدء الخدمة')}><input type="date" value={f.in_service_date} onChange={(e) => set('in_service_date', e.target.value)} disabled={!draft} /></Field>
        <Field label={t('Cost (base currency)', 'التكلفة (بالعملة الأساسية)')}><input className="num" value={f.cost} onChange={(e) => set('cost', e.target.value)} disabled={!draft} /></Field>
        <Field label={t('Salvage value', 'القيمة التخريدية')}><input className="num" value={f.salvage_value} onChange={(e) => set('salvage_value', e.target.value)} disabled={!draft} /></Field>
        <Field label={t('Useful life (months)', 'العمر الإنتاجي (أشهر)')} hint={t('Empty = category default', 'فارغ = الافتراضي للفئة')}><input className="num" value={f.useful_life_months} onChange={(e) => set('useful_life_months', e.target.value)} disabled={!draft} /></Field>
        <Field label={t('Method', 'الطريقة')}><select value={f.method} onChange={(e) => set('method', e.target.value)} disabled={!draft}><option value="straight_line">{t('Straight line', 'القسط الثابت')}</option><option value="declining_balance">{t('Declining balance', 'القسط المتناقص')}</option></select></Field>
        {f.method === 'declining_balance' && <Field label={t('Annual rate %', 'النسبة السنوية %')}><input className="num" value={f.declining_rate} onChange={(e) => set('declining_rate', e.target.value)} disabled={!draft} /></Field>}
      </div>
      <details><summary className="muted">{t('Go-live: asset already partly depreciated in the previous system', 'بدء التشغيل: أصل مُهلَك جزئيًا بالفعل في النظام السابق')}</summary>
        <div className="grid form" style={{ marginTop: 10 }}>
          <Field label={t('Accumulated depreciation before go-live', 'الإهلاك المتراكم قبل بدء التشغيل')}><input className="num" value={f.opening_accumulated} onChange={(e) => set('opening_accumulated', e.target.value)} disabled={!draft} /></Field>
          <Field label={t('First month to depreciate here', 'أول شهر للإهلاك هنا')}><input type="date" value={f.depreciation_start || ''} onChange={(e) => set('depreciation_start', e.target.value || null)} disabled={!draft} /></Field>
        </div></details>
      <details><summary className="muted">{t('VAT suspension (Law 149/2026 — qualifying production machinery, equipment, medical devices)', 'تعليق ضريبة القيمة المضافة (القانون 149/2026 — آلات ومعدات إنتاج مؤهلة، أجهزة طبية)')}</summary>
        <div className="grid form" style={{ marginTop: 10 }}>
          <Field label={t('VAT suspended', 'ضريبة القيمة المضافة المعلّقة')} hint={t('0 = ordinary VAT treatment, not suspended', '0 = معاملة ضريبية عادية، غير معلّقة')}><input className="num" value={f.vat_suspended_amount} onChange={(e) => set('vat_suspended_amount', e.target.value)} /></Field>
          <Field label={t('Suspension date', 'تاريخ التعليق')}><input type="date" value={f.vat_suspension_date || ''} onChange={(e) => set('vat_suspension_date', e.target.value || null)} /></Field>
          <Field label={t('Extended until', 'مُمدّد حتى')} hint={t('One year from the suspension date, extendable up to three', 'سنة من تاريخ التعليق، قابلة للتمديد حتى ثلاث سنوات')}><input type="date" value={f.vat_suspension_expiry || ''} onChange={(e) => set('vat_suspension_expiry', e.target.value || null)} /></Field>
        </div>
        {num(f.vat_suspended_amount) > 0 && <div className="alert warn">{t('Disposing of this asset within five years of its acquisition date claws the suspended VAT back — a Financial Controller must confirm that disposal.',
                                                                            'استبعاد هذا الأصل خلال خمس سنوات من تاريخ استحواذه يستوجب استرداد ضريبة القيمة المضافة المعلّقة — يجب أن يؤكد مراقب مالي عملية الاستبعاد هذه.')}</div>}
        </details>
      {sched.data && <div className="card"><div className="card-head"><h3>{t('Depreciation schedule', 'جدول الإهلاك')}</h3><span className="muted">{t('NBV', 'صافي القيمة الدفترية')} {money(f.net_book_value)}</span></div>
        <div style={{ maxHeight: 260, overflow: 'auto' }}><DataTable rows={sched.data} cols={[{ key: 'date', title: t('Month', 'الشهر'), render: (l) => fmtDate(l.date) }, { key: 'amount', title: t('Depreciation', 'الإهلاك'), num: true, render: (l) => money(l.amount) }, { key: 'posted', title: t('Status', 'الحالة'), render: (l) => l.posted ? <span className="badge ok">{l.entry_number}</span> : <span className="badge">{t('planned', 'مخطَّط')}</span> }]} /></div></div>}
      {f.id && <Attachments type="assets.asset" id={f.id} canEdit={can('assets.asset.manage')} />}
      {disp && <DisposeDialog asset={f} onClose={() => setDisp(false)} onDone={() => { setDisp(false); onSaved() }} />}
    </Modal>
  )
}

function AucForm({ initial, unattached, reloadUnattached, onClose, onSaved }: any) {
  const { can } = useAuth()
  const { t } = useLang()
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
    const r = await run(() => (id ? patch(`/assets-under-construction/${id}/`, b) : post('/assets-under-construction/', b)), t('Saved', 'تم الحفظ')); if (r) setF(r); return r
  }
  const attach = async (line: number) => { const r = await run(() => post(`/assets-under-construction/${f.id}/attach-cost/`, { line }), t('Attached', 'تم الربط')); if (r) { setF(r); costLines.reload(); reloadUnattached() } }
  const capitalize = async () => {
    const r = await run(() => post(`/assets-under-construction/${f.id}/capitalize/`, { date: capDate, code: capCode || undefined }), t('Capitalized — the asset is now in the fixed-asset register', 'تمت الرسملة — الأصل الآن في سجل الأصول الثابتة'))
    if (r) onSaved()
  }
  return (
    <Modal wide title={f.id ? `${f.code} ${f.name}` : t('New construction project', 'مشروع تحت التنفيذ جديد')} onClose={onClose}
      footer={<>{can('assets.asset.manage') && inProgress && <button disabled={busy} onClick={async () => { await save() }}>{t('Save', 'حفظ')}</button>}<span style={{ flex: 1 }} /></>}>
      {!inProgress && <div className="alert ok">{t(`Capitalized on ${fmtDate(f.capitalized_date)} as asset ${f.capitalized_asset_code}.`, `تمت الرسملة في ${fmtDate(f.capitalized_date)} كأصل ${f.capitalized_asset_code}.`)}</div>}
      <div className="grid form">
        <Field label={t('Code', 'الرمز')}><input className="mono" value={f.code} onChange={(e) => set('code', e.target.value)} disabled={!inProgress} /></Field>
        <Field label={t('Name', 'الاسم')}><input value={f.name} onChange={(e) => set('name', e.target.value)} disabled={!inProgress} /></Field>
        <Field label="الاسم بالعربية"><input dir="rtl" value={f.name_ar} onChange={(e) => set('name_ar', e.target.value)} disabled={!inProgress} /></Field>
        <Field label={t('WIP account', 'حساب تحت التنفيذ')} hint={t('Where vendor bills for this project are booked', 'الحساب الذي تُسجَّل عليه فواتير الموردين لهذا المشروع')}><AccountSelect value={f.wip_account} onChange={(v) => set('wip_account', v)} filter={(a) => a.account_type === 'capital_wip'} disabled={!inProgress} /></Field>
        <Field label={t('Will become', 'سيصبح')} hint={t('Fixed-asset category once capitalized', 'فئة الأصل الثابت عند الرسملة')}><SimpleSelect allowEmpty={false} path="/asset-categories/" labelOf={(c: any) => c.name} value={f.target_category} onChange={(v) => set('target_category', v)} disabled={!inProgress} /></Field>
        <Field label={t('Cost center', 'مركز التكلفة')}><CostCenterSelect value={f.cost_center} onChange={(v) => set('cost_center', v)} /></Field>
        <Field label={t('Start date', 'تاريخ البدء')}><input type="date" value={f.start_date} onChange={(e) => set('start_date', e.target.value)} disabled={!inProgress} /></Field>
      </div>
      <Field label={t('Notes', 'ملاحظات')}><textarea rows={2} value={f.notes} onChange={(e) => set('notes', e.target.value)} /></Field>
      {f.id && <div className="card" style={{ marginTop: 10 }}>
        <div className="card-head"><h3>{t('Costs attached', 'التكاليف المربوطة')}</h3><span className="muted">{t('Accumulated', 'المتراكم')} {money(f.accumulated_cost)}</span></div>
        <DataTable rows={costLines.data} empty={t('No costs attached yet.', 'لا توجد تكاليف مربوطة بعد.')} cols={[
          { key: 'bill', title: t('Bill', 'الفاتورة') }, { key: 'date', title: t('Date', 'التاريخ'), render: (l) => fmtDate(l.date) }, { key: 'description', title: t('Description', 'الوصف') },
          { key: 'amount', title: t('Amount', 'المبلغ'), num: true, render: (l) => money(l.amount, l.currency) }]} />
        {inProgress && can('assets.asset.manage') && matching.length > 0 && <div className="card-body">
          <div className="muted" style={{ marginBottom: 6 }}>{t('Unattached bill costs on this WIP account:', 'تكاليف فواتير غير مربوطة على هذا حساب تحت التنفيذ:')}</div>
          <DataTable rows={matching} cols={[
            { key: 'bill', title: t('Bill', 'الفاتورة') }, { key: 'description', title: t('Description', 'الوصف') },
            { key: 'amount', title: t('Amount', 'المبلغ'), num: true, render: (l: any) => money(l.amount, l.currency) },
            { key: 'x', title: '', render: (l: any) => <button className="sm primary" onClick={() => attach(l.line)}>{t('Attach', 'ربط')}</button> }]} />
        </div>}
      </div>}
      {f.id && inProgress && can('assets.asset.manage') && <div className="card" style={{ marginTop: 10 }}>
        <div className="card-head"><h3>{t('Capitalize', 'رسملة')}</h3></div>
        <div className="card-body">
          <div className="grid form">
            <Field label={t('In-service date', 'تاريخ بدء الخدمة')}><input type="date" value={capDate} onChange={(e) => setCapDate(e.target.value)} /></Field>
            <Field label={t('Asset code', 'رمز الأصل')} hint={t('Empty = auto-numbered', 'فارغ = ترقيم تلقائي')}><input className="mono" value={capCode} onChange={(e) => setCapCode(e.target.value)} /></Field>
          </div>
          <button className="primary" disabled={busy || num(f.accumulated_cost) <= 0} onClick={capitalize}>{t('Capitalize to fixed asset', 'رسملة إلى أصل ثابت')}</button>
        </div>
      </div>}
    </Modal>
  )
}

function DisposeDialog({ asset, onClose, onDone }: any) {
  const { t } = useLang()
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
      t('Disposal invoice drafted — post it from Customer Invoices, then come back here to dispose.', 'تم إعداد فاتورة الاستبعاد — رحّلها من فواتير العملاء، ثم عد هنا للاستبعاد.'))
    if (r) onDone()
  }
  const disposeNow = async () => {
    const payload = invoiced ? { date: f.date, reason: f.reason } : f
    if (await run(() => post(`/assets/${asset.id}/dispose/`, payload), t('Disposal posted', 'تم ترحيل الاستبعاد'))) onDone()
  }
  return (
    <Modal title={t(`Dispose ${asset.code}`, `استبعاد ${asset.code}`)} onClose={onClose}
      footer={invoiced
        ? <button className="primary danger" disabled={busy || !invoicePosted} onClick={disposeNow}>{t('Post disposal', 'ترحيل الاستبعاد')}</button>
        : sell
          ? <button className="primary" disabled={busy || !inv.partner || !inv.product || !inv.tax || !num(inv.proceeds)} onClick={createInvoice}>{t('Create disposal invoice', 'إنشاء فاتورة استبعاد')}</button>
          : <button className="primary danger" disabled={busy} onClick={disposeNow}>{t('Post disposal', 'ترحيل الاستبعاد')}</button>}>
      <div className="alert info">{t('Depreciation is posted up to the disposal date first. Gain or loss = proceeds − net book value.', 'يُرحَّل الإهلاك حتى تاريخ الاستبعاد أولًا. الربح أو الخسارة = العائد − صافي القيمة الدفترية.')}</div>
      <Field label={t('Disposal date', 'تاريخ الاستبعاد')}><input type="date" value={f.date} onChange={(e) => setF({ ...f, date: e.target.value })} /></Field>
      {invoiced ? (
        invoicePosted
          ? <div className="alert ok">{t(`Disposal invoice ${asset.sale_invoice_number} is posted — proceeds are read from it.`, `فاتورة الاستبعاد ${asset.sale_invoice_number} مُرحَّلة — يُقرأ العائد منها.`)}</div>
          : <div className="alert warn">{t(`Disposal invoice ${asset.sale_invoice_number} is ${label(asset.sale_invoice_state)}. Post it from Customer Invoices first, then come back here to dispose.`,
                                             `فاتورة الاستبعاد ${asset.sale_invoice_number} حالتها ${label(asset.sale_invoice_state)}. رحّلها من فواتير العملاء أولًا، ثم عد هنا للاستبعاد.`)}</div>
      ) : (
        <>
          <label className="row" style={{ margin: '8px 0' }}>
            <input type="checkbox" checked={sell} onChange={(e) => setSell(e.target.checked)} /> {t('Sell to a customer (charge output VAT, e-invoice)', 'بيع لعميل (ضريبة قيمة مضافة على المخرجات، فاتورة إلكترونية)')}
          </label>
          {sell ? (
            <>
              <Field label={t('Customer', 'العميل')}><PartnerSelect kind="customer" value={inv.partner} onChange={(v) => setInv({ ...inv, partner: v })} /></Field>
              <Field label={t('Product', 'المنتج')} hint={t('Needs its own ETA item code.', 'يحتاج إلى كود صنف خاص به لدى مصلحة الضرائب.')}><ProductSelect value={inv.product} onChange={(v) => setInv({ ...inv, product: v })} filter={(p) => !!p.eta_item_code} /></Field>
              <Field label={t('VAT code', 'كود ضريبة القيمة المضافة')}><TaxSelect scope="sale" value={inv.tax} onChange={(v) => setInv({ ...inv, tax: v })} /></Field>
              <Field label={t('Sale price (excl. VAT)', 'سعر البيع (قبل الضريبة)')}><input className="num" value={inv.proceeds} onChange={(e) => setInv({ ...inv, proceeds: e.target.value })} /></Field>
            </>
          ) : (
            <>
              <Field label={t('Sale proceeds (0 = scrapped)', 'عائد البيع (0 = تخريد)')}><input className="num" value={f.proceeds} onChange={(e) => setF({ ...f, proceeds: e.target.value })} /></Field>
              {num(f.proceeds) > 0 && <Field label={t('Proceeds received into', 'العائد مُستلَم في')}><AccountSelect value={f.proceeds_account} onChange={(v) => setF({ ...f, proceeds_account: v })} filter={(a) => ['bank', 'cash', 'current_asset'].includes(a.account_type)} /></Field>}
            </>
          )}
        </>
      )}
      <Field label={t('Reason / buyer', 'السبب / المشتري')}><input value={f.reason} onChange={(e) => setF({ ...f, reason: e.target.value })} /></Field>
    </Modal>
  )
}
