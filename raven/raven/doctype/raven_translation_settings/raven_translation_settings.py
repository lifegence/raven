# Copyright (c) 2026, Lifegence Corporation and contributors
# For license information, please see license.txt

import frappe
from frappe.model.document import Document


class RavenTranslationSettings(Document):
	def on_update(self):
		# The web app learns from the boot whether to ask for translations.
		frappe.cache.delete_value("bootinfo")
