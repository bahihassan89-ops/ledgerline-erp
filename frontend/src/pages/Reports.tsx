import { useSearchParams } from 'react-router-dom'
import { AccountSelect, CostCenterSelect, ProjectSelect, SalesRepSelect, SectorSelect } from '../components/pickers'
import { Export, PageHead, Tabs } from '../components/ui'
import { useAuth } from '../lib/auth'
import { fmtDate, label, money, num, today, yearStart } from '../lib/format'
import { useFetch, useOptions } from '../lib/hooks'
import { useLang } from '../lib/i18n'

const REPORTS: [string, string, string][] = [
  ['trial-balance', 'Trial Balance', 'ميزان المراجعة'], ['balance-sheet', 'Balance Sheet', 'الميزانية العمومية'], ['income-statement', 'Income Statement', 'قائمة الدخل'],
  ['cash-flow', 'Cash Flow', 'التدفقات النقدية'], ['general-ledger', 'General Ledger', 'دفتر الأستاذ العام'], ['ar-aging', 'AR Aging', 'أعمار ذمم العملاء'], ['ap-aging', 'AP Aging', 'أعمار ذمم الموردين'],
  ['vat-return', 'VAT Return', 'إقرار ضريبة القيمة المضافة'], ['withholding', 'WHT Form 41', 'نموذج 41 ضريبة الخصم والإضافة'], ['withholding-customers', 'WHT by Customers', 'ضريبة الخصم والإضافة بحسب العملاء'],
  ['subledger-reconciliation', 'Reconciliation', 'التسوية'], ['inventory-valuation', 'Inventory Valuation', 'تقييم المخزون'],
  ['liquidity', 'Liquidity', 'السيولة'], ['ecl-receivables', 'ECL Receivables', 'مخصص خسائر العملاء المتوقعة'], ['petty-cash', 'Petty Cash', 'المصروفات النثرية'],
  ['related-parties', 'Related Parties', 'الأطراف ذات العلاقة'],
  ['related-party-disclosure', 'Related-Party Disclosure', 'الإفصاح عن الأطراف ذات العلاقة'],
  ['agency-profitability', 'Agency Profitability', 'ربحية التوكيلات'],
  ['sales-by-rep', 'Sales & Collections by Rep', 'المبيعات والتحصيلات حسب المندوب'],
  ['post-close-entries', 'Post-Close Entries', 'قيود بعد الإقفال'],
]

// Dimension filters (cost center / sector / project) are supported by the backend on these
// reports -- FC's 2026-12-27 go-live requirements, section 3.
const DIMENSION_FILTERABLE = ['trial-balance', 'balance-sheet', 'income-statement', 'general-ledger']
// Sales-rep filter -- FC's 2026-12-27 go-live requirements, item 1 ("today the aging report is
// by customer only"). AR only: sales reps aren't a vendor-side concept.
const REP_FILTERABLE = ['ar-aging']

export default function Reports() {
  const { t } = useLang()
  const [sp, setSp] = useSearchParams()
  const r = sp.get('r') || 'trial-balance'
  const set = (k: string, v: string) => { const n = new URLSearchParams(sp); if (v) n.set(k, v); else n.delete(k); setSp(n) }
  const p = { date_from: sp.get('date_from') || yearStart(), date_to: sp.get('date_to') || today(), as_of: sp.get('as_of') || today(), level: sp.get('level') || '', account: sp.get('account') || '', horizon_days: sp.get('horizon_days') || '30',
    cost_center: sp.get('cost_center') || '', sector: sp.get('sector') || '', project: sp.get('project') || '', sales_rep: sp.get('sales_rep') || '' }
  const pointInTime = ['balance-sheet', 'ar-aging', 'ap-aging', 'subledger-reconciliation', 'liquidity', 'ecl-receivables', 'petty-cash', 'related-parties', 'related-party-disclosure'].includes(r)
  const query: any = pointInTime ? { as_of: p.as_of } : { date_from: p.date_from, date_to: p.date_to }
  if (['trial-balance', 'balance-sheet', 'income-statement'].includes(r) && p.level) query.level = p.level
  if (r === 'general-ledger') query.account = p.account
  if (r === 'liquidity') query.horizon_days = p.horizon_days
  if (DIMENSION_FILTERABLE.includes(r)) {
    if (p.cost_center) query.cost_center = p.cost_center
    if (p.sector) query.sector = p.sector
    if (p.project) query.project = p.project
  }
  if (REP_FILTERABLE.includes(r) && p.sales_rep) query.sales_rep = p.sales_rep
  const compare = sp.get('compare') === '1'
  if (compare && r === 'income-statement') {
    const shift = (d: string) => `${Number(d.slice(0, 4)) - 1}${d.slice(4)}`
    query.compare_from = shift(p.date_from); query.compare_to = shift(p.date_to)
  }
  if (compare && r === 'balance-sheet') query.compare_as_of = `${Number(p.as_of.slice(0, 4)) - 1}${p.as_of.slice(4)}`
  const ready = r !== 'general-ledger' || !!p.account
  const { data, loading, error } = useFetch<any>(ready ? `/reports/${r}/` : null, query)
  const { company } = useAuth()
  return (
    <>
      <PageHead title={t('Financial Reports', 'التقارير المالية')} sub={`${company?.name} · ${t('amounts in', 'المبالغ بعملة')} ${company?.base_currency} · ${t('posted entries only', 'القيود المرحّلة فقط')}`} actions={<button onClick={() => window.print()}>{t('Print', 'طباعة')}</button>} />
      <Tabs tabs={REPORTS.map(([k, en, ar]) => [k, t(en, ar)] as [string, string])} value={r} onChange={(v) => { const n = new URLSearchParams(sp); n.set('r', v); setSp(n) }} />
      <div className="card">
        <div className="toolbar">
          {pointInTime ? <label className="row">{t('As of', 'كما في')} <input type="date" value={p.as_of} onChange={(e) => set('as_of', e.target.value)} /></label>
            : r !== 'inventory-valuation' && <><label className="row">{t('From', 'من')} <input type="date" value={p.date_from} onChange={(e) => set('date_from', e.target.value)} /></label>
              <label className="row">{t('To', 'إلى')} <input type="date" value={p.date_to} onChange={(e) => set('date_to', e.target.value)} /></label></>}
          {['trial-balance', 'balance-sheet', 'income-statement'].includes(r) && <select value={p.level} onChange={(e) => set('level', e.target.value)}>
            <option value="">{t('All levels', 'جميع المستويات')}</option>{[1, 2, 3, 4].map((l) => <option key={l} value={l}>{t(`Up to level ${l}`, `حتى المستوى ${l}`)}</option>)}</select>}
          {['balance-sheet', 'income-statement'].includes(r) && <label className="check"><input type="checkbox" checked={compare} onChange={(e) => set('compare', e.target.checked ? '1' : '')} />{t('Compare with prior year', 'مقارنة بالسنة السابقة')}</label>}
          {r === 'general-ledger' && <div style={{ minWidth: 320 }}><AccountSelect value={p.account ? Number(p.account) : null} onChange={(v) => set('account', v ? String(v) : '')} /></div>}
          {r === 'liquidity' && <label className="row">{t('Horizon', 'الأفق الزمني')} <input className="num" style={{ width: 70 }} type="number" value={p.horizon_days} onChange={(e) => set('horizon_days', e.target.value)} /> {t('days', 'يوم')}</label>}
          {DIMENSION_FILTERABLE.includes(r) && <>
            <div style={{ width: 170 }}><CostCenterSelect value={p.cost_center ? Number(p.cost_center) : null} onChange={(v) => set('cost_center', v ? String(v) : '')} allowEmpty placeholder={t('All cost centers', 'كل مراكز التكلفة')} /></div>
            <div style={{ width: 150 }}><SectorSelect value={p.sector ? Number(p.sector) : null} onChange={(v) => set('sector', v ? String(v) : '')} allowEmpty placeholder={t('All sectors', 'كل القطاعات')} /></div>
            <div style={{ width: 150 }}><ProjectSelect value={p.project ? Number(p.project) : null} onChange={(v) => set('project', v ? String(v) : '')} allowEmpty placeholder={t('All projects', 'كل المشروعات')} /></div>
          </>}
          {REP_FILTERABLE.includes(r) && <div style={{ width: 170 }}><SalesRepSelect value={p.sales_rep ? Number(p.sales_rep) : null} onChange={(v) => set('sales_rep', v ? String(v) : '')} allowEmpty placeholder={t('All sales reps', 'كل المندوبين')} /></div>}
        </div>
        <div className="card-body">
          {error && <div className="alert bad">{error}</div>}
          {!ready ? <div className="empty">{t('Choose an account.', 'اختر حساباً.')}</div> : loading && !data ? <div className="empty">{t('Loading…', 'جارٍ التحميل…')}</div> : data && <Report r={r} d={data} onDrill={(id: number) => { const n = new URLSearchParams(sp); n.set('r', 'general-ledger'); n.set('account', String(id)); setSp(n) }} />}
        </div>
      </div>
    </>
  )
}

