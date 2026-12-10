import frappe
from frappe.utils.password import get_decrypted_password

OLD_SETTINGS = "Chat Translate Settings"
OLD_TRANSLATION = "Chat Message Translation"
NEW_SETTINGS = "Raven Translation Settings"
NEW_TRANSLATION = "Raven Message Translation"
KEYS = ("api_key", "gemini_api_key", "openai_api_key")


def execute():
	"""Take over the settings and stored translations of the Frappe Chat Translate app, which
	did this job before. The app is switched off so that a message is not translated twice."""
	if not frappe.db.exists("DocType", OLD_SETTINGS):
		return
	copy_settings()
	copy_translations()


def copy_settings():
	old = frappe.db.get_singles_dict(OLD_SETTINGS)
	settings = frappe.get_doc(NEW_SETTINGS)
	for field in settings.meta.get(
		"fields", {"fieldtype": ("not in", ("Section Break", "Column Break"))}
	):
		if field.fieldname in KEYS:
			key = get_decrypted_password(OLD_SETTINGS, OLD_SETTINGS, field.fieldname, raise_exception=False)
			settings.set(field.fieldname, key)
		elif old.get(field.fieldname) is not None:
			settings.set(field.fieldname, old[field.fieldname])
	settings.save(ignore_permissions=True)
	frappe.db.set_single_value(OLD_SETTINGS, "enabled", 0)


def copy_translations():
	old = frappe.qb.DocType(OLD_TRANSLATION)
	message = frappe.qb.DocType("Raven Message")
	existing = frappe.qb.DocType(NEW_TRANSLATION)
	rows = (
		frappe.qb.from_(old)
		.join(message)
		.on(message.name == old.message)
		.left_join(existing)
		.on((existing.message == old.message) & (existing.language == old.language))
		.where(existing.name.isnull())
		# The app never translated captions, and stored an empty row for them.
		.where(message.message_type == "Text")
		.select(
			old.name,
			old.owner,
			old.creation,
			old.modified,
			old.modified_by,
			old.message,
			message.channel_id,
			old.language,
			old.source_language,
			old.text,
			old.model,
		)
		.run(as_dict=True)
	)
	if rows:
		fields = list(rows[0])
		frappe.db.bulk_insert(NEW_TRANSLATION, fields, [[row[f] for f in fields] for row in rows])
