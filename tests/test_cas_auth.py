"""CAS 密码登录：AES 加密复刻、表单解析、登录结果分类、完整登录流程。"""

import base64
import json

import pytest
from cryptography.hazmat.primitives import padding as sym_padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from server import cas_auth

LOGIN_PAGE_HTML = """
<html><body>
<form action="/https/aa/authserver/login" method="post">
  <input type="hidden" name="pwdEncryptSalt" value="KFhWTLkS91Svl5jG" />
  <input type="hidden" name="saltPassword" />
  <input type="text" name="username" value="" />
  <input type="password" name="passwordText" value="" />
  <input type="hidden" name="password" value="" />
  <input type="text" name="captcha" value="" />
  <input type="checkbox" name="rememberMe" value="true" />
  <input type="hidden" name="_eventId" value="submit" />
  <input type="hidden" name="cllt" value="userNameLogin" />
  <input type="hidden" name="dllt" value="generalLogin" />
  <input type="hidden" name="lt" value="" />
  <input type="hidden" name="execution" value="e1s1" />
</form>
<form action="/authserver/login" method="post" id="qrLoginForm">
  <input type="hidden" name="lt" value="" />
  <input type="hidden" name="uuid" value="" />
  <input type="hidden" name="cllt" value="qrLogin" />
  <input type="hidden" name="dllt" value="generalLogin" />
  <input type="hidden" name="execution" value="e2s1" />
  <input type="hidden" name="_eventId" value="submit" />
  <input type="hidden" name="rmShown" value="1" />
</form>
</body></html>
"""

PORTAL_TOKEN = "a" * 64
EHALL_TOKEN = "b" * 68
PORTAL_URL = f"https://webvpn3.hebau.edu.cn/https/{PORTAL_TOKEN}/defaulta/index.html#/"
PORTAL_HTML = (
    '<a href="https://webvpn3.hebau.edu.cn/https/' + EHALL_TOKEN +
    '/qljfwapp/sys/lwAppointmentPublicPlace/index.do">数图自主学习预约</a>'
)
SEAT_APP_HTML = "<html>东校区数字化图书馆</html>"


class FakeResponse:
    def __init__(self, url="", text="", status_code=200, content=None, json_data=None,
                 headers=None):
        self.url = url
        self.text = text
        self.status_code = status_code
        self.content = content if content is not None else text.encode()
        self.history = []
        self._json_data = json_data
        self.headers = headers or {}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise cas_auth.requests.HTTPError(f"HTTP {self.status_code}")

    def json(self):
        if self._json_data is not None:
            return self._json_data
        return json.loads(self.text)


class FakeSession:
    """按 URL 分发的假 requests.Session：登录页 / 验证码 / 登录提交 / 门户 / 座位页。"""

    def __init__(self):
        self.headers = {}
        self.cookies = cas_auth.requests.cookies.RequestsCookieJar()
        self.posts = []

    def get(self, url, **kwargs):
        if url == cas_auth.WEBVPN_ROOT + "/":
            return FakeResponse(
                url=f"{cas_auth.WEBVPN_ROOT}/https/{PORTAL_TOKEN}/authserver/login"
                    "?service=https%3A%2F%2Fwebvpn3.hebau.edu.cn%2Flogin%3Fcas_login%3Dtrue",
                text=LOGIN_PAGE_HTML,
            )
        if "checkNeedCaptcha" in url:
            return FakeResponse(url=url, text='{"isNeed": true}', json_data={"isNeed": True})
        if "getCaptcha.htl" in url:
            return FakeResponse(url=url, content=b"\xff\xd8\xff\xe0fake-jpeg")
        if "defaulta/index.html" in url:
            return FakeResponse(url=url, text=PORTAL_HTML)
        if "lwAppointmentPublicPlace/index.do" in url:
            return FakeResponse(url=url, text=SEAT_APP_HTML)
        raise AssertionError(f"unexpected GET {url}")

    def post(self, url, data=None, **kwargs):
        self.posts.append((url, dict(data or {})))
        if "authserver/login" in url:
            # 密码正确：跳到门户
            resp = FakeResponse(url=PORTAL_URL, text=PORTAL_HTML)
            resp.history = [FakeResponse(url=url, text="")]
            return resp
        raise AssertionError(f"unexpected POST {url}")


@pytest.fixture
def fake_session(monkeypatch):
    monkeypatch.setattr(cas_auth.requests, "Session", FakeSession)
    return FakeSession()


