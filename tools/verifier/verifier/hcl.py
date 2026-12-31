"""Minimal HCL text helpers: enough to tell real ``variable`` blocks from commented or quoted look-alikes."""

from __future__ import annotations

import re

_TOKEN_RE = re.compile(r'"(?:\\.|[^"\\\n])*"|#[^\n]*|//[^\n]*|/\*.*?\*/', re.DOTALL)


def strip_comments(text: str) -> str:
    """Remove ``#``, ``//`` and ``/* */`` comments, leaving quoted strings untouched."""
    return _TOKEN_RE.sub(lambda m: m.group(0) if m.group(0).startswith('"') else " ", text)


def declares_variable(text: str, name: str) -> bool:
    """True when ``text`` has a ``variable "<name>" {`` block that starts a line outside comments."""
    pattern = rf'^[ \t]*variable\s+"{re.escape(name)}"\s*\{{'
    return re.search(pattern, strip_comments(text), re.MULTILINE) is not None
