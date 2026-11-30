"""Communication with the license, ban, and booking-log service."""

from __future__ import annotations

import logging
import os
import threading
import unicodedata
import urllib.parse
from typing import TYPE_CHECKING

import requests

from . import __version__
from .api_client import _resp_json

if TYPE_CHECKING:
    from .api_client import APIClient, SeatInfo


log = logging.getLogger(__name__)

_LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}


def validate_control_server_url(url: str, *, strict: bool = False) -> str:
    """校验控制服务端地址。

    密钥、预约日志、封禁查询都走这个通道，必须用 HTTPS；本地开发（回环地址）
    例外。strict=True 时任何 http 都直接拒绝（供测试与将来翻转默认值用）；
    非 strict 时对公网 http 只记一条告警——当前线上部署尚未上 TLS，硬拒会
    立即打断桌面客户端；翻转默认值要等服务端证书就绪（见 server/nginx.example.conf）。
    """
    url = (url or "").strip().rstrip("/")
    if not url:
        raise ValueError("控制服务端地址未配置")
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme == "https":
        return url
    if parsed.scheme == "http" and (parsed.hostname or "") in _LOOPBACK_HOSTS:
        return url
    if parsed.scheme != "http":
        raise ValueError(f"控制服务端地址协议不支持：{parsed.scheme or url}")
    if strict:
        raise ValueError(f"控制服务端必须用 HTTPS，当前为 http：{url}")
    log.warning(
        "控制服务端仍走明文 HTTP（%s），密钥与日志存在被窃听风险；"
        "请尽快为服务端配置 TLS 后改为 https",
        url,
    )
    return url


CONTROL_SERVER = validate_control_server_url(
    os.environ.get("LIBRARY_CONTROL_SERVER", "http://154.8.220.29:5000")
)
KEY_SERVER = f"{CONTROL_SERVER}/check_key"
HEALTH_SERVER = f"{CONTROL_SERVER}/health"
LOG_SERVER = f"{CONTROL_SERVER}/log_booking"
BAN_SERVER = f"{CONTROL_SERVER}/check_ban"
ANNOUNCEMENTS_SERVER = f"{CONTROL_SERVER}/announcements"
CLIENT_VERSION = __version__


def normalize_license_key(value: str) -> str:
    """Remove invisible/copy-paste characters from a license key."""
    return "".join(
        ch for ch in str(value or "")
        if not ch.isspace() and unicodedata.category(ch) != "Cf"
    )


_SESSION = requests.Session()
_SESSION.trust_env = False


def _request(method: str, url: str, **kwargs) -> requests.Response:
    """Send a direct request to our control server without environment proxies.

    Reuses a module-level session for connection keep-alive. Requests are
    stateless, so the shared session is safe across the worker threads.
    """
    return _SESSION.request(method, url, **kwargs)


def verify_key(key: str) -> tuple[bool, str]:
    normalized_key = normalize_license_key(key)
    if not normalized_key:
        return False, "请输入密钥"
    try:
        try:
            health_response = _request("GET", HEALTH_SERVER, timeout=5)
            if health_response.status_code >= 500:
                return False, f"验证服务器异常: HTTP {health_response.status_code}"
        except requests.Timeout:
            return False, f"验证服务器健康检查超时：{CONTROL_SERVER}"
        except requests.ConnectionError as exc:
            return False, f"无法直连验证服务器：{CONTROL_SERVER}；{exc}"

        response = _request(
            "POST", KEY_SERVER,
            json={"key": normalized_key, "version": CLIENT_VERSION},
            timeout=10,
        )
        data = _resp_json(response)
        if response.status_code >= 400:
            return False, data.get("msg") or f"服务器 HTTP {response.status_code}"
        if data.get("status") == "ok":
            return True, data.get("msg", "验证成功")
        return False, data.get("msg", "密钥无效")
    except requests.Timeout:
        return False, f"请求超时，请检查网络是否能访问 {CONTROL_SERVER}"
    except requests.ConnectionError:
        return False, f"无法连接验证服务器：{CONTROL_SERVER}"
    except (requests.RequestException, ValueError, TypeError) as exc:
        log.warning("key verification failed: %s", exc)
        return False, f"验证失败: {exc}；服务器：{CONTROL_SERVER}"


def is_banned(user_id: str) -> tuple[bool, str]:
    """Return ban state; retain the existing fail-open behavior on outages."""
    if not user_id:
        return False, ""
    try:
        response = _request("POST", BAN_SERVER, json={"user_id": user_id}, timeout=5)
        response.raise_for_status()
        data = _resp_json(response)
        if data.get("banned"):
            return True, data.get("msg", "该账号已被封禁，无法预约")
    except (requests.RequestException, ValueError, TypeError):
        log.warning("ban check failed; continuing in fail-open mode", exc_info=True)
    return False, ""


def report_booking(api: "APIClient", sub_floor: dict, seat: "SeatInfo",
                   date_str: str, begin: str, end: str) -> None:
    """Report a successful booking without blocking the booking workflow."""
    payload = {
        "user_id": api.get_user_id(),
        "user_name": api.get_user_name(),
        "dept_name": api.get_dept_name(),
        "place_name": api.place_name,
        "floor": sub_floor.get("FLOOR_NUM", "") if sub_floor else "",
        "seat": seat.SEAT_NUM,
        "date": date_str,
        "begin": begin,
        "end": end,
    }

    def send() -> None:
        try:
            response = _request("POST", LOG_SERVER, json=payload, timeout=5)
            response.raise_for_status()
        except requests.RequestException:
            log.warning("booking report failed", exc_info=True)

    threading.Thread(target=send, daemon=True).start()


def get_announcements() -> tuple[bool, list[dict]]:
    """Fetch published announcements (latest first) from the control server."""
    try:
        response = _request("GET", ANNOUNCEMENTS_SERVER, timeout=10)
        response.raise_for_status()
        data = response.json()
        if data.get("status") == "ok":
            return True, data.get("rows", [])
        return False, []
    except (requests.RequestException, ValueError):
        log.warning("fetch announcements failed", exc_info=True)
        return False, []