def test_encrypt_password_matches_cryptojs_aes_construction(monkeypatch):
    # 固定随机串，独立算一遍期望密文，比对构造（64 前缀 + key/iv/CBC/PKCS7/base64）
    monkeypatch.setattr(cas_auth, "_random_string", lambda n: "A" * 64 if n == 64 else "B" * 16)
    got = cas_auth.encrypt_password("secret123", "KFhWTLkS91Svl5jG")
    key = b"KFhWTLkS91Svl5jG"
    iv = b"B" * 16
    data = ("A" * 64 + "secret123").encode()
    padder = sym_padding.PKCS7(128).padder()
    padded = padder.update(data) + padder.finalize()
    cipher = Cipher(algorithms.AES(key), modes.CBC(iv))
    enc = cipher.encryptor()
    expected = base64.b64encode(enc.update(padded) + enc.finalize()).decode()
    assert got == expected


def test_encrypt_password_round_trip_with_known_iv(monkeypatch):
    monkeypatch.setattr(cas_auth, "_random_string", lambda n: "A" * 64 if n == 64 else "B" * 16)
    token = cas_auth.encrypt_password("mypassword", "rjBFAaHsNkKAhpoi")
    raw = base64.b64decode(token)
    cipher = Cipher(algorithms.AES(b"rjBFAaHsNkKAhpoi"), modes.CBC(b"B" * 16))
    dec = cipher.decryptor()
    padded = dec.update(raw) + dec.finalize()
    unpadder = sym_padding.PKCS7(128).unpadder()
    plain = unpadder.update(padded) + unpadder.finalize()
    assert plain.decode() == "A" * 64 + "mypassword"


def test_encrypt_password_without_salt_returns_plain():
    assert cas_auth.encrypt_password("abc", "") == "abc"


def test_find_token_extracts_proxied_token():
    url = f"https://webvpn3.hebau.edu.cn/https/{EHALL_TOKEN}/qljfwapp/sys/x"
    assert cas_auth._find_token(url) == EHALL_TOKEN
    assert cas_auth._find_token("https://example.com/") is None


def test_password_payload_encrypts_and_keeps_plaintext_for_retry():
    # 密码必须在 attempt 里保留到登录结束：验证码错会回 need_captcha，
    # 用户换一张验证码重试时仍要提交真实密码；若在此清空，重试提交的
    # 是空密码的加密值，会无限循环（2026-11-30 用户实测）。
    attempt = cas_auth.LoginAttempt("2023214211506")
    parser = cas_auth._FormParser()
    parser.feed(LOGIN_PAGE_HTML)
    attempt.form = parser.forms[0]
    attempt.password = "mysecret"
    payload = cas_auth._password_payload(attempt, "1234")
    assert attempt.password == "mysecret"
    assert payload["username"] == "2023214211506"
    assert payload["captcha"] == "1234"
    assert payload["rememberMe"] == "true"
    assert payload["password"] and payload["password"] != "mysecret"
    assert "passwordText" not in payload


def _decrypt_password_field(token: str, salt: str) -> str:
    raw = base64.b64decode(token)
    cipher = Cipher(algorithms.AES(salt.encode()), modes.CBC(b"B" * 16))
    dec = cipher.decryptor()
    padded = dec.update(raw) + dec.finalize()
    unpadder = sym_padding.PKCS7(128).unpadder()
    plain = unpadder.update(padded) + unpadder.finalize()
    return plain.decode()


class RetryFakeSession(FakeSession):
    """第一次登录提交只回登录页（验证码错，无错误文案），第二次才成功。"""

    def __init__(self):
        super().__init__()
        self.login_posts = 0

    def post(self, url, data=None, **kwargs):
        self.posts.append((url, dict(data or {})))
        if "authserver/login" in url:
            self.login_posts += 1
            if self.login_posts == 1:
                return FakeResponse(
                    url=url,
                    text="<html><form><input name='captcha'></form>扫码登录 账号登录</html>",
                )
            resp = FakeResponse(url=PORTAL_URL, text=PORTAL_HTML)
            resp.history = [FakeResponse(url=url, text="")]
            return resp
        raise AssertionError(f"unexpected POST {url}")


def test_retry_after_wrong_captcha_resubmits_real_password(monkeypatch):
    # 回归：第一次验证码错后，重试必须仍提交真实密码的加密值，而不是空密码。
    monkeypatch.setattr(cas_auth, "_random_string", lambda n: "A" * 64 if n == 64 else "B" * 16)
    monkeypatch.setattr(cas_auth.requests, "Session", RetryFakeSession)
    started = cas_auth.start_login("2023214211506", "pw", mode="webvpn")
    assert started["status"] == "need_captcha"
    attempt = cas_auth.get_attempt(started["attempt_id"])
    attempt.session.cookies.set("wrdvpn", "x", domain="webvpn3.hebau.edu.cn")
    first = cas_auth.submit_password(started["attempt_id"], "wrong")
    assert first["status"] == "need_captcha"
    attempt = cas_auth.get_attempt(started["attempt_id"])
    assert attempt is not None and attempt.password == "pw"
    second = cas_auth.submit_password(started["attempt_id"], "1234")
    assert second["status"] == "ok"
    _, payload1 = attempt.session.posts[0]
    _, payload2 = attempt.session.posts[1]
    salt = "KFhWTLkS91Svl5jG"
    assert _decrypt_password_field(payload1["password"], salt) == "A" * 64 + "pw"
    assert _decrypt_password_field(payload2["password"], salt) == "A" * 64 + "pw"


