from __future__ import annotations

import html
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import uuid4

import pandas as pd
import plotly.express as px
import streamlit as st

from src.dashboard import DashboardChart, DashboardSnapshot, build_auto_dashboard, infer_chart_spec
from src.dataDiscoveryService import dataset_id_for_path, get_cached_discovery, run_data_discovery
from src.data_sources import DataSource, build_schema_context, open_data_source
from src.llm import LLMConfig
from src.oracle import explain_result, generate_sql
from src.pins import query_result_to_pin
from src.settings import (
    load_openai_api_key,
    load_settings,
    remove_openai_api_key,
    save_openai_api_key,
    save_settings,
)
from src.sql_safety import limit_sql, validate_read_only_sql
from src.workspace import (
    build_html_report,
    latest_analysis,
    latest_messages,
    load_favorites,
    load_pinned_indicators,
    purge_saved_messages,
    remove_pinned_indicator,
    save_analysis,
    save_favorites,
    save_pinned_indicator,
)


@dataclass
class ConnectedSource:
    path: str
    dataset_id: str
    source: DataSource
    schema_context: str


st.set_page_config(
    page_title="Data Oracle",
    page_icon="✦",
    layout="wide",
    initial_sidebar_state="expanded",
)

st.markdown(
    """
    <style>
    @import url('https://fonts.googleapis.com/css2?family=DM+Sans:wght@400;500;600;700&family=Manrope:wght@600;700&display=swap');
    :root { --ink:#12263f; --muted:#667b91; --line:#dfe8f1; --blue:#176bda; --blue2:#0b56b6; --green:#0f9f8f; --bg:#f5f8fc; }
    html,body,[class*="css"] { font-family:'DM Sans',sans-serif; }
    .stApp { color:var(--ink); background:radial-gradient(circle at 82% 0,rgba(23,107,218,.09),transparent 34rem),var(--bg); }
    header[data-testid="stHeader"] { background:rgba(245,248,252,.84); backdrop-filter:blur(12px); }
    .block-container { max-width:1500px; padding:2rem 2.2rem 4rem; }
    h1,h2,h3 { color:var(--ink); font-family:'Manrope',sans-serif !important; letter-spacing:-.035em; }
    p,[data-testid="stCaptionContainer"] { color:var(--muted); }
    section[data-testid="stSidebar"] { background:#fff; border-right:1px solid var(--line); }
    .brand { display:flex;align-items:center;gap:.7rem;margin:.2rem 0 1.6rem; }
    .brand-mark { display:grid;place-items:center;width:2.25rem;height:2.25rem;border-radius:.75rem;background:linear-gradient(145deg,#2585ef,#0d5fc5);color:#fff;font-size:1.2rem;box-shadow:0 8px 20px rgba(23,107,218,.25); }
    .brand-name { font:700 1.08rem 'Manrope';color:var(--ink); }
    .brand-sub { color:#8496a8;font-size:.68rem;letter-spacing:.08em;text-transform:uppercase; }
    .hero { margin:.4rem 0 1.5rem; }
    .eyebrow { display:inline-flex;align-items:center;gap:.45rem;padding:.35rem .7rem;border:1px solid #cfe0f1;border-radius:99px;background:#fff;color:#47708e;font-size:.72rem;font-weight:600; }
    .eyebrow i { width:.45rem;height:.45rem;border-radius:50%;background:var(--green);box-shadow:0 0 0 3px rgba(15,159,143,.12); }
    .hero h1 { font-size:clamp(2.4rem,5vw,4.25rem);line-height:1;margin:.8rem 0 .45rem; }
    .hero p { max-width:52rem;font-size:1rem;line-height:1.6;margin:0; }
    .source-badge { display:inline-flex;margin-top:.8rem;padding:.35rem .65rem;border-radius:99px;background:#eaf3ff;color:#105eb6;font-size:.72rem;font-weight:600; }
    div[data-testid="stMetric"] { min-height:7.7rem;padding:1.1rem 1.15rem;border:1px solid var(--line);border-radius:1rem;background:#fff;box-shadow:0 7px 24px rgba(40,72,105,.06); }
    div[data-testid="stMetricLabel"] { color:#73879a;text-transform:uppercase;letter-spacing:.07em;font-size:.68rem; }
    div[data-testid="stMetricValue"] { color:var(--ink);font:700 1.7rem 'Manrope'; }
    div[data-testid="stVerticalBlockBorderWrapper"] { border-color:var(--line)!important;border-radius:1rem!important;background:#fff;box-shadow:0 7px 24px rgba(40,72,105,.05); }
    .stButton>button,.stDownloadButton>button { border-radius:.72rem;border:1px solid #ccdbe8;background:#fff;color:#315671;font-weight:600;min-height:2.55rem; }
    .stButton>button:hover,.stDownloadButton>button:hover { border-color:#7fb4e9;color:#0d5fb8;background:#f3f8ff; }
    .stButton>button[kind="primary"] { color:#fff;border-color:var(--blue);background:linear-gradient(180deg,#2580e9,#1264c8);box-shadow:0 7px 18px rgba(23,107,218,.22); }
    div[data-testid="stChatMessage"] { border:1px solid #e4ebf2;border-radius:1rem;background:#fff;padding:.7rem .9rem; }
    div[data-testid="stExpander"] { border:1px solid var(--line);border-radius:.85rem;background:#fff; }
    div[data-baseweb="input"]>div,textarea { border-radius:.7rem!important; }
    .empty { padding:2.6rem;border:1px dashed #b9cde0;border-radius:1.2rem;background:rgba(255,255,255,.72);text-align:center; }
    .empty strong { display:block;color:var(--ink);font:700 1.25rem 'Manrope';margin-bottom:.4rem; }
    .step { display:flex;gap:.8rem;padding:.8rem 0;color:#60778c; }
    .step b { display:grid;place-items:center;flex:0 0 1.7rem;height:1.7rem;border-radius:50%;background:#e8f2ff;color:#1162bd; }
    @media(max-width:768px){.block-container{padding:1.2rem .9rem 3rem}.hero h1{font-size:2.7rem}div[data-testid="stMetric"]{min-height:6.5rem}}
    </style>
    """,
    unsafe_allow_html=True,
)


