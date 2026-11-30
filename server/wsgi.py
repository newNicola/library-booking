"""Production WSGI entry point with fail-fast database initialization."""

from . import config, db
from .app import app  # noqa: F401 - exported for Gunicorn

# 先建表/播种，再校验：运行时校验（密钥、管理员）依赖播种后的数据库状态。
db.init_db()
config.validate_production_config()
config.validate_runtime_state(db.get_license_key(), db.count_admins())
