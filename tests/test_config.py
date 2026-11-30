import json

from lib import config
from lib.storage import read_sensitive_json, write_sensitive_json


def test_config_clamps_date_range(monkeypatch, tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"date_range_days": 999}), encoding="utf-8")
    monkeypatch.setattr(config, "CONFIG_FILE", str(path))
    monkeypatch.setattr(config, "LEGACY_CONFIG_FILE", str(tmp_path / "missing.json"))

    assert config.Config().date_range_days == config.MAX_DATE_RANGE_DAYS


def test_config_recovers_from_invalid_json(monkeypatch, tmp_path):
    path = tmp_path / "config.json"
    path.write_text("not-json", encoding="utf-8")
    monkeypatch.setattr(config, "CONFIG_FILE", str(path))
    monkeypatch.setattr(config, "LEGACY_CONFIG_FILE", str(tmp_path / "missing.json"))

    assert config.Config().date_range_days == config.DEFAULT_CONFIG["date_range_days"]


def test_sensitive_json_round_trip(tmp_path):
    path = tmp_path / "secret.json"
    value = {"cookie": "sensitive-value", "name": "测试用户"}

    write_sensitive_json(path, value)

    assert read_sensitive_json(path) == value


def test_config_network_mode_defaults_to_auto(monkeypatch, tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({}), encoding="utf-8")
    monkeypatch.setattr(config, "CONFIG_FILE", str(path))
    monkeypatch.setattr(config, "LEGACY_CONFIG_FILE", str(tmp_path / "missing.json"))

    assert config.Config().network_mode == "auto"
    assert config.Config().webvpn_token == ""


def test_config_network_mode_normalizes_and_persists(monkeypatch, tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"network_mode": "bogus"}), encoding="utf-8")
    monkeypatch.setattr(config, "CONFIG_FILE", str(path))
    monkeypatch.setattr(config, "LEGACY_CONFIG_FILE", str(tmp_path / "missing.json"))

    cfg = config.Config()
    assert cfg.network_mode == "auto"
    cfg.set_network_mode("webvpn")
    assert cfg.network_mode == "webvpn"
    cfg.set_webvpn_token("d" * 68)
    assert cfg.webvpn_token == "d" * 68
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["network_mode"] == "webvpn"
    assert saved["webvpn_token"] == "d" * 68
