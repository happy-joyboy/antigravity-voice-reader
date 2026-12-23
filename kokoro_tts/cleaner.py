"""Markdown-to-speech cleaner: strips emojis, glyphs, LaTeX, long paths, and splits blocks."""

from __future__ import annotations

import re

_FENCED_CODE_RE = re.compile(r"```[\s\S]*?```", re.MULTILINE)
_LATEX_BLOCK_RE = re.compile(r"\$\$[\s\S]*?\$\$|\\\[[\s\S]*?\\\]", re.MULTILINE)
_LATEX_PAREN_RE = re.compile(r"\\\([\s\S]*?\\\)")
# Inline $...$ math without catching currency like "$100" or "$5.50"
_LATEX_INLINE_RE = re.compile(r"(?<!\\)\$(?!\s|\d+(?:[.,]\d+)?(?:\s|$|[.,!?;:]))([^$\n]+?)(?<!\s)\$")

_INLINE_CODE_RE = re.compile(r"`([^`]+)`")
_IMAGE_RE = re.compile(r"!\[[^\]]*\]\([^)]+\)")
_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_FILE_URI_RE = re.compile(r"file:///[^\s)\]]+/([^/#\s)\]]+)(?:#[^\s)\]]*)?")
_URL_RE = re.compile(r"https?://\S+")
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_HR_RE = re.compile(r"^\s*([-*_]){3,}\s*$", re.MULTILINE)
_TABLE_SEP_RE = re.compile(r"^\s*\|?(?:\s*:?-+:?\s*\|)+\s*:?-+:?\s*\|?\s*$", re.MULTILINE)
_HEADING_PREFIX_RE = re.compile(r"^\s{0,3}#{1,6}\s+")
_BLOCKQUOTE_PREFIX_RE = re.compile(r"^\s{0,3}>\s?")
_LIST_PREFIX_RE = re.compile(r"^\s*(?:[-*+•▪◦▸‣]|\d+\.)\s+")
_BOLD_ITALIC_RE = re.compile(r"(\*\*\*|\*\*|\*|___|__)")
_UNDER_EMPHASIS_RE = re.compile(r"(?<!\w)_([^_\n]+)_(?!\w)")
_MULTISPACE_RE = re.compile(r"[ \t]+")
_PAREN_RE = re.compile(r"\([^()\n]*\)|（[^（）\n]*）")
_SPACE_BEFORE_PUNCT_RE = re.compile(r"\s+([,.;:!?])")
_PIPE_ROW_RE = re.compile(r"^\s*\|.+\|\s*$")

# Shorten multi-segment Unix & Windows file paths to their basename
_UNIX_PATH_RE = re.compile(r"(?<!\w)(?:/[A-Za-z0-9._-]+){2,}/([A-Za-z0-9._-]+)")
_WIN_PATH_RE = re.compile(r"\b[A-Za-z]:\\(?:[^\\\s\"')]+\\)+([^\\\s\"')]+)")

# Spoken normalizations applied before glyph stripping
_SYMBOL_REPLACEMENTS: tuple[tuple[str, str], ...] = (
    ("↔", " and "),
    ("<->", " and "),
    ("→", " to "),
    ("⇒", " to "),
    ("->", " to "),
    ("≥", " at least "),
    (">=", " at least "),
    ("≤", " at most "),
    ("<=", " at most "),
    ("≠", " not equal to "),
    ("!=", " not equal to "),
    ("…", "..."),
)