def test_classify_login_response_ok():
    attempt = cas_auth.LoginAttempt("2023214211506", "webvpn")
    resp = FakeResponse(url=PORTAL_URL, text=PORTAL_HTML)
    assert cas_auth._classify_login_response(attempt, resp)["status"] == "ok"


def test_classify_login_response_ok_direct():
    attempt = cas_auth.LoginAttempt("2023214211506", "direct")
    resp = FakeResponse(url="https://ehall.hebau.edu.cn/index.html#/", text=SEAT_APP_HTML)
    assert cas_auth._classify_login_response(attempt, resp)["status"] == "ok"


def test_classify_login_response_direct_stays_on_login_page():
    attempt = cas_auth.LoginAttempt("2023214211506", "direct")
    resp = FakeResponse(
        url="https://cas.hebau.edu.cn/authserver/login?service=x",
        text="<html><span>用户名或密码错误，请重试</span></html>",
    )
    result = cas_auth._classify_login_response(attempt, resp)
    assert result["status"] == "error"
    assert "用户名或密码错误" in result["message"]


def test_classify_login_response_error_message():
    attempt = cas_auth.LoginAttempt("2023214211506")
    resp = FakeResponse(
        url=f"{cas_auth.WEBVPN_ROOT}/https/{PORTAL_TOKEN}/authserver/login",
        text="<html><span>用户名或密码错误，请重试</span></html>",
    )
    result = cas_auth._classify_login_response(attempt, resp)
    assert result["status"] == "error"
    assert "用户名或密码错误" in result["message"]


def test_classify_login_response_captcha_no_error_text():
    # 学校 CAS 在验证码错（或密码错）时经常不显示任何错误文案，只回登录页；
    # 此时只能回 need_captcha，但文案必须提醒同时检查密码，否则用户会在
    # “换一张新验证码”里无限循环（2026-11-30 用户实测）。
    attempt = cas_auth.LoginAttempt("2023214211506", "direct")
    resp = FakeResponse(
        url="https://cas.hebau.edu.cn/authserver/login?service=x",
        text="<html><form><input name='captcha'></form>扫码登录 账号登录</html>",
    )
    result = cas_auth._classify_login_response(attempt, resp)
    assert result["status"] == "need_captcha"
    assert "检查密码" in result["message"]


def test_start_login_returns_captcha(fake_session):
    result = cas_auth.start_login("2023214211506", "pw", mode="webvpn")
    assert result["status"] == "need_captcha"
    assert result["captcha_image"].startswith("data:image/jpeg;base64,")
    assert cas_auth.get_attempt(result["attempt_id"]) is not None


def test_full_login_flow_happy_path(fake_session):
    started = cas_auth.start_login("2023214211506", "pw", mode="webvpn")
    attempt = cas_auth.get_attempt(started["attempt_id"])
    attempt.session.cookies.set("wrdvpn", "x", domain="webvpn3.hebau.edu.cn")
    result = cas_auth.submit_password(started["attempt_id"], "1234")
    assert result["status"] == "ok"
    session = result["session"]
    assert session["network_mode"] == "webvpn"
    assert session["webvpn_token"] == EHALL_TOKEN
    assert session["cookies"][0]["domain"] == "webvpn3.hebau.edu.cn"
    # 尝试已消耗，密码已清
    assert cas_auth.get_attempt(started["attempt_id"]) is None
    # 密码字段被加密提交，不是明文
    _, payload = attempt.session.posts[0]
    assert payload["password"] != "pw"
    assert "passwordText" not in payload


# ---------------------------------------------------------------------------
# 直连模式（direct）：直连 CAS + 直连 ehall，绕过 WebVPN
# ---------------------------------------------------------------------------

DIRECT_LOGIN_PAGE_HTML = LOGIN_PAGE_HTML.replace(
    'action="/https/aa/authserver/login"', 'action="/authserver/login"')
EHALL_PORTAL_URL = "https://ehall.hebau.edu.cn/index.html#/"


