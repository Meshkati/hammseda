import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app

from .support import write_prompts


@pytest.fixture
def make_client(tmp_path):
    """Build a TestClient for an app whose data lives in tmp_path / "var".

    Keyword arguments override Settings. Every setting a test depends on is
    pinned here, so HAMSEDA_* variables in the environment can't change results.
    """
    def make(**overrides) -> TestClient:
        settings = {
            "data_dir": tmp_path / "var",
            "prompts_dir": write_prompts(tmp_path / "prompts"),
            "uploads_per_hour": 0,
            "uploads_per_ip_per_hour": 0,
            "votes_per_hour": 0,
            "votes_to_decide": 2,
            "goal_hours": (1.0, 5.0),
            "min_duration_s": 1,
            "max_duration_s": 420,
            "max_upload_mb": 20,
            "min_free_disk_mb": 0,
            "tg_bot_token": "",
        }
        settings.update(overrides)
        return TestClient(create_app(Settings(**settings)))
    return make


@pytest.fixture
def client(make_client):
    with make_client() as c:
        yield c