def init_state() -> None:
    defaults: dict[str, Any] = {
        "settings": load_settings(),
        "connected_source": None,
        "messages": [],
        "dashboard": None,
        "discovery_result": None,
        "discovery_error": None,
        "analysis_pending": False,
        "analysis_force": False,
        "connection_error": None,
        "openai_key": os.getenv("OPENAI_API_KEY") or load_openai_api_key(),
        "favorite_metrics": [],
        "pinned_indicators": [],
    }
    for key, value in defaults.items():
        if key not in st.session_state:
            st.session_state[key] = value


def close_current_source() -> None:
    connected = st.session_state.get("connected_source")
    if connected:
        connected.source.close()


def connect_source(path: str) -> ConnectedSource:
    source = open_data_source(path)
    try:
        context = build_schema_context(source)
    except Exception:
        source.close()
        raise
    close_current_source()
    return ConnectedSource(path, dataset_id_for_path(path), source, context)


def llm_config() -> LLMConfig:
    settings = st.session_state.settings
    provider = str(settings.get("provider") or "OpenAI")
    models = settings.get("model_by_provider") or {}
    model = str(models.get(provider) or ("gpt-5.5" if provider == "OpenAI" else "llama3.1"))
    return LLMConfig(
        provider=provider,  # type: ignore[arg-type]
        model=model,
        openai_api_key=st.session_state.get("openai_key") or None,
        ollama_url=str(settings.get("ollama_url") or "http://localhost:11434"),
    )


def llm_ready(config: LLMConfig) -> bool:
    return config.provider == "Ollama" or bool(config.openai_api_key or os.getenv("OPENAI_API_KEY"))


def clear_saved_openai_key() -> None:
    remove_openai_api_key()
    st.session_state.openai_key = ""
    st.session_state.api_key_notice = "Chave salva removida."


def queue_connection(path: str) -> None:
    if not path.strip():
        st.session_state.connection_error = "Selecione um arquivo, uma pasta ou informe a conexão."
        return
    try:
        connected = connect_source(path.strip())
        st.session_state.connected_source = connected
        restored_messages = restore_messages(latest_messages(connected.dataset_id))
        st.session_state.messages = rehydrate_message_results(
            connected,
            restored_messages,
            int(st.session_state.settings.get("max_rows") or 500),
        )
        st.session_state.discovery_result = get_cached_discovery(connected.dataset_id)
        st.session_state.dashboard = latest_dashboard(connected.dataset_id)
        st.session_state.favorite_metrics = load_favorites(connected.dataset_id)
        st.session_state.pinned_indicators = load_pinned_indicators(connected.dataset_id)
        st.session_state.analysis_pending = True
        st.session_state.analysis_force = False
        st.session_state.connection_error = None
        if "://" not in path:
            st.session_state.settings["data_path"] = path
            save_settings(st.session_state.settings)
        st.rerun()
    except Exception as exc:
        st.session_state.connection_error = str(exc)


