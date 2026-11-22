"""Production WSGI entry point with fail-fast database initialization."""

from . import config, db
from .app import app  # noqa: F401 - exported for Gunicorn

config.validate_production_config()
db.init_db()
