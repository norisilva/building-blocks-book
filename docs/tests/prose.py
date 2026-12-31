"""Helpers that isolate human prose from Markdown documents."""
import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DOCS_ROOT = REPO_ROOT / "docs"
ROOT_PAIRS = (("README.md", "README.pt-BR.md"), ("CONTRIBUTING.md", "CONTRIBUTING.pt-BR.md"))

_FENCE = re.compile(r"^```.*?^```", re.MULTILINE | re.DOTALL)
_INLINE_CODE = re.compile(r"`[^`\n]*`")
_LINK_TARGET = re.compile(r"\]\([^)\n]*\)")
_LINK_LABEL = re.compile(r"\[[^\]\n]*\.(?:md|json|tf)\]")


def portuguese_documents():
    documents = sorted((DOCS_ROOT / "pt-br").rglob("*.md"))
    documents.extend(REPO_ROOT / portuguese for _, portuguese in ROOT_PAIRS)
    return documents


def english_documents():
    documents = sorted((DOCS_ROOT / "en").rglob("*.md"))
    documents.extend(REPO_ROOT / english for english, _ in ROOT_PAIRS)
    return documents


def read(path):
    return path.read_text(encoding="utf-8")


def prose_of(text):
    """Return the text without fenced code, inline code, link targets and file-name labels."""
    for pattern in (_FENCE, _INLINE_CODE, _LINK_TARGET, _LINK_LABEL):
        text = pattern.sub(" ", text)
    return text


def headings_of(text):
    return [line for line in _FENCE.sub("", text).splitlines() if line.startswith("#")]


def fence_count(text):
    return len(_FENCE.findall(text))
