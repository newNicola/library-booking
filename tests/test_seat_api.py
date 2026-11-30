"""服务端订座引擎：会话加载、资料补全、加锁预约、取消、过期处理。"""

import json

import pytest
from cryptography.fernet import Fernet

from lib.api_client import FloorInfo, SeatInfo
from server import db as db_module
from server import seat_api, session_crypto
from server import config as server_config

USER_ID = "2023214211506"
TOKEN = "t" * 68


def _session_data(profile=None):
    return {
        "cookies": [{"name": "wrdvpn", "value": "x", "domain": "webvpn3.hebau.edu.cn", "path": "/"}],
        "webvpn_token": TOKEN,
        "network_mode": "webvpn",
        "base_url": "https://webvpn3.hebau.edu.cn/https/" + TOKEN + "/qljfwapp/sys/lwAppointmentPublicPlace",
        "profile": profile if profile is not None else {"USER_NAME": "测试", "DEPT_NAME": "信息学院"},
        "expires_at": "2099-01-01 00:00:00",
    }


@pytest.fixture
def crypto_key(monkeypatch):
    monkeypatch.setattr(server_config, "SESSION_ENCRYPTION_KEY", Fernet.generate_key().decode())
    session_crypto.reset_cipher_cache()
    yield
    session_crypto.reset_cipher_cache()


@pytest.fixture
def session_row(monkeypatch, crypto_key):
    enc = session_crypto.encrypt_session(json.dumps(_session_data()))
    row = {"user_id": USER_ID, "enc_cookies": enc, "webvpn_token": TOKEN,
           "network_mode": "webvpn", "expires_at": "2099-01-01 00:00:00"}
    monkeypatch.setattr(db_module, "get_user_session", lambda uid: row)
    return row


@pytest.fixture(autouse=True)
def clear_book_attempts():
    seat_api._book_attempts.clear()
    yield
    seat_api._book_attempts.clear()


class FakeClient:
    """假 APIClient：按构造参数返回预设结果。"""

    def __init__(self, network_mode="webvpn", webvpn_token=""):
        self.network_mode = network_mode
        self.webvpn_token = webvpn_token
        self.session = type("S", (), {"cookies": _CookieJar()})()
        self._cookie_loaded = False
        self.user_profile = {}

    def get_floors(self):
        return True, [FloorInfo({"PLACE_WID": "p1", "FLOOR_NUM": "三层", "WID": "w1"})]

    def get_sub_floors(self, place_wid, date_str):
        return True, [{"WID": "sw1", "FLOOR_NUM": "三层-东区-C区"}]

    def get_seats(self, place_wid, floor_num, date_str, begin, end):
        return True, [SeatInfo({"WID": "s1", "SEAT_NUM": "C-4-08", "IS_APPLIED": "0"})]

    def get_appointment_records(self, date_str, page=1, page_size=10, cancelled_filter=""):
        return True, {"total": 0, "rows": []}

    def get_violations(self):
        return True, type("V", (), {"violatedCount": 0, "remainCount": 3, "defaultPeriod": ""})()

    def submit_booking(self, seat, place_wid, floor_wid, place_name, date_str, begin, end):
        return True, "预约成功"

    def cancel_appointment(self, wid, ending_date):
        return True, "取消成功"


class _CookieJar:
    def __init__(self):
        self.items = []

    def set(self, name, value, domain="", path="/"):
        self.items.append((name, value, domain))


@pytest.fixture
def fake_client(monkeypatch):
    monkeypatch.setattr(seat_api, "APIClient", FakeClient)
    return FakeClient


def test_load_user_client_injects_cookies_and_profile(session_row, fake_client):
    client, data = seat_api.load_user_client(USER_ID)
    assert client._cookie_loaded is True
    assert client.user_profile["USER_NAME"] == "测试"
    assert client.user_profile["USER_ID"] == USER_ID
    assert client.session.cookies.items[0][0] == "wrdvpn"


def test_load_user_client_no_session(monkeypatch, fake_client):
    monkeypatch.setattr(db_module, "get_user_session", lambda uid: None)
    with pytest.raises(seat_api.NoSession):
        seat_api.load_user_client(USER_ID)


