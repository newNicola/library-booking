"""
数图预约 — 密钥验证 + 预约日志 + 后台管理 服务端

单文件 Flask 服务（依赖 config/db/auth 模块）：
- POST /check_key    客户端授权密钥验证（兼容老接口，新增 user_id 封禁检查）
- POST /log_booking  客户端上报预约日志
- GET  /health       健康检查
- GET  /logs         简易 HTML 查看日志（可选 LOG_VIEW_KEY 保护，仅兜底）
- /api/*             后台管理接口（JWT 鉴权）
- /                  托管 Vue3 构建产物（SPA）

密钥存储：app_config 表（MySQL），实时修改即时生效。
"""

import hmac
import json
import os
import unicodedata
from datetime import date, datetime, timedelta

from flask import Flask, g, jsonify, request, send_from_directory

from . import auth, cas_auth, config, db, seat_api, session_crypto

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
# 用户端（手机预约）在根路径 /；后台管理在 /admin
WEB_DIST_DIR = os.path.join(os.path.dirname(BASE_DIR), "web", "dist")
ADMIN_DIST_DIR = os.path.join(BASE_DIR, "frontend", "dist")

app = Flask(__name__, static_folder=None)
app.config["JSON_AS_ASCII"] = False


def _json(data, code=200):
    return jsonify(data), code


def _clean_text(data: dict, field: str, max_length: int) -> str:
    if not isinstance(data, dict):
        raise ValueError("请求体必须是 JSON 对象")
    value = data.get(field, "")
    if value is None:
        return ""
    if not isinstance(value, (str, int)):
        raise ValueError(f"{field} 格式错误")
    value = str(value).strip()
    if len(value) > max_length:
        raise ValueError(f"{field} 超出长度限制")
    return value


def _validate_date(value: str) -> str:
    date.fromisoformat(value)
    return value


def _validate_time(value: str) -> str:
    datetime.strptime(value, "%H:%M")
    return value


def _validate_optional_datetime(value: str) -> str:
    if value:
        datetime.strptime(value, "%Y-%m-%d %H:%M:%S")
    return value


def _normalize_license_key(value: str) -> str:
    return "".join(
        ch for ch in str(value or "")
        if not ch.isspace() and unicodedata.category(ch) != "Cf"
    )


def _version_tuple(value: str) -> tuple[int, ...]:
    parts = str(value or "").strip().split(".")
    if not parts or any(not part.isdigit() for part in parts):
        raise ValueError("版本号格式错误")
    return tuple(int(part) for part in parts)


# ---------------------------------------------------------------------------
# 公开接口（兼容客户端，无鉴权）
# ---------------------------------------------------------------------------

@app.route("/check_key", methods=["POST"])
def check_key():
    data = request.get_json(silent=True) or {}
    try:
        key = _normalize_license_key(_clean_text(data, "key", 512))
        client_version = _clean_text(data, "version", 32)
        min_version = db.get_min_client_version() or config.MIN_CLIENT_VERSION
        if _version_tuple(client_version) < _version_tuple(min_version):
            return _json({
                "status": "fail",
                "msg": f"当前版本已停止使用，请升级到 V{min_version} 或更高版本",
            })
    except ValueError as exc:
        return _json({"status": "fail", "msg": str(exc)}, 400)

    stored = _normalize_license_key(db.get_license_key())
    if not stored:
        return _json({"status": "error", "msg": "服务器未配置密钥"}, 500)

    if not (key and hmac.compare_digest(key, stored)):
        return _json({"status": "fail", "msg": "密钥无效"})

    return _json({
        "status": "ok",
        "msg": "验证成功",
    })


@app.route("/check_ban", methods=["POST"])
def check_ban():
    """客户端提交预约前查询当前学号是否被封禁。"""
    data = request.get_json(silent=True) or {}
    try:
        user_id = _clean_text(data, "user_id", 64)
    except (AttributeError, ValueError) as exc:
        return _json({"status": "fail", "msg": str(exc)}, 400)
    if not user_id:
        return _json({"status": "ok", "banned": False})
    if db.is_banned(user_id):
        return _json({"status": "ok", "banned": True, "msg": "该账号已被封禁，无法预约"})
    return _json({"status": "ok", "banned": False})


