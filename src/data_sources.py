from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import duckdb
import pandas as pd


SUPPORTED_FILE_EXTENSIONS = {
    ".csv",
    ".tsv",
    ".txt",
    ".parquet",
    ".json",
    ".jsonl",
    ".ndjson",
    ".xlsx",
    ".xls",
    ".xlsm",
    ".xlsb",
    ".ods",
    ".odf",
    ".odt",
    ".feather",
    ".orc",
    ".pkl",
    ".pickle",
    ".html",
    ".htm",
    ".xml",
    ".dta",
    ".sas7bdat",
    ".xpt",
    ".sav",
    ".zsav",
    ".h5",
    ".hdf",
    ".hdf5",
}
SQLITE_EXTENSIONS = {".db", ".sqlite", ".sqlite3"}
REMOTE_SCHEMES = ("postgresql://", "postgresql+psycopg2://", "mysql://", "mysql+pymysql://")


def normalize_table_name(name: str) -> str:
    normalized = re.sub(r"\W+", "_", name.strip().lower()).strip("_")
    if not normalized:
        normalized = "table"
    if normalized[0].isdigit():
        normalized = f"t_{normalized}"
    return normalized[:60]


@dataclass(frozen=True)
class ColumnInfo:
    name: str
    type: str


@dataclass(frozen=True)
class TableInfo:
    name: str
    columns: list[ColumnInfo]
    row_count: int | None
    sample: pd.DataFrame


class DataSource(Protocol):
    label: str

    def list_tables(self) -> list[str]:
        ...

    def get_table_info(self, table: str, sample_rows: int = 5) -> TableInfo:
        ...

    def execute(self, sql: str) -> pd.DataFrame:
        ...

    def close(self) -> None:
        ...


class SQLiteDataSource:
    def __init__(self, path: Path):
        self.path = path
        self.load_warnings: list[str] = []
        uri = f"file:{path.as_posix()}?mode=ro"
        self.connection = sqlite3.connect(uri, uri=True, check_same_thread=False)
        self.label = f"SQLite: {path.name}"

    def list_tables(self) -> list[str]:
        query = """
            SELECT name
            FROM sqlite_master
            WHERE type IN ('table', 'view') AND name NOT LIKE 'sqlite_%'
            ORDER BY name
        """
        return [row[0] for row in self.connection.execute(query).fetchall()]

    def get_table_info(self, table: str, sample_rows: int = 5) -> TableInfo:
        quoted = quote_identifier(table)
        columns_df = pd.read_sql_query(f"PRAGMA table_info({quoted})", self.connection)
        columns = [
            ColumnInfo(str(row["name"]), str(row["type"] or "UNKNOWN"))
            for _, row in columns_df.iterrows()
        ]
        row_count = int(self.connection.execute(f"SELECT COUNT(*) FROM {quoted}").fetchone()[0])
        sample = pd.read_sql_query(f"SELECT * FROM {quoted} LIMIT {int(sample_rows)}", self.connection)
        return TableInfo(table, columns, row_count, sample)

    def execute(self, sql: str) -> pd.DataFrame:
        return pd.read_sql_query(sql, self.connection)

    def close(self) -> None:
        self.connection.close()


