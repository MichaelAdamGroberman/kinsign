import pytest

from kinsign.config import load_settings


def test_defaults_and_overrides():
    settings = load_settings({"GEMINI_API_KEY": "secret-value", "KINSIGN_MAX_STEPS": "5", "KINSIGN_MODEL": ""})
    assert settings.max_steps == 5
    assert settings.model == load_settings({}).model
    assert settings.gemini_api_key == "secret-value"
    assert settings.data_dir == "data"
    assert load_settings({"KINSIGN_DATA_DIR": "/var/kinsign"}).data_dir == "/var/kinsign"


def test_the_key_is_not_in_the_printed_form():
    assert "secret-value" not in repr(load_settings({"GEMINI_API_KEY": "secret-value"}))


@pytest.mark.parametrize("value", ["0", "-1", "many"])
def test_bad_limits_are_refused(value):
    with pytest.raises(ValueError):
        load_settings({"KINSIGN_RUNS_PER_DAY": value})
