import datetime

import pytest

from server import app as app_module
from server import db


@pytest.fixture
def client():
    app_module.app.config.update(TESTING=True)
    return app_module.app.test_client()


def test_health_reflects_database_state(client, monkeypatch):
    monkeypatch.setattr(app_module.db, "check_health", lambda: False)

    response = client.get("/health")

    assert response.status_code == 503
    assert response.get_json()["status"] == "error"


def test_booking_log_rejects_invalid_date(client):
    response = client.post("/log_booking", json={
        "seat": "2001",
        "date": "not-a-date",
        "begin": "08:00",
        "end": "09:59",
    })

    assert response.status_code == 400


def test_booking_log_normalizes_allowed_fields(client, monkeypatch):
    captured = {}
    monkeypatch.setattr(app_module.db, "insert_booking", lambda payload: captured.update(payload))

    response = client.post("/log_booking", json={
        "user_id": " 20260001 ",
        "seat": " 2001 ",
        "date": "2026-09-13",
        "begin": "08:00",
        "end": "09:59",
        "ignored": "not persisted",
    })

    assert response.status_code == 200
    assert captured["user_id"] == "20260001"
    assert captured["seat"] == "2001"
    assert "ignored" not in captured


def test_check_key_ignores_invisible_copy_paste_characters(client, monkeypatch):
    monkeypatch.setattr(app_module.config, "JWT_SECRET", "j" * 32)
    monkeypatch.setattr(app_module.db, "get_license_key", lambda: "valid-key")
    monkeypatch.setattr(app_module.db, "get_min_client_version", lambda: "")

    response = client.post("/check_key", json={
        "key": "\ufeff valid\u200b-key \n",
        "version": "6.0",
    })

    assert response.status_code == 200
    assert response.get_json()["status"] == "ok"


def test_check_key_rejects_old_client_version(client, monkeypatch):
    monkeypatch.setattr(app_module.db, "get_license_key", lambda: "valid-key")
    monkeypatch.setattr(app_module.db, "get_min_client_version", lambda: "6.0")

    response = client.post("/check_key", json={
        "key": "valid-key",
        "version": "5.0",
    })

    assert response.status_code == 200
    assert response.get_json()["status"] == "fail"
    assert "升级" in response.get_json()["msg"]


def test_check_key_rejects_missing_client_version(client, monkeypatch):
    monkeypatch.setattr(app_module.db, "get_license_key", lambda: "valid-key")
    monkeypatch.setattr(app_module.db, "get_min_client_version", lambda: "")

    response = client.post("/check_key", json={"key": "valid-key"})

    assert response.status_code == 400
    assert response.get_json()["status"] == "fail"


def test_get_version_returns_min(client, monkeypatch):
    monkeypatch.setattr(app_module.config, "JWT_SECRET", "j" * 32)
    monkeypatch.setattr(app_module.db, "get_min_client_version", lambda: "6.5")
    token = app_module.auth.make_token("admin")

    response = client.get("/api/version", headers={"Authorization": f"Bearer {token}"})

    assert response.status_code == 200
    assert response.get_json()["min_client_version"] == "6.5"


def test_put_version_rejects_bad_format(client, monkeypatch):
    monkeypatch.setattr(app_module.config, "JWT_SECRET", "j" * 32)
    token = app_module.auth.make_token("admin")

    response = client.put("/api/version", json={"min_client_version": "not-a-version"},
                          headers={"Authorization": f"Bearer {token}"})

    assert response.status_code == 400


def test_database_rows_serialize_temporal_types():
    row = db._serialize_row({
        "date": datetime.date(2026, 9, 13),
        "begin": datetime.time(8, 0),
        "created_at": datetime.datetime(2026, 9, 13, 8, 1, 2),
    })

    assert row == {
        "date": "2026-09-13",
        "begin": "08:00",
        "created_at": "2026-09-13 08:01:02",
    }


def test_public_announcements_returns_rows(client, monkeypatch):
    monkeypatch.setattr(
        app_module.db,
        "list_public_announcements",
        lambda: [{"id": 1, "title": "测试公告", "content": "内容", "created_at": "2026-11-22 10:00:00"}],
    )

    response = client.get("/announcements")

    assert response.status_code == 200
    assert response.get_json()["status"] == "ok"
    assert response.get_json()["rows"][0]["title"] == "测试公告"


def test_add_announcement_rejects_empty_title(client, monkeypatch):
    monkeypatch.setattr(app_module.config, "JWT_SECRET", "j" * 32)
    monkeypatch.setattr(app_module.db, "get_admin", lambda u: None)
    token = app_module.auth.make_token("admin")

    response = client.post(
        "/api/announcements",
        json={"title": "", "content": "内容"},
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 400


