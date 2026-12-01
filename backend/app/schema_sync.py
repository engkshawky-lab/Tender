"""Startup schema sync for existing databases (e.g. a deployed PostgreSQL on Railway).
create_all() creates missing tables but never alters existing ones, so new columns added in later
versions are added here with ALTER TABLE … ADD COLUMN (nullable / with default). It only adds and widens,
never drops or narrows. For larger changes use a migration tool (Alembic)."""
import logging

from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine

from .db import Base

log = logging.getLogger("schema_sync")


def _default_sql(col, dialect: str) -> str:
    d = col.default
    if d is None or not getattr(d, "is_scalar", False):
        return ""
    v = d.arg
    if isinstance(v, bool):
        return f" DEFAULT {'TRUE' if v else 'FALSE'}" if dialect == "postgresql" else f" DEFAULT {int(v)}"
    if isinstance(v, (int, float)):
        return f" DEFAULT {v}"
    if isinstance(v, str):
        return " DEFAULT '" + v.replace("'", "''") + "'"
    return ""


def sync(engine: Engine) -> list[str]:
    done = []
    insp = inspect(engine)
    dialect = engine.dialect.name
    existing_tables = set(insp.get_table_names())
    with engine.begin() as conn:
        for table in Base.metadata.sorted_tables:
            if table.name not in existing_tables:
                continue
            have = {c["name"]: c for c in insp.get_columns(table.name)}
            for col in table.columns:
                if col.name not in have:
                    ddl = col.type.compile(dialect=engine.dialect)
                    stmt = f'ALTER TABLE {table.name} ADD COLUMN {col.name} {ddl}{_default_sql(col, dialect)}'
                    conn.execute(text(stmt))
                    done.append(stmt)
                elif dialect == "postgresql" and hasattr(col.type, "scale") and getattr(col.type, "scale", None):
                    cur = have[col.name]["type"]
                    if getattr(cur, "scale", None) is not None and cur.scale < col.type.scale:
                        stmt = f"ALTER TABLE {table.name} ALTER COLUMN {col.name} TYPE {col.type.compile(dialect=engine.dialect)}"
                        conn.execute(text(stmt))
                        done.append(stmt)
    for s in done:
        log.warning("schema sync: %s", s)
    return done
