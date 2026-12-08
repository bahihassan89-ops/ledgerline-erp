import { useState } from 'react'
import { CompanySelect } from '../components/pickers'
import { Export, PageHead, Tabs, useAction } from '../components/ui'
import { post } from '../lib/api'
import { useAuth } from '../lib/auth'
import { money, num, today, yearStart } from '../lib/format'
import { useFetch } from '../lib/hooks'
import { useLang } from '../lib/i18n'

// Cross-company reports for central roles (CEO, Central Financial Controller, Central
// Accounting Manager). See apps.ledger.views.GlobalReportView / ConsolidationEliminationView and
// apps.ledger.consolidation / apps.ledger.reports on the backend.
//
// Intercompany Reconciliation stays non-eliminating and company-independent (a reconciliation aid
// only, same documented policy as branch_income_statement). The Consolidated tabs are scoped to
// one group at a time (pick a root/parent company below) and reflect the group's elimination-
// ledger company once "Run elimination" has posted an entry for it -- the backend flags
// intercompany_eliminated: false when it hasn't, shown as a warning banner rather than a number
// that silently looks eliminated but isn't.
export default function GroupReports() {
  const { canGlobal } = useAuth()
  const { t } = useLang()
  const [tab, setTab] = useState(canGlobal('report.intercompany') ? 'intercompany-reconciliation' : 'consolidated')
  const [root, setRoot] = useState<number | null>(null)
  const [version, setVersion] = useState(0)
  const tabs: [string, string][] = [
    ...(canGlobal('report.intercompany') ? [['intercompany-reconciliation', t('Intercompany Reconciliation', 'تسوية بين الشركات')] as [string, string]] : []),
    ...(canGlobal('report.consolidated') ? [
      ['consolidated', t('Consolidated Trial Balance', 'ميزان المراجعة الموحَّد')] as [string, string],
      ['consolidated-balance-sheet', t('Consolidated Balance Sheet', 'الميزانية الموحَّدة')] as [string, string],
      ['consolidated-income-statement', t('Consolidated Income Statement', 'قائمة الدخل الموحَّدة')] as [string, string],
    ] : []),
  ]
  const needsRoot = tab !== 'intercompany-reconciliation'
  return (
    <>
      <PageHead title={t('Group Reports', 'تقارير المجموعة')} sub={t('Across every active company in the install.', 'عبر كل الشركات النشطة في هذا التثبيت.')} />
      <Tabs tabs={tabs} value={tab} onChange={setTab} />
      {needsRoot && <div className="card" style={{ marginBottom: 12 }}><div className="card-body toolbar">
        <label className="row">{t('Group (root / parent company)', 'المجموعة (الشركة الأم)')}
          <CompanySelect value={root} onChange={setRoot} allowEmpty /></label>
        <span style={{ flex: 1 }} />
        {root && <EliminationPanel root={root} onDone={() => setVersion((v) => v + 1)} />}
      </div></div>}
      {tab === 'intercompany-reconciliation' && <IntercompanyReconciliation />}
      {needsRoot && !root && <div className="card card-body empty">{t('Pick a group above to view this report.', 'اختر مجموعة أعلاه لعرض هذا التقرير.')}</div>}
      {tab === 'consolidated' && root && <Consolidated root={root} version={version} />}
      {tab === 'consolidated-balance-sheet' && root && <ConsolidatedStatement root={root} report="consolidated-balance-sheet" version={version} />}
      {tab === 'consolidated-income-statement' && root && <ConsolidatedStatement root={root} report="consolidated-income-statement" version={version} />}
    </>
  )
}

function M(v: any) { return money(v) }

function EliminationPanel({ root, onDone }: { root: number; onDone: () => void }) {
  const { t } = useLang()
  const { canGlobal } = useAuth()
  const { run, busy } = useAction()
  const [dateFrom, setDateFrom] = useState(yearStart())
  const [dateTo, setDateTo] = useState(today())
  if (!canGlobal('report.consolidated_eliminate')) return null
  const fire = async () => {
    if (!window.confirm(t('Post the intercompany elimination entry for this date range? This posts a real, audited journal entry into the group\'s elimination ledger, auto-reversed the next day.',
                           'ترحيل قيد حذف المعاملات بين الشركات لهذا النطاق الزمني؟ سيُرحَّل قيد محاسبي حقيقي ومُدقَّق في دفتر حذف المجموعة، ويُعكَس تلقائيًا في اليوم التالي.'))) return
    const r = await run(() => post<any>('/consolidation/eliminate/', { root, date_from: dateFrom, date_to: dateTo }),
                        t('Elimination posted', 'تم ترحيل قيد الحذف'))
    if (r) onDone()
  }
  return (
    <>
      <label className="row">{t('From', 'من')} <input type="date" value={dateFrom} onChange={(e) => setDateFrom(e.target.value)} /></label>
      <label className="row">{t('To', 'إلى')} <input type="date" value={dateTo} onChange={(e) => setDateTo(e.target.value)} /></label>
      <button disabled={busy} onClick={fire}>{t('Run elimination', 'ترحيل قيد الحذف')}</button>
    </>
  )
}

