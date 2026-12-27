import { useState } from 'react'
import { CompanySelect, CurrencySelect, SimpleSelect, WhtSelect } from '../components/pickers'
import { DataTable, Field, Modal, PageHead, StateBadge, useAction } from '../components/ui'
import { patch, post } from '../lib/api'
import { useAuth } from '../lib/auth'
import { fmtDate, money } from '../lib/format'
import { invalidateOptions, useFetch } from '../lib/hooks'
import { useLang } from '../lib/i18n'

const BANK_CHANGE_REASONS: [string, string, string][] = [
  ['vendor_requested', 'Vendor/customer requested the change', 'طلب المورد/العميل التغيير'],
  ['bank_migration', 'Bank migration / account consolidation', 'ترحيل بنكي / دمج حسابات'],
  ['correction', 'Correcting a data-entry error', 'تصحيح خطأ إدخال بيانات'],
  ['new_vendor_setup', 'Initial setup for a new vendor/customer', 'إعداد أولي لمورد/عميل جديد'],
  ['other', 'Other (explain below)', 'أخرى (اشرح أدناه)'],
]

export default function Partners({ kind }: { kind: 'customer' | 'vendor' }) {
  const { can } = useAuth()
  const { t } = useLang()
  const [search, setSearch] = useState('')
  const { data, error, reload } = useFetch<any>('/partners/', { [`is_${kind}`]: true, search, page_size: 200 })
  const [edit, setEdit] = useState<any>(null)
  const [stmt, setStmt] = useState<any>(null)
  return (
    <>
      <PageHead title={kind === 'customer' ? t('Customers', 'العملاء') : t('Vendors', 'الموردون')} actions={can('partners.partner.manage') && <button className="primary" onClick={() => setEdit({ [`is_${kind}`]: true })}>{kind === 'customer' ? t('+ New customer', '+ عميل جديد') : t('+ New vendor', '+ مورد جديد')}</button>} />
      {error && <div className="alert bad">{error}</div>}
      <div className="card">
        <div className="toolbar"><input placeholder={t('Search code, name, email, tax no…', 'ابحث بالرمز، الاسم، البريد الإلكتروني، الرقم الضريبي…')} value={search} onChange={(e) => setSearch(e.target.value)} /></div>
        <DataTable rows={data?.results} onRow={setEdit} cols={[
          { key: 'code', title: t('Code', 'الرمز'), render: (r) => <span className="mono">{r.code}</span> },
          { key: 'name', title: t('Name', 'الاسم'), render: (r) => <>{r.name} {r.on_hold && <span className="badge bad">{t('On hold', 'موقوف')}</span>} {!r.active && <span className="badge">{t('Inactive', 'غير نشط')}</span>}</> },
          { key: 'tax_number', title: t('Tax no.', 'الرقم الضريبي') }, { key: 'email', title: t('Email', 'البريد الإلكتروني') }, { key: 'country', title: t('Country', 'الدولة') },
          ...(kind === 'customer' ? [{ key: 'credit_limit', title: t('Credit limit', 'حد الائتمان'), num: true, render: (r: any) => r.credit_check ? money(r.credit_limit) : <span className="muted">{t('no check', 'بدون فحص')}</span> }] : []),
          { key: 's', title: '', render: (r) => <button className="sm ghost" onClick={(e) => { e.stopPropagation(); setStmt(r) }}>{t('Statement', 'كشف حساب')}</button> },
        ]} />
      </div>
      {edit && <PartnerForm initial={edit} onClose={() => setEdit(null)} onSaved={() => { setEdit(null); invalidateOptions(); reload() }} />}
      {stmt && <Statement partner={stmt} onClose={() => setStmt(null)} />}
    </>
  )
}

