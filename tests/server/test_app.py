import socket
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from server import main


def test_lifespan_health_and_warmup(model, monkeypatch):
    cuda = SimpleNamespace(is_available=lambda: False)
    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace(cuda=cuda))
    with TestClient(main.app) as client:
        response = client.get("/v1/health")
        assert response.status_code == 200
        health = response.json()
        assert 0 <= health.pop("uptime_seconds") < 60
        assert health == {
            "status": "ok", "model": "Kokoro", "model_loaded": True,
            "gpu_available": False, "gpu_name": None,
        }
        model._pipeline.assert_called_once_with(
            "Warming up the voice engine.", voice=main.settings.model.kokoro_default_voice, speed=1.0,
        )
    assert not model.is_loaded


def test_voices(client):
    response = client.get("/v1/voices")
    assert response.status_code == 200
    voices = response.json()
    assert len({v["id"] for v in voices}) == len(voices)
    heart = next(v for v in voices if v["id"] == "af_heart")
    assert heart["name"] == "Heart"
    assert heart["model"] == "kokoro"
    assert heart["language"] == "en-US"
    assert heart["gender"] == "female"
    assert heart["sample_rate"] == 24000
    assert heart["description"] and "default" in heart["tags"]


def test_claim_port_rejects_second_server(monkeypatch, capsys):
    with socket.socket() as owner:
        owner.bind(("127.0.0.1", 0))
        owner.listen()
        host, port = owner.getsockname()
        monkeypatch.setattr(main.settings.server, "host", host)
        monkeypatch.setattr(main.settings.server, "port", port)
        with pytest.raises(SystemExit) as exc:
            main.claim_port()
    assert exc.value.code == 1
    assert f"already running on {host}:{port}" in capsys.readouterr().err


@pytest.mark.xfail(strict=True, raises=UnboundLocalError,
                   reason="lifespan tears down an unassigned model after load_model raises")
def test_failed_model_load_can_shut_down(model, monkeypatch):
    monkeypatch.setattr(main, "load_model", Mock(side_effect=RuntimeError("load failed")))
    with TestClient(main.app) as client:
        assert client.post("/v1/tts", json={"text": "Hi"}).status_code == 503


@pytest.mark.parametrize(("host", "headers", "status", "detail"), [
    ("127.0.0.1", {}, 403, "Missing X-VoiceLink header"),
    ("127.0.0.1", {"X-VoiceLink": "0"}, 403, "Missing X-VoiceLink header"),
    ("192.0.2.1", {"X-VoiceLink": "1"}, 403, "Local requests only"),
    ("127.0.0.1", {"X-VoiceLink": "1"}, 200, None),
])
def test_shutdown(host, headers, status, detail, monkeypatch):
    loop = Mock()
    exit_process = Mock()
    monkeypatch.setattr(main, "asyncio", SimpleNamespace(get_running_loop=lambda: loop))
    monkeypatch.setattr(main, "os", SimpleNamespace(_exit=exit_process))
    client = TestClient(main.app, client=(host, 50000))
    response = client.post("/v1/shutdown", headers=headers)
    assert response.status_code == status
    if status == 200:
        assert response.json() == {"status": "shutting down"}
        loop.call_later.assert_called_once_with(0.3, exit_process, 0)
    else:
        assert response.json() == {"detail": detail}
        loop.call_later.assert_not_called()
