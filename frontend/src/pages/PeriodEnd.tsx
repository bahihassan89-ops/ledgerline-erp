import { useState } from 'react'
import { Link } from 'react-router-dom'
import { JournalSelect } from '../components/pickers'
import { DataTable, Field, PageHead, Tabs, useAction } from '../components/ui'
import { patch, post } from '../lib/api'
import { useAuth } from '../lib/auth'
import { parseCSV } from '../lib/csv'
import { download, money, today } from '../lib/format'
import { useFetch } from '../lib/hooks'
import { useLang } from '../lib/i18n'

const ICON: Record<string, string> = { ok: '✓', warn: '!', fail: '✗' }

export function CloseChecklist() {
  const { t } = useLang()
  const { data: years } = useFetch<any[]>('/fiscal-years/')
  const periods = (years || []).flatMap((y) => y.periods)
  const [pid, setPid] = useState<number | null>(null)
  const { data, loading } = useFetch<any>('/close-checklist/', pid ? { period: pid } : {})
  return (
    <>
      <PageHead title={t('Month-End Close', 'إقفال الفترة') + ' — إقفال الفترة'} sub={t('Every control the team should see green before closing the period.', 'كل ضابط يجب أن يراه الفريق أخضر قبل إقفال الفترة.')} />
      <div className="card">
        <div className="toolbar"><select value={pid ?? data?.period.id ?? ''} onChange={(e) => setPid(Number(e.target.value))}>{periods.map((p: any) => <option key={p.id} value={p.id}>{p.name} ({p.state})</option>)}</select>
          {data && <><span className="badge ok">{data.summary.ok} {t('ok', 'سليم')}</span><span className="badge warn">{data.summary.warn} {t('to review', 'للمراجعة')}</span><span className="badge bad">{data.summary.fail} {t('blocking', 'معيق')}</span>
            <span style={{ flex: 1 }} /><span className={`badge ${data.ready_to_close ? 'ok' : 'bad'}`}>{data.ready_to_close ? t('Ready to close', 'جاهز للإقفال') : t('Not ready', 'غير جاهز')}</span><Link to="/periods"><button className="sm">{t('Go to periods', 'الذهاب إلى الفترات')} →</button></Link></>}</div>
        {loading && !data ? <div className="empty">{t('Running checks…', 'جارٍ تشغيل الفحوصات…')}</div> : <table className="data"><tbody>{data?.items.map((i: any) => (
          <tr key={i.key}><td style={{ width: 36 }}><span className={`badge ${i.status === 'ok' ? 'ok' : i.status === 'warn' ? 'warn' : 'bad'}`}>{ICON[i.status]}</span></td>
            <td><b>{i.title}</b><div className="muted">{i.detail}</div></td><td className="right">{i.link && i.status !== 'ok' && <Link to={i.link}>{t('Open', 'فتح')} →</Link>}</td></tr>))}</tbody></table>}
      </div>
    </>
  )
}