def latest_dashboard(dataset_id: str) -> DashboardSnapshot | None:
    saved = latest_analysis(dataset_id)
    dashboard = saved.get("dashboard") if isinstance(saved, dict) else None
    return snapshot_from_dict(dashboard) if isinstance(dashboard, dict) else None


def snapshot_from_dict(value: dict[str, Any]) -> DashboardSnapshot:
    from src.dashboard import DashboardMetric

    return DashboardSnapshot(
        title=str(value.get("title") or "Visão geral"),
        description=str(value.get("description") or ""),
        generated_at=str(value.get("generated_at") or ""),
        metrics=[DashboardMetric(**item) for item in value.get("metrics", []) if isinstance(item, dict)],
        charts=[DashboardChart(**item) for item in value.get("charts", []) if isinstance(item, dict)],
        insights=[str(item) for item in value.get("insights", [])],
        quality_alerts=[item for item in value.get("quality_alerts", []) if isinstance(item, dict)],
        sampled_rows=int(value.get("sampled_rows") or 0),
    )


def restore_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    restored: list[dict[str, Any]] = []
    for message in messages:
        item = dict(message)
        chart = item.get("chart")
        if isinstance(chart, dict):
            try:
                item["chart"] = DashboardChart(**chart)
            except TypeError:
                item.pop("chart", None)
        records = item.pop("data_records", None)
        if isinstance(records, list):
            item["data"] = pd.DataFrame(records)
        restored.append(item)
    return restored


def rehydrate_message_results(
    connected: ConnectedSource,
    messages: list[dict[str, Any]],
    max_rows: int,
) -> list[dict[str, Any]]:
    for message in messages:
        if message.get("role") != "assistant" or isinstance(message.get("data"), pd.DataFrame):
            continue
        sql = str(message.get("sql") or "").strip()
        if not sql:
            continue
        try:
            result = connected.source.execute(limit_sql(validate_read_only_sql(sql), max_rows))
        except Exception:
            continue
        message["data"] = result
        message["chart"] = infer_chart_spec(result, "Visualização da consulta")
    return messages


def run_automatic_analysis(connected: ConnectedSource) -> None:
    discovery = st.session_state.get("discovery_result")
    config = llm_config()
    if llm_ready(config):
        try:
            discovery = run_data_discovery(
                connected.source,
                connected.source.label,
                config,
                connected.dataset_id,
                force=bool(st.session_state.get("analysis_force")),
            )
            st.session_state.discovery_result = discovery
            st.session_state.discovery_error = None
        except Exception as exc:
            st.session_state.discovery_error = str(exc)
    else:
        cached_discovery = discovery.get("discovery") if isinstance(discovery, dict) else None
        cached_plan = cached_discovery.get("dashboard_plan") if isinstance(cached_discovery, dict) else None
        st.session_state.discovery_error = (
            None
            if isinstance(cached_plan, dict) and cached_plan.get("kpis") and cached_plan.get("charts")
            else "Configure a IA nas opções avançadas para adicionar interpretação semântica."
        )
    st.session_state.dashboard = build_auto_dashboard(connected.source, discovery)
    save_analysis(connected.dataset_id, current_analysis_payload())
    st.session_state.analysis_pending = False
    st.session_state.analysis_force = False


def conversation_context(messages: list[dict[str, Any]], limit: int = 6) -> str:
    lines: list[str] = []
    for message in messages[-limit:]:
        role = "Usuário" if message.get("role") == "user" else "Assistente"
        content = str(message.get("content") or "")[:1200]
        lines.append(f"{role}: {content}")
    return "\n".join(lines)


def answer_question(connected: ConnectedSource, question: str) -> dict[str, Any]:
    try:
        history = conversation_context(st.session_state.messages)
        sql, rationale = generate_sql(llm_config(), question, connected.schema_context, history)
        executable = limit_sql(sql, int(st.session_state.settings.get("max_rows") or 500))
        result = connected.source.execute(executable)
        answer = explain_result(llm_config(), question, sql, result)
        chart = infer_chart_spec(result, question)
        return {
            "role": "assistant",
            "content": answer,
            "sql": sql,
            "rationale": rationale,
            "data": result,
            "chart": chart,
        }
    except Exception as exc:
        return {"role": "assistant", "content": f"Não consegui responder: {exc}"}


