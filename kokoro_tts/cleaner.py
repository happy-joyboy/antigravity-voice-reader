"""Markdown-to-speech cleaner and natural block splitter."""

from __future__ import annotations

import re

_FENCED_CODE_RE = re.compile(r"```[\s\S]*?```", re.MULTILINE)
_INLINE_CODE_RE = re.compile(r"`([^`]+)`")
_IMAGE_RE = re.compile(r"!\[[^\]]*\]\([^)]+\)")
_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_URL_RE = re.compile(r"https?://\S+")
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_HR_RE = re.compile(r"^\s*([-*_]){3,}\s*$", re.MULTILINE)
_TABLE_SEP_RE = re.compile(r"^\s*\|?(?:\s*:?-+:?\s*\|)+\s*:?-+:?\s*\|?\s*$", re.MULTILINE)
_HEADING_PREFIX_RE = re.compile(r"^\s{0,3}#{1,6}\s+")
_BLOCKQUOTE_PREFIX_RE = re.compile(r"^\s{0,3}>\s?")
_LIST_PREFIX_RE = re.compile(r"^\s*(?:[-*+]|\d+\.)\s+")
_BOLD_ITALIC_RE = re.compile(r"(\*\*\*|\*\*|\*|___|__)")
_UNDER_EMPHASIS_RE = re.compile(r"(?<!\w)_([^_\n]+)_(?!\w)")
_MULTISPACE_RE = re.compile(r"[ \t]+")

# Abbreviations that should not trigger sentence splits
_ABBREV_RE = re.compile(
    r"\b(Dr|Mr|Mrs|Ms|Prof|St|Jr|Sr|vs|etc|e\.g|i\.e|Fig|No|Vol|approx|dept|est|min|max)\.",
    re.IGNORECASE,
)
_ABBREV_PLACEHOLDER = "<DOT>"
_DECIMAL_RE = re.compile(r"(\d)\.(\d)")
_SENTENCE_BREAK_RE = re.compile(r"(?<=[.!?。！？])\s+")


def clean_markdown(text: str, skip_code_blocks: bool = True) -> str:
    """Strip markdown noise while preserving paragraph boundaries and snake_case."""
    if not text:
        return ""

    if skip_code_blocks:
        text = _FENCED_CODE_RE.sub("\n\n", text)
    else:
        text = text.replace("```", "\n")

    text = _IMAGE_RE.sub(" ", text)
    text = _LINK_RE.sub(r"\1", text)
    text = _INLINE_CODE_RE.sub(r"\1", text)
    text = _URL_RE.sub(" ", text)
    text = _HTML_TAG_RE.sub(" ", text)
    text = _TABLE_SEP_RE.sub("", text)
    text = _HR_RE.sub("\n\n", text)

    lines: list[str] = []
    for raw in text.splitlines():
        line = _HEADING_PREFIX_RE.sub("", raw)
        line = _BLOCKQUOTE_PREFIX_RE.sub("", line)
        line = _LIST_PREFIX_RE.sub("", line)
        line = line.replace("|", ", ")
        line = _BOLD_ITALIC_RE.sub("", line)
        line = _UNDER_EMPHASIS_RE.sub(r"\1", line)
        line = _MULTISPACE_RE.sub(" ", line).strip()
        lines.append(line)

    # Collapse 3+ blank lines down to 2 (paragraph break)
    cleaned = "\n".join(lines)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
    return cleaned


def _split_sentences(paragraph: str) -> list[str]:
    protected = _DECIMAL_RE.sub(rf"\1{_ABBREV_PLACEHOLDER}\2", paragraph)
    protected = _ABBREV_RE.sub(lambda m: m.group(1) + _ABBREV_PLACEHOLDER, protected)
    parts = [p.replace(_ABBREV_PLACEHOLDER, ".").strip() for p in _SENTENCE_BREAK_RE.split(protected)]
    return [p for p in parts if p]


def _split_long_sentence(sentence: str, max_chars: int) -> list[str]:
    if len(sentence) <= max_chars:
        return [sentence]
    # Prefer clause boundaries (; : , —) then whitespace
    clauses = re.split(r"(?<=[;:,\u2014])\s+", sentence)
    out: list[str] = []
    buf = ""
    for clause in clauses:
        if len(clause) > max_chars:
            if buf:
                out.append(buf)
                buf = ""
            words = clause.split()
            for w in words:
                if not buf:
                    buf = w
                elif len(buf) + 1 + len(w) <= max_chars:
                    buf = f"{buf} {w}"
                else:
                    out.append(buf)
                    buf = w
        elif not buf:
            buf = clause
        elif len(buf) + 1 + len(clause) <= max_chars:
            buf = f"{buf} {clause}"
        else:
            out.append(buf)
            buf = clause
    if buf:
        out.append(buf)
    return out


def clean_and_split(
    text: str,
    skip_code_blocks: bool = True,
    max_block_chars: int = 320,
) -> list[str]:
    """Clean markdown and split into natural readable blocks without truncation."""
    cleaned = clean_markdown(text, skip_code_blocks=skip_code_blocks)
    if not cleaned:
        return []

    blocks: list[str] = []
    # Split on blank lines first, then single lines (headings/bullets)
    for para in re.split(r"\n{2,}", cleaned):
        for line in para.splitlines():
            line = line.strip()
            if not line:
                continue
            if len(line) <= max_block_chars:
                blocks.append(line)
                continue
            # Pack sentences inside a long line up to max_block_chars
            buf = ""
            for sent in _split_sentences(line):
                for piece in _split_long_sentence(sent, max_block_chars):
                    if not buf:
                        buf = piece
                    elif len(buf) + 1 + len(piece) <= max_block_chars:
                        buf = f"{buf} {piece}"
                    else:
                        blocks.append(buf)
                        buf = piece
            if buf:
                blocks.append(buf)

    return blocks


def parse_block_selection(spec: str, total: int) -> list[int]:
    """Parse 1-based block spec like '1,3-5' or '2-' into sorted 0-based indices."""
    if total <= 0:
        return []
    spec = spec.strip().lower()
    if not spec or spec == "all":
        return list(range(total))

    indices: set[int] = set()
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            left, right = part.split("-", 1)
            start = int(left) if left.strip() else 1
            end = int(right) if right.strip() else total
            for i in range(max(1, start), min(total, end) + 1):
                indices.add(i - 1)
        else:
            val = int(part)
            if 1 <= val <= total:
                indices.add(val - 1)
    return sorted(indices)
