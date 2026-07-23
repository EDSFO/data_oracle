from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any

import pandas as pd
import unicodedata

from src.data_sources import DataSource, quote_identifier
from src.eda import parse_dates


MAX_CHART_ROWS = 10_000
MEASURE_HINTS = (
    "revenue", "receita", "amount", "valor", "value", "price", "preco",
    "total", "sales", "venda", "cost", "custo", "quantity", "quantidade", "qty",
)
IDENTIFIER_HINTS = ("id", "key", "code", "codigo", "cpf", "cnpj", "cep", "zip")
NON_MEASURE_HINTS = ("lat", "lng", "lon", "longitude", "latitude", "photo", "foto", "length", "lenght", "width", "height")


@dataclass
class DashboardMetric:
    label: str
    value: str
    detail: str


@dataclass
class DashboardChart:
    title: str
    kind: str
    data: list[dict[str, Any]]
    x: str
    y: str
    insight: str
    source: str


@dataclass
class DashboardSnapshot:
    title: str
    description: str
    generated_at: str
    metrics: list[DashboardMetric]
    charts: list[DashboardChart]
    insights: list[str]
    quality_alerts: list[dict[str, str]]
    sampled_rows: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def build_auto_dashboard(
    source: DataSource,
    discovery_result: dict[str, Any] | None = None,
) -> DashboardSnapshot:
    tables = source.list_tables()
    frames: list[tuple[str, pd.DataFrame, int | None]] = []
    total_rows = 0
    unknown_rows = False
    for table in tables:
        info = source.get_table_info(table, sample_rows=5)
        if info.row_count is None:
            unknown_rows = True
        else:
            total_rows += info.row_count
        frame = source.execute(
            f"SELECT * FROM {quote_identifier(table)} LIMIT {MAX_CHART_ROWS}"
        )
        frames.append((table, frame, info.row_count))

    summary = _discovery_summary(discovery_result)
    plan = _dashboard_plan(discovery_result)
    title = str(plan.get("title") or summary.get("title") or _humanize_source(source.label))
    if len(title) > 80:
        domain = str(summary.get("detected_domain") or "").strip()
        title = f"Visão geral de {domain}" if domain else "Visão geral da base"
    description = str(
        plan.get("executive_summary")
        or summary.get("description")
        or f"Visão automática de {len(tables)} tabela(s), com indicadores e padrões calculados localmente."
    )

    metrics = [
        DashboardMetric(
            "Linhas carregadas",
            "—" if unknown_rows else format_number(total_rows, decimals=0),
            "Soma das linhas físicas de todas as tabelas; não representa entidades únicas.",
        ),
        DashboardMetric("Tabelas", str(len(tables)), "Estruturas encontradas"),
    ]
    metrics.extend(_business_metrics(source, frames, discovery_result, limit=4))
    charts = _build_charts(frames, discovery_result, limit=4)
    quality_alerts = _quality_alerts(frames)
    insights = _chart_insights(charts)
    if not insights:
        insights.append("A base está pronta para perguntas em linguagem natural.")

    return DashboardSnapshot(
        title=title,
        description=description,
        generated_at=datetime.now(timezone.utc).isoformat(),
        metrics=metrics[:6],
        charts=charts,
        insights=insights[:5],
        quality_alerts=quality_alerts[:8],
        sampled_rows=sum(len(frame) for _, frame, _ in frames),
    )


def infer_chart_spec(result: pd.DataFrame, question: str = "") -> DashboardChart | None:
    if result.empty or len(result.columns) < 2:
        return None
    frame = result.head(200).copy()
    date_columns = [column for column in frame.columns if _as_dates(frame[column]) is not None]
    numeric_columns = [
        column
        for column in frame.columns
        if pd.api.types.is_numeric_dtype(frame[column]) and not _looks_identifier(str(column))
    ]
    numeric_columns.sort(key=lambda column: _measure_score(str(column)), reverse=True)
    categorical_columns = [
        column
        for column in frame.columns
        if column not in numeric_columns and not _looks_identifier(str(column))
    ]

    if date_columns and numeric_columns:
        x, y, kind = str(date_columns[0]), str(numeric_columns[0]), "line"
        parsed = _as_dates(frame[x])
        if parsed is not None:
            frame[x] = parsed.dt.strftime("%Y-%m-%d")
    elif categorical_columns and numeric_columns:
        x, y, kind = str(categorical_columns[0]), str(numeric_columns[0]), "bar"
        frame = frame.sort_values(y, ascending=False).head(20)
    elif len(numeric_columns) >= 2:
        x, y, kind = str(numeric_columns[0]), str(numeric_columns[1]), "scatter"
    else:
        return None

    return DashboardChart(
        title=question.strip().rstrip("?") or "Visualização do resultado",
        kind=kind,
        data=_records(frame[[x, y]]),
        x=x,
        y=y,
        insight=_simple_chart_insight(frame, x, y, kind),
        source="Resposta da conversa",
    )