function EliminationWarning({ data }: { data: any }) {
  const { t } = useLang()
  if (!data || data.intercompany_eliminated) return null
  return <div className="alert warn">{t('No intercompany elimination has been posted for this group yet — these figures include the gross, un-eliminated intercompany balances.',
                                        'لم يُرحَّل أي قيد حذف للمعاملات بين الشركات لهذه المجموعة بعد — هذه الأرقام تشمل الأرصدة الإجمالية غير المحذوفة بين الشركات.')}</div>
}

function IntercompanyReconciliation() {
  const { t } = useLang()
  const [asOf, setAsOf] = useState(today())
  const { data, loading, error } = useFetch<any>('/global-reports/intercompany-reconciliation/', { as_of: asOf })
  const cols = [{ key: 'company', title: t('Company', 'الشركة') }, { key: 'partner', title: t('Partner', 'الطرف') }, { key: 'linked_company', title: t('Linked company', 'الشركة المرتبطة') },
    { key: 'our_balance', title: t('Our balance', 'رصيدنا') }, { key: 'their_balance', title: t('Their balance', 'رصيدهم') }, { key: 'difference', title: t('Difference', 'الفرق') }, { key: 'reconciled', title: t('Reconciled', 'مُسوّى') }]
  return (
    <div className="card">
      <div className="toolbar"><label className="row">{t('As of', 'بتاريخ')} <input type="date" value={asOf} onChange={(e) => setAsOf(e.target.value)} /></label><span style={{ flex: 1 }} />
        {data && <Export name="intercompany-reconciliation" rows={data.rows} cols={cols} />}</div>
      <div className="card-body">
        {error && <div className="alert bad">{error}</div>}
        {loading && !data ? <div className="empty">{t('Loading…', 'جارٍ التحميل…')}</div> : data && (
          data.rows.length ? <table className="data">
            <thead><tr><th>{t('Company', 'الشركة')}</th><th>{t('Partner', 'الطرف')}</th><th>{t('Linked company', 'الشركة المرتبطة')}</th><th className="num">{t('Our balance', 'رصيدنا')}</th><th className="num">{t('Their balance', 'رصيدهم')}</th><th className="num">{t('Difference', 'الفرق')}</th><th>{t('Status', 'الحالة')}</th></tr></thead>
            <tbody>{data.rows.map((r: any) => <tr key={r.partner_id}>
              <td>{r.company}</td><td>{r.partner}</td><td>{r.linked_company}{r.mirror_partner_id == null && <span className="muted"> {t('(no mirroring partner record found)', '(لا يوجد سجل طرف مرآوي)')}</span>}</td>
              <td className="num">{M(r.our_balance)}</td><td className="num">{r.their_balance != null ? M(r.their_balance) : '—'}</td><td className="num">{r.difference != null ? M(r.difference) : '—'}</td>
              <td>{r.reconciled ? <span className="badge ok">{t('✓ Agrees', '✓ متطابق')}</span> : <span className="badge bad">{t('✗ Differs', '✗ غير متطابق')}</span>}</td>
            </tr>)}</tbody>
          </table> : <div className="empty">{t('No intercompany partner links set up yet. Mark a partner as intercompany on its record and pick the company it represents.',
                                               'لا توجد روابط أطراف بين الشركات بعد. حدّد الطرف كـ "بين الشركات" في سجله واختر الشركة التي يمثلها.')}</div>
        )}
      </div>
      <p className="muted" style={{ padding: '0 16px 16px' }}>{t('Our balance = receivable − payable against that partner, from our own books. "Their balance" is read from the mirroring partner record (if any) in the linked company\'s own books. Nothing is eliminated automatically — this is a reconciliation aid only.',
                                                                   'رصيدنا = المدين − الدائن مقابل ذلك الطرف، من دفاترنا الخاصة. "رصيدهم" يُقرأ من سجل الطرف المرآوي (إن وُجد) في دفاتر الشركة المرتبطة. لا يُحذف أي شيء تلقائيًا — هذه أداة تسوية فقط.')}</p>
    </div>
  )
}