@app.route("/log_booking", methods=["POST"])
def log_booking():
    data = request.get_json(silent=True) or {}
    try:
        payload = {
            "user_id": _clean_text(data, "user_id", 64),
            "user_name": _clean_text(data, "user_name", 128),
            "dept_name": _clean_text(data, "dept_name", 128),
            "place_name": _clean_text(data, "place_name", 128),
            "floor": _clean_text(data, "floor", 64),
            "seat": _clean_text(data, "seat", 64),
            "date": _validate_date(_clean_text(data, "date", 10)),
            "begin": _validate_time(_clean_text(data, "begin", 5)),
            "end": _validate_time(_clean_text(data, "end", 5)),
        }
        if not payload["seat"]:
            raise ValueError("缺少座位信息")
        db.insert_booking(payload)
    except ValueError as exc:
        return _json({"status": "fail", "msg": str(exc)}, 400)
    except Exception:
        app.logger.exception("booking log write failed")
        return _json({"status": "error", "msg": "写入失败"}, 500)
    return _json({"status": "ok", "msg": "已记录"})


@app.route("/health", methods=["GET"])
def health():
    if db.check_health():
        return _json({"status": "ok", "msg": "ready"})
    return _json({"status": "error", "msg": "database unavailable"}, 503)


@app.route("/announcements", methods=["GET"])
def public_announcements():
    """客户端拉取已发布公告（最新在前，无需鉴权）。"""
    rows = db.list_public_announcements()
    return _json({"status": "ok", "rows": rows})


def _mask_user_id(value: str) -> str:
    """/logs 兜底页展示脱敏：保留前 4 位与后 2 位，中间打码。"""
    value = str(value or "")
    if len(value) > 6:
        return f"{value[:4]}****{value[-2:]}"
    if len(value) > 1:
        return f"{value[0]}***"
    return "***" if value else ""


@app.route("/logs", methods=["GET"])
def logs_html():
    """简易 HTML 兜底查看（后台 SPA 已取代，默认关闭）。"""
    if not config.LOG_VIEW_KEY:
        return "该页面已停用", 404
    if request.args.get("key") != config.LOG_VIEW_KEY:
        return "无权访问", 403
    from html import escape

    _total, rows = db.list_bookings(1, 200, "", "", "")
    tr = "".join(
        f"<tr><td>{escape(str(r['created_at']))}</td>"
        f"<td>{escape(str(r['user_name']))}<br><small>{escape(_mask_user_id(r['user_id']))}</small></td>"
        f"<td>{escape(str(r['dept_name']))}</td>"
        f"<td>{escape(str(r['place_name']))}<br><small>{escape(str(r['floor']))}</small></td>"
        f"<td>{escape(str(r['seat']))}</td>"
        f"<td>{escape(str(r['date']))}<br>{escape(str(r['begin']))}-{escape(str(r['end']))}</td></tr>"
        for r in rows
    )
    return f"""<!doctype html><html lang="zh"><head><meta charset="utf-8">
<title>预约日志</title><style>
body{{font-family:-apple-system,'Microsoft YaHei',sans-serif;margin:20px;color:#222}}
table{{border-collapse:collapse;width:100%}}th,td{{border:1px solid #ddd;padding:6px 10px;text-align:left}}
th{{background:#f5f5f5}}small{{color:#888}}</style></head><body>
<h1>预约日志（共 {len(rows)} 条）</h1>
<table><tr><th>上报时间</th><th>谁</th><th>学院</th><th>哪里</th><th>座位</th><th>时间段</th></tr>{tr}</table>
</body></html>"""


# ---------------------------------------------------------------------------
# 后台管理接口（JWT 鉴权）
# ---------------------------------------------------------------------------

@app.route("/api/auth/login", methods=["POST"])
def api_login():
    data = request.get_json(silent=True) or {}
    try:
        username = _clean_text(data, "username", 64)
    except (AttributeError, ValueError) as exc:
        return _json({"status": "fail", "msg": str(exc)}, 400)
    password = data.get("password") or ""
    if not isinstance(password, str) or len(password) > 512:
        return _json({"status": "fail", "msg": "密码格式错误"}, 400)
    row = db.get_admin(username)
    if row is None or not auth.check_password(row[2], password):
        return _json({"status": "fail", "msg": "用户名或密码错误"}, 401)
    db.touch_admin_login(username)
    return _json({
        "status": "ok",
        "token": auth.make_token(username),
        "username": username,
    })


@app.route("/api/auth/me", methods=["GET"])
@auth.login_required
def api_me():
    return _json({"status": "ok", "username": g.admin_username})


# ---------------------------------------------------------------------------
# Web 端用户登录与会话（学号密码登录，阶段 2）
# ---------------------------------------------------------------------------
# 密码只在内存里走：登录尝试对象 5 分钟过期，入库的只有加密后的 Cookie。
# 桌面客户端接口（/check_key、/check_ban、/log_booking 等）一律不动。

_LOGIN_FAILURE_WINDOW = timedelta(minutes=10)
_LOGIN_FAILURE_LIMIT = 5
_login_failures: dict = {}


