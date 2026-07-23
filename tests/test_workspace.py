from pathlib import Path

from src import workspace


def test_workspace_saves_analysis_and_favorites(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(workspace, "WORKSPACE_DIR", tmp_path)
    payload = {"dashboard": {"title": "Vendas", "metrics": [], "charts": [], "insights": []}}

    path = workspace.save_analysis("dataset", payload)
    workspace.save_favorites("dataset", ["Receita", "Pedidos"])

    assert path.exists()
    assert workspace.latest_analysis("dataset") == payload
    assert workspace.latest_messages("dataset") == []
    assert workspace.load_favorites("dataset") == ["Pedidos", "Receita"]
    assert "Vendas" in workspace.build_html_report(payload)


def test_workspace_purges_one_query_or_complete_history(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(workspace, "WORKSPACE_DIR", tmp_path)
    payload = {
        "dashboard": {"title": "Vendas"},
        "messages": [
            {"role": "user", "content": "Qual foi a receita?"},
            {"role": "assistant", "content": "A receita foi 100."},
            {"role": "user", "content": "E no Sul?"},
            {"role": "assistant", "content": "No Sul foi 40."},
        ],
    }
    workspace.save_analysis("dataset", payload)

    removed = workspace.purge_saved_messages(
        "dataset", {"Qual foi a receita?", "A receita foi 100."}
    )
    remaining = workspace.latest_analysis("dataset")["messages"]

    assert removed == 2
    assert [message["content"] for message in remaining] == ["E no Sul?", "No Sul foi 40."]
    assert workspace.purge_saved_messages("dataset") == 2
    assert workspace.latest_analysis("dataset")["messages"] == []


def test_workspace_persists_and_removes_pinned_indicators(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(workspace, "WORKSPACE_DIR", tmp_path)
    first = {"id": "turn-1", "type": "metric", "title": "Receita", "value": "100"}
    updated = {**first, "value": "120"}

    workspace.save_pinned_indicator("dataset", first)
    workspace.save_pinned_indicator("dataset", updated)

    assert workspace.load_pinned_indicators("dataset") == [updated]
    workspace.remove_pinned_indicator("dataset", "turn-1")
    assert workspace.load_pinned_indicators("dataset") == []
