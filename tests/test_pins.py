import pandas as pd

from src.pins import query_result_to_pin


def test_single_row_query_becomes_metric_and_ignores_identifier():
    result = pd.DataFrame({"team_id": [45], "team_name": ["England"], "total_goals": [20]})

    pin = query_result_to_pin("Qual seleção fez mais gols?", result, "SELECT ...", "turn-1")

    assert pin is not None
    assert pin["type"] == "metric"
    assert pin["value"] == "England · 20"
    assert pin["source_column"] == "total_goals"


def test_multi_row_query_becomes_chart_with_business_measure():
    result = pd.DataFrame(
        {"team_id": [45, 12], "team_name": ["England", "France"], "total_goals": [20, 20]}
    )

    pin = query_result_to_pin("Quais são as líderes?", result, turn_id="turn-2")

    assert pin is not None
    assert pin["type"] == "chart"
    assert pin["chart"]["x"] == "team_name"
    assert pin["chart"]["y"] == "total_goals"
