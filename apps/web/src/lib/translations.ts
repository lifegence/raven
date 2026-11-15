import dayjs from "dayjs"
import { siteFetch } from "@lib/site"

type Boot = { lang?: string; __messages?: Record<string, string>; translations_version?: string }

/**
 * Puts the user's translations where `_()` reads them. Frappe 15 and 16 ship them in the boot
 * as `__messages`. Frappe develop ships only a version stamp and serves the table from
 * `get_boot_translations`, which the browser caches by that version.
 */
// Calls can overlap: the native app installs a cached boot while a fresh one loads. Only the
// newest call may write, or a stale table arriving last would replace the current one.
let newest = 0

// dayjs locale files (weekday and month names, AM/PM, "3 days ago"), one small chunk each, so only
// the user's language is downloaded. English is built into dayjs.
type DayjsLocale = Exclude<Parameters<typeof dayjs.locale>[0], string | undefined>
const DAYJS_LOCALES = import.meta.glob<{ default: DayjsLocale }>("../../../../node_modules/dayjs/esm/locale/*.js")

export const loadDayjsLocale = async (lang?: string): Promise<void> => {
    const code = (lang ?? "").toLowerCase()
    if (!code || code === "en" || code.startsWith("en-")) return
    const path = (c: string) => `../../../../node_modules/dayjs/esm/locale/${c}.js`
    const load = DAYJS_LOCALES[path(code)] ?? DAYJS_LOCALES[path(code.split("-")[0])]
    if (!load) return
    try {
        dayjs.locale((await load()).default)
    } catch {
        // Offline before the chunk was cached: dates stay in English.
    }
}

export const loadTranslations = async (boot: Boot): Promise<void> => {
    const call = ++newest
    if (!window.frappe) window.frappe = {}
    const locale = loadDayjsLocale(boot.lang)
    // Before the first await, so a boot that carries the table installs it at once.
    if (boot.__messages) {
        window.frappe._messages = boot.__messages
        await locale
        return
    }
    const [table] = await Promise.all([boot.translations_version ? fetchTranslations(boot) : {}, locale])
    if (call === newest) window.frappe._messages = table
}

// Nothing renders until this settles, so a stalled connection must not hold the app.
const TRANSLATIONS_TIMEOUT_MS = 8_000

const fetchTranslations = async (boot: Boot): Promise<Record<string, string>> => {
    const params = new URLSearchParams({ v: boot.translations_version ?? "", lang: boot.lang ?? "" })
    // The signal covers the body read as well as the headers.
    const abort = new AbortController()
    const timer = setTimeout(() => abort.abort(), TRANSLATIONS_TIMEOUT_MS)
    try {
        const res = await siteFetch(`/api/method/frappe.translate.get_boot_translations?${params}`, { headers: { Accept: "application/json" }, signal: abort.signal })
        if (!res.ok) return {}
        const body = (await res.json()) as { message?: Record<string, string> }
        return body.message ?? {}
    } catch {
        // Offline, unreachable, or too slow: the source strings show.
        return {}
    } finally {
        clearTimeout(timer)
    }
}
