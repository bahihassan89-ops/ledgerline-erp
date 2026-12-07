import QRCode from 'qrcode'
import { useEffect, useState, type FormEvent } from 'react'
import { api } from '../lib/api'
import { useAuth } from '../lib/auth'
import { useLang } from '../lib/i18n'

type Step = 'password' | 'mfa' | 'setup'

export default function Login() {
  const { finishLogin } = useAuth()
  const { t, dir } = useLang()
  const [step, setStep] = useState<Step>('password')
  const [username, setU] = useState('')
  const [password, setP] = useState('')
  const [code, setCode] = useState('')
  const [token, setToken] = useState('')
  const [secret, setSecret] = useState<{ secret: string; otpauth_uri: string } | null>(null)
  const [qr, setQr] = useState('')
  const [err, setErr] = useState('')
  const [busy, setBusy] = useState(false)

  useEffect(() => { if (secret) QRCode.toDataURL(secret.otpauth_uri, { width: 180, margin: 1 }).then(setQr) }, [secret])

  const submit = async (e: FormEvent) => {
    e.preventDefault(); setErr(''); setBusy(true)
    try {
      if (step === 'password') {
        const r = await api('/auth/login/', { method: 'POST', body: { username, password }, auth: false })
        if (r.mfa_required) { setToken(r.mfa_token); setStep('mfa') }
        else if (r.mfa_setup_required) {
          setToken(r.mfa_token)
          setSecret(await api('/auth/mfa/setup/', { method: 'POST', body: { mfa_token: r.mfa_token }, auth: false }))
          setStep('setup')
        } else await finishLogin(r)
      } else {
        const path = step === 'mfa' ? '/auth/mfa/verify/' : '/auth/mfa/confirm/'
        const r = await api(path, { method: 'POST', body: { mfa_token: token, code }, auth: false })
        await finishLogin(r)
      }
    } catch (e: any) { setErr(e.message); if (e.data?.error === 'invalid_token') { setStep('password'); setCode('') } }
    finally { setBusy(false) }
  }

  return (
    <div className="login-wrap">
      <div className="login-art">
        <div className="brand" style={{ padding: 0 }}><div className="brand-mark">L</div>Ledgerline ERP</div>
        <div>
          <h1>{t('Accounting your auditors will trust.', 'محاسبة يثق بها مراجعو حساباتكم.')}</h1>
          <p>{t('Double-entry general ledger, receivables, payables, inventory costing and purchasing — with controls built into the database itself.',
                'دفتر أستاذ عام بالقيد المزدوج، ذمم مدينة ودائنة، تكلفة المخزون والمشتريات — بضوابط مدمجة في قاعدة البيانات نفسها.')}</p>
          <ul>
            <li>{t('Immutable, gap-free journal numbering', 'ترقيم قيود غير قابل للتعديل وبلا فجوات')}</li>
            <li>{t('Period close & lock, approval limits by level', 'إقفال وقفل الفترات، حدود اعتماد حسب المستوى')}</li>
            <li>{t('Tamper-evident audit trail', 'سجل مراجعة يكشف أي تلاعب')}</li>
          </ul>
        </div>
        <div style={{ fontSize: 12, color: '#8ea0c0' }}>{t('Protected system. All activity is logged.', 'نظام محمي. يتم تسجيل كل نشاط.')}</div>
      </div>
      <div className="login-panel">
        <form className="login-box" onSubmit={submit}>
          <div>
            <h1>{step === 'password' ? t('Sign in', 'تسجيل الدخول') : step === 'mfa' ? t('Two-factor authentication', 'المصادقة الثنائية') : t('Set up two-factor authentication', 'إعداد المصادقة الثنائية')}</h1>
            <div className="muted" style={{ marginTop: 6 }}>
              {step === 'password' && t('Use your company credentials.', 'استخدم بيانات اعتماد شركتك.')}
              {step === 'mfa' && t('Enter the 6-digit code from your authenticator app.', 'أدخل الرمز المكوّن من 6 أرقام من تطبيق المصادقة.')}
              {step === 'setup' && t('Your role requires MFA. Scan this code with Google Authenticator, Microsoft Authenticator or 1Password, then enter the 6-digit code.',
                                     'دورك يتطلب المصادقة الثنائية. امسح هذا الرمز باستخدام Google Authenticator أو Microsoft Authenticator أو 1Password، ثم أدخل الرمز المكوّن من 6 أرقام.')}
            </div>
          </div>
          {err && <div className="alert bad">{err}</div>}
          {step === 'password' && <>
            <label className="field">{t('Username or email', 'اسم المستخدم أو البريد الإلكتروني')}<input autoFocus autoComplete="username" value={username} onChange={(e) => setU(e.target.value)} required /></label>
            <label className="field">{t('Password', 'كلمة المرور')}<input type="password" autoComplete="current-password" value={password} onChange={(e) => setP(e.target.value)} required /></label>
          </>}
          {step === 'setup' && secret && <div style={{ textAlign: 'center' }}>
            {qr && <img src={qr} alt={t('MFA QR code', 'رمز الاستجابة السريعة للمصادقة الثنائية')} width={180} height={180} />}
            <div className="mono muted" style={{ marginTop: 8, wordBreak: 'break-all' }}>{secret.secret}</div>
          </div>}
          {step !== 'password' && <label className="field">{t('Authentication code', 'رمز المصادقة')}
            <input autoFocus inputMode="numeric" autoComplete="one-time-code" maxLength={6} pattern="\d{6}" value={code} onChange={(e) => setCode(e.target.value.replace(/\D/g, ''))} required style={{ letterSpacing: '.4em', fontSize: 20, textAlign: 'center' }} />
          </label>}
          <button className="primary" disabled={busy} style={{ justifyContent: 'center', padding: 10 }}>{busy ? t('Please wait…', 'يرجى الانتظار…') : step === 'password' ? t('Sign in', 'تسجيل الدخول') : t('Verify', 'تحقق')}</button>
          {step !== 'password' && <button type="button" className="ghost" onClick={() => { setStep('password'); setCode(''); setErr('') }}>{dir === 'rtl' ? t('← Back', 'رجوع →') : t('← Back', '← رجوع')}</button>}
        </form>
      </div>
    </div>
  )
}
