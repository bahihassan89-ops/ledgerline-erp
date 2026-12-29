import { useEffect, useMemo, useState } from 'react'
import { DataTable, Modal, PageHead } from '../components/ui'
import { get } from '../lib/api'
import { label } from '../lib/format'
import { useFetch } from '../lib/hooks'
import { useLang } from '../lib/i18n'

const STATUS_TONE: Record<string, string> = { online: 'ok', away: 'warn', offline: '' }
const STATUS_NAME: Record<string, string> = { online: 'Online', away: 'Away', offline: 'Offline' }
const STATUS_NAME_AR: Record<string, string> = { online: 'متصل', away: 'غائب', offline: 'غير متصل' }

function StatusDot({ status }: { status: string }) {
  const { lang } = useLang()
  const names = lang === 'ar' ? STATUS_NAME_AR : STATUS_NAME
  return <span className={`badge ${STATUS_TONE[status] ?? ''}`}>{names[status] ?? label(status)}</span>
}

function fmtMinutes(m: number) {
  const total = Math.round(m || 0)
  const h = Math.floor(total / 60), mm = total % 60
  return h ? `${h}h ${mm}m` : `${mm}m`
}

function Kpi({ label, value }: { label: string; value: string | number }) {
  return <div className="card kpi-card"><div className="kpi-label">{label}</div><div className="kpi-value">{value}</div></div>
}

