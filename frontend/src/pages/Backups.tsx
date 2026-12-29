import { useEffect, useRef, useState } from 'react'
import { PageHead } from '../components/ui'
import { post } from '../lib/api'
import { useFetch } from '../lib/hooks'
import { useLang } from '../lib/i18n'

type BackupStatus = {
  last_backup_at: string | null
  last_status: 'ok' | 'error' | null
  last_trigger: 'manual' | 'scheduled' | 'cli' | null
  requested_by: string | null
  last_size_kb: number | null
  last_filename?: string
  pending: boolean
  offsite_configured: boolean
}

const TRIGGER_LABEL: Record<string, string> = { manual: 'Manual (Back up now)', scheduled: 'Scheduled', cli: 'Command line' }
const TRIGGER_LABEL_AR: Record<string, string> = { manual: 'يدوي (نسخ احتياطي الآن)', scheduled: 'مجدوَل', cli: 'سطر الأوامر' }

function fmtSize(kb: number | null) {
  if (!kb) return '—'
  if (kb < 1024) return `${kb} KB`
  return `${(kb / 1024).toFixed(1)} MB`
}

export default function Backups() {
  const { t, lang } = useLang()
  const { data, error, reload } = useFetch<BackupStatus>('/ops/backup/')
  const [busy, setBusy] = useState(false)
  const [requestError, setRequestError] = useState<string | null>(null)
  const timer = useRef<number | null>(null)

  // While a backup is pending -- either because we just triggered one, or because the status
  // already reports "pending": true (another admin clicked the button, or a scheduled run is in
  // flight) -- poll every 3s so the page updates itself without a manual refresh.
  useEffect(() => {
    if (data?.pending) timer.current = window.setInterval(reload, 3000)
    return () => { if (timer.current) { window.clearInterval(timer.current); timer.current = null } }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [data?.pending])

  const backupNow = async () => {
    setBusy(true)
    setRequestError(null)
    try {
      await post('/ops/backup/')
      await reload()
    } catch (e: any) {
      setRequestError(e.message || t('Could not request a backup.', 'تعذّر طلب نسخة احتياطية.'))
    } finally {
      setBusy(false)
    }
  }

  const pending = !!data?.pending
  const lastStatus = data?.last_status

  return (
    <>
      <PageHead title={t('Backups', 'النسخ الاحتياطي')} sub={data?.offsite_configured
        ? t('Encrypted, on-demand or scheduled backups of the database and attachments. Each backup is also pushed to an offsite cloud destination.',
            'نسخ احتياطية مشفَّرة، عند الطلب أو مجدوَلة، لقاعدة البيانات والمرفقات. تُدفع كل نسخة أيضًا إلى وجهة سحابية خارج الموقع.')
        : t('Encrypted, on-demand or scheduled backups of the database and attachments. No cloud destination is configured yet -- backups are kept on the server until one is added.',
            'نسخ احتياطية مشفَّرة، عند الطلب أو مجدوَلة، لقاعدة البيانات والمرفقات. لا توجد وجهة سحابية مُهيَّأة بعد — تُحفظ النسخ على الخادم حتى تُضاف واحدة.')} />
      {error && <div className="alert bad">{error}</div>}
      {requestError && <div className="alert bad">{requestError}</div>}

      <div className="card" style={{ maxWidth: 640 }}>
        <div className="grid kpi" style={{ marginBottom: 16 }}>
          <div className="card kpi-card">
            <div className="kpi-label">{t('Last backup', 'آخر نسخة احتياطية')}</div>
            <div className="kpi-value" style={{ fontSize: 18 }}>
              {data?.last_backup_at ? new Date(data.last_backup_at).toLocaleString() : t('Never', 'أبدًا')}
            </div>
          </div>
          <div className="card kpi-card">
            <div className="kpi-label">{t('Status', 'الحالة')}</div>
            <div className="kpi-value">
              {pending
                ? <span className="badge warn">{t('In progress…', 'قيد التنفيذ…')}</span>
                : lastStatus === 'ok' ? <span className="badge ok">{t('OK', 'سليم')}</span>
                : lastStatus === 'error' ? <span className="badge bad">{t('Failed', 'فشل')}</span>
                : <span className="badge">—</span>}
            </div>
          </div>
          <div className="card kpi-card">
            <div className="kpi-label">{t('Triggered by', 'بدأه')}</div>
            <div className="kpi-value" style={{ fontSize: 18 }}>
              {data?.last_trigger ? (lang === 'ar' ? (TRIGGER_LABEL_AR[data.last_trigger] ?? data.last_trigger) : (TRIGGER_LABEL[data.last_trigger] ?? data.last_trigger)) : '—'}
              {data?.requested_by ? ` (${data.requested_by})` : ''}
            </div>
          </div>
          <div className="card kpi-card">
            <div className="kpi-label">{t('Size', 'الحجم')}</div>
            <div className="kpi-value">{fmtSize(data?.last_size_kb ?? null)}</div>
          </div>
        </div>

        <button disabled={pending || busy} onClick={backupNow}>
          {pending ? t('Backup in progress…', 'النسخ الاحتياطي قيد التنفيذ…') : busy ? t('Requesting…', 'جارٍ الطلب…') : t('Back up now', 'نسخ احتياطي الآن')}
        </button>
        <p className="muted" style={{ marginTop: 12 }}>
          {t('Runs immediately instead of waiting for the next scheduled backup. The dump and attachments are AES-256 encrypted before being written to disk; old sets are pruned automatically (14 daily, plus one per month for 12 months).',
             'يُنفَّذ فورًا بدلًا من انتظار النسخة الاحتياطية المجدوَلة التالية. يتم تشفير النسخة والمرفقات بـ AES-256 قبل كتابتها على القرص؛ تُحذف النسخ القديمة تلقائيًا (14 نسخة يومية، بالإضافة إلى نسخة شهرية لمدة 12 شهرًا).')}
        </p>
      </div>
    </>
  )
}
