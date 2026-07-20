from django.conf import settings

from .base import ExtractionError

__all__ = ["get_extractor", "ExtractionError"]


def get_extractor():
    """Returns the AI extractor backend selected by settings.AI_PROVIDER."""
    provider = (settings.AI_PROVIDER or "gemini").lower()

    if provider == "gemini":
        from .gemini_extractor import GeminiExtractor

        return GeminiExtractor()
    if provider == "claude":
        from .claude_extractor import ClaudeExtractor

        return ClaudeExtractor()

    raise ExtractionError(
        f"Unknown AI_PROVIDER '{provider}' — expected 'gemini' or 'claude'."
    )
