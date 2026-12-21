import { useEffect, useRef, useState } from 'react'
import { DataTable, Field, Modal, PageHead, StateBadge, Tabs, useAction } from '../components/ui'
import { get, patch, post } from '../lib/api'
import { useAuth } from '../lib/auth'
import { fmtDate, money } from '../lib/format'
import { useFetch } from '../lib/hooks'
import { useLang } from '../lib/i18n'

const TONE: Record<string, string> = { valid: 'ok', submitted: 'info', pending: 'warn', invalid: 'bad', rejected: 'bad', failed: 'bad', cancel_requested: 'warn', cancelled: '' }
const STATE_AR: Record<string, string> = { valid: 'سارية', submitted: 'مُرسلة', pending: 'معلّقة', invalid: 'غير سارية', rejected: 'مرفوضة', failed: 'فشلت', cancel_requested: 'طلب إلغاء', cancelled: 'ملغاة' }
const DOC_TYPE_AR: Record<string, string> = { I: 'فاتورة', C: 'إشعار دائن', D: 'إشعار مدين' }

export default function Eta() {
  const { can } = useAuth()
  const { t, lang } = useLang()
  const [tab, setTab] = useState('docs')
  const [state, setState] = useState('')
  const docs = useFetch<any>('/eta-documents/', { state, page_size: 200 })
  const docsError = docs.error
  const received = useFetch<any[]>(tab === 'received' ? '/eta-documents/received/' : null)
  const [view, setView] = useState<any>(null)
  const { run, busy } = useAction()
  return (
    <>
      <PageHead title="E-Invoicing — منظومة الفاتورة الإلكترونية" sub={t('Customer invoices, credit and debit notes are signed and submitted to the Egyptian Tax Authority when posted.',
                                                                         'تُوقَّع فواتير العملاء وإشعارات الدائن والمدين وتُرسَل إلى مصلحة الضرائب المصرية عند ترحيلها.')}
        actions={can('einvoice.document.submit') && <button className="primary" disabled={busy} onClick={async () => { const r = await run(() => post('/eta-documents/submit-pending/')); if (r) { alert(t(`Submitted ${r.submitted}, refreshed ${r.refreshed}`, `تم إرسال ${r.submitted}، وتحديث ${r.refreshed}`)); docs.reload() } }}>{t('Submit pending & refresh', 'إرسال المعلّق وتحديث')}</button>} />
      {docsError && <div className="alert bad">{docsError}</div>}
      <Tabs tabs={[['docs', t('Submissions', 'المرسلة')], ['received', t('Received from vendors', 'مستلمة من الموردين')], ...(can('einvoice.settings.manage') ? [['settings', t('Connection settings', 'إعدادات الاتصال')] as [string, string]] : [])]} value={tab} onChange={setTab} />
      {tab === 'docs' && <div className="card">
        <div className="toolbar"><select value={state} onChange={(e) => setState(e.target.value)}><option value="">{t('All states', 'كل الحالات')}</option>{Object.keys(TONE).map((s) => <option key={s} value={s}>{lang === 'ar' ? STATE_AR[s] : s.replace('_', ' ')}</option>)}</select></div>
        <DataTable rows={docs.data?.results} onRow={setView} empty={t('No e-invoices yet. Enable ETA in settings, then post customer invoices.', 'لا توجد فواتير إلكترونية بعد. فعّل منظومة الفاتورة الإلكترونية في الإعدادات، ثم رحّل فواتير العملاء.')} cols={[
          { key: 'invoice_number', title: t('Document', 'المستند'), render: (d) => <span className="mono">{d.invoice_number}</span> }, { key: 'document_type', title: t('Type', 'النوع'), render: (d) => lang === 'ar' ? DOC_TYPE_AR[d.document_type] : ({ I: 'Invoice', C: 'Credit note', D: 'Debit note' } as any)[d.document_type] },
          { key: 'partner', title: t('Receiver', 'المستلم') }, { key: 'date', title: t('Date', 'التاريخ'), render: (d) => fmtDate(d.date) }, { key: 'total', title: t('Total', 'الإجمالي'), num: true, render: (d) => money(d.total) },
          { key: 'state', title: t('ETA status', 'حالة مصلحة الضرائب'), render: (d) => <span className={`badge ${TONE[d.state]}`}>{lang === 'ar' ? STATE_AR[d.state] : d.state.replace('_', ' ')}</span> },
          { key: 'uuid', title: 'UUID', render: (d) => d.url ? <a href={d.url} target="_blank" rel="noreferrer" onClick={(e) => e.stopPropagation()} className="mono">{d.uuid.slice(0, 12)}…</a> : '—' }]} />
      </div>}
      {tab === 'received' && <div className="card">
        <div className="toolbar"><span className="muted">{t('Vendor e-invoices issued to your tax number. Unmatched ones may be missing bills — and input VAT is withheld until a Controller signs off on the match (item #11).',
                                                              'فواتير إلكترونية من الموردين صادرة لرقمك الضريبي. ما لم يُطابَق منها قد يعني فواتير مفقودة — ويُحتجَز خصم ضريبة المدخلات حتى يوقّع مراقب مالي على المطابقة (البند #11).')}</span><span style={{ flex: 1 }} />
          {can('einvoice.document.submit') && <button onClick={async () => { await run(() => post('/eta-documents/received/'), t('Fetched', 'تم الجلب')); received.reload() }}>{t('Fetch from ETA', 'جلب من مصلحة الضرائب')}</button>}</div>
        <DataTable rows={received.data} empty={t('Nothing fetched yet.', 'لم يتم جلب أي شيء بعد.')} cols={[{ key: 'date', title: t('Date', 'التاريخ'), render: (r) => fmtDate(r.date?.slice(0, 10)) }, { key: 'issuer_name', title: t('Vendor', 'المورد') }, { key: 'issuer_id', title: t('Tax no.', 'الرقم الضريبي') }, { key: 'internal_id', title: t('Vendor doc no.', 'رقم مستند المورد') },
          { key: 'total', title: t('Total', 'الإجمالي'), num: true, render: (r) => money(r.total) }, { key: 'status', title: t('Status', 'الحالة') }, { key: 'bill', title: t('Our bill', 'فاتورتنا'), render: (r) => r.bill ? <span className="badge ok">{r.bill}</span> : <span className="badge warn">{t('not recorded', 'غير مُسجَّلة')}</span> },
          { key: 'vat', title: t('Input VAT', 'ضريبة المدخلات'), render: (r) => r.signed_off_at ? <span className="badge ok">{t('signed off', 'موقَّع عليها')}</span> : r.vat_withheld ? <span className="badge warn">{t('withheld', 'محتجزة')}</span> : '—' },
          { key: 'a', title: '', render: (r) => r.bill && !r.signed_off_at && can('einvoice.vendor_match.signoff') &&
            <button className="sm" onClick={async () => { if (await run(() => post('/eta-documents/signoff/', { id: r.id }), t('Signed off — input VAT released', 'تم التوقيع — تم تحرير ضريبة المدخلات'))) received.reload() }}>{t('Sign off', 'توقيع')}</button> }]} />
      </div>}
      {tab === 'settings' && <EtaSettings />}
      {view && <EtaDoc doc={view} onClose={() => { setView(null); docs.reload() }} />}
    </>
  )
}

