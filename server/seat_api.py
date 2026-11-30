"""服务端订座引擎：复用桌面版 lib/api_client.py 的 APIClient。

设计：
- 每个用户一次请求建一个 APIClient：从 user_sessions 读出加密会话，解密后把
  Cookie 注入客户端会话；用完即弃，不在内存里长期持有他人会话。
- 同一座位同一时段只允许一个在途预约（进程内锁，防并发重复提交）；
  每用户每分钟最多 10 次订座请求。
- 上游返回 expired 时删除本地会话，前端据此提示重新登录。
- 预约成功后按桌面版同款格式记 bookings（source='web'），并记一条活动日志。
"""

import json
import logging
import threading
import time
from datetime import datetime
from typing import Dict, Tuple

from lib.api_client import APIClient, SeatInfo

from . import db, session_crypto

log = logging.getLogger(__name__)

_BOOK_LIMIT = 10
_BOOK_WINDOW_SECONDS = 60.0
_LOCK_TIMEOUT_SECONDS = 30.0

_slot_locks: Dict[str, threading.Lock] = {}
_slot_locks_guard = threading.Lock()
_book_attempts: Dict[str, list] = {}


class NoSession(Exception):
    """用户没有可用会话（未登录、会话过期或解密失败）。"""


def _slot_lock(key: str) -> threading.Lock:
    with _slot_locks_guard:
        return _slot_locks.setdefault(key, threading.Lock())


def _book_rate_limited(user_id: str) -> bool:
    now = time.time()
    attempts = [t for t in _book_attempts.get(user_id, []) if now - t < _BOOK_WINDOW_SECONDS]
    _book_attempts[user_id] = attempts
    return len(attempts) >= _BOOK_LIMIT


def _record_book_attempt(user_id: str) -> None:
    _book_attempts.setdefault(user_id, []).append(time.time())


def load_user_client(user_id: str) -> Tuple[APIClient, dict]:
    """读出加密会话，建好已登录的 APIClient；同时返回会话数据字典。

    按会话里存的 network_mode 建客户端：direct 模式直连 ehall
    （Cookie 落在 ehall.hebau.edu.cn），webvpn 模式走代理
    （Cookie 落在 webvpn3.hebau.edu.cn）。旧会话没有 network_mode
    字段时默认 webvpn（上线前只存在 webvpn 会话）。
    """
    row = db.get_user_session(user_id)
    if row is None:
        raise NoSession("请先登录")
    try:
        data = json.loads(session_crypto.decrypt_session(row["enc_cookies"]))
    except (ValueError, json.JSONDecodeError) as exc:
        raise NoSession("会话已失效，请重新登录") from exc
    expires_at = row.get("expires_at") or data.get("expires_at")
    if expires_at:
        try:
            expiry = expires_at if isinstance(expires_at, datetime) else datetime.fromisoformat(str(expires_at))
        except ValueError:
            expiry = None
        if expiry is not None and datetime.now() > expiry:
            db.delete_user_session(user_id)
            raise NoSession("登录已过期，请重新登录")
    mode = data.get("network_mode") or "webvpn"
    if mode == "direct":
        client = APIClient(network_mode="campus")
        default_domain = ".ehall.hebau.edu.cn"
    else:
        token = data.get("webvpn_token") or ""
        if not token:
            raise NoSession("会话缺少 WebVPN token，请重新登录")
        client = APIClient(network_mode="webvpn", webvpn_token=token)
        default_domain = ".webvpn3.hebau.edu.cn"
    for cookie in data.get("cookies", []):
        client.session.cookies.set(
            cookie.get("name", ""), cookie.get("value", ""),
            domain=cookie.get("domain") or default_domain, path="/",
        )
    client._cookie_loaded = True
    profile = data.get("profile") or {}
    client.user_profile = {
        "USER_ID": user_id,
        "USER_NAME": profile.get("USER_NAME", ""),
        "DEPT_CODE": profile.get("DEPT_CODE", ""),
        "DEPT_NAME": profile.get("DEPT_NAME", ""),
        "PHONE_NUMBER": profile.get("PHONE_NUMBER", ""),
        "SCHOOL_DISTRICT_CODE": profile.get("SCHOOL_DISTRICT_CODE", "1"),
        "SCHOOL_DISTRICT": profile.get("SCHOOL_DISTRICT", ""),
        "LOCATION": profile.get("LOCATION", ""),
        "PLACE_NAME": profile.get("PLACE_NAME", ""),
    }
    return client, data


