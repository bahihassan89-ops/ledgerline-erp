import { useEffect, useMemo, useState, type ReactNode } from 'react'
import { NavLink, useLocation } from 'react-router-dom'
import { get, patch, post } from '../lib/api'
import { useAuth } from '../lib/auth'
import { useLang } from '../lib/i18n'
import NotificationBell from './Notifications'
import { Field, Modal, useAction } from './ui'

type Item = { to: string; label: string; label_ar: string; ico: string; perm?: string | string[]; globalPerm?: string | string[] }

// Rough mapping from route to a MODULE_REGISTRY code, used only to label presence/activity
// tracking (see HeartbeatView) -- it doesn't need to be exhaustive, just informative.
const MODULE_BY_PATH: Record<string, string> = {
  '/': 'ledger', '/accounts': 'ledger', '/journal-entries': 'ledger', '/periods': 'ledger', '/reports': 'ledger',
  '/close': 'ledger', '/revaluation': 'ledger', '/imports': 'ledger', '/cit-worksheet': 'ledger', '/settings': 'ledger',
  '/sales-orders': 'sales', '/invoices': 'billing', '/receipts': 'billing', '/customers': 'partners',
  '/purchase-orders': 'purchasing', '/bills': 'billing', '/vendor-payments': 'billing', '/vendors': 'partners',
  '/products': 'inventory', '/stock': 'inventory', '/landed-costs': 'inventory',
  '/users': 'iam', '/integrations': 'integrations', '/audit': 'core', '/assets': 'assets', '/leases': 'assets', '/banking': 'banking',
  '/cheques': 'billing', '/cheque-instalment-plans': 'billing', '/guarantee-cheques': 'billing',
  '/eta': 'einvoice', '/manufacturing': 'manufacturing', '/budgets': 'planning',
  '/recurring': 'planning', '/company-provisioning': 'core', '/company-approvals': 'core',
  '/company-deactivations': 'core', '/team-activity': 'iam',
  '/group-reports': 'ledger',
}
const NAV: [string, string, Item[]][] = [
  ['Overview', 'نظرة عامة', [
    { to: '/', label: 'Dashboard', label_ar: 'لوحة التحكم', ico: '◧', perm: 'ledger.report.view' },
    { to: '/approvals', label: 'Approvals', label_ar: 'الموافقات', ico: '✓', perm: 'approvals.request.view' },
  ]],
  ['Accounting', 'المحاسبة', [
    { to: '/accounts', label: 'Chart of Accounts', label_ar: 'دليل الحسابات', ico: '⊞', perm: 'ledger.account.view' },
    { to: '/journal-entries', label: 'Journal Entries', label_ar: 'القيود اليومية', ico: '≡', perm: 'ledger.entry.view' },
    { to: '/reports', label: 'Financial Reports', label_ar: 'التقارير المالية', ico: '▤', perm: 'ledger.report.view' },
    { to: '/budgets', label: 'Budgets', label_ar: 'الموازنات', ico: '◔', perm: 'planning.budget.view' },
    { to: '/recurring', label: 'Recurring Entries', label_ar: 'القيود المتكررة', ico: '↻', perm: ['planning.recurring.manage', 'ledger.entry.view'] },
  ]],
  ['Period End', 'إقفال الفترة', [
    { to: '/close', label: 'Close Checklist', label_ar: 'قائمة الإقفال', ico: '☑', perm: 'ledger.report.view' },
    { to: '/periods', label: 'Fiscal Periods', label_ar: 'الفترات المالية', ico: '◷', perm: 'ledger.entry.view' },
    { to: '/revaluation', label: 'FX Revaluation', label_ar: 'إعادة تقييم العملات', ico: '¤', perm: 'ledger.report.view' },
    { to: '/imports', label: 'Imports & Go-Live', label_ar: 'الاستيراد وبدء التشغيل', ico: '⇪', perm: 'ledger.import.run' },
    { to: '/cit-worksheet', label: 'CIT Worksheet', label_ar: 'ورقة عمل ضريبة الدخل', ico: '§', perm: 'ledger.report.view' },
  ]],
  ['Treasury', 'الخزينة', [
    { to: '/banking', label: 'Bank Reconciliation', label_ar: 'مطابقة البنك', ico: '⌂', perm: 'banking.statement.view' },
    { to: '/cheques', label: 'Cheques', label_ar: 'الشيكات', ico: '✎', perm: 'billing.payment.view' },
    { to: '/cheque-instalment-plans', label: 'Instalment Cheque Plans', label_ar: 'خطط الشيكات بالتقسيط', ico: '▥', perm: 'billing.payment.view' },
    { to: '/guarantee-cheques', label: 'Guarantee Cheques', label_ar: 'شيكات الضمان', ico: '◈', perm: 'billing.payment.view' },
  ]],
  ['Receivables', 'الذمم المدينة', [
    { to: '/sales-orders', label: 'Sales Orders', label_ar: 'أوامر البيع', ico: '↗', perm: 'sales.order.view' },
    { to: '/invoices', label: 'Customer Invoices', label_ar: 'فواتير العملاء', ico: '⎘', perm: 'billing.invoice.view' },
    { to: '/receipts', label: 'Customer Receipts', label_ar: 'مقبوضات العملاء', ico: '⇙', perm: 'billing.payment.view' },
    { to: '/customers', label: 'Customers', label_ar: 'العملاء', ico: '☺', perm: 'partners.partner.view' },
  ]],
  ['Payables', 'الذمم الدائنة', [
    { to: '/purchase-orders', label: 'Purchase Orders', label_ar: 'أوامر الشراء', ico: '↙', perm: 'purchasing.order.view' },
    { to: '/bills', label: 'Vendor Bills', label_ar: 'فواتير الموردين', ico: '⎗', perm: 'billing.bill.view' },
    { to: '/vendor-payments', label: 'Vendor Payments', label_ar: 'مدفوعات الموردين', ico: '⇗', perm: 'billing.payment.view' },
    { to: '/vendors', label: 'Vendors', label_ar: 'الموردون', ico: '⚑', perm: 'partners.partner.view' },
  ]],
  ['Inventory', 'المخزون', [
    { to: '/products', label: 'Products', label_ar: 'المنتجات', ico: '▣', perm: 'inventory.product.view' },
    { to: '/stock', label: 'Stock & Moves', label_ar: 'المخزون والحركات', ico: '⇄', perm: 'inventory.stock.view' },
    { to: '/landed-costs', label: 'Landed Costs', label_ar: 'تكاليف الوصول', ico: '⚓', perm: 'inventory.valuation.view' },
  ]],
  ['Production', 'الإنتاج', [
    { to: '/manufacturing', label: 'Manufacturing', label_ar: 'التصنيع', ico: '⚒', perm: 'manufacturing.order.view' },
  ]],
  ['Fixed Assets & Tax', 'الأصول الثابتة والضرائب', [
    { to: '/assets', label: 'Fixed Assets', label_ar: 'الأصول الثابتة', ico: '▦', perm: 'assets.asset.view' },
    { to: '/leases', label: 'Leases', label_ar: 'عقود الإيجار', ico: '⌾', perm: 'assets.lease.view' },
    { to: '/eta', label: 'E-Invoicing (ETA)', label_ar: 'الفاتورة الإلكترونية (مصلحة الضرائب)', ico: '⎙', perm: 'einvoice.document.view' },
  ]],
  ['Administration', 'الإدارة', [
    { to: '/settings', label: 'Accounting Setup', label_ar: 'إعدادات الحسابات', ico: '⚙', perm: ['ledger.account.manage', 'ledger.tax.manage', 'core.company.manage'] },
    { to: '/users', label: 'Users & Roles', label_ar: 'المستخدمون والأدوار', ico: '⚇', perm: 'iam.user.view' },
    { to: '/integrations', label: 'Integrations', label_ar: 'التكاملات', ico: '⌁', perm: ['integrations.apikey.manage', 'integrations.webhook.manage'] },
    { to: '/audit', label: 'Audit Trail', label_ar: 'سجل المراجعة', ico: '⌕', perm: 'audit.log.view' },
  ]],
  ['Central / Admin', 'مركزي / الإدارة العليا', [
    { to: '/company-provisioning', label: 'Company Provisioning', label_ar: 'تجهيز الشركات', ico: '⬒', globalPerm: 'company.create' },
    { to: '/company-approvals', label: 'Company Approvals', label_ar: 'اعتماد الشركات', ico: '⎆', globalPerm: 'company.activate' },
    { to: '/company-deactivations', label: 'Company Deactivations', label_ar: 'إلغاء تفعيل الشركات', ico: '⛔', globalPerm: 'company.deactivate' },
    { to: '/team-activity', label: 'Team Activity', label_ar: 'نشاط الفريق', ico: '◉', globalPerm: 'presence.view_team' },
    { to: '/group-reports', label: 'Group Reports', label_ar: 'تقارير المجموعة', ico: '⊕', globalPerm: ['report.intercompany', 'report.consolidated'] },
    { to: '/backups', label: 'Backups', label_ar: 'النسخ الاحتياطي', ico: '⛁', globalPerm: 'ops.backup.manage' },
  ]],
]

