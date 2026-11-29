import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

from fake_server import BASE_PATHS, KEY, FakeAPIServer  # noqa: E402
from make_sample_pdf import build  # noqa: E402

from tomeloot.config import api_key_envs  # noqa: E402


@pytest.fixture(scope="session")
def sample_pdf(tmp_path_factory) -> Path:
    return build(tmp_path_factory.mktemp("pdf") / "sample.pdf")


@pytest.fixture()
def fake_api(monkeypatch):
    with FakeAPIServer() as server:
        for env in api_key_envs().values():
            monkeypatch.setenv(env, KEY)
        yield server


@pytest.fixture()
def api_overrides(fake_api):
    """--set values that point every remote provider at the fake server."""
    sets = [f'{name}.base_url="{fake_api.url}{path}"' for name, path in BASE_PATHS.items()]
    return [*sets, "muapi.poll_interval=0.05"]
