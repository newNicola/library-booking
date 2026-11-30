import pytest
import requests

from lib.api_client import (
    APIClient,
    SeatInfo,
    SessionExpiredError,
    _normalize_hhmm,
    _resp_json,
    build_webvpn_appointment_url,
    build_webvpn_base_url,
    detect_network_mode,
    extract_webvpn_token,
)
from lib.sub_floor_fallback import get_fallback_sub_floors


class FakeResponse:
    def __init__(self, payload: bytes, status_code: int = 200, headers=None):
        self.content = payload
        self.text = payload.decode("utf-8", errors="replace")
        self.status_code = status_code
        self.url = "https://ehall.hebau.edu.cn/api"
        self.headers = headers if headers is not None else {"Content-Type": "application/json"}

    def raise_for_status(self):
        return None


def test_response_json_accepts_whitespace_and_repeated_bom():
    response = FakeResponse(b" \r\n\xef\xbb\xbf\xef\xbb\xbf{\"code\":\"0\"}")

    assert _resp_json(response) == {"code": "0"}


@pytest.mark.parametrize("payload", [b"", b"   \r\n", b"<!doctype html><html></html>"])
def test_response_json_recognizes_expired_session(payload):
    with pytest.raises(SessionExpiredError):
        _resp_json(FakeResponse(payload))


def test_normalize_hhmm():
    assert _normalize_hhmm("08:00:00") == "08:00"
    assert _normalize_hhmm("9") == "9:00"


def test_seat_availability():
    assert SeatInfo({"IS_APPLIED": "0"}).is_available
    assert not SeatInfo({"IS_APPLIED": "3"}).is_available


def test_fallback_sub_floors_are_scoped_to_place():
    rows = get_fallback_sub_floors("fb9dedd807fc48a59dc19338a50ea099")
    assert len(rows) == 18
    assert get_fallback_sub_floors("another-place") == []


def test_sub_floors_prefer_live_api(monkeypatch):
    client = APIClient()
    response = FakeResponse(
        b'{"code":"0","datas":{"getLimitFloorData":{"rows":'
        b'[{"PLACE_WID":"place","WID":"floor","FLOOR_NUM":"live"}]}}}'
    )
    monkeypatch.setattr(client, "_request", lambda *args, **kwargs: response)

    ok, rows = client.get_sub_floors("place", "2026-09-13")

    assert ok is True
    assert rows[0]["FLOOR_NUM"] == "live"


def test_batch_cancel_reports_complete_failure(monkeypatch):
    client = APIClient()
    monkeypatch.setattr(client, "cancel_appointment", lambda *_: (False, "upstream error"))

    ok, message = client.cancel_appointments([
        {"wid": "appointment-1", "ending_date": "2026-09-13 09:59"},
    ])

    assert ok is False
    assert "失败 1 条" in message


def test_batch_cancel_reports_partial_failure(monkeypatch):
    client = APIClient()
    outcomes = iter([(True, "ok"), (False, "busy")])
    monkeypatch.setattr(client, "cancel_appointment", lambda *_: next(outcomes))

    ok, message = client.cancel_appointments([
        {"wid": "appointment-1", "ending_date": "2026-09-13 09:59"},
        {"wid": "appointment-2", "ending_date": "2026-09-13 11:59"},
    ])

    assert ok is False
    assert "成功取消 1 条，失败 1 条" in message


# -- WebVPN 模式 --

def test_webvpn_token_extraction():
    portal = (
        "https://webvpn3.hebau.edu.cn/https/77726476706e69737468656265737421f5ff40902b7e60557c099ce29d51367b21a6"
        "/defaulta/index.html#/"
    )
    assert extract_webvpn_token(portal) == (
        "77726476706e69737468656265737421f5ff40902b7e60557c099ce29d51367b21a6"
    )
    login = (
        "https://webvpn3.hebau.edu.cn/https/77726476706e69737468656265737421f3f652d22f356a516b468ca88d1b203b"
        "/authserver/login?service=..."
    )
    assert len(extract_webvpn_token(login)) == 64
    assert extract_webvpn_token("https://webvpn3.hebau.edu.cn/") is None
    assert extract_webvpn_token("") is None


def test_webvpn_base_url_building():
    token = "a" * 68
    base = build_webvpn_base_url(token)
    assert base == f"https://webvpn3.hebau.edu.cn/https/{token}/qljfwapp/sys/lwAppointmentPublicPlace"
    assert build_webvpn_appointment_url(token) == base + "/index.do#/myAppointment"


def test_campus_mode_is_default():
    client = APIClient()
    assert client.network_mode == "campus"
    assert client.base_url == "https://ehall.hebau.edu.cn/qljfwapp/sys/lwAppointmentPublicPlace"
    assert client.session.headers["Origin"] == "https://ehall.hebau.edu.cn"
    assert client.session.headers["Referer"].endswith("/modules/myAppointment/index.do")


def test_webvpn_mode_switches_base_and_headers():
    client = APIClient()
    client.set_webvpn_mode("b" * 68)
    assert client.is_webvpn
    assert client.base_url.startswith("https://webvpn3.hebau.edu.cn/https/")
    assert client.session.headers["Origin"] == "https://webvpn3.hebau.edu.cn"
    assert client.session.headers["Referer"].endswith("/index.do#/myAppointment")
    client.set_campus_mode()
    assert not client.is_webvpn
    assert client.base_url == "https://ehall.hebau.edu.cn/qljfwapp/sys/lwAppointmentPublicPlace"


def test_webvpn_mode_requires_token():
    with pytest.raises(ValueError):
        APIClient().set_webvpn_mode("")


def test_webvpn_mode_uses_proxied_url(monkeypatch):
    client = APIClient()
    client.set_webvpn_mode("c" * 68)
    captured = {}

    def fake_request(method, url, **kwargs):
        captured["url"] = url
        return FakeResponse(b'{"code":"0","datas":{"getFloorData":{"rows":[]}}}')

    monkeypatch.setattr(client, "_request", fake_request)
    client.get_floors()
    assert captured["url"].startswith("https://webvpn3.hebau.edu.cn/https/" + "c" * 68)


def test_detect_network_mode(monkeypatch):
    class FakeSession:
        def __init__(self, response=None, error=None):
            self.response = response
            self.error = error
            self.calls = []

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def get(self, url, **kwargs):
            self.calls.append((url, kwargs))
            if self.error is not None:
                raise self.error
            return self.response

    # 校内：302 到 CAS（未登录的正常跳转）或 200 都算直连通
    # 校外：302 到 webvpn3 是学校边缘转发，不算直连通
    cases = [
        (FakeResponse(b"", 302, {"Location": "https://cas.hebau.edu.cn/authserver/login?service=x"}), "campus"),
        (FakeResponse(b"", 200), "campus"),
        (FakeResponse(b"", 302, {"Location": "https://webvpn3.hebau.edu.cn/https/abc/authserver/login"}), "webvpn"),
    ]
    for response, expected in cases:
        session = FakeSession(response=response)
        monkeypatch.setattr(requests, "Session", lambda: session)
        assert detect_network_mode() == expected
        url, kwargs = session.calls[0]
        assert kwargs.get("allow_redirects") is False
        assert "lwAppointmentPublicPlace" in url

    monkeypatch.setattr(requests, "Session", lambda: FakeSession(error=requests.ConnectionError("no route")))
    assert detect_network_mode() == "webvpn"


