from __future__ import annotations

import pandas as pd

from src.llm import LLMConfig, complete_text, extract_json_object
from src.sql_safety import validate_read_only_sql


SQL_SYSTEM_PROMPT = """Voce e um analista de dados senior.
Sua tarefa e converter perguntas de negocio em uma unica consulta SQL somente de leitura.
Regras obrigatorias:
- Responda apenas JSON valido, sem markdown.
- JSON: {"sql": "...", "rationale": "..."}
- Use somente tabelas e colunas presentes no contexto.
- Nunca use INSERT, UPDATE, DELETE, DROP, CREATE, ALTER, PRAGMA, ATTACH, COPY, INSTALL, LOAD ou comandos administrativos.
- Prefira nomes de colunas explicitos, agregacoes claras e aliases legiveis.
- Se a pergunta nao puder ser respondida com os dados disponiveis, gere uma consulta exploratoria util e explique a limitacao no rationale.
"""


ANSWER_SYSTEM_PROMPT = """Voce e um consultor de inteligencia de negocios.
Explique o resultado de uma consulta de dados para uma pessoa de negocio.
Seja direto, em portugues do Brasil, cite numeros relevantes e aponte limitacoes quando houver.
Nao invente informacoes que nao aparecam nos dados enviados.
"""


def generate_sql(
    config: LLMConfig,
    question: str,
    schema_context: str,
    conversation_context: str = "",
) -> tuple[str, str]:
    user_prompt = f"""Contexto da base:

{schema_context}

Pergunta do usuario:
{question}

Contexto da conversa anterior:
{conversation_context or "Esta é a primeira pergunta."}
"""
    raw = complete_text(config, SQL_SYSTEM_PROMPT, user_prompt)
    payload = extract_json_object(raw)
    sql = validate_read_only_sql(str(payload.get("sql", "")))
    rationale = str(payload.get("rationale", "")).strip()
    return sql, rationale


def explain_result(config: LLMConfig, question: str, sql: str, result: pd.DataFrame) -> str:
    if result.empty:
        table_preview = "A consulta nao retornou linhas."
    else:
        table_preview = result.head(50).to_markdown(index=False)

    user_prompt = f"""Pergunta:
{question}

SQL executado:
{sql}

Resultado, limitado para explicacao:
{table_preview}
"""
    return complete_text(config, ANSWER_SYSTEM_PROMPT, user_prompt)