def _login_rate_limited(user_id: str) -> bool:
    now = datetime.now()
    attempts = [t for t in _login_failures.get(user_id, []) if now - t < _LOGIN_FAILURE_WINDOW]
    _login_failures[user_id] = attempts
    return len(attempts) >= _LOGIN_FAILURE_LIMIT


def _record_login_failure(user_id: str) -> None:
    _login_failures.setdefault(user_id, []).append(datetime.now())


def _finish_login(user_id: str, session_data: dict, activity_note: str = "Web 端登录成功"):
    """登录成功：加密会话入库、记活动、签发用户 token。"""
    try:
        expires_at = datetime.now() + timedelta(days=7)  # 与 CAS rememberMe 信任期对齐
        session_data["expires_at"] = expires_at.strftime("%Y-%m-%d %H:%M:%S")
        enc = session_crypto.encrypt_session(json.dumps(session_data))
    except RuntimeError as exc:
        return _json({"status": "error", "msg": str(exc)}, 500)
    db.save_user_session(
        user_id, enc, session_data.get("webvpn_token", ""),
        session_data.get("network_mode", "webvpn"),
        expires_at.strftime("%Y-%m-%d %H:%M:%S"),
    )
    db.log_activity(user_id, "login", activity_note)
    return _json({
        "status": "ok",
        "token": auth.make_user_token(user_id),
        "user_id": user_id,
        "expires_at": expires_at.strftime("%Y-%m-%d %H:%M:%S"),
    })


def _handle_login_result(user_id: str, result: dict):
    status = result.get("status")
    if status == "ok":
        return _finish_login(user_id, result.get("session") or {})
    if status == "error":
        # 只有真实的凭证失败才计入限流；上游网络错误（403、超时、页面改版、
        # 建会话失败等）不计——否则一次网关故障就能把账号锁住。
        if not result.get("upstream_error"):
            _record_login_failure(user_id)
        return _json({"status": "fail", "msg": result.get("message", "登录失败")}, 400)
    return _json({"status": "ok", **{k: v for k, v in result.items() if k != "session"}})


@app.route("/api/user/login", methods=["POST"])
def api_user_login():
    data = request.get_json(silent=True) or {}
    try:
        user_id = _clean_text(data, "user_id", 64)
    except (AttributeError, ValueError) as exc:
        return _json({"status": "fail", "msg": str(exc)}, 400)
    password = data.get("password") or ""
    if not isinstance(password, str) or not password or len(password) > 512:
        return _json({"status": "fail", "msg": "密码格式错误"}, 400)
    if _login_rate_limited(user_id):
        return _json({"status": "fail", "msg": "登录尝试过多，请 10 分钟后再试"}, 429)
    try:
        result = cas_auth.start_login(user_id, password)
    except RuntimeError as exc:
        return _json({"status": "fail", "msg": str(exc)}, 500)
    except Exception:
        app.logger.exception("user login failed")
        return _json({"status": "error", "msg": "登录失败，请稍后重试"}, 500)
    return _handle_login_result(user_id, result)


@app.route("/api/user/login/captcha/refresh", methods=["POST"])
def api_user_login_captcha_refresh():
    data = request.get_json(silent=True) or {}
    try:
        attempt_id = _clean_text(data, "attempt_id", 128)
    except (AttributeError, ValueError) as exc:
        return _json({"status": "fail", "msg": str(exc)}, 400)
    result = cas_auth.refresh_captcha(attempt_id)
    if result.get("status") == "error":
        return _json({"status": "fail", "msg": result.get("message", "获取验证码失败")}, 400)
    return _json({"status": "ok", "captcha_image": result.get("captcha_image", "")})


@app.route("/api/user/login/password", methods=["POST"])
def api_user_login_password():
    data = request.get_json(silent=True) or {}
    try:
        attempt_id = _clean_text(data, "attempt_id", 128)
        captcha = _clean_text(data, "captcha", 16)
    except (AttributeError, ValueError) as exc:
        return _json({"status": "fail", "msg": str(exc)}, 400)
    attempt = cas_auth.get_attempt(attempt_id)
    if attempt is None:
        return _json({"status": "fail", "msg": "登录已过期，请重新开始登录。"}, 400)
    try:
        result = cas_auth.submit_password(attempt_id, captcha)
    except Exception:
        app.logger.exception("user login submit failed")
        return _json({"status": "error", "msg": "登录失败，请稍后重试"}, 500)
    return _handle_login_result(attempt.user_id, result)


