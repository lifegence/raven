import frappe

from raven.message_translation.service import translate_messages

# One screen of messages at most, the same cap as link previews.
MAX_BATCH = 50


# POST: the first reader's request stores the translation, and Frappe commits POST requests only.
@frappe.whitelist(methods=["POST"])
def get_translations(messages: dict):
	"""
	Translations into the session user's language for the messages on screen, given as
	{message id: text}. See translate_messages for what null and a missing id mean.
	"""
	frappe.only_for("Raven User")
	texts = {name: text for name, text in list(messages.items())[:MAX_BATCH] if isinstance(text, str)}
	return translate_messages(texts, frappe.session.user)