function Consolidated({ root, version }: { root: number; version: number }) {
  const { t } = useLang()
  const [dateFrom, setDateFrom] = useState(yearStart())
  const [dateTo, setDateTo] = useState(today())
  const [level, setLevel] = useState('')
  const [expanded, setExpanded] = useState<number | null>(null)
  const query: any = { root, date_from: dateFrom, date_to: dateTo }
  if (level) query.level = level
  const { data, loading, error } = useFetch<any>('/global-reports/consolidated/', query, [version])
  const COL_LABELS: Record<string, string> = { code: t('code', 'الرمز'), name: t('name', 'الاسم'), opening: t('opening', 'الافتتاحي'), debit: t('debit', 'مدين'), credit: t('credit', 'دائن'), closing: t('closing', 'الختامي') }
  const cols = ['code', 'name', 'opening', 'debit', 'credit', 'closing'].map((k) => ({ key: k, title: COL_LABELS[k] }))
  return (
    <div className="stack">
      <div className="card">
        <div className="toolbar">
          <label className="row">{t('From', 'من')} <input type="date" value={dateFrom} onChange={(e) => setDateFrom(e.target.value)} /></label>
          <label className="row">{t('To', 'إلى')} <input type="date" value={dateTo} onChange={(e) => setDateTo(e.target.value)} /></label>
          <select value={level} onChange={(e) => setLevel(e.target.value)}><option value="">{t('All levels', 'كل المستويات')}</option>{[1, 2, 3, 4].map((l) => <option key={l} value={l}>{t(`Up to level ${l}`, `حتى المستوى ${l}`)}</option>)}</select>
          <span style={{ flex: 1 }} />{data && <Export name="consolidated-trial-balance" rows={data.consolidated.rows} cols={cols} />}
        </div>
        <div className="card-body">
          {error && <div className="alert bad">{error}</div>}
          <EliminationWarning data={data} />
          {loading && !data ? <div className="empty">{t('Loading…', 'جارٍ التحميل…')}</div> : data && (
            <table className="data">
              <thead><tr><th>{t('Code', 'الرمز')}</th><th>{t('Account', 'الحساب')}</th><th className="num">{t('Opening', 'الافتتاحي')}</th><th className="num">{t('Debit', 'مدين')}</th><th className="num">{t('Credit', 'دائن')}</th><th className="num">{t('Closing', 'الختامي')}</th></tr></thead>
              <tbody>{data.consolidated.rows.map((r: any) => <tr key={r.code}><td className="mono">{r.code}</td><td>{r.name}</td><td className="num">{M(r.opening)}</td><td className="num">{M(r.debit)}</td><td className="num">{M(r.credit)}</td><td className="num">{M(r.closing)}</td></tr>)}</tbody>
              <tfoot><tr><td colSpan={2}>{t('Total', 'الإجمالي')}</td><td className="num">{M(data.consolidated.totals.opening)}</td><td className="num">{M(data.consolidated.totals.debit)}</td><td className="num">{M(data.consolidated.totals.credit)}</td><td className="num">{M(data.consolidated.totals.closing)}</td></tr></tfoot>
            </table>
          )}
        </div>
      </div>
      <p className="muted">{t("Rows merge by account code across the group's companies plus its elimination ledger (once eliminations have been posted), so this assumes every company shares one chart-of-accounts template.",
                              'تُدمَج الصفوف حسب رمز الحساب عبر شركات المجموعة بالإضافة إلى دفتر حذف المجموعة (بعد ترحيل قيود الحذف)، فهذا يفترض أن كل الشركات تشترك في نموذج دليل حسابات واحد.')}</p>
      {data && <div className="stack">
        <h3>{t('By company', 'حسب الشركة')}</h3>
        {data.companies.map((c: any) => (
          <div className="card" key={c.company_id}>
            <div className="card-head" style={{ cursor: 'pointer' }} onClick={() => setExpanded(expanded === c.company_id ? null : c.company_id)}>
              <h2>{c.company}</h2><span className={`badge ${c.trial_balance.balanced ? 'ok' : 'bad'}`}>{c.trial_balance.balanced ? t('✓ Balanced', '✓ متوازن') : t('✗ Out of balance', '✗ غير متوازن')}</span>
              <span style={{ flex: 1 }} /><span className="muted">{t(`${num(c.trial_balance.rows.length)} accounts`, `${num(c.trial_balance.rows.length)} حساب`)}</span>
            </div>
            {expanded === c.company_id && <table className="data">
              <thead><tr><th>{t('Code', 'الرمز')}</th><th>{t('Account', 'الحساب')}</th><th className="num">{t('Opening', 'الافتتاحي')}</th><th className="num">{t('Debit', 'مدين')}</th><th className="num">{t('Credit', 'دائن')}</th><th className="num">{t('Closing', 'الختامي')}</th></tr></thead>
              <tbody>{c.trial_balance.rows.map((r: any) => <tr key={r.account_id}><td className="mono">{r.code}</td><td>{r.name}</td><td className="num">{M(r.opening)}</td><td className="num">{M(r.debit)}</td><td className="num">{M(r.credit)}</td><td className="num">{M(r.closing)}</td></tr>)}</tbody>
            </table>}
          </div>
        ))}
      </div>}
    </div>
  )
}