function EtaDoc({ doc, onClose }: any) {
  const { t } = useLang()
  const { data } = useFetch<any>(`/eta-documents/${doc.id}/payload/`)
  const [show, setShow] = useState<'json' | 'canonical'>('json')
  return (
    <Modal wide title={`${doc.invoice_number} — ETA ${doc.state}`} onClose={onClose}>
      {doc.errors?.length > 0 && <div className="alert bad"><pre className="mono" style={{ whiteSpace: 'pre-wrap', margin: 0 }}>{JSON.stringify(doc.errors, null, 1)}</pre></div>}
      <dl className="kv"><dt>UUID</dt><dd className="mono">{doc.uuid || '—'}</dd><dt>{t('Submission', 'الإرسال')}</dt><dd className="mono">{doc.submission_uuid || '—'}</dd><dt>{t('Attempts', 'المحاولات')}</dt><dd>{doc.attempts}</dd><dt>{t('Submitted', 'تاريخ الإرسال')}</dt><dd>{doc.submitted_at ? new Date(doc.submitted_at).toLocaleString() : '—'}</dd></dl>
      <div className="row"><button className={`sm ${show === 'json' ? 'primary' : ''}`} onClick={() => setShow('json')}>{t('Document JSON', 'JSON المستند')}</button><button className={`sm ${show === 'canonical' ? 'primary' : ''}`} onClick={() => setShow('canonical')}>{t('Canonical (signed) string', 'النص المعياري (الموقَّع)')}</button></div>
      {data && <pre className="mono" style={{ background: 'var(--surface-2)', padding: 12, borderRadius: 8, maxHeight: 420, overflow: 'auto', whiteSpace: show === 'canonical' ? 'pre-wrap' : 'pre', wordBreak: 'break-all' }}>{show === 'json' ? JSON.stringify(data.document, null, 2) : data.canonical}</pre>}
    </Modal>
  )
}

