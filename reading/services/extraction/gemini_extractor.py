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

    def extract(self, pdf_bytes: bytes, answer_key_bytes: bytes = None, answer_key_name: str = "") -> dict:
        # Imported lazily so the package only needs to be installed if this
        # provider is actually selected.
        from google import genai
        from google.genai import types

        client = genai.Client(api_key=self.api_key)
        prompt = build_extraction_prompt(settings.READING_TOTAL_QUESTIONS)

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
                    max_output_tokens=8192,  # Reading JSON is 3-5x larger than Listening;
                                             # without this the model truncates silently and
                                             # the JSON parse fails.
                ),
            )
        except Exception as exc:  # noqa: BLE001 — surface any SDK/network error
            raise ExtractionError(f"Gemini request failed: {exc}") from exc

        if not response.text:
            raise ExtractionError("Gemini returned no text in its response.")

        return self.parse_json_response(response.text)