def current_analysis_payload() -> dict[str, Any]:
    dashboard = st.session_state.get("dashboard")
    discovery = st.session_state.get("discovery_result")
    return {
        "dashboard": dashboard.to_dict() if isinstance(dashboard, DashboardSnapshot) else {},
        "discovery": discovery,
        "messages": serializable_messages(st.session_state.get("messages", [])),
    }


def serializable_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for message in messages:
        item = {
            "role": message.get("role"),
            "content": message.get("content"),
            "turn_id": message.get("turn_id"),
        }
        if message.get("sql"):
            item["sql"] = message["sql"]
        chart = message.get("chart")
        if isinstance(chart, DashboardChart):
            item["chart"] = chart.__dict__
        data = message.get("data")
        if isinstance(data, pd.DataFrame):
            item["data_records"] = data.where(pd.notnull(data), None).to_dict(orient="records")
        result.append(item)
    return result


def save_uploads(files: list[Any]) -> str:
    directory = Path(".data_oracle") / "uploads"
    directory.mkdir(parents=True, exist_ok=True)
    for uploaded in files:
        name = re.sub(r"[^A-Za-z0-9._-]", "_", Path(uploaded.name).name)
        (directory / name).write_bytes(uploaded.getbuffer())
    return str(directory if len(files) > 1 else directory / re.sub(r"[^A-Za-z0-9._-]", "_", Path(files[0].name).name))


def render_header(connected: ConnectedSource | None) -> None:
    badge = "Pronto para começar" if connected is None else "Dados conectados"
    source = "" if connected is None else f'<span class="source-badge">● {html.escape(connected.source.label)}</span>'
    subtitle = (
        "Conecte seus dados. O Oracle identifica o contexto, calcula indicadores, cria gráficos e responde às suas perguntas."
        if connected is None
        else "Sua visão automática está pronta. Explore os indicadores ou converse com os dados em linguagem natural."
    )
    st.markdown(
        f'<div class="hero"><span class="eyebrow"><i></i>{badge}</span><h1 translate="no">Data Oracle</h1><p>{subtitle}</p>{source}</div>',
        unsafe_allow_html=True,
    )


def render_sidebar() -> None:
    with st.sidebar:
        st.markdown('<div class="brand"><span class="brand-mark">✦</span><span><div class="brand-name" translate="no">Data Oracle</div><div class="brand-sub">Copiloto de dados</div></span></div>', unsafe_allow_html=True)
        connected: ConnectedSource | None = st.session_state.get("connected_source")
        if connected:
            st.success("Fonte conectada")
            st.caption(connected.source.label)
            if st.button("Trocar fonte", use_container_width=True):
                close_current_source()
                st.session_state.connected_source = None
                st.session_state.dashboard = None
                st.session_state.messages = []
                st.session_state.pinned_indicators = []
                st.rerun()
            st.divider()
            st.markdown("#### Copiloto")
            st.caption("Faça perguntas na área principal. O contexto da conversa é preservado.")
        else:
            st.markdown("#### Conectar dados")
            uploads = st.file_uploader(
                "Arraste arquivos ou selecione no computador",
                accept_multiple_files=True,
                type=["csv", "tsv", "txt", "parquet", "json", "jsonl", "xlsx", "xls", "sqlite", "sqlite3", "db"],
            )
            if uploads and st.button("Analisar arquivos", type="primary", use_container_width=True):
                queue_connection(save_uploads(uploads))
            st.caption("ou")
            path = st.text_input(
                "Pasta ou arquivo local",
                value=str(st.session_state.settings.get("data_path") or ""),
                placeholder=r"C:\dados\vendas.csv",
            )
            if st.button("Conectar caminho", use_container_width=True):
                queue_connection(path)
            error = st.session_state.get("connection_error")
            if error:
                st.error(error)

        with st.expander("Opções avançadas", expanded=False):
            settings = st.session_state.settings
            providers = ["OpenAI", "Ollama"]
            provider = st.selectbox("Provedor de IA", providers, index=providers.index(str(settings.get("provider") or "OpenAI")))
            models = settings.get("model_by_provider") or {}
            model = st.text_input("Modelo", value=str(models.get(provider) or ("gpt-5.5" if provider == "OpenAI" else "llama3.1")))
            if provider == "OpenAI":
                st.text_input(
                    "Chave da OpenAI",
                    key="openai_key",
                    type="password",
                    help="Pode ser salva somente neste dispositivo. O arquivo local fica fora do Git.",
                )
                if os.getenv("OPENAI_API_KEY"):
                    st.caption("✓ Chave carregada da variável OPENAI_API_KEY.")
                else:
                    key_actions = st.columns(2)
                    if key_actions[0].button("Salvar neste dispositivo", use_container_width=True):
                        try:
                            save_openai_api_key(str(st.session_state.get("openai_key") or ""))
                            st.success("Chave salva neste dispositivo.")
                        except ValueError as exc:
                            st.error(str(exc))
                    key_actions[1].button(
                        "Remover chave salva",
                        use_container_width=True,
                        on_click=clear_saved_openai_key,
                    )
                    api_key_notice = st.session_state.pop("api_key_notice", None)
                    if api_key_notice:
                        st.success(api_key_notice)
            else:
                settings["ollama_url"] = st.text_input("URL do Ollama", value=str(settings.get("ollama_url") or "http://localhost:11434"))
            settings["max_rows"] = st.slider("Máximo de linhas por resposta", 50, 10_000, int(settings.get("max_rows") or 500), 50)
            settings["provider"] = provider
            models[provider] = model
            settings["model_by_provider"] = models
            save_settings(settings)
            st.divider()
            remote_url = st.text_input(
                "PostgreSQL ou MySQL",
                type="password",
                placeholder="postgresql://usuario:senha@host:5432/base",
                help="A credencial é usada somente nesta sessão e não é persistida.",
            )
            if st.button("Conectar banco remoto", use_container_width=True):
                queue_connection(remote_url)