const ADDRESS_FIELDS: [string, string, string][] = [['governate', 'Governorate', 'المحافظة'], ['region_city', 'City / region', 'المدينة / المنطقة'], ['street', 'Street', 'الشارع'], ['building_number', 'Building no.', 'رقم المبنى'], ['postal_code', 'Postal code', 'الرمز البريدي'], ['floor', 'Floor', 'الطابق'], ['room', 'Room', 'الغرفة'], ['landmark', 'Landmark', 'علامة مميزة']]
function EtaSettings() {
  const { t } = useLang()
  const { data, setData } = useFetch<any>('/eta-settings/')
  const { data: reqs, reload: reloadReqs } = useFetch<any[]>('/eta-settings-change-requests/')
  const [secret, setSecret] = useState('')
  const [signerToken, setSignerToken] = useState('')
  const { run, busy } = useAction()
  // FC's 2026-12-20 transaction-test report, round 4, item #13: everything but the two secret
  // fields already goes through a CFO-approved change request on the backend
  // (EtaSettingsView.patch() rejects them directly) -- the screen just kept calling that same
  // direct PATCH for every field and calling it "Save", which both mislabeled the action and
  // would 400 the moment a non-secret field actually changed. Snapshot the server's copy once so
  // "Request change" can diff against it to build the request payload.
  const pristine = useRef<any>(null)
  useEffect(() => { if (data && !pristine.current) pristine.current = data }, [data])
  if (!data) return null
  const set = (k: string, v: any) => setData({ ...data, [k]: v })
  const saveSecret = async () => {
    const body: any = {}
    if (secret) body.client_secret = secret
    if (signerToken) body.signer_token = signerToken
    if (!Object.keys(body).length) return
    const r = await run(() => patch('/eta-settings/', body), t('Credentials updated', 'تم تحديث بيانات الاعتماد'))
    if (r) { setData(r); pristine.current = r; setSecret(''); setSignerToken('') }
  }
  const requestChange = async () => {
    const { has_secret, ...b } = data; void has_secret
    const payload = Object.fromEntries(Object.entries(b).filter(([k, v]) => v !== pristine.current?.[k] && k !== 'id'))
    if (!Object.keys(payload).length) { if (secret || signerToken) await saveSecret(); return }
    const reason = window.prompt(t('Reason for this change (recorded for audit; a CFO must approve it):', 'سبب هذا التغيير (يُسجَّل للمراجعة؛ يجب أن يعتمده المدير المالي):')) ?? ''
    if (!reason) return
    if (await run(() => post('/eta-settings-change-requests/', { payload, reason }), t('Change requested — pending approval', 'تم طلب التغيير — بانتظار الاعتماد'))) {
      reloadReqs()
      if (secret || signerToken) await saveSecret()
    }
  }
  const applyChange = async (r: any) => {
    if (await run(() => post(`/eta-settings-change-requests/${r.id}/apply/`), t('Change applied', 'تم تطبيق التغيير'))) {
      const fresh = await get('/eta-settings/'); setData(fresh); pristine.current = fresh; reloadReqs()
    }
  }
  const test = async () => { await run(async () => { await post('/eta-documents/submit-pending/'); return get('/eta-documents/', { state: 'failed' }) }, t('Connection attempted — check document statuses', 'تمت محاولة الاتصال — راجع حالات المستندات')) }
  return (
    <div className="card card-body stack">
      <div className="alert info">{t('Register the ERP on the ETA portal (Taxpayer profile → ERP systems) to obtain the client ID and secret. Start in ', 'سجّل نظام ERP في بوابة مصلحة الضرائب (ملف الممول ← أنظمة ERP) للحصول على معرّف العميل والسر. ابدأ في ')}<b>{t('pre-production', 'ما قبل الإنتاج')}</b>{t('; move to production only after ETA confirms your test documents.', '؛ انتقل إلى الإنتاج فقط بعد أن تؤكد مصلحة الضرائب مستنداتك التجريبية.')}</div>
      <label className="check"><input type="checkbox" checked={data.enabled} onChange={(e) => set('enabled', e.target.checked)} /><b>{t('Enable e-invoicing for this company', 'تفعيل الفاتورة الإلكترونية لهذه الشركة')}</b> {t('(posting a customer invoice will validate and queue it)', '(ترحيل فاتورة عميل سيتحقق منها ويضعها في قائمة الانتظار)')}</label>
      <div className="grid form">
        <Field label={t('Environment', 'البيئة')}><select value={data.environment} onChange={(e) => set('environment', e.target.value)}><option value="preprod">{t('Pre-production (testing)', 'ما قبل الإنتاج (اختبار)')}</option><option value="prod">{t('Production', 'الإنتاج')}</option></select></Field>
        <Field label={t('Client ID', 'معرّف العميل')}><input value={data.client_id} onChange={(e) => set('client_id', e.target.value)} /></Field>
        <Field label={t('Client secret', 'سر العميل')} hint={data.has_secret ? t('Stored (encrypted). Type to replace.', 'محفوظ (مشفّر). اكتب للاستبدال.') : t('Not set', 'غير محدد')}><input type="password" autoComplete="new-password" value={secret} onChange={(e) => setSecret(e.target.value)} /></Field>
        <Field label={t('Taxpayer activity code', 'كود نشاط الممول')} hint={t('As registered with ETA', 'كما هو مسجَّل لدى مصلحة الضرائب')}><input value={data.taxpayer_activity_code} onChange={(e) => set('taxpayer_activity_code', e.target.value)} /></Field>
        <Field label={t('Branch ID', 'رقم الفرع')} hint={t('0 = head office', '0 = المركز الرئيسي')}><input value={data.branch_id} onChange={(e) => set('branch_id', e.target.value)} /></Field>
      </div>
      <h3>{t('Issuer address (as registered)', 'عنوان المُصدِر (كما هو مسجَّل)')}</h3>
      <div className="grid form">{ADDRESS_FIELDS.map(([k, en, ar]) =>
        <Field key={k} label={t(en, ar)}><input value={data[k]} onChange={(e) => set(k, e.target.value)} /></Field>)}</div>
      <h3>{t('Signing', 'التوقيع')}</h3>
      <div className="grid form">
        <Field label={t('Signing method', 'طريقة التوقيع')}><select value={data.signer_mode} onChange={(e) => set('signer_mode', e.target.value)}><option value="service">{t('Signing agent with USB token / eSeal', 'وكيل توقيع بمفتاح USB / ختم إلكتروني')}</option><option value="unsigned_preprod">{t('Unsigned v0.9 (pre-production only)', 'غير موقَّع v0.9 (ما قبل الإنتاج فقط)')}</option></select></Field>
        {data.signer_mode === 'service' && <><Field label={t('Signing agent URL', 'رابط وكيل التوقيع')} hint={t('HTTPS endpoint on the PC where the token is plugged in', 'نقطة نهاية HTTPS على الجهاز الذي يحتوي على المفتاح')}><input value={data.signer_url} onChange={(e) => set('signer_url', e.target.value)} /></Field>
          <Field label={t('Signing agent token', 'رمز وكيل التوقيع')}><input type="password" autoComplete="new-password" value={signerToken} onChange={(e) => setSignerToken(e.target.value)} /></Field></>}
      </div>
      <h3>{t('Rules (confirm with your tax advisor)', 'القواعد (تأكد من مستشارك الضريبي)')}</h3>
      <div className="grid form">
        <Field label={t('Individuals: national ID required from (EGP)', 'الأفراد: الرقم القومي مطلوب من (جنيه مصري)')} hint={t('⚖ EGP 150,000 is confirmed for e-receipts only (v1.2) -- the invoice threshold is unpublished, so this stays conservative until your tax advisor confirms a figure for invoices',
                                                                                                                                 '⚖ تم تأكيد 150,000 جنيه مصري للإيصالات الإلكترونية فقط (v1.2) -- حد الفواتير غير منشور، فتبقى هذه القيمة متحفظة حتى يؤكد مستشارك الضريبي رقمًا للفواتير')}><input className="num" value={data.person_id_threshold} onChange={(e) => set('person_id_threshold', e.target.value)} /></Field>
        <Field label={t('Warn when not accepted after (days)', 'تحذير عند عدم القبول بعد (أيام)')} hint={t('⚖ ETA requires real-time (same-day) submission since 1 Jan 2023 -- late submission risks EGP 20,000-100,000 penalties (Law 206/2020, Art. 71). Keep at 0 unless your tax advisor confirms a longer grace period for your sector.',
                                                                                                             '⚖ تتطلب مصلحة الضرائب الإرسال الفوري (في نفس اليوم) منذ 1 يناير 2023 -- التأخير يعرّضك لغرامات 20,000-100,000 جنيه (القانون 206/2020، المادة 71). اتركها عند 0 إلا إذا أكد مستشارك الضريبي فترة سماح أطول لقطاعك.')}><input className="num" value={data.max_submission_days} onChange={(e) => set('max_submission_days', e.target.value)} /></Field>
        <Field label={t('Invoice cancellation/rejection window (hours)', 'نافذة إلغاء/رفض الفاتورة (ساعات)')} hint={t('⚖ ETA-set window after validation within which the issuer may cancel, or the receiver may reject, an invoice -- currently 72h. After it passes, use a credit/debit note instead.',
                                                                                                                       '⚖ نافذة تحددها مصلحة الضرائب بعد السريان يمكن للمُصدِر خلالها إلغاء الفاتورة أو للمستلم رفضها -- حاليًا 72 ساعة. بعد انتهائها، استخدم إشعار دائن/مدين بدلًا من ذلك.')}><input className="num" value={data.cancellation_window_hours} onChange={(e) => set('cancellation_window_hours', e.target.value)} /></Field>
        <Field label={t('Credit/debit note cancellation/rejection window (hours)', 'نافذة إلغاء/رفض إشعار الدائن/المدين (ساعات)')} hint={t("⚖ Same idea as above but for credit/debit notes -- currently 24h, shorter than invoices under ETA's published rules.",
                                                                                                                                         '⚖ نفس المبدأ أعلاه لكن لإشعارات الدائن/المدين -- حاليًا 24 ساعة، أقصر من الفواتير بموجب القواعد المنشورة لمصلحة الضرائب.')}><input className="num" value={data.note_cancellation_window_hours} onChange={(e) => set('note_cancellation_window_hours', e.target.value)} /></Field>
      </div>
      <label className="check"><input type="checkbox" checked={data.auto_submit} onChange={(e) => set('auto_submit', e.target.checked)} />{t('Submit automatically right after posting (otherwise the background worker submits)', 'الإرسال تلقائيًا فور الترحيل (وإلا سترسلها العملية الخلفية)')}</label>
      <div className="row"><button className="primary" disabled={busy} onClick={requestChange}>{t('Request change', 'طلب تغيير')}</button><button onClick={test}>{t('Submit pending now', 'إرسال المعلّق الآن')}</button></div>
      <div className="muted">{t('Only the client secret and signing-agent token above take effect immediately. Every other field here needs a CFO-approved change request.', 'فقط سر العميل ورمز وكيل التوقيع أعلاه يسريان فورًا. كل حقل آخر هنا يحتاج طلب تغيير معتمد من المدير المالي.')}</div>
      {!!reqs?.length && <div className="stack">
        <h3>{t('Change requests', 'طلبات التغيير')}</h3>
        <DataTable rows={reqs} cols={[
          { key: 'created_at', title: t('Requested', 'تاريخ الطلب'), render: (r) => fmtDate(r.created_at.slice(0, 10)) },
          { key: 'payload', title: t('Fields', 'الحقول'), render: (r) => Object.keys(r.payload).join(', ') },
          { key: 'reason', title: t('Reason', 'السبب') },
          { key: 'state', title: t('Status', 'الحالة'), render: (r) => <StateBadge state={r.state} /> },
          { key: 'a', title: '', render: (r) => (r.state === 'approved')
            ? <button type="button" className="sm primary" disabled={busy} onClick={() => applyChange(r)}>{t('Apply', 'تطبيق')}</button> : null },
        ]} />
      </div>}
    </div>
  )
}
