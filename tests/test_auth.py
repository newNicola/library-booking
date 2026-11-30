"""管理员 token 与用户 token 必须分开签发、不能串用。"""

import datetime

import jwt
import pytest
from flask import Flask

from server import auth, config


@pytest.fixture
def secrets(monkeypatch):
    monkeypatch.setattr(config, "JWT_SECRET", "a" * 32)
    monkeypatch.setattr(config, "USER_JWT_SECRET", "b" * 32)
    monkeypatch.setattr(config, "JWT_EXPIRE_HOURS", 24)
    monkeypatch.setattr(config, "USER_JWT_EXPIRE_HOURS", 24)


def test_admin_token_carries_admin_role(secrets):
    token = auth.make_token("admin")
    payload = jwt.decode(token, config.JWT_SECRET, algorithms=["HS256"])
    assert payload["role"] == "admin"
    assert payload["sub"] == "admin"


def test_user_token_uses_separate_secret_and_role(secrets):
    token = auth.make_user_token("2023214211506")
    payload = jwt.decode(token, config.USER_JWT_SECRET, algorithms=["HS256"])
    assert payload["role"] == "user"
    assert payload["sub"] == "2023214211506"
    with pytest.raises(jwt.InvalidSignatureError):
        jwt.decode(token, config.JWT_SECRET, algorithms=["HS256"])


def test_make_user_token_refuses_without_secret(monkeypatch):
    monkeypatch.setattr(config, "USER_JWT_SECRET", "")
    with pytest.raises(RuntimeError, match="USER_JWT_SECRET"):
        auth.make_user_token("2023214211506")


def test_login_required_rejects_roleless_and_user_tokens(secrets):
    app = Flask(__name__)

    @app.route("/admin-only")
    @auth.login_required
    def admin_only():
        return "ok"

    @app.route("/user-only")
    @auth.user_login_required
    def user_only():
        return "ok"

    client = app.test_client()

    roleless = jwt.encode(
        {"sub": "admin", "iat": datetime.datetime.now(datetime.timezone.utc)},
        config.JWT_SECRET, algorithm="HS256",
    )
    assert client.get("/admin-only", headers={"Authorization": f"Bearer {roleless}"}).status_code == 401

    user_token = auth.make_user_token("2023214211506")
    assert client.get("/admin-only", headers={"Authorization": f"Bearer {user_token}"}).status_code == 401
    assert client.get("/user-only", headers={"Authorization": f"Bearer {user_token}"}).status_code == 200

    admin_token = auth.make_token("admin")
    assert client.get("/admin-only", headers={"Authorization": f"Bearer {admin_token}"}).status_code == 200
    assert client.get("/user-only", headers={"Authorization": f"Bearer {admin_token}"}).status_code == 401