@app.route("/api/user/login/sms/send", methods=["POST"])
def api_user_login_sms_send():
    data = request.get_json(silent=True) or {}
    try:
        attempt_id = _clean_text(data, "attempt_id", 128)
        captcha = _clean_text(data, "captcha", 16)
    except (AttributeError, ValueError) as exc:
        return _json({"status": "fail", "msg": str(exc)}, 400)
    result = cas_auth.send_sms_code(attempt_id, captcha)
    if result.get("status") == "error":
        return _json({"status": "fail", "msg": result.get("message", "发送失败")}, 400)
    return _json({"status": "ok", "message": result.get("message", "短信验证码已发送")})


@app.route("/api/user/login/sms", methods=["POST"])
def api_user_login_sms():
    data = request.get_json(silent=True) or {}
    try:
        attempt_id = _clean_text(data, "attempt_id", 128)
        code = _clean_text(data, "code", 16)
    except (AttributeError, ValueError) as exc:
        return _json({"status": "fail", "msg": str(exc)}, 400)
    attempt = cas_auth.get_attempt(attempt_id)
    if attempt is None:
        return _json({"status": "fail", "msg": "登录已过期，请重新开始登录。"}, 400)
    try:
        result = cas_auth.submit_sms_code(attempt_id, code)
    except Exception:
        app.logger.exception("user login sms submit failed")
        return _json({"status": "error", "msg": "登录失败，请稍后重试"}, 500)
    return _handle_login_result(attempt.user_id, result)


# ---------------------------------------------------------------------------
# Web 端扫码登录（CAS 二维码登录，绕过密码与图形验证码）
# 注意：扫码失败（二维码失效、网络错误等）不计入密码登录限流；
# 以下路由一律不调用 _record_login_failure。
# ---------------------------------------------------------------------------

@app.route("/api/user/login/qr/start", methods=["POST"])
def api_user_login_qr_start():
    try:
        result = cas_auth.start_qr_login()
    except RuntimeError as exc:
        return _json({"status": "fail", "msg": str(exc)}, 500)
    except Exception:
        app.logger.exception("user qr login start failed")
        return _json({"status": "error", "msg": "登录失败，请稍后重试"}, 500)
    if result.get("status") == "error":
        return _json({"status": "fail", "msg": result.get("message", "获取二维码失败")}, 400)
    return _json({"status": "ok", "attempt_id": result["attempt_id"],
                  "qr_image": result.get("qr_image", "")})


@app.route("/api/user/login/qr/status", methods=["GET"])
def api_user_login_qr_status():
    args = request.args.to_dict()
    try:
        attempt_id = _clean_text(args, "attempt_id", 128)
    except (AttributeError, ValueError) as exc:
        return _json({"status": "fail", "msg": str(exc)}, 400)
    try:
        result = cas_auth.poll_qr_status(attempt_id)
    except Exception:
        app.logger.exception("user qr login status failed")
        return _json({"status": "error", "msg": "查询失败，请稍后重试"}, 500)
    if result.get("status") == "ok":
        return _finish_login(result.get("user_id", ""), result.get("session") or {},
                             "Web 端扫码登录成功")
    if result.get("status") == "error":
        return _json({"status": "fail", "msg": result.get("message", "扫码失败")}, 400)
    return _json({"status": "ok", **{k: v for k, v in result.items() if k != "session"}})


@app.route("/api/user/login/qr/refresh", methods=["POST"])
def api_user_login_qr_refresh():
    data = request.get_json(silent=True) or {}
    try:
        attempt_id = _clean_text(data, "attempt_id", 128)
    except (AttributeError, ValueError) as exc:
        return _json({"status": "fail", "msg": str(exc)}, 400)
    result = cas_auth.refresh_qr(attempt_id)
    if result.get("status") == "error":
        return _json({"status": "fail", "msg": result.get("message", "获取二维码失败")}, 400)
    return _json({"status": "ok", "attempt_id": result["attempt_id"],
                  "qr_image": result.get("qr_image", "")})


@app.route("/api/user/login/qr/mfa/sms/send", methods=["POST"])
def api_user_login_qr_mfa_sms_send():
    """扫码后落到 reAuth 页时，发短信验证码（多因子认证的短信方式）。"""
    data = request.get_json(silent=True) or {}
    try:
        attempt_id = _clean_text(data, "attempt_id", 128)
    except (AttributeError, ValueError) as exc:
        return _json({"status": "fail", "msg": str(exc)}, 400)
    result = cas_auth.send_mfa_sms(attempt_id)
    if result.get("status") == "error":
        return _json({"status": "fail", "msg": result.get("message", "发送失败")}, 400)
    return _json({"status": "ok", "message": result.get("message", "短信验证码已发送"),
                  "code_time": result.get("code_time", 60)})


