from voice_reader.cleaner import clean_and_split, clean_markdown, parse_block_selection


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
    assert "snake case var" in out
    assert "docs" in out
    assert "https://" not in out
    assert "**" not in out
    assert "Heading" in out

    raw_id = clean_markdown("keep `snake_case_var`", humanize_identifiers=False)
    assert "snake_case_var" in raw_id


def test_strips_emojis_glyphs_latex_and_paths():
    sample = (
        "🚀 Done! ✅\n"
        "├───│█★▶▾\n"
        "Price is $100 and math is $$x^2 + y^2$$ or \\(a + b\\).\n"
        "Check A → B and x >= 5.\n"
        "See file:///home/user/project/daemon.py#L12 and /opt/app/src/main.py and C:\\Users\\me\\run.py.\n"
        "こんにちは世界！\n"
    )
    blocks = clean_and_split(sample, replacements={"TTS": "text to speech"})
    joined = "\n".join(blocks)
    for junk in ("🚀", "✅", "├", "─", "│", "█", "★", "▶", "▾", "x^2", "a + b", "file://", "/opt/app/src/", "C:\\Users"):
        assert junk not in joined, f"Expected {junk!r} to be stripped: {joined}"
    assert "$100" in joined
    assert "A to B" in joined
    assert "at least 5" in joined
    assert "daemon.py" in joined and "main.py" in joined and "run.py" in joined
    assert "こんにちは世界！" in joined
    # Emoji/box-only line should not create an empty block
    assert all(b.strip() for b in blocks)


def test_custom_replacements():
    out = clean_markdown("Using TTS with API.", replacements={"TTS": "text to speech", "API": "A P I"})
    assert out == "Using text to speech with A P I."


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


def test_split_micro_chunks():
    from voice_reader.cleaner import split_micro_chunks

    long_block = (
        "Here is the quick summary of your changes. "
        "All tests passed cleanly, the plugin synced, and the new voice picker is ready to try. "
        "You can search across all fifty four voices and collapse the text box for more room."
    )
    chunks = split_micro_chunks(long_block, first_max=80, next_max=160)
    assert len(chunks) >= 2
    assert len(chunks[0]) <= 80
    assert " ".join(chunks) == long_block
    assert split_micro_chunks("Short line.") == ["Short line."]


def test_skip_parentheses():
    sample = (
        "Check settings ([config.py](file:///home/user/config.py)).\n"
        "Set sentence pause (pause between sentences, default 0.25s) to taste.\n"
        "Check (outer (inner) note) here.\n"
        "テスト（補足）です。\n"
        "Keep (unclosed safely.\n"
    )
    out = clean_markdown(sample, skip_parentheses=True)
    assert "config.py" not in out
    assert "pause between sentences" not in out
    assert "outer" not in out and "inner" not in out
    assert "Check settings." in out
    assert "Set sentence pause to taste." in out
    assert "Check here." in out
    assert "補足" not in out
    assert "テスト です。" in out or "テストです。" in out
    assert "Keep (unclosed safely." in out

    kept = clean_markdown("Check settings (config.py).", skip_parentheses=False)
    assert "(config.py)" in kept


def test_skip_tables():
    md = (
        "Summary before.\n\n"
        "| Variant | Disk | Load |\n"
        "| --- | ---: | ---: |\n"
        "| FP32 | 311 MB | 0.63s |\n"
        "| INT8 | 88 MB | 0.36s |\n\n"
        "Summary after.\n"
    )
    out = clean_markdown(md, skip_tables=True)
    assert "Summary before." in out
    assert "Summary after." in out
    assert "311 MB" not in out
    assert "0.36s" not in out

    tsv = (
        "Benchmark results:\n"
        "Variant\tDisk\tLoad time\tSynth time (8.4s audio)\tPeak amp\tProcess RSS (delta)\n"
        "FP32 (kokoro-v1.0.onnx)\t311 MB\t0.63s\t2.53s (0.30x RTF)\t0.767\t637 MB (+569 MB)\n"
        "INT8 (kokoro-v1.0.int8.onnx)\t88.1 MB\t0.36s (1.75× faster)\t2.39s (0.29x RTF)\t0.755\t419 MB (+350 MB)\n"
        "Done.\n"
    )
    tsv_out = clean_markdown(tsv, skip_tables=True)
    assert "Benchmark results:" in tsv_out
    assert "Done." in tsv_out
    assert "311 MB" not in tsv_out
    assert "88.1 MB" not in tsv_out

    kept = clean_markdown(md, skip_tables=False)
    assert "311 MB" in kept


def test_strip_patterns():
    sample = "See result [1] at 12:34 and note [23] now."
    out = clean_markdown(sample, strip_patterns=[r"\[\d+\]", r"\b\d{2}:\d{2}\b", r"[unclosed"])
    assert "[1]" not in out
    assert "[23]" not in out
    assert "12:34" not in out
    assert "See result at and note now." in out