function PartnerForm({ initial, onClose, onSaved }: any) {
  const { can } = useAuth()
  const { t } = useLang()
  const [f, setF] = useState<any>({ code: '', name: '', name_ar: '', is_customer: false, is_vendor: false, tax_number: '', email: '', phone: '', address: '', country: 'EG', currency: null, payment_term: null, credit_limit: '0', credit_check: false, on_hold: false, notes: '', active: true, withholding_tax: null, eta_receiver_type: 'B', national_id: '', governate: '', region_city: '', street: '', building_number: '', postal_code: '', is_intercompany: false, linked_company: null, is_related_party: false, related_party_note: '', ...initial })
  const { run, busy } = useAction()
  const set = (k: string, v: any) => setF({ ...f, [k]: v })
  const ro = !can('partners.partner.manage')
  const credit = can('partners.credit_limit.manage')
  const save = async () => { const { id, ...b } = f; const r = await run(() => (id ? patch(`/partners/${id}/`, b) : post('/partners/', b)), t('Saved', 'تم الحفظ')); if (r) onSaved() }
  return (
    <Modal title={f.id ? f.name : t('New partner', 'طرف جديد')} onClose={onClose} footer={!ro && <><button onClick={onClose}>{t('Cancel', 'إلغاء')}</button><button className="primary" disabled={busy} onClick={save}>{t('Save', 'حفظ')}</button></>}>
      <div className="grid form">
        <Field label={t('Code', 'الرمز')}><input className="mono" value={f.code} onChange={(e) => set('code', e.target.value)} disabled={ro} /></Field>
        <Field label={t('Tax / VAT number', 'الرقم الضريبي / ضريبة القيمة المضافة')}><input value={f.tax_number} onChange={(e) => set('tax_number', e.target.value)} disabled={ro} /></Field>
      </div>
      <Field label={t('Name', 'الاسم')}><input value={f.name} onChange={(e) => set('name', e.target.value)} disabled={ro} /></Field>
      <Field label="الاسم بالعربية"><input dir="rtl" value={f.name_ar} onChange={(e) => set('name_ar', e.target.value)} disabled={ro} /></Field>
      <div className="row"><label className="check"><input type="checkbox" checked={f.is_customer} onChange={(e) => set('is_customer', e.target.checked)} disabled={ro} />{t('Customer', 'عميل')}</label>
        <label className="check"><input type="checkbox" checked={f.is_vendor} onChange={(e) => set('is_vendor', e.target.checked)} disabled={ro} />{t('Vendor', 'مورد')}</label>
        <label className="check"><input type="checkbox" checked={f.active} onChange={(e) => set('active', e.target.checked)} disabled={ro} />{t('Active', 'نشط')}</label></div>
      <div className="grid form">
        <Field label={t('Email', 'البريد الإلكتروني')}><input value={f.email} onChange={(e) => set('email', e.target.value)} disabled={ro} /></Field>
        <Field label={t('Phone', 'الهاتف')}><input value={f.phone} onChange={(e) => set('phone', e.target.value)} disabled={ro} /></Field>
        <Field label={t('Country (ISO)', 'الدولة (ISO)')}><input maxLength={2} value={f.country} onChange={(e) => set('country', e.target.value.toUpperCase())} disabled={ro} /></Field>
        <Field label={t('Default currency', 'العملة الافتراضية')}><CurrencySelect allowEmpty value={f.currency} onChange={(v) => set('currency', v)} disabled={ro} /></Field>
        <Field label={t('Payment terms', 'شروط الدفع')}><SimpleSelect path="/payment-terms/" labelOf={(x) => x.name} value={f.payment_term} onChange={(v) => set('payment_term', v)} disabled={ro} /></Field>
      </div>
      <Field label={t('Address', 'العنوان')}><textarea rows={2} value={f.address} onChange={(e) => set('address', e.target.value)} disabled={ro} /></Field>
      <div className="card card-body stack" style={{ gap: 10 }}>
        <h3>{t('Egyptian tax & e-invoicing', 'الضرائب المصرية والفاتورة الإلكترونية')}</h3>
        <div className="grid form">
          <Field label={f.is_vendor && !f.is_customer ? t('Withholding we deduct (خصم وإضافة)', 'الخصم والإضافة الذي نستقطعه') : t('Withholding deducted by this customer', 'الخصم والإضافة الذي يستقطعه هذا العميل')}><WhtSelect scope={f.is_vendor && !f.is_customer ? 'purchase' : 'sale'} value={f.withholding_tax} onChange={(v) => set('withholding_tax', v)} disabled={ro} /></Field>
          <Field label={t('ETA receiver type', 'نوع المستلم لدى مصلحة الضرائب')}><select value={f.eta_receiver_type} onChange={(e) => set('eta_receiver_type', e.target.value)} disabled={ro}><option value="B">{t('B — Business (tax reg. no.)', 'B — شركة (الرقم الضريبي)')}</option><option value="P">{t('P — Individual (national ID)', 'P — فرد (الرقم القومي)')}</option><option value="F">{t('F — Foreign', 'F — أجنبي')}</option></select></Field>
          {f.eta_receiver_type === 'P' && <Field label={t('National ID (14 digits)', 'الرقم القومي (14 رقمًا)')}><input value={f.national_id} onChange={(e) => set('national_id', e.target.value)} disabled={ro} /></Field>}
          <Field label={t('Governorate', 'المحافظة')}><input value={f.governate} onChange={(e) => set('governate', e.target.value)} disabled={ro} /></Field>
          <Field label={t('City / region', 'المدينة / المنطقة')}><input value={f.region_city} onChange={(e) => set('region_city', e.target.value)} disabled={ro} /></Field>
          <Field label={t('Street', 'الشارع')}><input value={f.street} onChange={(e) => set('street', e.target.value)} disabled={ro} /></Field>
          <Field label={t('Building no.', 'رقم المبنى')}><input value={f.building_number} onChange={(e) => set('building_number', e.target.value)} disabled={ro} /></Field>
          <Field label={t('Postal code', 'الرمز البريدي')}><input value={f.postal_code} onChange={(e) => set('postal_code', e.target.value)} disabled={ro} /></Field>
        </div>
      </div>
      <div className="card card-body stack" style={{ gap: 10 }}>
        <h3>{t('Credit control', 'ضبط الائتمان')} {!credit && <span className="muted" style={{ fontWeight: 400 }}>{t('(requires credit-limit permission)', '(يتطلب صلاحية حد الائتمان)')}</span>}</h3>
        <div className="grid form">
          <Field label={t('Credit limit (base currency)', 'حد الائتمان (بالعملة الأساسية)')}><input className="num" value={f.credit_limit} onChange={(e) => set('credit_limit', e.target.value)} disabled={!credit} /></Field>
        </div>
        <label className="check"><input type="checkbox" checked={f.credit_check} onChange={(e) => set('credit_check', e.target.checked)} disabled={!credit} />{t('Block sales orders above the credit limit', 'حظر أوامر البيع التي تتجاوز حد الائتمان')}</label>
        <label className="check"><input type="checkbox" checked={f.on_hold} onChange={(e) => set('on_hold', e.target.checked)} disabled={!credit} />{t('On hold (no new orders)', 'موقوف (بدون أوامر جديدة)')}</label>
      </div>
      <div className="card card-body stack" style={{ gap: 10 }}>
        <h3>{t('Intercompany & related party', 'بين الشركات والأطراف ذات العلاقة')}</h3>
        <label className="check"><input type="checkbox" checked={f.is_intercompany} onChange={(e) => set('is_intercompany', e.target.checked)} disabled={ro} />{t('This partner is another company in our group', 'هذا الطرف هو شركة أخرى في مجموعتنا')}</label>
        {f.is_intercompany && <Field label={t('Linked company', 'الشركة المرتبطة')} hint={t('Transactions against this partner post as ordinary sales/purchases -- see the Intercompany reconciliation report for matching the two sides; nothing is eliminated automatically.',
                                                                                                'تُرحَّل المعاملات مع هذا الطرف كمبيعات/مشتريات عادية -- راجع تقرير التسوية بين الشركات لمطابقة الجانبين؛ لا يُحذف أي شيء تلقائيًا.')}>
          <CompanySelect value={f.linked_company} onChange={(v) => set('linked_company', v)} disabled={ro} />
        </Field>}
        <label className="check"><input type="checkbox" checked={f.is_related_party} onChange={(e) => set('is_related_party', e.target.checked)} disabled={ro} />{t('Related party (shareholder, director, or other related individual/company outside the group)', 'طرف ذو علاقة (مساهم، مدير، أو فرد/شركة أخرى ذات علاقة خارج المجموعة)')}</label>
        {f.is_related_party && <Field label={t('Relationship', 'طبيعة العلاقة')} hint={t('e.g. "Shareholder", "Director" -- shown on the related-party disclosure report.', 'مثال: "مساهم"، "مدير" -- يظهر في تقرير الإفصاح عن الأطراف ذات العلاقة.')}>
          <input value={f.related_party_note} onChange={(e) => set('related_party_note', e.target.value)} disabled={ro} />
        </Field>}
      </div>
      {f.id && <BankChangePanel partner={f} />}
    </Modal>
  )
}