class DirectFakeSession(FakeSession):
    """直连模式的假 requests.Session：CAS 直连地址 / ehall 直连地址。"""

    def get(self, url, **kwargs):
        if url == cas_auth.DIRECT_LOGIN_URL:
            return FakeResponse(
                url="https://cas.hebau.edu.cn/authserver/login?service=x",
                text=DIRECT_LOGIN_PAGE_HTML,
            )
        if "checkNeedCaptcha" in url:
            return FakeResponse(url=url, text='{"isNeed": true}', json_data={"isNeed": True})
        if "getCaptcha.htl" in url:
            return FakeResponse(url=url, content=b"\xff\xd8\xff\xe0fake-jpeg")
        if url == cas_auth.EHALL_APP_URL:
            return FakeResponse(url=url, text=SEAT_APP_HTML)
        raise AssertionError(f"unexpected GET {url}")

    def post(self, url, data=None, **kwargs):
        self.posts.append((url, dict(data or {})))
        if "authserver/login" in url:
            resp = FakeResponse(url=EHALL_PORTAL_URL, text=SEAT_APP_HTML)
            resp.history = [FakeResponse(url=url, text="")]
            return resp
        raise AssertionError(f"unexpected POST {url}")


@pytest.fixture
def direct_session(monkeypatch):
    monkeypatch.setattr(cas_auth.requests, "Session", DirectFakeSession)
    return DirectFakeSession()


def test_direct_full_login_flow_happy_path(direct_session):
    started = cas_auth.start_login("2023214211506", "pw", mode="direct")
    assert started["status"] == "need_captcha"
    attempt = cas_auth.get_attempt(started["attempt_id"])
    assert attempt.direct is True
    attempt.session.cookies.set("JSESSIONID", "x", domain="ehall.hebau.edu.cn")
    result = cas_auth.submit_password(started["attempt_id"], "1234")
    assert result["status"] == "ok"
    session = result["session"]
    assert session["network_mode"] == "direct"
    assert session["webvpn_token"] == ""
    assert session["base_url"] == cas_auth.EHALL_APP_BASE
    assert session["cookies"][0]["domain"] == "ehall.hebau.edu.cn"
    assert cas_auth.get_attempt(started["attempt_id"]) is None
    _, payload = attempt.session.posts[0]
    assert payload["password"] != "pw"
    assert "passwordText" not in payload


def test_start_login_defaults_to_direct(direct_session, monkeypatch):
    monkeypatch.setattr("server.config.SERVER_NETWORK_MODE", "direct")
    result = cas_auth.start_login("2023214211506", "pw")
    assert result["status"] == "need_captcha"
    assert cas_auth.get_attempt(result["attempt_id"]).direct is True


def test_resolve_mode():
    assert cas_auth.resolve_mode() == "direct"
    assert cas_auth.resolve_mode("webvpn") == "webvpn"
    assert cas_auth.resolve_mode("direct") == "direct"
    assert cas_auth.resolve_mode("bogus") == "direct"


def test_resolve_mode_reads_config(monkeypatch):
    monkeypatch.setattr("server.config.SERVER_NETWORK_MODE", "webvpn")
    assert cas_auth.resolve_mode() == "webvpn"
    monkeypatch.setattr("server.config.SERVER_NETWORK_MODE", "bogus")
    assert cas_auth.resolve_mode() == "direct"


def test_friendly_message_maps_upstream_errors():
    err = cas_auth.requests.HTTPError("403 Client Error")
    err.response = FakeResponse(status_code=403, text="访问被拒绝")
    assert "学校网关拒绝了服务器的访问" in cas_auth._friendly_message(err)
    assert "超时" in cas_auth._friendly_message(cas_auth.requests.Timeout())
    assert "连接学校统一身份认证失败" in cas_auth._friendly_message(
        cas_auth.requests.ConnectionError())


class ForbiddenSession(FakeSession):
    """WebVPN 根被网关 403 拦截：每次请求都抛带 403 响应的 HTTPError。"""

    def get(self, url, **kwargs):
        err = cas_auth.requests.HTTPError("403 Client Error: Forbidden")
        err.response = FakeResponse(url=url, status_code=403, text="访问被拒绝")
        raise err

    def post(self, url, data=None, **kwargs):
        err = cas_auth.requests.HTTPError("403 Client Error: Forbidden")
        err.response = FakeResponse(url=url, status_code=403, text="访问被拒绝")
        raise err


def test_webvpn_403_returns_upstream_error_not_500(monkeypatch):
    monkeypatch.setattr(cas_auth.requests, "Session", ForbiddenSession)
    before = set(cas_auth._ATTEMPTS)
    result = cas_auth.start_login("2023214211506", "pw", mode="webvpn")
    assert result["status"] == "error"
    assert result.get("upstream_error") is True
    assert "学校网关拒绝了服务器的访问" in result["message"]
    # 失败的尝试已丢弃，不留半截登录态
    assert set(cas_auth._ATTEMPTS) == before


