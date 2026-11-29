import os
from unittest.mock import Mock

os.environ["HF_HUB_OFFLINE"] = "1"

import pytest
from fastapi.testclient import TestClient

from server import main
from server.models.kokoro_model import KokoroModel
from server.routers import tts


@pytest.fixture(autouse=True)
def isolated_data_dir(monkeypatch, tmp_path):
    monkeypatch.setenv("VOICELINK_DATA_DIR", str(tmp_path))


@pytest.fixture
def model(monkeypatch):
    # Keep Kokoro's real voice metadata, segmentation and PCM conversion.
    kokoro = KokoroModel()
    kokoro._pipeline = Mock(side_effect=lambda *args, **kwargs: iter([(None, None, [1.0, -1.0])]))
    kokoro._loaded = True
    monkeypatch.setattr(main, "load_model", lambda *args, **kwargs: kokoro)
    monkeypatch.setattr(main, "setup_logging", lambda: None)
    monkeypatch.setattr(tts, "_model", None)
    monkeypatch.setattr(tts, "_start_time", 0)
    return kokoro


@pytest.fixture
def client(model):
    with TestClient(main.app) as client:
        yield client
