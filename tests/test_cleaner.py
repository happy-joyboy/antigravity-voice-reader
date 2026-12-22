from kokoro_tts.cleaner import clean_and_split, clean_markdown, parse_block_selection


def test_clean_markdown_strips_code_and_links():
    md = (
        "# Heading\n\n"
        "Dr. Smith checked `snake_case_var` at v1.0, e.g. [docs](https://example.com).\n\n"
        "```python\nprint('skip this')\n```\n\n"
        "- Item **one**\n"
        "- Item _two_\n"
    )
    out = clean_markdown(md, skip_code_blocks=True)
    assert "skip this" not in out
    assert "snake_case_var" in out
    assert "docs" in out
    assert "https://" not in out
    assert "**" not in out
    assert "Heading" in out


def test_clean_and_split_no_truncation_and_abbrev():
    long_text = "Dr. Smith checked v1.0, e.g. all paths.\n\n" + ("Long readable sentence. " * 140)
    blocks = clean_and_split(long_text)
    assert len(blocks) >= 10
    assert blocks[0] == "Dr. Smith checked v1.0, e.g. all paths."
    assert sum(len(b) for b in blocks) > 3000


def test_parse_block_selection():
    assert parse_block_selection("all", 5) == [0, 1, 2, 3, 4]
    assert parse_block_selection("1,3-4", 5) == [0, 2, 3]
    assert parse_block_selection("3-", 5) == [2, 3, 4]
    assert parse_block_selection("99", 5) == []
    assert parse_block_selection("1", 0) == []