def render_chart(chart: DashboardChart, key: str) -> None:
    frame = pd.DataFrame(chart.data)
    if frame.empty or chart.x not in frame or chart.y not in frame:
        st.info("Sem dados suficientes para este gráfico.")
        return
    if chart.kind == "line":
        figure = px.line(frame, x=chart.x, y=chart.y, markers=True)
    elif chart.kind == "scatter":
        figure = px.scatter(frame, x=chart.x, y=chart.y)
    else:
        figure = px.bar(frame, x=chart.x, y=chart.y)
    figure.update_layout(
        height=330,
        margin=dict(l=12, r=12, t=12, b=12),
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font=dict(family="DM Sans", color="#526b80"),
        xaxis=dict(gridcolor="#edf2f6"),
        yaxis=dict(gridcolor="#edf2f6"),
        showlegend=False,
    )
    st.plotly_chart(figure, use_container_width=True, key=key, config={"displaylogo": False})


def add_query_to_dashboard(connected: ConnectedSource, indicator: dict[str, Any]) -> None:
    save_pinned_indicator(connected.dataset_id, indicator)
    st.session_state.pinned_indicators = load_pinned_indicators(connected.dataset_id)
    st.toast("Indicador adicionado ao painel")


def remove_dashboard_indicator(connected: ConnectedSource, indicator_id: str) -> None:
    remove_pinned_indicator(connected.dataset_id, indicator_id)
    st.session_state.pinned_indicators = load_pinned_indicators(connected.dataset_id)
    st.toast("Indicador removido do painel")


def render_pinned_indicators(connected: ConnectedSource) -> None:
    indicators = st.session_state.get("pinned_indicators", [])
    if not indicators:
        return
    st.markdown("### Indicadores adicionados pelo chat")
    metric_items = [item for item in indicators if item.get("type") == "metric"]
    chart_items = [item for item in indicators if item.get("type") == "chart"]
    if metric_items:
        columns = st.columns(min(3, len(metric_items)))
        for index, item in enumerate(metric_items):
            with columns[index % len(columns)].container(border=True):
                st.metric(
                    str(item.get("title") or "Indicador do chat"),
                    str(item.get("value") or "—"),
                    help=str(item.get("detail") or "Resultado da conversa."),
                )
                st.caption("✓ Verificado por consulta somente leitura")
                st.button(
                    "Remover do painel",
                    key=f"remove_pin_metric_{item.get('id')}",
                    icon=":material/keep_off:",
                    on_click=remove_dashboard_indicator,
                    args=(connected, str(item.get("id"))),
                )
    for index, item in enumerate(chart_items):
        chart_value = item.get("chart")
        if not isinstance(chart_value, dict):
            continue
        try:
            chart = DashboardChart(**chart_value)
        except TypeError:
            continue
        with st.container(border=True):
            st.markdown(f"#### {item.get('title') or chart.title}")
            render_chart(chart, f"pinned_chart_{item.get('id')}_{index}")
            st.caption("✓ Verificado por consulta somente leitura")
            st.button(
                "Remover do painel",
                key=f"remove_pin_chart_{item.get('id')}",
                icon=":material/keep_off:",
                on_click=remove_dashboard_indicator,
                args=(connected, str(item.get("id"))),
            )