function CashFlowSection({ title, s, first }: any) {
  const { t } = useLang()
  return <><tr className="group"><td>{title}</td><td /></tr>{first}{s.rows.map((x: any, i: number) => <tr key={i}><td style={{ paddingInlineStart: 28 }}>{x.label}</td><td className="num">{money(x.amount)}</td></tr>)}<tr className="lvl1"><td>{t(`Net cash from ${title.toLowerCase()}`, `صافي النقد من ${title}`)}</td><td className="num">{money(s.total)}</td></tr></>
}

function Report({ r, d, onDrill }: { r: string; d: any; onDrill: (id: number) => void }) {
  const { t, lang } = useLang()
  const M = (v: any) => money(v)
  const reps = useOptions<any>('/sales-reps/')
  const repName = (id: number | null) => id ? (reps.find((x) => x.id === id)?.name ?? id) : t('(unassigned)', '(غير محدد)')
  if (r === 'trial-balance') {
    const cols = [{ key: 'code', title: t('Code', 'الرمز') }, { key: 'name', title: t('Account', 'الحساب') }, { key: 'opening', title: t('Opening', 'الافتتاحي') }, { key: 'debit', title: t('Debit', 'مدين') }, { key: 'credit', title: t('Credit', 'دائن') }, { key: 'closing', title: t('Closing', 'الإقفال') }]
    return <>
      <div className="row" style={{ marginBottom: 10 }}><span className={`badge ${d.balanced ? 'ok' : 'bad'}`}>{d.balanced ? t('✓ Debits equal credits', '✓ المدين يساوي الدائن') : t('✗ OUT OF BALANCE', '✗ غير متوازن')}</span><span style={{ flex: 1 }} /><Export name="trial-balance" rows={d.rows} cols={cols} /></div>
      <table className="data"><thead><tr><th>{t('Account', 'الحساب')}</th><th className="num">{t('Opening', 'الافتتاحي')}</th><th className="num">{t('Debit', 'مدين')}</th><th className="num">{t('Credit', 'دائن')}</th><th className="num">{t('Closing', 'الإقفال')}</th></tr></thead>
        <tbody>{d.rows.map((x: any) => <tr key={x.account_id} className={`${x.level === 1 ? 'lvl1' : x.is_group ? 'group' : 'clickable'}`} onClick={() => !x.is_group && onDrill(x.account_id)}>
          <td style={{ paddingInlineStart: 12 + (x.level - 1) * 18 }}><span className="mono">{x.code}</span> {x.name}</td>
          <td className="num">{M(x.opening)}</td><td className="num">{M(x.debit)}</td><td className="num">{M(x.credit)}</td><td className="num">{M(x.closing)}</td></tr>)}</tbody>
        <tfoot><tr><td>{t('Total', 'الإجمالي')}</td><td className="num">{M(d.totals.opening)}</td><td className="num">{M(d.totals.debit)}</td><td className="num">{M(d.totals.credit)}</td><td className="num">{M(d.totals.closing)}</td></tr></tfoot></table>
      <p className="muted">{t('Balances: positive = debit, (brackets) = credit.', 'الأرصدة: موجب = مدين، (بين قوسين) = دائن.')}</p>
    </>
  }
  if (r === 'balance-sheet' || r === 'income-statement') {
    const isBS = r === 'balance-sheet'
    const flatCols = [{ key: 'section', title: t('Section', 'القسم') }, { key: 'code', title: t('Code', 'الرمز') }, { key: 'name', title: t('Account', 'الحساب') }, { key: 'amount', title: t('Amount', 'المبلغ') }, ...(d.previous ? [{ key: 'previous', title: t('Prior year', 'السنة السابقة') }] : [])]
    const flatRows = d.sections.flatMap((s: any) => s.rows.map((x: any) => ({ section: s.label, code: x.code, name: x.name, amount: x.amount, previous: x.previous })))
    return <div className="stack">
      <div className="row">{isBS ? <span className={`badge ${d.balanced ? 'ok' : 'bad'}`}>{d.balanced ? t('✓ Assets = Liabilities + Equity', '✓ الأصول = الخصوم + حقوق الملكية') : t('✗ Not balanced', '✗ غير متوازن')}</span> : <span className="muted">{fmtDate(d.date_from)} – {fmtDate(d.date_to)}</span>}<span style={{ flex: 1 }} /><Export name={r} rows={flatRows} cols={flatCols} /></div>
      {d.sections.map((s: any) => <div key={s.class}>
        <table className="data"><thead><tr><th>{s.label}</th><th className="num">{t('Amount', 'المبلغ')}</th>{d.previous && <th className="num">{t('Prior year', 'السنة السابقة')}</th>}</tr></thead>
          <tbody>{s.rows.map((x: any) => <tr key={x.account_id} className={x.level === 1 ? 'lvl1' : x.is_group ? 'group' : 'clickable'} onClick={() => !x.is_group && onDrill(x.account_id)}>
            <td style={{ paddingInlineStart: 12 + (x.level - 1) * 18 }}><span className="mono">{x.code}</span> {x.name}</td><td className="num">{M(x.amount)}</td>{d.previous && <td className="num muted">{M(x.previous)}</td>}</tr>)}
            {isBS && s.class === 'equity' && <tr><td style={{ paddingInlineStart: 30 }}><i>{t('Current year result (not yet closed)', 'نتيجة السنة الحالية (لم تُقفل بعد)')}</i></td><td className="num">{M(d.current_year_result)}</td></tr>}
          </tbody>
          <tfoot><tr><td>{t('Total', 'إجمالي')} {s.label}</td><td className="num">{M(isBS && s.class === 'equity' ? d.total_equity : s.total)}</td></tr></tfoot></table></div>)}
      {isBS ? <table className="data"><tfoot><tr><td>{t('Total assets', 'إجمالي الأصول')}</td><td className="num">{M(d.total_assets)}</td></tr><tr><td>{t('Total liabilities + equity', 'إجمالي الخصوم + حقوق الملكية')}</td><td className="num">{M(d.total_liabilities_and_equity)}</td></tr></tfoot></table>
        : <table className="data"><tbody><tr><td>{t('Revenue', 'الإيرادات')}</td><td className="num">{M(d.revenue)}</td></tr><tr><td>{t('Cost of sales', 'تكلفة المبيعات')}</td><td className="num">({M(d.cost_of_sales)})</td></tr></tbody>
          <tfoot><tr><td>{t('Gross profit', 'إجمالي الربح')}</td><td className="num">{M(d.gross_profit)}</td></tr><tr><td>{t('Net profit / (loss)', 'صافي الربح / (الخسارة)')}</td><td className="num" style={{ color: num(d.net_profit) < 0 ? 'var(--bad)' : 'var(--ok)' }}>{M(d.net_profit)}</td></tr></tfoot></table>}
    </div>
  }
  if (r === 'general-ledger') {
    const cols = ['date', 'number', 'journal', 'partner', 'description', 'debit', 'credit', 'balance'].map((k) => ({ key: k, title: label(k) }))
    return <>
      <div className="row" style={{ marginBottom: 10 }}><h3>{d.account.code} {d.account.name}</h3><span style={{ flex: 1 }} />{t('Opening', 'الافتتاحي')} <b>{M(d.opening_balance)}</b> · {t('Closing', 'الإقفال')} <b>{M(d.closing_balance)}</b><Export name={`gl-${d.account.code}`} rows={d.rows} cols={cols} /></div>
      <table className="data"><thead><tr><th>{t('Date', 'التاريخ')}</th><th>{t('Entry', 'القيد')}</th><th>{t('Jrnl', 'اليومية')}</th><th>{t('Partner', 'الطرف')}</th><th>{t('Description', 'الوصف')}</th><th className="num">{t('Debit', 'مدين')}</th><th className="num">{t('Credit', 'دائن')}</th><th className="num">{t('Balance', 'الرصيد')}</th></tr></thead>
        <tbody><tr className="group"><td colSpan={7}>{t('Opening balance', 'الرصيد الافتتاحي')}</td><td className="num">{M(d.opening_balance)}</td></tr>
          {d.rows.map((x: any, i: number) => <tr key={i}><td>{fmtDate(x.date)}</td><td className="mono">{x.number}</td><td>{x.journal}</td><td>{x.partner}</td><td>{x.description}</td>
            <td className="num">{num(x.debit) ? M(x.debit) : ''}</td><td className="num">{num(x.credit) ? M(x.credit) : ''}</td><td className="num">{M(x.balance)}</td></tr>)}</tbody></table>
    </>
  }
  if (r === 'ar-aging' || r === 'ap-aging') {
    const B = lang === 'ar'
      ? { current: 'غير مستحق', '1_30': '1–30', '31_60': '31–60', '61_90': '61–90', over_90: '90+' } as Record<string, string>
      : { current: 'Not due', '1_30': '1–30', '31_60': '31–60', '61_90': '61–90', over_90: '90+' } as Record<string, string>
    const ecl = r === 'ar-aging'
    const cols = [{ key: 'code', title: t('Code', 'الرمز') }, { key: 'partner', title: t('Partner', 'الطرف') },
      ...(r === 'ar-aging' ? [{ key: 'sales_rep_id', title: t('Sales rep', 'المندوب'), render: (x: any) => repName(x.sales_rep_id) }] : []),
      ...d.buckets.map((b: string) => ({ key: b, title: B[b] })), { key: 'total', title: t('Total', 'الإجمالي') },
      ...(ecl ? [{ key: 'ecl_provision', title: t('ECL provision', 'مخصص خسائر الائتمان المتوقعة') }] : [])]
    return <>
      <div className="row" style={{ marginBottom: 10 }}><span className="muted">{t(`Days past due date, as of ${fmtDate(d.as_of)}. Unapplied payments reduce the total.`, `الأيام المتأخرة عن تاريخ الاستحقاق، كما في ${fmtDate(d.as_of)}. المدفوعات غير المطبّقة تُخصم من الإجمالي.`)}</span><span style={{ flex: 1 }} /><Export name={r} rows={d.rows} cols={cols} /></div>
      <table className="data"><thead><tr><th>{t('Partner', 'الطرف')}</th>{r === 'ar-aging' && <th>{t('Sales rep', 'المندوب')}</th>}{d.buckets.map((b: string) => <th key={b} className="num">{B[b]}</th>)}<th className="num">{t('Unapplied', 'غير مطبّق')}</th><th className="num">{t('Total', 'الإجمالي')}</th>{ecl && <th className="num">{t('ECL provision', 'مخصص خسائر الائتمان المتوقعة')}</th>}</tr></thead>
        <tbody>{d.rows.map((x: any) => <tr key={x.partner_id}><td>{x.code} {x.partner}</td>{r === 'ar-aging' && <td className="muted">{repName(x.sales_rep_id)}</td>}{d.buckets.map((b: string) => <td key={b} className="num" style={{ color: b !== 'current' && num(x[b]) > 0 ? 'var(--bad)' : undefined }}>{num(x[b]) ? M(x[b]) : '—'}</td>)}<td className="num">{x.unallocated ? `(${M(x.unallocated)})` : '—'}</td><td className="num"><b>{M(x.total)}</b></td>{ecl && <td className="num">{num(x.ecl_provision) ? M(x.ecl_provision) : '—'}</td>}</tr>)}</tbody>
        <tfoot><tr><td>{t('Total', 'الإجمالي')}</td>{d.buckets.map((b: string) => <td key={b} className="num">{M(d.totals[b])}</td>)}<td className="num">{M(d.totals.unallocated)}</td><td className="num">{M(d.totals.total)}</td>{ecl && <td className="num">{M(d.totals.ecl_provision)}</td>}</tr></tfoot></table>
      {ecl && <p className="muted">{t('ECL provision = each bucket × its rate (Settings → Default accounts). Writing off a specific invoice (Invoices → open an invoice → Write off) posts a separate bad-debt entry and removes it from this report.', 'مخصص خسائر الائتمان المتوقعة = كل فئة × نسبتها (الإعدادات ← الحسابات الافتراضية). كتابة فاتورة محددة كخسارة (الفواتير ← فتح فاتورة ← كتابة كخسارة) يسجل قيد ديون معدومة منفصل ويزيلها من هذا التقرير.')}</p>}
    </>
  }
  if (r === 'cash-flow') {
    const cfCols = [{ key: 'section', title: t('Section', 'القسم') }, { key: 'label', title: t('Line', 'السطر') }, { key: 'amount', title: t('Amount', 'المبلغ') }]
    const cfRows = [
      { section: t('Operating activities', 'الأنشطة التشغيلية'), label: t('Net profit / (loss) for the period', 'صافي الربح / (الخسارة) للفترة'), amount: d.net_profit },
      ...([[t('Operating activities', 'الأنشطة التشغيلية'), d.operating], [t('Investing activities', 'الأنشطة الاستثمارية'), d.investing], [t('Financing activities', 'الأنشطة التمويلية'), d.financing]] as const)
        .flatMap(([section, s]) => s.rows.map((x: any) => ({ section, label: x.label, amount: x.amount }))),
      { section: t('Totals', 'الإجماليات'), label: t('Net change in cash', 'صافي التغير في النقدية'), amount: d.net_change },
      { section: t('Totals', 'الإجماليات'), label: t('Cash at beginning of period', 'النقدية في بداية الفترة'), amount: d.opening_cash },
      { section: t('Totals', 'الإجماليات'), label: t('Cash at end of period', 'النقدية في نهاية الفترة'), amount: d.closing_cash },
    ]
    return <>
      <div className="row" style={{ marginBottom: 10 }}><span className={`badge ${d.reconciled ? 'ok' : 'bad'}`}>{d.reconciled ? t('✓ Reconciles to the actual change in cash', '✓ يتفق مع التغير الفعلي في النقدية') : t(`✗ Actual change ${M(d.actual_cash_change)}`, `✗ التغير الفعلي ${M(d.actual_cash_change)}`)}</span><span className="muted">{t('Indirect method (EAS 4)', 'الطريقة غير المباشرة (معيار المحاسبة المصري 4)')}</span><span style={{ flex: 1 }} /><Export name="cash-flow" rows={cfRows} cols={cfCols} /></div>
      <table className="data"><tbody>
        <CashFlowSection title={t('Operating activities', 'الأنشطة التشغيلية')} s={d.operating} first={<tr><td style={{ paddingInlineStart: 28 }}>{t('Net profit / (loss) for the period', 'صافي الربح / (الخسارة) للفترة')}</td><td className="num">{M(d.net_profit)}</td></tr>} />
        <CashFlowSection title={t('Investing activities', 'الأنشطة الاستثمارية')} s={d.investing} /><CashFlowSection title={t('Financing activities', 'الأنشطة التمويلية')} s={d.financing} />
      </tbody><tfoot><tr><td>{t('Net change in cash', 'صافي التغير في النقدية')}</td><td className="num">{M(d.net_change)}</td></tr><tr><td>{t('Cash at beginning of period', 'النقدية في بداية الفترة')}</td><td className="num">{M(d.opening_cash)}</td></tr><tr><td>{t('Cash at end of period', 'النقدية في نهاية الفترة')}</td><td className="num">{M(d.closing_cash)}</td></tr></tfoot></table>
    </>
  }
  if (r === 'vat-return') {
    const cols = [{ key: 'scope', title: t('Scope', 'النطاق') }, { key: 'name', title: t('Tax code', 'رمز الضريبة') }, { key: 'eta', title: 'ETA' }, { key: 'rate', title: t('Rate', 'النسبة') }, { key: 'base', title: t('Taxable value', 'القيمة الخاضعة للضريبة') }, { key: 'tax', title: t('VAT', 'ضريبة القيمة المضافة') }]
    return <>
      <div className="row" style={{ marginBottom: 10 }}><span style={{ flex: 1 }} /><Export name="vat-return" rows={d.rows} cols={cols} /></div>
      <table className="data"><thead><tr><th>{t('Scope', 'النطاق')}</th><th>{t('Tax code', 'رمز الضريبة')}</th><th>ETA</th><th className="num">{t('Rate', 'النسبة')}</th><th className="num">{t('Taxable value', 'القيمة الخاضعة للضريبة')}</th><th className="num">{t('VAT', 'ضريبة القيمة المضافة')}</th></tr></thead>
        <tbody>{d.rows.map((x: any) => <tr key={x.code}><td>{x.scope === 'sale' ? t('Sales (output)', 'مبيعات (مخرجات)') : t('Purchases (input)', 'مشتريات (مدخلات)')}</td><td>{x.name}</td><td className="mono">{x.eta}</td><td className="num">{num(x.rate)}%</td><td className="num">{M(x.base)}</td><td className="num">{M(x.tax)}</td></tr>)}</tbody>
        <tfoot><tr><td colSpan={5}>{t('Output VAT', 'ضريبة المخرجات')}</td><td className="num">{M(d.output_vat)}</td></tr><tr><td colSpan={5}>{t('Input VAT', 'ضريبة المدخلات')}</td><td className="num">({M(d.input_vat)})</td></tr><tr><td colSpan={5}>{t('Net VAT', 'صافي ضريبة القيمة المضافة')} {d.position}</td><td className="num">{M(d.net_vat)}</td></tr></tfoot></table>
      <p className="muted">{d.note}</p>
      {d.refund_status && <div className={`alert ${d.refund_status.refund_eligible ? 'ok' : 'info'}`} style={{ marginTop: 10 }}>
        {d.refund_status.refund_eligible ? '✓ ' : ''}{d.refund_status.note}
      </div>}
    </>
  }
  if (r === 'withholding' || r === 'withholding-customers') {
    const cols = ['partner', 'tax_number', 'national_id', 'tax', 'eta_subtype', 'rate', 'base', 'withheld'].map((k) => ({ key: k, title: label(k) }))
    return <>
      <div className="row" style={{ marginBottom: 10 }}><span className={`badge ${num(d.total_withheld) === num(d.gl_movement) ? 'ok' : 'bad'}`}>{num(d.total_withheld) === num(d.gl_movement) ? t('✓ Agrees with the GL account', '✓ يتفق مع حساب دفتر الأستاذ العام') : t(`✗ GL movement ${M(d.gl_movement)}`, `✗ حركة دفتر الأستاذ العام ${M(d.gl_movement)}`)}</span><span style={{ flex: 1 }} /><Export name={r} rows={d.rows} cols={cols} /></div>
      <table className="data"><thead><tr><th>{r === 'withholding' ? t('Vendor', 'المورد') : t('Customer', 'العميل')}</th><th>{t('Tax reg. no.', 'رقم التسجيل الضريبي')}</th><th>{t('Type', 'النوع')}</th><th>{t('ETA code', 'رمز الفاتورة الإلكترونية')}</th><th className="num">{t('Rate', 'النسبة')}</th><th className="num">{t('Base', 'الوعاء')}</th><th className="num">{t('Withheld', 'المستقطع')}</th><th>{t('Documents', 'المستندات')}</th></tr></thead>
        <tbody>{d.rows.map((x: any, i: number) => <tr key={i}><td>{x.partner}</td><td className="mono">{x.tax_number || x.national_id}</td><td>{x.tax}</td><td className="mono">{x.eta_subtype}</td><td className="num">{num(x.rate)}%</td><td className="num">{M(x.base)}</td><td className="num">{M(x.withheld)}</td><td className="muted">{x.documents.join(', ')}</td></tr>)}</tbody>
        <tfoot><tr><td colSpan={6}>{t('Total withheld', 'إجمالي المستقطع')}</td><td className="num">{M(d.total_withheld)}</td><td /></tr></tfoot></table>
      <p className="muted">{d.note}</p>
    </>
  }
  if (r === 'vat') {
    const cols = [{ key: 'name', title: t('Tax code', 'رمز الضريبة') }, { key: 'scope', title: t('Scope', 'النطاق') }, { key: 'rate', title: t('Rate', 'النسبة') }, { key: 'taxable_base', title: t('Taxable base', 'الوعاء الضريبي') }, { key: 'tax_amount', title: t('Tax', 'الضريبة') }]
    return <>
      <div className="row" style={{ marginBottom: 10 }}><span style={{ flex: 1 }} /><Export name="vat" rows={d.rows} cols={cols} /></div>
      <table className="data"><thead><tr><th>{t('Tax code', 'رمز الضريبة')}</th><th>{t('Scope', 'النطاق')}</th><th className="num">{t('Rate', 'النسبة')}</th><th className="num">{t('Taxable base', 'الوعاء الضريبي')}</th><th className="num">{t('Tax', 'الضريبة')}</th></tr></thead>
        <tbody>{d.rows.map((x: any) => <tr key={x.tax}><td>{x.name}</td><td>{label(x.scope)}</td><td className="num">{num(x.rate)}%</td><td className="num">{M(x.taxable_base)}</td><td className="num">{M(x.tax_amount)}</td></tr>)}</tbody>
        <tfoot><tr><td colSpan={4}>{t('Output VAT (sales)', 'ضريبة المخرجات (المبيعات)')}</td><td className="num">{M(d.output_tax)}</td></tr><tr><td colSpan={4}>{t('Input VAT (purchases)', 'ضريبة المدخلات (المشتريات)')}</td><td className="num">({M(d.input_tax)})</td></tr><tr><td colSpan={4}>{t('Net VAT payable / (refundable)', 'صافي ضريبة القيمة المضافة المستحقة / (المستردة)')}</td><td className="num">{M(d.net_payable)}</td></tr></tfoot></table>
    </>
  }
  if (r === 'subledger-reconciliation') {
    const cols = [{ key: 'type', title: t('Type', 'النوع') }, { key: 'subledger', title: t('Sub-ledger', 'دفتر الأستاذ المساعد') }, { key: 'general_ledger', title: t('General ledger', 'دفتر الأستاذ العام') }, { key: 'difference', title: t('Difference', 'الفرق') }]
    const rows = (['receivable', 'payable'] as const).map((k) => ({ type: k === 'receivable' ? t('Accounts receivable', 'ذمم العملاء') : t('Accounts payable', 'ذمم الموردين'), subledger: d[k].subledger, general_ledger: d[k].general_ledger, difference: d[k].difference }))
    return <div className="stack">
      <div className="row"><span style={{ flex: 1 }} /><Export name="subledger-reconciliation" rows={rows} cols={cols} /></div>
      <div className="grid two">{(['receivable', 'payable'] as const).map((k) => <div key={k} className="card card-body stack">
        <h2>{k === 'receivable' ? t('Accounts receivable', 'ذمم العملاء') : t('Accounts payable', 'ذمم الموردين')} <span className={`badge ${d[k].reconciled ? 'ok' : 'bad'}`}>{d[k].reconciled ? t('✓ Reconciled', '✓ متطابق') : t('✗ Difference', '✗ يوجد فرق')}</span></h2>
        <dl className="kv"><dt>{t('Sub-ledger (open documents)', 'دفتر الأستاذ المساعد (المستندات المفتوحة)')}</dt><dd className="num">{M(d[k].subledger)}</dd><dt>{t('General ledger control', 'حساب الرقابة بدفتر الأستاذ العام')}</dt><dd className="num">{M(d[k].general_ledger)}</dd><dt>{t('Difference', 'الفرق')}</dt><dd className="num">{M(d[k].difference)}</dd></dl></div>)}</div>
    </div>
  }
  if (r === 'inventory-valuation') {
    const ok = num(d.total_value) === num(d.general_ledger_value)
    const cols = ['sku', 'name', 'category', 'cost_method', 'quantity', 'average_cost', 'value'].map((k) => ({ key: k, title: label(k) }))
    return <>
      <div className="row" style={{ marginBottom: 10 }}><span className={`badge ${ok ? 'ok' : 'bad'}`}>{ok ? t('✓ Stock valuation equals GL inventory accounts', '✓ تقييم المخزون يساوي حسابات المخزون بدفتر الأستاذ العام') : t(`✗ GL shows ${M(d.general_ledger_value)}`, `✗ دفتر الأستاذ العام يُظهر ${M(d.general_ledger_value)}`)}</span><span style={{ flex: 1 }} /><Export name="inventory-valuation" rows={d.rows} cols={cols} /></div>
      <table className="data"><thead><tr><th>{t('SKU', 'رمز المنتج')}</th><th>{t('Product', 'المنتج')}</th><th>{t('Category', 'الفئة')}</th><th>{t('Method', 'الطريقة')}</th><th className="num">{t('Qty', 'الكمية')}</th><th className="num">{t('Avg cost', 'متوسط التكلفة')}</th><th className="num">{t('Value', 'القيمة')}</th></tr></thead>
        <tbody>{d.rows.map((x: any) => <tr key={x.product_id}><td className="mono">{x.sku}</td><td>{x.name}</td><td>{x.category}</td><td>{x.cost_method.toUpperCase()}</td><td className="num">{num(x.quantity)}</td><td className="num">{money(x.average_cost, undefined, 4)}</td><td className="num">{M(x.value)}</td></tr>)}</tbody>
        <tfoot><tr><td colSpan={6}>{t('Total', 'الإجمالي')}</td><td className="num">{M(d.total_value)}</td></tr></tfoot></table>
    </>
  }
  if (r === 'liquidity') {
    const cols = ['label', 'amount'].map((k) => ({ key: k, title: label(k) }))
    const rows = [
      { label: t('Cash & bank (GL)', 'النقدية والبنوك (دفتر الأستاذ العام)'), amount: d.cash_and_bank },
      { label: t('Receivables due soon', 'ذمم عملاء مستحقة قريباً'), amount: d.receivables_due_soon }, { label: t('Receivables overdue', 'ذمم عملاء متأخرة'), amount: d.receivables_overdue },
      { label: t('Payables due soon', 'ذمم موردين مستحقة قريباً'), amount: d.payables_due_soon }, { label: t('Payables overdue', 'ذمم موردين متأخرة'), amount: d.payables_overdue },
      { label: t(`Projected cash by ${fmtDate(d.horizon_date)}`, `النقدية المتوقعة حتى ${fmtDate(d.horizon_date)}`), amount: d.projected_cash_base_currency },
    ]
    const chequeRows = (dir: 'receivable' | 'payable') => Object.entries(d[`cheques_${dir}_by_currency`] as Record<string, string>)
    return <div className="stack">
      <div className="row" style={{ marginBottom: 10 }}><span className="muted">{t(`As of ${fmtDate(d.as_of)} · next ${d.horizon_days} days (to ${fmtDate(d.horizon_date)})`, `كما في ${fmtDate(d.as_of)} · خلال ${d.horizon_days} يوماً القادمة (حتى ${fmtDate(d.horizon_date)})`)}</span><span style={{ flex: 1 }} /><Export name="liquidity" rows={rows} cols={cols} /></div>
      <table className="data"><tbody>
        <tr className="group"><td colSpan={2}>{t('Cash position', 'الوضع النقدي')}</td></tr>
        <tr><td style={{ paddingInlineStart: 28 }}>{t('Cash & bank (GL balance, today)', 'النقدية والبنوك (رصيد دفتر الأستاذ العام، اليوم)')}</td><td className="num">{M(d.cash_and_bank)}</td></tr>
        <tr className="group"><td colSpan={2}>{t('Receivables', 'ذمم العملاء')} ({M(d.receivables_total)} {t('total open', 'إجمالي مفتوح')})</td></tr>
        <tr><td style={{ paddingInlineStart: 28 }}>{t('Due within the horizon', 'مستحق خلال الأفق الزمني')}</td><td className="num">{M(d.receivables_due_soon)}</td></tr>
        <tr><td style={{ paddingInlineStart: 28 }}>{t('Already overdue', 'متأخر بالفعل')}</td><td className="num" style={{ color: 'var(--bad)' }}>{M(d.receivables_overdue)}</td></tr>
        <tr className="group"><td colSpan={2}>{t('Payables', 'ذمم الموردين')} ({M(d.payables_total)} {t('total open', 'إجمالي مفتوح')})</td></tr>
        <tr><td style={{ paddingInlineStart: 28 }}>{t('Due within the horizon', 'مستحق خلال الأفق الزمني')}</td><td className="num">({M(d.payables_due_soon)})</td></tr>
        <tr><td style={{ paddingInlineStart: 28 }}>{t('Already overdue', 'متأخر بالفعل')}</td><td className="num" style={{ color: 'var(--bad)' }}>({M(d.payables_overdue)})</td></tr>
      </tbody><tfoot><tr><td>{t('Projected cash by', 'النقدية المتوقعة حتى')} {fmtDate(d.horizon_date)}</td><td className="num"><b>{M(d.projected_cash_base_currency)}</b></td></tr></tfoot></table>
      <div className="grid two">
        <div className="card card-body stack"><h3>{t('Cheques receivable (in hand / deposited, due within horizon)', 'شيكات القبض (في الحيازة / مودعة، مستحقة خلال الأفق الزمني)')}</h3>
          {chequeRows('receivable').length ? chequeRows('receivable').map(([cur, amt]) => <div key={cur} className="row"><span>{cur}</span><span style={{ flex: 1 }} /><b>{money(amt)}</b></div>) : <span className="muted">{t('None', 'لا يوجد')}</span>}</div>
        <div className="card card-body stack"><h3>{t('Cheques payable (issued, due within horizon)', 'شيكات الدفع (صادرة، مستحقة خلال الأفق الزمني)')}</h3>
          {chequeRows('payable').length ? chequeRows('payable').map(([cur, amt]) => <div key={cur} className="row"><span>{cur}</span><span style={{ flex: 1 }} /><b>{money(amt)}</b></div>) : <span className="muted">{t('None', 'لا يوجد')}</span>}</div>
      </div>
      <p className="muted">{t('Cheque amounts are shown per their own currency and are not converted into the base-currency figures above -- treat them as an indicative guide, not a number to add onto the cash position.', 'تُعرض مبالغ الشيكات بعملتها الأصلية ولا تُحوَّل إلى أرقام العملة الأساسية أعلاه -- تعامل معها كدليل إرشادي، لا كرقم يُضاف إلى الوضع النقدي.')}</p>
    </div>
  }
  if (r === 'petty-cash') {
    const cols = ['code', 'name', 'account', 'custodian', 'float_amount', 'balance', 'topup_amount'].map((k) => ({ key: k, title: label(k) }))
    return <>
      <div className="row" style={{ marginBottom: 10 }}><span className="muted">{t(`Imprest / petty-cash funds as of ${fmtDate(d.as_of)}`, `عهد / صناديق المصروفات النثرية كما في ${fmtDate(d.as_of)}`)}</span><span style={{ flex: 1 }} /><Export name="petty-cash" rows={d.rows} cols={cols} /></div>
      <table className="data"><thead><tr><th>{t('Journal', 'اليومية')}</th><th>{t('Account', 'الحساب')}</th><th>{t('Custodian', 'أمين العهدة')}</th><th className="num">{t('Float / ceiling', 'العهدة / السقف')}</th><th className="num">{t('Balance', 'الرصيد')}</th><th>{t('Status', 'الحالة')}</th><th className="num">{t('Top-up due', 'تعبئة مستحقة')}</th></tr></thead>
        <tbody>{d.rows.map((x: any) => <tr key={x.journal_id}><td>{x.code} {x.name}</td><td className="mono">{x.account}</td><td>{x.custodian ?? '—'}</td><td className="num">{M(x.float_amount)}</td><td className="num">{M(x.balance)}</td>
          <td>{x.due_for_topup ? <span className="badge bad">{t('Due for top-up', 'مستحقة للتعبئة')}</span> : x.due_for_replenish ? <span className="badge warn">{t('Replenish soon', 'تعبئة قريباً')}</span> : <span className="badge ok">{t('OK', 'سليم')}</span>}</td>
          <td className="num">{x.due_for_topup ? M(x.topup_amount) : '—'}</td></tr>)}</tbody></table>
      {!d.rows.length && <p className="muted">{t('No journals are marked as imprest / petty-cash funds. Mark one in Settings → Journals.', 'لا توجد يوميات محددة كعهد / صناديق مصروفات نثرية. حدد واحدة من الإعدادات ← اليوميات.')}</p>}
    </>
  }
  if (r === 'ecl-receivables') {
    const B = lang === 'ar'
      ? { current: 'غير مستحق', '1_30': '1–30', '31_60': '31–60', '61_90': '61–90', over_90: '90+' } as Record<string, string>
      : { current: 'Not due', '1_30': '1–30', '31_60': '31–60', '61_90': '61–90', over_90: '90+' } as Record<string, string>
    const buckets = Object.keys(d.rates)
    const cols = [{ key: 'code', title: t('Code', 'الرمز') }, { key: 'partner', title: t('Partner', 'الطرف') }, ...buckets.map((b) => ({ key: b, title: B[b] })), { key: 'total_balance', title: t('Total balance', 'إجمالي الرصيد') }, { key: 'total_provision', title: t('Provision', 'المخصص') }]
    const rows = d.rows.map((x: any) => ({ code: x.code, partner: x.partner, ...Object.fromEntries(buckets.map((b) => [b, x.buckets[b].provision])), total_balance: x.total_balance, total_provision: x.total_provision }))
    return <>
      <div className="row" style={{ marginBottom: 10 }}><span className="muted">{t(`As of ${fmtDate(d.as_of)} · rates: `, `كما في ${fmtDate(d.as_of)} · النسب: `)}{buckets.map((b) => `${B[b]} ${num(d.rates[b])}%`).join(' · ')}</span><span style={{ flex: 1 }} /><Export name="ecl-receivables" rows={rows} cols={cols} /></div>
      <table className="data"><thead><tr><th>{t('Partner', 'الطرف')}</th>{buckets.map((b) => <th key={b} className="num">{B[b]} {t('provision', 'المخصص')}</th>)}<th className="num">{t('Balance', 'الرصيد')}</th><th className="num">{t('Provision', 'المخصص')}</th></tr></thead>
        <tbody>{d.rows.map((x: any) => <tr key={x.partner_id}><td>{x.code} {x.partner}</td>{buckets.map((b) => <td key={b} className="num">{num(x.buckets[b].provision) ? M(x.buckets[b].provision) : '—'}</td>)}<td className="num">{M(x.total_balance)}</td><td className="num"><b>{M(x.total_provision)}</b></td></tr>)}</tbody>
        <tfoot><tr><td>{t('Total', 'الإجمالي')}</td>{buckets.map((b) => <td key={b} />)}<td className="num">{M(d.total_balance)}</td><td className="num">{M(d.total_provision)}</td></tr></tfoot></table>
      <p className="muted">{t('Provision = each AR aging bucket × its ECL rate (Settings → Default accounts). Rates default to 0%, so an all-zero provision means no rates have been set yet.', 'المخصص = كل فئة عمرية لذمم العملاء × نسبة الخسائر المتوقعة الخاصة بها (الإعدادات ← الحسابات الافتراضية). النسب الافتراضية 0٪، فمخصص صفري بالكامل يعني أن النسب لم تُحدد بعد.')}</p>
    </>
  }
  if (r === 'related-parties') {
    const cols = ['account', 'account_name', 'partner', 'balance'].map((k) => ({ key: k, title: label(k) }))
    return <>
      <div className="row" style={{ marginBottom: 10 }}><span className="muted">{t(`Due from/to related companies as of ${fmtDate(d.as_of)}`, `مستحق من/إلى شركات ذات علاقة كما في ${fmtDate(d.as_of)}`)}</span><span style={{ flex: 1 }} /><Export name="related-parties" rows={d.rows} cols={cols} /></div>
      <table className="data"><thead><tr><th>{t('Account', 'الحساب')}</th><th>{t('Related company', 'الشركة ذات العلاقة')}</th><th className="num">{t('Balance', 'الرصيد')}</th></tr></thead>
        <tbody>{d.rows.map((x: any, i: number) => <tr key={i}><td className="mono">{x.account} {x.account_name}</td><td>{x.partner}</td><td className="num">{M(x.balance)}</td></tr>)}</tbody></table>
      {!d.rows.length && <p className="muted">{t('No related-party balances found. Postings to these accounts need a related-company partner on the line to show up here.', 'لا توجد أرصدة أطراف ذات علاقة. يجب تحديد الشركة ذات العلاقة على السطر حتى تظهر هنا.')}</p>}
    </>
  }
  if (r === 'related-party-disclosure') {
    const cols = ['account', 'account_name', 'partner', 'relationship', 'balance'].map((k) => ({ key: k, title: label(k) }))
    return <>
      <div className="row" style={{ marginBottom: 10 }}><span className="muted">{t(`All related-party balances as of ${fmtDate(d.as_of)} -- group companies and any partner flagged as a related party`, `جميع أرصدة الأطراف ذات العلاقة كما في ${fmtDate(d.as_of)} -- شركات المجموعة وأي طرف محدد كطرف ذي علاقة`)}</span><span style={{ flex: 1 }} /><Export name="related-party-disclosure" rows={d.rows} cols={cols} /></div>
      <table className="data"><thead><tr><th>{t('Partner', 'الطرف')}</th><th>{t('Relationship', 'طبيعة العلاقة')}</th><th>{t('Account', 'الحساب')}</th><th className="num">{t('Balance', 'الرصيد')}</th></tr></thead>
        <tbody>{d.rows.map((x: any, i: number) => <tr key={i}><td>{x.partner}</td><td>{x.relationship}</td><td className="mono">{x.account} {x.account_name}</td><td className="num">{M(x.balance)}</td></tr>)}</tbody></table>
      {!d.rows.length && <p className="muted">{t('No related-party balances found. Flag partners as a group company or related party on their Partner record.', 'لا توجد أرصدة أطراف ذات علاقة. حدد الأطراف كشركة مجموعة أو طرف ذي علاقة في بطاقة الطرف.')}</p>}
    </>
  }
  if (r === 'agency-profitability') {
    const cols = ['code', 'name', 'revenue', 'cost_of_sales', 'gross_profit', 'total_expense', 'net_profit', 'margin_pct'].map((k) => ({ key: k, title: label(k) }))
    return <>
      <div className="row" style={{ marginBottom: 10 }}><span className="muted">{t('Income, cost of sales and expenses by agency (cost center), with margin', 'الإيراد وتكلفة المبيعات والمصروفات حسب التوكيل (مركز التكلفة) مع الهامش')}</span><span style={{ flex: 1 }} /><Export name="agency-profitability" rows={d.rows} cols={cols} /></div>
      <table className="data"><thead><tr><th>{t('Agency', 'التوكيل')}</th><th className="num">{t('Revenue', 'الإيراد')}</th><th className="num">{t('Cost of sales', 'تكلفة المبيعات')}</th><th className="num">{t('Gross profit', 'إجمالي الربح')}</th><th className="num">{t('Expenses', 'المصروفات')}</th><th className="num">{t('Net profit', 'صافي الربح')}</th><th className="num">{t('Margin', 'الهامش')}</th></tr></thead>
        <tbody>{d.rows.map((x: any) => <tr key={x.cost_center_id}><td className="mono">{x.code} {x.name}</td><td className="num">{M(x.revenue)}</td><td className="num">{M(x.cost_of_sales)}</td><td className="num">{M(x.gross_profit)}</td><td className="num">{M(x.total_expense)}</td><td className="num"><b>{M(x.net_profit)}</b></td><td className="num">{x.margin_pct ? `${x.margin_pct}%` : '—'}</td></tr>)}</tbody>
        <tfoot><tr><td>{t('Consolidated (whole company)', 'موحّد (الشركة بالكامل)')}</td><td className="num">{M(d.consolidated.revenue)}</td><td className="num">{M(d.consolidated.cost_of_sales)}</td><td className="num">{M(d.consolidated.gross_profit)}</td><td className="num">{M(d.consolidated.total_expense)}</td><td className="num"><b>{M(d.consolidated.net_profit)}</b></td><td /></tr></tfoot></table>
      {!d.rows.length && <p className="muted">{t('No cost centers set up yet. Add agencies as cost centers in Settings.', 'لا توجد مراكز تكلفة بعد. أضف التوكيلات كمراكز تكلفة في الإعدادات.')}</p>}
    </>
  }
  if (r === 'sales-by-rep') {
    const cols = ['code', 'name', 'sales', 'collections'].map((k) => ({ key: k, title: label(k) }))
    return <>
      <div className="row" style={{ marginBottom: 10 }}><span className="muted">{t('Posted customer sales (net of credit notes) and collections, by sales representative', 'المبيعات المرحّلة للعملاء (بالصافي بعد الإشعارات الدائنة) والتحصيلات، حسب مندوب المبيعات')}</span><span style={{ flex: 1 }} /><Export name="sales-by-rep" rows={d.rows} cols={cols} /></div>
      <table className="data"><thead><tr><th>{t('Sales rep', 'المندوب')}</th><th className="num">{t('Sales', 'المبيعات')}</th><th className="num">{t('Collections', 'التحصيلات')}</th></tr></thead>
        <tbody>{d.rows.map((x: any, i: number) => <tr key={i}><td className="mono">{x.code} {x.name}</td><td className="num">{M(x.sales)}</td><td className="num">{M(x.collections)}</td></tr>)}</tbody>
        <tfoot><tr><td>{t('Total', 'الإجمالي')}</td><td className="num"><b>{M(d.totals.sales)}</b></td><td className="num"><b>{M(d.totals.collections)}</b></td></tr></tfoot></table>
      {!d.rows.length && <p className="muted">{t('No posted sales or collections in this date range.', 'لا توجد مبيعات أو تحصيلات مرحّلة في هذا النطاق الزمني.')}</p>}
    </>
  }
  if (r === 'post-close-entries') {
    const cols = ['period', 'entry_number', 'entry_date', 'narration', 'amount', 'reason', 'requested_by', 'posted_by'].map((k) => ({ key: k, title: label(k) }))
    return <>
      <div className="row" style={{ marginBottom: 10 }}><span className="muted">{t('Entries posted into a period after it was closed, requiring an approved posting-override request.', 'قيود رُحّلت إلى فترة بعد إقفالها، بموجب طلب تجاوز معتمد.')}</span><span style={{ flex: 1 }} /><Export name="post-close-entries" rows={d.rows} cols={cols} /></div>
      <table className="data"><thead><tr><th>{t('Period', 'الفترة')}</th><th>{t('Entry', 'القيد')}</th><th>{t('Date', 'التاريخ')}</th><th>{t('Narration', 'البيان')}</th><th className="num">{t('Amount', 'المبلغ')}</th><th>{t('Reason', 'السبب')}</th><th>{t('Requested by', 'طلب بواسطة')}</th><th>{t('Posted by', 'رحّل بواسطة')}</th></tr></thead>
        <tbody>{d.rows.map((x: any) => <tr key={x.entry_id}><td>{x.period}</td><td className="mono">{x.entry_number}</td><td>{fmtDate(x.entry_date)}</td><td>{x.narration}</td><td className="num">{M(x.amount)}</td><td>{x.reason}</td><td>{x.requested_by}</td><td>{x.posted_by}</td></tr>)}</tbody></table>
      {!d.rows.length && <p className="muted">{t('No post-close postings in this date range.', 'لا توجد قيود بعد الإقفال في هذا النطاق الزمني.')}</p>}
    </>
  }
  return null
}
