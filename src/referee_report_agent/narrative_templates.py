"""Ready-made incident descriptions per red-card reason (config/narrative_templates.yaml).

A template is the referee's own wording, written in advance. The bot fills in the teams and the like, shows the
result, and uses it only when the referee taps "Use this text".
"""

import string
from pathlib import Path

import yaml

from .laws import SendOffReason
from .settings import PROJECT_ROOT

TEMPLATES_FILE = PROJECT_ROOT / "config" / "narrative_templates.yaml"
PLACEHOLDERS = {"team", "opponent", "minute", "contact"}

Templates = dict[SendOffReason, str]


def placeholders(template: str) -> set[str]:
    return {name for _, name, _, _ in string.Formatter().parse(template) if name is not None}


def parse_templates(data: object) -> Templates:
    """Checks the whole file, so a mistake shows when the bot starts, not in the middle of a report."""
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise ValueError("narrative_templates.yaml must map a send-off reason to a text")
    templates: Templates = {}
    for key, text in data.items():
        try:
            reason = SendOffReason(key)
        except ValueError:
            known = ", ".join(SendOffReason)
            raise ValueError(f"narrative_templates.yaml: unknown reason {key!r}. Use one of: {known}") from None
        if not isinstance(text, str) or not text.strip():
            raise ValueError(f"narrative_templates.yaml: the template for {key} is empty")
        try:
            unknown = placeholders(text) - PLACEHOLDERS
        except ValueError as e:  # an unmatched { or }
            raise ValueError(f"narrative_templates.yaml: the template for {key} has a stray brace: {e}") from None
        if unknown:
            allowed = ", ".join(f"{{{p}}}" for p in sorted(PLACEHOLDERS))
            raise ValueError(f"narrative_templates.yaml: {key} uses {sorted(unknown)}; allowed are {allowed}")
        templates[reason] = text.strip()
    return templates


def load_templates(path: Path = TEMPLATES_FILE) -> Templates:
    if not path.exists():
        return {}
    with path.open(encoding="utf-8") as f:
        return parse_templates(yaml.safe_load(f))
