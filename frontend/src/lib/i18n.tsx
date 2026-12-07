import { createContext, useContext, useEffect, useState, type ReactNode } from 'react'

export type Lang = 'en' | 'ar'
type Ctx = { lang: Lang; dir: 'ltr' | 'rtl'; setLang: (l: Lang) => void; t: (en: string, ar: string) => string }

const LangContext = createContext<Ctx | null>(null)

// Item #29 -- Arabic RTL: a deliberately tiny i18n layer (no key dictionary / no library) so a
// translation sits right next to the English text it replaces at the call site, matching how this
// codebase already writes bilingual fields (e.g. Partners.tsx's "الاسم بالعربية" labels) rather than
// introducing a separate key-lookup indirection for ~1000+ short UI strings.
export function LangProvider({ children }: { children: ReactNode }) {
  const [lang, setLangState] = useState<Lang>(() => (localStorage.getItem('lang') === 'ar' ? 'ar' : 'en'))
  const dir: 'ltr' | 'rtl' = lang === 'ar' ? 'rtl' : 'ltr'
  useEffect(() => {
    document.documentElement.lang = lang
    document.documentElement.dir = dir
  }, [lang, dir])
  const setLang = (l: Lang) => { localStorage.setItem('lang', l); setLangState(l) }
  const t = (en: string, ar: string) => (lang === 'ar' ? ar : en)
  return <LangContext.Provider value={{ lang, dir, setLang, t }}>{children}</LangContext.Provider>
}

export function useLang() {
  const ctx = useContext(LangContext)
  if (!ctx) throw new Error('useLang must be used within LangProvider')
  return ctx
}
