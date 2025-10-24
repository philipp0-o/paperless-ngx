"""App configuration for the Gemini Analyzer plugin."""

from django.apps import AppConfig


class GeminiAnalyzerConfig(AppConfig):
    """Load signal handlers when Django starts."""

    name = "gemini_analyzer"
    label = "gemini_analyzer"
    verbose_name = "Gemini Contract Analyzer"

    def ready(self) -> None:  # pragma: no cover - import side effect
        """Ensure signal handlers are registered when the app is ready."""
        try:
            import gemini_analyzer.signals  # noqa: F401
        except Exception:  # pragma: no cover - best effort import guard
            # Importing during app loading should never break startup. Any
            # configuration issues will be surfaced by the logger in the
            # signal handlers themselves once they run.
            pass

