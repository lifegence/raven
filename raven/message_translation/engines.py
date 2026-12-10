"""Translation engines: one batch of messages in, {message id: {source_language, text}} out.

An engine returns None on failure, after logging it. The caller then leaves the messages
untranslated and they are asked for again later.
"""

import json

import frappe

LANGUAGE_NAMES = {"ja": "Japanese", "vi": "Vietnamese", "en": "English"}

DEFAULT_MODELS = {
	"Anthropic Claude": "claude-opus-5",
	"Google Gemini": "gemini-2.5-flash",
	"OpenAI": "gpt-6-sol",
}


def model_name(settings) -> str:
	if settings.provider == "Google Gemini":
		return settings.gemini_model or DEFAULT_MODELS["Google Gemini"]
	if settings.provider == "OpenAI":
		return settings.openai_model or DEFAULT_MODELS["OpenAI"]
	return settings.model or DEFAULT_MODELS["Anthropic Claude"]


def build_prompt(items: list[tuple[str, str]], target: str, settings) -> tuple[str, str, dict]:
	"""(system instruction, user message, JSON schema) for one batch; shared by every engine.
	Each message's language is detected and the message is translated into `target`."""
	glossary = [line.strip() for line in (settings.glossary or "").splitlines() if line.strip()]
	system = (
		"You translate workplace chat messages between colleagues who write in different languages. "
		"Keep the tone and level of politeness of each original; render greetings and sign-offs as the "
		"natural polite business expression of the target language. Keep code, identifiers, IDs, URLs, "
		"file names and numbers exactly as written, and keep dates in the format the writer used. "
		"Translate only; do not add explanations."
	)
	if settings.translation_context:
		system += f"\nContext: {settings.translation_context.strip()}"
	if glossary:
		system += (
			'\nGlossary ("term" = keep untranslated, "term => rendering" = always use that rendering):\n'
			+ "\n".join(glossary)
		)
	schema = {
		"type": "object",
		"properties": {
			"items": {
				"type": "array",
				"items": {
					"type": "object",
					"properties": {
						"id": {"type": "string"},
						# ISO 639-1 code of the language the message is written in
						"source_language": {"type": "string"},
						"text": {"type": "string"},
					},
					"required": ["id", "source_language", "text"],
					"additionalProperties": False,
				},
			}
		},
		"required": ["items"],
		"additionalProperties": False,
	}
	name = f"{target} ({LANGUAGE_NAMES.get(target, target)})"
	messages_xml = "\n".join(f'<message id="{mid}">\n{text}\n</message>' for mid, text in items)
	user = (
		f"Translate each message below into {name}. For each message return its id, its original "
		"language as an ISO 639-1 code in source_language, and the translation in text. If a message is "
		f"already in {name}, return it unchanged.\n\n{messages_xml}"
	)
	return system, user, schema


def _rows(text: str | None) -> dict[str, dict] | None:
	text = (text or "").strip()
	if text.startswith("```"):  # engines without structured output may fence their JSON
		text = text.split("\n", 1)[-1].rsplit("```", 1)[0]
	try:
		data = json.loads(text) if text else None
	except json.JSONDecodeError:
		frappe.log_error(
			title="Raven translation", message="Raven translation: response was not valid JSON"
		)
		return None
	return {row["id"]: row for row in (data or {}).get("items", []) if row.get("id")}


def call_llm(items: list[tuple[str, str]], target: str, settings) -> dict[str, dict] | None:
	"""Translate with the engine chosen in settings.
	Returns {message id: {"source_language": str, "text": str}} or None on failure (already logged)."""
	if settings.provider == "Google Gemini":
		return call_gemini(items, target, settings)
	if settings.provider == "OpenAI":
		return call_openai(items, target, settings)
	return call_claude(items, target, settings)


# ---------------------------------------------------------------- Anthropic Claude