def test_submit_password_403_returns_upstream_error(monkeypatch):
    monkeypatch.setattr(cas_auth.requests, "Session", ForbiddenSession)
    attempt = cas_auth.LoginAttempt("2023214211506", "webvpn")
    attempt.form = {"action": "/authserver/login", "inputs": {
        "username": {"type": "text", "value": ""},
        "password": {"type": "hidden", "value": ""},
        "captcha": {"type": "text", "value": ""},
        "pwdEncryptSalt": {"type": "hidden", "value": "KFhWTLkS91Svl5jG"},
    }}
    attempt.login_url = "https://webvpn3.hebau.edu.cn/https/aa/authserver/login"
    attempt.password = "pw"
    cas_auth._ATTEMPTS[attempt.attempt_id] = attempt
    try:
        result = cas_auth.submit_password(attempt.attempt_id, "1234")
    finally:
        cas_auth._ATTEMPTS.pop(attempt.attempt_id, None)
    assert result["status"] == "error"
    assert result.get("upstream_error") is True
    assert "学校网关拒绝了服务器的访问" in result["message"]


# ---------------------------------------------------------------------------
# 扫码登录（QR）：qrcode.js 协议——getToken / getCode / getStatus.htl / 提交表单
# ---------------------------------------------------------------------------

class QrDirectFakeSession(DirectFakeSession):
    """扫码登录的假 Session：QR 三个端点 + 座位应用页可含“姓名 · 学号”。"""

    def __init__(self, qr_statuses=None, seat_app_html=None):
        super().__init__()
        self.qr_statuses = list(qr_statuses or ["1"])
        self.seat_app_html = (
            seat_app_html if seat_app_html is not None
            else "<html>李四 · 2023214211506 东校区数字化图书馆</html>")

    def get(self, url, **kwargs):
        if "qrCode/getToken" in url:
            uuid = (kwargs.get("params") or {}).get("uuid", "")
            return FakeResponse(url=url, text="qr-token-2" if uuid else "qr-token-1")
        if "qrCode/getCode" in url:
            return FakeResponse(url=url, content=b"\x89PNG\r\n\x1a\nfake-qr",
                                headers={"Content-Type": "image/png"})
        if "qrCode/getStatus.htl" in url:
            status = self.qr_statuses.pop(0) if self.qr_statuses else "1"
            return FakeResponse(url=url, text=status)
        if url == cas_auth.EHALL_APP_URL:
            return FakeResponse(url=url, text=self.seat_app_html)
        return super().get(url, **kwargs)


def _start_qr_with_cookies(monkeypatch, qr_statuses=None, seat_app_html=None):
    monkeypatch.setattr(
        cas_auth.requests, "Session",
        lambda: QrDirectFakeSession(qr_statuses, seat_app_html))
    started = cas_auth.start_qr_login(mode="direct")
    assert started["status"] == "need_qr"
    attempt = cas_auth.get_attempt(started["attempt_id"])
    attempt.session.cookies.set("JSESSIONID", "x", domain="ehall.hebau.edu.cn")
    return started, attempt


def test_qr_login_success_scanned_then_confirmed(monkeypatch):
    started, attempt = _start_qr_with_cookies(monkeypatch, ["2", "1"])
    assert started["qr_image"].startswith("data:image/png;base64,")
    assert attempt.qr_uuid == "qr-token-1"
    first = cas_auth.poll_qr_status(started["attempt_id"])
    assert first["status"] == "qr_scanned"
    second = cas_auth.poll_qr_status(started["attempt_id"])
    assert second["status"] == "ok"
    assert second["user_id"] == "2023214211506"
    assert second["session"]["network_mode"] == "direct"
    assert cas_auth.get_attempt(started["attempt_id"]) is None
    # 扫码提交的地址与表单：display=qrLogin + service，uuid 与 qrLogin 字段原样提交
    url, payload = attempt.session.posts[0]
    assert "display=qrLogin" in url and "service=" in url
    assert payload["uuid"] == "qr-token-1"
    assert payload["cllt"] == "qrLogin"
    assert payload["execution"] == "e2s1"
    assert payload["_eventId"] == "submit"
    assert payload["rmShown"] == "1"


def test_qr_login_expired_then_refresh(monkeypatch):
    started, attempt = _start_qr_with_cookies(monkeypatch, ["3"])
    result = cas_auth.poll_qr_status(started["attempt_id"])
    assert result["status"] == "qr_expired"
    refreshed = cas_auth.refresh_qr(started["attempt_id"])
    assert refreshed["status"] == "need_qr"
    assert refreshed["qr_image"].startswith("data:image/png;base64,")
    assert attempt.qr_uuid == "qr-token-2"


def test_qr_login_need_user_id_fallback(monkeypatch):
    started, _attempt = _start_qr_with_cookies(
        monkeypatch, ["1"], "<html>东校区数字化图书馆</html>")
    result = cas_auth.poll_qr_status(started["attempt_id"])
    assert result["status"] == "need_user_id"
    done = cas_auth.complete_qr_login(started["attempt_id"], "2023214211506")
    assert done["status"] == "ok"
    assert done["user_id"] == "2023214211506"
    assert done["session"]["network_mode"] == "direct"
    assert cas_auth.get_attempt(started["attempt_id"]) is None