@app.route("/api/user/login/qr/mfa/sms/verify", methods=["POST"])
def api_user_login_qr_mfa_sms_verify():
    """提交 reAuth 短信验证码，完成扫码登录。"""
    data = request.get_json(silent=True) or {}
    try:
        attempt_id = _clean_text(data, "attempt_id", 128)
        code = _clean_text(data, "code", 16)
    except (AttributeError, ValueError) as exc:
        return _json({"status": "fail", "msg": str(exc)}, 400)
    try:
        result = cas_auth.submit_mfa_sms(attempt_id, code)
    except Exception:
        app.logger.exception("user qr mfa sms verify failed")
        return _json({"status": "error", "msg": "登录失败，请稍后重试"}, 500)
    if result.get("status") == "ok":
        return _finish_login(result.get("user_id", ""), result.get("session") or {},
                             "Web 端扫码登录成功（短信二步验证）")
    if result.get("status") == "error":
        return _json({"status": "fail", "msg": result.get("message", "验证失败")}, 400)
    return _json({"status": "ok", **{k: v for k, v in result.items() if k != "session"}})


@app.route("/api/user/login/qr/user-id", methods=["POST"])
def api_user_login_qr_user_id():
    """扫码登录成功但学号没从页面提出来时，补填学号完成登录。"""
    data = request.get_json(silent=True) or {}
    try:
        attempt_id = _clean_text(data, "attempt_id", 128)
        user_id = _clean_text(data, "user_id", 64)
    except (AttributeError, ValueError) as exc:
        return _json({"status": "fail", "msg": str(exc)}, 400)
    if not user_id.isdigit() or not 6 <= len(user_id) <= 20:
        return _json({"status": "fail", "msg": "学号格式错误"}, 400)
    try:
        result = cas_auth.complete_qr_login(attempt_id, user_id)
    except Exception:
        app.logger.exception("user qr login complete failed")
        return _json({"status": "error", "msg": "登录失败，请稍后重试"}, 500)
    if result.get("status") == "error":
        return _json({"status": "fail", "msg": result.get("message", "登录失败")}, 400)
    return _finish_login(result.get("user_id", ""), result.get("session") or {},
                         "Web 端扫码登录成功")


@app.route("/api/user/session", methods=["GET"])
@auth.user_login_required
def api_user_session():
    row = db.get_user_session(g.user_id)
    if row is None:
        return _json({"status": "ok", "logged_in": False})
    return _json({
        "status": "ok",
        "logged_in": True,
        "network_mode": row.get("network_mode", ""),
        "expires_at": str(row.get("expires_at") or ""),
    })


@app.route("/api/user/logout", methods=["POST"])
@auth.user_login_required
def api_user_logout():
    db.delete_user_session(g.user_id)
    db.log_activity(g.user_id, "logout", "Web 端退出登录")
    return _json({"status": "ok"})


# ---------------------------------------------------------------------------
# Web 端订座（阶段 3）：楼层 / 分区 / 座位 / 预约 / 取消 / 记录 / 违章
# ---------------------------------------------------------------------------

def _seat_result(result: dict, status: int = 200):
    if result.get("status") == "expired":
        return _json({"status": "fail", "msg": result.get("msg", "登录已过期")}, 401)
    if result.get("status") != "ok":
        return _json({"status": "fail", "msg": result.get("msg", "请求失败")}, 400)
    return _json(result, status)


@app.route("/api/seats/floors", methods=["GET"])
@auth.user_login_required
def api_seats_floors():
    try:
        return _seat_result(seat_api.get_floors(g.user_id))
    except seat_api.NoSession as exc:
        return _json({"status": "fail", "msg": str(exc)}, 401)


@app.route("/api/seats/sub-floors", methods=["GET"])
@auth.user_login_required
def api_seats_sub_floors():
    args = request.args.to_dict()
    try:
        place_wid = _clean_text(args, "place_wid", 64)
        date_str = _clean_text(args, "date", 10)
    except (AttributeError, ValueError) as exc:
        return _json({"status": "fail", "msg": str(exc)}, 400)
    if not place_wid or not date_str:
        return _json({"status": "fail", "msg": "place_wid 与 date 必填"}, 400)
    try:
        return _seat_result(seat_api.get_sub_floors(g.user_id, place_wid, date_str))
    except seat_api.NoSession as exc:
        return _json({"status": "fail", "msg": str(exc)}, 401)


