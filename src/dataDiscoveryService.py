from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import pandas as pd

from src.data_sources import DataSource, SUPPORTED_FILE_EXTENSIONS, quote_identifier
from src.eda import looks_like_identifier, parse_dates
from src.llm import LLMConfig, complete_text, extract_json_object


MAX_PROFILE_ROWS = 5_000
MAX_SAMPLE_ROWS = 25
MAX_SAMPLE_VALUES = 5
CACHE_DIR = Path(".data_oracle") / "discovery"
DISCOVERY_VERSION = 2


DISCOVERY_SYSTEM_PROMPT = """Voce e um especialista em BI, analise de dados, modelagem semantica e descoberta automatica de insights.

Voce recebera o perfil tecnico de uma base de dados desconhecida. A base pode pertencer a qualquer dominio: vendas, financeiro, RH, marketing, saude, educacao, logistica, governo, estoque, atendimento, operacoes ou outro contexto.

Sua tarefa e interpretar semanticamente a base e gerar uma analise inicial para orientar o usuario sobre o que ele pode explorar.

Use apenas as informacoes fornecidas no perfil da base.
Nao invente colunas.
Nao invente numeros.
Nao crie indicadores usando colunas que nao existam.
Nao faca afirmacoes categoricas quando houver baixa confianca.
Quando nao tiver certeza sobre o dominio, informe a hipotese mais provavel e reduza o nivel de confianca.

Retorne obrigatoriamente um JSON valido seguindo exatamente a estrutura solicitada.

Criterios para a analise:
- Identifique o provavel dominio da base.
- Identifique entidades principais.
- Classifique semanticamente as colunas.
- Identifique metricas numericas importantes.
- Sugira indicadores derivados possiveis.
- Identifique dimensoes categoricas uteis.
- Identifique campos temporais.
- Sugira analises iniciais relevantes.
- Sugira dashboards.
- Sugira perguntas que o usuario pode fazer.
- Aponte possiveis alertas de qualidade da base.
- Classifique cada insight por prioridade: high, medium ou low.
- Explique o motivo de cada recomendacao.
- Monte um dashboard inicial especifico para o dominio detectado.
- Escolha apenas KPIs com significado de negocio; nao use uma coluna apenas porque ela e numerica.
- Evite somar estoques, saldos, valores de elenco, idades, temperaturas, notas, taxas ou campos repetidos por evento. Prefira average, max, latest ou count_distinct conforme o significado.
- Use titulos claros em portugues do Brasil e nunca exponha nomes tecnicos de colunas nos titulos.

Papeis semanticos possiveis para colunas:
measure, dimension, time, entity, status, category, location, identifier, description, target, actual, cost, revenue, quantity, percentage, score, unknown

Tipos de insight possiveis:
overview, ranking, trend, comparison, anomaly, segmentation, performance, efficiency, concentration, data_quality
"""


EXPECTED_SCHEMA = {
    "database_summary": {
        "title": "",
        "description": "",
        "detected_domain": "",
        "confidence": 0,
    },
    "column_semantic_roles": [],
    "metrics": [],
    "derived_indicators": [],
    "dimensions": [],
    "time_analysis": [],
    "insight_cards": [],
    "recommended_dashboards": [],
    "suggested_questions": [],
    "data_quality_alerts": [],
    "next_best_actions": [],
    "dashboard_plan": {
        "title": "",
        "executive_summary": "",
        "kpis": [],
        "charts": [],
    },
}


def dataset_id_for_path(raw_path: str) -> str:
    if "://" in raw_path:
        from urllib.parse import urlsplit, urlunsplit

        parsed = urlsplit(raw_path)
        host = parsed.hostname or "remote"
        if parsed.port:
            host = f"{host}:{parsed.port}"
        safe_url = urlunsplit((parsed.scheme, host, parsed.path, parsed.query, ""))
        return hashlib.sha256(safe_url.encode("utf-8")).hexdigest()[:24]
    path = Path(raw_path).expanduser().resolve()
    parts = [str(path)]
    if path.is_file():
        stat = path.stat()
        parts.extend([str(stat.st_size), str(int(stat.st_mtime))])
    elif path.is_dir():
        for item in sorted(
            child
            for child in path.rglob("*")
            if child.is_file() and child.suffix.lower() in SUPPORTED_FILE_EXTENSIONS
        ):
            stat = item.stat()
            parts.extend([str(item.relative_to(path)), str(stat.st_size), str(int(stat.st_mtime))])
    digest = hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()
    return digest[:24]


