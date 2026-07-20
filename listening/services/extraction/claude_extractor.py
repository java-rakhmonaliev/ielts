import base64

from django.conf import settings

from .base import BaseExtractor, ExtractionError
from .prompt import build_extraction_prompt


class ClaudeExtractor(BaseExtractor):
    def __init__(self, api_key=None, model=None):
        self.api_key = api_key or settings.ANTHROPIC_API_KEY
        self.model = model or settings.CLAUDE_MODEL
        if not self.api_key:
            raise ExtractionError(
                "ANTHROPIC_API_KEY is not set. Add it to .env, or set "
                "AI_PROVIDER=gemini to use Gemini instead."
            )

    def extract(self, pdf_bytes: bytes) -> dict:
        import anthropic

        client = anthropic.Anthropic(api_key=self.api_key)
        prompt = build_extraction_prompt(settings.LISTENING_TOTAL_QUESTIONS)
        pdf_b64 = base64.standard_b64encode(pdf_bytes).decode("utf-8")

        try:
            response = client.messages.create(
                model=self.model,
                max_tokens=8000,
                temperature=0,
                system=prompt,
                messages=[
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "document",
                                "source": {
                                    "type": "base64",
                                    "media_type": "application/pdf",
                                    "data": pdf_b64,
                                },
                            },
                            {
                                "type": "text",
                                "text": "Extract this listening test into the JSON shape described in the system prompt. Output only the JSON.",
                            },
                        ],
                    }
                ],
            )
        except Exception as exc:  # noqa: BLE001 — surface any SDK/network error
            raise ExtractionError(f"Claude request failed: {exc}") from exc

        text_blocks = [block.text for block in response.content if block.type == "text"]
        if not text_blocks:
            raise ExtractionError("Claude returned no text content in its response.")

        return self.parse_json_response("".join(text_blocks))
