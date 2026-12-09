import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom'
import Layout from './components/Layout'
import { ToastProvider } from './components/ui'
import { AuthProvider, useAuth, type Company } from './lib/auth'
import { LangProvider, useLang } from './lib/i18n'
import Accounts from './pages/Accounts'
import { Approvals, Audit, Integrations, Periods, Settings, Users } from './pages/Admin'
import Dashboard from './pages/Dashboard'
import Documents from './pages/Documents'
import { Products, Stock } from './pages/Inventory'
import JournalEntries from './pages/JournalEntries'
import Login from './pages/Login'
import Orders from './pages/Orders'
import Partners from './pages/Partners'
import Payments from './pages/Payments'
import Reports from './pages/Reports'
import Assets from './pages/Assets'
import Leases from './pages/Leases'
import Banking from './pages/Banking'
import Eta from './pages/Eta'
import { LandedCosts } from './pages/Inventory'
import Manufacturing from './pages/Manufacturing'
import { Cheques, ChequeInstalmentPlans, GuaranteeCheques } from './pages/Payments'
import { CitWorksheetPage, CloseChecklist, Imports, Revaluation } from './pages/PeriodEnd'
import { Budgets, Recurring } from './pages/Planning'
import Print from './pages/Print'
import { CompanyApprovals, CompanyDeactivations, CompanyProvisioning } from './pages/Company'
import TeamActivity from './pages/TeamActivity'
import GroupReports from './pages/GroupReports'
import Backups from './pages/Backups'

function CompanyChooser({ companies, onChoose }: { companies: Company[]; onChoose: (id: number) => void }) {
  const { t } = useLang()
  return (
    <div className="login-wrap">
      <div className="login-art">
        <div className="brand" style={{ padding: 0 }}><div className="brand-mark">L</div>Ledgerline ERP</div>
        <div>
          <h1>{t('Which company are you working in?', 'في أي شركة تعمل؟')}</h1>
          <p>{t('You belong to more than one company. Pick one to continue — you can switch companies anytime from the sidebar.',
                'أنت عضو في أكثر من شركة. اختر واحدة للمتابعة — يمكنك التبديل بين الشركات في أي وقت من الشريط الجانبي.')}</p>
        </div>
      </div>
      <div className="login-panel">
        <div className="login-box" style={{ width: 'min(420px, 100%)' }}>
          <h1>{t('Choose a company', 'اختر شركة')}</h1>
          {companies.map((c) => (
            <button key={c.id} type="button" className="card" style={{ textAlign: 'start', padding: 14, cursor: 'pointer' }}
              onClick={() => onChoose(c.id)}>
              <div style={{ fontWeight: 600 }}>{c.name}</div>
              <div className="muted" style={{ fontSize: 12, marginTop: 2 }}>{c.code} · {c.roles.map((r) => r.name).join(', ') || t('Member', 'عضو')}</div>
            </button>
          ))}
        </div>
      </div>
    </div>
  )
}

