from alembic import context
from sqlalchemy import create_engine

from app import config, models  # noqa: F401
from app.db import Base

target_metadata = Base.metadata


def run():
    url = context.config.attributes.get("url") or config.DATABASE_URL
    if context.is_offline_mode():
        context.configure(url=url, target_metadata=target_metadata, literal_binds=True)
        with context.begin_transaction():
            context.run_migrations()
        return
    engine = create_engine(url)
    with engine.connect() as conn:
        context.configure(connection=conn, target_metadata=target_metadata, compare_type=True)
        with context.begin_transaction():
            context.run_migrations()


run()