@app.route("/api/seats", methods=["GET"])
@auth.user_login_required
def api_seats():
    args = request.args.to_dict()
    try:
        place_wid = _clean_text(args, "place_wid", 64)
        floor_num = _clean_text(args, "floor_num", 64)
        date_str = _clean_text(args, "date", 10)
        begin = _clean_text(args, "begin", 5)
        end = _clean_text(args, "end", 5)
    except (AttributeError, ValueError) as exc:
        return _json({"status": "fail", "msg": str(exc)}, 400)
    if not all([place_wid, floor_num, date_str, begin, end]):
        return _json({"status": "fail", "msg": "place_wid、floor_num、date、begin、end 必填"}, 400)
    try:
        return _seat_result(seat_api.get_seats(g.user_id, place_wid, floor_num, date_str, begin, end))
    except seat_api.NoSession as exc:
        return _json({"status": "fail", "msg": str(exc)}, 401)


@app.route("/api/seats/book", methods=["POST"])
@auth.user_login_required
def api_seats_book():
    data = request.get_json(silent=True) or {}
    try:
        params = {
            "place_wid": _clean_text(data, "place_wid", 64),
            "floor_wid": _clean_text(data, "floor_wid", 64),
            "floor_num": _clean_text(data, "floor_num", 64),
            "place_name": _clean_text(data, "place_name", 128),
            "seat_wid": _clean_text(data, "seat_wid", 64),
            "seat_num": _clean_text(data, "seat_num", 64),
            "date": _clean_text(data, "date", 10),
            "begin": _clean_text(data, "begin", 5),
            "end": _clean_text(data, "end", 5),
            "user_name": _clean_text(data, "user_name", 64),
            "dept_name": _clean_text(data, "dept_name", 128),
        }
    except (AttributeError, ValueError) as exc:
        return _json({"status": "fail", "msg": str(exc)}, 400)
    required = ["place_wid", "floor_wid", "floor_num", "seat_wid", "seat_num",
                "date", "begin", "end"]
    if not all(params[k] for k in required):
        return _json({"status": "fail", "msg": "预约参数不完整"}, 400)
    try:
        result = seat_api.book_seat(g.user_id, params)
    except seat_api.NoSession as exc:
        return _json({"status": "fail", "msg": str(exc)}, 401)
    if result.get("status") == "expired":
        return _json({"status": "fail", "msg": result.get("msg", "登录已过期")}, 401)
    if result.get("status") == "need_profile":
        return _json({"status": "need_profile", "msg": result.get("msg", "")}, 400)
    if result.get("status") != "ok":
        return _json({"status": "fail", "msg": result.get("msg", "预约失败")}, 400)
    return _json({"status": "ok", "msg": result.get("msg", "预约成功")})


@app.route("/api/seats/records", methods=["GET"])
@auth.user_login_required
def api_seats_records():
    date_str = request.args.get("date", date.today().isoformat())[:10]
    page = max(1, request.args.get("page", 1, type=int))
    try:
        return _seat_result(seat_api.get_records(g.user_id, date_str, page=page))
    except seat_api.NoSession as exc:
        return _json({"status": "fail", "msg": str(exc)}, 401)


@app.route("/api/seats/cancel", methods=["POST"])
@auth.user_login_required
def api_seats_cancel():
    data = request.get_json(silent=True) or {}
    try:
        wid = _clean_text(data, "wid", 64)
        ending_date = _clean_text(data, "ending_date", 32)
        date_str = _clean_text(data, "date", 10)
        seat_num = _clean_text(data, "seat_num", 64)
    except (AttributeError, ValueError) as exc:
        return _json({"status": "fail", "msg": str(exc)}, 400)
    if not wid or not ending_date:
        return _json({"status": "fail", "msg": "wid 与 ending_date 必填"}, 400)
    try:
        result = seat_api.cancel_booking(g.user_id, wid, ending_date, date_str, seat_num)
    except seat_api.NoSession as exc:
        return _json({"status": "fail", "msg": str(exc)}, 401)
    if result.get("status") == "expired":
        return _json({"status": "fail", "msg": result.get("msg", "登录已过期")}, 401)
    if result.get("status") != "ok":
        return _json({"status": "fail", "msg": result.get("msg", "取消失败")}, 400)
    return _json({"status": "ok", "msg": result.get("msg", "取消成功")})


@app.route("/api/seats/violations", methods=["GET"])
@auth.user_login_required
def api_seats_violations():
    try:
        return _seat_result(seat_api.get_violations(g.user_id))
    except seat_api.NoSession as exc:
        return _json({"status": "fail", "msg": str(exc)}, 401)


