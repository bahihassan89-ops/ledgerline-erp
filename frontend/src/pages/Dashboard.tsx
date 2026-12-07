import { Link } from 'react-router-dom'
import { PageHead } from '../components/ui'
import { useAuth } from '../lib/auth'
import { money, num } from '../lib/format'
import { useFetch } from '../lib/hooks'
import { useLang } from '../lib/i18n'

function Kpi({ label, value, foot, tone }: any) {
  return (
    <div className="card kpi-card"><div className="kpi-label">{label}</div>
      <div className="kpi-value" style={{ color: tone }}>{value}</div>{foot && <div className="kpi-foot">{foot}</div>}</div>
  )
}

export default function Dashboard() {
  const { company, me } = useAuth()
  const { t, lang } = useLang()
  const { data: d, error } = useFetch<any>('/dashboard/')
  const cur = d?.currency
  const max = Math.max(1, ...(d?.monthly || []).flatMap((m: any) => [num(m.income), num(m.expense)]))
  const greeting = new Date().getHours() < 12 ? t('morning', 'الصباح') : t('afternoon', 'المساء')
  return (
    <>
      <PageHead title={t(`Good ${greeting}, ${me?.full_name.split(' ')[0]}`, `${greeting} سعيد، ${me?.full_name.split(' ')[0]}`)}
               sub={t(`${company?.name} · figures in ${cur ?? ''}`, `${company?.name} · الأرقام بعملة ${cur ?? ''}`)} />
      {error && <div className="alert bad">{error}</div>}
      {!d ? <div className="empty">{t('Loading…', 'جارٍ التحميل…')}</div> : <div className="stack">
        <div className="grid kpi">
          <Kpi label={t('Cash & bank', 'النقدية والبنوك')} value={money(d.cash)} />
          <Kpi label={t('Receivables', 'الذمم المدينة')} value={money(d.receivables)} foot={<Link to="/reports?r=ar-aging">{money(d.overdue_receivables)} {t('overdue', 'متأخر')} · {d.overdue_count} {t('invoices', 'فاتورة')}</Link>} tone={num(d.overdue_receivables) > 0 ? undefined : undefined} />
          <Kpi label={t('Payables', 'الذمم الدائنة')} value={money(d.payables)} foot={<Link to="/reports?r=ap-aging">{t('AP aging →', 'أعمار الدائنين ←')}</Link>} />
          <Kpi label={t('Inventory value', 'قيمة المخزون')} value={money(d.inventory)} />
          <Kpi label={t('Revenue this month', 'إيرادات هذا الشهر')} value={money(d.revenue_mtd)} foot={t(`Year to date ${money(d.revenue_ytd)}`, `منذ بداية السنة ${money(d.revenue_ytd)}`)} />
          <Kpi label={t('Net profit YTD', 'صافي الربح منذ بداية السنة')} value={money(d.net_profit_ytd)} tone={num(d.net_profit_ytd) < 0 ? 'var(--bad)' : 'var(--ok)'} />
          <Kpi label={t('Waiting approval', 'بانتظار الاعتماد')} value={d.pending_approvals} foot={<Link to="/approvals">{t('Open approvals →', 'الموافقات المفتوحة ←')}</Link>} />
          <Kpi label={t('Draft journal entries', 'قيود يومية مسودة')} value={d.draft_entries} foot={<Link to="/journal-entries?state=draft">{t('Review drafts →', 'مراجعة المسودات ←')}</Link>} />
        </div>
        <div className="card">
          <div className="card-head"><h2>{t('Income vs expenses — last 12 months', 'الإيرادات مقابل المصروفات — آخر 12 شهرًا')}</h2><span style={{ flex: 1 }} />
            <div className="legend"><span><i style={{ background: '#2f62e3' }} />{t('Income', 'الإيرادات')}</span><span><i style={{ background: '#c3cee3' }} />{t('Expenses', 'المصروفات')}</span></div></div>
          <div className="card-body">
            <div className="bars">
              {d.monthly.map((m: any) => (
                <div className="col" key={m.month} title={t(`${m.month}\nIncome ${money(m.income)}\nExpenses ${money(m.expense)}`, `${m.month}\nالإيرادات ${money(m.income)}\nالمصروفات ${money(m.expense)}`)}>
                  <div className="pair">
                    <div className="b in" style={{ height: `${(num(m.income) / max) * 100}%` }} />
                    <div className="b out" style={{ height: `${(num(m.expense) / max) * 100}%` }} />
                  </div>
                  <div className="m">{new Date(m.month + '-01').toLocaleDateString(lang === 'ar' ? 'ar' : 'en', { month: 'short' })}</div>
                </div>))}
            </div>
          </div>
        </div>
      </div>}
    </>
  )
}
