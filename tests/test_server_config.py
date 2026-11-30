"""服务端启动校验（server/config.py）：缺密钥、弱密钥直接拒绝启动。"""

import pytest

from server import config


def test_production_config_rejects_short_jwt_secret(monkeypatch):
    monkeypatch.setattr(config, "JWT_SECRET", "too-short")
    monkeypatch.setattr(config, "USER_JWT_SECRET", "")
    with pytest.raises(RuntimeError, match="JWT_SECRET"):
        config.validate_production_config()


def test_production_config_accepts_long_jwt_secret(monkeypatch):
    monkeypatch.setattr(config, "JWT_SECRET", "j" * 32)
    monkeypatch.setattr(config, "USER_JWT_SECRET", "")
    config.validate_production_config()


def test_production_config_rejects_short_or_shared_user_secret(monkeypatch):
    monkeypatch.setattr(config, "JWT_SECRET", "j" * 32)
    monkeypatch.setattr(config, "USER_JWT_SECRET", "short")
    with pytest.raises(RuntimeError, match="USER_JWT_SECRET"):
        config.validate_production_config()

    monkeypatch.setattr(config, "USER_JWT_SECRET", "j" * 32)
    with pytest.raises(RuntimeError, match="必须与 JWT_SECRET 不同"):
        config.validate_production_config()

    monkeypatch.setattr(config, "USER_JWT_SECRET", "u" * 32)
    config.validate_production_config()


def test_admin_password_requires_at_least_8_chars():
    with pytest.raises(RuntimeError, match="8 字符"):
        config.validate_admin_password("1234567")
    config.validate_admin_password("12345678")


def test_runtime_state_requires_license_and_admin():
    with pytest.raises(RuntimeError, match="LICENSE_KEY"):
        config.validate_runtime_state("", 1)
    with pytest.raises(RuntimeError, match="管理员"):
        config.validate_runtime_state("some-key", 0)
    config.validate_runtime_state("some-key", 1)