def test_qr_start_without_qr_form(monkeypatch, direct_session):
    real_load = cas_auth._load_login_page

    def load_without_qr(attempt):
        real_load(attempt)
        attempt.qr_form = {}

    monkeypatch.setattr(cas_auth, "_load_login_page", load_without_qr)
    result = cas_auth.start_qr_login(mode="direct")
    assert result["status"] == "error"
    assert result.get("upstream_error") is True


def test_extract_user_id_patterns():
    assert cas_auth._extract_user_id("<html>李四 · 2023214211506</html>") == "2023214211506"
    assert cas_auth._extract_user_id('{"userId": "2023214211506"}') == "2023214211506"
    assert cas_auth._extract_user_id("学号：2023214211506") == "2023214211506"
    assert cas_auth._extract_user_id("<html>东校区数字化图书馆</html>") == ""


def test_qr_submit_url_includes_display_and_service():
    attempt = cas_auth.LoginAttempt("", "direct")
    attempt.login_url = ("https://cas.hebau.edu.cn/authserver/login"
                         "?service=https%3A%2F%2Fehall.hebau.edu.cn%2Flogin")
    attempt.cas_base = "https://cas.hebau.edu.cn/authserver"
    url = cas_auth._qr_submit_url(attempt)
    assert url.startswith("https://cas.hebau.edu.cn/authserver/login?display=qrLogin&service=")
    assert "ehall.hebau.edu.cn" in url


def test_diag_save_reauth_page_writes_raw_html(tmp_path, monkeypatch):
    # TEMP-DIAG 2026-11-30：reAuth 整页原样落盘，供静态研究找 MFA 端点。
    import os

    path = cas_auth._diag_save_reauth_page(
        "abcdefgh12345678", "<html><script src=\"/x/reAuth.js\"></script>你好，贾延昭</html>")
    try:
        assert path == "/tmp/reauth_abcdefgh.html"
        assert os.path.isfile(path)
        with open(path, encoding="utf-8") as f:
            saved = f.read()
        assert "/x/reAuth.js" in saved and "贾延昭" in saved
    finally:
        if os.path.exists(path):
            os.remove(path)


# ---------------------------------------------------------------------------
# 扫码后的多因子认证（MFA）：reAuth 页短信发送 / 验证（复刻 reAuth.js）
# reAuthParams 与下拉框的结构照真实 reAuth 页（/tmp/reauth_*.html）取样。
# ---------------------------------------------------------------------------

REAUTH_PAGE_HTML = """
<html><head><script>
var reAuthParams = {
  "isSleepAccount": "0",
  "reAuthType": "5",
  "isMultifactor": "true",
  "service": "https://ehall.hebau.edu.cn/login?portalService=https%3A%2F%2Fehall.hebau.edu.cn%2Findex.html%23%2F",
  "reAuthUserId": "2023214211506",
  "pwdEncryptSalt": "EGRSZadDXqMEE55j"
};
</script></head><body>
<a class="dropdown-item changeReAuthTypes" href="javascript:;" onclick="changeReAuthType(this)"
   id="5" title="今日校园验证码">今日校园验证码</a>
<a class="dropdown-item changeReAuthTypes" href="javascript:;" onclick="changeReAuthType(this)"
   id="3" title="短信验证码">短信验证码</a>
<a class="dropdown-item changeReAuthTypes" href="javascript:;" onclick="changeReAuthType(this)"
   id="2" title="账号密码">账号密码</a>
<a class="dropdown-item changeReAuthTypes" href="javascript:;" onclick="changeReAuthType(this)"
   id="4" title="企业微信验证码">企业微信验证码</a>
<span>你好，贾延昭</span><span>你本次登录为非可信客户端登录，需完成多因子认证</span>
</body></html>
"""
REAUTH_URL = "https://cas.hebau.edu.cn/authserver/reAuthCheck/reAuthLoginView.do"


