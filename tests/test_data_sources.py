from pathlib import Path

import pandas as pd
import pytest

from src.data_sources import build_schema_context, open_data_source
from src.eda import analyze_data_source


def test_open_csv_source(tmp_path: Path):
    path = tmp_path / "sales.csv"
    pd.DataFrame({"product": ["A", "B"], "amount": [10, 20]}).to_csv(path, index=False)

    source = open_data_source(str(path))
    try:
        assert source.list_tables() == ["sales"]
        result = source.execute("SELECT SUM(amount) AS total FROM sales")
        assert int(result.loc[0, "total"]) == 30
    finally:
        source.close()


def test_open_excel_source_with_multiple_sheets(tmp_path: Path):
    path = tmp_path / "finance.xlsx"
    with pd.ExcelWriter(path) as writer:
        pd.DataFrame({"region": ["Sul", "Norte"], "amount": [100, 200]}).to_excel(
            writer,
            sheet_name="Vendas",
            index=False,
        )
        pd.DataFrame({"category": ["A", "B"], "cost": [30, 40]}).to_excel(
            writer,
            sheet_name="Custos",
            index=False,
        )

    source = open_data_source(str(path))
    try:
        assert source.list_tables() == ["finance_vendas", "finance_custos"]
        result = source.execute("SELECT SUM(amount) AS total FROM finance_vendas")
        assert int(result.loc[0, "total"]) == 300
    finally:
        source.close()


def test_open_folder_with_multiple_csv_files(tmp_path: Path):
    pd.DataFrame({"customer_id": [1, 2], "name": ["Ana", "Bia"]}).to_csv(
        tmp_path / "customers.csv", index=False
    )
    pd.DataFrame({"order_id": [10, 11], "customer_id": [1, 2]}).to_csv(
        tmp_path / "orders.csv", index=False
    )

    source = open_data_source(str(tmp_path))
    try:
        assert source.list_tables() == ["customers", "orders"]
        result = source.execute(
            "SELECT COUNT(*) AS total FROM orders JOIN customers USING (customer_id)"
        )
        assert int(result.loc[0, "total"]) == 2
        context = build_schema_context(source)
        assert "customers.customer_id = orders.customer_id" in context
    finally:
        source.close()


def test_open_folder_recursively_and_report_invalid_files(tmp_path: Path):
    nested = tmp_path / "regional" / "south"
    nested.mkdir(parents=True)
    pd.DataFrame({"sale_id": [1], "amount": [50]}).to_csv(
        nested / "sales.csv", index=False
    )
    (tmp_path / "broken.csv").write_bytes(b"")

    source = open_data_source(str(tmp_path))
    try:
        assert source.list_tables() == ["sales"]
        assert len(source.load_warnings) == 1
        assert source.load_warnings[0].startswith("broken.csv:")
    finally:
        source.close()


def test_open_folder_fails_with_details_when_no_file_can_be_loaded(tmp_path: Path):
    (tmp_path / "broken.csv").write_bytes(b"")

    with pytest.raises(ValueError, match="Nenhuma tabela pôde ser carregada") as exc_info:
        open_data_source(str(tmp_path))

    assert "broken.csv" in str(exc_info.value)


def test_analyze_data_source_returns_insights(tmp_path: Path):
    path = tmp_path / "sales.csv"
    pd.DataFrame(
        {
            "date": ["2026-01-01", "2026-01-02", "2026-01-03"],
            "region": ["Sul", "Sul", "Norte"],
            "amount": [10, 20, 30],
        }
    ).to_csv(path, index=False)

    source = open_data_source(str(path))
    try:
        profiles = analyze_data_source(source)
        assert profiles[0].name == "sales"
        assert profiles[0].opportunities
    finally:
        source.close()
