import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError

from app.core.config import settings

# The same separate test database that conftest.py uses
engine = create_engine(settings.database_url.rsplit("/", 1)[0] + "/enersync_test")

ADD_ROW = (
    "INSERT INTO audit_logs (action_type, table_name, record_id) "
    "VALUES ('TEST', 'assets', 1) RETURNING log_id"
)
EDIT_ROW = "UPDATE audit_logs SET action_type = 'CHANGED' WHERE log_id = :id"
DELETE_ROW = "DELETE FROM audit_logs WHERE log_id = :id"


def test_the_database_allows_adding_an_audit_row():
    with engine.connect() as connection:
        assert connection.execute(text(ADD_ROW)).scalar_one() > 0


def test_the_database_refuses_to_edit_an_audit_row():
    with engine.connect() as connection:
        log_id = connection.execute(text(ADD_ROW)).scalar_one()
        with pytest.raises(DBAPIError, match="append-only"):
            connection.execute(text(EDIT_ROW), {"id": log_id})


def test_the_database_refuses_to_delete_an_audit_row():
    with engine.connect() as connection:
        log_id = connection.execute(text(ADD_ROW)).scalar_one()
        with pytest.raises(DBAPIError, match="append-only"):
            connection.execute(text(DELETE_ROW), {"id": log_id})