@app.route("/api/admin/activities", methods=["GET"])
@auth.login_required
def api_admin_activities():
    page = max(1, request.args.get("page", 1, type=int))
    page_size = min(100, max(1, request.args.get("page_size", 20, type=int)))
    user_id = request.args.get("user_id", "").strip()[:64]
    action = request.args.get("action", "").strip()[:32]
    total, rows = db.list_activities(page, page_size, user_id, action)
    return _json({
        "status": "ok", "total": total, "page": page,
        "page_size": page_size, "rows": rows,
    })


@app.route("/api/key", methods=["GET"])
@auth.login_required
def api_get_key():
    return _json({"status": "ok", "key": db.get_license_key()})


@app.route("/api/key", methods=["PUT"])
@auth.login_required
def api_put_key():
    data = request.get_json(silent=True) or {}
    new_key = (data.get("key") or "").strip()
    if not new_key:
        return _json({"status": "fail", "msg": "密钥不能为空"}, 400)
    db.set_license_key(new_key, g.admin_username)
    return _json({"status": "ok", "msg": "已修改"})


@app.route("/api/version", methods=["GET"])
@auth.login_required
def api_get_version():
    min_version = db.get_min_client_version() or config.MIN_CLIENT_VERSION
    return _json({"status": "ok", "min_client_version": min_version})


@app.route("/api/version", methods=["PUT"])
@auth.login_required
def api_put_version():
    data = request.get_json(silent=True) or {}
    try:
        min_version = _clean_text(data, "min_client_version", 32)
        _version_tuple(min_version)
    except (AttributeError, ValueError) as exc:
        return _json({"status": "fail", "msg": str(exc)}, 400)
    db.set_min_client_version(min_version, g.admin_username)
    return _json({"status": "ok", "msg": "已修改"})


@app.route("/api/logs", methods=["GET"])
@auth.login_required
def api_logs():
    page = max(1, request.args.get("page", 1, type=int))
    page_size = min(100, max(1, request.args.get("page_size", 20, type=int)))
    user_id = request.args.get("user_id", "").strip()[:64]
    date_from = request.args.get("date_from", "").strip()
    date_to = request.args.get("date_to", "").strip()
    try:
        if date_from:
            _validate_date(date_from)
        if date_to:
            _validate_date(date_to)
    except ValueError:
        return _json({"status": "fail", "msg": "日期格式应为 YYYY-MM-DD"}, 400)
    total, rows = db.list_bookings(page, page_size, user_id, date_from, date_to)
    return _json({
        "status": "ok", "total": total, "page": page,
        "page_size": page_size, "rows": rows,
    })


@app.route("/api/bans", methods=["GET"])
@auth.login_required
def api_list_bans():
    page = max(1, request.args.get("page", 1, type=int))
    page_size = min(100, max(1, request.args.get("page_size", 20, type=int)))
    keyword = request.args.get("keyword", "").strip()[:64]
    total, rows = db.list_bans(page, page_size, keyword)
    return _json({"status": "ok", "total": total, "page": page, "rows": rows})


@app.route("/api/bans", methods=["POST"])
@auth.login_required
def api_add_ban():
    data = request.get_json(silent=True) or {}
    try:
        user_id = _clean_text(data, "user_id", 64)
    except (AttributeError, ValueError) as exc:
        return _json({"status": "fail", "msg": str(exc)}, 400)
    if not user_id:
        return _json({"status": "fail", "msg": "学号不能为空"}, 400)
    try:
        reason = _clean_text(data, "reason", 255)
        expires_at = _validate_optional_datetime(_clean_text(data, "expires_at", 19))
    except ValueError as exc:
        return _json({"status": "fail", "msg": str(exc)}, 400)
    ban_id = db.add_ban(user_id, reason, expires_at, g.admin_username)
    return _json({"status": "ok", "id": ban_id})


@app.route("/api/bans/<int:ban_id>", methods=["PUT"])
@auth.login_required
def api_update_ban(ban_id):
    data = request.get_json(silent=True) or {}
    fields = {}
    try:
        if "reason" in data:
            fields["reason"] = _clean_text(data, "reason", 255)
        if "expires_at" in data:
            value = _validate_optional_datetime(_clean_text(data, "expires_at", 19))
            fields["expires_at"] = value or None
    except ValueError as exc:
        return _json({"status": "fail", "msg": str(exc)}, 400)
    if "is_active" in data:
        if not isinstance(data["is_active"], bool):
            return _json({"status": "fail", "msg": "is_active 必须为布尔值"}, 400)
        fields["is_active"] = 1 if data["is_active"] else 0
    if not fields:
        return _json({"status": "fail", "msg": "没有可更新字段"}, 400)
    if not db.update_ban(ban_id, **fields):
        return _json({"status": "fail", "msg": "封禁记录不存在"}, 404)
    return _json({"status": "ok"})


