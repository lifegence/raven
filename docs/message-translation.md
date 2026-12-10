# Message translation

Everyone reads every message in their own language, whatever language it was written in.

- The reader's language is the **Language** of their User.
- A message is translated the first time someone with another language opens it. The result is stored in **Raven Message Translation**, once per message and language, and shared by everyone with that language.
- The translation is shown under the original. Nothing is shown when the message is already in the reader's language.
- An edited message is translated again. Deleting a message or channel deletes its translations.
- Text messages and captions are translated. Polls, system messages and bot messages are not.
- Only people who can read a channel in Raven get translations of its messages.

## Set up

Open **Raven Translation Settings** (System Manager), choose an engine (Anthropic Claude, Google Gemini, OpenAI or an OpenAI-compatible service), enter its key and turn on **Enabled**. The glossary and the context help the engine choose the right terms. Message text is sent to the chosen engine.

## Coming from Frappe Chat Translate

`bench migrate` copies the settings, the keys and the stored translations, and turns the old app off. It can then be uninstalled.
