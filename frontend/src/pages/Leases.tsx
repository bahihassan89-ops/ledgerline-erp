import { useState } from 'react'
import { AccountSelect, CostCenterSelect, PartnerSelect, SimpleSelect } from '../components/pickers'
import { DataTable, Field, Modal, PageHead, Tabs, useAction } from '../components/ui'
import { patch, post } from '../lib/api'
import { useAuth } from '../lib/auth'
import { fmtDate, label, money, num, today } from '../lib/format'
import { useFetch } from '../lib/hooks'
import { useLang } from '../lib/i18n'

const STATE_TONE: Record<string, string> = { draft: '', running: 'ok', fully_amortized: 'info', terminated: 'bad' }
const STATE_AR: Record<string, string> = { draft: 'مسودة', running: 'نشط', fully_amortized: 'مُستهلَك بالكامل', terminated: 'منتهٍ' }

export default function Leases() {
  const { can } = useAuth()
  const { t, lang } = useLang()
  const [tab, setTab] = useState('register')
  const [asOf, setAsOf] = useState(today())
  const reg = useFetch<any>('/leases/register/', { as_of: asOf })
  const all = useFetch<any>('/leases/', { page_size: 500 })
  const [edit, setEdit] = useState<any>(null)
  const { run } = useAction()
  const reload = () => { reg.reload(); all.reload() }
  const stateLabel = (s: string) => (lang === 'ar' ? (STATE_AR[s] ?? label(s)) : label(s))
  const runAmort = async () => {
    const d = window.prompt(t('Post lease amortization up to (YYYY-MM-DD):', 'ترحيل استهلاك عقود الإيجار حتى (YYYY-MM-DD):'), today())
    if (d) {
      const r = await run(() => post('/leases/run-amortization/', { up_to: d }))
      if (r) {
        const n = r.rou_entries.length + r.liability_entries.length
        alert(n ? t(`Posted ${n} entries.`, `تم ترحيل ${n} قيدًا.`) : t('Nothing to post.', 'لا يوجد ما يُرحَّل.'))
        reload()
      }
    }
  }
  return (
    <>
      <PageHead title="Leases — عقود الإيجار" sub={t('Right-of-use asset and lease liability (lessee-side). Leases of 12 months or less are out of scope — post those as ordinary rent.',
                                                      'حق استخدام الأصل وعقود الإيجار (من جانب المستأجر). عقود الإيجار لمدة 12 شهرًا أو أقل خارج نطاق هذه المعالجة — رحّلها كإيجار عادي.')}
        actions={<>{can('assets.lease.run') && <button onClick={runAmort}>{t('Run lease amortization', 'تشغيل استهلاك عقود الإيجار')}</button>}{can('assets.lease.manage') && <button className="primary" onClick={() => setEdit({})}>{t('+ New lease', '+ عقد إيجار جديد')}</button>}</>} />
      <Tabs tabs={[['register', t('Register', 'السجل')], ['all', t('All leases', 'كل العقود')]]} value={tab} onChange={setTab} />
      {tab === 'register' && <div className="card">
        <div className="toolbar"><label className="row">{t('As of', 'بتاريخ')} <input type="date" value={asOf} onChange={(e) => setAsOf(e.target.value)} /></label></div>
        <DataTable rows={reg.data?.rows} empty={t('No running leases yet.', 'لا توجد عقود إيجار نشطة بعد.')}
          onRow={(r) => setEdit(all.data?.results.find((a: any) => a.id === r.id))} cols={[
          { key: 'code', title: t('Code', 'الرمز'), render: (r) => <span className="mono">{r.code}</span> },
          { key: 'name', title: t('Lease', 'العقد') }, { key: 'lessor', title: t('Lessor', 'المؤجّر') },
          { key: 'rou_net_book_value', title: t('ROU net book value', 'صافي قيمة حق الاستخدام'), num: true, render: (r) => money(r.rou_net_book_value) },
          { key: 'liability_outstanding', title: t('Liability outstanding', 'الالتزام المستحق'), num: true, render: (r) => money(r.liability_outstanding) },
          { key: 'liability_current_portion', title: t('Current portion (≤12m)', 'الجزء المتداول (≤12 شهرًا)'), num: true, render: (r) => money(r.liability_current_portion) },
          { key: 'state', title: t('State', 'الحالة'), render: (r) => <span className={`badge ${STATE_TONE[r.state]}`}>{stateLabel(r.state)}</span> }]} />
      </div>}
      {tab === 'all' && <div className="card"><DataTable rows={all.data?.results} onRow={setEdit} cols={[
        { key: 'code', title: t('Code', 'الرمز') }, { key: 'name', title: t('Lease', 'العقد') }, { key: 'lessor_name', title: t('Lessor', 'المؤجّر') },
        { key: 'category_name', title: t('Category', 'الفئة') }, { key: 'commencement_date', title: t('Commencement', 'تاريخ البدء'), render: (r) => fmtDate(r.commencement_date) },
        { key: 'liability_outstanding', title: t('Liability outstanding', 'الالتزام المستحق'), num: true, render: (r) => money(r.liability_outstanding) },
        { key: 'state', title: t('State', 'الحالة'), render: (r) => <span className={`badge ${STATE_TONE[r.state]}`}>{stateLabel(r.state)}</span> }]} /></div>}
      {edit && <LeaseForm initial={edit} onClose={() => setEdit(null)} onSaved={() => { setEdit(null); reload() }} />}
    </>
  )
}