def get_cached_discovery(dataset_id: str) -> dict[str, Any] | None:
    path = cache_path(dataset_id)
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def run_data_discovery(
    source: DataSource,
    dataset_name: str,
    llm_config: LLMConfig,
    dataset_id: str,
    force: bool = False,
) -> dict[str, Any]:
    cached = None if force else get_cached_discovery(dataset_id)
    if cached and int(cached.get("schema_version") or 0) >= DISCOVERY_VERSION:
        return cached

    technical_profile = build_technical_profile(source, dataset_name)
    llm_payload = analyze_profile_with_llm(technical_profile, llm_config)
    validated = validate_discovery_payload(llm_payload, technical_profile)
    result = {
        "schema_version": DISCOVERY_VERSION,
        "dataset_id": dataset_id,
        "dataset_name": dataset_name,
        "technical_profile": technical_profile,
        "discovery": validated,
    }
    save_discovery(dataset_id, result)
    return result


def build_technical_profile(source: DataSource, dataset_name: str) -> dict[str, Any]:
    tables: list[dict[str, Any]] = []
    total_rows = 0
    row_count_unknown = False

    for table in source.list_tables():
        table_info = source.get_table_info(table, sample_rows=5)
        profile_frame = source.execute(
            f"SELECT * FROM {quote_identifier(table)} LIMIT {MAX_PROFILE_ROWS}"
        )
        columns = [
            profile_column(table, profile_frame[column], profile_frame)
            for column in profile_frame.columns
        ]
        for column in columns:
            enrich_profile_with_full_aggregates(source, table, column, table_info.row_count)
        representative_sample = representative_sample_for_table(source, table, columns)
        tables.append(
            {
                "table_name": table,
                "row_count": table_info.row_count,
                "column_count": len(table_info.columns),
                "profiled_row_count": len(profile_frame),
                "columns": columns,
                "representative_sample": dataframe_records(representative_sample, MAX_SAMPLE_ROWS),
            }
        )
        if table_info.row_count is None:
            row_count_unknown = True
        else:
            total_rows += table_info.row_count

    first_table = tables[0] if tables else {"columns": [], "representative_sample": []}
    return {
        "dataset_name": dataset_name,
        "row_count": None if row_count_unknown else total_rows,
        "table_count": len(tables),
        "column_count": sum(int(table["column_count"]) for table in tables),
        "columns": first_table["columns"],
        "representative_sample": first_table["representative_sample"],
        "tables": tables,
    }


def profile_column(table: str, series: pd.Series, frame: pd.DataFrame) -> dict[str, Any]:
    clean = series.dropna()
    dtype = detect_dtype(series, frame)
    profile: dict[str, Any] = {
        "table": table,
        "name": str(series.name),
        "qualified_name": f"{table}.{series.name}",
        "dtype": dtype,
        "null_percentage": float(series.isna().mean() * 100) if len(series) else 0.0,
        "unique_count": int(series.nunique(dropna=True)),
        "sample_values": json_safe_values(clean.head(MAX_SAMPLE_VALUES).tolist()),
    }

    if dtype == "number":
        numeric = pd.to_numeric(series, errors="coerce").dropna()
        if not numeric.empty:
            profile.update(
                {
                    "min": json_safe_value(numeric.min()),
                    "max": json_safe_value(numeric.max()),
                    "mean": json_safe_value(numeric.mean()),
                    "median": json_safe_value(numeric.median()),
                }
            )
    elif dtype == "date":
        dates = date_series(series).dropna()
        if not dates.empty:
            profile.update(
                {
                    "min_date": dates.min().date().isoformat(),
                    "max_date": dates.max().date().isoformat(),
                }
            )
    elif dtype in {"categorical", "text", "identifier"}:
        top = clean.astype(str).value_counts().head(MAX_SAMPLE_VALUES)
        profile["top_values"] = {str(index): int(value) for index, value in top.items()}

    return profile