export function Revaluation() {
  const { can, company } = useAuth()
  const { t } = useLang()
  const [date, setDate] = useState(today())
  const { data, reload, error } = useFetch<any>('/fx-revaluation/', { date })
  const { run, busy } = useAction()
  const go = async () => { if (window.confirm(t(`Post revaluation at ${date}? It is reversed automatically the next day.`, `ترحيل إعادة التقييم في ${date}؟ يتم عكسها تلقائياً في اليوم التالي.`))) { const r = await run(() => post('/fx-revaluation/', { date })); if (r) { alert(r.entries.length ? t(`Posted ${r.entries.join(', ')}`, `تم الترحيل ${r.entries.join(', ')}`) : t('Nothing to revalue.', 'لا يوجد ما يتطلب إعادة تقييم.')); reload() } } }
  const groups = Object.entries(data || {}) as [string, any[]][]
  return (
    <>
      <PageHead title={t('FX Revaluation', 'إعادة تقييم العملات') + ' — إعادة تقييم العملات'} sub={t(`Open foreign-currency invoices, bills and bank accounts restated at the closing rate (EAS 13). Differences go to unrealised FX and reverse on the 1st. Base: ${company?.base_currency}.`, `الفواتير والمستندات والحسابات البنكية المفتوحة بعملات أجنبية تُعاد تقييمها بسعر الإقفال (معيار المحاسبة المصري 13). تذهب الفروقات إلى فروق الصرف غير المحققة وتُعكس في اليوم الأول. العملة الأساسية: ${company?.base_currency}.`)}
        actions={can('ledger.revaluation.run') && <button className="primary" disabled={busy || !groups.length} onClick={go}>{t('Post revaluation', 'ترحيل إعادة التقييم')}</button>} />
      <div className="card">
        <div className="toolbar"><label className="row">{t('Closing date', 'تاريخ الإقفال')} <input type="date" value={date} onChange={(e) => setDate(e.target.value)} /></label><span className="muted">{t('Enter the closing rates first (Accounting Setup → Exchange rates).', 'أدخل أسعار الإقفال أولاً (إعدادات المحاسبة ← أسعار الصرف).')}</span></div>
        {error && <div className="alert bad" style={{ margin: 12 }}>{error}</div>}
        {!groups.length ? <div className="empty">{t('Nothing to revalue at this date.', 'لا يوجد ما يتطلب إعادة تقييم في هذا التاريخ.')}</div> : groups.map(([cur, rows]) => (
          <div key={cur}><div className="card-head"><h3>{cur}</h3><span className="muted">{t('closing rate', 'سعر الإقفال')} {rows[0].rate}</span><span style={{ flex: 1 }} />{t('Net adjustment', 'صافي التسوية')} <b>{money(rows.reduce((s, r) => s + Number(r.adjustment), 0))}</b></div>
            <DataTable rows={rows} cols={[{ key: 'kind', title: t('Item', 'العنصر') }, { key: 'number', title: t('Document / account', 'المستند / الحساب') }, { key: 'partner', title: t('Partner', 'الطرف') }, { key: 'open', title: `${t('Open', 'مفتوح')} (${cur})`, num: true, render: (r) => money(r.open) },
              { key: 'booked_rate', title: t('Booked rate', 'السعر المسجّل'), num: true, render: (r) => r.booked_rate ?? '—' }, { key: 'adjustment', title: t('Adjustment', 'التسوية'), num: true, render: (r) => money(r.adjustment) }]} /></div>))}
      </div>
    </>
  )
}

const TEMPLATES: Record<string, [string, string]> = {
  'opening-balances': ['account_code,debit,credit', '110110,100000,\n310101,,100000'],
  'open-items-receivable': ['partner_code,number,date,due_date,currency,amount,rate', 'C001,INV-OLD-001,2025-12-15,2026-01-14,EGP,25000,1'],
  'open-items-payable': ['partner_code,number,date,due_date,currency,amount,rate', 'V001,BILL-778,2025-12-20,2026-01-19,EGP,12000,1'],
}

const PAYROLL_HEADER = 'employee_code,name,gross,employee_si,income_tax,net'
const PAYROLL_EXAMPLE = ['E001,Employee 1,60000,6600,5100,48300', 'E002,Employee 2,40000,4400,3400,32200'].join('\n')