function LeaseForm({ initial, onClose, onSaved }: any) {
  const { can } = useAuth()
  const { t } = useLang()
  const [f, setF] = useState<any>({ code: '', name: '', name_ar: '', lessor: null, category: null, cost_center: null,
    commencement_date: today(), lease_term_months: '24', payment_amount: '', payment_frequency_months: '1',
    discount_rate_annual_pct: '', initial_direct_costs: '0', payment_journal: null, notes: '', state: 'draft', ...initial })
  const sched = useFetch<any[]>(f.id && f.state !== 'draft' ? `/leases/${f.id}/schedule/` : null)
  const [term, setTerm] = useState(false)
  const [mod, setMod] = useState(false)
  const { run, busy } = useAction()
  const set = (k: string, v: any) => setF({ ...f, [k]: v })
  const draft = f.state === 'draft'
  const shortTerm = Number(f.lease_term_months) > 0 && Number(f.lease_term_months) <= 12
  const save = async () => {
    const { id, lessor_name, category_name, rou_net_book_value, liability_outstanding, state, ...b } = f
    void lessor_name; void category_name; void rou_net_book_value; void liability_outstanding; void state
    const r = await run(() => (id ? patch(`/leases/${id}/`, b) : post('/leases/', b)), t('Saved', 'تم الحفظ'))
    if (r) setF(r)
    return r
  }
  const confirm = async () => {
    const s = draft ? await save() : f
    if (!s) return
    const r = await run(() => post(`/leases/${s.id}/confirm/`), t('Lease commenced; schedule created', 'بدأ العقد؛ تم إنشاء الجدول'))
    if (r) onSaved()
  }
  return (
    <Modal wide title={f.id ? `${f.code} ${f.name}` : t('New lease', 'عقد إيجار جديد')} onClose={onClose}
      footer={<>{f.state === 'running' && can('assets.lease.modify') && <button onClick={() => setMod(true)}>{t('Modify', 'تعديل العقد')}</button>}
        {f.state === 'running' && can('assets.lease.terminate') && <button className="danger" onClick={() => setTerm(true)}>{t('Terminate', 'إنهاء العقد')}</button>}<span style={{ flex: 1 }} />
        {can('assets.lease.manage') && <button disabled={busy} onClick={async () => { if (await save()) onSaved() }}>{t('Save', 'حفظ')}</button>}
        {draft && can('assets.lease.manage') && <button className="primary" disabled={busy || shortTerm || !f.lessor || !f.category || !f.payment_amount || !f.discount_rate_annual_pct || !f.payment_journal} onClick={confirm}>{t('Confirm (commence lease)', 'تأكيد (بدء العقد)')}</button>}</>}>
      {shortTerm && <div className="alert warn">{t('Leases of 12 months or less are out of scope for right-of-use accounting — post this as an ordinary rent bill instead.',
                                                     'عقود الإيجار لمدة 12 شهرًا أو أقل خارج نطاق معالجة حق الاستخدام — رحّل هذا كإيجار عادي.')}</div>}
      <div className="grid form">
        <Field label={t('Code', 'الرمز')}><input className="mono" value={f.code} onChange={(e) => set('code', e.target.value)} disabled={!draft} /></Field>
        <Field label={t('Name', 'الاسم')}><input value={f.name} onChange={(e) => set('name', e.target.value)} disabled={!draft} /></Field>
        <Field label="الاسم بالعربية"><input dir="rtl" value={f.name_ar} onChange={(e) => set('name_ar', e.target.value)} disabled={!draft} /></Field>
        <Field label={t('Lessor', 'المؤجّر')}><PartnerSelect kind="vendor" value={f.lessor} onChange={(v) => set('lessor', v)} disabled={!draft} /></Field>
        <Field label={t('Category', 'الفئة')}><SimpleSelect allowEmpty={false} path="/lease-categories/" labelOf={(c: any) => c.name} value={f.category} onChange={(v) => set('category', v)} disabled={!draft} /></Field>
        <Field label={t('Cost center', 'مركز التكلفة')}><CostCenterSelect value={f.cost_center} onChange={(v) => set('cost_center', v)} /></Field>
        <Field label={t('Commencement date', 'تاريخ البدء')}><input type="date" value={f.commencement_date} onChange={(e) => set('commencement_date', e.target.value)} disabled={!draft} /></Field>
        <Field label={t('Lease term (months)', 'مدة العقد (أشهر)')} hint={t('More than 12', 'أكثر من 12')}><input className="num" value={f.lease_term_months} onChange={(e) => set('lease_term_months', e.target.value)} disabled={!draft} /></Field>
        <Field label={t('Payment amount (per period)', 'مبلغ الدفعة (لكل فترة)')}><input className="num" value={f.payment_amount} onChange={(e) => set('payment_amount', e.target.value)} disabled={!draft} /></Field>
        <Field label={t('Payment frequency (months)', 'تكرار الدفع (أشهر)')}><input className="num" value={f.payment_frequency_months} onChange={(e) => set('payment_frequency_months', e.target.value)} disabled={!draft} /></Field>
        <Field label={t('Discount rate, annual %', 'معدل الخصم السنوي %')} hint={t('Incremental borrowing rate — your judgment call', 'معدل الاقتراض الإضافي — تقديرك')}><input className="num" value={f.discount_rate_annual_pct} onChange={(e) => set('discount_rate_annual_pct', e.target.value)} disabled={!draft} /></Field>
        <Field label={t('Initial direct costs', 'التكاليف المباشرة الأولية')}><input className="num" value={f.initial_direct_costs} onChange={(e) => set('initial_direct_costs', e.target.value)} disabled={!draft} /></Field>
        <Field label={t('Payment journal', 'دفتر الدفع')} hint={t('Bank or cash', 'بنك أو خزينة')}><SimpleSelect allowEmpty={false} path="/journals/" labelOf={(j: any) => `${j.code} ${j.name}`} filter={(j: any) => ['bank', 'cash'].includes(j.type)} value={f.payment_journal} onChange={(v) => set('payment_journal', v)} disabled={!draft} /></Field>
      </div>
      {!draft && <div className="grid form" style={{ marginTop: 10 }}>
        <Field label={t('ROU asset cost', 'تكلفة حق الاستخدام')}><input className="num" value={money(f.rou_asset_cost)} disabled /></Field>
        <Field label={t('Liability opening', 'الالتزام الافتتاحي')}><input className="num" value={money(f.liability_opening)} disabled /></Field>
      </div>}
      <Field label={t('Notes', 'ملاحظات')}><textarea rows={2} value={f.notes} onChange={(e) => set('notes', e.target.value)} /></Field>
      {sched.data && <div className="card" style={{ marginTop: 10 }}>
        <div className="card-head"><h3>{t('Lease schedule', 'جدول العقد')}</h3>
          <span className="muted">{t('ROU NBV', 'صافي حق الاستخدام')} {money(f.rou_net_book_value)} · {t('Liability', 'الالتزام')} {money(f.liability_outstanding)}</span></div>
        <div style={{ maxHeight: 300, overflow: 'auto' }}>
          <DataTable rows={sched.data} cols={[
            { key: 'date', title: t('Period', 'الفترة'), render: (l: any) => fmtDate(l.date) },
            { key: 'payment_amount', title: t('Payment', 'الدفعة'), num: true, render: (l: any) => money(l.payment_amount) },
            { key: 'interest_amount', title: t('Interest', 'الفائدة'), num: true, render: (l: any) => money(l.interest_amount) },
            { key: 'principal_amount', title: t('Principal', 'الأصل'), num: true, render: (l: any) => money(l.principal_amount) },
            { key: 'liability_balance_after', title: t('Balance after', 'الرصيد بعدها'), num: true, render: (l: any) => money(l.liability_balance_after) },
            { key: 'rou_amortization_amount', title: t('ROU amortization', 'استهلاك حق الاستخدام'), num: true, render: (l: any) => money(l.rou_amortization_amount) },
            { key: 'status', title: t('Status', 'الحالة'), render: (l: any) => <>
              {l.posted_liability ? <span className="badge ok">{l.liability_entry_number}</span> : <span className="badge">{t('planned', 'مخطَّط')}</span>}{' '}
              {l.posted_rou ? <span className="badge ok">{l.rou_entry_number}</span> : <span className="badge">{t('planned', 'مخطَّط')}</span>}
            </> }]} />
        </div>
      </div>}
      {term && <TerminateDialog lease={f} onClose={() => setTerm(false)} onDone={() => { setTerm(false); onSaved() }} />}
      {mod && <ModifyDialog lease={f} onClose={() => setMod(false)} onDone={() => { setMod(false); onSaved() }} />}
    </Modal>
  )
}

