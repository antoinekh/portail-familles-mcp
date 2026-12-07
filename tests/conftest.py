import pytest

from portail_familles import config
from portail_familles import menu as pdf_menu


@pytest.fixture(autouse=True)
def no_user_files(tmp_path, monkeypatch):
    # A developer's own config file and menu cache must not change what the tests see.
    monkeypatch.setattr(config, "CONFIG_FILE", tmp_path / "config.env")
    monkeypatch.setattr(pdf_menu, "CACHE_DIR", tmp_path / "cache")
