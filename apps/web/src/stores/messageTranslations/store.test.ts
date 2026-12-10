import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { MessageTranslationStore, type Translation } from "./store"

type Answer = (messages: Record<string, string>) => Record<string, Translation>

const setup = (answer: Answer) => {
    const store = new MessageTranslationStore()
    const post = vi.fn(async (_method: string, params?: Record<string, unknown>) => ({
        message: answer(params?.messages as Record<string, string>),
    }))
    store.setClient({ post: post as never })
    return { store, post }
}

const translateAll: Answer = (messages) =>
    Object.fromEntries(Object.entries(messages).map(([id, text]) => [id, `[ja] ${text}`]))

describe("messageTranslationStore", () => {
    beforeEach(() => void vi.useFakeTimers())
    afterEach(() => void vi.useRealTimers())

    it("asks for a screen of messages in one call and notifies each", async () => {
        const { store, post } = setup(translateAll)
        const listener = vi.fn()
        store.subscribe("m1", "hello", listener)
        store.register("m1", "hello")
        store.register("m2", "bye")
        await vi.advanceTimersByTimeAsync(300)
        expect(post).toHaveBeenCalledTimes(1)
        expect(store.get("m1", "hello")).toBe("[ja] hello")
        expect(store.get("m2", "bye")).toBe("[ja] bye")
        expect(listener).toHaveBeenCalledTimes(1)
    })

    it("never asks twice for an answered message, also when there is nothing to show", async () => {
        const { store, post } = setup(() => ({ m1: null }))
        store.register("m1", "こんにちは")
        await vi.advanceTimersByTimeAsync(300)
        store.register("m1", "こんにちは")
        await vi.advanceTimersByTimeAsync(10_000)
        expect(store.get("m1", "こんにちは")).toBeNull()
        expect(post).toHaveBeenCalledTimes(1)
    })

    it("keeps the old translation away from an edited message", async () => {
        const { store, post } = setup(translateAll)
        store.register("m1", "one")
        store.register("m1", "two")
        expect(store.get("m1", "two")).toBeUndefined()
        await vi.advanceTimersByTimeAsync(600)
        expect(post).toHaveBeenCalledTimes(2)
        expect(store.get("m1", "one")).toBe("[ja] one")
        expect(store.get("m1", "two")).toBe("[ja] two")
    })

    it("retries a missing answer and gives up after three attempts", async () => {
        const { store, post } = setup(() => ({}))
        store.register("m1", "hello")
        await vi.advanceTimersByTimeAsync(60_000)
        expect(post).toHaveBeenCalledTimes(3)
        store.register("m1", "hello")
        await vi.advanceTimersByTimeAsync(300)
        expect(post).toHaveBeenCalledTimes(4)
    })

    it("survives a failed call", async () => {
        const store = new MessageTranslationStore()
        const post = vi.fn().mockRejectedValueOnce(new Error("offline")).mockResolvedValue({ message: { m1: "やあ" } })
        store.setClient({ post })
        store.register("m1", "hi")
        await vi.advanceTimersByTimeAsync(10_000)
        expect(store.get("m1", "hi")).toBe("やあ")
    })

    it("splits more than fifty messages over several calls", async () => {
        const { store, post } = setup(translateAll)
        for (let i = 0; i < 60; i++) store.register(`m${i}`, "x")
        await vi.advanceTimersByTimeAsync(600)
        expect(post).toHaveBeenCalledTimes(2)
        expect(store.get("m59", "x")).toBe("[ja] x")
    })
})
