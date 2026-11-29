import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

from fake_server import KEY, FakeAPIServer  # noqa: E402
from make_sample_pdf import build  # noqa: E402


@pytest.fixture(scope="session")
def sample_pdf(tmp_path_factory) -> Path:
    return build(tmp_path_factory.mktemp("pdf") / "sample.pdf")


@pytest.fixture()
def fake_api(monkeypatch):
    with FakeAPIServer() as server:
        for env in ("OPENROUTER_API_KEY", "RUNWARE_API_KEY", "MUAPI_API_KEY"):
            monkeypatch.setenv(env, KEY)
        yield server


@pytest.fixture()
def api_overrides(fake_api):
    """--set values that point every remote provider at the fake server."""
    u = fake_api.url
    return [
        f'openrouter.base_url="{u}/openrouter/api/v1"',
        f'runware.base_url="{u}/runware/v1"',
        f'muapi.base_url="{u}/muapi/api/v1"',
        "muapi.poll_interval=0.05",
    ]
