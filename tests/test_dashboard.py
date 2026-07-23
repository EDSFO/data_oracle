from pathlib import Path

import pandas as pd

from src.dashboard import build_auto_dashboard, format_number, infer_chart_spec
from src.data_sources import open_data_source


def test_build_auto_dashboard_calculates_metrics_and_charts(tmp_path: Path):
    path = tmp_path / "sales.csv"
    pd.DataFrame(
        {
            "date": pd.date_range("2026-01-01", periods=24, freq="D").astype(str),
            "region": ["Sul", "Norte"] * 12,
            "revenue": list(range(10, 250, 10)),
        }
    ).to_csv(path, index=False)

    source = open_data_source(str(path))
    try:
        dashboard = build_auto_dashboard(source)
    finally:
        source.close()

    assert any(metric.label == "Total de Revenue" for metric in dashboard.metrics)
    assert any(chart.kind == "line" for chart in dashboard.charts)
    assert any(chart.kind == "bar" for chart in dashboard.charts)
    assert dashboard.insights


def test_infer_chart_spec_uses_dates_and_numeric_values():
    result = pd.DataFrame({"month": ["2026-01-01", "2026-02-01"], "total": [10, 15]})

    chart = infer_chart_spec(result, "Como evoluiu?")

    assert chart is not None
    assert chart.kind == "line"
    assert chart.x == "month"
    assert chart.y == "total"


def test_dashboard_adapts_to_health_data_without_commerce_columns(tmp_path: Path):
    path = tmp_path / "clinical_observations.csv"
    pd.DataFrame(
        {
            "patient_id": range(1, 61),
            "observed_at": pd.date_range("2026-01-01", periods=60, freq="D").astype(str),
            "ward": ["UTI", "Clínica", "Emergência"] * 20,
            "temperature_c": [36.0 + (index % 8) / 10 for index in range(60)],
            "heart_rate": [65 + index % 30 for index in range(60)],
        }
    ).to_csv(path, index=False)

    source = open_data_source(str(path))
    try:
        dashboard = build_auto_dashboard(source)
    finally:
        source.close()

    labels = [metric.label for metric in dashboard.metrics]
    assert any("Temperature" in label or "Heart rate" in label for label in labels)
    assert not any("Patient id" in label for label in labels)
    assert dashboard.charts


def test_dashboard_prefers_semantic_metrics_discovered_by_llm(tmp_path: Path):
    path = tmp_path / "people.csv"
    pd.DataFrame({"department": ["A", "A", "B"], "salary": [1000, 1200, 1800]}).to_csv(path, index=False)
    discovery = {
        "discovery": {
            "database_summary": {"title": "Pessoas", "detected_domain": "recursos humanos"},
            "metrics": [
                {
                    "name": "Salário médio",
                    "aggregation": "average",
                    "source_columns": ["salary"],
                    "business_meaning": "Remuneração média da equipe.",
                }
            ],
        }
    }

    source = open_data_source(str(path))
    try:
        dashboard = build_auto_dashboard(source, discovery)
    finally:
        source.close()

    metric = next(item for item in dashboard.metrics if item.label == "Salário médio")
    assert metric.value == "1.333,33"
    assert metric.detail.startswith("Remuneração média da equipe.")
    assert "Cálculo verificado" in metric.detail


def test_format_number_uses_unambiguous_portuguese_units():
    assert format_number(1_550_922) == "1.550.922"
    assert format_number(16_000_000) == "16.000.000"
    assert format_number(2_300_000) == "2.300.000"


def test_dashboard_executes_llm_curated_plan_for_football_data(tmp_path: Path):
    path = tmp_path / "squads.csv"
    pd.DataFrame(
        {
            "position": ["DEF", "DEF", "MID", "MID"],
            "squad_value_eur": [100_000_000, 120_000_000, 80_000_000, 100_000_000],
            "matches_played": [20, 22, 25, 24],
        }
    ).to_csv(path, index=False)
    discovery = {
        "discovery": {
            "database_summary": {"detected_domain": "futebol"},
            "dashboard_plan": {
                "title": "Panorama esportivo do elenco",
                "executive_summary": "Indicadores de utilização e valor de mercado do elenco.",
                "kpis": [
                    {
                        "title": "Valor médio por jogador",
                        "table": "squads",
                        "source_column": "squad_value_eur",
                        "aggregation": "average",
                        "format": "currency_eur",
                        "business_meaning": "Evita somar valores repetidos do elenco.",
                    }
                ],
                "charts": [
                    {
                        "title": "Valor médio por posição",
                        "table": "squads",
                        "chart_type": "bar",
                        "dimension": "position",
                        "measure": "squad_value_eur",
                        "aggregation": "average",
                        "business_question": "Quais posições concentram maior valor médio?",
                    }
                ],
            },
            "metrics": [],
        }
    }

    source = open_data_source(str(path))
    try:
        dashboard = build_auto_dashboard(source, discovery)
    finally:
        source.close()

    assert dashboard.title == "Panorama esportivo do elenco"
    assert dashboard.description == "Indicadores de utilização e valor de mercado do elenco."
    metric = next(item for item in dashboard.metrics if item.label == "Valor médio por jogador")
    assert metric.value == "€ 100.000.000"
    assert [chart.title for chart in dashboard.charts] == ["Valor médio por posição"]


def test_dashboard_audits_incoherent_average_for_total_goal_indicator(tmp_path: Path):
    path = tmp_path / "players.csv"
    pd.DataFrame({"player": ["A", "B", "C"], "goals": [10, 5, 0]}).to_csv(path, index=False)
    discovery = {
        "discovery": {
            "dashboard_plan": {
                "title": "Desempenho",
                "executive_summary": "Resumo.",
                "kpis": [
                    {
                        "title": "Gols registrados por jogadores",
                        "table": "players",
                        "source_column": "goals",
                        "aggregation": "average",
                        "format": "integer",
                        "business_meaning": "Total de gols registrados.",
                    }
                ],
                "charts": [],
            },
            "metrics": [],
        }
    }

    source = open_data_source(str(path))
    try:
        dashboard = build_auto_dashboard(source, discovery)
    finally:
        source.close()

    metric = next(item for item in dashboard.metrics if item.label == "Gols registrados por jogadores")
    assert metric.value == "15"
    assert "soma" in metric.detail
