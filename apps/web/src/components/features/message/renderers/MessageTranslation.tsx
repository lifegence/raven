import type { Message } from "@raven/types/common/Message"
import { translationLanguage, useMessageTranslation } from "@stores/messageTranslations/useMessageTranslation"

/** The message in the reader's own language, shown under the original. Plain text, never HTML. */
export const MessageTranslation = ({ message }: { message: Message }) => {
    const translation = useMessageTranslation(message)
    if (!translation) return null
    return (
        <div
            lang={translationLanguage()}
            data-message-translation=""
            className="w-fit max-w-full border-l-2 border-outline-gray-3 pl-2 text-p-base text-ink-gray-7 whitespace-pre-wrap wrap-break-word"
        >
            {translation}
        </div>
    )
}
