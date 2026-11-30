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


def test_logs_page_closed_without_key(client, monkeypatch):
    monkeypatch.setattr(app_module.config, "LOG_VIEW_KEY", "")

    response = client.get("/logs")

    assert response.status_code == 404


def test_logs_page_rejects_wrong_key(client, monkeypatch):
    monkeypatch.setattr(app_module.config, "LOG_VIEW_KEY", "secret-key")

    response = client.get("/logs?key=wrong")

    assert response.status_code == 403


def test_logs_page_masks_student_id(client, monkeypatch):
    monkeypatch.setattr(app_module.config, "LOG_VIEW_KEY", "secret-key")
    monkeypatch.setattr(
        app_module.db,
        "list_bookings",
        lambda page, size, uid, d_from, d_to: (1, [{
            "created_at": "2026-11-30 08:00:00",
            "user_name": "测试用户",
            "user_id": "2023214211506",
            "dept_name": "信息学院",
            "place_name": "东校区数字化图书馆",
            "floor": "三层-东区-C区",
            "seat": "C-4-08",
            "date": "2026-12-01",
            "begin": "08:00",
            "end": "09:59",
        }]),
    )

    response = client.get("/logs?key=secret-key")

    assert response.status_code == 200
    assert "2023****06" in response.get_data(as_text=True)
    assert "2023214211506" not in response.get_data(as_text=True)


def test_admin_route_rejects_user_token(client, monkeypatch):
    monkeypatch.setattr(app_module.config, "JWT_SECRET", "j" * 32)
    monkeypatch.setattr(app_module.config, "USER_JWT_SECRET", "u" * 32)
    user_token = app_module.auth.make_user_token("2023214211506")

    response = client.get("/api/auth/me", headers={"Authorization": f"Bearer {user_token}"})

    assert response.status_code == 401


def test_user_login_returns_captcha(client, monkeypatch):
    monkeypatch.setattr(
        app_module.cas_auth, "start_login",
        lambda uid, pw: {"status": "need_captcha", "attempt_id": "a1",
                         "captcha_image": "data:image/jpeg;base64,xxx"},
    )

    response = client.post("/api/user/login", json={"user_id": "2023214211506", "password": "pw"})

    assert response.status_code == 200
    body = response.get_json()
    assert body["status"] == "need_captcha"
    assert body["attempt_id"] == "a1"


def test_user_login_rejects_empty_password(client):
    response = client.post("/api/user/login", json={"user_id": "2023214211506", "password": ""})

    assert response.status_code == 400


def test_user_login_rate_limits_after_failures(client, monkeypatch):
    monkeypatch.setattr(
        app_module.cas_auth, "start_login",
        lambda uid, pw: {"status": "error", "message": "用户名或密码错误"},
    )
    for _ in range(5):
        response = client.post("/api/user/login", json={"user_id": "rate-limit-user", "password": "pw"})
        assert response.status_code == 400
    response = client.post("/api/user/login", json={"user_id": "rate-limit-user", "password": "pw"})
    assert response.status_code == 429


def test_user_login_password_success_issues_token(client, monkeypatch):
    monkeypatch.setattr(app_module.config, "USER_JWT_SECRET", "u" * 32)

    class FakeAttempt:
        user_id = "2023214211506"

    monkeypatch.setattr(app_module.cas_auth, "get_attempt", lambda aid: FakeAttempt())
    monkeypatch.setattr(
        app_module.cas_auth, "submit_password",
        lambda aid, captcha: {"status": "ok", "session": {
            "cookies": [], "webvpn_token": "t" * 68, "network_mode": "webvpn"}},
    )
    monkeypatch.setattr(app_module.session_crypto, "encrypt_session", lambda s: "enc")
    saved = {}
    monkeypatch.setattr(app_module.db, "save_user_session",
                        lambda *a: saved.update({"args": a}))
    monkeypatch.setattr(app_module.db, "log_activity", lambda *a, **k: None)

    response = client.post("/api/user/login/password",
                           json={"attempt_id": "a1", "captcha": "1234"})

    assert response.status_code == 200
    body = response.get_json()
    assert body["status"] == "ok"
    assert body["user_id"] == "2023214211506"
    assert body["token"]
    assert saved["args"][0] == "2023214211506"


def test_user_session_and_logout(client, monkeypatch):
    monkeypatch.setattr(app_module.config, "USER_JWT_SECRET", "u" * 32)
    token = app_module.auth.make_user_token("2023214211506")
    headers = {"Authorization": f"Bearer {token}"}

    monkeypatch.setattr(app_module.db, "get_user_session", lambda uid: None)
    response = client.get("/api/user/session", headers=headers)
    assert response.get_json()["logged_in"] is False

    monkeypatch.setattr(
        app_module.db, "get_user_session",
        lambda uid: {"network_mode": "webvpn", "expires_at": "2026-12-07 12:00:00"},
    )
    response = client.get("/api/user/session", headers=headers)
    assert response.get_json()["logged_in"] is True

    deleted = {}
    monkeypatch.setattr(app_module.db, "delete_user_session", lambda uid: deleted.update({"uid": uid}))
    monkeypatch.setattr(app_module.db, "log_activity", lambda *a, **k: None)
    response = client.post("/api/user/logout", headers=headers)
    assert response.status_code == 200
    assert deleted["uid"] == "2023214211506"


