"""Messages in the reader's own language. The engine is replaced by a stand-in that takes ASCII
for English and everything else for Japanese, and prefixes the target language."""

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from raven.api.message_translation import get_translations
from raven.boot import boot_session
from raven.message_translation import service
from raven.patches.v3_2.migrate_from_chat_translate import execute as migrate_from_chat_translate

JA_USER = "translation.ja@example.com"
JA_USER_2 = "translation.ja2@example.com"
VI_USER = "translation.vi@example.com"
OUTSIDER = "translation.out@example.com"
USERS = {JA_USER: "ja", JA_USER_2: "ja", VI_USER: "vi", OUTSIDER: "vi"}
WORKSPACE = "Message Translation Test"
TRANSLATION = "Raven Message Translation"


def fake_engine(items, target, settings):
	out = {}
	for mid, text in items:
		source = "en" if text.isascii() else "ja"
		out[mid] = {
			"source_language": source,
			"text": text if source == target else f"[{target}] {text}",
		}
	return out


class TestMessageTranslation(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		for email, language in USERS.items():
			cls.ensure_user(email, language)
		if not frappe.db.exists("Raven Workspace", WORKSPACE):
			frappe.get_doc(
				{"doctype": "Raven Workspace", "workspace_name": WORKSPACE, "type": "Private"}
			).insert(ignore_permissions=True)
		channel = frappe.get_doc(
			{
				"doctype": "Raven Channel",
				"channel_name": f"translation {frappe.generate_hash(length=6)}",
				"type": "Private",
				"workspace": WORKSPACE,
			}
		).insert(ignore_permissions=True)
		channel.add_members([JA_USER, JA_USER_2, VI_USER])
		cls.channel = channel.name

	@classmethod
	def ensure_user(cls, email, language):
		if not frappe.db.exists("User", email):
			frappe.get_doc(
				{
					"doctype": "User",
					"email": email,
					"first_name": email.split("@")[0],
					"send_welcome_email": 0,
					"roles": [{"role": "Raven User"}],
				}
			).insert(ignore_permissions=True)
		frappe.db.set_value("User", email, "language", language)

	def setUp(self):
		self.set_settings(enabled=1, languages="")
		patcher = patch("raven.message_translation.service.call_llm", side_effect=fake_engine)
		self.engine = patcher.start()
		self.addCleanup(patcher.stop)

	def tearDown(self):
		frappe.set_user("Administrator")

	def set_settings(self, **values):
		settings = frappe.get_doc("Raven Translation Settings")
		settings.update(values)
		settings.save(ignore_permissions=True)

	def send(self, text, **values):
		return frappe.get_doc(
			{
				"doctype": "Raven Message",
				"channel_id": self.channel,
				"message_type": "Text",
				"text": text,
				**values,
			}
		).insert(ignore_permissions=True)

	def read(self, user, *messages):
		frappe.set_user(user)
		try:
			return get_translations({m.name: m.text for m in messages})
		finally:
			frappe.set_user("Administrator")

	def test_everyone_reads_in_their_own_language(self):
		english = self.send("<p>Please review the spec.</p>")
		self.assertEqual(self.read(JA_USER, english), {english.name: "[ja] Please review the spec."})
		self.assertEqual(self.read(VI_USER, english), {english.name: "[vi] Please review the spec."})

		japanese = self.send("<p>仕様を確認してください。</p>")
		self.assertEqual(self.read(VI_USER, japanese), {japanese.name: "[vi] 仕様を確認してください。"})
		self.assertEqual(self.read(JA_USER, japanese), {japanese.name: None})

	def test_stored_translation_is_shared_per_language(self):
		message = self.send("<p>The build is green.</p>")
		self.read(JA_USER, message)
		self.assertEqual(self.read(JA_USER_2, message), {message.name: "[ja] The build is green."})
		self.assertEqual(self.engine.call_count, 1)

	def test_message_already_in_the_language_is_asked_once(self):
		message = self.send("<p>了解です</p>")
		self.assertEqual(self.read(JA_USER, message), {message.name: None})
		self.assertEqual(self.read(JA_USER_2, message), {message.name: None})
		self.assertEqual(self.engine.call_count, 1)

	def test_several_messages_take_one_engine_call(self):
		messages = [self.send(f"<p>Message {i}</p>") for i in range(3)]
		self.assertEqual(len(self.read(VI_USER, *messages)), 3)
		self.assertEqual(self.engine.call_count, 1)

	def test_caption_is_translated(self):
		message = self.send("<p>The new floor plan</p>", message_type="File", file="/files/plan.pdf")
		self.assertEqual(self.read(JA_USER, message), {message.name: "[ja] The new floor plan"})

	def test_bot_and_empty_messages_have_nothing_to_show(self):
		bot = self.send("<p>Automated.</p>", is_bot_message=1)
		empty = self.send("<p> </p>")
		self.assertEqual(self.read(JA_USER, bot, empty), {bot.name: None, empty.name: None})
		self.engine.assert_not_called()

	def test_non_member_gets_nothing(self):
		message = self.send("<p>Internal only.</p>")
		self.read(VI_USER, message)  # stored in the outsider's language too
		self.assertEqual(self.read(OUTSIDER, message), {})

	def test_edit_is_translated_again(self):
		message = self.send("<p>Version one.</p>")
		self.read(VI_USER, message)
		message.text = "<p>Version two.</p>"
		message.save(ignore_permissions=True)
		self.assertEqual(self.read(VI_USER, message), {message.name: "[vi] Version two."})

	def test_text_that_is_not_saved_yet_gets_no_answer(self):
		message = self.send("<p>Saved text.</p>")
		message.text = "<p>Still being saved.</p>"
		self.assertEqual(self.read(VI_USER, message), {})

	def test_translation_of_text_edited_meanwhile_is_not_stored(self):
		message = self.send("<p>Before.</p>")

		def edit_while_translating(items, target, settings):
			frappe.db.set_value("Raven Message", message.name, "text", "<p>After.</p>")
			return fake_engine(items, target, settings)

		self.engine.side_effect = edit_while_translating
		self.read(VI_USER, message)
		self.assertFalse(frappe.db.exists(TRANSLATION, {"message": message.name}))

	def test_second_store_of_the_same_translation_is_ignored(self):
		message = self.send("<p>Once.</p>")
		for _i in range(2):
			service.store(message, "vi", "en", "[vi] Once.", "model")
		self.assertEqual(frappe.db.count(TRANSLATION, {"message": message.name}), 1)

	def test_delete_removes_translations(self):
		message = self.send("<p>Short lived.</p>")
		self.read(VI_USER, message)
		message.delete(ignore_permissions=True)
		self.assertFalse(frappe.db.exists(TRANSLATION, {"message": message.name}))

	def test_translation_equal_to_the_original_is_not_shown(self):
		self.engine.side_effect = lambda items, target, settings: {
			mid: {"source_language": "en", "text": text} for mid, text in items
		}
		message = self.send("<p>https://example.com/x</p>")
		self.assertEqual(self.read(VI_USER, message), {message.name: None})

	def test_engine_failure_is_asked_again_later(self):
		message = self.send("<p>Try again.</p>")
		self.engine.side_effect = lambda *args: None
		self.assertEqual(self.read(VI_USER, message), {})
		self.engine.side_effect = fake_engine
		self.assertEqual(self.read(VI_USER, message), {message.name: "[vi] Try again."})

	def test_switched_off_or_other_language(self):
		message = self.send("<p>Hello.</p>")
		self.set_settings(languages="ja, en")
		self.assertEqual(self.read(VI_USER, message), {})
		self.set_settings(languages="", enabled=0)
		self.assertEqual(self.read(JA_USER, message), {})
		self.engine.assert_not_called()

	def test_boot_tells_the_language(self):
		frappe.set_user(VI_USER)
		self.assertEqual(self.boot().raven_translation_language, "vi")
		frappe.set_user("Administrator")
		self.set_settings(enabled=0)
		self.assertNotIn("raven_translation_language", self.boot())

	def boot(self):
		bootinfo = frappe._dict()
		boot_session(bootinfo)
		return bootinfo

	def test_migration_without_the_old_app_changes_nothing(self):
		if frappe.db.exists("DocType", "Chat Translate Settings"):
			self.skipTest("Frappe Chat Translate is installed")
		migrate_from_chat_translate()
		self.assertTrue(frappe.get_doc("Raven Translation Settings").enabled)
