from sqlalchemy import create_engine, text

from app.core.config import settings

# The same separate test database that conftest.py uses
engine = create_engine(settings.database_url.rsplit("/", 1)[0] + "/enersync_test")

ADD_ROW = (
    "INSERT INTO audit_logs (action_type, table_name, record_id) "
    "VALUES ('TEST', 'assets', :n) RETURNING log_id"
)
READ_CHAIN = "SELECT chain_seq, prev_hash, row_hash FROM audit_logs ORDER BY chain_seq"
VERIFY = "SELECT entries_checked, first_broken_log_id FROM verify_audit_chain()"
ALLOW_TAMPERING = "ALTER TABLE audit_logs DISABLE TRIGGER audit_logs_no_update_delete"


def add_rows(connection, count):
    """Adds audit rows and returns their log_ids. Nothing is saved: the connection is never committed."""
    return [connection.execute(text(ADD_ROW), {"n": n}).scalar_one() for n in range(1, count + 1)]


def verify(connection):
    return tuple(connection.execute(text(VERIFY)).one())


def test_an_empty_log_verifies():
    with engine.connect() as connection:
        assert verify(connection) == (0, None)


def test_each_audit_row_links_to_the_row_before():
    with engine.connect() as connection:
        add_rows(connection, 3)
        rows = connection.execute(text(READ_CHAIN)).all()
        assert [row.chain_seq for row in rows] == [1, 2, 3]
        assert rows[0].prev_hash is None
        assert rows[1].prev_hash == rows[0].row_hash
        assert rows[2].prev_hash == rows[1].row_hash
        assert len({row.row_hash for row in rows}) == 3


def test_an_untouched_log_verifies():
    with engine.connect() as connection:
        add_rows(connection, 3)
        assert verify(connection) == (3, None)


def test_verify_finds_an_edited_row():
    with engine.connect() as connection:
        log_ids = add_rows(connection, 3)
        connection.execute(text(ALLOW_TAMPERING))
        connection.execute(
            text("UPDATE audit_logs SET new_value = '{\"changed\": true}' WHERE log_id = :id"),
            {"id": log_ids[1]},
        )
        assert verify(connection) == (3, log_ids[1])


def test_verify_finds_a_deleted_row():
    with engine.connect() as connection:
        log_ids = add_rows(connection, 3)
        connection.execute(text(ALLOW_TAMPERING))
        connection.execute(text("DELETE FROM audit_logs WHERE log_id = :id"), {"id": log_ids[1]})
        # The first row that no longer fits is the one after the gap
        assert verify(connection) == (2, log_ids[2])


def test_a_change_made_through_the_api_is_sealed(client, auth_headers):
    headers = auth_headers("admin@enersync.corp", role="SuperAdmin")
    asset = {
        "asset_tag": "ENS-TEST-001",
        "name": "Test pump",
        "category": "Pumps",
        "current_location": "Abuja HQ",
    }
    assert client.post("/api/assets", json=asset, headers=headers).status_code == 201

    with engine.connect() as connection:
        assert verify(connection) == (1, None)