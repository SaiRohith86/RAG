from backend.app.services.chunking import chunk_pages, detect_heading, split_text
from backend.app.services.parsing import Page, sniff_matches_extension


def test_short_text_is_one_chunk():
    assert split_text("Hello world.", 100, 10) == ["Hello world."]


def test_chunks_respect_size_and_overlap():
    text = " ".join(f"Sentence number {i} talks about revenue growth." for i in range(200))
    chunks = split_text(text, 300, 50)
    assert len(chunks) > 5
    assert all(len(c) <= 300 for c in chunks)
    # consecutive chunks share some text (overlap)
    assert any(chunks[i][-20:].split()[-1] in chunks[i + 1] for i in range(len(chunks) - 1))


def test_no_text_lost():
    words = [f"w{i}" for i in range(1000)]
    chunks = split_text(" ".join(words), 200, 0)
    joined = " ".join(chunks).split()
    assert set(words) <= set(joined)


def test_invalid_overlap():
    import pytest

    with pytest.raises(ValueError):
        split_text("abc", 100, 100)


def test_chunk_pages_keeps_page_numbers():
    pages = [Page(1, "Intro\n\n" + "alpha " * 300), Page(2, "beta " * 300)]
    chunks = chunk_pages(pages, 500, 50)
    assert {c.page_number for c in chunks} == {1, 2}
    assert [c.index for c in chunks] == list(range(len(chunks)))
    assert chunks[0].section_title == "Intro"


def test_heading_detection():
    assert detect_heading("# Revenue\nsome text") == "Revenue"
    assert detect_heading("this is just a normal sentence.") is None


def test_sniffing():
    assert sniff_matches_extension(b"%PDF-1.7 ...", ".pdf")
    assert not sniff_matches_extension(b"MZ\x90\x00", ".pdf")
    assert sniff_matches_extension(b"PK\x03\x04rest", ".docx")
    assert not sniff_matches_extension(b"abc\x00def", ".txt")
