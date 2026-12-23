"""Offline phrase tables. Columns are ordered by LANGUAGES; keep source tokens intact."""
from .common import COMMON
from .guide import GUIDE
from .options import OPTIONS
from .dialogs import DIALOGS
from .messages import MESSAGES
from .startup import STARTUP
from .safety import SAFETY
from .insights import INSIGHTS
from .lab import LAB
from .history import HISTORY
from .advice import ADVICE
from .workflow import WORKFLOW
from .results import RESULTS

LANGUAGES = {
    "de": "Deutsch", "en": "English", "fr": "Français", "es": "Español",
    "pt": "Português", "uk": "Українська", "hi": "हिन्दी", "ja": "日本語",
    "zh": "简体中文", "ar": "العربية",
}


def table(*groups):
    phrases = {}
    for group in groups:
        for line in group.strip().splitlines():
            if not line or line.startswith("#"):
                continue
            row = line.split("|")
            if len(row) != len(LANGUAGES) or not all(row) or row[0] in phrases:
                raise ValueError(f"Invalid translation row: {row[0]}")
            phrases[row[0]] = tuple(row)
    return phrases


PHRASES = table(COMMON, GUIDE, OPTIONS, DIALOGS, MESSAGES, STARTUP, SAFETY, INSIGHTS,
                LAB, HISTORY, ADVICE, WORKFLOW, RESULTS)
