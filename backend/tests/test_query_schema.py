"""query_schema: the example queries are split off the DDL and run only once."""
import query_schema


def test_split_keeps_ddl_and_examples_apart():
    ddl, examples = query_schema.split(query_schema.MIGRATION.read_text())
    assert "CREATE TABLE IF NOT EXISTS query_history" in ddl
    assert "INSERT INTO" not in ddl
    assert examples.startswith("INSERT INTO saved_queries")


def test_split_without_examples():
    assert query_schema.split("CREATE TABLE x (a int);") == ("CREATE TABLE x (a int);", "")
