import base64

from django.conf import settings

from .base import BaseExtractor, ExtractionError
from .prompt import build_extraction_prompt

# Render pages at this pixel long-edge. 1568 matches the resolution Claude
# internally works at, so quality is unchanged, while sending page images
# instead of the raw PDF document drops the redundant text layer the document
# block also bills — roughly halving the input tokens for a multi-page PDF.
_PAGE_LONG_EDGE = 1568


def _image_block(data_bytes, media_type):
    return {
        "type": "image",
        "source": {
            "type": "base64",
            "media_type": media_type,
            "data": base64.standard_b64encode(data_bytes).decode("utf-8"),
        },
    }


def _answer_key_blocks(key_bytes, filename=""):
    """The separate answer-key upload as content blocks.

    It may be a PDF (rasterised like the paper) or a plain image, so branch on
    the extension and fall back to trying it as a PDF.
    """
    if not key_bytes:
        return []
    ext = (filename or "").lower().rsplit(".", 1)[-1]
    media = {
        "png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg",
        "gif": "image/gif", "webp": "image/webp",
    }.get(ext)
    blocks = [_image_block(key_bytes, media)] if media else _pdf_content_blocks(key_bytes)
    return [
        {
            "type": "text",
            "text": (
                "The following page(s) are the OFFICIAL ANSWER KEY for this test. "
                "Take every answer in `answer_key` from here rather than inferring it. "
                "Where the key gives more than one acceptable answer, keep them all "
                "(see the answer_key format in the system prompt)."
            ),
        }
    ] + blocks


def _pdf_content_blocks(pdf_bytes):
    """Each PDF page as a base64 PNG image content block. Falls back to sending
    the raw PDF as a document block if rasterization isn't possible."""
    try:
        import fitz  # PyMuPDF

        doc = fitz.open(stream=pdf_bytes, filetype="pdf")
        blocks = []
        for page in doc:
            long_pts = max(page.rect.width, page.rect.height) or 1
            zoom = _PAGE_LONG_EDGE / long_pts
            pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
            data = base64.standard_b64encode(pix.tobytes("png")).decode("utf-8")
            blocks.append(
                {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": data}}
            )
        doc.close()
        if blocks:
            return blocks
    except Exception:  # noqa: BLE001 — any render failure falls back to the PDF
        pass
    pdf_b64 = base64.standard_b64encode(pdf_bytes).decode("utf-8")
    return [
        {"type": "document", "source": {"type": "base64", "media_type": "application/pdf", "data": pdf_b64}}
    ]


class ClaudeExtractor(BaseExtractor):
    def __init__(self, api_key=None, model=None):
        self.api_key = api_key or settings.ANTHROPIC_API_KEY
        self.model = model or settings.CLAUDE_MODEL
        if not self.api_key:
            raise ExtractionError(
                "ANTHROPIC_API_KEY is not set. Add it to .env, or set "
                "AI_PROVIDER=gemini to use Gemini instead."
            )

    def extract(self, pdf_bytes: bytes, answer_key_bytes: bytes = None, answer_key_name: str = "", exam_type: str = "ielts") -> dict:
        import anthropic

        # A bounded timeout (vs the SDK's 10-minute default) so a stalled call
        # fails fast with a clear message instead of hanging on "Extracting…".
        client = anthropic.Anthropic(api_key=self.api_key, timeout=120.0, max_retries=0)
        total_q = 35 if exam_type == "cefr" else settings.LISTENING_TOTAL_QUESTIONS
        prompt = build_extraction_prompt(total_q, exam_type=exam_type)
        content = (
            _pdf_content_blocks(pdf_bytes)
            + _answer_key_blocks(answer_key_bytes, answer_key_name)
        ) + [
            {
                "type": "text",
                "text": "Extract this listening test into the JSON shape described in the system prompt. Output only the JSON.",
            }
        ]

        try:
            # Stream: current models require streaming for large max_tokens to
            # avoid HTTP timeouts. No `temperature` — current models (Sonnet 5,
            # Opus 4.8, …) reject non-default sampling params with a 400. Thinking
            # disabled: this is a constrained extraction, so it just adds latency
            # and cost.
            with client.messages.stream(
                model=self.model,
                max_tokens=16000,
                thinking={"type": "disabled"},
                system=prompt,
                messages=[{"role": "user", "content": content}],
            ) as stream:
                response = stream.get_final_message()
        except Exception as exc:  # noqa: BLE001 — surface any SDK/network error
            raise ExtractionError(f"Claude request failed: {exc}") from exc

        text_blocks = [block.text for block in response.content if block.type == "text"]
        if not text_blocks:
            raise ExtractionError("Claude returned no text content in its response.")

        return self.parse_json_response("".join(text_blocks))
