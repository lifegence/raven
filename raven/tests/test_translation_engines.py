"""Translation engines, without calling one: the clients are replaced by mocks."""

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from raven.message_translation import engines


def translation_settings():
	return frappe.get_cached_doc("Raven Translation Settings")


def fake_engine(items, target, settings):
	return {mid: {"id": mid, "source_language": "en", "text": text} for mid, text in items}


class TestRequest(IntegrationTestCase):
	def test_request_asks_for_source_language_per_message(self):
		req = engines.build_request([("m1", "hi"), ("m2", "chào")], "ja", translation_settings())
		item = req["output_config"]["format"]["schema"]["properties"]["items"]["items"]
		self.assertEqual(item["required"], ["id", "source_language", "text"])
		self.assertIn('<message id="m2">', req["messages"][0]["content"])


class TestEngines(IntegrationTestCase):
	def tearDown(self):
		settings = frappe.get_doc("Raven Translation Settings")
		settings.provider = "Anthropic Claude"
		settings.save(ignore_permissions=True)

	def test_gemini_config_requests_json_with_schema(self):
		system, user, schema = engines.build_prompt([("m1", "hi")], "ja", translation_settings())
		config = engines.build_gemini_config(system, schema)
		self.assertEqual(config.response_mime_type, "application/json")
		self.assertEqual(config.response_json_schema, schema)
		self.assertEqual(config.system_instruction, system)

	def test_engine_follows_settings(self):
		settings = frappe.get_doc("Raven Translation Settings")
		settings.provider = "Google Gemini"
		settings.gemini_model = ""
		settings.save(ignore_permissions=True)
		self.assertEqual(engines.model_name(translation_settings()), "gemini-2.5-flash")
		with (
			patch("raven.message_translation.engines.call_gemini", side_effect=fake_engine) as gemini,
			patch("raven.message_translation.engines.call_claude") as claude,
		):
			engines.call_llm([("m1", "hello")], "ja", translation_settings())
		gemini.assert_called_once()
		claude.assert_not_called()


class OpenAISettings(frappe._dict):
	"""Settings stand-in for the OpenAI engine (no database)."""

	def get_password(self, fieldname, raise_exception=True):
		return self.get(fieldname)


def openai_settings(**values):
	defaults = dict(
		provider="OpenAI",
		openai_api_key="test-key",
		openai_model="",
		openai_base_url="",
		effort="low",
		glossary="",
		translation_context="",
	)
	return OpenAISettings({**defaults, **values})


def openai_response(content, finish_reason="stop", refusal=None):
	message = frappe._dict(content=content, refusal=refusal)
	return frappe._dict(choices=[frappe._dict(message=message, finish_reason=finish_reason)])


def bad_request():
	import httpx
	import openai

	response = httpx.Response(400, request=httpx.Request("POST", "http://test/v1/chat/completions"))
	return openai.BadRequestError("response_format is not supported", response=response, body=None)


TRANSLATED = '{"items": [{"id": "m1", "source_language": "en", "text": "[ja] hello"}]}'


class TestOpenAI(IntegrationTestCase):
	def test_default_model(self):
		self.assertEqual(engines.model_name(openai_settings()), "gpt-6-sol")
		self.assertEqual(
			engines.model_name(openai_settings(openai_model="my-deployment")), "my-deployment"
		)

	def test_request_uses_structured_output_and_effort(self):
		req = engines.build_openai_request([("m1", "hi")], "ja", openai_settings())
		self.assertEqual(req["response_format"]["type"], "json_schema")
		self.assertTrue(req["response_format"]["json_schema"]["strict"])
		self.assertEqual(req["reasoning_effort"], "low")
		self.assertEqual(req["max_completion_tokens"], 16000)
		self.assertEqual([m["role"] for m in req["messages"]], ["system", "user"])

	def test_base_url_request_leaves_out_effort(self):
		req = engines.build_openai_request(
			[("m1", "hi")], "ja", openai_settings(openai_base_url="http://llm/v1")
		)
		self.assertNotIn("reasoning_effort", req)
		self.assertEqual(req["response_format"]["type"], "json_schema")

	def test_json_mode_request_carries_schema_in_instructions(self):
		req = engines.build_openai_request([("m1", "hi")], "ja", openai_settings(), strict=False)
		self.assertEqual(req["response_format"], {"type": "json_object"})
		self.assertEqual(req["max_tokens"], 16000)
		self.assertNotIn("max_completion_tokens", req)
		self.assertIn('"source_language"', req["messages"][0]["content"])

	def test_engine_follows_settings(self):
		with (
			patch("raven.message_translation.engines.call_openai", side_effect=fake_engine) as engine,
			patch("raven.message_translation.engines.call_claude") as claude,
		):
			engines.call_llm([("m1", "hello")], "ja", openai_settings())
		engine.assert_called_once()
		claude.assert_not_called()

	@patch("openai.OpenAI")
	def test_translates(self, client_class):
		create = client_class.return_value.chat.completions.create
		create.return_value = openai_response(TRANSLATED)
		rows = engines.call_openai([("m1", "hello")], "ja", openai_settings())
		self.assertEqual(rows["m1"]["text"], "[ja] hello")
		self.assertEqual(client_class.call_args.kwargs["base_url"], None)

	@patch("openai.OpenAI")
	def test_compatible_server_falls_back_to_json_mode(self, client_class):
		create = client_class.return_value.chat.completions.create
		create.side_effect = [bad_request(), openai_response("```json\n" + TRANSLATED + "\n```")]
		rows = engines.call_openai(
			[("m1", "hello")], "ja", openai_settings(openai_base_url="http://llm/v1")
		)
		self.assertEqual(rows["m1"]["text"], "[ja] hello")
		self.assertEqual(create.call_count, 2)
		self.assertEqual(create.call_args.kwargs["response_format"], {"type": "json_object"})
		self.assertEqual(client_class.call_args.kwargs["base_url"], "http://llm/v1")

	@patch("openai.OpenAI")
	def test_openai_bad_request_is_not_retried(self, client_class):
		create = client_class.return_value.chat.completions.create
		create.side_effect = bad_request()
		self.assertIsNone(engines.call_openai([("m1", "hello")], "ja", openai_settings()))
		self.assertEqual(create.call_count, 1)

	@patch("openai.OpenAI")
	def test_refusal_and_truncation_give_nothing(self, client_class):
		create = client_class.return_value.chat.completions.create
		create.return_value = openai_response(None, refusal="I can't help with that.")
		self.assertIsNone(engines.call_openai([("m1", "hello")], "ja", openai_settings()))
		create.return_value = openai_response('{"items": [', finish_reason="length")
		self.assertIsNone(engines.call_openai([("m1", "hello")], "ja", openai_settings()))

	def test_missing_key_is_logged_not_raised(self):
		with patch.dict("os.environ", {}, clear=False) as env:
			env.pop("OPENAI_API_KEY", None)
			self.assertIsNone(
				engines.call_openai([("m1", "hello")], "ja", openai_settings(openai_api_key=None))
			)

	@patch("openai.OpenAI")
	def test_exhausted_balance_is_logged_as_such(self, client_class):
		import httpx
		import openai

		response = httpx.Response(429, request=httpx.Request("POST", "http://test/v1/chat/completions"))
		error = openai.RateLimitError(
			"You have no credits remaining.", response=response, body={"code": "insufficient_quota"}
		)
		client_class.return_value.chat.completions.create.side_effect = error
		with patch("frappe.log_error") as log_error:
			self.assertIsNone(engines.call_openai([("m1", "hello")], "ja", openai_settings()))
		self.assertIn("no credits left", log_error.call_args.kwargs["message"])