def test_admin_activities_lists_rows(client, monkeypatch):
    monkeypatch.setattr(app_module.config, "JWT_SECRET", "j" * 32)
    token = app_module.auth.make_token("admin")
    monkeypatch.setattr(
        app_module.db, "list_activities",
        lambda page, size, uid, action: (1, [{
            "id": 1, "created_at": "2026-11-30 12:00:00",
            "user_id": "2023214211506", "action": "login",
            "detail": "Web 端登录成功", "source": "web",
        }]),
    )

    response = client.get("/api/admin/activities",
                          headers={"Authorization": f"Bearer {token}"})

    assert response.status_code == 200
    body = response.get_json()
    assert body["total"] == 1
    assert body["rows"][0]["action"] == "login"


def test_user_login_captcha_refresh(client, monkeypatch):
    monkeypatch.setattr(
        app_module.cas_auth, "refresh_captcha",
        lambda aid: {"status": "ok", "captcha_image": "data:image/jpeg;base64,yyy"},
    )

    response = client.post("/api/user/login/captcha/refresh", json={"attempt_id": "a1"})

    assert response.status_code == 200
    assert response.get_json()["captcha_image"].startswith("data:image/jpeg")


def test_spa_routing_user_and_admin(client, monkeypatch, tmp_path):
    web_dir = tmp_path / "web"
    admin_dir = tmp_path / "admin"
    web_dir.mkdir()
    admin_dir.mkdir()
    (web_dir / "index.html").write_text("<html>user app</html>", encoding="utf-8")
    (admin_dir / "index.html").write_text("<html>admin app</html>", encoding="utf-8")
    monkeypatch.setattr(app_module, "WEB_DIST_DIR", str(web_dir))
    monkeypatch.setattr(app_module, "ADMIN_DIST_DIR", str(admin_dir))

    assert b"user app" in client.get("/").data
    assert b"user app" in client.get("/records").data
    assert b"admin app" in client.get("/admin").data
    assert b"admin app" in client.get("/admin/logs").data
    assert client.get("/api/unknown").status_code == 404


def _user_token(monkeypatch):
    monkeypatch.setattr(app_module.config, "USER_JWT_SECRET", "u" * 32)
    return app_module.auth.make_user_token("2023214211506")


def test_seats_floors_returns_rows(client, monkeypatch):
    token = _user_token(monkeypatch)
    monkeypatch.setattr(app_module.seat_api, "get_floors",
                        lambda uid: {"status": "ok", "rows": [{"PLACE_WID": "p1"}]})

    response = client.get("/api/seats/floors", headers={"Authorization": f"Bearer {token}"})

    assert response.status_code == 200
    assert response.get_json()["rows"][0]["PLACE_WID"] == "p1"


def test_seats_floors_expired_session_is_401(client, monkeypatch):
    token = _user_token(monkeypatch)
    monkeypatch.setattr(app_module.seat_api, "get_floors",
                        lambda uid: {"status": "expired", "msg": "登录已过期，请重新登录"})

    response = client.get("/api/seats/floors", headers={"Authorization": f"Bearer {token}"})

    assert response.status_code == 401


def test_seats_requires_login(client):
    response = client.get("/api/seats/floors")

    assert response.status_code == 401


def test_seats_book_rejects_incomplete_params(client, monkeypatch):
    token = _user_token(monkeypatch)

    response = client.post("/api/seats/book", json={"seat_num": "C-4-08"},
                           headers={"Authorization": f"Bearer {token}"})

    assert response.status_code == 400


def test_seats_book_need_profile(client, monkeypatch):
    token = _user_token(monkeypatch)
    monkeypatch.setattr(app_module.seat_api, "book_seat",
                        lambda uid, p: {"status": "need_profile", "msg": "首次预约需要姓名与院系"})

    response = client.post("/api/seats/book", json={
        "place_wid": "p1", "floor_wid": "sw1", "floor_num": "三层-东区-C区",
        "seat_wid": "s1", "seat_num": "C-4-08",
        "date": "2026-12-04", "begin": "08:00", "end": "09:59",
    }, headers={"Authorization": f"Bearer {token}"})

    assert response.status_code == 400
    assert response.get_json()["status"] == "need_profile"