# Emojis, pictographs, dingbats, box drawing, block elements, geometric shapes, ZWJ, variation selectors
_GLYPH_EMOJI_RE = re.compile(
    "["
    "\u200B-\u200D"      # zero-width chars / ZWJ
    "\uFE0E\uFE0F"       # text/emoji variation selectors
    "\u2190-\u21FF"      # remaining arrows
    "\u2300-\u23FF"      # misc technical (watch, hourglass, etc.)
    "\u2500-\u257F"      # box drawing
    "\u2580-\u259F"      # block elements
    "\u25A0-\u25FF"      # geometric shapes (▶, ▾, ■, ●)
    "\u2600-\u26FF"      # misc symbols (⚠, ☀, ★)
    "\u2700-\u27BF"      # dingbats (✓, ✗, ✂)
    "\u2B00-\u2BFF"      # misc symbols & arrows
    "\U0001F000-\U0001FAFF"  # emojis, emoticons, pictographs, flags
    "]+"
)

_SNAKE_RE = re.compile(r"(?<=[A-Za-z0-9])_(?=[A-Za-z0-9])")
_HAS_SPEAKABLE_RE = re.compile(r"[\w\u3040-\u30ff\u4e00-\u9fff]", re.UNICODE)

# Abbreviations that should not trigger sentence splits
_ABBREV_RE = re.compile(
    r"\b(Dr|Mr|Mrs|Ms|Prof|St|Jr|Sr|vs|etc|e\.g|i\.e|Fig|No|Vol|approx|dept|est|min|max)\.",
    re.IGNORECASE,
)
_ABBREV_PLACEHOLDER = "<DOT>"
_DECIMAL_RE = re.compile(r"(\d)\.(\d)")
_SENTENCE_BREAK_RE = re.compile(r"(?<=[.!?。！？؟])\s+")


def _strip_parentheses(text: str) -> str:
    """Strip balanced (...) and fullwidth （...） on the same line, including nested ones."""
    for _ in range(6):
        updated = _PAREN_RE.sub(" ", text)
        if updated == text:
            break
        text = updated
    return text


def _strip_tables(text: str) -> str:
    """Strip Markdown pipe tables and contiguous tab-separated (TSV) tables."""
    lines = text.splitlines()
    kept: list[str] = []
    i = 0
    n = len(lines)
    while i < n:
        line = lines[i]
        # Markdown pipe table: header row + separator row + following pipe rows
        if i + 1 < n and "|" in line and _TABLE_SEP_RE.match(lines[i + 1]):
            i += 2
            while i < n and lines[i].strip() and "|" in lines[i]:
                i += 1
            continue
        # Standalone pipe-bordered table row
        if _PIPE_ROW_RE.match(line):
            i += 1
            continue
        # Tab-separated table: contiguous run of >= 2 rows with internal tabs
        if "\t" in line.strip():
            j = i
            tab_counts: list[int] = []
            while j < n and lines[j].strip() and "\t" in lines[j].strip():
                tab_counts.append(lines[j].strip().count("\t"))
                j += 1
            if len(tab_counts) >= 2 and (all(c >= 2 for c in tab_counts) or len(set(tab_counts)) == 1):
                i = j
                continue
        kept.append(line)
        i += 1
    return "\n".join(kept)