def save_profile(user_id: str, data: dict, updates: dict) -> dict:
    """把用户补填的姓名/院系写回加密会话，返回更新后的会话数据。"""
    profile = dict(data.get("profile") or {})
    profile.update({k: v for k, v in updates.items() if v})
    data["profile"] = profile
    enc = session_crypto.encrypt_session(json.dumps(data))
    db.save_user_session(
        user_id, enc, data.get("webvpn_token", ""),
        data.get("network_mode", "webvpn"),
        data.get("expires_at") or "",
    )
    return data


def drop_session(user_id: str) -> None:
    db.delete_user_session(user_id)


def get_floors(user_id: str) -> dict:
    client, _ = load_user_client(user_id)
    ok, result = client.get_floors()
    if ok == "expired":
        drop_session(user_id)
        return {"status": "expired", "msg": "登录已过期，请重新登录"}
    if ok is not True:
        return {"status": "fail", "msg": str(result or "获取楼层失败")}
    return {"status": "ok", "rows": [
        {"PLACE_WID": f.PLACE_WID, "FLOOR_NUM": f.FLOOR_NUM, "WID": f.WID}
        for f in result
    ]}


def get_sub_floors(user_id: str, place_wid: str, date_str: str) -> dict:
    client, _ = load_user_client(user_id)
    ok, rows = client.get_sub_floors(place_wid, date_str)
    if ok == "expired":
        drop_session(user_id)
        return {"status": "expired", "msg": "登录已过期，请重新登录"}
    return {"status": "ok", "rows": rows or []}


def get_seats(user_id: str, place_wid: str, floor_num: str, date_str: str,
              begin_time: str, end_time: str) -> dict:
    client, _ = load_user_client(user_id)
    ok, result = client.get_seats(place_wid, floor_num, date_str, begin_time, end_time)
    if ok == "expired":
        drop_session(user_id)
        return {"status": "expired", "msg": "登录已过期，请重新登录"}
    if ok is not True:
        return {"status": "fail", "msg": str(result or "获取座位失败")}
    return {"status": "ok", "rows": [
        {"WID": s.WID, "SEAT_NUM": s.SEAT_NUM, "IS_APPLIED": s.IS_APPLIED,
         "available": s.is_available}
        for s in result
    ]}


def get_records(user_id: str, date_str: str, page: int = 1) -> dict:
    client, _ = load_user_client(user_id)
    ok, result = client.get_appointment_records(date_str, page=page)
    if ok == "expired":
        drop_session(user_id)
        return {"status": "expired", "msg": "登录已过期，请重新登录"}
    if ok is not True:
        return {"status": "fail", "msg": "获取预约记录失败"}
    rows = result.get("rows", []) if isinstance(result, dict) else []
    return {"status": "ok", "total": result.get("total", 0) if isinstance(result, dict) else 0,
            "rows": [{
                "WID": r.WID, "FLOOR_DISPLAY": r.FLOOR_DISPLAY,
                "SEAT_DISPLAY": r.SEAT_DISPLAY, "BEGINNING_DATE": r.BEGINNING_DATE,
                "ENDING_DATE": r.ENDING_DATE, "IS_CANCELLED": r.IS_CANCELLED,
                "IS_VIOLATED": r.IS_VIOLATED, "CREATED_AT": r.CREATED_AT,
            } for r in rows]}


