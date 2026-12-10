import { useCallback, useContext, useEffect, useSyncExternalStore } from "react"
import { FrappeConfig, FrappeContext } from "frappe-react-sdk"
import type { Message } from "@raven/types/common/Message"
import { isOptimistic } from "@stores/messages/types"
import { messageTranslationStore } from "./store"

/** The language messages are translated into for this user. Undefined = translation is off. */
export const translationLanguage = (): string | undefined => window.frappe?.boot?.raven_translation_language

/** Polls, system and bot messages are not translated, and a message being sent has no id yet. */
const translatableText = (message: Message): string | undefined => {
    if (!translationLanguage() || message.is_bot_message || isOptimistic(message)) return undefined
    if (message.message_type === "Poll" || message.message_type === "System") return undefined
    return message.text?.trim() ? message.text : undefined
}

/** The message in the reader's own language, or null / undefined when there is nothing to show. */
export const useMessageTranslation = (message: Message) => {
    const { call } = useContext(FrappeContext) as FrappeConfig
    const id = message.name
    const text = translatableText(message)

    useEffect(() => {
        if (text === undefined) return
        messageTranslationStore.setClient(call)
        messageTranslationStore.register(id, text)
    }, [id, text, call])

    return useSyncExternalStore(
        useCallback(
            (onChange) => (text === undefined ? () => {} : messageTranslationStore.subscribe(id, text, onChange)),
            [id, text],
        ),
        () => (text === undefined ? undefined : messageTranslationStore.get(id, text)),
    )
}