class DuckDBDataSource:
    def __init__(self, path: Path):
        self.path = path
        self.connection = duckdb.connect(database=":memory:")
        self.label = f"Arquivos: {path.name}"
        self._tables: list[str] = []
        self.load_warnings: list[str] = []
        try:
            self._load_path(path)
        except Exception:
            self.connection.close()
            raise

    def _load_path(self, path: Path) -> None:
        files = [path] if path.is_file() else sorted(
            item
            for item in path.rglob("*")
            if item.is_file() and item.suffix.lower() in SUPPORTED_FILE_EXTENSIONS
        )
        if not files:
            raise ValueError("Nenhum arquivo suportado foi encontrado nesse caminho.")

        used_names: set[str] = set()
        for file_path in files:
            try:
                loaded = self._load_file(file_path, used_names)
            except Exception as exc:
                relative_path = file_path.name if path.is_file() else str(file_path.relative_to(path))
                self.load_warnings.append(f"{relative_path}: {exc}")
                continue
            self._tables.extend(loaded)

        if not self._tables:
            details = "\n".join(f"- {warning}" for warning in self.load_warnings)
            raise ValueError(f"Nenhuma tabela pôde ser carregada.\n{details}")

    def _unique_table_name(self, base_name: str, used_names: set[str]) -> str:
        table = normalize_table_name(base_name)
        candidate = table
        suffix = 2
        while candidate in used_names:
            candidate = f"{table}_{suffix}"
            suffix += 1
        used_names.add(candidate)
        return candidate

    def _load_file(self, file_path: Path, used_names: set[str]) -> list[str]:
        if file_path.stat().st_size == 0:
            raise ValueError("Arquivo vazio.")
        suffix = file_path.suffix.lower()
        loaded: list[str] = []

        if suffix in {".csv", ".tsv", ".txt"}:
            table = self._unique_table_name(file_path.stem, used_names)
            if suffix == ".tsv":
                self.connection.execute(
                    f"CREATE TABLE {quote_identifier(table)} AS SELECT * FROM read_csv_auto(?, delim=?);",
                    [str(file_path), "\t"],
                )
            else:
                self.connection.execute(
                    f"CREATE TABLE {quote_identifier(table)} AS SELECT * FROM read_csv_auto(?);",
                    [str(file_path)],
                )
            return [table]

        if suffix == ".parquet":
            table = self._unique_table_name(file_path.stem, used_names)
            self.connection.execute(
                f"CREATE TABLE {quote_identifier(table)} AS SELECT * FROM read_parquet(?);",
                [str(file_path)],
            )
            return [table]

        if suffix in {".json", ".jsonl", ".ndjson"}:
            table = self._unique_table_name(file_path.stem, used_names)
            self.connection.execute(
                f"CREATE TABLE {quote_identifier(table)} AS SELECT * FROM read_json_auto(?);",
                [str(file_path)],
            )
            return [table]

        if suffix in SUPPORTED_FILE_EXTENSIONS:
            for frame_name, frame in read_pandas_tables(file_path):
                table = self._unique_table_name(frame_name, used_names)
                frame = normalize_dataframe_columns(frame)
                registered = f"df_{table}"
                self.connection.register(registered, frame)
                try:
                    self.connection.execute(
                        f"CREATE TABLE {quote_identifier(table)} AS SELECT * FROM {quote_identifier(registered)};"
                    )
                finally:
                    self.connection.unregister(registered)
                loaded.append(table)
            return loaded

        raise ValueError(f"Formato nao suportado: {file_path.suffix}")

    def list_tables(self) -> list[str]:
        return list(self._tables)

    def get_table_info(self, table: str, sample_rows: int = 5) -> TableInfo:
        quoted = quote_identifier(table)
        columns_rows = self.connection.execute(f"DESCRIBE {quoted}").fetchall()
        columns = [ColumnInfo(str(row[0]), str(row[1])) for row in columns_rows]
        row_count = int(self.connection.execute(f"SELECT COUNT(*) FROM {quoted}").fetchone()[0])
        sample = self.connection.execute(f"SELECT * FROM {quoted} LIMIT {int(sample_rows)}").df()
        return TableInfo(table, columns, row_count, sample)

    def execute(self, sql: str) -> pd.DataFrame:
        return self.connection.execute(sql).df()

    def close(self) -> None:
        self.connection.close()