/** Bank details are read-only here by design (see PartnerSerializer) -- the only way to change them
 * is this maker-checker + independent-callback-verification workflow (item #34): request (maker) ->
 * apps.approvals generic decide() (checker, see the Approvals inbox) -> verify (independent phone
 * callback, cannot be the requester) -> apply (copies the proposed values onto the partner, cannot
 * be the requester's own unverified request). */
function BankChangePanel({ partner }: { partner: any }) {
  const { can } = useAuth()
  const { t } = useLang()
  const { data, reload } = useFetch<any>('/partner-bank-change-requests/', { partner: partner.id, page_size: 50 })
  const [showNew, setShowNew] = useState(false)
  const [verifyReq, setVerifyReq] = useState<any>(null)
  const { run, busy } = useAction()
  const apply = async (req: any) => {
    if (!window.confirm(t(`Apply the verified bank details to ${partner.name}? This overwrites the bank details currently on file.`, `تطبيق بيانات البنك الموثَّقة على ${partner.name}؟ هذا يستبدل بيانات البنك الحالية المسجَّلة.`))) return
    const r = await run(() => post(`/partner-bank-change-requests/${req.id}/apply/`, {}), t('Bank details updated', 'تم تحديث بيانات البنك'))
    if (r) reload()
  }
  return (
    <div className="card card-body stack" style={{ gap: 10 }}>
      <h3>{t('Bank details', 'بيانات البنك')} <span className="muted" style={{ fontWeight: 400 }}>{t('(maker-checker + independent callback verification required to change)', '(يتطلب التغيير إعداد ومراجعة + توثيق هاتفي مستقل)')}</span></h3>
      <div className="grid form">
        <Field label={t('Bank name', 'اسم البنك')}><input value={partner.bank_name || ''} disabled /></Field>
        <Field label={t('Bank country', 'دولة البنك')}><input value={partner.bank_country || ''} disabled /></Field>
        <Field label="IBAN"><input className="mono" value={partner.iban || ''} disabled /></Field>
        <Field label={t('Account number', 'رقم الحساب')}><input className="mono" value={partner.bank_account_number || ''} disabled /></Field>
        <Field label="SWIFT/BIC"><input className="mono" value={partner.swift_bic || ''} disabled /></Field>
      </div>
      {can('partners.partner.manage') && <button type="button" className="sm" disabled={busy} onClick={() => setShowNew(true)}>{t('Request bank change', 'طلب تغيير بيانات البنك')}</button>}
      {data?.results?.length > 0 && <DataTable rows={data.results} empty={t('No bank-change requests yet.', 'لا توجد طلبات تغيير بيانات بنك بعد.')} cols={[
        { key: 'created_at', title: t('Requested', 'تاريخ الطلب'), render: (r: any) => fmtDate(r.created_at) },
        { key: 'reason_code', title: t('Reason', 'السبب'), render: (r: any) => t(BANK_CHANGE_REASONS.find(([k]) => k === r.reason_code)?.[1] || r.reason_code, BANK_CHANGE_REASONS.find(([k]) => k === r.reason_code)?.[2] || r.reason_code) },
        { key: 'state', title: t('Status', 'الحالة'), render: (r: any) => <StateBadge state={r.state} /> },
        { key: 'verification', title: t('Verified', 'موثَّق'), render: (r: any) => r.verification ? t(`Yes, ${fmtDate(r.verification.verified_at)}`, `نعم، ${fmtDate(r.verification.verified_at)}`) : '—' },
        { key: 'a', title: '', render: (r: any) => <span className="row" style={{ gap: 6 }}>
          {r.state === 'approved' && !r.verification && can('partners.bank_change.verify') &&
            <button type="button" className="sm" onClick={() => setVerifyReq(r)}>{t('Verify', 'توثيق')}</button>}
          {r.state === 'approved' && r.verification && can('partners.partner.manage') &&
            <button type="button" className="sm primary" disabled={busy} onClick={() => apply(r)}>{t('Apply', 'تطبيق')}</button>}
        </span> },
      ]} />}
      {showNew && <NewBankChangeForm partner={partner} onClose={() => setShowNew(false)} onSaved={() => { setShowNew(false); reload() }} />}
      {verifyReq && <VerifyBankChangeForm req={verifyReq} onClose={() => setVerifyReq(null)} onSaved={() => { setVerifyReq(null); reload() }} />}
    </div>
  )
}