def enrich_profile_with_full_aggregates(
    source: DataSource,
    table: str,
    profile: dict[str, Any],
    row_count: int | None,
) -> None:
    """Replace sample-derived boundaries with aggregates over the complete table."""
    column = str(profile["name"])
    quoted_column = quote_identifier(column)
    quoted_table = quote_identifier(table)
    try:
        aggregate = source.execute(
            "SELECT COUNT({column}) AS filled, COUNT(DISTINCT {column}) AS unique_count, "
            "MIN({column}) AS minimum, MAX({column}) AS maximum "
            "FROM {table}".format(column=quoted_column, table=quoted_table)
        ).iloc[0]
    except Exception:
        profile["statistics_scope"] = f"amostra inicial de até {MAX_PROFILE_ROWS} linhas"
        return

    filled = int(aggregate["filled"] or 0)
    total = int(row_count) if row_count is not None else filled
    profile["unique_count"] = int(aggregate["unique_count"] or 0)
    profile["null_percentage"] = ((total - filled) / total * 100) if total else 0.0
    if profile["dtype"] == "number":
        profile["min"] = json_safe_value(aggregate["minimum"])
        profile["max"] = json_safe_value(aggregate["maximum"])
        try:
            mean = source.execute(
                f"SELECT AVG({quoted_column}) AS mean FROM {quoted_table}"
            ).iloc[0]["mean"]
            profile["mean"] = json_safe_value(mean)
        except Exception:
            pass
    elif profile["dtype"] == "date":
        minimum = aggregate["minimum"]
        maximum = aggregate["maximum"]
        if minimum is not None:
            profile["min_date"] = str(minimum)[:10]
        if maximum is not None:
            profile["max_date"] = str(maximum)[:10]
    profile["statistics_scope"] = "tabela completa"


def detect_dtype(series: pd.Series, frame: pd.DataFrame) -> str:
    if pd.api.types.is_numeric_dtype(series):
        return "number"
    if pd.api.types.is_datetime64_any_dtype(series):
        return "date"
    parsed = parse_dates(series)
    if parsed is not None:
        return "date"
    if looks_like_identifier(series, frame):
        return "identifier"
    unique_count = int(series.nunique(dropna=True))
    row_count = max(len(series.dropna()), 1)
    if unique_count <= 50 or unique_count / row_count <= 0.3:
        return "categorical"
    return "text"


def representative_sample_for_table(
    source: DataSource,
    table: str,
    columns: list[dict[str, Any]],
) -> pd.DataFrame:
    frames: list[pd.DataFrame] = []
    quoted_table = quote_identifier(table)

    frames.append(safe_query(source, f"SELECT * FROM {quoted_table} LIMIT 5"))
    frames.append(safe_query(source, f"SELECT * FROM {quoted_table} ORDER BY RANDOM() LIMIT 5"))

    numeric_columns = [column["name"] for column in columns if column["dtype"] == "number"][:2]
    for column in numeric_columns:
        quoted_column = quote_identifier(column)
        frames.append(
            safe_query(
                source,
                f"SELECT * FROM {quoted_table} WHERE {quoted_column} IS NOT NULL ORDER BY {quoted_column} DESC LIMIT 3",
            )
        )
        frames.append(
            safe_query(
                source,
                f"SELECT * FROM {quoted_table} WHERE {quoted_column} IS NOT NULL ORDER BY {quoted_column} ASC LIMIT 3",
            )
        )

    nullable_columns = [column["name"] for column in columns if column["null_percentage"] > 0][:3]
    if nullable_columns:
        where_clause = " OR ".join(f"{quote_identifier(column)} IS NULL" for column in nullable_columns)
        frames.append(safe_query(source, f"SELECT * FROM {quoted_table} WHERE {where_clause} LIMIT 5"))

    date_columns = [column["name"] for column in columns if column["dtype"] == "date"][:1]
    for column in date_columns:
        quoted_column = quote_identifier(column)
        frames.append(
            safe_query(
                source,
                f"SELECT * FROM {quoted_table} WHERE {quoted_column} IS NOT NULL ORDER BY {quoted_column} DESC LIMIT 3",
            )
        )
        frames.append(
            safe_query(
                source,
                f"SELECT * FROM {quoted_table} WHERE {quoted_column} IS NOT NULL ORDER BY {quoted_column} ASC LIMIT 3",
            )
        )

    non_empty = [frame for frame in frames if not frame.empty]
    if not non_empty:
        return pd.DataFrame()
    combined = pd.concat(non_empty, ignore_index=True)
    return combined.drop_duplicates().head(MAX_SAMPLE_ROWS)