const JOURNAL_HEADER = 'account_code,debit,credit,description,partner_code,cost_center_code'
// Item #17 -- a ready-made, correctly-balanced example for the one import kind accountants reach
// for every month: the payroll summary from an external payroll provider/HR system. Uses the
// payroll accounts the standard chart of accounts already seeds (520101/520103/210201/210203/
// 210305), none of which are tax-control accounts, so it posts through any general/bank/cash journal.
const JOURNAL_PRESETS: Record<string, { labelEn: string; labelAr: string; narrationEn: string; narrationAr: string; rows: string }> = {
  general: { labelEn: 'General (blank example)', labelAr: 'عام (مثال فارغ)', narrationEn: 'Imported journal', narrationAr: 'يومية مستوردة',
    rows: '520101,150000,,Salaries,,ADM\n210201,,150000,Net salaries payable,,' },
  payroll: { labelEn: 'Payroll summary', labelAr: 'ملخص الرواتب', narrationEn: 'Payroll', narrationAr: 'الرواتب',
    rows: ['520101,100000,,Gross salaries,,', '520103,18750,,Social insurance — employer share,,',
          '210305,,8500,Payroll income tax withheld,,', '210203,,29750,Social insurance payable (employee + employer),,',
          '210201,,80500,Net salaries payable,,'].join('\n') },
}