def render_dashboard(snapshot: DashboardSnapshot, connected: ConnectedSource) -> None:
    st.markdown(f"## {snapshot.title}")
    st.write(snapshot.description)
    favorites = st.session_state.get("favorite_metrics", [])
    ordered = sorted(snapshot.metrics, key=lambda item: item.label not in favorites)
    columns = st.columns(min(3, max(1, len(ordered))))
    for index, metric in enumerate(ordered):
        columns[index % len(columns)].metric(metric.label, metric.value, help=metric.detail)
    st.caption(
        "✓ KPIs calculados diretamente nas tabelas completas. Use o ícone de ajuda para conferir a agregação e a coluna de origem."
    )

    render_pinned_indicators(connected)

    with st.expander("Personalizar indicadores favoritos"):
        selected = st.multiselect(
            "Indicadores que devem aparecer primeiro",
            [metric.label for metric in snapshot.metrics],
            default=[item for item in favorites if item in {metric.label for metric in snapshot.metrics}],
        )
        if selected != favorites:
            st.session_state.favorite_metrics = selected
            save_favorites(connected.dataset_id, selected)

    if snapshot.charts:
        st.markdown("### O que os dados mostram")
        chart_columns = st.columns(2)
        for index, chart in enumerate(snapshot.charts):
            with chart_columns[index % 2].container(border=True):
                st.markdown(f"#### {chart.title}")
                render_chart(chart, f"dashboard_chart_{index}")
                st.caption(chart.insight)
                st.caption(f"Fonte: {chart.source}")

    st.markdown("### Principais descobertas")
    for insight in snapshot.insights:
        st.markdown(f"- {insight}")

    with st.expander(f"Qualidade dos dados · {len(snapshot.quality_alerts)} alerta(s)"):
        if not snapshot.quality_alerts:
            st.success("Nenhum problema relevante foi encontrado na amostra analisada.")
        for alert in snapshot.quality_alerts:
            with st.container(border=True):
                st.markdown(f"**{alert.get('title')}** · severidade {alert.get('severity')}")
                st.write(alert.get("description"))
                st.caption(f"Como verificamos: {alert.get('method')} Fonte: {alert.get('source')}.")


def suggested_questions() -> list[str]:
    result = st.session_state.get("discovery_result")
    if not isinstance(result, dict):
        return ["Quais são os principais números desta base?", "Existe algum padrão ou concentração importante?"]
    discovery = result.get("discovery")
    items = discovery.get("suggested_questions", []) if isinstance(discovery, dict) else []
    questions: list[str] = []
    for item in items:
        question = item.get("question") if isinstance(item, dict) else item
        if str(question).strip():
            questions.append(str(question).strip())
    return questions[:4]


def semantic_dashboard_ready() -> bool:
    result = st.session_state.get("discovery_result")
    discovery = result.get("discovery") if isinstance(result, dict) else None
    plan = discovery.get("dashboard_plan") if isinstance(discovery, dict) else None
    return bool(
        isinstance(plan, dict)
        and isinstance(plan.get("kpis"), list)
        and isinstance(plan.get("charts"), list)
        and plan.get("kpis")
        and plan.get("charts")
    )


def delete_query(connected: ConnectedSource, assistant_index: int) -> None:
    messages = st.session_state.messages
    if assistant_index < 0 or assistant_index >= len(messages):
        return
    indexes = [assistant_index]
    if assistant_index > 0 and messages[assistant_index - 1].get("role") == "user":
        indexes.insert(0, assistant_index - 1)
    contents = {str(messages[index].get("content") or "") for index in indexes}
    st.session_state.messages = [
        message for index, message in enumerate(messages) if index not in indexes
    ]
    purge_saved_messages(connected.dataset_id, contents)
    save_analysis(connected.dataset_id, current_analysis_payload())
    st.toast("Consulta excluída")


