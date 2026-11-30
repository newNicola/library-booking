"""数据库访问层：建表、密钥/管理员播种，以及全部数据读写函数。

使用 SQLAlchemy Core（text() + 参数绑定），仅 engine + 连接池，不引入 ORM 模型。
所有 SQL 收敛在本文件，未来换存储实现只改这里。
"""

import datetime
import logging

from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL

from . import config

log = logging.getLogger(__name__)

engine = create_engine(
    URL.create(
        "mysql+pymysql",
        username=config.DB_USER,
        password=config.DB_PASSWORD,
        host=config.DB_HOST,
        port=int(config.DB_PORT),
        database=config.DB_NAME,
        query={"charset": "utf8mb4"},
    ),
    pool_pre_ping=True,
    pool_recycle=3600,
    pool_timeout=10,
    connect_args={"connect_timeout": 5},
    echo=False,
)


def init_db() -> None:
    """建表 + 播种密钥与默认管理员。服务启动时调用一次。"""
    ddl = [
        """
        CREATE TABLE IF NOT EXISTS admins (
          id            INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
          username      VARCHAR(64)  NOT NULL UNIQUE,
          password_hash VARCHAR(255) NOT NULL,
          created_at    DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
          last_login_at DATETIME     NULL
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
        """,
        """
        CREATE TABLE IF NOT EXISTS app_config (
          config_key   VARCHAR(64)  PRIMARY KEY,
          config_value VARCHAR(512) NOT NULL,
          updated_at   DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP
                                     ON UPDATE CURRENT_TIMESTAMP,
          updated_by   VARCHAR(64)  NULL
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
        """,
        """
        CREATE TABLE IF NOT EXISTS bookings (
          id         BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
          created_at DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
          user_id    VARCHAR(64)  NULL,
          user_name  VARCHAR(128) NULL,
          dept_name  VARCHAR(128) NULL,
          place_name VARCHAR(128) NULL,
          floor      VARCHAR(64)  NULL,
          seat       VARCHAR(64)  NULL,
          date       DATE         NULL,
          begin      TIME         NULL,
          end        TIME         NULL,
          source     VARCHAR(16)  NOT NULL DEFAULT 'desktop',
          status     VARCHAR(16)  NOT NULL DEFAULT 'ok',
          KEY idx_user_id    (user_id),
          KEY idx_date_id    (date, id),
          KEY idx_created_at (created_at)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
        """,
        """
        CREATE TABLE IF NOT EXISTS bans (
          id         INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
          user_id    VARCHAR(64)  NOT NULL UNIQUE,
          reason     VARCHAR(255) NULL,
          is_active  TINYINT(1)   NOT NULL DEFAULT 1,
          expires_at DATETIME     NULL,
          created_at DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
          created_by VARCHAR(64)  NULL,
          KEY idx_active (is_active)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
        """,
        """
        CREATE TABLE IF NOT EXISTS announcements (
          id           INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
          title        VARCHAR(255) NOT NULL,
          content      TEXT         NOT NULL,
          is_published TINYINT(1)   NOT NULL DEFAULT 1,
          created_at   DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
          updated_at   DATETIME     NULL,
          created_by   VARCHAR(64)  NULL,
          KEY idx_published (is_published, id)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
        """,
        """
        CREATE TABLE IF NOT EXISTS user_sessions (
          user_id      VARCHAR(64)  NOT NULL PRIMARY KEY,
          enc_cookies  TEXT         NOT NULL,
          webvpn_token VARCHAR(128) NULL,
          network_mode VARCHAR(16)  NOT NULL DEFAULT 'webvpn',
          expires_at   DATETIME     NULL,
          updated_at   DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP
                                 ON UPDATE CURRENT_TIMESTAMP
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
        """,
        """
        CREATE TABLE IF NOT EXISTS user_activities (
          id         BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
          created_at DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
          user_id    VARCHAR(64)  NULL,
          action     VARCHAR(32)  NOT NULL,
          detail     VARCHAR(512) NULL,
          source     VARCHAR(16)  NOT NULL DEFAULT 'web',
          KEY idx_user_created (user_id, created_at),
          KEY idx_action_created (action, created_at)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
        """,
    ]
    with engine.begin() as conn:
        for stmt in ddl:
            conn.execute(text(stmt))

        # 兼容性：已部署的旧库没有 bookings.source/status 列时补上；
        # 新安装的 CREATE TABLE 已含这两列时跳过。只做加法，不动旧数据。
        _ensure_bookings_columns(conn)

        # 播种密钥：无 license_key 行时，用环境变量 LICENSE_KEY 兜底
        row = conn.execute(
            text("SELECT config_value FROM app_config WHERE config_key='license_key'")
        ).first()
        if row is None:
            conn.execute(
                text(
                    "INSERT INTO app_config (config_key, config_value, updated_by) "
                    "VALUES ('license_key', :v, 'system')"
                ),
                {"v": config.LICENSE_KEY},
            )
            log.info("seeded license_key from env (empty if LICENSE_KEY unset)")

        # 播种最低客户端版本：无 min_client_version 行时，用环境变量兜底
        row = conn.execute(
            text("SELECT config_value FROM app_config WHERE config_key='min_client_version'")
        ).first()
        if row is None:
            conn.execute(
                text(
                    "INSERT INTO app_config (config_key, config_value, updated_by) "
                    "VALUES ('min_client_version', :v, 'system')"
                ),
                {"v": config.MIN_CLIENT_VERSION},
            )
            log.info("seeded min_client_version from env")

        # 播种管理员：admins 表为空且设置了 ADMIN_USERNAME/PASSWORD
        if config.ADMIN_USERNAME and config.ADMIN_PASSWORD:
            from .auth import hash_password

            exists = conn.execute(
                text("SELECT 1 FROM admins LIMIT 1")
            ).first()
            if exists is None:
                config.validate_admin_password(config.ADMIN_PASSWORD)
                conn.execute(
                    text(
                        "INSERT INTO admins (username, password_hash) "
                        "VALUES (:u, :p)"
                    ),
                    {
                        "u": config.ADMIN_USERNAME,
                        "p": hash_password(config.ADMIN_PASSWORD),
                    },
                )
                log.info("seeded default admin %s", config.ADMIN_USERNAME)
            elif conn.execute(
                text("SELECT 1 FROM admins WHERE username=:u"),
                {"u": config.ADMIN_USERNAME},
            ).first() is None:
                log.warning(
                    "ADMIN_USERNAME=%s 不存在且 admins 表非空，跳过播种",
                    config.ADMIN_USERNAME,
                )


