from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from typing import Any, Literal

import requests


ProviderName = Literal["OpenAI", "Ollama"]


@dataclass(frozen=True)
class LLMConfig:
    provider: ProviderName
    model: str
    openai_api_key: str | None = None
    ollama_url: str = "http://localhost:11434"


def complete_text(config: LLMConfig, system: str, user: str) -> str:
    if config.provider == "OpenAI":
        return _complete_openai(config, system, user)
    if config.provider == "Ollama":
        return _complete_ollama(config, system, user)
    raise ValueError(f"Provedor nao suportado: {config.provider}")


def _complete_openai(config: LLMConfig, system: str, user: str) -> str:
    from openai import OpenAI

    api_key = config.openai_api_key or os.getenv("OPENAI_API_KEY")
    if not api_key:
        raise RuntimeError("Configure OPENAI_API_KEY ou informe a chave na barra lateral.")

    client = OpenAI(api_key=api_key)
    response = client.responses.create(
        model=config.model,
        instructions=system,
        input=user,
    )
    return response.output_text.strip()


def _complete_ollama(config: LLMConfig, system: str, user: str) -> str:
    response = requests.post(
        f"{config.ollama_url.rstrip('/')}/api/chat",
        json={
            "model": config.model,
            "stream": False,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        },
        timeout=120,
    )
    response.raise_for_status()
    payload = response.json()
    return str(payload.get("message", {}).get("content", "")).strip()


def extract_json_object(text: str) -> dict[str, Any]:
    stripped = text.strip()
    stripped = re.sub(r"^```(?:json)?", "", stripped, flags=re.IGNORECASE).strip()
    stripped = re.sub(r"```$", "", stripped).strip()
    try:
        return json.loads(stripped)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", stripped, flags=re.DOTALL)
        if not match:
            raise
        return json.loads(match.group(0))