def clear_conversation(connected: ConnectedSource) -> None:
    st.session_state.messages = []
    purge_saved_messages(connected.dataset_id)
    save_analysis(connected.dataset_id, current_analysis_payload())
    st.toast("Conversa limpa")


def render_message(connected: ConnectedSource, message: dict[str, Any], index: int) -> None:
    with st.chat_message(str(message.get("role") or "assistant")):
        st.markdown(str(message.get("content") or ""))
        chart = message.get("chart")
        if isinstance(chart, DashboardChart):
            render_chart(chart, f"chat_chart_{index}")
            if chart.insight:
                st.caption(chart.insight)
        data = message.get("data")
        if isinstance(data, pd.DataFrame):
            with st.expander("Ver dados da resposta"):
                st.dataframe(data, use_container_width=True, hide_index=True)
        if message.get("sql"):
            with st.expander("Ver detalhes técnicos"):
                if message.get("rationale"):
                    st.caption(str(message["rationale"]))
                st.code(str(message["sql"]), language="sql")
        if message.get("role") == "assistant":
            question = (
                str(st.session_state.messages[index - 1].get("content") or "")
                if index > 0 and st.session_state.messages[index - 1].get("role") == "user"
                else "Indicador do chat"
            )
            data = message.get("data")
            preview = (
                query_result_to_pin(
                    question,
                    data,
                    str(message.get("sql") or ""),
                    str(message.get("turn_id") or ""),
                )
                if isinstance(data, pd.DataFrame)
                else None
            )
            if preview:
                pinned_ids = {str(item.get("id")) for item in st.session_state.get("pinned_indicators", [])}
                already_pinned = str(preview.get("id")) in pinned_ids
                st.button(
                    "Adicionado ao painel" if already_pinned else "Adicionar ao painel",
                    key=f"pin_query_{index}",
                    icon=":material/keep:" if already_pinned else ":material/add_chart:",
                    disabled=already_pinned,
                    on_click=add_query_to_dashboard,
                    args=(connected, preview),
                    help="Transforma o resultado desta consulta em um indicador do painel principal.",
                )
            st.button(
                "Excluir consulta",
                key=f"delete_query_{index}",
                icon=":material/delete_outline:",
                on_click=delete_query,
                args=(connected, index),
                help="Remove esta pergunta e a respectiva resposta.",
            )


def ask(connected: ConnectedSource, question: str) -> None:
    if not question.strip():
        return
    turn_id = uuid4().hex
    st.session_state.messages.append({"role": "user", "content": question.strip(), "turn_id": turn_id})
    with st.spinner("Consultando e preparando a melhor visualização..."):
        response = answer_question(connected, question.strip())
    response["turn_id"] = turn_id
    st.session_state.messages.append(response)
    save_analysis(connected.dataset_id, current_analysis_payload())
    st.rerun()


def render_copilot(connected: ConnectedSource) -> None:
    header, actions = st.columns([3, 1])
    header.markdown("## Converse com seus dados")
    if st.session_state.messages:
        actions.button(
            "Limpar conversa",
            icon=":material/delete_sweep:",
            use_container_width=True,
            on_click=clear_conversation,
            args=(connected,),
        )
    st.caption("Pergunte como falaria com uma pessoa. Perguntas de acompanhamento usam o contexto anterior.")
    if not llm_ready(llm_config()):
        st.info("Configure a IA em Opções avançadas para habilitar a conversa.")
    if not st.session_state.messages:
        st.markdown("**Sugestões para começar**")
        for index, question in enumerate(suggested_questions()):
            if st.button(question, key=f"suggestion_{index}", use_container_width=True, disabled=not llm_ready(llm_config())):
                ask(connected, question)
    for index, message in enumerate(st.session_state.messages):
        render_message(connected, message, index)
    if llm_ready(llm_config()):
        with st.form("copilot_form", clear_on_submit=True):
            question = st.text_area("Sua pergunta", placeholder="Ex.: Como as vendas evoluíram nos últimos meses?", height=90)
            submitted = st.form_submit_button("Perguntar", type="primary", use_container_width=True)
        if submitted:
            ask(connected, question)