def test_load_user_client_expired_deletes_session(monkeypatch, crypto_key, fake_client):
    enc = session_crypto.encrypt_session(json.dumps(_session_data()))
    row = {"user_id": USER_ID, "enc_cookies": enc, "webvpn_token": TOKEN,
           "network_mode": "webvpn", "expires_at": "2020-01-01 00:00:00"}
    monkeypatch.setattr(db_module, "get_user_session", lambda uid: row)
    deleted = {}
    monkeypatch.setattr(db_module, "delete_user_session", lambda uid: deleted.update({"uid": uid}))
    with pytest.raises(seat_api.NoSession):
        seat_api.load_user_client(USER_ID)
    assert deleted["uid"] == USER_ID


def test_get_floors_serializes(session_row, fake_client):
    result = seat_api.get_floors(USER_ID)
    assert result["status"] == "ok"
    assert result["rows"][0] == {"PLACE_WID": "p1", "FLOOR_NUM": "三层", "WID": "w1"}


def test_get_floors_expired_drops_session(monkeypatch, session_row, fake_client):
    class ExpiredClient(FakeClient):
        def get_floors(self):
            return "expired", []
    monkeypatch.setattr(seat_api, "APIClient", ExpiredClient)
    deleted = {}
    monkeypatch.setattr(db_module, "delete_user_session", lambda uid: deleted.update({"uid": uid}))
    result = seat_api.get_floors(USER_ID)
    assert result["status"] == "expired"
    assert deleted["uid"] == USER_ID


def test_book_seat_happy_path(monkeypatch, session_row, fake_client):
    inserted = {}
    monkeypatch.setattr(db_module, "insert_booking", lambda p: inserted.update(p))
    monkeypatch.setattr(db_module, "is_banned", lambda uid: False)
    monkeypatch.setattr(db_module, "log_activity", lambda *a, **k: None)
    params = {"place_wid": "p1", "floor_wid": "sw1", "floor_num": "三层-东区-C区",
              "place_name": "三层-东区-C区", "seat_wid": "s1", "seat_num": "C-4-08",
              "date": "2026-12-04", "begin": "08:00", "end": "09:59"}
    result = seat_api.book_seat(USER_ID, params)
    assert result["status"] == "ok"
    assert inserted["source"] == "web"
    assert inserted["seat"] == "C-4-08"
    assert inserted["user_name"] == "测试"


def test_book_seat_requires_profile_when_unknown(monkeypatch, crypto_key, fake_client):
    enc = session_crypto.encrypt_session(json.dumps(_session_data(profile={})))
    row = {"user_id": USER_ID, "enc_cookies": enc, "webvpn_token": TOKEN,
           "network_mode": "webvpn", "expires_at": "2099-01-01 00:00:00"}
    monkeypatch.setattr(db_module, "get_user_session", lambda uid: row)
    monkeypatch.setattr(db_module, "is_banned", lambda uid: False)
    params = {"place_wid": "p1", "floor_wid": "sw1", "floor_num": "三层-东区-C区",
              "place_name": "三层-东区-C区", "seat_wid": "s1", "seat_num": "C-4-08",
              "date": "2026-12-04", "begin": "08:00", "end": "09:59"}
    result = seat_api.book_seat(USER_ID, params)
    assert result["status"] == "need_profile"


def test_book_seat_persists_provided_profile(monkeypatch, crypto_key, fake_client):
    enc = session_crypto.encrypt_session(json.dumps(_session_data(profile={})))
    row = {"user_id": USER_ID, "enc_cookies": enc, "webvpn_token": TOKEN,
           "network_mode": "webvpn", "expires_at": "2099-01-01 00:00:00"}
    monkeypatch.setattr(db_module, "get_user_session", lambda uid: row)
    monkeypatch.setattr(db_module, "is_banned", lambda uid: False)
    monkeypatch.setattr(db_module, "insert_booking", lambda p: None)
    monkeypatch.setattr(db_module, "log_activity", lambda *a, **k: None)
    saved = {}
    monkeypatch.setattr(db_module, "save_user_session",
                        lambda *a: saved.update({"enc": a[1]}))
    params = {"place_wid": "p1", "floor_wid": "sw1", "floor_num": "三层-东区-C区",
              "place_name": "三层-东区-C区", "seat_wid": "s1", "seat_num": "C-4-08",
              "date": "2026-12-04", "begin": "08:00", "end": "09:59",
              "user_name": "张三", "dept_name": "信息学院"}
    result = seat_api.book_seat(USER_ID, params)
    assert result["status"] == "ok"
    stored = json.loads(session_crypto.decrypt_session(saved["enc"]))
    assert stored["profile"]["USER_NAME"] == "张三"


