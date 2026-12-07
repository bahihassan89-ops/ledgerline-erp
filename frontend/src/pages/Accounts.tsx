import { useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { CurrencySelect } from '../components/pickers'
import { Field, Modal, PageHead, useAction } from '../components/ui'
import { patch, post } from '../lib/api'
import { useAuth } from '../lib/auth'
import { label, money } from '../lib/format'
import { invalidateOptions, useFetch } from '../lib/hooks'
import { useLang } from '../lib/i18n'

const TYPES: Record<string, string[]> = {
  asset: ['cash', 'bank', 'receivable', 'notes_receivable', 'current_asset', 'inventory', 'wip', 'prepayment', 'tax_input', 'other_tax_input', 'wht_receivable', 'fixed_asset', 'accumulated_depreciation', 'non_current_asset', 'capital_wip', 'biological_asset'],
  liability: ['payable', 'notes_payable', 'current_liability', 'tax_output', 'other_tax_output', 'wht_payable', 'grni', 'non_current_liability'],
  equity: ['equity', 'retained_earnings'],
  income: ['revenue', 'other_income'],
  expense: ['cost_of_sales', 'expense', 'depreciation', 'other_expense'],
}
const CLASS_LABEL: Record<string, string> = { asset: 'Asset', liability: 'Liability', equity: 'Equity', income: 'Revenue', expense: 'Expense' }
const CLASS_LABEL_AR: Record<string, string> = { asset: 'أصول', liability: 'التزامات', equity: 'حقوق ملكية', income: 'إيرادات', expense: 'مصروفات' }
const TYPE_LABEL_AR: Record<string, string> = {
  group: 'مجموعة', cash: 'نقدية', bank: 'بنك', receivable: 'مدينون', notes_receivable: 'أوراق قبض',
  current_asset: 'أصل متداول', inventory: 'مخزون', wip: 'إنتاج تحت التشغيل', prepayment: 'مصروفات مقدمة',
  tax_input: 'ضريبة مدخلات', other_tax_input: 'ضريبة أخرى - مدخلات', wht_receivable: 'ضريبة خصم وإضافة لدى العملاء',
  fixed_asset: 'أصل ثابت', accumulated_depreciation: 'مجمع إهلاك', non_current_asset: 'أصل غير متداول',
  capital_wip: 'مشروعات تحت التنفيذ', biological_asset: 'أصل حيوي', payable: 'دائنون', notes_payable: 'أوراق دفع',
  current_liability: 'التزام متداول', tax_output: 'ضريبة مخرجات', other_tax_output: 'ضريبة أخرى - مخرجات',
  grni: 'بضاعة مستلمة لم ترد فواتيرها', wht_payable: 'ضريبة خصم وإضافة مستحقة', non_current_liability: 'التزام غير متداول',
  equity: 'حقوق ملكية', retained_earnings: 'أرباح محتجزة', revenue: 'إيرادات', other_income: 'إيرادات أخرى',
  cost_of_sales: 'تكلفة المبيعات', expense: 'مصروفات', depreciation: 'إهلاك', other_expense: 'مصروفات أخرى',
}
const debitNormal = (c: string) => c === 'asset' || c === 'expense'

export default function Accounts() {
  const { can } = useAuth()
  const nav = useNavigate()
  const { t, lang } = useLang()
  const { data, error, reload } = useFetch<any[]>('/accounts/tree/')
  const [open, setOpen] = useState<Record<number, boolean>>({})
  const [q, setQ] = useState('')
  const [maxLevel, setMaxLevel] = useState(4)
  const [edit, setEdit] = useState<any>(null)

  const rows = useMemo(() => {
    const out: any[] = []
    const term = q.trim().toLowerCase()
    const match = (n: any): boolean => !term || n.code.startsWith(term) || n.name.toLowerCase().includes(term) || n.children.some(match)
    const walk = (nodes: any[]) => nodes.forEach((n) => {
      if (!match(n) || n.level > maxLevel) return
      out.push(n)
      if ((open[n.id] ?? n.level < 2) || term) walk(n.children)
    })
    walk(data || [])
    return out
  }, [data, open, q, maxLevel])

  const toggle = (n: any) => setOpen((o) => ({ ...o, [n.id]: !(o[n.id] ?? n.level < 2) }))
  const expandAll = (v: boolean) => {
    const all: Record<number, boolean> = {}
    const walk = (ns: any[]) => ns.forEach((n) => { all[n.id] = v; walk(n.children) }); walk(data || []); setOpen(all)
  }
  const typeLabel = (type: string) => (lang === 'ar' ? (TYPE_LABEL_AR[type] ?? label(type)) : label(type))
  return (
    <>
      <PageHead title={t('Chart of Accounts', 'دليل الحسابات')} sub={t('Four-level tree: class → group → sub-group → postable ledger account. Balances are cumulative, in base currency.',
                                                                        'شجرة من أربعة مستويات: فئة ← مجموعة ← مجموعة فرعية ← حساب قابل للترحيل. الأرصدة تراكمية بالعملة الأساسية.')}
        actions={can('ledger.account.manage') && <button className="primary" onClick={() => setEdit({})}>{t('+ New account', '+ حساب جديد')}</button>} />
      {error && <div className="alert bad">{error}</div>}
      <div className="card">
        <div className="toolbar">
          <input placeholder={t('Search code or name…', 'ابحث بالرمز أو الاسم…')} value={q} onChange={(e) => setQ(e.target.value)} />
          <select value={maxLevel} onChange={(e) => setMaxLevel(Number(e.target.value))}>
            {[1, 2, 3, 4, 5, 6].map((l) => <option key={l} value={l}>{t(`Show up to level ${l}`, `إظهار حتى المستوى ${l}`)}</option>)}
          </select>
          <button onClick={() => expandAll(true)}>{t('Expand all', 'توسيع الكل')}</button>
          <button onClick={() => expandAll(false)}>{t('Collapse', 'طي الكل')}</button>
        </div>
        <div className="table-wrap">
          <table className="data">
            <thead><tr><th>{t('Code & name', 'الرمز والاسم')}</th><th>{t('Type', 'النوع')}</th><th>{t('Flags', 'الخصائص')}</th><th className="num">{t('Balance', 'الرصيد')}</th><th /></tr></thead>
            <tbody>{rows.map((n) => {
              const bal = parseFloat(n.balance)
              const shown = debitNormal(n.account_class) ? bal : -bal
              return (
                <tr key={n.id} className={`tree-row ${n.level === 1 ? 'lvl1' : n.is_group ? 'group' : ''}`} style={{ opacity: n.active ? 1 : .5 }}>
                  <td style={{ paddingInlineStart: 12 + (n.level - 1) * 22 }}>
                    <span className="tree-toggle" onClick={() => toggle(n)}>{n.children.length ? ((open[n.id] ?? n.level < 2) || q ? '▾' : '▸') : ''}</span>
                    <span className="mono">{n.code}</span> &nbsp;{n.name}<span className="lvl-tag">L{n.level}</span>{n.name_ar && <span className="muted" dir="rtl" style={{ marginInlineStart: 10 }}>{n.name_ar}</span>}
                  </td>
                  <td>{n.is_group ? <span className="muted">{t('Group', 'مجموعة')} · {lang === 'ar' ? CLASS_LABEL_AR[n.account_class] : CLASS_LABEL[n.account_class]}</span> : typeLabel(n.account_type)}</td>
                  <td>{n.is_control && <span className="badge info">{t('Control', 'مراقب')}</span>} {n.reconcilable && <span className="badge">{t('Reconcilable', 'قابل للتسوية')}</span>} {!n.active && <span className="badge bad">{t('Inactive', 'غير نشط')}</span>}</td>
                  <td className="num">{money(shown)}{shown !== 0 && <span className="muted" style={{ fontSize: 11 }}> {(bal > 0) ? t('Dr', 'مدين') : t('Cr', 'دائن')}</span>}</td>
                  <td className="right" style={{ whiteSpace: 'nowrap' }}>
                    {!n.is_group && <button className="sm ghost" onClick={() => nav(`/reports?r=general-ledger&account=${n.id}`)}>{t('Ledger', 'الأستاذ')}</button>}
                    {can('ledger.account.manage') && <>
                      {n.is_group && <button className="sm ghost" onClick={() => setEdit({ parent: n.id, account_class: n.account_class, code: n.code, _parent: n })}>{t('+ Sub', '+ فرعي')}</button>}
                      <button className="sm ghost" onClick={() => setEdit(n)}>{t('Edit', 'تعديل')}</button></>}
                  </td>
                </tr>)
            })}</tbody>
          </table>
        </div>
      </div>
      {edit && <AccountForm initial={edit} onClose={() => setEdit(null)} onSaved={() => { setEdit(null); invalidateOptions(); reload() }} />}
    </>
  )
}

function AccountForm({ initial, onClose, onSaved }: any) {
  const { t, lang } = useLang()
  const isNew = !initial.id
  const [f, setF] = useState<any>({ code: '', name: '', name_ar: '', account_type: 'expense', account_class: 'expense', active: true, is_control: false, requires_cost_center: false, currency: null, description: '', cash_flow_category: '', overdraft_limit: '0', ...initial })
  const { data: groups } = useFetch<any[]>('/accounts/', { account_type: 'group' })
  const { run, busy } = useAction()
  const set = (k: string, v: any) => setF((x: any) => ({ ...x, [k]: v }))
  const parent = groups?.find((g) => g.id === f.parent)
  const cls = parent?.account_class || f.account_class
  const typeLabel = (type: string) => (lang === 'ar' ? (TYPE_LABEL_AR[type] ?? label(type)) : label(type))
  const save = async () => {
    const body = { code: f.code, name: f.name, name_ar: f.name_ar, parent: f.parent || null, account_class: cls, account_type: f.account_type, is_control: f.is_control, requires_cost_center: f.requires_cost_center, currency: f.currency || null, description: f.description, active: f.active, cash_flow_category: f.cash_flow_category, overdraft_limit: f.account_type === 'bank' || f.account_type === 'cash' ? (f.overdraft_limit || '0') : '0' }
    const r = await run(() => (isNew ? post('/accounts/', body) : patch(`/accounts/${f.id}/`, body)), t('Account saved', 'تم حفظ الحساب'))
    if (r) onSaved()
  }
  return (
    <Modal title={isNew ? t('New account', 'حساب جديد') : t(`Edit ${initial.code}`, `تعديل ${initial.code}`)} onClose={onClose} footer={<><button onClick={onClose}>{t('Cancel', 'إلغاء')}</button><button className="primary" disabled={busy} onClick={save}>{t('Save', 'حفظ')}</button></>}>
      <div className="grid form">
        <Field label={t('Parent (group)', 'الحساب الأب (مجموعة)')}>
          <select value={f.parent ?? ''} onChange={(e) => set('parent', Number(e.target.value) || null)}>
            <option value="">{t('— top level (class) —', '— المستوى الأعلى (فئة) —')}</option>
            {groups?.map((g) => <option key={g.id} value={g.id}>{' '.repeat((g.level - 1) * 3)}{g.code} {g.name}</option>)}
          </select>
        </Field>
        <Field label={t('Code', 'الرمز')} hint={parent ? t(`Must start with ${parent.code}`, `يجب أن يبدأ بـ ${parent.code}`) : t('Top-level classes use 1 digit', 'الفئات العليا تستخدم رقمًا واحدًا')}><input className="mono" value={f.code} onChange={(e) => set('code', e.target.value.trim())} /></Field>
      </div>
      <Field label={t('Name', 'الاسم')}><input value={f.name} onChange={(e) => set('name', e.target.value)} /></Field>
      <Field label="الاسم بالعربية"><input dir="rtl" value={f.name_ar || ''} onChange={(e) => set('name_ar', e.target.value)} /></Field>
      <div className="grid form">
        <Field label={t('Cash-flow line', 'بند التدفق النقدي')} hint={t('Empty = from account type', 'فارغ = حسب نوع الحساب')}><select value={f.cash_flow_category || ''} onChange={(e) => set('cash_flow_category', e.target.value)}><option value="">{t('Automatic', 'تلقائي')}</option><option value="operating">{t('Operating', 'تشغيلي')}</option><option value="investing">{t('Investing', 'استثماري')}</option><option value="financing">{t('Financing', 'تمويلي')}</option><option value="cash">{t('Cash & equivalents', 'النقدية وما في حكمها')}</option><option value="none">{t('Exclude', 'استبعاد')}</option></select></Field>
        {!parent && <Field label={t('Class', 'الفئة')}><select value={f.account_class} onChange={(e) => set('account_class', e.target.value)}>{Object.entries(lang === 'ar' ? CLASS_LABEL_AR : CLASS_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></Field>}
        <Field label={t('Type', 'النوع')} hint={t('Group = non-postable parent', 'مجموعة = حساب أب غير قابل للترحيل')}>
          <select value={f.account_type} onChange={(e) => set('account_type', e.target.value)}>
            <option value="group">{t('Group (non-postable)', 'مجموعة (غير قابلة للترحيل)')}</option>
            {TYPES[cls]?.map((ty) => <option key={ty} value={ty}>{typeLabel(ty)}</option>)}
          </select>
        </Field>
        <Field label={t('Restrict to currency', 'تقييد بعملة')}><CurrencySelect allowEmpty value={f.currency} onChange={(v) => set("currency", v)} /></Field>
      </div>
      {(f.account_type === 'bank' || f.account_type === 'cash') && <Field label={t('Overdraft facility', 'تسهيل السحب على المكشوف')} hint={t("How far below zero this account may run before the company's overdraft policy (Accounting Setup → Default accounts) applies. 0 = none.",
                                                                                                                                                                                                                                      'إلى أي مدى يمكن لهذا الحساب أن ينزل تحت الصفر قبل تطبيق سياسة السحب على المكشوف الخاصة بالشركة (إعدادات الحسابات ← الحسابات الافتراضية). 0 = بدون.')}>
        <input className="num" value={f.overdraft_limit} onChange={(e) => set('overdraft_limit', e.target.value)} />
      </Field>}
      <label className="check"><input type="checkbox" checked={f.is_control} onChange={(e) => set('is_control', e.target.checked)} />{t('Control account — only sub-ledgers (invoices, payments, stock) may post', 'حساب مراقب — فقط السجلات الفرعية (الفواتير، المدفوعات، المخزون) يمكنها الترحيل')}</label>
      <label className="check"><input type="checkbox" checked={f.requires_cost_center} onChange={(e) => set('requires_cost_center', e.target.checked)} />{t('Require a cost center on every line', 'يتطلب مركز تكلفة في كل سطر')}</label>
      <label className="check"><input type="checkbox" checked={f.active} onChange={(e) => set('active', e.target.checked)} />{t('Active', 'نشط')}</label>
      <Field label={t('Description / usage notes', 'الوصف / ملاحظات الاستخدام')}><textarea rows={2} value={f.description} onChange={(e) => set('description', e.target.value)} /></Field>
    </Modal>
  )
}