def clean_markdown(
    text: str,
    skip_code_blocks: bool = True,
    skip_parentheses: bool = True,
    skip_tables: bool = True,
    humanize_identifiers: bool = True,
    replacements: dict[str, str] | None = None,
    strip_patterns: list[str] | None = None,
) -> str:
    """Strip markdown, emojis, decorative glyphs, LaTeX, and long path prefixes."""
    if not text:
        return ""

    if skip_code_blocks:
        text = _FENCED_CODE_RE.sub("\n\n", text)
    else:
        text = text.replace("```", "\n")

    if skip_tables:
        text = _strip_tables(text)

    # LaTeX math (preserves normal currency like $100)
    text = _LATEX_BLOCK_RE.sub(" ", text)
    text = _LATEX_PAREN_RE.sub(" ", text)
    text = _LATEX_INLINE_RE.sub(" ", text)

    # Links, images, inline code, URLs, HTML
    text = _IMAGE_RE.sub(" ", text)
    text = _LINK_RE.sub(r"\1", text)
    text = _INLINE_CODE_RE.sub(r"\1", text)
    text = _FILE_URI_RE.sub(r"\1", text)
    text = _URL_RE.sub(" ", text)
    text = _HTML_TAG_RE.sub(" ", text)
    if skip_parentheses:
        text = _strip_parentheses(text)
    text = _TABLE_SEP_RE.sub("", text)
    text = _HR_RE.sub("\n\n", text)

    # Shorten long Unix & Windows paths to filename only
    text = _UNIX_PATH_RE.sub(r"\1", text)
    text = _WIN_PATH_RE.sub(r"\1", text)

    # Normalize arrows & comparisons before stripping glyphs
    for src, dst in _SYMBOL_REPLACEMENTS:
        text = text.replace(src, dst)

    # Strip emojis & decorative glyphs (preserves Latin, accented, CJK/Japanese)
    text = _GLYPH_EMOJI_RE.sub(" ", text)

    if strip_patterns:
        for pat in strip_patterns:
            if not pat:
                continue
            try:
                text = re.sub(pat, " ", text)
            except re.error:
                continue

    if replacements:
        for src, dst in replacements.items():
            if src:
                text = text.replace(src, dst)

    lines: list[str] = []
    for raw in text.splitlines():
        line = _HEADING_PREFIX_RE.sub("", raw)
        line = _BLOCKQUOTE_PREFIX_RE.sub("", line)
        line = _LIST_PREFIX_RE.sub("", line)
        line = line.replace("|", ", ")
        line = _BOLD_ITALIC_RE.sub("", line)
        line = _UNDER_EMPHASIS_RE.sub(r"\1", line)
        if humanize_identifiers:
            line = _SNAKE_RE.sub(" ", line)
        line = _MULTISPACE_RE.sub(" ", line).strip()
        line = _SPACE_BEFORE_PUNCT_RE.sub(r"\1", line).strip()
        if line and not _HAS_SPEAKABLE_RE.search(line):
            continue
        lines.append(line)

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
    clauses = re.split(r"(?<=[;:,\u2014])\s+", sentence)
    out: list[str] = []
    buf = ""
    for clause in clauses:
        if len(clause) > max_chars:
            if buf:
                out.append(buf)
                buf = ""
            for w in clause.split():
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
    skip_parentheses: bool = True,
    skip_tables: bool = True,
    max_block_chars: int = 320,
    humanize_identifiers: bool = True,
    replacements: dict[str, str] | None = None,
    strip_patterns: list[str] | None = None,
) -> list[str]:
    """Clean markdown and split into natural readable blocks without truncation."""
    cleaned = clean_markdown(
        text,
        skip_code_blocks=skip_code_blocks,
        skip_parentheses=skip_parentheses,
        skip_tables=skip_tables,
        humanize_identifiers=humanize_identifiers,
        replacements=replacements,
        strip_patterns=strip_patterns,
    )
    if not cleaned:
        return []

    blocks: list[str] = []
    for para in re.split(r"\n{2,}", cleaned):
        for line in para.splitlines():
            line = line.strip()
            if not line:
                continue
            if len(line) <= max_block_chars:
                blocks.append(line)
                continue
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


def split_micro_chunks(block: str, first_max: int = 80, next_max: int = 160) -> list[str]:
    """Sub-split a logical UI block into fast-start clauses for low time-to-first-audio."""
    text = block.strip()
    if not text:
        return []
    if len(text) <= first_max:
        return [text]

    chunks: list[str] = []
    buf = ""
    for sent in _split_sentences(text):
        limit = first_max if not chunks else next_max
        pieces = _split_long_sentence(sent, limit)
        for piece in pieces:
            limit = first_max if not chunks else next_max
            if not buf:
                buf = piece
            elif len(buf) + 1 + len(piece) <= limit:
                buf = f"{buf} {piece}"
            else:
                chunks.append(buf)
                buf = piece
    if buf:
        chunks.append(buf)
    return chunks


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
