import struct

import pytest
from fastapi.testclient import TestClient

from server import main


@pytest.mark.parametrize(("payload", "field"), [
    ({"text": ""}, "text"),
    ({"text": "Read this", "speed": 0.24}, "speed"),
    ({"text": "Read this", "speed": 4.01}, "speed"),
])
def test_invalid_request(client, payload, field):
    response = client.post("/v1/tts", json=payload)
    assert response.status_code == 422
    assert any(error["loc"] == ["body", field] for error in response.json()["detail"])


@pytest.mark.parametrize("framed", [False, True])
def test_missing_voice_returns_404_before_audio(client, model, framed):
    model._pipeline.load_voice.side_effect = FileNotFoundError
    response = client.post("/v1/tts", json={"text": "Hi", "voice": "missing", "framed": framed})
    assert response.status_code == 404
    assert "Voice 'missing' files are missing" in response.json()["detail"]
    model._pipeline.load_voice.assert_called_with("missing")


def assert_pcm_headers(response):
    assert response.status_code == 200
    assert response.headers["Content-Type"] == "audio/pcm"
    assert response.headers["X-Audio-Sample-Rate"] == "24000"
    assert response.headers["X-Audio-Sample-Width"] == "16"
    assert response.headers["X-Audio-Channels"] == "1"


@pytest.mark.parametrize("speed", [0.25, 4.0])
def test_short_pcm_has_exact_byte_length(client, model, speed):
    response = client.post("/v1/tts", json={"text": "Read this", "voice": "bf_emma", "speed": speed})
    assert_pcm_headers(response)
    assert response.content == struct.pack("<hh", 32767, -32767)
    assert response.headers["X-Audio-Length"] == str(len(response.content))
    assert "X-Audio-Framed" not in response.headers
    model._pipeline.assert_called_with("Read this", voice="bf_emma", speed=speed)


def test_sentences_stream_in_sapi_frames(model):
    first = "The first sentence contains a smile 🙂. "
    second = "Here is a second sentence."
    sent = []

    # TestClient joins body messages. Observe them before its transport buffers
    # them so generating the entire text before sending frame one fails here.
    async def observe(scope, receive, send):
        async def record(message):
            if message["type"] == "http.response.body" and message.get("body"):
                sent.append((message["body"], model._pipeline.call_count))
            await send(message)

        await main.app(scope, receive, record)

    with TestClient(observe) as client:
        model._pipeline.reset_mock()  # exclude lifespan warm-up
        model._pipeline.side_effect = [
            iter([(None, None, [1.0])]),
            iter([(None, None, [0.0, -1.0])]),
        ]
        response = client.post("/v1/tts", json={"text": first + second, "framed": True})

    assert_pcm_headers(response)
    assert response.headers["X-Audio-Framed"] == "1"
    assert "X-Audio-Length" not in response.headers
    # tts_engine.cpp reads two little-endian uint32s then exactly nbytes of PCM.
    # SAPI counts UTF-16 units, so the emoji adds one to Python's character count.
    frame1 = struct.pack("<IIh", 2, len(first) + 1, 32767)
    frame2 = struct.pack("<IIhh", 4, len(first + second) + 1, 0, -32767)
    assert sent == [(frame1, 1), (frame2, 2)]
    assert response.content == frame1 + frame2