const STATEMENT_TOTAL_LABELS: Record<string, [string, string]> = {
  current_year_result: ['Current-year result', 'نتيجة السنة الحالية'], total_assets: ['Total assets', 'إجمالي الأصول'],
  total_liabilities: ['Total liabilities', 'إجمالي الخصوم'], total_equity: ['Total equity', 'إجمالي حقوق الملكية'],
  total_liabilities_and_equity: ['Total liabilities & equity', 'إجمالي الخصوم وحقوق الملكية'],
  revenue: ['Revenue', 'الإيرادات'], cost_of_sales: ['Cost of sales', 'تكلفة المبيعات'], gross_profit: ['Gross profit', 'إجمالي الربح'],
  total_income: ['Total income', 'إجمالي الدخل'], total_expense: ['Total expense', 'إجمالي المصروفات'], net_profit: ['Net profit', 'صافي الربح'],
}

function ConsolidatedStatement({ root, report, version }: { root: number; report: 'consolidated-balance-sheet' | 'consolidated-income-statement'; version: number }) {
  const { t } = useLang()
  const isBS = report === 'consolidated-balance-sheet'
  const [asOf, setAsOf] = useState(today())
  const [dateFrom, setDateFrom] = useState(yearStart())
  const [dateTo, setDateTo] = useState(today())
  const query: any = isBS ? { root, as_of: asOf } : { root, date_from: dateFrom, date_to: dateTo }
  const { data, loading, error } = useFetch<any>(`/global-reports/${report}/`, query, [version])
  return (
    <div className="card">
      <div className="toolbar">
        {isBS ? <label className="row">{t('As of', 'بتاريخ')} <input type="date" value={asOf} onChange={(e) => setAsOf(e.target.value)} /></label> : <>
          <label className="row">{t('From', 'من')} <input type="date" value={dateFrom} onChange={(e) => setDateFrom(e.target.value)} /></label>
          <label className="row">{t('To', 'إلى')} <input type="date" value={dateTo} onChange={(e) => setDateTo(e.target.value)} /></label>
        </>}
      </div>
      <div className="card-body">
        {error && <div className="alert bad">{error}</div>}
        <EliminationWarning data={data} />
        {loading && !data ? <div className="empty">{t('Loading…', 'جارٍ التحميل…')}</div> : data && (
          <div className="stack">
            {data.consolidated.sections.map((s: any) => (
              <table className="data" key={s.class}>
                <thead><tr><th colSpan={2}>{s.label}</th><th className="num">{t('Amount', 'المبلغ')}</th></tr></thead>
                <tbody>{s.rows.map((r: any) => <tr key={r.code}><td className="mono">{r.code}</td><td>{r.name}</td><td className="num">{M(r.amount)}</td></tr>)}</tbody>
                <tfoot><tr><td colSpan={2}>{t('Total', 'الإجمالي')}</td><td className="num">{M(s.total)}</td></tr></tfoot>
              </table>
            ))}
            <table className="data">
              <tbody>{Object.keys(STATEMENT_TOTAL_LABELS).filter((k) => k in data.consolidated).map((k) => (
                <tr key={k}><td>{t(...STATEMENT_TOTAL_LABELS[k])}</td><td className="num">{M(data.consolidated[k])}</td></tr>
              ))}</tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  )
}
