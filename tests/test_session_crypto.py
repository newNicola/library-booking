"""会话加密：Fernet  round-trip、错密钥拒绝、未配置拒绝。"""

import pytest
from cryptography.fernet import Fernet

from server import config, session_crypto


@pytest.fixture
def key(monkeypatch):
    value = Fernet.generate_key().decode()
    monkeypatch.setattr(config, "SESSION_ENCRYPTION_KEY", value)
    session_crypto.reset_cipher_cache()
    yield value
    session_crypto.reset_cipher_cache()


def test_session_encrypt_decrypt_round_trip(key):
    token = session_crypto.encrypt_session('{"cookies": [], "webvpn_token": "abc"}')
    assert token != '{"cookies": [], "webvpn_token": "abc"}'
    assert session_crypto.decrypt_session(token) == '{"cookies": [], "webvpn_token": "abc"}'


def test_session_decrypt_rejects_wrong_key(key, monkeypatch):
    token = session_crypto.encrypt_session("secret")
    monkeypatch.setattr(config, "SESSION_ENCRYPTION_KEY", Fernet.generate_key().decode())
    session_crypto.reset_cipher_cache()
    with pytest.raises(ValueError, match="解密失败"):
        session_crypto.decrypt_session(token)


def test_session_encrypt_refuses_without_key(monkeypatch):
    monkeypatch.setattr(config, "SESSION_ENCRYPTION_KEY", "")
    session_crypto.reset_cipher_cache()
    with pytest.raises(RuntimeError, match="SESSION_ENCRYPTION_KEY"):
        session_crypto.encrypt_session("x")


def test_production_config_validates_session_key(monkeypatch):
    monkeypatch.setattr(config, "JWT_SECRET", "j" * 32)
    monkeypatch.setattr(config, "USER_JWT_SECRET", "")
    monkeypatch.setattr(config, "SESSION_ENCRYPTION_KEY", "not-a-fernet-key")
    with pytest.raises(RuntimeError, match="SESSION_ENCRYPTION_KEY"):
        config.validate_production_config()
    monkeypatch.setattr(config, "SESSION_ENCRYPTION_KEY", Fernet.generate_key().decode())
    config.validate_production_config()
