from pathlib import Path

import pandas as pd

from src.dataDiscoveryService import build_technical_profile, validate_discovery_payload
from src.data_sources import open_data_source


def test_build_technical_profile_includes_representative_extremes(tmp_path: Path):
    path = tmp_path / "orders.csv"
    pd.DataFrame(
        {
            "date": pd.date_range("2026-01-01", periods=10).astype(str),
            "status": ["ok", "ok", "pending", "ok", "cancelled", "ok", "ok", "pending", "ok", "ok"],
            "amount": [10, 20, 30, 40, 50, 60, 70, 80, 90, 1000],
            "notes": ["a", "b", None, "d", "e", "f", "g", "h", "i", "j"],
        }
    ).to_csv(path, index=False)

    source = open_data_source(str(path))
    try:
        profile = build_technical_profile(source, "orders")
    finally:
        source.close()

    table = profile["tables"][0]
    amount = next(column for column in table["columns"] if column["name"] == "amount")
    date = next(column for column in table["columns"] if column["name"] == "date")

    assert amount["dtype"] == "number"
    assert amount["max"] == 1000
    assert date["dtype"] == "date"
    assert any(row["amount"] == 1000 for row in table["representative_sample"])
    assert any(row["notes"] is None for row in table["representative_sample"])


def test_validate_discovery_payload_removes_invalid_column_references():
    technical_profile = {
        "tables": [
            {
                "columns": [
                    {"name": "amount", "qualified_name": "orders.amount", "dtype": "number"},
                    {"name": "status", "qualified_name": "orders.status", "dtype": "categorical"},
                    {"name": "date", "qualified_name": "orders.date", "dtype": "date"},
                ]
            }
        ]
    }
    payload = {
        "database_summary": {"title": "Pedidos", "confidence": 0.8},
        "metrics": [
            {"name": "Total", "source_columns": ["amount"]},
            {"name": "Status como metrica", "source_columns": ["status"]},
            {"name": "Inexistente", "source_columns": ["missing"]},
        ],
        "dimensions": [
            {"name": "Status", "source_columns": ["status"]},
            {"name": "Valor como dimensao", "source_columns": ["amount"]},
        ],
        "time_analysis": [
            {"title": "Tempo", "date_column": "date", "metric_column": "amount"},
            {"title": "Tempo invalido", "date_column": "status", "metric_column": "amount"},
        ],
        "suggested_questions": [
            {"question": "Qual e o total por status?", "priority": "high", "reason": "Mostra concentracao."}
        ],
        "recommended_dashboards": [
            {"name": "Dashboard", "description": "", "widgets": []},
            {"name": "Painel financeiro", "description": "Visao de valores por status.", "widgets": ["Total por status"]},
        ],
    }

    validated = validate_discovery_payload(payload, technical_profile)

    assert [metric["name"] for metric in validated["metrics"]] == ["Total"]
    assert [dimension["name"] for dimension in validated["dimensions"]] == ["Status"]
    assert [analysis["title"] for analysis in validated["time_analysis"]] == ["Tempo"]
    assert validated["suggested_questions"] == [
        {"question": "Qual e o total por status?", "reason": "Mostra concentracao.", "priority": "high"}
    ]
    assert [dashboard["name"] for dashboard in validated["recommended_dashboards"]] == ["Painel financeiro"]


def test_validate_dashboard_plan_keeps_only_existing_columns():
    technical_profile = {
        "tables": [
            {
                "columns": [
                    {"name": "position", "qualified_name": "players.position", "dtype": "categorical"},
                    {"name": "market_value", "qualified_name": "players.market_value", "dtype": "number"},
                ]
            }
        ]
    }
    payload = {
        "dashboard_plan": {
            "title": "Panorama do elenco",
            "executive_summary": "Visão esportiva e financeira.",
            "kpis": [
                {"title": "Valor médio", "table": "players", "source_column": "market_value", "aggregation": "average"},
                {"title": "Inválido", "table": "players", "source_column": "missing", "aggregation": "sum"},
            ],
            "charts": [
                {"title": "Valor por posição", "table": "players", "chart_type": "bar", "dimension": "position", "measure": "market_value", "aggregation": "average"},
                {"title": "Inválido", "table": "players", "chart_type": "bar", "dimension": "missing", "measure": "market_value", "aggregation": "average"},
            ],
        }
    }

    validated = validate_discovery_payload(payload, technical_profile)

    assert [item["title"] for item in validated["dashboard_plan"]["kpis"]] == ["Valor médio"]
    assert [item["title"] for item in validated["dashboard_plan"]["charts"]] == ["Valor por posição"]