def _ensure_bookings_columns(conn) -> None:
    """已部署旧库补列：bookings.source/status 缺失时才 ALTER（幂等）。"""
    rows = conn.execute(
        text(
            "SELECT COLUMN_NAME FROM information_schema.COLUMNS "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'bookings'"
        )
    ).fetchall()
    existing = {row[0] for row in rows}
    if "source" not in existing:
        conn.execute(
            text("ALTER TABLE bookings ADD COLUMN source VARCHAR(16) NOT NULL DEFAULT 'desktop'")
        )
        log.info("added bookings.source column")
    if "status" not in existing:
        conn.execute(
            text("ALTER TABLE bookings ADD COLUMN status VARCHAR(16) NOT NULL DEFAULT 'ok'")
        )
        log.info("added bookings.status column")


def check_health() -> bool:
    """Return whether the database can serve a trivial query."""
    try:
        with engine.connect() as conn:
            return conn.execute(text("SELECT 1")).scalar() == 1
    except Exception:
        log.exception("database health check failed")
        return False


# ---------------------------------------------------------------------------
# 密钥
# ---------------------------------------------------------------------------

def get_license_key() -> str:
    with engine.connect() as conn:
        row = conn.execute(
            text("SELECT config_value FROM app_config WHERE config_key='license_key'")
        ).first()
        return (row[0] if row else "") or ""


def set_license_key(value: str, updated_by: str) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO app_config (config_key, config_value, updated_by) "
                "VALUES ('license_key', :v, :by) "
                "ON DUPLICATE KEY UPDATE config_value=:v, updated_by=:by"
            ),
            {"v": value, "by": updated_by},
        )


def get_min_client_version() -> str:
    with engine.connect() as conn:
        row = conn.execute(
            text("SELECT config_value FROM app_config WHERE config_key='min_client_version'")
        ).first()
        return (row[0] if row else "") or ""


def set_min_client_version(value: str, updated_by: str) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO app_config (config_key, config_value, updated_by) "
                "VALUES ('min_client_version', :v, :by) "
                "ON DUPLICATE KEY UPDATE config_value=:v, updated_by=:by"
            ),
            {"v": value, "by": updated_by},
        )