function NewBankChangeForm({ partner, onClose, onSaved }: any) {
  const { t } = useLang()
  const [f, setF] = useState<any>({ bank_name: '', bank_account_number: '', iban: '', swift_bic: '',
    bank_country: partner.bank_country || partner.country || '', reason_code: '', reason: '' })
  const { run, busy } = useAction()
  const set = (k: string, v: any) => setF({ ...f, [k]: v })
  const save = async () => {
    const r = await run(() => post('/partner-bank-change-requests/', { partner: partner.id, ...f }),
      t('Bank-change request submitted for approval', 'تم إرسال طلب تغيير بيانات البنك للاعتماد'))
    if (r) onSaved()
  }
  return (
    <Modal title={t(`Request bank change — ${partner.name}`, `طلب تغيير بيانات البنك — ${partner.name}`)} onClose={onClose} footer={<>
      <button onClick={onClose}>{t('Cancel', 'إلغاء')}</button>
      <button className="primary" disabled={busy || !f.reason_code} onClick={save}>{t('Submit for approval', 'إرسال للاعتماد')}</button>
    </>}>
      <div className="alert info">{t('This goes to maker-checker approval (see the Approvals inbox), then needs an independent phone-callback verification -- neither the approver nor the verifier can be the person who submitted this request -- before the partner\'s bank details on file actually change.',
                                      'يخضع هذا لاعتماد إعداد ومراجعة (راجع صندوق الموافقات)، ثم يحتاج إلى توثيق هاتفي مستقل -- لا يمكن أن يكون المعتمِد أو المُوثِّق هو من قدَّم هذا الطلب -- قبل أن تتغير بيانات بنك الطرف المسجَّلة فعليًا.')}</div>
      <div className="grid form">
        <Field label={t('Bank name', 'اسم البنك')}><input value={f.bank_name} onChange={(e) => set('bank_name', e.target.value)} /></Field>
        <Field label={t('Bank country (ISO)', 'دولة البنك (ISO)')}><input maxLength={2} value={f.bank_country} onChange={(e) => set('bank_country', e.target.value.toUpperCase())} /></Field>
        <Field label="IBAN"><input className="mono" value={f.iban} onChange={(e) => set('iban', e.target.value)} /></Field>
        <Field label={t('Account number', 'رقم الحساب')}><input className="mono" value={f.bank_account_number} onChange={(e) => set('bank_account_number', e.target.value)} /></Field>
        <Field label="SWIFT/BIC"><input className="mono" value={f.swift_bic} onChange={(e) => set('swift_bic', e.target.value)} /></Field>
      </div>
      <Field label={t('Reason', 'السبب')}>
        <select value={f.reason_code} onChange={(e) => set('reason_code', e.target.value)}>
          <option value="">{t('Choose a reason…', 'اختر سببًا…')}</option>
          {BANK_CHANGE_REASONS.map(([k, en, ar]) => <option key={k} value={k}>{t(en, ar)}</option>)}
        </select>
      </Field>
      {f.reason_code === 'other' && <Field label={t('Explain', 'اشرح')}><textarea rows={2} value={f.reason} onChange={(e) => set('reason', e.target.value)} /></Field>}
    </Modal>
  )
}

