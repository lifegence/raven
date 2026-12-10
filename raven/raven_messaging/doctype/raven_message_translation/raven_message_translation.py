# Copyright (c) 2026, Lifegence Corporation and contributors
# For license information, please see license.txt

import frappe
from frappe.model.document import Document


class RavenMessageTranslation(Document):
	pass


def on_doctype_update():
	# One translation per message and language, also when two readers open a message together.
	frappe.db.add_unique(
		"Raven Message Translation",
		fields=["message", "language"],
		constraint_name="unique_message_language",
	)