function ModifyDialog({ lease, onClose, onDone }: any) {
  const { t } = useLang()
  const [f, setF] = useState<any>({ date: today(), new_remaining_months: '', new_discount_rate_annual_pct: '',
    new_payment_amount: '', reason: '' })
  const { run, busy } = useAction()
  const modifyNow = async () => {
    if (await run(() => post(`/leases/${lease.id}/modify/`, f), t('Lease modified', 'تم تعديل العقد'))) onDone()
  }
  return (
    <Modal title={t(`Modify ${lease.code}`, `تعديل ${lease.code}`)} onClose={onClose}
      footer={<button className="primary" disabled={busy || !f.new_remaining_months} onClick={modifyNow}>{t('Post modification', 'ترحيل التعديل')}</button>}>
      <div className="alert info">{t('Amortization is posted up to the effective date first, then the liability is remeasured at the new terms. The ROU asset absorbs the same remeasurement, capped at zero — any excess is a gain.',
                                      'يُرحَّل الاستهلاك حتى تاريخ النفاذ أولًا، ثم يُعاد قياس الالتزام بالشروط الجديدة. يتحمّل أصل حق الاستخدام نفس إعادة القياس، بحد أدنى صفر — أي زيادة تُسجَّل كربح.')}</div>
      <Field label={t('Effective date', 'تاريخ النفاذ')}><input type="date" value={f.date} onChange={(e) => setF({ ...f, date: e.target.value })} /></Field>
      <Field label={t('New remaining term (months)', 'المدة المتبقية الجديدة (أشهر)')} hint={t('From the effective date', 'من تاريخ النفاذ')}>
        <input className="num" value={f.new_remaining_months} onChange={(e) => setF({ ...f, new_remaining_months: e.target.value })} /></Field>
      <Field label={t('New discount rate, annual % (blank = unchanged)', 'معدل الخصم السنوي الجديد % (اتركه خاليًا = بلا تغيير)')}>
        <input className="num" value={f.new_discount_rate_annual_pct} onChange={(e) => setF({ ...f, new_discount_rate_annual_pct: e.target.value })} /></Field>
      <Field label={t('New payment amount (blank = unchanged)', 'مبلغ الدفعة الجديد (اتركه خاليًا = بلا تغيير)')}>
        <input className="num" value={f.new_payment_amount} onChange={(e) => setF({ ...f, new_payment_amount: e.target.value })} /></Field>
      <Field label={t('Reason', 'السبب')}><input value={f.reason} onChange={(e) => setF({ ...f, reason: e.target.value })} /></Field>
    </Modal>
  )
}