export function Imports() {
  const { t, lang } = useLang()
  const [tab, setTab] = useState('opening-balances')
  const [rows, setRows] = useState<Record<string, string>[]>([])
  const [date, setDate] = useState(today())
  const [journal, setJournal] = useState<number | null>(null)
  const [narration, setNarration] = useState('Imported journal')
  const [preset, setPreset] = useState('general')
  const [result, setResult] = useState<any>(null)
  const { run, busy } = useAction()
  const kind = tab.startsWith('open-items') ? 'open-items' : tab
  const go = async () => {
    const body: any = { rows, date }
    if (tab.startsWith('open-items')) body.kind = tab.endsWith('receivable') ? 'receivable' : 'payable'
    if (tab === 'journal' || tab === 'payroll') { body.journal = journal; body.narration = narration }
    const r = await run(() => post(`/imports/${kind}/`, body), t('Imported', 'تم الترحيل'))
    if (r) { setResult(r); setRows([]) }
  }
  const tpl: [string, string] = tab === 'journal' ? [JOURNAL_HEADER, JOURNAL_PRESETS[preset].rows]
    : tab === 'payroll' ? [PAYROLL_HEADER, PAYROLL_EXAMPLE] : TEMPLATES[tab]
  return (
    <>
      <PageHead title={t('Imports & Go-Live', 'ترحيل الأرصدة') + ' — ترحيل الأرصدة'} sub={t('Bring balances from the previous system: 1) opening trial balance, 2) open customer and vendor items, 3) opening stock (Stock → Opening stock). Opening Balance Equity must end at zero.', 'استيراد الأرصدة من النظام السابق: 1) ميزان المراجعة الافتتاحي، 2) بنود العملاء والموردين المفتوحة، 3) المخزون الافتتاحي (المخزون ← المخزون الافتتاحي). يجب أن ينتهي حساب حقوق ملكية الافتتاح عند الصفر.')} />
      <Tabs tabs={[['opening-balances', t('1. Opening trial balance', '1. ميزان المراجعة الافتتاحي')], ['open-items-receivable', t('2a. Open customer items', '2أ. بنود العملاء المفتوحة')], ['open-items-payable', t('2b. Open vendor items', '2ب. بنود الموردين المفتوحة')], ['journal', t('Journal from spreadsheet', 'قيد من جدول بيانات')], ['payroll', t('Payroll', 'الرواتب')]]} value={tab} onChange={(v) => { setTab(v); setRows([]); setResult(null); if (v === 'payroll') setNarration(t('Payroll', 'الرواتب')) }} />
      <div className="card card-body stack">
        {tab === 'opening-balances' && <div className="alert info">{t('Every account except receivables, payables, inventory and WIP (those come from steps 2 and 3). The difference is parked in Opening Balance Equity.', 'كل الحسابات باستثناء العملاء والموردين والمخزون وتحت التنفيذ (تأتي من الخطوتين 2 و3). يُرحَّل الفرق إلى حقوق ملكية الافتتاح.')}</div>}
        {tab.startsWith('open-items') && <div className="alert info">{t('One row per unpaid invoice/bill with its original number and due date (negative amount = credit note). Imported items are not e-invoiced.', 'سطر واحد لكل فاتورة غير مسددة برقمها الأصلي وتاريخ استحقاقها (مبلغ سالب = إشعار دائن). البنود المستوردة لا تُفوتر إلكترونياً.')}</div>}
        {tab === 'journal' && <div className="alert info">{t('Creates a ', 'يُنشئ قيداً بحالة ')}<b>{t('draft', 'مسودة')}</b>{t(' journal entry (payroll summaries, allocations…) for review and posting.', ' (ملخصات رواتب، توزيعات…) للمراجعة والترحيل.')}</div>}
        {tab === 'payroll' && <div className="alert info">{t('One row per employee: gross pay and deductions only — net pay is computed, not entered (if your export has its own net column, it must match exactly or the row is rejected). The employer\'s own social-insurance share is computed from the rate in Accounting Setup and added automatically. Creates a draft journal entry for review and posting.',
                                                              'سطر واحد لكل موظف: الراتب الإجمالي والاستقطاعات فقط — يُحسَب صافي الراتب ولا يُدخَل (إن كان في ملفك عمود صافي، يجب أن يطابق الحساب تمامًا وإلا يُرفض السطر). تُحسَب حصة صاحب العمل في التأمينات الاجتماعية من المعدل في إعدادات المحاسبة وتُضاف تلقائيًا. يُنشئ قيدًا بحالة مسودة للمراجعة والترحيل.')}</div>}
        <div className="grid form">
          {tab !== 'open-items-receivable' && tab !== 'open-items-payable' && <Field label={t('Entry date', 'تاريخ القيد')}><input type="date" value={date} onChange={(e) => setDate(e.target.value)} /></Field>}
          {tab === 'journal' && <Field label={t('Template', 'القالب')} hint={t("Pick the one closest to what you're importing, then download it to see the exact columns", 'اختر الأقرب لما تستورده، ثم نزّله لمعرفة الأعمدة الدقيقة')}>
            <select value={preset} onChange={(e) => { const p = e.target.value; setPreset(p); setNarration(lang === 'ar' ? JOURNAL_PRESETS[p].narrationAr : JOURNAL_PRESETS[p].narrationEn) }}>
              {Object.entries(JOURNAL_PRESETS).map(([k, v]) => <option key={k} value={k}>{lang === 'ar' ? v.labelAr : v.labelEn}</option>)}
            </select></Field>}
          {(tab === 'journal' || tab === 'payroll') && <><Field label={t('Journal', 'اليومية')}><JournalSelect types={['general', 'bank', 'cash']} value={journal} onChange={setJournal} /></Field>
            <Field label={t('Narration', 'البيان')}><input value={narration} onChange={(e) => setNarration(e.target.value)} /></Field></>}
          <Field label={t('CSV file', 'ملف CSV')} hint={`${t('Columns:', 'الأعمدة:')} ${tpl[0]}`}><input type="file" accept=".csv" onChange={async (e) => { const f = e.target.files?.[0]; if (f) setRows(parseCSV(await f.text())) }} /></Field>
        </div>
        <div className="row"><button className="sm" onClick={() => download(`${tab}-template.csv`, `${tpl[0]}\n${tpl[1]}\n`)}>{t('Download template', 'تنزيل القالب')}</button><span style={{ flex: 1 }} />
          <button className="primary" disabled={busy || !rows.length || ((tab === 'journal' || tab === 'payroll') && !journal)} onClick={go}>{t('Import', 'استيراد')} {rows.length || ''} {t('rows', 'سطر')}</button></div>
        {rows.length > 0 && <div style={{ maxHeight: 300, overflow: 'auto' }}><DataTable rows={rows.map((r, i) => ({ ...r, id: i }))} cols={Object.keys(rows[0]).map((k) => ({ key: k, title: k }))} /></div>}
        {result && <div className="alert ok"><pre className="mono" style={{ margin: 0 }}>{JSON.stringify(result, null, 2)}</pre></div>}
      </div>
    </>
  )
}

