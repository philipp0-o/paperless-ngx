"""Gemini Analyzer plugin package."""

from documents.plugins.base import (
    AlwaysRunPluginMixin,
    NoCleanupPluginMixin,
    NoSetupPluginMixin,
)


default_app_config = "gemini_analyzer.apps.GeminiAnalyzerConfig"


class GeminiAnalyzerPlugin(NoCleanupPluginMixin, NoSetupPluginMixin, AlwaysRunPluginMixin):
    """Metadata wrapper so Paperless can discover the Gemini app."""

    NAME = "Gemini Analyzer"
    APP_NAME = "gemini_analyzer"
    DESCRIPTION = "Automatically extracts contract metadata using Gemini AI."

    def run(self) -> str | None:  # pragma: no cover - nothing to execute
        """This plugin relies on Django signals and does not run in the task pipeline."""
        return None