function VerifyBankChangeForm({ req, onClose, onSaved }: any) {
  const { t } = useLang()
  const [phone, setPhone] = useState('')
  const [notes, setNotes] = useState('')
  const { run, busy } = useAction()
  const save = async () => {
    const r = await run(() => post(`/partner-bank-change-requests/${req.id}/verify/`, { phone_called: phone, notes }), t('Verified', 'تم التوثيق'))
    if (r) onSaved()
  }
  return (
    <Modal title={t('Verify bank-detail change', 'توثيق تغيير بيانات البنك')} onClose={onClose} footer={<>
      <button onClick={onClose}>{t('Cancel', 'إلغاء')}</button>
      <button className="primary" disabled={busy || !phone.trim()} onClick={save}>{t('Confirm verified', 'تأكيد التوثيق')}</button>
    </>}>
      <div className="alert warn">{t('Call the partner back on a number already on file or from a known prior contact -- never a number given in this request -- and confirm the new bank details before verifying.',
                                       'اتصل بالطرف على رقم مسجَّل مسبقًا أو من جهة اتصال سابقة معروفة -- وليس أبدًا رقمًا ورد في هذا الطلب -- وأكّد بيانات البنك الجديدة قبل التوثيق.')}</div>
      <Field label={t('Phone number called', 'رقم الهاتف المتصَل به')}><input value={phone} onChange={(e) => setPhone(e.target.value)} placeholder="+20 1xx xxx xxxx" /></Field>
      <Field label={t('Notes', 'ملاحظات')}><textarea rows={2} value={notes} onChange={(e) => setNotes(e.target.value)} /></Field>
    </Modal>
  )
}

