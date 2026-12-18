from alembic import context
from gosdoc.core.config import get_settings
from gosdoc.core.db import Base
from gosdoc.docs_check import models as _docs  # noqa: F401 — регистрирует таблицы модулей
from gosdoc.letters import models as _letters  # noqa: F401
from gosdoc.rck import models as _rck  # noqa: F401
from gosdoc.tables import models as _tables  # noqa: F401
from sqlalchemy import create_engine

target_metadata = Base.metadata
url = context.config.attributes.get("database_url") or get_settings().database_url

if context.is_offline_mode():
    context.configure(url=url, target_metadata=target_metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()
else:
    with create_engine(url).connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()