def render_exports(connected: ConnectedSource) -> None:
    payload = current_analysis_payload()
    left, middle, right = st.columns(3)
    if left.button("Salvar análise", use_container_width=True):
        path = save_analysis(connected.dataset_id, payload)
        st.toast(f"Análise salva em {path.name}")
    middle.download_button(
        "Baixar relatório HTML",
        build_html_report(payload).encode("utf-8"),
        file_name="data-oracle-relatorio.html",
        mime="text/html",
        use_container_width=True,
    )
    right.download_button(
        "Baixar análise JSON",
        json.dumps(payload, ensure_ascii=False, indent=2, default=str).encode("utf-8"),
        file_name="data-oracle-analise.json",
        mime="application/json",
        use_container_width=True,
    )


def render_advanced(connected: ConnectedSource) -> None:
    source = connected.source
    tables = source.list_tables()
    with st.expander("Dados e detalhes avançados"):
        schema_tab, sql_tab, export_tab = st.tabs(["Tabelas", "SQL manual", "Salvar e exportar"])
        with schema_tab:
            table = st.selectbox("Tabela", tables)
            info = source.get_table_info(table)
            st.caption(f"{info.row_count or 0:,} registros · {len(info.columns)} colunas".replace(",", "."))
            st.dataframe(pd.DataFrame([{"Coluna": column.name, "Tipo": column.type} for column in info.columns]), use_container_width=True, hide_index=True)
            st.dataframe(info.sample, use_container_width=True, hide_index=True)
        with sql_tab:
            sql = st.text_area("Consulta somente leitura", placeholder="SELECT * FROM tabela LIMIT 10", height=130)
            if st.button("Executar consulta", use_container_width=True):
                try:
                    result = source.execute(limit_sql(validate_read_only_sql(sql), int(st.session_state.settings.get("max_rows") or 500)))
                    st.dataframe(result, use_container_width=True, hide_index=True)
                except Exception as exc:
                    st.error(str(exc))
        with export_tab:
            st.write("Salve uma versão local da análise ou compartilhe um relatório sem depender da aplicação.")
            render_exports(connected)


init_state()
render_sidebar()
connected: ConnectedSource | None = st.session_state.get("connected_source")
render_header(connected)

if connected is None:
    st.markdown(
        '<div class="empty"><strong>Comece apontando para uma base</strong><span>Arraste arquivos na lateral ou conecte uma pasta, PostgreSQL ou MySQL.</span></div>',
        unsafe_allow_html=True,
    )
    steps = st.columns(3)
    for column, number, title, text in zip(
        steps,
        ("1", "2", "3"),
        ("Conecte", "Veja o essencial", "Pergunte"),
        ("Arquivos, pastas ou banco remoto.", "KPIs e gráficos surgem automaticamente.", "Converse em linguagem natural."),
    ):
        column.markdown(f'<div class="step"><b>{number}</b><span><strong>{title}</strong><br>{text}</span></div>', unsafe_allow_html=True)
    st.stop()

if st.session_state.get("analysis_pending"):
    with st.status("Preparando sua visão automática", expanded=True) as status:
        st.write("Lendo tabelas e identificando tipos de informação...")
        st.write("Calculando indicadores e criando gráficos...")
        run_automatic_analysis(connected)
        status_label = "Análise semântica concluída" if semantic_dashboard_ready() else "Visão preliminar concluída"
        status.update(label=status_label, state="complete", expanded=False)

dashboard: DashboardSnapshot | None = st.session_state.get("dashboard")
if dashboard is None:
    st.session_state.analysis_pending = True
    st.rerun()

main, copilot = st.columns([1.8, 1], gap="large")
with main:
    if not semantic_dashboard_ready():
        st.warning(
            "Visão preliminar: estes indicadores foram selecionados localmente. "
            "Configure a IA em Opções avançadas e clique em Atualizar análise para gerar uma curadoria semântica específica para esta base."
        )
    render_dashboard(dashboard, connected)
    if st.session_state.get("discovery_error"):
        with st.expander("Interpretação da IA não concluída"):
            st.caption(str(st.session_state.discovery_error))
            st.write("Os indicadores e gráficos locais continuam disponíveis normalmente.")
    analysis_button = "Atualizar análise" if semantic_dashboard_ready() else "Gerar análise com IA"
    if st.button(analysis_button, use_container_width=True):
        st.session_state.analysis_pending = True
        st.session_state.analysis_force = True
        st.rerun()
with copilot:
    render_copilot(connected)

render_advanced(connected)