def get_violations(user_id: str) -> dict:
    client, _ = load_user_client(user_id)
    ok, info = client.get_violations()
    if ok == "expired":
        drop_session(user_id)
        return {"status": "expired", "msg": "登录已过期，请重新登录"}
    if ok is not True or info is None:
        return {"status": "fail", "msg": "获取违章信息失败"}
    return {"status": "ok", "violatedCount": info.violatedCount,
            "remainCount": info.remainCount, "defaultPeriod": info.defaultPeriod}


def book_seat(user_id: str, params: dict) -> dict:
    """预约一个座位：封禁检查 -> 限流 -> 资料补全 -> 加锁提交 -> 记账。"""
    try:
        client, data = load_user_client(user_id)
    except NoSession as exc:
        return {"status": "fail", "msg": str(exc)}
    if db.is_banned(user_id):
        return {"status": "fail", "msg": "该账号已被封禁，请联系管理员"}
    if _book_rate_limited(user_id):
        return {"status": "fail", "msg": "预约操作过于频繁，请稍后再试"}
    profile = client.user_profile
    updates = {}
    if not profile.get("USER_NAME") and params.get("user_name"):
        updates["USER_NAME"] = params["user_name"]
    if not profile.get("DEPT_NAME") and params.get("dept_name"):
        updates["DEPT_NAME"] = params["dept_name"]
    if updates:
        data = save_profile(user_id, data, updates)
        profile = data["profile"]
    if not profile.get("USER_NAME"):
        return {"status": "need_profile",
                "msg": "首次预约需要姓名与院系（仅用于向图书馆提交预约）"}
    seat = SeatInfo({"WID": params["seat_wid"], "SEAT_NUM": params["seat_num"],
                     "IS_APPLIED": "0"})
    lock_key = "|".join([params["date"], params["begin"], params["end"], params["seat_wid"]])
    lock = _slot_lock(lock_key)
    if not lock.acquire(timeout=_LOCK_TIMEOUT_SECONDS):
        return {"status": "fail", "msg": "该座位正在被预约，请稍后再试"}
    try:
        _record_book_attempt(user_id)
        ok, msg = client.submit_booking(
            seat, params["place_wid"], params["floor_wid"],
            params.get("place_name", ""), params["date"], params["begin"], params["end"],
        )
    finally:
        lock.release()
    if ok == "expired":
        drop_session(user_id)
        return {"status": "expired", "msg": "登录已过期，请重新登录"}
    if ok is not True:
        return {"status": "fail", "msg": str(msg or "预约失败")}
    db.insert_booking({
        "user_id": user_id,
        "user_name": profile.get("USER_NAME", ""),
        "dept_name": profile.get("DEPT_NAME", ""),
        "place_name": params.get("place_name", ""),
        "floor": params.get("floor_num", ""),
        "seat": params["seat_num"],
        "date": params["date"],
        "begin": params["begin"][:5],
        "end": params["end"][:5],
        "source": "web",
        "status": "ok",
    })
    db.log_activity(
        user_id, "book",
        f"{params['date']} {params['begin'][:5]}-{params['end'][:5]} "
        f"{params.get('place_name', '')} {params['seat_num']}",
    )
    return {"status": "ok", "msg": str(msg or "预约成功")}


def cancel_booking(user_id: str, wid: str, ending_date: str,
                   date_str: str = "", seat_num: str = "") -> dict:
    try:
        client, _ = load_user_client(user_id)
    except NoSession as exc:
        return {"status": "fail", "msg": str(exc)}
    ok, msg = client.cancel_appointment(wid, ending_date)
    if ok == "expired":
        drop_session(user_id)
        return {"status": "expired", "msg": "登录已过期，请重新登录"}
    if ok is not True:
        return {"status": "fail", "msg": str(msg or "取消失败")}
    if date_str and seat_num:
        try:
            db.mark_booking_cancelled(user_id, date_str, seat_num)
        except Exception:
            log.warning("mark_booking_cancelled failed", exc_info=True)
    db.log_activity(user_id, "cancel", f"{date_str} {seat_num} {wid[:8]}")
    return {"status": "ok", "msg": str(msg or "取消成功")}
