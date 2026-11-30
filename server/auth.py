"""管理员鉴权：密码哈希 + JWT 签发/校验 + login_required 装饰器。"""

import datetime
import functools

import jwt
from flask import g, jsonify, request
from werkzeug.security import check_password_hash, generate_password_hash

from . import config


def hash_password(password: str) -> str:
    return generate_password_hash(password)


def check_password(password_hash: str, password: str) -> bool:
    return check_password_hash(password_hash, password)


def make_token(username: str) -> str:
    """签发管理员 token。payload 带 role=admin，与用户 token 严格区分。"""
    now = datetime.datetime.now(datetime.timezone.utc)
    payload = {
        "sub": username,
        "role": "admin",
        "iat": now,
        "exp": now + datetime.timedelta(hours=config.JWT_EXPIRE_HOURS),
    }
    return jwt.encode(payload, config.JWT_SECRET, algorithm="HS256")


def decode_token(token: str):
    return jwt.decode(token, config.JWT_SECRET, algorithms=["HS256"])


def make_user_token(user_id: str) -> str:
    """签发 Web 端用户 token（学号为 sub），用 USER_JWT_SECRET 单独签发。

    与管理员 token 密钥、role 均不同，两个 token 永远不能互通。
    USER_JWT_SECRET 未配置时直接拒绝签发。
    """
    if not config.USER_JWT_SECRET:
        raise RuntimeError("USER_JWT_SECRET 未配置，Web 端用户登录不可用。")
    now = datetime.datetime.now(datetime.timezone.utc)
    payload = {
        "sub": user_id,
        "role": "user",
        "iat": now,
        "exp": now + datetime.timedelta(hours=config.USER_JWT_EXPIRE_HOURS),
    }
    return jwt.encode(payload, config.USER_JWT_SECRET, algorithm="HS256")


def decode_user_token(token: str):
    return jwt.decode(token, config.USER_JWT_SECRET, algorithms=["HS256"])


def login_required(fn):
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        auth = request.headers.get("Authorization", "")
        if not auth.startswith("Bearer "):
            return jsonify(status="fail", msg="未登录"), 401
        token = auth[len("Bearer "):].strip()
        try:
            payload = decode_token(token)
        except Exception:
            return jsonify(status="fail", msg="登录已过期，请重新登录"), 401
        if payload.get("role") != "admin":
            return jsonify(status="fail", msg="未登录"), 401
        g.admin_username = payload.get("sub", "")
        return fn(*args, **kwargs)
    return wrapper


def user_login_required(fn):
    """Web 端用户鉴权：只接受 role=user 的用户 token，g.user_id 为学号。"""
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        auth = request.headers.get("Authorization", "")
        if not auth.startswith("Bearer "):
            return jsonify(status="fail", msg="未登录"), 401
        token = auth[len("Bearer "):].strip()
        try:
            payload = decode_user_token(token)
        except Exception:
            return jsonify(status="fail", msg="登录已过期，请重新登录"), 401
        if payload.get("role") != "user":
            return jsonify(status="fail", msg="未登录"), 401
        g.user_id = payload.get("sub", "")
        return fn(*args, **kwargs)
    return wrapper