def safe_query(source: DataSource, sql: str) -> pd.DataFrame:
    try:
        return source.execute(sql)
    except Exception:
        return pd.DataFrame()


def analyze_profile_with_llm(technical_profile: dict[str, Any], llm_config: LLMConfig) -> dict[str, Any]:
    user_prompt = f"""Analise o perfil tecnico abaixo e retorne somente JSON valido, sem markdown.

Estrutura obrigatoria:
{json.dumps(EXPECTED_SCHEMA, ensure_ascii=False)}

Regras de formato para facilitar a interface:
- metrics deve usar aggregation com um destes valores: sum, average, count_distinct, min ou max.
- metrics deve representar indicadores importantes para o dominio detectado, e nao apenas qualquer coluna numerica.
- dashboard_plan deve conter title, executive_summary, kpis e charts.
- Cada KPI de dashboard_plan deve conter: title, table, source_column, aggregation, format e business_meaning.
- Cada grafico de dashboard_plan deve conter: title, table, chart_type, dimension, measure, aggregation, business_question e interpretation_hint.
- chart_type deve ser bar, line, scatter ou histogram. aggregation deve ser sum, average, count, count_distinct, min, max ou latest.
- table, source_column, dimension e measure devem copiar exatamente nomes existentes no perfil. Use measure vazio apenas quando aggregation for count.
- Escolha de 3 a 5 KPIs e de 2 a 4 graficos que formem uma primeira visao coerente, sem redundancia.
- suggested_questions deve ser uma lista de objetos com question, reason e priority.
- recommended_dashboards deve conter apenas dashboards realmente uteis, com name, description e widgets preenchidos.
- Se nao houver dashboard concreto para recomendar, use recommended_dashboards como lista vazia.
- Evite nomes genericos como "Dashboard" ou "Painel"; use nomes claros, por exemplo "Painel de execucao financeira por UF".

Perfil tecnico da base:
{json.dumps(technical_profile, ensure_ascii=False, default=str)}
"""
    raw = complete_text(llm_config, DISCOVERY_SYSTEM_PROMPT, user_prompt)
    return extract_json_object(raw)