export default function TeamActivity() {
  const { t } = useLang()
  const { data, error, reload } = useFetch<any[]>('/team-activity/')
  const rows = data || []
  const [hist, setHist] = useState<{ user: any; events: any[] | null } | null>(null)
  // "Longest idle" needs the current time, but reading the clock inside useMemo would make it an
  // impure computation (same inputs could yield different outputs). Instead the clock lives in
  // state, ticking once a minute, which both satisfies that and keeps the KPI advancing live.
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    const id = window.setInterval(() => setNow(Date.now()), 60_000)
    return () => window.clearInterval(id)
  }, [])

  const kpis = useMemo(() => {
    const online = rows.filter((r) => r.status === 'online')
    const signedIn = rows.filter((r) => r.status !== 'offline')
    const companies = new Set(signedIn.filter((r) => r.company).map((r) => r.company))
    const avgActive = rows.length ? rows.reduce((s, r) => s + Number(r.active_today_minutes || 0), 0) / rows.length : 0
    const longestIdle = signedIn.reduce((max, r) => {
      const idleMin = (now - new Date(r.last_heartbeat).getTime()) / 60000
      return Math.max(max, idleMin)
    }, 0)
    return { online: online.length, companies: companies.size, avgActive, longestIdle }
  }, [rows, now])

  const openHistory = (r: any) => {
    setHist({ user: r, events: null })
    get(`/team-activity/${r.user}/history/`).then((events) => setHist((h) => h && h.user.user === r.user ? { ...h, events } : h))
  }

  // The raw log below is a chronological list of transitions, each with its own short duration
  // (e.g. the same "Dashboard" row can appear a dozen times across a day) -- useful for detail,
  // but it never adds up to "how long did they spend on each tab/task", which is what people
  // actually ask this modal for. Group by module+section and sum, client-side, since duration_minutes
  // is already on every event.
  const sectionTotals = useMemo(() => {
    if (!hist?.events) return []
    const totals: Record<string, { module_code: string; section: string; minutes: number }> = {}
    for (const e of hist.events) {
      if (e.duration_minutes == null) continue
      const key = `${e.module_code}\u0000${e.section}`
      ;(totals[key] ??= { module_code: e.module_code, section: e.section, minutes: 0 }).minutes += e.duration_minutes
    }
    return Object.values(totals).sort((a, b) => b.minutes - a.minutes)
  }, [hist])

  return (
    <>
      <PageHead title={t('Team Activity', 'نشاط الفريق')} sub={t("Who's online, which company and module they're working in, and active hours today. Live, refreshes automatically.", 'من المتصل حالياً، وأي شركة ووحدة يعمل عليها، وساعات النشاط اليوم. مباشر، يتحدث تلقائياً.')} />
      {error && <div className="alert bad">{error}</div>}
      <div className="grid kpi" style={{ marginBottom: 16 }}>
        <Kpi label={t('Online now', 'متصل الآن')} value={kpis.online} />
        <Kpi label={t('Companies with active users', 'شركات لديها مستخدمون نشطون')} value={kpis.companies} />
        <Kpi label={t('Avg active time today', 'متوسط وقت النشاط اليوم')} value={fmtMinutes(kpis.avgActive)} />
        <Kpi label={t('Longest idle (signed in)', 'أطول فترة خمول (متصل)')} value={fmtMinutes(kpis.longestIdle)} />
      </div>

      <div className="card"><DataTable rows={rows} onRow={openHistory} empty={t('No presence data yet.', 'لا توجد بيانات حضور بعد.')} cols={[
        { key: 'full_name', title: t('User', 'المستخدم') },
        { key: 'company_name', title: t('Company', 'الشركة'), render: (r) => r.company_name || '—' },
        { key: 'module_code', title: t('Module', 'الوحدة'), render: (r) => r.module_code ? label(r.module_code) : '—' },
        { key: 'section', title: t('Section', 'القسم'), render: (r) => r.section || '—' },
        { key: 'status', title: t('Status', 'الحالة'), render: (r) => <StatusDot status={r.status} /> },
        { key: 'active_today_minutes', title: t('Active today', 'نشط اليوم'), render: (r) => fmtMinutes(r.active_today_minutes) },
        { key: 'time_on_page_minutes', title: t('Time on page', 'الوقت في الصفحة'), render: (r) => r.time_on_page_minutes == null ? '—' : fmtMinutes(r.time_on_page_minutes) },
        { key: 'last_heartbeat', title: t('Last seen', 'آخر ظهور'), render: (r) => r.last_heartbeat ? new Date(r.last_heartbeat).toLocaleString() : '—' },
      ]} foot={<tr><td colSpan={8}><button className="sm" onClick={() => reload()}>{t('Refresh', 'تحديث')}</button></td></tr>} /></div>

      {hist && <Modal wide title={`${hist.user.full_name} — ${t('history', 'السجل')}`} onClose={() => setHist(null)}>
        {!hist.events ? <div className="empty">{t('Loading…', 'جارٍ التحميل…')}</div> : !hist.events.length ? <div className="empty">{t('No recorded events yet.', 'لا توجد أحداث مسجّلة بعد.')}</div> : (<>
          <h4>{t('Time per tab/task', 'الوقت لكل تبويب/مهمة')}</h4>
          <div className="table-wrap" style={{ marginBottom: 16 }}>
            <table className="data">
              <thead><tr><th>{t('Module', 'الوحدة')}</th><th>{t('Section', 'القسم')}</th><th>{t('Total time', 'إجمالي الوقت')}</th></tr></thead>
              <tbody>{sectionTotals.map((s) => (
                <tr key={`${s.module_code}|${s.section}`}>
                  <td>{s.module_code ? label(s.module_code) : '—'}</td>
                  <td>{s.section || '—'}</td>
                  <td>{fmtMinutes(s.minutes)}</td>
                </tr>
              ))}</tbody>
            </table>
          </div>
          <h4>{t('Full log', 'السجل الكامل')}</h4>
          <div className="table-wrap">
            <table className="data">
              <thead><tr><th>{t('When', 'الوقت')}</th><th>{t('Event', 'الحدث')}</th><th>{t('Company', 'الشركة')}</th><th>{t('Module', 'الوحدة')}</th><th>{t('Section', 'القسم')}</th><th>{t('Duration', 'المدة')}</th></tr></thead>
              <tbody>{hist.events.map((e) => (
                <tr key={e.id}>
                  <td>{new Date(e.at).toLocaleString()}</td>
                  <td>{label(e.event)}</td>
                  <td>{e.company_name || '—'}</td>
                  <td>{e.module_code ? label(e.module_code) : '—'}</td>
                  <td>{e.section || '—'}</td>
                  <td>{e.duration_minutes == null ? '—' : fmtMinutes(e.duration_minutes)}</td>
                </tr>
              ))}</tbody>
            </table>
          </div>
        </>)}
      </Modal>}
    </>
  )
}
