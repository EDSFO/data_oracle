from __future__ import annotations

import re


FORBIDDEN_PATTERNS = [
    r"\bALTER\b",
    r"\bATTACH\b",
    r"\bCALL\b",
    r"\bCOPY\b",
    r"\bCREATE\b",
    r"\bDELETE\b",
    r"\bDETACH\b",
    r"\bDROP\b",
    r"\bEXEC\b",
    r"\bEXPORT\b",
    r"\bGRANT\b",
    r"\bIMPORT\b",
    r"\bINSERT\b",
    r"\bINSTALL\b",
    r"\bLOAD\b",
    r"\bMERGE\b",
    r"\bPRAGMA\b",
    r"\bREPLACE\b",
    r"\bREVOKE\b",
    r"\bSET\b",
    r"\bTRUNCATE\b",
    r"\bUPDATE\b",
    r"\bVACUUM\b",
]


def clean_sql(sql: str) -> str:
    cleaned = sql.strip()
    cleaned = re.sub(r"^```(?:sql)?", "", cleaned, flags=re.IGNORECASE).strip()
    cleaned = re.sub(r"```$", "", cleaned).strip()
    if cleaned.endswith(";"):
        cleaned = cleaned[:-1].strip()
    return cleaned


def validate_read_only_sql(sql: str) -> str:
    cleaned = clean_sql(sql)
    if not cleaned:
        raise ValueError("SQL vazio.")
    if ";" in cleaned:
        raise ValueError("A consulta deve conter apenas uma instrucao SQL.")
    if not re.match(r"^(SELECT|WITH)\b", cleaned, flags=re.IGNORECASE):
        raise ValueError("Somente consultas SELECT ou WITH sao permitidas.")
    for pattern in FORBIDDEN_PATTERNS:
        if re.search(pattern, cleaned, flags=re.IGNORECASE):
            raise ValueError("A consulta contem operacoes nao permitidas para leitura.")
    return cleaned


def limit_sql(sql: str, limit: int) -> str:
    validated = validate_read_only_sql(sql)
    safe_limit = max(1, min(int(limit), 10_000))
    return f"SELECT * FROM ({validated}) AS data_oracle_result LIMIT {safe_limit}"