# ---------------------------------------------------------------------------
# 预约日志
# ---------------------------------------------------------------------------

_BOOKING_FIELDS = (
    "user_id", "user_name", "dept_name", "place_name",
    "floor", "seat", "date", "begin", "end",
)


def insert_booking(payload: dict) -> None:
    values = {f: payload.get(f, "") for f in _BOOKING_FIELDS}
    values["source"] = payload.get("source", "desktop")
    values["status"] = payload.get("status", "ok")
    fields = list(_BOOKING_FIELDS) + ["source", "status"]
    cols = ", ".join(fields)
    phs = ", ".join(f":{f}" for f in fields)
    with engine.begin() as conn:
        conn.execute(text(f"INSERT INTO bookings ({cols}) VALUES ({phs})"), values)


def mark_booking_cancelled(user_id: str, date_str: str, seat_num: str) -> None:
    """把本地一条已预约记录标为已取消（找不到也不报错）。"""
    with engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE bookings SET status='cancelled' "
                "WHERE user_id=:u AND date=:d AND seat=:s AND status='ok'"
            ),
            {"u": user_id, "d": date_str, "s": seat_num},
        )


def _serialize_row(row) -> dict:
    result = dict(row)
    for key, value in result.items():
        if isinstance(value, datetime.datetime):
            result[key] = value.isoformat(sep=" ", timespec="seconds")
        elif isinstance(value, datetime.time):
            result[key] = value.isoformat(timespec="minutes")
        elif isinstance(value, datetime.date):
            result[key] = value.isoformat()
        elif isinstance(value, datetime.timedelta):
            total_seconds = int(value.total_seconds())
            hours, rem = divmod(total_seconds, 3600)
            minutes, seconds = divmod(rem, 60)
            result[key] = f"{hours:02d}:{minutes:02d}:{seconds:02d}"
    return result


def list_bookings(page: int, page_size: int, user_id: str,
                  date_from: str, date_to: str) -> tuple:
    """返回 (total, rows)。rows 为 dict 列表。"""
    where = []
    params = {}
    if user_id:
        where.append("user_id LIKE :user_id")
        params["user_id"] = f"{user_id}%"
    if date_from:
        where.append("date >= :date_from")
        params["date_from"] = date_from
    if date_to:
        where.append("date <= :date_to")
        params["date_to"] = date_to
    where_sql = (" WHERE " + " AND ".join(where)) if where else ""

    with engine.connect() as conn:
        total = conn.execute(
            text(f"SELECT COUNT(*) FROM bookings{where_sql}"), params
        ).scalar()
        offset = (page - 1) * page_size
        rows = conn.execute(
            text(
                f"SELECT id, created_at, user_id, user_name, dept_name, place_name, "
                f"floor, seat, date, begin, end "
                f"FROM bookings{where_sql} "
                f"ORDER BY id DESC LIMIT :limit OFFSET :offset"
            ),
            {**params, "limit": page_size, "offset": offset},
        ).mappings().all()
        return total, [_serialize_row(r) for r in rows]


# ---------------------------------------------------------------------------
# 封禁
# ---------------------------------------------------------------------------

def is_banned(user_id: str) -> bool:
    if not user_id:
        return False
    with engine.connect() as conn:
        row = conn.execute(
            text(
                "SELECT 1 FROM bans WHERE user_id=:u AND is_active=1 "
                "AND (expires_at IS NULL OR expires_at > NOW()) LIMIT 1"
            ),
            {"u": user_id},
        ).first()
        return row is not None


def list_bans(page: int, page_size: int, keyword: str) -> tuple:
    where = []
    params = {}
    if keyword:
        where.append("user_id LIKE :kw")
        params["kw"] = f"{keyword}%"
    where_sql = (" WHERE " + " AND ".join(where)) if where else ""

    with engine.connect() as conn:
        total = conn.execute(
            text(f"SELECT COUNT(*) FROM bans{where_sql}"), params
        ).scalar()
        offset = (page - 1) * page_size
        rows = conn.execute(
            text(
                f"SELECT id, user_id, reason, "
                f"CASE WHEN is_active=1 AND (expires_at IS NULL OR expires_at > NOW()) "
                f"THEN 1 ELSE 0 END AS is_active, "
                f"expires_at, created_at, created_by "
                f"FROM bans{where_sql} ORDER BY id DESC LIMIT :limit OFFSET :offset"
            ),
            {**params, "limit": page_size, "offset": offset},
        ).mappings().all()
        return total, [_serialize_row(r) for r in rows]