const CIT_FIELDS: [string, string, string][] = [
  ['accounting_profit', 'Accounting profit before tax', 'الربح المحاسبي قبل الضريبة'],
  ['thin_cap_disallowed_interest', 'Thin-cap disallowed interest (2:1 debt/equity)', 'فوائد غير مقبولة (الرسملة الضعيفة 2:1 دين/حقوق ملكية)'],
  ['bad_debt_disallowed', "Bad debt disallowed (Law 151/2026)", 'ديون معدومة غير مقبولة (قانون 151/2026)'],
  ['dividend_exemption', 'Dividend exemption', 'إعفاء توزيعات الأرباح'],
  ['withholding_credits', 'Withholding tax credits', 'خصم ضريبة الاستقطاع'],
]

function blankCitWorksheet(fyId: number) {
  return { id: null, fiscal_year: fyId, accounting_profit: '0', thin_cap_disallowed_interest: '0',
    bad_debt_disallowed: '0', dividend_exemption: '0', withholding_credits: '0', notes: '', lines: [] }
}

export function CitWorksheetPage() {
  const { t } = useLang()
  const { data: years } = useFetch<any[]>('/fiscal-years/')
  const { data: worksheets, reload } = useFetch<any[]>('/cit-worksheets/')
  const [fyId, setFyId] = useState<number | null>(null)
  const existing = worksheets?.find((w) => w.fiscal_year === fyId) ?? null
  return (
    <>
      <PageHead title={t('CIT Worksheet', 'ورقة عمل ضريبة الدخل') + ' — ضريبة الدخل على الشركات'} sub={t('Manual corporate income tax computation at 22.5%: tax adjustments, thin capitalisation, bad-debt add-backs, the dividend exemption and withholding credits. This only computes the number — book it with a normal journal entry against Corporate Income Tax Expense/Payable.', 'حساب يدوي لضريبة الدخل على الشركات بنسبة 22.5٪: تسويات ضريبية، الرسملة الضعيفة، إضافة الديون المعدومة، إعفاء التوزيعات وخصومات الاستقطاع. هذا يحسب الرقم فقط — سجّله بقيد يومية عادي على حساب مصروف/مستحق ضريبة الدخل على الشركات.')} />
      <div className="card card-body"><Field label={t('Fiscal year', 'السنة المالية')}><select value={fyId ?? ''} onChange={(e) => setFyId(e.target.value ? Number(e.target.value) : null)}><option value="">{t('Choose a fiscal year…', 'اختر سنة مالية…')}</option>{years?.map((y) => <option key={y.id} value={y.id}>{y.name}</option>)}</select></Field></div>
      {fyId && <CitWorksheetForm key={fyId} fyId={fyId} initial={existing ?? blankCitWorksheet(fyId)} onSaved={reload} />}
    </>
  )
}

