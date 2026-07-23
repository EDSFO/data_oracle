from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from src.data_sources import DataSource, quote_identifier


MAX_PROFILE_ROWS = 5_000


@dataclass(frozen=True)
class ColumnProfile:
    name: str
    dtype: str
    null_percent: float
    unique_count: int
    role: str
    summary: str


@dataclass(frozen=True)
class TableProfile:
    name: str
    row_count: int | None
    column_count: int
    sampled_rows: int
    columns: list[ColumnProfile]
    insights: list[str]
    opportunities: list[str]


def analyze_data_source(source: DataSource) -> list[TableProfile]:
    profiles: list[TableProfile] = []
    for table in source.list_tables():
        info = source.get_table_info(table, sample_rows=5)
        sample = source.execute(
            f"SELECT * FROM {quote_identifier(table)} LIMIT {MAX_PROFILE_ROWS}"
        )
        columns = [profile_column(sample[column], sample) for column in sample.columns]
        insights, opportunities = infer_table_insights(table, info.row_count, sample, columns)
        profiles.append(
            TableProfile(
                name=table,
                row_count=info.row_count,
                column_count=len(info.columns),
                sampled_rows=len(sample),
                columns=columns,
                insights=insights,
                opportunities=opportunities,
            )
        )
    return profiles


def profile_column(series: pd.Series, frame: pd.DataFrame) -> ColumnProfile:
    total = len(series)
    null_percent = float(series.isna().mean() * 100) if total else 0.0
    unique_count = int(series.nunique(dropna=True))
    dtype = str(series.dtype)

    if pd.api.types.is_numeric_dtype(series):
        role = "medida"
        summary = numeric_summary(series)
    elif pd.api.types.is_datetime64_any_dtype(series):
        role = "data"
        summary = date_summary(series)
    else:
        parsed_dates = parse_dates(series)
        if parsed_dates is not None:
            role = "data"
            summary = date_summary(parsed_dates)
        elif looks_like_identifier(series, frame):
            role = "identificador"
            summary = f"{unique_count} valores distintos"
        else:
            role = "categoria"
            summary = categorical_summary(series)

    return ColumnProfile(
        name=str(series.name),
        dtype=dtype,
        null_percent=null_percent,
        unique_count=unique_count,
        role=role,
        summary=summary,
    )


def numeric_summary(series: pd.Series) -> str:
    clean = pd.to_numeric(series, errors="coerce").dropna()
    if clean.empty:
        return "sem valores numericos validos"
    return (
        f"min {format_number(clean.min())}, "
        f"mediana {format_number(clean.median())}, "
        f"media {format_number(clean.mean())}, "
        f"max {format_number(clean.max())}"
    )


def categorical_summary(series: pd.Series) -> str:
    clean = series.dropna()
    if clean.empty:
        return "sem valores preenchidos"
    top = clean.astype(str).value_counts().head(3)
    values = ", ".join(f"{index} ({count})" for index, count in top.items())
    return f"mais frequentes: {values}"


def date_summary(series: pd.Series) -> str:
    dates = pd.to_datetime(series, errors="coerce").dropna()
    if dates.empty:
        return "sem datas validas"
    return f"de {dates.min().date()} ate {dates.max().date()}"


def parse_dates(series: pd.Series) -> pd.Series | None:
    if pd.api.types.is_numeric_dtype(series):
        return None
    clean = series.dropna()
    if len(clean) < 3:
        return None
    clean_text = clean.astype(str).str.strip()
    has_date_signal = (
        clean_text.str.contains(r"\d", regex=True).mean() >= 0.8
        and clean_text.str.contains(r"[-/.:]", regex=True).mean() >= 0.8
    )
    if not has_date_signal:
        return None
    parsed = pd.to_datetime(clean_text, errors="coerce", dayfirst=True, format="mixed")
    if parsed.notna().mean() >= 0.8:
        return parsed
    return None


