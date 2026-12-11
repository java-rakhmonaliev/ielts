from django.conf import settings
from .base import BaseExtractor, ExtractionError
from .prompt import build_extraction_prompt


class GeminiExtractor(BaseExtractor):
    def __init__(self, api_key=None, model=None):
        self.api_key = api_key or settings.GEMINI_API_KEY
        self.model = model or settings.GEMINI_MODEL
        if not self.api_key:
            raise ExtractionError(
                "GEMINI_API_KEY is not set. Add it to .env, or set "
                "AI_PROVIDER=claude to use Claude instead."
            )

    def extract(self, pdf_bytes: bytes, answer_key_bytes: bytes = None, answer_key_name: str = "", exam_type: str = "ielts") -> dict:
        # Imported lazily so the package only needs to be installed if this
        # provider is actually selected.
        from google import genai
        from google.genai import types

        client = genai.Client(
            api_key=self.api_key,
            http_options=types.HttpOptions(timeout=120_000),
        )
        total_q = 35 if exam_type == "cefr" else settings.READING_TOTAL_QUESTIONS
        prompt = build_extraction_prompt(total_q, exam_type=exam_type)

        try:
            response = client.models.generate_content(
                model=self.model,
                contents=[
                    types.Part.from_bytes(data=pdf_bytes, mime_type="application/pdf"),
                    prompt,
                ],
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    temperature=0.1,
                    # gemini-3.5-flash is a thinking model: reasoning tokens are
                    # drawn from max_output_tokens, so without disabling them the
                    # large Reading JSON truncates mid-string. Extraction is pure
                    # transcription — no reasoning needed — so spend it all on output.
                    thinking_config=types.ThinkingConfig(thinking_budget=0),
                    max_output_tokens=32768,
                ),
            )
        except Exception as exc:  # noqa: BLE001 — surface any SDK/network error
            raise ExtractionError(f"Gemini request failed: {exc}") from exc

        if not response.text:
            raise ExtractionError("Gemini returned no text in its response.")

        return self.parse_json_response(response.text)