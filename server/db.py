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
    ]
    with engine.begin() as conn:
        for stmt in ddl:
            conn.execute(text(stmt))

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
    cols = ", ".join(_BOOKING_FIELDS)
    phs = ", ".join(f":{f}" for f in _BOOKING_FIELDS)
    with engine.begin() as conn:
        conn.execute(text(f"INSERT INTO bookings ({cols}) VALUES ({phs})"), values)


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