def _business_metrics(
    source: DataSource,
    frames: list[tuple[str, pd.DataFrame, int | None]],
    discovery_result: dict[str, Any] | None,
    limit: int,
) -> list[DashboardMetric]:
    metrics, used = _semantic_metrics(source, frames, discovery_result, limit)
    if len(metrics) >= limit:
        return metrics[:limit]

    candidates: list[tuple[int, str, str]] = []
    for table, frame, _ in frames:
        for column in frame.columns:
            if not _is_numeric_measure(frame, str(column)):
                continue
            score = max(1, _measure_score(str(column)))
            candidates.append((score, table, str(column)))
    candidates.sort(key=lambda item: (item[0], item[1], item[2]), reverse=True)

    for _, table, column in candidates:
        if (table, column) in used:
            continue
        used.add((table, column))
        try:
            result = source.execute(
                "SELECT SUM({column}) AS total, AVG({column}) AS average "
                "FROM {table}".format(
                    column=quote_identifier(column), table=quote_identifier(table)
                )
            )
            total = result.iloc[0]["total"]
            if pd.isna(total):
                continue
            aggregate = "Total" if _default_aggregation(column) == "SUM" else "Média"
            value = result.iloc[0]["average"] if aggregate == "Média" else total
            metrics.append(
                DashboardMetric(
                    f"{aggregate} de {_humanize(column)}",
                    format_number(value),
                    f"Calculado em {_humanize(table)}",
                )
            )
        except Exception:
            continue
        if len(metrics) >= limit:
            break
    return metrics


def _semantic_metrics(
    source: DataSource,
    frames: list[tuple[str, pd.DataFrame, int | None]],
    discovery_result: dict[str, Any] | None,
    limit: int,
) -> tuple[list[DashboardMetric], set[tuple[str, str]]]:
    metrics: list[DashboardMetric] = []
    used: set[tuple[str, str]] = set()
    discovery = discovery_result.get("discovery") if isinstance(discovery_result, dict) else None
    plan = discovery.get("dashboard_plan") if isinstance(discovery, dict) else None
    planned = plan.get("kpis", []) if isinstance(plan, dict) else []
    legacy = discovery.get("metrics", []) if isinstance(discovery, dict) else []
    definitions = list(planned) + list(legacy)
    for definition in definitions:
        if not isinstance(definition, dict):
            continue
        references = definition.get("source_columns")
        if not references and definition.get("source_column"):
            table = str(definition.get("table") or "").strip()
            column = str(definition.get("source_column") or "").strip()
            references = [f"{table}.{column}" if table else column]
        if not isinstance(references, list):
            references = [references] if references else []
        resolved = None
        for reference in references:
            if reference:
                resolved = _resolve_column(str(reference), frames)
                if resolved:
                    break
        if not resolved or resolved in used:
            continue
        table, column = resolved
        frame = next(frame for name, frame, _ in frames if name == table)
        if column not in frame or not pd.api.types.is_numeric_dtype(frame[column]):
            continue
        metric_title = str(definition.get("title") or definition.get("name") or "")
        audited_aggregation = _audit_aggregation(
            str(definition.get("aggregation") or ""),
            metric_title,
            column,
            str(definition.get("format") or ""),
        )
        sql_function, label_prefix = _semantic_aggregation(audited_aggregation, column)
        expression = f"{sql_function}({quote_identifier(column)})"
        if sql_function == "COUNT_DISTINCT":
            expression = f"COUNT(DISTINCT {quote_identifier(column)})"
        try:
            value = source.execute(
                f"SELECT {expression} AS metric_value FROM {quote_identifier(table)}"
            ).iloc[0]["metric_value"]
        except Exception:
            continue
        if pd.isna(value):
            continue
        name = str(definition.get("title") or definition.get("name") or f"{label_prefix} de {_humanize(column)}")
        meaning = str(definition.get("business_meaning") or "").strip()
        method = _aggregation_label(sql_function)
        metrics.append(
            DashboardMetric(
                name,
                format_metric_value(value, str(definition.get("format") or "")),
                f"{meaning + ' ' if meaning else ''}Cálculo verificado: {method} de {table}.{column}.",
            )
        )
        used.add((table, column))
        if len(metrics) >= limit:
            break
    return metrics, used