function Statement({ partner, onClose }: any) {
  const { t } = useLang()
  const { can } = useAuth()
  const { data } = useFetch<any>(`/partners/${partner.id}/statement/`)
  const [email, setEmail] = useState(false)
  return (
    <Modal wide title={t(`Statement — ${partner.name}`, `كشف حساب — ${partner.name}`)} onClose={onClose}
      footer={can('partners.statement.email') && <button onClick={() => setEmail(true)}>{t('Email statement', 'إرسال كشف الحساب بالبريد الإلكتروني')}</button>}>
      {data && <>
        <div className="row"><span>{t('Opening balance', 'الرصيد الافتتاحي')} <b>{money(data.opening_balance)}</b></span><span style={{ flex: 1 }} /><span>{t('Closing balance', 'الرصيد الختامي')} <b>{money(data.closing_balance)}</b></span></div>
        <DataTable rows={data.rows} cols={[{ key: 'date', title: t('Date', 'التاريخ'), render: (r) => fmtDate(r.date) }, { key: 'number', title: t('Entry', 'القيد') }, { key: 'description', title: t('Description', 'الوصف') }, { key: 'due_date', title: t('Due', 'الاستحقاق'), render: (r) => fmtDate(r.due_date) },
          { key: 'debit', title: t('Debit', 'مدين'), num: true, render: (r) => money(r.debit) }, { key: 'credit', title: t('Credit', 'دائن'), num: true, render: (r) => money(r.credit) }, { key: 'balance', title: t('Balance', 'الرصيد'), num: true, render: (r) => money(r.balance) }]} />
        <div className="muted">{data.note}</div>
      </>}
      {email && <SendStatementEmailDialog partner={partner} onClose={() => setEmail(false)} />}
    </Modal>
  )
}

function SendStatementEmailDialog({ partner, onClose }: any) {
  const { t } = useLang()
  const [f, setF] = useState({ to: '', cc: '', subject: '', message: '' })
  const { run, busy } = useAction()
  const go = async () => {
    const list = (s: string) => s.split(',').map((x) => x.trim()).filter(Boolean)
    const payload: any = { message: f.message }
    if (f.to.trim()) payload.to = list(f.to)
    if (f.cc.trim()) payload.cc = list(f.cc)
    if (f.subject.trim()) payload.subject = f.subject
    const r = await run(() => post(`/partners/${partner.id}/email-statement/`, payload), t('Queued for sending', 'في طابور الإرسال'))
    if (r) onClose()
  }
  return (
    <Modal title={t(`Email statement — ${partner.name}`, `إرسال كشف الحساب — ${partner.name}`)} onClose={onClose}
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