function CitWorksheetForm({ fyId, initial, onSaved }: { fyId: number; initial: any; onSaved: () => void }) {
  const { can, company } = useAuth()
  const { t } = useLang()
  const [ws, setWs] = useState(initial)
  const { run, busy } = useAction()
  const manage = can('ledger.cit_worksheet.manage')
  const editable = manage && ws.state !== 'final'
  const setLine = (i: number, patchv: Partial<{ description: string; amount: string }>) =>
    setWs({ ...ws, lines: ws.lines.map((l: any, j: number) => (j === i ? { ...l, ...patchv } : l)) })

  const save = async () => {
    const body = {
      fiscal_year: fyId,
      accounting_profit: ws.accounting_profit || '0',
      thin_cap_disallowed_interest: ws.thin_cap_disallowed_interest || '0',
      bad_debt_disallowed: ws.bad_debt_disallowed || '0',
      dividend_exemption: ws.dividend_exemption || '0',
      withholding_credits: ws.withholding_credits || '0',
      notes: ws.notes || '',
      lines: ws.lines.map((l: any) => ({ id: l.id, description: l.description, amount: l.amount || '0' })),
    }
    const r = await run(() => (ws.id ? patch(`/cit-worksheets/${ws.id}/`, body) : post('/cit-worksheets/', body)),
                        t('Worksheet saved', 'تم حفظ ورقة العمل'))
    if (r) { setWs(r); onSaved() }
  }
  const finalize = async () => { const r = await run(() => post(`/cit-worksheets/${ws.id}/finalize/`), t('Finalized', 'تم الإنهاء')); if (r) { setWs(r); onSaved() } }
  const reopen = async () => { const r = await run(() => post(`/cit-worksheets/${ws.id}/reopen/`), t('Reopened', 'تم إعادة الفتح')); if (r) { setWs(r); onSaved() } }

  return (
    <div className="card card-body stack">
      <div className="toolbar">
        <span className={`badge ${ws.state === 'final' ? 'ok' : 'warn'}`}>{ws.state === 'final' ? t('Final', 'نهائي') : t('Draft', 'مسودة')}</span>
        <span style={{ flex: 1 }} />
        {ws.id && manage && (ws.state === 'draft'
          ? <button className="sm" disabled={busy} onClick={finalize}>{t('Finalize', 'إنهاء')}</button>
          : <button className="sm" disabled={busy} onClick={reopen}>{t('Reopen', 'إعادة فتح')}</button>)}
      </div>
      <div className="grid form">
        {CIT_FIELDS.map(([k, en, ar]) => <Field key={k} label={t(en, ar)}><input className="num" disabled={!editable} value={ws[k]} onChange={(e) => setWs({ ...ws, [k]: e.target.value })} /></Field>)}
      </div>
      <Field label={t('Notes', 'ملاحظات')}><textarea disabled={!editable} value={ws.notes} onChange={(e) => setWs({ ...ws, notes: e.target.value })} /></Field>
      <div className="card-head"><h3>{t('Other tax adjustments', 'تسويات ضريبية أخرى')}</h3><span className="muted">{t('Add-backs (positive) and deductions (negative) not covered above.', 'إضافات (موجبة) وخصومات (سالبة) غير مذكورة أعلاه.')}</span></div>
      <table className="data"><tbody>
        {ws.lines.map((l: any, i: number) => (
          <tr key={i}>
            <td><input disabled={!editable} value={l.description} onChange={(e) => setLine(i, { description: e.target.value })} /></td>
            <td style={{ width: 160 }}><input className="num" disabled={!editable} value={l.amount} onChange={(e) => setLine(i, { amount: e.target.value })} /></td>
            <td>{editable && <button className="sm ghost" onClick={() => setWs({ ...ws, lines: ws.lines.filter((_: any, j: number) => j !== i) })}>✕</button>}</td>
          </tr>))}
      </tbody></table>
      {editable && <button className="sm" onClick={() => setWs({ ...ws, lines: [...ws.lines, { description: '', amount: '0' }] })}>+ {t('Add adjustment', 'إضافة تسوية')}</button>}
      {ws.id && <div className="grid form">
        <Field label={t('Adjustments total', 'إجمالي التسويات')}><b>{money(ws.adjustments_total, company?.base_currency)}</b></Field>
        <Field label={t('Taxable income', 'الدخل الخاضع للضريبة')}><b>{money(ws.taxable_income, company?.base_currency)}</b></Field>
        <Field label={t('Tax due (22.5%)', 'الضريبة المستحقة (22.5٪)')}><b>{money(ws.tax_due, company?.base_currency)}</b></Field>
      </div>}
      {editable && <div className="row"><span style={{ flex: 1 }} /><button className="primary" disabled={busy} onClick={save}>{t('Save', 'حفظ')}</button></div>}
    </div>
  )
}
