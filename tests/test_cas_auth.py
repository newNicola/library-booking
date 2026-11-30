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
    def __init__(self, url="", text="", status_code=200, content=None, json_data=None):
        self.url = url
        self.text = text
        self.status_code = status_code
        self.content = content if content is not None else text.encode()
        self.history = []
        self._json_data = json_data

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


def test_password_payload_encrypts_and_clears_plaintext():
    attempt = cas_auth.LoginAttempt("2023214211506")
    parser = cas_auth._FormParser()
    parser.feed(LOGIN_PAGE_HTML)
    attempt.form = parser.forms[0]
    attempt.password = "mysecret"
    payload = cas_auth._password_payload(attempt, "1234")
    assert attempt.password == ""
    assert payload["username"] == "2023214211506"
    assert payload["captcha"] == "1234"
    assert payload["rememberMe"] == "true"
    assert payload["password"] and payload["password"] != "mysecret"
    assert "passwordText" not in payload


def test_classify_login_response_ok():
    attempt = cas_auth.LoginAttempt("2023214211506")
    resp = FakeResponse(url=PORTAL_URL, text=PORTAL_HTML)
    assert cas_auth._classify_login_response(attempt, resp)["status"] == "ok"


def test_classify_login_response_error_message():
    attempt = cas_auth.LoginAttempt("2023214211506")
    resp = FakeResponse(
        url=f"{cas_auth.WEBVPN_ROOT}/https/{PORTAL_TOKEN}/authserver/login",
        text="<html><span>用户名或密码错误，请重试</span></html>",
    )
    result = cas_auth._classify_login_response(attempt, resp)
    assert result["status"] == "error"
    assert "用户名或密码错误" in result["message"]


def test_start_login_returns_captcha(fake_session):
    result = cas_auth.start_login("2023214211506", "pw")
    assert result["status"] == "need_captcha"
    assert result["captcha_image"].startswith("data:image/jpeg;base64,")
    assert cas_auth.get_attempt(result["attempt_id"]) is not None


def test_full_login_flow_happy_path(fake_session):
    started = cas_auth.start_login("2023214211506", "pw")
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