@app.route("/api/bans/<int:ban_id>", methods=["DELETE"])
@auth.login_required
def api_delete_ban(ban_id):
    if not db.delete_ban(ban_id):
        return _json({"status": "fail", "msg": "封禁记录不存在"}, 404)
    return _json({"status": "ok"})


@app.route("/api/announcements", methods=["GET"])
@auth.login_required
def api_list_announcements():
    page = max(1, request.args.get("page", 1, type=int))
    page_size = min(100, max(1, request.args.get("page_size", 20, type=int)))
    total, rows = db.list_announcements(page, page_size)
    return _json({"status": "ok", "total": total, "page": page, "rows": rows})


@app.route("/api/announcements", methods=["POST"])
@auth.login_required
def api_add_announcement():
    data = request.get_json(silent=True) or {}
    try:
        title = _clean_text(data, "title", 255)
        content = _clean_text(data, "content", 20000)
    except (AttributeError, ValueError) as exc:
        return _json({"status": "fail", "msg": str(exc)}, 400)
    if not title:
        return _json({"status": "fail", "msg": "标题不能为空"}, 400)
    if not content:
        return _json({"status": "fail", "msg": "内容不能为空"}, 400)
    is_published_flag = data.get("is_published", True)
    if not isinstance(is_published_flag, bool):
        return _json({"status": "fail", "msg": "is_published 必须为布尔值"}, 400)
    announcement_id = db.add_announcement(
        title, content, 1 if is_published_flag else 0, g.admin_username
    )
    return _json({"status": "ok", "id": announcement_id})


@app.route("/api/announcements/<int:announcement_id>", methods=["PUT"])
@auth.login_required
def api_update_announcement(announcement_id):
    data = request.get_json(silent=True) or {}
    fields = {}
    try:
        if "title" in data:
            fields["title"] = _clean_text(data, "title", 255)
        if "content" in data:
            fields["content"] = _clean_text(data, "content", 20000)
    except (AttributeError, ValueError) as exc:
        return _json({"status": "fail", "msg": str(exc)}, 400)
    if "is_published" in data:
        if not isinstance(data["is_published"], bool):
            return _json({"status": "fail", "msg": "is_published 必须为布尔值"}, 400)
        fields["is_published"] = 1 if data["is_published"] else 0
    if not fields:
        return _json({"status": "fail", "msg": "没有可更新字段"}, 400)
    if not db.update_announcement(announcement_id, **fields):
        return _json({"status": "fail", "msg": "公告不存在"}, 404)
    return _json({"status": "ok"})


@app.route("/api/announcements/<int:announcement_id>", methods=["DELETE"])
@auth.login_required
def api_delete_announcement(announcement_id):
    if not db.delete_announcement(announcement_id):
        return _json({"status": "fail", "msg": "公告不存在"}, 404)
    return _json({"status": "ok"})


@app.route("/api/stats", methods=["GET"])
@auth.login_required
def api_stats():
    return _json({"status": "ok", **db.get_stats()})


# ---------------------------------------------------------------------------
# 静态托管 Vue3 构建产物（SPA fallback）
# ---------------------------------------------------------------------------

@app.route("/admin", defaults={"path": ""})
@app.route("/admin/<path:path>")
def admin_spa(path):
    """后台管理 SPA（server/frontend 的构建产物）。"""
    if path and os.path.isfile(os.path.join(ADMIN_DIST_DIR, path)):
        return send_from_directory(ADMIN_DIST_DIR, path)
    index = os.path.join(ADMIN_DIST_DIR, "index.html")
    if os.path.isfile(index):
        return send_from_directory(ADMIN_DIST_DIR, "index.html")
    return "后台前端未构建：请先运行 server/frontend/ 的 npm run build", 503


@app.route("/", defaults={"path": ""})
@app.route("/<path:path>")
def spa(path):
    # API / 公开接口不在静态托管范围内
    if path.startswith((
        "api/", "check_key", "log_booking", "health", "logs", "admin",
    )):
        return _json({"status": "fail", "msg": "Not Found"}, 404)

    if path and os.path.isfile(os.path.join(WEB_DIST_DIR, path)):
        return send_from_directory(WEB_DIST_DIR, path)

    index = os.path.join(WEB_DIST_DIR, "index.html")
    if os.path.isfile(index):
        return send_from_directory(WEB_DIST_DIR, "index.html")
    return "前端未构建：请先运行 web/ 的 npm run build", 503


if __name__ == "__main__":
    db.init_db()
    app.run(host="0.0.0.0", port=5000, debug=False)