export default function Layout({ children }: { children: ReactNode }) {
  const { me, company, can, canGlobal, logout, switchCompany, reload } = useAuth()
  const toggleEmailNotifications = async () => {
    await patch('/auth/me/', { notify_email_enabled: !me?.notify_email_enabled })
    await reload()
  }
  const { t, lang, setLang } = useLang()
  const [pwd, setPwd] = useState(false)
  // Mobile-only off-canvas nav drawer (see index.css's <=960px rule) -- has no effect on the
  // always-visible desktop sidebar, since .sidebar.open only does anything inside that rule.
  const [navOpen, setNavOpen] = useState(false)
  const loc = useLocation()
  const current = NAV.flatMap(([, , i]) => i).find((i) => i.to === loc.pathname || (i.to !== '/' && loc.pathname.startsWith(i.to)))

  // Reports presence (who's online, in which company, doing what) every ~30s while a tab is
  // open, and immediately on navigation so a module/section switch shows up without delay.
  useEffect(() => {
    if (!me) return
    const tick = () => { post('/presence/heartbeat/', { module_code: MODULE_BY_PATH[loc.pathname] || '', section: current?.label || '' }).catch(() => {}) }
    tick()
    const id = window.setInterval(tick, 30_000)
    return () => window.clearInterval(id)
  }, [me, loc.pathname, current?.label])

  // Item #13 -- Approvals pending-count badge on the nav item, so a decision-maker sees there's
  // work waiting without having to open the page. ?mine=1 already restricts to pending requests
  // this user can decide now (right level, not their own); page_size=1 keeps the payload tiny --
  // we only need DRF's `count`, not the row itself. Only polled when the user can even see the
  // Approvals nav item, matching its own `perm` gate; no need to reset the count back to 0 when
  // that stops being true, since the nav item (and so this badge) is already hidden by the same
  // `visible` permission filter below.
  const [pendingApprovals, setPendingApprovals] = useState(0)
  const canSeeApprovals = can('approvals.request.view')
  useEffect(() => {
    if (!me || !canSeeApprovals) return
    const poll = () => { get<{ count: number }>('/approval-requests/', { mine: 1, page_size: 1 }).then((d) => setPendingApprovals(d.count)).catch(() => {}) }
    poll()
    const id = window.setInterval(poll, 20_000)
    return () => window.clearInterval(id)
  }, [me, canSeeApprovals])

  // Per-nav-item/group unread-notification badges: a lightweight endpoint returns just the
  // unread rows' URLs (capped), and each URL is mapped here to the NAV item whose `to` is the
  // longest-matching prefix. The Approvals item keeps its own precise pendingApprovals count
  // above (it means "you can decide this now", a narrower signal than "a notification exists"),
  // so its own notifications are excluded here to avoid a confusing double count.
  const [notifUrls, setNotifUrls] = useState<string[]>([])
  useEffect(() => {
    if (!me) return
    const poll = () => { get<{ urls: string[] }>('/notifications/unread-urls/').then((d) => setNotifUrls(d.urls)).catch(() => {}) }
    poll()
    const id = window.setInterval(poll, 20_000)
    return () => window.clearInterval(id)
  }, [me])
  const allNavItems = useMemo(() => NAV.flatMap(([, , items]) => items), [])
  const itemCounts = useMemo(() => {
    const counts: Record<string, number> = {}
    for (const url of notifUrls) {
      const match = allNavItems.filter((i) => i.to === url || (i.to !== '/' && url.startsWith(i.to)))
        .sort((a, b) => b.to.length - a.to.length)[0]
      if (match && match.to !== '/approvals') counts[match.to] = (counts[match.to] || 0) + 1
    }
    return counts
  }, [notifUrls, allNavItems])
  const countFor = (i: Item) => (i.to === '/approvals' ? pendingApprovals : (itemCounts[i.to] || 0))

  return (
    <div className="shell">
      {navOpen && <div className="nav-backdrop" onClick={() => setNavOpen(false)} />}
      <aside className={`sidebar${navOpen ? ' open' : ''}`}>
        <div className="brand"><div className="brand-mark">L</div>Ledgerline</div>
        {me && me.companies.length > 1 && (
          <div className="company-switch">
            <select value={company?.id} onChange={(e) => switchCompany(Number(e.target.value))} aria-label={t('Company', 'الشركة')}>
              {me.companies.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
            </select>
          </div>
        )}
        <nav className="nav">
          {NAV.map(([group, group_ar, items]) => {
            const visible = items.filter((i) => (i.perm ? can(i.perm) : true) && (i.globalPerm ? canGlobal(i.globalPerm) : true))
            if (!visible.length) return null
            const groupCount = visible.reduce((s, i) => s + countFor(i), 0)
            return <div key={group}><div className="nav-group">{t(group, group_ar)}{groupCount > 0 && <span className="nav-badge">{groupCount > 99 ? '99+' : groupCount}</span>}</div>
              {visible.map((i) => { const count = countFor(i); return <NavLink key={i.to} to={i.to} end={i.to === '/'} onClick={() => setNavOpen(false)}><span className="ico">{i.ico}</span>{t(i.label, i.label_ar)}
                {count > 0 && <span className="nav-badge">{count > 99 ? '99+' : count}</span>}</NavLink> })}
            </div>
          })}
        </nav>
        <div className="sidebar-foot">
          <div className="who">{me?.full_name}</div>
          <div>{company?.roles.map((r) => r.name).join(', ') || (me?.is_superuser ? t('Superuser', 'مدير عام') : '')}</div>
          <div style={{ marginTop: 4 }}>{t('Level', 'المستوى')} {company?.level ?? 0} · {t('Approval limit', 'حد الاعتماد')} {company?.approval_limit === null ? t('unlimited', 'بلا حد') : Number(company?.approval_limit ?? 0).toLocaleString()}</div>
          <div className="row" style={{ marginTop: 10 }}>
            <button className="sm lang-switch" onClick={() => setLang(lang === 'en' ? 'ar' : 'en')} title={t('Switch language', 'تبديل اللغة')}>
              {lang === 'en' ? 'العربية' : 'English'}
            </button>
            <button className="sm" onClick={() => setPwd(true)}>{t('Password', 'كلمة المرور')}</button>
            <button className="sm" onClick={logout}>{t('Sign out', 'تسجيل الخروج')}</button>
          </div>
          <label className="row" style={{ marginTop: 8, gap: 6, fontSize: 12, cursor: 'pointer' }}>
            <input type="checkbox" checked={!!me?.notify_email_enabled} onChange={toggleEmailNotifications} />
            {t('Email me notifications', 'إرسال الإشعارات بالبريد الإلكتروني')}
          </label>
        </div>
      </aside>
      <div className="main">
        <header className="topbar">
          <button type="button" className="menu-toggle" onClick={() => setNavOpen(true)} aria-label={t('Menu', 'القائمة')}>☰</button>
          <div className="crumbs">{company?.name} {current && <>/ <b style={{ color: 'var(--text)' }}>{t(current.label, current.label_ar)}</b></>}</div>
          <div className="spacer" />
          <span className="badge">{company?.base_currency}</span>
          {me && !me.mfa_enabled && <span className="badge warn" title={t('Enable MFA from your administrator', 'فعّل المصادقة الثنائية من مسؤول النظام')}>{t('MFA off', 'المصادقة الثنائية معطّلة')}</span>}
          {me && <NotificationBell />}
        </header>
        {me?.trial && <div className="trial-banner">{t('TRIAL SYSTEM · demo data only. Do not enter real customer, employee or financial data.',
                                                         'نسخة تجريبية: بيانات توضيحية فقط. لا تُدخل بيانات حقيقية للعملاء أو الموظفين أو بيانات مالية حقيقية.')}</div>}
        <main className="content">{children}</main>
      </div>
      {(pwd || me?.must_change_password) && <ChangePassword forced={!!me?.must_change_password} onClose={() => setPwd(false)} />}
    </div>
  )
}

function ChangePassword({ onClose, forced }: { onClose: () => void; forced: boolean }) {
  const { reload } = useAuth()
  const { t } = useLang()
  const [f, setF] = useState({ old_password: '', new_password: '', confirm: '' })
  const { run, busy } = useAction()
  const save = async () => {
    if (f.new_password !== f.confirm) return alert(t('Passwords do not match', 'كلمتا المرور غير متطابقتين'))
    const r = await run(() => post('/auth/change-password/', f), t('Password changed', 'تم تغيير كلمة المرور'))
    if (r) { await reload(); onClose() }
  }
  return (
    <Modal title={forced ? t('Please set a new password', 'يرجى تعيين كلمة مرور جديدة') : t('Change password', 'تغيير كلمة المرور')} onClose={forced ? () => {} : onClose}
      footer={<><button className="primary" disabled={busy} onClick={save}>{t('Save', 'حفظ')}</button></>}>
      {forced && <div className="alert warn">{t('Your password was set by an administrator or has expired.', 'تم تعيين كلمة المرور بواسطة مسؤول النظام أو أنها منتهية الصلاحية.')}</div>}
      <Field label={t('Current password', 'كلمة المرور الحالية')}><input type="password" value={f.old_password} onChange={(e) => setF({ ...f, old_password: e.target.value })} /></Field>
      <Field label={t('New password', 'كلمة المرور الجديدة')} hint={t('At least 12 characters with upper & lower case, a digit and a symbol.', 'على الأقل 12 حرفًا تشمل أحرفًا كبيرة وصغيرة ورقمًا ورمزًا.')}><input type="password" value={f.new_password} onChange={(e) => setF({ ...f, new_password: e.target.value })} /></Field>
      <Field label={t('Confirm new password', 'تأكيد كلمة المرور الجديدة')}><input type="password" value={f.confirm} onChange={(e) => setF({ ...f, confirm: e.target.value })} /></Field>
    </Modal>
  )
}
