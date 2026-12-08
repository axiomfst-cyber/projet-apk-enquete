from conftest import auth, survey, token_for


def test_health_checks_database(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["database"] == "ok"
    assert client.get("/").status_code == 200
    assert "authForm" in client.get("/").text
    assert "Connecté" in client.get("/coordinateur.html").text


def test_login_rejects_wrong_password_and_private_routes(client):
    bad = client.post("/api/auth/login", json={"code": "E1", "password": "incorrect"})
    assert bad.status_code == 401
    assert client.get("/api/surveys").status_code == 401


def test_enumerator_cannot_read_another_enumerators_survey(client):
    e2 = token_for(client, "E2")
    created = client.post("/api/surveys", headers=auth(e2), json=survey("e2-uid", "E2-001"))
    assert created.status_code == 200
    e1 = token_for(client, "E1")
    assert client.get("/api/surveys/e2-uid", headers=auth(e1)).status_code == 404
    assert client.get("/api/surveys", headers=auth(e1)).json()["items"] == []


def test_sync_is_idempotent_and_detects_stale_versions(client):
    token = token_for(client)
    headers = auth(token)
    first = client.post("/api/sync", headers=headers, json={"surveys": [survey()]})
    assert first.status_code == 200
    assert first.json()["synced"][0]["server_version"] == 1
    replay = client.post("/api/sync", headers=headers, json={"surveys": [survey()]})
    assert replay.status_code == 200
    assert replay.json()["synced"][0]["server_version"] == 1
    changed = survey(updated="2026-01-01T12:05:00Z", version=1)
    changed["answers"]["q10"] = 250000
    update = client.post("/api/sync", headers=headers, json={"surveys": [changed]})
    assert update.status_code == 200
    assert update.json()["synced"][0]["server_version"] == 2
    stale = survey(updated="2026-01-01T12:06:00Z", version=1)
    conflict = client.post("/api/sync", headers=headers, json={"surveys": [stale]})
    assert conflict.status_code == 200
    assert conflict.json()["conflicts"][0]["uid"] == "local-uid-1"


def test_coordinator_dashboard_details_and_exports(client):
    e1 = token_for(client)
    client.post("/api/surveys", headers=auth(e1), json=survey())
    coordinator = token_for(client, "COORDINATEUR", "mot-de-passe-coord-123")
    headers = auth(coordinator)
    assert client.get("/api/dashboard/stats", headers=headers).json()["total"] == 1
    assert client.get("/api/dashboard/enumerators", headers=headers).status_code == 200
    row = client.get("/api/surveys/local-uid-1", headers=headers)
    assert row.status_code == 200
    assert row.json()["answers"]["q10"] == 200000
    csv_response = client.get("/api/exports/csv?enumerator=E1", headers=headers)
    assert csv_response.status_code == 200
    assert "E1-001" in csv_response.text
    json_response = client.get("/api/exports/json", headers=headers)
    assert json_response.status_code == 200
    assert json_response.json()["count"] == 1
    assert client.get("/api/dashboard/stats", headers=auth(e1)).status_code == 403


def test_password_change_revokes_existing_token(client):
    token = token_for(client)
    response = client.post("/api/auth/change-password", headers=auth(token),
                           json={"current_password": "mot-de-passe-test-123", "new_password": "nouveau-secret-test-987"})
    assert response.status_code == 200
    assert client.get("/api/auth/me", headers=auth(token)).status_code == 401
    login = client.post("/api/auth/login", json={"code": "E1", "password": "nouveau-secret-test-987"})
    assert login.status_code == 200


def test_admin_bootstrap_creates_an_account_without_exposing_the_password(client):
    response = client.post("/api/admin/accounts", headers={"X-Admin-Key": "test-admin-secret-never-use-in-production-123456789"},
                           json={"code": "E10", "password": "mot-de-passe-individuel-10", "active": True})
    assert response.status_code == 200
    assert "password" not in response.js