import type { FrappeCallClient } from "@stores/linkPreviews/store"

/** null = nothing to show: the message is already in the reader's language. */
export type Translation = string | null

type Listener = () => void
type Request = { id: string; text: string; attempts: number }
type TranslationsResponse = { message: Record<string, Translation> }

/** Collect a screen of messages into one call. Also gives an edit time to be saved. */
const FLUSH_DELAY_MS = 300
/** The server's cap per call. */
const MAX_BATCH = 50
/** A message without an answer (engine down, edit not saved yet) is asked for again, this often. */
const MAX_ATTEMPTS = 3
const RETRY_DELAY_MS = 3000

const keyOf = (id: string, text: string) => `${id}\n${text}`

/**
 * Translations into the reader's language, per message AND text: an edited message is a new
 * entry, so an answer for the old text can never appear under the new one.
 */
export class MessageTranslationStore {
    private entries = new Map<string, Translation>()
    private listeners = new Map<string, Set<Listener>>()
    private pending = new Map<string, Request>()
    /** Keys in a running call or waiting for a retry. */
    private waiting = new Set<string>()
    private flushTimer: ReturnType<typeof setTimeout> | null = null
    private client: FrappeCallClient | null = null

    setClient(client: FrappeCallClient) {
        this.client = client
    }

    /** undefined = not known yet. */
    get(id: string, text: string): Translation | undefined {
        return this.entries.get(keyOf(id, text))
    }

    subscribe(id: string, text: string, listener: Listener): () => void {
        const key = keyOf(id, text)
        const set = this.listeners.get(key) ?? new Set()
        this.listeners.set(key, set.add(listener))
        return () => {
            set.delete(listener)
            if (set.size === 0 && this.listeners.get(key) === set) this.listeners.delete(key)
        }
    }

    /** Ask for a translation. No-op when it is already known or on its way. */
    register(id: string, text: string) {
        const key = keyOf(id, text)
        if (this.entries.has(key) || this.pending.has(key) || this.waiting.has(key)) return
        this.pending.set(key, { id, text, attempts: 0 })
        this.scheduleFlush()
    }

    private scheduleFlush() {
        this.flushTimer ??= setTimeout(() => {
            this.flushTimer = null
            void this.flush()
        }, FLUSH_DELAY_MS)
    }

    /** One message id per call: the request is keyed by id, so a second text of it waits. */
    private takeBatch(): Map<string, Request> {
        const batch = new Map<string, Request>()
        const ids = new Set<string>()
        for (const [key, request] of this.pending) {
            if (batch.size === MAX_BATCH) break
            if (ids.has(request.id)) continue
            ids.add(request.id)
            batch.set(key, request)
        }
        for (const key of batch.keys()) {
            this.pending.delete(key)
            this.waiting.add(key)
        }
        return batch
    }

    private async flush() {
        if (!this.client) return
        const batch = this.takeBatch()
        if (this.pending.size > 0) this.scheduleFlush()
        const answers = await this.fetch([...batch.values()])
        for (const [key, request] of batch) {
            if (request.id in answers) this.resolve(key, answers[request.id])
            else this.retryLater(key, request)
        }
    }

    private async fetch(requests: Request[]): Promise<Record<string, Translation>> {
        const messages = Object.fromEntries(requests.map(({ id, text }) => [id, text]))
        try {
            const response = await this.client!.post<TranslationsResponse>(
                "raven.api.message_translation.get_translations",
                { messages },
            )
            return response.message ?? {}
        } catch {
            return {}
        }
    }

    private resolve(key: string, translation: Translation) {
        this.waiting.delete(key)
        this.entries.set(key, translation)
        this.listeners.get(key)?.forEach((listener) => listener())
    }

    /** After the last attempt the key is free again: reopening the channel asks once more. */
    private retryLater(key: string, request: Request) {
        const attempts = request.attempts + 1
        if (attempts >= MAX_ATTEMPTS) {
            this.waiting.delete(key)
            return
        }
        setTimeout(() => {
            this.waiting.delete(key)
            this.pending.set(key, { ...request, attempts })
            this.scheduleFlush()
        }, RETRY_DELAY_MS * attempts)
    }
}

export const messageTranslationStore = new MessageTranslationStore()
