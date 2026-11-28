import os
import tempfile

os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://estim:estim@localhost:5432/estimating_test")
os.environ["STORAGE_DIR"] = tempfile.mkdtemp(prefix="estim-test-")

import pytest  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app import db as dbmod  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def database():
    eng = dbmod.engine
    with eng.begin() as c:
        c.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public;"))
    cfg = Config(os.path.join(os.path.dirname(__file__), "..", "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(os.path.dirname(__file__), "..", "migrations"))
    cfg.attributes["url"] = os.environ["DATABASE_URL"]
    command.upgrade(cfg, "head")
    from app.seed import seed
    with dbmod.SessionLocal() as s:
        seed(s)
    yield
