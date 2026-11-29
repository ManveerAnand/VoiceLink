import pytest

from server.models.kokoro_model import KokoroModel, _segment_ends, _split_first_sentence


def test_first_sentence_skips_abbreviation():
    assert _split_first_sentence("Dr. Reed reads the news. Next story.") == (
        "Dr. Reed reads the news.\nNext story."
    )
    assert _split_first_sentence("First paragraph\nSecond one. Last.") == (
        "First paragraph\nSecond one. Last."
    )


def test_single_chunk_length_boundary():
    model = KokoroModel()
    assert model.single_chunk("x" * 400)
    assert not model.single_chunk("x" * 401)
    assert not model.single_chunk("This is a full sentence. Another follows.")


@pytest.mark.parametrize(("text", "ends"), [
    ("", []),
    ("Short. Yes. Bye!", [16]),
    ("a" * 250 + " " + "b" * 100, [251, 351]),
    ("文" * 610, [300, 600, 610]),
])
def test_segment_ends_cover_text(text, ends):
    assert _segment_ends(text) == ends
