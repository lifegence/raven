import { beforeEach, describe, expect, it, vi, afterEach } from "vitest"
import dayjs from "dayjs"
import { loadDayjsLocale, loadTranslations } from "./translations"

const siteFetch = vi.fn()
vi.mock("@lib/site", () => ({ siteFetch: (...args: unknown[]) => siteFetch(...args) }))

describe("loadTranslations", () => {
    beforeEach(() => {
        vi.stubGlobal("window", {})
        siteFetch.mockReset()
    })

    it("takes the table from a boot that carries it, as Frappe 15 and 16 do", async () => {
        await loadTranslations({ lang: "tr", __messages: { Hello: "Merhaba" } })
        expect(window.frappe._messages).toEqual({ Hello: "Merhaba" })
        expect(siteFetch).not.toHaveBeenCalled()
    })

    it("fetches the table by version and language when the boot has only a version stamp", async () => {
        siteFetch.mockResolvedValue({ ok: true, json: async () => ({ message: { Hello: "Merhaba" } }) })
        await loadTranslations({ lang: "tr", translations_version: "abc_1" })
        expect(siteFetch.mock.calls[0][0]).toBe("/api/method/frappe.translate.get_boot_translations?v=abc_1&lang=tr")
        expect(window.frappe._messages).toEqual({ Hello: "Merhaba" })
    })

    it("gives up on a fetch that stalls and shows the source strings", async () => {
        vi.useFakeTimers()
        // Never answers on its own; rejects only when the loader's signal aborts it.
        siteFetch.mockImplementation((_path: string, init: RequestInit) => new Promise((_resolve, reject) => {
            init.signal?.addEventListener("abort", () => reject(new Error("aborted")))
        }))
        const loading = loadTranslations({ lang: "tr", translations_version: "abc_1" })
        await vi.advanceTimersByTimeAsync(8_000)
        await loading
        expect(window.frappe._messages).toEqual({})
        vi.useRealTimers()
    })

    it("lets only the newest call write when fetches overlap", async () => {
        // The first call's answer is held back until after the second has landed.
        let answerFirst: (value: unknown) => void = () => {}
        siteFetch
            .mockImplementationOnce(() => new Promise((resolve) => { answerFirst = resolve }))
            .mockResolvedValueOnce({ ok: true, json: async () => ({ message: { Hello: "Hallo" } }) })
        const first = loadTranslations({ lang: "tr", translations_version: "old" })
        await loadTranslations({ lang: "de", translations_version: "new" })
        expect(window.frappe._messages).toEqual({ Hello: "Hallo" })
        answerFirst({ ok: true, json: async () => ({ message: { Hello: "Merhaba" } }) })
        await first
        expect(window.frappe._messages).toEqual({ Hello: "Hallo" })
    })

    it("falls back to the source strings when the fetch fails", async () => {
        siteFetch.mockRejectedValue(new Error("offline"))
        await loadTranslations({ lang: "tr", translations_version: "abc_1" })
        expect(window.frappe._messages).toEqual({})
    })
})

describe("loadDayjsLocale", () => {
    afterEach(() => { dayjs.locale("en") })

    it("switches dayjs to the user's language", async () => {
        await loadDayjsLocale("ja")
        expect(dayjs("2026-11-17").format("dddd A")).toBe("火曜日 午前")
    })

    it("falls back to the base language and leaves English alone", async () => {
        await loadDayjsLocale("pt-XX")
        expect(dayjs.locale()).toBe("pt")
        dayjs.locale("en")
        await loadDayjsLocale("en-US")
        expect(dayjs.locale()).toBe("en")
    })

    it("ignores a language dayjs does not know", async () => {
        await loadDayjsLocale("xx")
        expect(dayjs.locale()).toBe("en")
    })
})