class MfaFakeSession(QrDirectFakeSession):
    """扫码提交落到 reAuth 页：短信发送/验证的假 Session。"""

    def __init__(self, qr_statuses=None, seat_app_html=None, sms_send=None):
        super().__init__(qr_statuses, seat_app_html)
        self.gets = []
        self.sms_send = sms_send if sms_send is not None else {
            "res": "success", "returnMessage": "短信验证码已发送",
            "mobile": "138****0000", "codeTime": 60}

    def get(self, url, **kwargs):
        if "bfp/info" in url:
            self.gets.append((url, kwargs.get("params") or {}))
            return FakeResponse(url=url, text="", json_data={"code": 1})
        if url.startswith(cas_auth.CAS_ROOT + "/authserver/login") and "?" not in url:
            # 验证通过后回到登录页（service 在 params 里），CAS 带 ticket 跳回 ehall 门户。
            # 带 ?service= 的是拉登录页（_load_login_page），走父类分支。
            return FakeResponse(url=EHALL_PORTAL_URL, text=SEAT_APP_HTML)
        return super().get(url, **kwargs)

    def post(self, url, data=None, **kwargs):
        self.posts.append((url, dict(data or {})))
        if "reAuthCheck/changeReAuthType.do" in url:
            return FakeResponse(url=url, text="",
                                json_data={"code": 1, "data": {"reAuthType": "3"}})
        if "dynamicCode/getDynamicCodeByReauth.do" in url:
            return FakeResponse(url=url, text="", json_data=self.sms_send)
        if "reAuthCheck/reAuthSubmit.do" in url:
            if (data or {}).get("dynamicCode") == "123456":
                return FakeResponse(url=url, text="", json_data={"code": "ok"})
            return FakeResponse(url=url, text="",
                                json_data={"code": "reAuth_failed", "msg": "短信验证码错误"})
        if "authserver/login" in url:
            # 扫码提交：落到 reAuth 二次确认页
            return FakeResponse(url=REAUTH_URL, text=REAUTH_PAGE_HTML)
        raise AssertionError(f"unexpected POST {url}")


def _start_qr_to_reauth(monkeypatch, qr_statuses=None, seat_app_html=None, sms_send=None):
    monkeypatch.setattr(
        cas_auth.requests, "Session",
        lambda: MfaFakeSession(qr_statuses, seat_app_html, sms_send))
    # 测试不往 /tmp 写 reAuth 页（落盘逻辑另有单测覆盖）
    monkeypatch.setattr(cas_auth, "_diag_save_reauth_page", lambda *a: "")
    started = cas_auth.start_qr_login(mode="direct")
    assert started["status"] == "need_qr"
    attempt = cas_auth.get_attempt(started["attempt_id"])
    attempt.session.cookies.set("JSESSIONID", "x", domain="ehall.hebau.edu.cn")
    result = cas_auth.poll_qr_status(started["attempt_id"])
    assert result["status"] == "need_mfa"
    return started, attempt


def test_parse_reauth_params_reads_page():
    params = cas_auth._parse_reauth_params(REAUTH_PAGE_HTML)
    assert params["reAuthUserId"] == "2023214211506"
    assert params["reAuthType"] == "5"
    assert params["isMultifactor"] == "true"
    assert params["service"].startswith("https://ehall.hebau.edu.cn/login")
    assert {"type": "3", "name": "短信验证码"} in params["methods"]
    assert len(params["methods"]) == 4
    assert cas_auth._parse_reauth_params("<html>没有参数</html>") == {}


def test_qr_poll_landing_on_reauth_returns_need_mfa(monkeypatch):
    started, attempt = _start_qr_to_reauth(monkeypatch, ["1"])
    assert attempt.reauth_params["reAuthUserId"] == "2023214211506"
    assert attempt.reauth_type == "5"
    assert {"type": "3", "name": "短信验证码"} in attempt.reauth_types
    # attempt 仍活着，前端可接着发短信、提交验证码
    assert cas_auth.get_attempt(started["attempt_id"]) is not None


def test_qr_direct_ehall_landing_needs_no_mfa(monkeypatch):
    # 条件触发：提交后直接到 ehall 的登录不走短信，全程不碰 reAuth/短信接口。
    started, attempt = _start_qr_with_cookies(monkeypatch, ["1"])
    result = cas_auth.poll_qr_status(started["attempt_id"])
    assert result["status"] == "ok"
    assert result["user_id"] == "2023214211506"
    assert all("reAuth" not in url and "getDynamicCodeByReauth" not in url
               for url, _ in attempt.session.posts)


def test_mfa_sms_send_switches_type_and_sends(monkeypatch):
    started, attempt = _start_qr_to_reauth(monkeypatch, ["1"])
    result = cas_auth.send_mfa_sms(started["attempt_id"])
    assert result["status"] == "ok"
    assert "138****0000" in result["message"]
    assert result["code_time"] == 60
    posts = {url: payload for url, payload in attempt.session.posts}
    change_url = next(u for u in posts if "changeReAuthType.do" in u)
    assert posts[change_url]["reAuthType"] == "3"
    assert posts[change_url]["isMultifactor"] == "true"
    send_url = next(u for u in posts if "getDynamicCodeByReauth.do" in u)
    assert posts[send_url]["userName"] == "2023214211506"
    assert posts[send_url]["authCodeTypeName"] == "reAuthDynamicCodeType"
    assert attempt.reauth_type == "3"