def validate_discovery_payload(payload: dict[str, Any], technical_profile: dict[str, Any]) -> dict[str, Any]:
    result = merge_expected_schema(payload)
    column_index = build_column_index(technical_profile)

    result["column_semantic_roles"] = [
        item for item in list_of_dicts(result["column_semantic_roles"])
        if column_exists(item.get("column"), column_index)
    ]
    result["metrics"] = [
        item for item in list_of_dicts(result["metrics"])
        if columns_are_type(item.get("source_columns"), column_index, {"number"})
    ]
    result["derived_indicators"] = [
        item for item in list_of_dicts(result["derived_indicators"])
        if columns_exist(item.get("columns_used"), column_index)
    ]
    result["dimensions"] = [
        item for item in list_of_dicts(result["dimensions"])
        if columns_are_valid_dimensions(item.get("source_columns"), column_index)
    ]
    result["time_analysis"] = [
        item for item in list_of_dicts(result["time_analysis"])
        if column_is_type(item.get("date_column"), column_index, {"date"})
        and column_is_type(item.get("metric_column"), column_index, {"number"}, allow_empty=True)
    ]
    result["insight_cards"] = [
        item for item in list_of_dicts(result["insight_cards"])
        if str(item.get("suggested_question", "")).strip()
    ]
    result["recommended_dashboards"] = [
        dashboard
        for dashboard in list_of_dicts(result["recommended_dashboards"])
        if dashboard_has_content(dashboard)
    ]
    result["suggested_questions"] = normalize_suggested_questions(result["suggested_questions"])
    result["data_quality_alerts"] = [
        item for item in list_of_dicts(result["data_quality_alerts"])
        if columns_exist(item.get("affected_columns", []), column_index, allow_empty=True)
    ]
    result["next_best_actions"] = [
        str(action).strip()
        for action in as_list(result["next_best_actions"])
        if str(action).strip()
    ]
    result["dashboard_plan"] = validate_dashboard_plan(result.get("dashboard_plan"), column_index)
    return result


