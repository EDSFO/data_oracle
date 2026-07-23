from __future__ import annotations

import html
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


WORKSPACE_DIR = Path(".data_oracle") / "workspace"


def save_analysis(dataset_id: str, payload: dict[str, Any]) -> Path:
    directory = WORKSPACE_DIR / dataset_id
    directory.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = directory / f"analysis-{timestamp}.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    return path


def latest_analysis(dataset_id: str) -> dict[str, Any] | None:
    directory = WORKSPACE_DIR / dataset_id
    if not directory.exists():
        return None
    paths = sorted(directory.glob("analysis-*.json"), reverse=True)
    if not paths:
        return None
    try:
        return json.loads(paths[0].read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def latest_messages(dataset_id: str) -> list[dict[str, Any]]:
    payload = latest_analysis(dataset_id)
    messages = payload.get("messages") if isinstance(payload, dict) else None
    return [item for item in messages if isinstance(item, dict)] if isinstance(messages, list) else []


def load_favorites(dataset_id: str) -> list[str]:
    path = WORKSPACE_DIR / dataset_id / "favorites.json"
    if not path.exists():
        return []
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    return [str(item) for item in value] if isinstance(value, list) else []


def save_favorites(dataset_id: str, favorites: list[str]) -> None:
    directory = WORKSPACE_DIR / dataset_id
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "favorites.json").write_text(
        json.dumps(sorted(set(favorites)), ensure_ascii=False, indent=2), encoding="utf-8"
    )


def load_pinned_indicators(dataset_id: str) -> list[dict[str, Any]]:
    path = WORKSPACE_DIR / dataset_id / "pinned_indicators.json"
    if not path.exists():
        return []
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def save_pinned_indicator(dataset_id: str, indicator: dict[str, Any]) -> None:
    directory = WORKSPACE_DIR / dataset_id
    directory.mkdir(parents=True, exist_ok=True)
    indicators = load_pinned_indicators(dataset_id)
    indicators = [item for item in indicators if item.get("id") != indicator.get("id")]
    indicators.append(indicator)
    (directory / "pinned_indicators.json").write_text(
        json.dumps(indicators, ensure_ascii=False, indent=2, default=str),
        encoding="utf-8",
    )


def remove_pinned_indicator(dataset_id: str, indicator_id: str) -> None:
    directory = WORKSPACE_DIR / dataset_id
    directory.mkdir(parents=True, exist_ok=True)
    indicators = [
        item for item in load_pinned_indicators(dataset_id)
        if str(item.get("id")) != indicator_id
    ]
    (directory / "pinned_indicators.json").write_text(
        json.dumps(indicators, ensure_ascii=False, indent=2, default=str),
        encoding="utf-8",
    )


def purge_saved_messages(dataset_id: str, contents: set[str] | None = None) -> int:
    """Remove chat messages from every saved snapshot for a dataset.

    When contents is None, the complete chat history is removed. Otherwise every
    message whose textual content matches one of the supplied values is removed.
    """
    directory = WORKSPACE_DIR / dataset_id
    if not directory.exists():
        return 0
    removed = 0
    for path in directory.glob("analysis-*.json"):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        messages = payload.get("messages")
        if not isinstance(messages, list):
            continue
        if contents is None:
            removed += len(messages)
            payload["messages"] = []
        else:
            kept = [
                message
                for message in messages
                if not (
                    isinstance(message, dict)
                    and str(message.get("content") or "") in contents
                )
            ]
            removed += len(messages) - len(kept)
            payload["messages"] = kept
        path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2, default=str),
            encoding="utf-8",
        )
    return removed


def build_html_report(payload: dict[str, Any]) -> str:
    dashboard = payload.get("dashboard", payload)
    title = html.escape(str(dashboard.get("title") or "Data Oracle — Relatório"))
    description = html.escape(str(dashboard.get("description") or ""))
    metrics = dashboard.get("metrics") if isinstance(dashboard.get("metrics"), list) else []
    insights = dashboard.get("insights") if isinstance(dashboard.get("insights"), list) else []
    charts = dashboard.get("charts") if isinstance(dashboard.get("charts"), list) else []

    metric_html = "".join(
        f'<article><small>{html.escape(str(item.get("label", "")))}</small><strong>{html.escape(str(item.get("value", "")))}</strong><span>{html.escape(str(item.get("detail", "")))}</span></article>'
        for item in metrics if isinstance(item, dict)
    )
    insight_html = "".join(f"<li>{html.escape(str(item))}</li>" for item in insights)
    chart_html = "".join(_chart_table(item) for item in charts if isinstance(item, dict))
    return f"""<!doctype html><html lang="pt-BR"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>{title}</title><style>
body{{font:15px/1.5 Inter,Arial,sans-serif;margin:0;background:#f4f7fb;color:#172b4d}}main{{max-width:1100px;margin:auto;padding:40px 24px}}h1{{font-size:36px;margin-bottom:4px}}.metrics{{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:12px;margin:28px 0}}article,.chart{{background:white;border:1px solid #dfe7ef;border-radius:14px;padding:18px}}article strong,article span{{display:block}}article strong{{font-size:26px;margin:6px 0}}small,span{{color:#64748b}}.chart{{margin:16px 0;overflow:auto}}table{{border-collapse:collapse;width:100%}}th,td{{text-align:left;border-bottom:1px solid #eef2f6;padding:8px}}</style></head><body><main><h1>{title}</h1><p>{description}</p><section class="metrics">{metric_html}</section><h2>Principais descobertas</h2><ul>{insight_html}</ul><h2>Dados dos gráficos</h2>{chart_html}</main></body></html>"""


def _chart_table(chart: dict[str, Any]) -> str:
    title = html.escape(str(chart.get("title") or "Gráfico"))
    data = chart.get("data") if isinstance(chart.get("data"), list) else []
    if not data or not isinstance(data[0], dict):
        return f'<section class="chart"><h3>{title}</h3><p>Sem dados.</p></section>'
    columns = list(data[0].keys())
    head = "".join(f"<th>{html.escape(str(column))}</th>" for column in columns)
    rows = "".join(
        "<tr>" + "".join(f"<td>{html.escape(str(row.get(column, '')))}</td>" for column in columns) + "</tr>"
        for row in data if isinstance(row, dict)
    )
    return f'<section class="chart"><h3>{title}</h3><table><thead><tr>{head}</tr></thead><tbody>{rows}</tbody></table></section>'