def add_ban(user_id: str, reason: str, expires_at: str, created_by: str) -> int:
    """新增封禁；若该学号已存在则翻转 is_active=1 并更新原因/到期时间。返回 ban id。"""
    exp = expires_at or None
    with engine.begin() as conn:
        existing = conn.execute(
            text("SELECT id FROM bans WHERE user_id=:u"), {"u": user_id}
        ).first()
        if existing is None:
            result = conn.execute(
                text(
                    "INSERT INTO bans (user_id, reason, is_active, expires_at, created_by) "
                    "VALUES (:u, :r, 1, :e, :by)"
                ),
                {"u": user_id, "r": reason, "e": exp, "by": created_by},
            )
            return result.lastrowid
        conn.execute(
            text(
                "UPDATE bans SET is_active=1, reason=:r, expires_at=:e, created_by=:by "
                "WHERE id=:id"
            ),
            {"r": reason, "e": exp, "by": created_by, "id": existing[0]},
        )
        return existing[0]


def update_ban(ban_id: int, **fields) -> bool:
    allowed = {"reason", "expires_at", "is_active"}
    sets = [f"{k}=:{k}" for k in fields if k in allowed]
    if not sets:
        return False
    params = {k: v for k, v in fields.items() if k in allowed}
    params["id"] = ban_id
    with engine.begin() as conn:
        result = conn.execute(
            text(f"UPDATE bans SET {', '.join(sets)} WHERE id=:id"), params
        )
        return result.rowcount > 0


def delete_ban(ban_id: int) -> bool:
    """软删：置 is_active=0。"""
    with engine.begin() as conn:
        result = conn.execute(text("UPDATE bans SET is_active=0 WHERE id=:id"), {"id": ban_id})
        return result.rowcount > 0


# ---------------------------------------------------------------------------
# 公告
# ---------------------------------------------------------------------------

def list_public_announcements(limit: int = 100) -> list:
    """已发布公告，最新在前（供客户端拉取）。"""
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT id, title, content, created_at, updated_at "
                "FROM announcements WHERE is_published=1 "
                "ORDER BY id DESC LIMIT :limit"
            ),
            {"limit": limit},
        ).mappings().all()
        return [_serialize_row(r) for r in rows]


def list_announcements(page: int, page_size: int) -> tuple:
    """全部公告（含未发布），分页，最新在前。返回 (total, rows)。"""
    with engine.connect() as conn:
        total = conn.execute(text("SELECT COUNT(*) FROM announcements")).scalar()
        offset = (page - 1) * page_size
        rows = conn.execute(
            text(
                "SELECT id, title, content, is_published, created_at, updated_at, created_by "
                "FROM announcements ORDER BY id DESC LIMIT :limit OFFSET :offset"
            ),
            {"limit": page_size, "offset": offset},
        ).mappings().all()
        return total, [_serialize_row(r) for r in rows]


def add_announcement(title: str, content: str, is_published: int, created_by: str) -> int:
    with engine.begin() as conn:
        result = conn.execute(
            text(
                "INSERT INTO announcements (title, content, is_published, created_by) "
                "VALUES (:t, :c, :p, :by)"
            ),
            {"t": title, "c": content, "p": is_published, "by": created_by},
        )
        return result.lastrowid


def update_announcement(announcement_id: int, **fields) -> bool:
    allowed = {"title", "content", "is_published"}
    sets = [f"{k}=:{k}" for k in fields if k in allowed]
    if not sets:
        return False
    params = {k: v for k, v in fields.items() if k in allowed}
    params["id"] = announcement_id
    with engine.begin() as conn:
        result = conn.execute(
            text(f"UPDATE announcements SET {', '.join(sets)} WHERE id=:id"), params
        )
        return result.rowcount > 0


def delete_announcement(announcement_id: int) -> bool:
    with engine.begin() as conn:
        result = conn.execute(
            text("DELETE FROM announcements WHERE id=:id"), {"id": announcement_id}
        )
        return result.rowcount > 0


# ---------------------------------------------------------------------------
# 管理员
# ---------------------------------------------------------------------------

