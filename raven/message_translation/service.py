"""Show every message in the reader's own language.

A message is translated the first time someone with another language opens it, and the result is
stored per (message, language). Everyone else with that language reads the stored translation.
"""

import re
from html import unescape

import frappe

from raven.message_translation.engines import call_llm, model_name

TRANSLATION = "Raven Message Translation"
SETTINGS = "Raven Translation Settings"
TRANSLATABLE_TYPES = ("Text", "File", "Image")  # files and images can carry a caption


def plain_text(content: str | None) -> str:
	"""The visible text of a message, which Raven stores as HTML."""
	text = re.sub(r"<br\s*/?>|</p>|</div>|</li>", "\n", content or "", flags=re.I)
	text = re.sub(r"<[^>]+>", "", text)
	return re.sub(r"\n{3,}", "\n\n", unescape(text)).strip()


def target_language(user: str) -> str | None:
	"""The language messages are translated into for this user. None when translation is off."""
	settings = frappe.get_cached_doc(SETTINGS)
	if not settings.enabled:
		return None
	language = frappe.db.get_value("User", user, "language") or frappe.db.get_default("lang") or ""
	language = language.split("-")[0].lower()
	allowed = {code.strip().lower() for code in (settings.languages or "").split(",") if code.strip()}
	if not language or (allowed and language not in allowed):
		return None
	return language


def is_translatable(message) -> bool:
	if message.message_type not in TRANSLATABLE_TYPES or message.is_bot_message:
		return False
	return bool(plain_text(message.text))


def clear_translations(message: str):
	frappe.db.delete(TRANSLATION, {"message": message})


def translate_messages(texts: dict[str, str], user: str) -> dict[str, str | None]:
	"""Translations for the given {message id: text on screen}.

	None means there is nothing to show (already in the reader's language). A message is left out
	when it cannot be answered now: not readable by the user, the text on screen is not the saved
	one yet (an edit in progress), or the engine failed.
	"""
	language = target_language(user)
	if not language:
		return {}

	messages = {m.name: m for m in readable_messages(list(texts), user) if m.text == texts[m.name]}
	stored = stored_translations(list(messages), language)
	result = {name: shown(stored[name], messages[name]) for name in stored}

	missing = [m for name, m in messages.items() if name not in stored]
	result.update({m.name: None for m in missing if not is_translatable(m)})
	pending = [m for m in missing if is_translatable(m)]
	if pending:
		result.update(translate_and_store(pending, language))
	return result


def readable_messages(names: list[str], user: str) -> list:
	messages = frappe.get_all(
		"Raven Message",
		filters={"name": ("in", names)},
		fields=["name", "channel_id", "text", "message_type", "is_bot_message"],
	)
	# Raven's own rule decides, so a translation never reveals a message the user cannot open.
	readable = {
		channel: frappe.has_permission("Raven Channel", ptype="read", doc=channel, user=user)
		for channel in {m.channel_id for m in messages}
	}
	return [m for m in messages if readable[m.channel_id]]


def stored_translations(names: list[str], language: str) -> dict[str, str | None]:
	if not names:
		return {}
	rows = frappe.get_all(
		TRANSLATION,
		filters={"message": ("in", names), "language": language},
		fields=["message", "text", "source_language"],
	)
	return {row.message: None if row.source_language == language else row.text for row in rows}


def shown(translation: str | None, message) -> str | None:
	"""A translation identical to the original (a URL, a code, a name) would only repeat it."""
	if not translation or translation.strip() == plain_text(message.text):
		return None
	return translation


def translate_and_store(messages: list, language: str) -> dict[str, str | None]:
	settings = frappe.get_cached_doc(SETTINGS)
	rows = call_llm([(m.name, plain_text(m.text)) for m in messages], language, settings)
	result = {}
	for message in messages:
		row = (rows or {}).get(message.name)
		if not row:
			continue
		source = (row.get("source_language") or "").split("-")[0].lower() or None
		text = None if source == language else row.get("text")
		store(message, language, source, text, model_name(settings))
		result[message.name] = shown(text, message)
	return result


def store(message, language: str, source: str | None, text: str | None, model: str):
	# A locking read sees the latest commit: the message may have been edited or deleted while
	# the engine was working, and a translation of the old text must not be kept.
	if frappe.db.get_value("Raven Message", message.name, "text", for_update=True) != message.text:
		return
	try:
		frappe.get_doc(
			{
				"doctype": TRANSLATION,
				"message": message.name,
				"channel_id": message.channel_id,
				"language": language,
				"source_language": source,
				"text": text,
				"model": model,
			}
		).insert(ignore_permissions=True)
	except (frappe.DuplicateEntryError, frappe.UniqueValidationError):
		frappe.clear_last_message()  # another reader stored it meanwhile
