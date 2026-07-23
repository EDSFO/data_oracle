from pathlib import Path

from src import settings


def test_settings_persist_values(tmp_path: Path, monkeypatch):
    settings_path = tmp_path / "settings.json"
    monkeypatch.setattr(settings, "SETTINGS_PATH", settings_path)

    settings.save_settings(
        {
            "data_path": "C:/dados/base.csv",
            "provider": "OpenAI",
            "model_by_provider": {"OpenAI": "gpt-5.5", "Ollama": "llama3.1"},
            "openai_api_key": "sk-test",
            "ollama_url": "http://localhost:11434",
            "max_rows": 750,
        }
    )

    loaded = settings.load_settings()

    assert loaded["data_path"] == "C:/dados/base.csv"
    assert "openai_api_key" not in loaded
    assert "sk-test" not in settings_path.read_text(encoding="utf-8")
    assert loaded["max_rows"] == 750


def test_settings_do_not_persist_remote_credentials(tmp_path: Path, monkeypatch):
    settings_path = tmp_path / "settings.json"
    monkeypatch.setattr(settings, "SETTINGS_PATH", settings_path)

    settings.save_settings({"data_path": "postgresql://user:secret@host/database"})

    assert "secret" not in settings_path.read_text(encoding="utf-8")


def test_openai_key_can_be_saved_loaded_and_removed(tmp_path: Path, monkeypatch):
    secrets_path = tmp_path / "secrets.json"
    monkeypatch.setattr(settings, "SECRETS_PATH", secrets_path)

    settings.save_openai_api_key("  sk-local-test  ")

    assert settings.load_openai_api_key() == "sk-local-test"
    assert "sk-local-test" in secrets_path.read_text(encoding="utf-8")

    settings.remove_openai_api_key()

    assert settings.load_openai_api_key() == ""
    assert not secrets_path.exists()


def test_empty_openai_key_is_not_saved(tmp_path: Path, monkeypatch):
    secrets_path = tmp_path / "secrets.json"
    monkeypatch.setattr(settings, "SECRETS_PATH", secrets_path)

    try:
        settings.save_openai_api_key("  ")
    except ValueError as exc:
        assert "Informe uma chave" in str(exc)
    else:
        raise AssertionError("Uma chave vazia deveria ser rejeitada")

    assert not secrets_path.exists()
