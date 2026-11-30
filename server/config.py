"""集中读取环境变量，拼出数据库连接串与各项密钥。

支持从 server/.env 读取（python-dotenv，可选安装）。所有敏感配置一律走环境变量，
绝不硬编码进代码。
"""

import os

try:
    from dotenv import load_dotenv

    load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))
except Exception:
    pass


def _env(key: str, default: str = "") -> str:
    return os.environ.get(key, default).strip()


# -- 数据库 --
DB_HOST = _env("DB_HOST", "127.0.0.1")
DB_PORT = _env("DB_PORT", "3306")
DB_USER = _env("DB_USER", "root")
DB_PASSWORD = _env("DB_PASSWORD", "")
DB_NAME = _env("DB_NAME", "library_seat")

# -- JWT（后台管理登录态）--
JWT_SECRET = _env("JWT_SECRET", "")
JWT_EXPIRE_HOURS = int(_env("JWT_EXPIRE_HOURS", "24") or 24)

# -- Web 端用户会话加密（Fernet 密钥，阶段 2 用户登录必需）--
# 生成：python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
SESSION_ENCRYPTION_KEY = _env("SESSION_ENCRYPTION_KEY", "")
# 阶段 2 用户登录上线前可不设；一旦设置，必须是 ≥32 字符且与 JWT_SECRET 不同的强随机串。
USER_JWT_SECRET = _env("USER_JWT_SECRET", "")
USER_JWT_EXPIRE_HOURS = int(_env("USER_JWT_EXPIRE_HOURS", "24") or 24)

# -- Web 端登录网络模式：direct（直连 CAS + ehall，默认）| webvpn（经 WebVPN 代理）--
# 2026-11-30：服务器 IP 被学校 WebVPN 网关 403 拦截，直连 CAS 实测可达，
# 故默认改为直连；webvpn 模式保留作回退（改回 webvpn 即可）。
SERVER_NETWORK_MODE = _env("SERVER_NETWORK_MODE", "direct").strip().lower()
if SERVER_NETWORK_MODE not in ("direct", "webvpn"):
    SERVER_NETWORK_MODE = "direct"

# -- 密钥播种（首次启动写入 app_config，之后以库为准）--
LICENSE_KEY = _env("LICENSE_KEY", "")

# -- 管理员播种（admins 表为空时用）--
ADMIN_USERNAME = _env("ADMIN_USERNAME", "")
ADMIN_PASSWORD = _env("ADMIN_PASSWORD", "")
MIN_CLIENT_VERSION = _env("MIN_CLIENT_VERSION", "6.0")

# -- 旧版 /logs 简单页面查看密钥（可选）--
LOG_VIEW_KEY = _env("LOG_VIEW_KEY", "")


def validate_admin_password(password: str) -> None:
    """播种管理员时的密码强度要求（至少 8 字符）。

    只在 admins 表为空、需要播种首个管理员时调用；已有管理员的部署不受影响。
    """
    if len(password or "") < 8:
        raise RuntimeError(
            "ADMIN_PASSWORD 过短（至少 8 字符），请改用强密码。"
        )


def validate_runtime_state(license_key: str, admin_count: int) -> None:
    """启动后（init_db 之后）的运行时校验：密钥与管理员必须已就绪。

    由 server/wsgi.py 在建表/播种完成后调用，缺失则拒绝启动，避免服务
    以“密钥未配 / 无人能登录后台”的状态对外提供服务。
    """
    if not (license_key or "").strip():
        raise RuntimeError(
            "LICENSE_KEY 未配置且数据库中无密钥，客户端密钥校验无法工作，"
            "请配置 LICENSE_KEY 后重启。"
        )
    if admin_count <= 0:
        raise RuntimeError(
            "admins 表中没有任何管理员账号，请设置 ADMIN_USERNAME/ADMIN_PASSWORD "
            "后重启播种。"
        )


def validate_production_config() -> None:
    """Fail fast when a required production secret is missing or too weak.

    Called from ``server/wsgi.py`` (the Gunicorn entry point) so a
    misconfigured deployment refuses to start instead of silently issuing
    forgeable JWT tokens.
    """
    if len(JWT_SECRET) < 32:
        raise RuntimeError(
            "JWT_SECRET 未设置或过短（至少 32 字符）。生产环境必须配置强随机值，"
            "否则后台登录 token 可被伪造，请检查 server/.env。"
        )
    if USER_JWT_SECRET:
        if len(USER_JWT_SECRET) < 32:
            raise RuntimeError(
                "USER_JWT_SECRET 未设置或过短（至少 32 字符）。生产环境必须配置强随机值，"
                "否则 Web 端用户登录 token 可被伪造，请检查 server/.env。"
            )
        if USER_JWT_SECRET == JWT_SECRET:
            raise RuntimeError(
                "USER_JWT_SECRET 必须与 JWT_SECRET 不同，用户 token 与管理员 token "
                "必须分开签发。"
            )
    if SESSION_ENCRYPTION_KEY:
        import base64

        try:
            raw = base64.urlsafe_b64decode(SESSION_ENCRYPTION_KEY.encode())
        except Exception as exc:
            raise RuntimeError("SESSION_ENCRYPTION_KEY 不是合法的 Fernet 密钥。") from exc
        if len(raw) != 32:
            raise RuntimeError("SESSION_ENCRYPTION_KEY 不是合法的 Fernet 密钥（须为 32 字节）。")

