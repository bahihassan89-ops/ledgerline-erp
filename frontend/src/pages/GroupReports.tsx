import { useState } from 'react'
import { Export, PageHead, Tabs } from '../components/ui'
import { useAuth } from '../lib/auth'
import { money, num, today, yearStart } from '../lib/format'
import { useFetch } from '../lib/hooks'
import { useLang } from '../lib/i18n'

// Cross-company reports for central roles (CEO, Central Financial Controller, Central
// Accounting Manager). See apps.ledger.views.GlobalReportView and
// apps.ledger.reports.intercompany_reconciliation / consolidated_trial_balance on the backend --
// both are deliberately non-eliminating (same documented policy as branch_income_statement):
// nothing here posts or removes an intercompany balance automatically, it's a reconciliation
// and reporting aid only.
export default function GroupReports() {
  const { canGlobal } = useAuth()
  const { t } = useLang()
  const [tab, setTab] = useState(canGlobal('report.intercompany') ? 'intercompany-reconciliation' : 'consolidated')
  const tabs: [string, string][] = [
    ...(canGlobal('report.intercompany') ? [['intercompany-reconciliation', t('Intercompany Reconciliation', 'تسوية بين الشركات')] as [string, string]] : []),
    ...(canGlobal('report.consolidated') ? [['consolidated', t('Consolidated', 'موحَّد')] as [string, string]] : []),
  ]
  return (
    <>
      <PageHead title={t('Group Reports', 'تقارير المجموعة')} sub={t('Across every active company in the install.', 'عبر كل الشركات النشطة في هذا التثبيت.')} />
      <Tabs tabs={tabs} value={tab} onChange={setTab} />
      {tab === 'intercompany-reconciliation' && <IntercompanyReconciliation />}
      {tab === 'consolidated' && <Consolidated />}
    </>
  )
}

function M(v: any) { return money(v) }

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

function Consolidated() {
  const { t } = useLang()
  const [dateFrom, setDateFrom] = useState(yearStart())
  const [dateTo, setDateTo] = useState(today())
  const [level, setLevel] = useState('')
  const [expanded, setExpanded] = useState<number | null>(null)
  const query: any = { date_from: dateFrom, date_to: dateTo }
  if (level) query.level = level
  const { data, loading, error } = useFetch<any>('/global-reports/consolidated/', query)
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
          {loading && !data ? <div className="empty">{t('Loading…', 'جارٍ التحميل…')}</div> : data && (
            <table className="data">
              <thead><tr><th>{t('Code', 'الرمز')}</th><th>{t('Account', 'الحساب')}</th><th className="num">{t('Opening', 'الافتتاحي')}</th><th className="num">{t('Debit', 'مدين')}</th><th className="num">{t('Credit', 'دائن')}</th><th className="num">{t('Closing', 'الختامي')}</th></tr></thead>
              <tbody>{data.consolidated.rows.map((r: any) => <tr key={r.code}><td className="mono">{r.code}</td><td>{r.name}</td><td className="num">{M(r.opening)}</td><td className="num">{M(r.debit)}</td><td className="num">{M(r.credit)}</td><td className="num">{M(r.closing)}</td></tr>)}</tbody>
              <tfoot><tr><td colSpan={2}>{t('Total', 'الإجمالي')}</td><td className="num">{M(data.consolidated.totals.opening)}</td><td className="num">{M(data.consolidated.totals.debit)}</td><td className="num">{M(data.consolidated.totals.credit)}</td><td className="num">{M(data.consolidated.totals.closing)}</td></tr></tfoot>
            </table>
          )}
        </div>
      </div>
      <p className="muted">{t("Straight sum of each company's own trial balance by account code — no intercompany balances are eliminated (see Intercompany Reconciliation to check the two sides agree) and rows merge by account code, so this assumes every company shares one chart-of-accounts template.",
                              'جمع مباشر لميزان المراجعة الخاص بكل شركة حسب رمز الحساب — لا تُحذف أي أرصدة بين الشركات (راجع تسوية بين الشركات للتحقق من تطابق الجانبين) وتُدمَج الصفوف حسب رمز الحساب، فهذا يفترض أن كل الشركات تشترك في نموذج دليل حسابات واحد.')}</p>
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