class SQLAlchemyDataSource:
    """Read-only façade for PostgreSQL, MySQL and SQL Server connections."""

    def __init__(self, url: str):
        try:
            from sqlalchemy import create_engine, inspect, text
        except ImportError as exc:
            raise RuntimeError(
                "Instale SQLAlchemy e o driver do banco para usar conexões remotas."
            ) from exc

        connect_args: dict[str, object] = {}
        if url.startswith("postgresql"):
            connect_args["options"] = "-c default_transaction_read_only=on"
        self.engine = create_engine(url, connect_args=connect_args, pool_pre_ping=True)
        self._inspect = inspect
        self._text = text
        self.load_warnings: list[str] = []
        self._tables = self._load_tables()
        self.label = f"Banco remoto: {self.engine.url.get_backend_name()}"

    def _load_tables(self) -> list[str]:
        inspector = self._inspect(self.engine)
        tables = inspector.get_table_names()
        views = inspector.get_view_names()
        return sorted(set(tables + views))

    def list_tables(self) -> list[str]:
        return list(self._tables)

    def get_table_info(self, table: str, sample_rows: int = 5) -> TableInfo:
        if table not in self._tables:
            raise ValueError("Tabela não encontrada.")
        inspector = self._inspect(self.engine)
        columns = [
            ColumnInfo(str(column["name"]), str(column["type"]))
            for column in inspector.get_columns(table)
        ]
        quoted = self.engine.dialect.identifier_preparer.quote(table)
        with self.engine.connect() as connection:
            transaction = connection.begin()
            try:
                count = connection.execute(self._text(f"SELECT COUNT(*) FROM {quoted}")).scalar_one()
                sample = pd.read_sql_query(
                    self._text(f"SELECT * FROM {quoted} LIMIT {int(sample_rows)}"), connection
                )
            finally:
                transaction.rollback()
        return TableInfo(table, columns, int(count), sample)

    def execute(self, sql: str) -> pd.DataFrame:
        from src.sql_safety import validate_read_only_sql

        safe_sql = validate_read_only_sql(sql)
        if self.engine.url.get_backend_name() == "mysql":
            safe_sql = re.sub(r'"([^"\r\n]+)"', r'`\1`', safe_sql)
        with self.engine.connect() as connection:
            transaction = connection.begin()
            try:
                return pd.read_sql_query(self._text(safe_sql), connection)
            finally:
                transaction.rollback()

    def close(self) -> None:
        self.engine.dispose()


