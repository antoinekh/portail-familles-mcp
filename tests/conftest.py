import pytest

from portail_familles import config


@pytest.fixture(autouse=True)
def no_user_config(tmp_path, monkeypatch):
    # A developer's own config file must not change what the tests see.
    monkeypatch.setattr(config, "CONFIG_FILE", tmp_path / "config.env")
