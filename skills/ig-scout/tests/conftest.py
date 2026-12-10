import json
from pathlib import Path

import pytest

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(autouse=True)
def no_local_proxy_settings(request, monkeypatch, tmp_path_factory):
    if request.node.get_closest_marker("live"):
        return
    monkeypatch.setenv("HOME", str(tmp_path_factory.mktemp("home")))
    monkeypatch.delenv("IG_SCOUT_PROXY", raising=False)
    monkeypatch.delenv("IG_SCOUT_DIRECT", raising=False)


@pytest.fixture
def fixture_text():
    return lambda name: (FIXTURES / name).read_text()


@pytest.fixture
def fixture_json():
    return lambda name: json.loads((FIXTURES / name).read_text())
