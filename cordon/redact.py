# Engineered by uncoalesced
"""Scrub secrets and personal paths out of command text before it is written into a run dir.

Run dirs get shared (bug reports, example bundles, the golden fixtures in tests/golden), and
they hold every command line the agent ran. ``redact`` is applied at write time to tool inputs,
process command lines, hook commands and the session origin, and again to reducer output so
runs recorded before redaction existed come out clean too. It is idempotent.

Replacements: home folders -> ``~``, secrets -> ``<redacted>``, email addresses -> ``<email>``.
"""

from __future__ import annotations

import re
from pathlib import Path

SECRET = "<redacted>"
EMAIL = "<email>"

_NOT_A_USER = r"(?!(?:Public|Default|All Users)(?:[\\/\s\"']|$))"
_HOME_PATTERNS = [
    # C:\Users\<name>, C:/Users/<name>, /c/Users/<name>, /mnt/c/Users/<name>. A name with spaces
    # is only taken when a path separator follows it, so `C:\Users\bob and more` keeps `and more`.
    re.compile(
        r"(?:\b[A-Za-z]:|(?<![\w.-])(?:/mnt)?/[A-Za-z])[\\/]+Users[\\/]+"
        + _NOT_A_USER
        + r"(?:[^\\/\s\"']+(?: [^\\/\s\"']+)*(?=[\\/])|[^\\/\s\"']+)",
        re.IGNORECASE,
    ),
    re.compile(r"(?<![\w.-])/(?:home|Users)/" + _NOT_A_USER + r"[^/\s\"':]+"),
]

_SECRET_KEY = r"(?:token|secret|password|passwd|api[_-]?key|access[_-]?key|private[_-]?key|client[_-]?secret)"
_SECRET_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    # https://user:pass@host -> https://<redacted>@host
    (re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://)[^/\s:@]+:[^/\s@]+@"), r"\1" + SECRET + "@"),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{20,}"), SECRET),  # OpenAI / Anthropic keys
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}"), SECRET),  # GitHub tokens
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}"), SECRET),
    (re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"), SECRET),  # AWS access key ids
    (re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"), SECRET),  # Slack
    (re.compile(r"\bAIza[0-9A-Za-z_-]{35}"), SECRET),  # Google API keys
    (re.compile(r"(?i)\b(Bearer\s+)[A-Za-z0-9._~+/=-]{8,}"), r"\1" + SECRET),
    (re.compile(r"(?i)(Authorization:\s*\w+\s+)[^\s\"']+"), r"\1" + SECRET),
    # --token abc / --password abc (the `=` form is caught by the KEY=VALUE rule below)
    (re.compile(r"(?i)(--?" + _SECRET_KEY + r"\s+)(?![-$])[^\s\"']+"), r"\1" + SECRET),
    # GITHUB_TOKEN=..., password=..., "api_key": "...". A $VAR reference is not a secret.
    (
        re.compile(r"(?i)(\b[\w.-]*?" + _SECRET_KEY + r"[\"']?\s*[:=]\s*[\"']?)(?![$<])[^\s\"'&;,]+"),
        r"\1" + SECRET,
    ),
]
_EMAIL = re.compile(r"(?<![\w.+-])(?!git@)[\w.+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}\b")


def _home_literals() -> list[str]:
    """This machine's home folder, spelled the ways command lines spell it (longest first)."""
    try:
        home = str(Path.home())
    except (KeyError, RuntimeError):
        return []
    if len(home) < 4:  # "/" or "C:\" as home would turn every path into ~
        return []
    forms = {home, home.replace("\\", "/")}
    return sorted(forms, key=len, reverse=True)


_HOME_LITERALS = _home_literals()


def redact(text: str) -> str:
    """``text`` with home folders, secrets and email addresses replaced. Idempotent."""
    if not text:
        return text
    for literal in _HOME_LITERALS:
        text = re.sub(re.escape(literal) + r"(?![\w.-])", "~", text, flags=re.IGNORECASE)
    for pattern in _HOME_PATTERNS:
        text = pattern.sub("~", text)
    for pattern, replacement in _SECRET_PATTERNS:
        text = pattern.sub(replacement, text)
    return _EMAIL.sub(EMAIL, text)
