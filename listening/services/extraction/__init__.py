import logging

from django.conf import settings

from .base import ExtractionError

__all__ = ["get_extractor", "extract_with_fallback", "ExtractionError"]

logger = logging.getLogger(__name__)

_KEY_SETTING = {"gemini": "GEMINI_API_KEY", "claude": "ANTHROPIC_API_KEY"}


def get_extractor(provider=None):
    """The AI extractor backend, defaulting to settings.AI_PROVIDER."""
    provider = (provider or settings.AI_PROVIDER or "gemini").lower()

    if provider == "gemini":
        from .gemini_extractor import GeminiExtractor

        return GeminiExtractor()
    if provider == "claude":
        from .claude_extractor import ClaudeExtractor

        return ClaudeExtractor()

    raise ExtractionError(
        f"Unknown AI_PROVIDER '{provider}' — expected 'gemini' or 'claude'."
    )


def _configured(provider):
    return bool(getattr(settings, _KEY_SETTING.get(provider, ""), ""))


def extract_with_fallback(pdf_bytes, answer_key_bytes=None, answer_key_name="", exam_type="ielts"):
    """Extract with the configured provider, then fall back to the other one if
    it fails and its key is set. IELTS papers are copyrighted, and Claude's
    output filter refuses to reproduce a passage verbatim ("Output blocked by
    content filtering policy") — Gemini has no such block, so it takes over."""
    primary = (settings.AI_PROVIDER or "gemini").lower()
    order = [primary] + [p for p in ("gemini", "claude") if p != primary]
    errors = []
    for provider in order:
        if provider not in ("gemini", "claude") or not _configured(provider):
            continue
        try:
            extractor = get_extractor(provider)
            try:
                return extractor.extract(
                    pdf_bytes,
                    answer_key_bytes=answer_key_bytes,
                    answer_key_name=answer_key_name,
                    exam_type=exam_type,
                )
            except TypeError:
                return extractor.extract(
                    pdf_bytes,
                    answer_key_bytes=answer_key_bytes,
                    answer_key_name=answer_key_name,
                )
        except ExtractionError as exc:
            errors.append(f"{provider} — {exc}")
            logger.warning("Listening extraction via %s failed: %s", provider, exc)
    raise ExtractionError("  |  ".join(errors) or "No AI provider is configured for extraction.")
