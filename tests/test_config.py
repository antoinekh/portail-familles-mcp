import pytest

from portail_familles import config


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch):
    for name in (config.URL_ENV, config.EMAIL_ENV, config.PASSWORD_ENV, config.READ_ONLY_ENV):
        monkeypatch.delenv(name, raising=False)


def test_missing_url_names_the_variable():
    with pytest.raises(config.ConfigError, match=config.URL_ENV):
        config.base_url()


def test_config_file_fills_what_the_environment_lacks(monkeypatch):
    config.CONFIG_FILE.write_text(
        "# family account\n"
        "PORTAIL_FAMILLES_URL='https://town.portail-familles.net/'\n"
        "PORTAIL_FAMILLES_EMAIL=file@example.com\n"
        'PORTAIL_FAMILLES_PASSWORD="from file"\n',
        encoding="utf-8",
    )
    monkeypatch.setenv(config.EMAIL_ENV, "env@example.com")
    assert config.base_url() == "https://town.portail-familles.net"
    assert config.credentials() == ("env@example.com", "from file")


def test_missing_password_is_an_error(monkeypatch):
    monkeypatch.setenv(config.EMAIL_ENV, "env@example.com")
    with pytest.raises(config.ConfigError, match=config.PASSWORD_ENV):
        config.credentials()


def test_read_only_only_on_1(monkeypatch):
    monkeypatch.setenv(config.READ_ONLY_ENV, "yes")
    assert config.read_only() is False
    monkeypatch.setenv(config.READ_ONLY_ENV, "1")
    assert config.read_only() is True
