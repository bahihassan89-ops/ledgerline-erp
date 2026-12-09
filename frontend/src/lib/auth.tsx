import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from 'react'
import { api, get, post, session, setUnauthorizedHandler } from './api'

export type Company = {
  id: number; name: string; code: string; base_currency: string; level: number; approval_level: number
  approval_limit: string | null; permissions: string[]
  roles: { id: number; name: string; level: number; is_business_approver: boolean }[]
}
export type Me = { id: number; username: string; email: string; full_name: string; mfa_enabled: boolean; is_superuser: boolean; must_change_password: boolean; notify_email_enabled: boolean; trial?: boolean; companies: Company[]; global_permissions: string[]; global_role_names: string[] }

type Ctx = {
  me: Me | null; company: Company | null; loading: boolean
  can: (perm: string | string[]) => boolean
  canGlobal: (perm: string | string[]) => boolean
  reload: () => Promise<void>; logout: () => Promise<void>; switchCompany: (id: number) => void
  finishLogin: (tokens: { access: string; refresh: string }) => Promise<void>
  needsCompanyChoice: boolean
}
const AuthCtx = createContext<Ctx>(null as any)

export function AuthProvider({ children }: { children: ReactNode }) {
  const [me, setMe] = useState<Me | null>(null)
  const [loading, setLoading] = useState(() => session.hasRefresh())
  const [companyId, setCompanyId] = useState<number | null>(() => Number(session.company()) || null)
  // Set only by finishLogin (an actual sign-in just happened), never by the mount-time session
  // restore -- so a page refresh with an already-chosen company goes straight back in, but a
  // fresh login always asks a multi-company user which company they mean before entering it.
  const [justAuthenticated, setJustAuthenticated] = useState(false)

  const reload = useCallback(async () => {
    try {
      const m = await get<Me>('/auth/me/')
      setMe(m)
      const valid = m.companies.find((c) => c.id === companyId) || m.companies[0]
      if (valid) { session.setCompany(valid.id); setCompanyId(valid.id) }
    } catch { setMe(null) } finally { setLoading(false) }
  }, [companyId])

  const logout = useCallback(async () => {
    try { await post('/auth/logout/', { refresh: sessionStorage.getItem('erp.refresh') }) } catch { /* ignore */ }
    session.clear(); setMe(null)
  }, [])

  useEffect(() => {
    setUnauthorizedHandler(() => { session.clear(); setMe(null) })
    // One-shot session restore on mount: reload() is async and only touches state after
    // awaiting the network call, so this isn't a synchronous cascading setState.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    if (session.hasRefresh()) reload()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  // auto-logout after 30 minutes of inactivity
  useEffect(() => {
    if (!me) return
    let t: number
    const reset = () => { clearTimeout(t); t = window.setTimeout(() => logout(), 30 * 60 * 1000) }
    const evs = ['mousemove', 'keydown', 'click']
    evs.forEach((e) => window.addEventListener(e, reset))
    reset()
    return () => { clearTimeout(t); evs.forEach((e) => window.removeEventListener(e, reset)) }
  }, [me, logout])

  const company = me?.companies.find((c) => c.id === companyId) || me?.companies[0] || null
  const can = (perm: string | string[]) => {
    if (!company) return false
    const ps = Array.isArray(perm) ? perm : [perm]
    return ps.some((p) => company.permissions.includes(p))
  }
  const canGlobal = (perm: string | string[]) => {
    if (!me) return false
    if (me.is_superuser) return true
    const ps = Array.isArray(perm) ? perm : [perm]
    return ps.some((p) => me.global_permissions.includes(p))
  }
  const finishLogin = async (t: { access: string; refresh: string }) => { session.setTokens(t.access, t.refresh); setJustAuthenticated(true); await reload() }
  // Previously this did window.location.assign('/') to force a full reload -- not because the
  // in-memory access token or any auth state actually needed refreshing (company scoping is a
  // plain X-Company header read from localStorage on every request, see api.ts, so it takes
  // effect on the very next call with no server round trip), but only as a crude way to reset
  // justAuthenticated (nothing else did) and to force every mounted page to refetch its data.
  // That reload forced a refresh-token redemption; SIMPLE_JWT rotates+blacklists refresh tokens,
  // so a second concurrent refresh (e.g. from Layout's presence heartbeat remounting at the same
  // moment) could hit an already-blacklisted token, get a 401, and trip the global unauthorized
  // handler -- logging the user out even though nothing about their session had actually expired.
  // Just update state instead: setJustAuthenticated(false) directly replaces the reload's reset,
  // and keying the routed content on company.id (see App.tsx) remounts every page the same way a
  // navigation would, without touching tokens at all.
  const switchCompany = (id: number) => { session.setCompany(id); setCompanyId(id); setJustAuthenticated(false) }
  const needsCompanyChoice = justAuthenticated && !!me && me.companies.length > 1
  return <AuthCtx.Provider value={{ me, company, loading, can, canGlobal, reload, logout, switchCompany, finishLogin, needsCompanyChoice }}>{children}</AuthCtx.Provider>
}

export const useAuth = () => useContext(AuthCtx)
export { api }
