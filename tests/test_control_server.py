"""控制服务端地址校验：密钥、日志、封禁都走这个通道，必须用 HTTPS。"""

import pytest

from lib.control_server import validate_control_server_url


def test_https_url_passes():
    assert validate_control_server_url("https://seat.example.com") == "https://seat.example.com"
    assert validate_control_server_url("https://seat.example.com/") == "https://seat.example.com"


@pytest.mark.parametrize("url", [
    "http://127.0.0.1:5000",
    "http://localhost:5000",
    "http://[::1]:5000",
])
def test_http_loopback_allowed_for_local_dev(url):
    assert validate_control_server_url(url) == url


def test_http_public_warns_but_still_returns_in_transition_mode(caplog):
    url = "http://154.8.220.29:5000"
    with caplog.at_level("WARNING"):
        assert validate_control_server_url(url) == url
    assert "明文 HTTP" in caplog.text


def test_http_public_rejected_in_strict_mode():
    with pytest.raises(ValueError, match="HTTPS"):
        validate_control_server_url("http://154.8.220.29:5000", strict=True)


def test_empty_and_unknown_scheme_rejected():
    with pytest.raises(ValueError, match="未配置"):
        validate_control_server_url("")
    with pytest.raises(ValueError, match="协议不支持"):
        validate_control_server_url("ftp://example.com")