def test_seats_book_success(client, monkeypatch):
    token = _user_token(monkeypatch)
    monkeypatch.setattr(app_module.seat_api, "book_seat",
                        lambda uid, p: {"status": "ok", "msg": "预约成功"})

    response = client.post("/api/seats/book", json={
        "place_wid": "p1", "floor_wid": "sw1", "floor_num": "三层-东区-C区",
        "seat_wid": "s1", "seat_num": "C-4-08",
        "date": "2026-12-04", "begin": "08:00", "end": "09:59",
    }, headers={"Authorization": f"Bearer {token}"})

    assert response.status_code == 200
    assert response.get_json()["status"] == "ok"


def test_seats_records_and_cancel(client, monkeypatch):
    token = _user_token(monkeypatch)
    monkeypatch.setattr(app_module.seat_api, "get_records",
                        lambda uid, d, page=1: {"status": "ok", "total": 1, "rows": []})
    monkeypatch.setattr(app_module.seat_api, "cancel_booking",
                        lambda uid, w, e, d="", s="": {"status": "ok", "msg": "取消成功"})

    response = client.get("/api/seats/records?date=2026-12-04",
                          headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 200
    assert response.get_json()["total"] == 1

    response = client.post("/api/seats/cancel",
                           json={"wid": "w1", "ending_date": "2026-12-04 09:59"},
                           headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 200
    assert response.get_json()["status"] == "ok"


def test_seats_violations(client, monkeypatch):
    token = _user_token(monkeypatch)
    monkeypatch.setattr(app_module.seat_api, "get_violations",
                        lambda uid: {"status": "ok", "violatedCount": 0,
                                     "remainCount": 3, "defaultPeriod": ""})

    response = client.get("/api/seats/violations", headers={"Authorization": f"Bearer {token}"})

    assert response.status_code == 200
    assert response.get_json()["remainCount"] == 3





def test_user_login_upstream_errors_do_not_count_toward_lockout(client, monkeypatch):
    monkeypatch.setattr(
        app_module.cas_auth, "start_login",
        lambda uid, pw: {"status": "error",
                         "message": "学校网关拒绝了服务器的访问（403），请稍后重试",
                         "upstream_error": True},
    )
    # 上游网关故障连试 6 次也不应锁定（真实凭证失败 5 次才会 429）
    for _ in range(6):
        response = client.post("/api/user/login",
                               json={"user_id": "upstream-error-user", "password": "pw"})
        assert response.status_code == 400
        assert "学校网关拒绝了服务器的访问" in response.get_json()["msg"]


# ---------------------------------------------------------------------------
# 扫码 MFA 短信路由：/api/user/login/qr/mfa/sms/send|verify
# ---------------------------------------------------------------------------

def test_qr_mfa_sms_send_ok(client, monkeypatch):
    monkeypatch.setattr(
        app_module.cas_auth, "send_mfa_sms",
        lambda attempt_id: {"status": "ok", "message": "短信验证码已发送至138****0000",
                            "code_time": 60})

    response = client.post("/api/user/login/qr/mfa/sms/send",
                           json={"attempt_id": "a" * 32})

    assert response.status_code == 200
    data = response.get_json()
    assert data["status"] == "ok"
    assert "138****0000" in data["message"]
    assert data["code_time"] == 60


def test_qr_mfa_sms_send_error(client, monkeypatch):
    monkeypatch.setattr(
        app_module.cas_auth, "send_mfa_sms",
        lambda attempt_id: {"status": "error", "message": "操作过于频繁，请60秒后再试",
                            "code_time": 60})

    response = client.post("/api/user/login/qr/mfa/sms/send",
                           json={"attempt_id": "a" * 32})

    assert response.status_code == 400
    assert "操作过于频繁" in response.get_json()["msg"]


def test_qr_mfa_sms_verify_ok_issues_token(client, monkeypatch):
    monkeypatch.setattr(
        app_module.cas_auth, "submit_mfa_sms",
        lambda attempt_id, code: {"status": "ok",
                                  "session": {"network_mode": "direct"},
                                  "user_id": "2023214211506"})
    monkeypatch.setattr(
        app_module, "_finish_login",
        lambda user_id, session_data, note="": app_module._json(
            {"status": "ok", "token": "tok", "user_id": user_id}))

    response = client.post("/api/user/login/qr/mfa/sms/verify",
                           json={"attempt_id": "a" * 32, "code": "123456"})

    assert response.status_code == 200
    data = response.get_json()
    assert data["token"] == "tok"
    assert data["user_id"] == "2023214211506"


def test_qr_mfa_sms_verify_wrong_code(client, monkeypatch):
    monkeypatch.setattr(
        app_module.cas_auth, "submit_mfa_sms",
        lambda attempt_id, code: {"status": "error", "message": "短信验证码错误"})

    response = client.post("/api/user/login/qr/mfa/sms/verify",
                           json={"attempt_id": "a" * 32, "code": "000000"})

    assert response.status_code == 400
    assert "短信验证码错误" in response.get_json()["msg"]