def get_admin(username: str):
    with engine.connect() as conn:
        row = conn.execute(
            text("SELECT id, username, password_hash FROM admins WHERE username=:u"),
            {"u": username},
        ).first()
        return row


def count_admins() -> int:
    with engine.connect() as conn:
        return conn.execute(text("SELECT COUNT(*) FROM admins")).scalar() or 0


def create_admin(username: str, password_hash: str) -> None:
    with engine.begin() as conn:
        conn.execute(
            text("INSERT INTO admins (username, password_hash) VALUES (:u, :p)"),
            {"u": username, "p": password_hash},
        )


def touch_admin_login(username: str) -> None:
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE admins SET last_login_at=NOW() WHERE username=:u"),
            {"u": username},
        )


# ---------------------------------------------------------------------------
# 统计
# ---------------------------------------------------------------------------

def get_stats() -> dict:
    with engine.connect() as conn:
        today = datetime.date.today().isoformat()
        today_bookings = conn.execute(
            text("SELECT COUNT(*) FROM bookings WHERE date=:d"), {"d": today}
        ).scalar()
        total_bookings = conn.execute(
            text("SELECT COUNT(*) FROM bookings")
        ).scalar()
        active_bans = conn.execute(
            text(
                "SELECT COUNT(*) FROM bans WHERE is_active=1 "
                "AND (expires_at IS NULL OR expires_at > NOW())"
            )
        ).scalar()
        total_bans = conn.execute(
            text("SELECT COUNT(*) FROM bans")
        ).scalar()
        return {
            "today_bookings": today_bookings,
            "total_bookings": total_bookings,
            "active_bans": active_bans,
            "total_bans": total_bans,
        }


# ---------------------------------------------------------------------------
# Web 端用户会话（Cookie 已加密，只存密文）
# ---------------------------------------------------------------------------

def save_user_session(user_id: str, enc_cookies: str, webvpn_token: str,
                      network_mode: str, expires_at: str) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO user_sessions "
                "(user_id, enc_cookies, webvpn_token, network_mode, expires_at) "
                "VALUES (:u, :c, :t, :m, :e) "
                "ON DUPLICATE KEY UPDATE enc_cookies=:c, webvpn_token=:t, "
                "network_mode=:m, expires_at=:e"
            ),
            {"u": user_id, "c": enc_cookies, "t": webvpn_token or None,
             "m": network_mode, "e": expires_at or None},
        )


def get_user_session(user_id: str):
    """返回一行 user_sessions（dict），没有则返回 None。"""
    with engine.connect() as conn:
        row = conn.execute(
            text("SELECT * FROM user_sessions WHERE user_id=:u"), {"u": user_id}
        ).mappings().first()
        return dict(row) if row else None


def delete_user_session(user_id: str) -> None:
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM user_sessions WHERE user_id=:u"), {"u": user_id})


# ---------------------------------------------------------------------------
# 用户使用活动（后台可查：谁、什么时候、做了什么）
# ---------------------------------------------------------------------------

def log_activity(user_id: str, action: str, detail: str = "", source: str = "web") -> None:
    """记一条用户活动；写库失败只记日志，不阻断主流程。"""
    try:
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO user_activities (user_id, action, detail, source) "
                    "VALUES (:u, :a, :d, :s)"
                ),
                {"u": user_id or None, "a": action, "d": (detail or "")[:512], "s": source},
            )
    except Exception:
        log.warning("log_activity failed", exc_info=True)


def list_activities(page: int, page_size: int, user_id: str = "",
                    action: str = ""):
    """分页查活动（最新在前），返回 (total, rows)。"""
    where = []
    params: dict = {}
    if user_id:
        where.append("user_id=:u")
        params["u"] = user_id
    if action:
        where.append("action=:a")
        params["a"] = action
    clause = ("WHERE " + " AND ".join(where)) if where else ""
    with engine.connect() as conn:
        total = conn.execute(
            text(f"SELECT COUNT(*) FROM user_activities {clause}"), params
        ).scalar() or 0
        params["limit"] = page_size
        params["offset"] = (page - 1) * page_size
        rows = conn.execute(
            text(
                "SELECT id, created_at, user_id, action, detail, source "
                "FROM user_activities "
                f"{clause} ORDER BY id DESC LIMIT :limit OFFSET :offset"
            ),
            params,
        ).mappings().all()
        return total, [_serialize_row(dict(r)) for r in rows]