def test_mfa_sms_send_accepts_string_code_from_change(monkeypatch):
    # 真机回归：reAuth.js 里切方式成功是 data.code==1（JS 宽松相等），
    # 学校可能返回字符串 "1"；Python 的 ==1 会把它判失败。
    started, attempt = _start_qr_to_reauth(monkeypatch, ["1"])
    real_post = attempt.session.post

    def string_code_post(url, data=None, **kwargs):
        if "reAuthCheck/changeReAuthType.do" in url:
            attempt.session.posts.append((url, dict(data or {})))
            return FakeResponse(url=url, text="",
                                json_data={"code": "1", "data": {"reAuthType": "3"}})
        return real_post(url, data=data, **kwargs)

    attempt.session.post = string_code_post
    result = cas_auth.send_mfa_sms(started["attempt_id"])
    assert result["status"] == "ok"
    assert attempt.reauth_type == "3"


def test_mfa_sms_send_code_time_fail(monkeypatch):
    started, _attempt = _start_qr_to_reauth(
        monkeypatch, ["1"], sms_send={"res": "code_time_fail",
                                      "returnMessage": "操作过于频繁，请60秒后再试",
                                      "codeTime": 60})
    result = cas_auth.send_mfa_sms(started["attempt_id"])
    assert result["status"] == "error"
    assert "操作过于频繁" in result["message"]
    assert result["code_time"] == 60


def test_browser_fingerprint_is_stable_md5_upper():
    fp = cas_auth._browser_fingerprint()
    assert len(fp) == 32 and fp == fp.upper()
    assert all(c in "0123456789ABCDEF" for c in fp)
    assert cas_auth._browser_fingerprint() == fp


def test_mfa_sms_verify_registers_browser_fingerprint(monkeypatch):
    started, attempt = _start_qr_to_reauth(monkeypatch, ["1"])
    cas_auth.send_mfa_sms(started["attempt_id"])
    result = cas_auth.submit_mfa_sms(started["attempt_id"], "123456")
    assert result["status"] == "ok"
    bfp_calls = [(u, p) for u, p in attempt.session.gets if "bfp/info" in u]
    assert len(bfp_calls) == 1
    assert bfp_calls[0][1].get("bfp") == cas_auth._browser_fingerprint()
    cookie = attempt.session.cookies.get(
        "MULTIFACTOR_BROWSER_FINGERPRINT", domain="cas.hebau.edu.cn")
    assert cookie == cas_auth._browser_fingerprint()


def test_mfa_sms_verify_success_completes_login(monkeypatch):
    started, attempt = _start_qr_to_reauth(monkeypatch, ["1"])
    sent = cas_auth.send_mfa_sms(started["attempt_id"])
    assert sent["status"] == "ok"
    result = cas_auth.submit_mfa_sms(started["attempt_id"], "123456")
    assert result["status"] == "ok"
    assert result["user_id"] == "2023214211506"
    assert result["session"]["network_mode"] == "direct"
    assert cas_auth.get_attempt(started["attempt_id"]) is None
    posts = {url: payload for url, payload in attempt.session.posts}
    submit_url = next(u for u in posts if "reAuthSubmit.do" in u)
    payload = posts[submit_url]
    assert payload["dynamicCode"] == "123456"
    assert payload["reAuthType"] == "3"
    assert payload["isMultifactor"] == "true"
    assert payload["password"] == ""
    assert payload["skipTmpReAuth"] == "false"
    assert payload["service"].startswith("https://ehall.hebau.edu.cn/login")


def test_mfa_sms_verify_wrong_code_returns_error_and_keeps_attempt(monkeypatch):
    started, attempt = _start_qr_to_reauth(monkeypatch, ["1"])
    cas_auth.send_mfa_sms(started["attempt_id"])
    result = cas_auth.submit_mfa_sms(started["attempt_id"], "000000")
    assert result["status"] == "error"
    assert "短信验证码错误" in result["message"]
    # 码错可以重试：attempt 还在
    assert cas_auth.get_attempt(started["attempt_id"]) is attempt


def test_mfa_sms_send_without_reauth_state_errors(monkeypatch):
    started, _attempt = _start_qr_with_cookies(monkeypatch, ["3"])
    result = cas_auth.send_mfa_sms(started["attempt_id"])
    assert result["status"] == "error"
    assert "多因子认证" in result["message"]


def test_qr_attempt_ttl_is_10_minutes(monkeypatch):
    # 扫码 + 等短信比密码登录耗时更久，扫码尝试放宽到 10 分钟；密码尝试仍 5 分钟。
    started, attempt = _start_qr_with_cookies(monkeypatch, ["3"])
    assert attempt.ttl == cas_auth.QR_ATTEMPT_TTL
    assert cas_auth.LoginAttempt("2023214211506").ttl == cas_auth.ATTEMPT_TTL