function Routed() {
  const { me, company, loading, can, needsCompanyChoice, switchCompany } = useAuth()
  const { t } = useLang()
  if (loading) return <div className="empty">{t('Loading…', 'جارٍ التحميل…')}</div>
  if (!me) return <Login />
  if (!me.companies.length) return <div className="empty">{t('Your account is not assigned to any company. Contact your administrator.',
                                                               'حسابك غير مرتبط بأي شركة. تواصل مع مسؤول النظام.')}</div>
  if (needsCompanyChoice) return <CompanyChooser companies={me.companies} onChoose={switchCompany} />
  if (window.location.pathname.startsWith('/print/')) return <Routes><Route path="/print/:kind/:id" element={<Print />} /></Routes>
  // Route the user to the first module they actually have access to, rather than assuming
  // everyone can view invoices — e.g. an inventory- or sales-only role has neither.
  const HOME_CANDIDATES: [string, string][] = [
    ['ledger.report.view', '__dashboard__'], ['iam.user.view', '/users'],
    ['sales.order.view', '/sales-orders'], ['billing.invoice.view', '/invoices'],
    ['purchasing.order.view', '/purchase-orders'], ['billing.bill.view', '/bills'],
    ['partners.partner.view', '/customers'], ['inventory.product.view', '/products'],
    ['inventory.stock.view', '/stock'], ['ledger.account.view', '/accounts'],
    ['assets.asset.view', '/assets'], ['manufacturing.order.view', '/manufacturing'],
    ['banking.statement.view', '/banking'], ['einvoice.document.view', '/eta'],
  ]
  const homeTo = HOME_CANDIDATES.find(([perm]) => can(perm))?.[1]
  const home = homeTo === '__dashboard__' ? <Dashboard /> : homeTo ? <Navigate to={homeTo} />
    : <div className="empty">{t('Your account has no module access yet. Contact your administrator.',
                                 'حسابك ليس له صلاحية على أي وحدة بعد. تواصل مع مسؤول النظام.')}</div>
  return (
    // Keyed on the active company: switchCompany no longer does a hard window reload (see
    // auth.tsx), so this is what makes every mounted page's data re-fetch against the newly
    // selected company -- React treats a key change as a brand-new element and remounts the
    // whole subtree (fresh effects, fresh component state) instead of leaving stale data from
    // the previous company on screen.
    <Layout key={company?.id}>
      <Routes>
        <Route path="/" element={home} />
        <Route path="/approvals" element={<Approvals />} />
        <Route path="/accounts" element={<Accounts />} />
        <Route path="/journal-entries" element={<JournalEntries />} />
        <Route path="/periods" element={<Periods />} />
        <Route path="/reports" element={<Reports />} />
        <Route path="/sales-orders" element={<Orders kind="sales" />} />
        <Route path="/invoices" element={<Documents kind="invoices" />} />
        <Route path="/receipts" element={<Payments direction="inbound" />} />
        <Route path="/customers" element={<Partners kind="customer" />} />
        <Route path="/purchase-orders" element={<Orders kind="purchase" />} />
        <Route path="/bills" element={<Documents kind="bills" />} />
        <Route path="/vendor-payments" element={<Payments direction="outbound" />} />
        <Route path="/vendors" element={<Partners kind="vendor" />} />
        <Route path="/products" element={<Products />} />
        <Route path="/stock" element={<Stock />} />
        <Route path="/settings" element={<Settings />} />
        <Route path="/users" element={<Users />} />
        <Route path="/integrations" element={<Integrations />} />
        <Route path="/audit" element={<Audit />} />
        <Route path="/assets" element={<Assets />} />
        <Route path="/leases" element={<Leases />} />
        <Route path="/banking" element={<Banking />} />
        <Route path="/cheques" element={<Cheques />} />
        <Route path="/cheque-instalment-plans" element={<ChequeInstalmentPlans />} />
        <Route path="/guarantee-cheques" element={<GuaranteeCheques />} />
        <Route path="/eta" element={<Eta />} />
        <Route path="/manufacturing" element={<Manufacturing />} />
        <Route path="/landed-costs" element={<LandedCosts />} />
        <Route path="/budgets" element={<Budgets />} />
        <Route path="/recurring" element={<Recurring />} />
        <Route path="/close" element={<CloseChecklist />} />
        <Route path="/revaluation" element={<Revaluation />} />
        <Route path="/imports" element={<Imports />} />
        <Route path="/cit-worksheet" element={<CitWorksheetPage />} />
        <Route path="/company-provisioning" element={<CompanyProvisioning />} />
        <Route path="/company-approvals" element={<CompanyApprovals />} />
        <Route path="/company-deactivations" element={<CompanyDeactivations />} />
        <Route path="/team-activity" element={<TeamActivity />} />
        <Route path="/group-reports" element={<GroupReports />} />
        <Route path="/backups" element={<Backups />} />
        <Route path="*" element={<Navigate to="/" />} />
      </Routes>
    </Layout>
  )
}

export default function App() {
  return <BrowserRouter><LangProvider><ToastProvider><AuthProvider><Routed /></AuthProvider></ToastProvider></LangProvider></BrowserRouter>
}