def looks_like_identifier(series: pd.Series, frame: pd.DataFrame) -> bool:
    name = str(series.name).lower()
    if any(token in name for token in ["id", "codigo", "cod", "cpf", "cnpj", "chave"]):
        return True
    filled = series.dropna()
    if filled.empty:
        return False
    unique_ratio = filled.nunique(dropna=True) / max(len(filled), 1)
    return len(frame) >= 20 and unique_ratio > 0.95


def infer_table_insights(
    table: str,
    row_count: int | None,
    sample: pd.DataFrame,
    columns: list[ColumnProfile],
) -> tuple[list[str], list[str]]:
    insights: list[str] = []
    opportunities: list[str] = []

    row_label = f"{row_count:,}".replace(",", ".") if row_count is not None else "numero desconhecido de"
    insights.append(f"A tabela {table} tem {row_label} linhas e {len(columns)} colunas.")

    missing_columns = [column for column in columns if column.null_percent >= 20]
    if missing_columns:
        names = ", ".join(f"{column.name} ({column.null_percent:.0f}%)" for column in missing_columns[:5])
        insights.append(f"Colunas com muitos valores ausentes: {names}.")

    numeric_columns = [column for column in columns if column.role == "medida"]
    categorical_columns = [column for column in columns if column.role == "categoria"]
    date_columns = [column for column in columns if column.role == "data"]

    if numeric_columns:
        names = ", ".join(column.name for column in numeric_columns[:5])
        opportunities.append(f"Comparar, somar, ranquear e detectar extremos usando: {names}.")

    if categorical_columns and numeric_columns:
        opportunities.append(
            f"Quebrar indicadores por {categorical_columns[0].name}, usando medidas como {numeric_columns[0].name}."
        )

    if date_columns:
        opportunities.append(f"Analisar evolucao temporal, sazonalidade e periodos atipicos por {date_columns[0].name}.")

    dominant = dominant_categories(sample, categorical_columns)
    insights.extend(dominant[:3])

    if not opportunities:
        opportunities.append("Explorar distribuicoes, frequencias e qualidade de preenchimento das colunas.")

    return insights, opportunities


def dominant_categories(sample: pd.DataFrame, columns: list[ColumnProfile]) -> list[str]:
    insights: list[str] = []
    for column in columns:
        series = sample[column.name].dropna().astype(str)
        if len(series) < 10:
            continue
        counts = series.value_counts()
        top_value = counts.index[0]
        top_share = counts.iloc[0] / len(series)
        if top_share >= 0.5:
            insights.append(
                f"Em {column.name}, o valor '{top_value}' concentra {top_share:.0%} dos registros amostrados."
            )
    return insights


def format_number(value: float) -> str:
    if abs(value) >= 1_000:
        return f"{value:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{value:.2f}".replace(".", ",")


def profiles_to_markdown(profiles: list[TableProfile]) -> str:
    sections: list[str] = []
    for profile in profiles:
        sections.append(f"## {profile.name}")
        sections.append(
            f"- Linhas: {profile.row_count if profile.row_count is not None else 'desconhecido'}"
        )
        sections.append(f"- Colunas: {profile.column_count}")
        sections.append(f"- Amostra analisada: {profile.sampled_rows} linhas")
        sections.append("\n### Insights")
        sections.extend(f"- {insight}" for insight in profile.insights)
        sections.append("\n### O que perguntar para esta base")
        sections.extend(f"- {opportunity}" for opportunity in profile.opportunities)
        sections.append("\n### Perfil das colunas")
        rows = [
            {
                "coluna": column.name,
                "papel": column.role,
                "tipo": column.dtype,
                "nulos": f"{column.null_percent:.1f}%",
                "distintos": column.unique_count,
                "resumo": column.summary,
            }
            for column in profile.columns
        ]
        sections.append(pd.DataFrame(rows).to_markdown(index=False))
    return "\n\n".join(sections)
