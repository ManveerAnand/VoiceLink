import json
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from server import main
from server.routers import qwen3


@pytest.fixture
def clone_model(monkeypatch):
    backend = Mock(tier="standard", clone_downgraded=False)
    backend.synthesize_cloned.return_value = [b"\x01\x02", b"\x03\x04"]
    monkeypatch.setattr(qwen3, "_qwen3_model", backend)

    def decode(upload, wav):
        wav.write_bytes(upload.read_bytes())
        return 10.0  # seconds of speech after trimming

    monkeypatch.setattr(qwen3, "_load_reference", decode)
    return backend


def clone(client, transcript, audio=b"reference"):
    return client.post("/v1/qwen3/clone", data={"name": "Test Voice", "transcript": transcript},
                       files={"audio": ("sample.wav", audio, "audio/wav")})


@pytest.mark.parametrize("chars", [29, 201])
def test_transcript_outside_speech_rate(client, clone_model, tmp_path, chars):
    response = clone(client, "x" * chars)
    assert response.status_code == 400
    assert response.json() == {"detail": (
        f"The transcript has {chars} characters but the clip has 10 s of speech "
        "(about 10-18 characters per second is normal). It must be exactly what is said in the clip. "
        "Fix it, or leave it empty to clone from the voice alone."
    )}
    clone_model.synthesize_cloned.assert_not_called()
    assert not (tmp_path / "voices" / "Test Voice").exists()


def test_upload_over_40_mib_is_rejected(client, clone_model, tmp_path):
    response = clone(client, "", audio=b"x" * (40 * 1024**2 + 1))
    assert response.status_code == 413
    assert "limit 40 MB" in response.json()["detail"]
    clone_model.synthesize_cloned.assert_not_called()
    assert not (tmp_path / "voices").exists()


@pytest.mark.parametrize(("chars", "downgraded", "voice_only"), [
    (30, False, False),   # inclusive lower limit
    (200, False, False),  # inclusive upper limit
    (30, True, True),     # transcript accepted but generation needed fallback (#33)
    (0, False, True),     # explicitly requested voice-only clone
])
def test_clone_preview_and_profile(client, clone_model, tmp_path, chars, downgraded, voice_only):
    transcript = "x" * chars
    clone_model.clone_downgraded = downgraded
    response = clone(client, transcript)
    assert response.status_code == 200
    assert response.content == b"\x01\x02\x03\x04"
    for key, value in {
        "Content-Type": "audio/pcm", "X-Audio-Sample-Rate": "24000",
        "X-Audio-Sample-Width": "16", "X-Audio-Channels": "1", "X-Audio-Length": "4",
        "X-Voice-Id": "qwen3_custom_Test Voice", "X-Voice-Name": "Test%20Voice",
        "X-Voice-Only": "1" if voice_only else "0",
    }.items():
        assert response.headers[key] == value
    args = clone_model.synthesize_cloned.call_args.kwargs
    assert args["xvec_only"] is (chars == 0)
    assert args["ref_text"] == transcript
    profile = tmp_path / "voices" / "Test Voice"
    meta = json.loads((profile / "meta.json").read_text())
    assert meta["saved"] is False
    assert meta["xvec_only"] is voice_only
    assert (profile / "preview.pcm").read_bytes() == response.content


def test_startup_purges_only_unsaved_profiles(model, tmp_path):
    voices = tmp_path / "voices"
    profiles = {"discard": {"saved": False}, "keep": {"saved": True}, "legacy": {}}
    for name, meta in profiles.items():
        profile = voices / name
        profile.mkdir(parents=True)
        (profile / "meta.json").write_text(json.dumps(meta))
    with TestClient(main.app):
        assert {p.name for p in voices.iterdir()} == {"keep", "legacy"}


def test_save_missing_profile(client):
    response = client.post("/v1/qwen3/clone/missing/save")
    assert response.status_code == 404
    assert response.json() == {"detail": "That voice no longer exists. Create it again."}
