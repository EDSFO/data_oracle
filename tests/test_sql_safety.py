import pytest

from src.sql_safety import limit_sql, validate_read_only_sql


def test_allows_select_query():
    assert validate_read_only_sql("SELECT * FROM sales") == "SELECT * FROM sales"


def test_blocks_delete_query():
    with pytest.raises(ValueError):
        validate_read_only_sql("DELETE FROM sales")


def test_blocks_multiple_statements():
    with pytest.raises(ValueError):
        validate_read_only_sql("SELECT * FROM sales; DROP TABLE sales")


def test_wraps_query_with_limit():
    assert limit_sql("SELECT name FROM customers", 10).endswith("LIMIT 10")
