"""Copy local application rows to an empty cloud database before enabling live writes.

Target credentials are read from RENDER_DATABASE_URL, never printed or passed as args.
Existing cloud admin credentials are retained. Existing non-admin data aborts the copy.
"""
import os
from pathlib import Path
import sys
from sqlalchemy import create_engine, func, select, text

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from database import Base, normalize_database_url
import models  # Register application tables.
import gateway.models  # Register evidence, claim and idempotency tables.


def migrate(source_url, target_url):
    if not target_url.startswith(('postgres://', 'postgresql://', 'postgresql+psycopg://')):
        raise ValueError('Migration target must be the Render Postgres database.')
    source = create_engine(normalize_database_url(source_url))
    target = create_engine(normalize_database_url(target_url))
    Base.metadata.create_all(target)
    copied = 0
    try:
        with source.connect() as src, target.begin() as dest:
            for table in Base.metadata.sorted_tables:
                if table.name != 'admins' and dest.scalar(select(func.count()).select_from(table)):
                    raise RuntimeError('Target already contains application data. Stop and reconcile before migration.')
            for table in Base.metadata.sorted_tables:
                if table.name == 'admins' and dest.scalar(select(func.count()).select_from(table)):
                    continue
                rows = [dict(r) for r in src.execute(select(table)).mappings()]
                if rows:
                    dest.execute(table.insert(), rows)
                    copied += len(rows)
                if 'id' in table.c:
                    highest = dest.scalar(select(func.max(table.c.id)))
                    dest.execute(text('SELECT setval(pg_get_serial_sequence(:table, :column), :value, :called)'),
                                 {'table': table.name, 'column': 'id', 'value': highest or 1, 'called': highest is not None})
        return copied
    finally:
        source.dispose(); target.dispose()


if __name__ == '__main__':
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parents[1] / '.env')
    destination = os.getenv('RENDER_DATABASE_URL')
    if not destination:
        raise SystemExit('Set RENDER_DATABASE_URL privately before migrating. No migration performed.')
    local_db = Path(__file__).resolve().parents[1] / 'tooltruth.db'
    if not local_db.is_file():
        raise SystemExit('Local database was not found. No migration performed.')
    print('Copied application rows:', migrate('sqlite:///' + str(local_db), destination))