def _resolve_column(
    reference: str,
    frames: list[tuple[str, pd.DataFrame, int | None]],
) -> tuple[str, str] | None:
    normalized = reference.strip().strip('"`')
    if "." in normalized:
        table_ref, column_ref = normalized.rsplit(".", 1)
        for table, frame, _ in frames:
            if table.lower() == table_ref.lower():
                match = next((str(column) for column in frame.columns if str(column).lower() == column_ref.lower()), None)
                if match:
                    return table, match
    matches = [
        (table, str(column))
        for table, frame, _ in frames
        for column in frame.columns
        if str(column).lower() == normalized.lower()
    ]
    return matches[0] if len(matches) == 1 else None


def _semantic_aggregation(raw: str, column: str) -> tuple[str, str]:
    value = raw.lower()
    if value == "sum" or "soma" in value:
        return "SUM", "Total"
    if any(token in value for token in ("average", "avg", "mean", "média", "media")):
        return "AVG", "Média"
    if "distinct" in value or "distinto" in value or "único" in value or "unico" in value:
        return "COUNT_DISTINCT", "Quantidade"
    if "count" in value or "contagem" in value or "quantidade de registros" in value:
        return "COUNT", "Quantidade"
    if "min" in value:
        return "MIN", "Mínimo"
    if "max" in value:
        return "MAX", "Máximo"
    if "latest" in value or "atual" in value:
        return "MAX", "Atual"
    function = _default_aggregation(column)
    return function, "Total" if function == "SUM" else "Média"


def _audit_aggregation(raw: str, title: str, column: str, format_hint: str = "") -> str:
    requested = raw.lower().strip()
    normalized_title = _normalize_text(title)
    normalized_column = _normalize_text(column)
    average_signals = ("media", "taxa", "percentual", "indice", "idade", "temperatura", "nota")
    total_signals = ("total", "soma", "acumul", "registrad", "marcad", "faturamento", "receita")
    non_additive_columns = ("avg", "average", "mean", "rate", "ratio", "percent", "score", "ranking", "age", "idade", "temperature", "capacity")
    if any(signal in normalized_title for signal in average_signals) or any(
        signal in normalized_column for signal in non_additive_columns
    ):
        return "average"
    if (
        requested == "average"
        and any(signal in normalized_title for signal in total_signals)
        and format_hint.lower() in {"integer", "count", "inteiro", ""}
    ):
        return "sum"
    return requested or ("sum" if _default_aggregation(column) == "SUM" else "average")


def _aggregation_label(sql_function: str) -> str:
    return {
        "SUM": "soma",
        "AVG": "média",
        "COUNT": "contagem",
        "COUNT_DISTINCT": "contagem distinta",
        "MIN": "mínimo",
        "MAX": "máximo",
    }.get(sql_function, sql_function.lower())


