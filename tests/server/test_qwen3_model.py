from unittest.mock import Mock

import numpy as np
import pytest

from server.models.base import Qwen3Error
from server.models.qwen3_model import Qwen3Model, _estimate_max_tokens, _split_sentences


def test_token_budget_for_digits():
    assert _estimate_max_tokens("12345678") > _estimate_max_tokens("abcdefgh")


def test_token_budget_for_cjk():
    assert _estimate_max_tokens("你" * 24) > _estimate_max_tokens("a" * 24)


def test_token_budget_caps_at_2048():
    assert _estimate_max_tokens("9" * 3000) == 2048


def test_sentence_and_paragraph_boundaries():
    first = "This sentence stands on its own."
    second = "Another sentence is long enough. OK!"
    third = "次の段落です。"
    fourth = "界" * 25 + "！"
    chunks = _split_sentences(f"{first} {second}\n\n{third}{fourth}")
    assert [(c.text, c.is_para_start) for c in chunks] == [
        (first, False), (second, False), (third, True), (fourth, False),
    ]


def test_long_sentence_wraps_without_losing_characters():
    text = "界" * 701
    chunks = _split_sentences(text)
    assert [len(c.text) for c in chunks] == [300, 300, 101]
    assert "".join(c.text for c in chunks) == text
    assert not any(c.is_para_start for c in chunks)


def capped_audio(token_cap):
    # 24 kHz / 12.5 codec frames per second = 1920 samples per frame.
    return [np.zeros(token_cap * 1920, dtype=np.float32)], 24000


def test_runaway_clone_returns_only_voice_only_retry(monkeypatch):
    model = Qwen3Model()
    text = "Read this."
    cap = _estimate_max_tokens(text)
    backend = Mock()
    backend.generate_voice_clone.side_effect = [
        capped_audio(cap), ([np.array([1.0, -1.0])], 24000),
    ]
    monkeypatch.setattr(model, "_get", lambda kind: backend)
    monkeypatch.setattr(model, "_reset_idle_timer", lambda: None)

    pcm = b"".join(model.synthesize_cloned(text, "reference.wav", "Clip transcript."))
    assert pcm == b"\xff\x7f\x01\x80"
    assert model.clone_downgraded
    assert [(c.kwargs["xvec_only"], c.kwargs["max_new_tokens"])
            for c in backend.generate_voice_clone.call_args_list] == [(False, cap), (True, cap)]


@pytest.mark.parametrize("with_fallback", [False, True], ids=["builtin", "clone"])
def test_all_attempts_at_cap_raise(with_fallback):
    text = "Read this."
    cap = _estimate_max_tokens(text)
    generate = Mock(return_value=capped_audio(cap))
    fallback = Mock(return_value=capped_audio(cap)) if with_fallback else None
    with pytest.raises(Qwen3Error, match="could not produce clean audio"):
        Qwen3Model()._generate_chunk(text, generate, fallback)
    if with_fallback:
        generate.assert_called_once_with(text, cap)
        fallback.assert_called_once_with(text, cap)
    else:
        assert generate.call_count == 3
