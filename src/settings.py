from __future__ import annotations

import json
from pathlib import Path
from typing import Any


SETTINGS_PATH = Path(".data_oracle") / "settings.json"
SECRETS_PATH = Path(".data_oracle") / "secrets.json"

DEFAULT_SETTINGS: dict[str, Any] = {
    "data_path": "",
    "provider": "OpenAI",
    "model_by_provider": {
        "OpenAI": "gpt-5.5",
        "Ollama": "llama3.1",
    },
    "ollama_url": "http://localhost:11434",
    "max_rows": 500,
    "advanced_open": False,
}


def load_settings() -> dict[str, Any]:
    settings = dict(DEFAULT_SETTINGS)
    settings["model_by_provider"] = dict(DEFAULT_SETTINGS["model_by_provider"])
    if not SETTINGS_PATH.exists():
        return settings
    try:
        saved = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return settings
    if not isinstance(saved, dict):
        return settings
    for key, value in saved.items():
        if key == "model_by_provider" and isinstance(value, dict):
            settings["model_by_provider"].update(value)
        elif key in settings:
            settings[key] = value
    return settings


def save_settings(settings: dict[str, Any]) -> None:
    SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
    safe_settings = {
        key: value
        for key, value in settings.items()
        if key != "openai_api_key" and not (key == "data_path" and "://" in str(value))
    }
    SETTINGS_PATH.write_text(
        json.dumps(safe_settings, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def load_openai_api_key() -> str:
    """Carrega a chave salva localmente, separada das preferências comuns."""
    if not SECRETS_PATH.exists():
        return ""
    try:
        saved = json.loads(SECRETS_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return ""
    if not isinstance(saved, dict):
        return ""
    value = saved.get("openai_api_key")
    return str(value).strip() if value else ""


def save_openai_api_key(api_key: str) -> None:
    """Salva a chave somente no diretório local ignorado pelo Git."""
    value = api_key.strip()
    if not value:
        raise ValueError("Informe uma chave da OpenAI antes de salvar.")
    SECRETS_PATH.parent.mkdir(parents=True, exist_ok=True)
    SECRETS_PATH.write_text(
        json.dumps({"openai_api_key": value}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def remove_openai_api_key() -> None:
    """Remove a chave persistida localmente, quando existir."""
    try:
        SECRETS_PATH.unlink()
    except FileNotFoundError:
        pass