def _normalize_text(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", value.lower())
    return "".join(character for character in normalized if not unicodedata.combining(character))


def _build_charts(
    frames: list[tuple[str, pd.DataFrame, int | None]],
    discovery_result: dict[str, Any] | None,
    limit: int,
) -> list[DashboardChart]:
    planned = _planned_charts(frames, discovery_result, limit)
    if planned:
        return planned
    charts: list[DashboardChart] = []
    for table, frame, row_count in sorted(frames, key=lambda item: len(item[1]), reverse=True):
        if frame.empty:
            continue
        numeric = [
            str(column) for column in frame.columns
            if _is_numeric_measure(frame, str(column))
        ]
        dates = [str(column) for column in frame.columns if _as_dates(frame[column]) is not None]
        categories = [
            str(column) for column in frame.columns
            if column not in numeric
            and column not in dates
            and 2 <= frame[column].nunique(dropna=True) <= 30
            and not _looks_identifier(str(column))
        ]

        if dates:
            date_column = dates[0]
            parsed = _as_dates(frame[date_column])
            if parsed is not None:
                working = frame.copy()
                date_span = (parsed.max() - parsed.min()).days if parsed.notna().any() else 0
                frequency = "D" if date_span <= 62 else "M"
                working["Período"] = parsed.dt.to_period(frequency).astype(str)
                if numeric:
                    measure = sorted(numeric, key=lambda item: max(1, _measure_score(item)), reverse=True)[0]
                    aggregation = "sum" if _default_aggregation(measure) == "SUM" else "mean"
                    grouped = working.groupby("Período", dropna=True)[measure].agg(aggregation).reset_index()
                    y = measure
                    prefix = "" if aggregation == "sum" else "Média de "
                    title = f"{prefix}{_humanize(measure)} por período"
                else:
                    grouped = working.groupby("Período", dropna=True).size().reset_index(name="Registros")
                    y = "Registros"
                    title = "Evolução de registros por período"
                if 2 <= len(grouped) <= 120:
                    charts.append(_chart(title, "line", grouped, "Período", y, table, row_count))

        if categories:
            category = sorted(categories, key=lambda col: frame[col].nunique(dropna=True))[0]
            if numeric:
                measure = sorted(numeric, key=lambda item: max(1, _measure_score(item)), reverse=True)[0]
                aggregation = "sum" if _default_aggregation(measure) == "SUM" else "mean"
                grouped = (
                    frame.groupby(category, dropna=True)[measure]
                    .agg(aggregation).sort_values(ascending=False).head(12).reset_index()
                )
                y = measure
                prefix = "" if aggregation == "sum" else "Média de "
                title = f"{prefix}{_humanize(measure)} por {_humanize(category)}"
            else:
                grouped = frame[category].value_counts(dropna=True).head(12).rename_axis(category).reset_index(name="Registros")
                y = "Registros"
                title = f"Registros por {_humanize(category)}"
            charts.append(_chart(title, "bar", grouped, category, y, table, row_count))

        if numeric and not categories and not dates:
            measure = sorted(numeric, key=_measure_score, reverse=True)[0]
            values = pd.to_numeric(frame[measure], errors="coerce").dropna()
            if len(values) >= 10:
                bins = min(12, max(5, int(len(values) ** 0.5)))
                categories_bin = pd.cut(values, bins=bins, duplicates="drop")
                grouped = categories_bin.value_counts(sort=False).rename_axis("Faixa").reset_index(name="Registros")
                grouped["Faixa"] = grouped["Faixa"].astype(str)
                charts.append(_chart(f"Distribuição de {_humanize(measure)}", "bar", grouped, "Faixa", "Registros", table, row_count))

        if len(charts) >= limit:
            break
    return charts[:limit]


def _chart(
    title: str, kind: str, frame: pd.DataFrame, x: str, y: str, table: str, row_count: int | None
) -> DashboardChart:
    sample_note = "base completa" if row_count is not None and row_count <= MAX_CHART_ROWS else f"amostra de até {MAX_CHART_ROWS:,} registros".replace(",", ".")
    return DashboardChart(
        title=title,
        kind=kind,
        data=_records(frame[[x, y]]),
        x=x,
        y=y,
        insight=_simple_chart_insight(frame, x, y, kind),
        source=f"{_humanize(table)} · {sample_note}",
    )


def _quality_alerts(frames: list[tuple[str, pd.DataFrame, int | None]]) -> list[dict[str, str]]:
    alerts: list[dict[str, str]] = []
    for table, frame, _ in frames:
        for column in frame.columns:
            missing = float(frame[column].isna().mean() * 100) if len(frame) else 0
            if missing >= 20:
                severity = "Alta" if missing >= 60 else "Média"
                alerts.append({
                    "title": f"Preenchimento de {_humanize(str(column))}",
                    "severity": severity,
                    "description": f"{missing:.1f}% dos valores analisados estão vazios.",
                    "source": _humanize(table),
                    "method": f"Calculado sobre {len(frame):,} registros da amostra; não é uma conclusão gerada pela IA.".replace(",", "."),
                })
    return sorted(alerts, key=lambda item: float(item["description"].split("%")[0]), reverse=True)


def _chart_insights(charts: list[DashboardChart]) -> list[str]:
    return [chart.insight for chart in charts if chart.insight]


def _simple_chart_insight(frame: pd.DataFrame, x: str, y: str, kind: str) -> str:
    if frame.empty:
        return ""
    numeric = pd.to_numeric(frame[y], errors="coerce")
    if numeric.notna().sum() == 0:
        return ""
    if kind == "line" and len(numeric.dropna()) >= 2:
        best_index = numeric.idxmax()
        return f"O pico exibido ocorreu em {frame.loc[best_index, x]}: {format_number(frame.loc[best_index, y])}."
    best_index = numeric.idxmax()
    return f"O maior valor exibido está em {frame.loc[best_index, x]}: {format_number(frame.loc[best_index, y])}."


def _discovery_summary(result: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(result, dict):
        return {}
    discovery = result.get("discovery")
    if not isinstance(discovery, dict):
        return {}
    summary = discovery.get("database_summary")
    return summary if isinstance(summary, dict) else {}


def _dashboard_plan(result: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(result, dict):
        return {}
    discovery = result.get("discovery")
    if not isinstance(discovery, dict):
        return {}
    plan = discovery.get("dashboard_plan")
    return plan if isinstance(plan, dict) else {}


def _planned_charts(
    frames: list[tuple[str, pd.DataFrame, int | None]],
    discovery_result: dict[str, Any] | None,
    limit: int,
) -> list[DashboardChart]:
    definitions = _dashboard_plan(discovery_result).get("charts", [])
    if not isinstance(definitions, list):
        return []
    charts: list[DashboardChart] = []
    for definition in definitions:
        if not isinstance(definition, dict):
            continue
        table = str(definition.get("table") or "").strip()
        match = next(((frame, rows) for name, frame, rows in frames if name.lower() == table.lower()), None)
        if not match:
            continue
        frame, row_count = match
        dimension = _matching_column(frame, str(definition.get("dimension") or ""))
        measure = _matching_column(frame, str(definition.get("measure") or ""))
        aggregation = _audit_aggregation(
            str(definition.get("aggregation") or "count"),
            str(definition.get("title") or ""),
            measure or dimension,
        )
        kind = str(definition.get("chart_type") or "bar").lower()
        if not dimension or (aggregation != "count" and not measure):
            continue
        working = frame.copy()
        display_dimension = dimension
        dates = _as_dates(working[dimension])
        if dates is not None and kind == "line":
            span = (dates.max() - dates.min()).days if dates.notna().any() else 0
            frequency = "D" if span <= 62 else "M"
            display_dimension = "Período"
            working[display_dimension] = dates.dt.to_period(frequency).astype(str)

        if kind == "scatter" and measure:
            plotted = working[[display_dimension, measure]].dropna().head(500)
            x, y = display_dimension, measure
        elif kind == "histogram":
            histogram_column = measure or dimension
            values = pd.to_numeric(working[histogram_column], errors="coerce").dropna()
            if len(values) < 2:
                continue
            buckets = pd.cut(values, bins=min(12, max(5, int(len(values) ** 0.5))), duplicates="drop")
            plotted = buckets.value_counts(sort=False).rename_axis("Faixa").reset_index(name="Registros")
            plotted["Faixa"] = plotted["Faixa"].astype(str)
            x, y, kind = "Faixa", "Registros", "bar"
        elif aggregation == "count":
            plotted = working.groupby(display_dimension, dropna=True).size().reset_index(name="Registros")
            x, y = display_dimension, "Registros"
        elif measure:
            aggregations = {
                "sum": "sum", "average": "mean", "min": "min", "max": "max", "latest": "max",
            }
            if aggregation == "count_distinct":
                plotted = working.groupby(display_dimension, dropna=True)[measure].nunique().reset_index(name="Registros únicos")
                x, y = display_dimension, "Registros únicos"
            else:
                operation = aggregations.get(aggregation, "mean")
                plotted = working.groupby(display_dimension, dropna=True)[measure].agg(operation).reset_index()
                x, y = display_dimension, measure
        else:
            continue
        if plotted.empty:
            continue
        if kind == "bar":
            plotted = plotted.sort_values(y, ascending=False).head(15)
        chart = _chart(
            str(definition.get("title") or "Análise recomendada"),
            kind,
            plotted,
            x,
            y,
            table,
            row_count,
        )
        question = str(definition.get("business_question") or "").strip()
        if question:
            chart.insight = f"{chart.insight} Pergunta respondida: {question}".strip()
        charts.append(chart)
        if len(charts) >= limit:
            break
    return charts


def _matching_column(frame: pd.DataFrame, requested: str) -> str | None:
    return next((str(column) for column in frame.columns if str(column).lower() == requested.lower()), None)


def _as_dates(series: pd.Series) -> pd.Series | None:
    if pd.api.types.is_datetime64_any_dtype(series):
        return pd.to_datetime(series, errors="coerce")
    parsed = parse_dates(series)
    if parsed is not None:
        return parsed
    clean = series.dropna()
    if len(clean) >= 2 and not pd.api.types.is_numeric_dtype(clean):
        text = clean.astype(str).str.strip()
        if text.str.contains(r"[-/]", regex=True).mean() >= 0.8:
            candidate = pd.to_datetime(series, errors="coerce")
            if candidate.notna().mean() >= 0.8:
                return candidate
    return None


def _measure_score(column: str) -> int:
    lower = column.lower()
    positive = sum(10 for hint in MEASURE_HINTS if hint in lower)
    if any(hint in lower for hint in ("revenue", "receita", "amount", "valor", "value", "price", "preco")):
        positive += 20
    return positive - sum(8 for hint in IDENTIFIER_HINTS if hint in lower) - sum(30 for hint in NON_MEASURE_HINTS if hint in lower)


def _is_numeric_measure(frame: pd.DataFrame, column: str) -> bool:
    series = frame[column]
    if not pd.api.types.is_numeric_dtype(series) or _looks_identifier(column):
        return False
    if any(hint in column.lower() for hint in NON_MEASURE_HINTS):
        return False
    clean = pd.to_numeric(series, errors="coerce").dropna()
    if clean.nunique() <= 1:
        return False
    if (
        _measure_score(column) <= 0
        and len(clean) >= 20
        and clean.nunique() / len(clean) >= 0.98
        and clean.is_monotonic_increasing
    ):
        differences = clean.diff().dropna()
        if not differences.empty and (differences == differences.mode().iloc[0]).mean() >= 0.9:
            return False
    return True


def _default_aggregation(column: str) -> str:
    lower = column.lower()
    additive = (
        "revenue", "receita", "amount", "valor", "value", "price", "preco", "total",
        "sales", "venda", "cost", "custo", "quantity", "quantidade", "qty", "volume",
    )
    return "SUM" if any(token in lower for token in additive) else "AVG"


def _looks_identifier(column: str) -> bool:
    lower = column.lower()
    return lower == "id" or lower.endswith(("_id", "_key", "_code", "_codigo")) or any(lower == hint for hint in IDENTIFIER_HINTS)


def _humanize(value: str) -> str:
    normalized = value.replace("_", " ").strip().lower()
    exact = {
        "price": "Preço dos itens",
        "payment value": "Valor pago",
        "freight value": "Valor do frete",
        "payment type": "Forma de pagamento",
        "customer state": "Estado do cliente",
        "customer city": "Cidade do cliente",
        "geolocation city": "Cidade",
        "order status": "Status do pedido",
        "review score": "Nota da avaliação",
    }
    if normalized in exact:
        return exact[normalized]
    words = {
        "amount": "valor", "value": "valor", "quantity": "quantidade", "qty": "quantidade",
        "state": "estado", "city": "cidade", "date": "data", "status": "status",
        "customer": "cliente", "order": "pedido", "product": "produto", "payment": "pagamento",
    }
    translated = " ".join(words.get(word, word) for word in normalized.split())
    return translated.capitalize()


def _humanize_source(value: str) -> str:
    return value.split(":", 1)[-1].strip() or "Visão geral da base"


def format_number(value: Any, decimals: int = 2) -> str:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    if decimals == 0 or number.is_integer():
        return f"{number:,.0f}".replace(",", ".")
    return f"{number:,.{decimals}f}".replace(",", "X").replace(".", ",").replace("X", ".")


def format_metric_value(value: Any, format_hint: str = "") -> str:
    hint = format_hint.lower().strip()
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    if hint in {"percentage", "percent", "porcentagem"}:
        percentage = number * 100 if abs(number) <= 1 else number
        return f"{percentage:.1f}%".replace(".", ",")
    formatted = format_number(number)
    if hint in {"currency_eur", "eur", "euro"}:
        return f"€ {formatted}"
    if hint in {"currency_brl", "brl", "real"}:
        return f"R$ {formatted}"
    if hint in {"currency_usd", "usd", "dollar"}:
        return f"US$ {formatted}"
    if hint in {"integer", "count", "inteiro"}:
        return format_number(number, decimals=0)
    return formatted


def _records(frame: pd.DataFrame) -> list[dict[str, Any]]:
    safe = frame.where(pd.notnull(frame), None)
    records: list[dict[str, Any]] = []
    for record in safe.to_dict(orient="records"):
        records.append({str(key): _json_value(value) for key, value in record.items()})
    return records


def _json_value(value: Any) -> Any:
    if value is None:
        return None
    if hasattr(value, "item"):
        value = value.item()
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return value