def build_request(items: list[tuple[str, str]], target: str, settings) -> dict:
	system, user, schema = build_prompt(items, target, settings)
	return dict(
		model=model_name(settings),
		max_tokens=16000,
		system=system,
		output_config={
			"effort": settings.effort or "low",
			"format": {"type": "json_schema", "schema": schema},
		},
		messages=[{"role": "user", "content": user}],
	)


def call_claude(items: list[tuple[str, str]], target: str, settings) -> dict[str, dict] | None:
	import anthropic

	api_key = settings.get_password("api_key", raise_exception=False) or None
	client = anthropic.Anthropic(api_key=api_key, timeout=60.0, max_retries=2)
	try:
		# Opus-tier safety classifiers can decline a request; let the server re-run it on the
		# recommended fallback model instead of losing the translation.
		response = client.beta.messages.create(
			betas=["server-side-fallback-2026-07-01"],
			fallbacks="default",
			**build_request(items, target, settings),
		)
	except anthropic.AuthenticationError:
		frappe.log_error(title="Raven translation", message="Raven translation: invalid Claude API key")
		return None
	except anthropic.RateLimitError:
		frappe.log_error(title="Raven translation", message="Raven translation: Claude rate limited")
		return None
	except anthropic.APIStatusError as e:
		frappe.log_error(
			title="Raven translation",
			message=f"Raven translation: Claude API error {e.status_code}: {e.message}",
		)
		return None
	except anthropic.APIConnectionError:
		frappe.log_error(title="Raven translation", message="Raven translation: Claude connection error")
		return None
	except (TypeError, anthropic.AnthropicError) as e:
		# e.g. no API key configured and none in the environment: keep serving cached translations
		frappe.log_error(
			title="Raven translation", message=f"Raven translation: could not call Claude: {e}"
		)
		return None

	if response.stop_reason == "refusal":
		frappe.log_error(
			title="Raven translation",
			message=f"Raven translation: refused ({getattr(response.stop_details, 'category', None)})",
		)
		return None
	if response.stop_reason == "max_tokens":
		frappe.log_error(
			title="Raven translation", message="Raven translation: output truncated (max_tokens)"
		)
		return None
	return _rows(next((b.text for b in response.content if b.type == "text"), None))


# ---------------------------------------------------------------- Google Gemini


def build_gemini_config(system: str, schema: dict):
	from google.genai import types

	return types.GenerateContentConfig(
		system_instruction=system,
		response_mime_type="application/json",
		response_json_schema=schema,
		max_output_tokens=16000,
	)


def call_gemini(items: list[tuple[str, str]], target: str, settings) -> dict[str, dict] | None:
	from google import genai
	from google.genai import errors, types

	system, user, schema = build_prompt(items, target, settings)
	# empty key: the SDK falls back to the GEMINI_API_KEY / GOOGLE_API_KEY environment variables
	api_key = settings.get_password("gemini_api_key", raise_exception=False) or None
	try:
		client = genai.Client(api_key=api_key, http_options=types.HttpOptions(timeout=60_000))
		response = client.models.generate_content(
			model=model_name(settings), contents=user, config=build_gemini_config(system, schema)
		)
	except errors.ClientError as e:  # 4xx: bad key, unknown model, quota
		frappe.log_error(
			title="Raven translation", message=f"Raven translation: Gemini API error {e.code}: {e.message}"
		)
		return None
	except errors.ServerError as e:
		frappe.log_error(
			title="Raven translation",
			message=f"Raven translation: Gemini server error {e.code}: {e.message}",
		)
		return None
	except Exception as e:  # missing key, network errors
		frappe.log_error(
			title="Raven translation", message=f"Raven translation: could not call Gemini: {e}"
		)
		return None

	feedback = getattr(response, "prompt_feedback", None)
	if feedback and getattr(feedback, "block_reason", None):
		frappe.log_error(
			title="Raven translation",
			message=f"Raven translation: Gemini blocked the request ({feedback.block_reason})",
		)
		return None
	candidate = (response.candidates or [None])[0]
	reason = str(getattr(candidate, "finish_reason", "") or "")
	if reason.endswith("MAX_TOKENS"):
		frappe.log_error(
			title="Raven translation", message="Raven translation: Gemini output truncated (MAX_TOKENS)"
		)
		return None
	if reason and not reason.endswith("STOP"):
		frappe.log_error(
			title="Raven translation", message=f"Raven translation: Gemini stopped ({reason})"
		)
		return None
	return _rows(response.text)


