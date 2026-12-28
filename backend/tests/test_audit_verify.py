from sqlalchemy import create_engine, text

from app.core.config import settings

# The same separate test database that conftest.py uses
engine = create_engine(settings.database_url.rsplit("/", 1)[0] + "/enersync_test")


def create_asset(client, headers, tag):
    # Creates an asset with the given tag. This writes one audit row.
    response = client.post(
        "/api/assets",
        json={
            "asset_tag": tag,
            "name": "Test Generator",
            "category": "Power Systems",
            "current_location": "Port Harcourt Hub",
        },
        headers=headers,
    )
    assert response.status_code == 201


def tamper_with_row(log_id):
    # Edits one audit row behind the application's back, the way an attacker with database access could.
    # It is one transaction, so the append-only trigger is switched back on straight away.
    with engine.begin() as connection:
        connection.execute(text("ALTER TABLE audit_logs DISABLE TRIGGER audit_logs_no_update_delete"))
        connection.execute(
            text("UPDATE audit_logs SET new_value = '{\"changed\": true}' WHERE log_id = :id"),
            {"id": log_id},
        )
        connection.execute(text("ALTER TABLE audit_logs ENABLE TRIGGER audit_logs_no_update_delete"))


def test_verify_needs_a_login(client):
    assert client.get("/api/audit-logs/verify").status_code == 401


def test_only_superadmin_can_verify_the_audit_log(client, auth_headers):
    manager = auth_headers("manager@enersync.corp", role="LogisticsManager")
    admin = auth_headers("admin@enersync.corp", role="SuperAdmin")

    assert client.get("/api/audit-logs/verify", headers=manager).status_code == 403
    assert client.get("/api/audit-logs/verify", headers=admin).status_code == 200


def test_an_empty_log_verifies(client, auth_headers):
    admin = auth_headers("admin@enersync.corp", role="SuperAdmin")

    status = client.get("/api/audit-logs/verify", headers=admin).json()

    assert status["ok"] is True
    assert status["entries_checked"] == 0
    assert status["first_broken_log_id"] is None
    assert status["newest_hash"] is None


def test_an_untouched_log_verifies(client, auth_headers):
    admin = auth_headers("admin@enersync.corp", role="SuperAdmin")
    manager = auth_headers("manager@enersync.corp", role="LogisticsManager")
    create_asset(client, manager, "ENS-PH-GEN-001")
    create_asset(client, manager, "ENS-PH-GEN-002")

    status = client.get("/api/audit-logs/verify", headers=admin).json()
    newest_row = client.get("/api/audit-logs", headers=admin).json()[0]

    assert status["ok"] is True
    assert status["entries_checked"] == 2
    assert status["first_broken_log_id"] is None
    assert len(status["newest_hash"]) == 64
    assert status["newest_hash"] == newest_row["row_hash"]


def test_the_audit_log_shows_its_fingerprints(client, auth_headers):
    admin = auth_headers("admin@enersync.corp", role="SuperAdmin")
    manager = auth_headers("manager@enersync.corp", role="LogisticsManager")
    create_asset(client, manager, "ENS-PH-GEN-001")
    create_asset(client, manager, "ENS-PH-GEN-002")

    newest, oldest = client.get("/api/audit-logs", headers=admin).json()

    assert oldest["chain_seq"] == 1
    assert oldest["prev_hash"] is None
    assert newest["chain_seq"] == 2
    assert newest["prev_hash"] == oldest["row_hash"]


def test_verify_names_the_row_that_was_tampered_with(client, auth_headers):
    admin = auth_headers("admin@enersync.corp", role="SuperAdmin")
    manager = auth_headers("manager@enersync.corp", role="LogisticsManager")
    create_asset(client, manager, "ENS-PH-GEN-001")
    create_asset(client, manager, "ENS-PH-GEN-002")
    create_asset(client, manager, "ENS-PH-GEN-003")
    newest, middle, oldest = client.get("/api/audit-logs", headers=admin).json()

    tamper_with_row(middle["log_id"])
    status = client.get("/api/audit-logs/verify", headers=admin).json()

    assert status["ok"] is False
    assert status["entries_checked"] == 3
    assert status["first_broken_log_id"] == middle["log_id"]