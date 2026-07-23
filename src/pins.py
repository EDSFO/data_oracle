from __future__ import annotations

import hashlib
from dataclasses import asdict
from typing import Any

import pandas as pd

from src.dashboard import format_metric_value, infer_chart_spec


def query_result_to_pin(
    question: str,
    result: pd.DataFrame,
    sql: str = "",
    turn_id: str = "",
) -> dict[str, Any] | None:
    if result.empty:
        return None
    title = question.strip().rstrip("?").strip()
    title = title[:1].upper() + title[1:] if title else "Indicador do chat"
    identifier_columns = {
        str(column)
        for column in result.columns
        if _looks_identifier(str(column))
    }
    numeric = [
        str(column)
        for column in result.columns
        if pd.api.types.is_numeric_dtype(result[column]) and str(column) not in identifier_columns
    ]
    numeric.sort(key=_result_measure_score, reverse=True)
    pin_id = turn_id or hashlib.sha256(f"{question}|{sql}".encode("utf-8")).hexdigest()[:16]
    base = {
        "id": pin_id,
        "title": title,
        "question": question,
        "sql": sql,
        "verified": True,
        "detail": "Resultado reproduzível por consulta SQL somente leitura.",
    }

    if len(result) == 1 and numeric:
        measure = numeric[0]
        raw_value = result.iloc[0][measure]
        categories = [
            str(column)
            for column in result.columns
            if str(column) not in numeric and str(column) not in identifier_columns
        ]
        formatted = format_metric_value(raw_value, "integer" if _is_integer_value(raw_value) else "")
        if categories and pd.notna(result.iloc[0][categories[0]]):
            formatted = f"{result.iloc[0][categories[0]]} · {formatted}"
        return {
            **base,
            "type": "metric",
            "value": formatted,
            "source_column": measure,
        }

    chart = infer_chart_spec(result, title)
    if chart is None:
        return None
    chart.title = title
    return {**base, "type": "chart", "chart": asdict(chart)}


def _looks_identifier(column: str) -> bool:
    lower = column.lower()
    return lower == "id" or lower.endswith(("_id", "_key", "_code", "_codigo"))


def _result_measure_score(column: str) -> int:
    lower = column.lower()
    signals = ("total", "count", "quantidade", "gols", "goals", "valor", "value", "amount", "revenue", "receita", "media", "avg", "score")
    return sum(10 for signal in signals if signal in lower)


def _is_integer_value(value: Any) -> bool:
    try:
        return float(value).is_integer()
    except (TypeError, ValueError):
        return False