function TerminateDialog({ lease, onClose, onDone }: any) {
  const { t } = useLang()
  const [f, setF] = useState<any>({ date: today(), penalty: '0', penalty_account: null, reason: '' })
  const { run, busy } = useAction()
  const terminateNow = async () => {
    if (await run(() => post(`/leases/${lease.id}/terminate/`, f), t('Lease terminated', 'تم إنهاء العقد'))) onDone()
  }
  return (
    <Modal title={t(`Terminate ${lease.code}`, `إنهاء ${lease.code}`)} onClose={onClose}
      footer={<button className="primary danger" disabled={busy} onClick={terminateNow}>{t('Post termination', 'ترحيل الإنهاء')}</button>}>
      <div className="alert info">{t('Amortization is posted up to the termination date first. Gain or loss = liability outstanding − ROU net book value − penalty.',
                                      'يُرحَّل الاستهلاك حتى تاريخ الإنهاء أولًا. الربح أو الخسارة = الالتزام المستحق − صافي قيمة حق الاستخدام − الغرامة.')}</div>
      <Field label={t('Termination date', 'تاريخ الإنهاء')}><input type="date" value={f.date} onChange={(e) => setF({ ...f, date: e.target.value })} /></Field>
      <Field label={t('Penalty paid to lessor (0 = none)', 'الغرامة المدفوعة للمؤجّر (0 = لا يوجد)')}><input className="num" value={f.penalty} onChange={(e) => setF({ ...f, penalty: e.target.value })} /></Field>
      {num(f.penalty) > 0 && <Field label={t('Penalty paid from', 'الغرامة مدفوعة من')}><AccountSelect value={f.penalty_account} onChange={(v) => setF({ ...f, penalty_account: v })} filter={(a: any) => ['bank', 'cash', 'current_asset'].includes(a.account_type)} /></Field>}
      <Field label={t('Reason', 'السبب')}><input value={f.reason} onChange={(e) => setF({ ...f, reason: e.target.value })} /></Field>
    </Modal>
  )
}
