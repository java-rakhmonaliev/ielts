import json
import re


class ExtractionError(Exception):
    """Raised when a provider fails to return usable JSON."""


class BaseExtractor:
    """Common interface every AI extraction backend implements."""

    def extract(self, pdf_bytes: bytes, answer_key_bytes: bytes = None, answer_key_name: str = "") -> dict:
        """Send the PDF to the provider and return the parsed JSON dict.

        Raises ExtractionError on any failure — network, auth, or a response
        that isn't valid JSON once fences are stripped.
        """
        raise NotImplementedError

    @staticmethod
    def parse_json_response(raw_text: str) -> dict:
        if raw_text is None:
            raise ExtractionError("The model returned an empty response.")

        text = raw_text.strip()
        # Defensive: strip a ```json ... ``` fence if the model added one
        # despite being told not to.
        fence_match = re.match(r"^```(?:json)?\s*(.*?)\s*```$", text, re.DOTALL)
        if fence_match:
            text = fence_match.group(1).strip()

        try:
            return json.loads(text)
        except json.JSONDecodeError as exc:
            raise ExtractionError(
                f"Model response was not valid JSON: {exc}. "
                f"First 300 chars: {text[:300]!r}"
            ) from exc