# ---------------------------------------------------------------- OpenAI (and compatible services)


def build_openai_request(
	items: list[tuple[str, str]], target: str, settings, strict: bool = True
) -> dict:
	"""Chat Completions request. `strict`: structured output with the JSON schema (OpenAI, Azure OpenAI).
	Otherwise JSON mode with the schema in the instructions, for compatible servers without
	structured output."""
	system, user, schema = build_prompt(items, target, settings)
	request = dict(model=model_name(settings))
	if strict:
		request["max_completion_tokens"] = 16000
		request["response_format"] = {
			"type": "json_schema",
			"json_schema": {"name": "translations", "schema": schema, "strict": True},
		}
		if not settings.openai_base_url:
			request["reasoning_effort"] = settings.effort or "low"
	else:
		system += "\nAnswer with JSON only, matching this JSON schema:\n" + json.dumps(schema)
		request["response_format"] = {"type": "json_object"}
		request["max_tokens"] = 16000  # older compatible servers know only max_tokens
	request["messages"] = [{"role": "system", "content": system}, {"role": "user", "content": user}]
	return request


def call_openai(items: list[tuple[str, str]], target: str, settings) -> dict[str, dict] | None:
	import openai

	# empty key: the SDK falls back to the OPENAI_API_KEY environment variable
	api_key = settings.get_password("openai_api_key", raise_exception=False) or None
	base_url = (settings.openai_base_url or "").strip() or None
	try:
		client = openai.OpenAI(api_key=api_key, base_url=base_url, timeout=60.0, max_retries=2)
		try:
			response = client.chat.completions.create(**build_openai_request(items, target, settings))
		except openai.BadRequestError:
			if not base_url:
				raise
			# a compatible server that rejects structured output: retry once in JSON mode
			response = client.chat.completions.create(
				**build_openai_request(items, target, settings, strict=False)
			)
	except openai.AuthenticationError:
		frappe.log_error(title="Raven translation", message="Raven translation: invalid OpenAI API key")
		return None
	except openai.RateLimitError as e:
		# 429 covers both rate limits and an exhausted balance (code "insufficient_quota")
		reason = "no credits left" if e.code == "insufficient_quota" else "rate limited"
		frappe.log_error(
			title="Raven translation", message=f"Raven translation: OpenAI {reason} ({e.code})"
		)
		return None
	except openai.APIStatusError as e:
		frappe.log_error(
			title="Raven translation",
			message=f"Raven translation: OpenAI API error {e.status_code}: {e.message}",
		)
		return None
	except openai.APIConnectionError:
		frappe.log_error(title="Raven translation", message="Raven translation: OpenAI connection error")
		return None
	except openai.OpenAIError as e:  # e.g. no API key configured and none in the environment
		frappe.log_error(
			title="Raven translation", message=f"Raven translation: could not call OpenAI: {e}"
		)
		return None

	choice = (response.choices or [None])[0]
	if choice is None:
		frappe.log_error(
			title="Raven translation", message="Raven translation: OpenAI returned no choices"
		)
		return None
	if getattr(choice.message, "refusal", None):
		frappe.log_error(
			title="Raven translation", message="Raven translation: OpenAI refused the request"
		)
		return None
	if choice.finish_reason == "length":
		frappe.log_error(
			title="Raven translation", message="Raven translation: OpenAI output truncated (length)"
		)
		return None
	if choice.finish_reason == "content_filter":
		frappe.log_error(
			title="Raven translation", message="Raven translation: OpenAI content filter stopped the output"
		)
		return None
	return _rows(choice.message.content)