def validate_dashboard_plan(
    value: object,
    column_index: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    empty = {"title": "", "executive_summary": "", "kpis": [], "charts": []}
    if not isinstance(value, dict):
        return empty
    allowed_aggregations = {"sum", "average", "count", "count_distinct", "min", "max", "latest"}
    allowed_charts = {"bar", "line", "scatter", "histogram"}
    kpis: list[dict[str, Any]] = []
    for item in list_of_dicts(value.get("kpis")):
        table = str(item.get("table") or "").strip()
        column = str(item.get("source_column") or "").strip()
        aggregation = str(item.get("aggregation") or "").lower().strip()
        qualified = f"{table}.{column}" if table and column else column
        if (
            aggregation in allowed_aggregations
            and (aggregation == "count" or column_exists(qualified, column_index))
            and str(item.get("title") or "").strip()
        ):
            kpis.append(item)

    charts: list[dict[str, Any]] = []
    for item in list_of_dicts(value.get("charts")):
        table = str(item.get("table") or "").strip()
        dimension = str(item.get("dimension") or "").strip()
        measure = str(item.get("measure") or "").strip()
        aggregation = str(item.get("aggregation") or "count").lower().strip()
        chart_type = str(item.get("chart_type") or "").lower().strip()
        dimension_ref = f"{table}.{dimension}" if table and dimension else dimension
        measure_ref = f"{table}.{measure}" if table and measure else measure
        if (
            chart_type in allowed_charts
            and aggregation in allowed_aggregations
            and column_exists(dimension_ref, column_index)
            and (aggregation == "count" or column_exists(measure_ref, column_index))
            and str(item.get("title") or "").strip()
        ):
            charts.append(item)
    return {
        "title": str(value.get("title") or "").strip(),
        "executive_summary": str(value.get("executive_summary") or "").strip(),
        "kpis": kpis[:5],
        "charts": charts[:4],
    }


def merge_expected_schema(payload: dict[str, Any]) -> dict[str, Any]:
    merged = dict(EXPECTED_SCHEMA)
    merged.update({key: value for key, value in payload.items() if key in EXPECTED_SCHEMA})
    if not isinstance(merged.get("database_summary"), dict):
        merged["database_summary"] = EXPECTED_SCHEMA["database_summary"]
    summary = dict(EXPECTED_SCHEMA["database_summary"])
    summary.update(merged["database_summary"])
    merged["database_summary"] = summary
    return merged


def build_column_index(technical_profile: dict[str, Any]) -> dict[str, dict[str, Any]]:
    index: dict[str, dict[str, Any]] = {}
    for table in technical_profile.get("tables", []):
        for column in table.get("columns", []):
            aliases = {
                str(column.get("name", "")).lower(),
                str(column.get("qualified_name", "")).lower(),
            }
            for alias in aliases:
                if alias:
                    index[alias] = column
    return index


def column_exists(column: object, column_index: dict[str, dict[str, Any]]) -> bool:
    return str(column or "").lower() in column_index


def columns_exist(
    columns: object,
    column_index: dict[str, dict[str, Any]],
    allow_empty: bool = False,
) -> bool:
    names = [str(column).lower() for column in as_list(columns) if str(column).strip()]
    if not names:
        return allow_empty
    return all(name in column_index for name in names)


def column_is_type(
    column: object,
    column_index: dict[str, dict[str, Any]],
    allowed_types: set[str],
    allow_empty: bool = False,
) -> bool:
    name = str(column or "").lower()
    if not name:
        return allow_empty
    candidate = column_index.get(name)
    return bool(candidate and candidate.get("dtype") in allowed_types)


def columns_are_type(
    columns: object,
    column_index: dict[str, dict[str, Any]],
    allowed_types: set[str],
) -> bool:
    names = [str(column).lower() for column in as_list(columns) if str(column).strip()]
    if not names:
        return False
    return all(name in column_index and column_index[name].get("dtype") in allowed_types for name in names)


def columns_are_valid_dimensions(
    columns: object,
    column_index: dict[str, dict[str, Any]],
) -> bool:
    names = [str(column).lower() for column in as_list(columns) if str(column).strip()]
    if not names:
        return False
    return all(is_valid_dimension(column_index.get(name)) for name in names)


def is_valid_dimension(column: dict[str, Any] | None) -> bool:
    if not column:
        return False
    dtype = column.get("dtype")
    if dtype in {"categorical", "text", "identifier"}:
        return True
    unique_count = column.get("unique_count")
    return dtype == "number" and unique_count is not None and int(unique_count) <= 50


def normalize_suggested_questions(value: object) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    for item in as_list(value):
        if isinstance(item, dict):
            question = str(item.get("question") or item.get("suggested_question") or "").strip()
            if question:
                normalized.append(
                    {
                        "question": question,
                        "reason": str(item.get("reason") or item.get("why_it_matters") or "").strip(),
                        "priority": str(item.get("priority") or "medium").strip(),
                    }
                )
        else:
            question = str(item).strip()
            if question:
                normalized.append({"question": question, "reason": "", "priority": "medium"})
    return normalized


def dashboard_has_content(dashboard: dict[str, Any]) -> bool:
    name = str(dashboard.get("name") or "").strip()
    description = str(dashboard.get("description") or "").strip()
    widgets = [widget for widget in as_list(dashboard.get("widgets")) if str(widget).strip()]
    generic_name = name.lower() in {"dashboard", "painel", "painel sugerido"}
    return bool(description or widgets or (name and not generic_name))


def list_of_dicts(value: object) -> list[dict[str, Any]]:
    return [item for item in as_list(value) if isinstance(item, dict)]


def as_list(value: object) -> list[Any]:
    if isinstance(value, list):
        return value
    if value is None:
        return []
    return [value]


def date_series(series: pd.Series) -> pd.Series:
    if pd.api.types.is_datetime64_any_dtype(series):
        return pd.to_datetime(series, errors="coerce")
    parsed = parse_dates(series)
    if parsed is not None:
        return pd.to_datetime(parsed, errors="coerce")
    return pd.to_datetime(series, errors="coerce")


def dataframe_records(frame: pd.DataFrame, limit: int) -> list[dict[str, Any]]:
    if frame.empty:
        return []
    safe = frame.head(limit).where(pd.notnull(frame.head(limit)), None)
    return [
        {str(key): json_safe_value(value) for key, value in record.items()}
        for record in safe.to_dict(orient="records")
    ]


def json_safe_values(values: list[Any]) -> list[Any]:
    return [json_safe_value(value) for value in values]


def json_safe_value(value: Any) -> Any:
    if pd.isna(value):
        return None
    if hasattr(value, "item"):
        return value.item()
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return value


def save_discovery(dataset_id: str, result: dict[str, Any]) -> None:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache_path(dataset_id).write_text(
        json.dumps(result, ensure_ascii=False, indent=2, default=str),
        encoding="utf-8",
    )


def cache_path(dataset_id: str) -> Path:
    return CACHE_DIR / f"{dataset_id}.json"