def test_book_seat_banned_is_rejected(monkeypatch, session_row, fake_client):
    monkeypatch.setattr(db_module, "is_banned", lambda uid: True)
    params = {"place_wid": "p1", "floor_wid": "sw1", "floor_num": "三层-东区-C区",
              "place_name": "三层-东区-C区", "seat_wid": "s1", "seat_num": "C-4-08",
              "date": "2026-12-04", "begin": "08:00", "end": "09:59"}
    result = seat_api.book_seat(USER_ID, params)
    assert result["status"] == "fail"
    assert "封禁" in result["msg"]


def test_cancel_booking_marks_local_row(monkeypatch, session_row, fake_client):
    marked = {}
    monkeypatch.setattr(db_module, "mark_booking_cancelled",
                        lambda *a: marked.update({"args": a}))
    monkeypatch.setattr(db_module, "log_activity", lambda *a, **k: None)
    result = seat_api.cancel_booking(USER_ID, "w1", "2026-12-04 09:59", "2026-12-04", "C-4-08")
    assert result["status"] == "ok"
    assert marked["args"] == (USER_ID, "2026-12-04", "C-4-08")


# ---------------------------------------------------------------------------
# 直连模式会话：Cookie 落在 ehall 域名下，客户端走 campus 模式
# ---------------------------------------------------------------------------

def _session_data_direct(profile=None):
    return {
        "cookies": [{"name": "JSESSIONID", "value": "x",
                     "domain": "ehall.hebau.edu.cn", "path": "/"}],
        "webvpn_token": "",
        "network_mode": "direct",
        "base_url": "https://ehall.hebau.edu.cn/qljfwapp/sys/lwAppointmentPublicPlace",
        "profile": profile if profile is not None else {"USER_NAME": "测试", "DEPT_NAME": "信息学院"},
        "expires_at": "2099-01-01 00:00:00",
    }


@pytest.fixture
def direct_session_row(monkeypatch, crypto_key):
    enc = session_crypto.encrypt_session(json.dumps(_session_data_direct()))
    row = {"user_id": USER_ID, "enc_cookies": enc, "webvpn_token": "",
           "network_mode": "direct", "expires_at": "2099-01-01 00:00:00"}
    monkeypatch.setattr(db_module, "get_user_session", lambda uid: row)
    return row


def test_load_user_client_direct_uses_campus_mode(direct_session_row, fake_client):
    client, data = seat_api.load_user_client(USER_ID)
    assert client.network_mode == "campus"
    assert client._cookie_loaded is True
    assert client.user_profile["USER_NAME"] == "测试"
    assert client.session.cookies.items[0][2] == "ehall.hebau.edu.cn"
    assert data["network_mode"] == "direct"


def test_load_user_client_legacy_session_defaults_to_webvpn(monkeypatch, crypto_key, fake_client):
    data = _session_data()
    del data["network_mode"]
    enc = session_crypto.encrypt_session(json.dumps(data))
    row = {"user_id": USER_ID, "enc_cookies": enc, "webvpn_token": TOKEN,
           "network_mode": "webvpn", "expires_at": "2099-01-01 00:00:00"}
    monkeypatch.setattr(db_module, "get_user_session", lambda uid: row)
    client, _ = seat_api.load_user_client(USER_ID)
    assert client.network_mode == "webvpn"
    assert client.webvpn_token == TOKEN


def test_get_floors_direct_session(direct_session_row, fake_client):
    result = seat_api.get_floors(USER_ID)
    assert result["status"] == "ok"
    assert result["rows"][0] == {"PLACE_WID": "p1", "FLOOR_NUM": "三层", "WID": "w1"}