def quote_identifier(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


def normalize_dataframe_columns(frame: pd.DataFrame) -> pd.DataFrame:
    normalized = frame.copy()
    used: dict[str, int] = {}
    columns: list[str] = []
    for index, column in enumerate(normalized.columns):
        if isinstance(column, tuple):
            name = "_".join(str(part) for part in column if str(part) != "")
        else:
            name = str(column)
        name = name.strip() or f"coluna_{index + 1}"
        count = used.get(name, 0)
        used[name] = count + 1
        if count:
            name = f"{name}_{count + 1}"
        columns.append(name)
    normalized.columns = columns
    return normalized


def read_pandas_tables(file_path: Path) -> list[tuple[str, pd.DataFrame]]:
    suffix = file_path.suffix.lower()
    try:
        if suffix in {".xlsx", ".xls", ".xlsm", ".xlsb", ".ods", ".odf", ".odt"}:
            return frames_from_pandas_result(pd.read_excel(file_path, sheet_name=None), file_path.stem)
        if suffix == ".feather":
            return frames_from_pandas_result(pd.read_feather(file_path), file_path.stem)
        if suffix == ".orc":
            return frames_from_pandas_result(pd.read_orc(file_path), file_path.stem)
        if suffix in {".pkl", ".pickle"}:
            return frames_from_pandas_result(pd.read_pickle(file_path), file_path.stem)
        if suffix in {".html", ".htm"}:
            return frames_from_pandas_result(pd.read_html(file_path), file_path.stem)
        if suffix == ".xml":
            return frames_from_pandas_result(pd.read_xml(file_path), file_path.stem)
        if suffix == ".dta":
            return frames_from_pandas_result(pd.read_stata(file_path), file_path.stem)
        if suffix in {".sas7bdat", ".xpt"}:
            return frames_from_pandas_result(pd.read_sas(file_path), file_path.stem)
        if suffix in {".sav", ".zsav"}:
            return frames_from_pandas_result(pd.read_spss(file_path), file_path.stem)
        if suffix in {".h5", ".hdf", ".hdf5"}:
            return read_hdf_tables(file_path)
    except ImportError as exc:
        raise ValueError(
            f"O Pandas reconhece arquivos {suffix}, mas falta uma dependencia opcional para ler este formato: {exc}"
        ) from exc
    except Exception as exc:
        raise ValueError(f"Nao foi possivel ler {file_path.name} com Pandas: {exc}") from exc

    raise ValueError(f"Formato nao suportado: {file_path.suffix}")


def read_hdf_tables(file_path: Path) -> list[tuple[str, pd.DataFrame]]:
    frames: list[tuple[str, pd.DataFrame]] = []
    with pd.HDFStore(file_path) as store:
        for key in store.keys():
            frame = pd.read_hdf(file_path, key=key)
            if isinstance(frame, pd.Series):
                frame = frame.to_frame()
            if isinstance(frame, pd.DataFrame):
                frames.append((f"{file_path.stem}_{key.strip('/').replace('/', '_')}", frame))
    if not frames:
        raise ValueError("Nenhuma tabela foi encontrada no arquivo HDF.")
    return frames


def frames_from_pandas_result(result: object, base_name: str) -> list[tuple[str, pd.DataFrame]]:
    if isinstance(result, pd.Series):
        return [(base_name, result.to_frame())]
    if isinstance(result, pd.DataFrame):
        return [(base_name, result)]
    if isinstance(result, dict):
        frames = [
            (f"{base_name}_{name}", frame)
            for name, frame in result.items()
            if isinstance(frame, pd.DataFrame)
        ]
    elif isinstance(result, list):
        frames = [
            (f"{base_name}_{index + 1}", frame)
            for index, frame in enumerate(result)
            if isinstance(frame, pd.DataFrame)
        ]
    else:
        frames = []
    if not frames:
        raise ValueError("O arquivo foi lido pelo Pandas, mas nao retornou tabelas.")
    return frames


def open_data_source(raw_path: str) -> DataSource:
    if raw_path.strip().lower().startswith(REMOTE_SCHEMES):
        return SQLAlchemyDataSource(raw_path.strip())
    path = Path(raw_path).expanduser().resolve()
    if not path.exists():
        raise FileNotFoundError(f"Caminho nao encontrado: {path}")
    if path.is_file() and path.suffix.lower() in SQLITE_EXTENSIONS:
        return SQLiteDataSource(path)
    if path.is_file() and path.suffix.lower() in SUPPORTED_FILE_EXTENSIONS:
        return DuckDBDataSource(path)
    if path.is_dir():
        return DuckDBDataSource(path)
    extensions = ", ".join(sorted(SUPPORTED_FILE_EXTENSIONS | SQLITE_EXTENSIONS))
    raise ValueError(f"Use um SQLite, arquivo tabular suportado ou pasta com arquivos suportados. Extensoes: {extensions}.")


def build_schema_context(source: DataSource, sample_rows: int = 5) -> str:
    sections: list[str] = []
    table_columns: dict[str, set[str]] = {}
    for table in source.list_tables():
        info = source.get_table_info(table, sample_rows=sample_rows)
        columns = ", ".join(f"{column.name} {column.type}" for column in info.columns)
        table_columns[table] = {column.name for column in info.columns}
        sections.append(f"Tabela: {info.name}\nLinhas: {info.row_count}\nColunas: {columns}")
        if not info.sample.empty:
            sections.append("Amostra:\n" + info.sample.to_markdown(index=False))
    relationships = infer_relationships(table_columns)
    if relationships:
        sections.append(
            "Relacionamentos sugeridos por colunas de chave com o mesmo nome "
            "(valide a cardinalidade antes de usar):\n- " + "\n- ".join(relationships)
        )
    return "\n\n".join(sections)


def infer_relationships(table_columns: dict[str, set[str]]) -> list[str]:
    """Infer likely joins without assuming that similarly shaped files should be merged."""
    relationships: list[str] = []
    tables = list(table_columns)
    key_suffixes = ("_id", "_key", "_code", "_codigo")
    for index, left_table in enumerate(tables):
        for right_table in tables[index + 1 :]:
            shared_keys = sorted(
                column
                for column in table_columns[left_table] & table_columns[right_table]
                if column.lower().endswith(key_suffixes)
            )
            for column in shared_keys:
                relationships.append(
                    f'{left_table}.{column} = {right_table}.{column}'
                )
    return relationships[:50]
