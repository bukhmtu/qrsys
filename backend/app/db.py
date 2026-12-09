import contextvars
import time

from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from .config import DATABASE_URL

_is_sqlite = DATABASE_URL.startswith("sqlite")
engine = create_engine(
    DATABASE_URL,
    connect_args={"check_same_thread": False} if _is_sqlite else {},
    pool_pre_ping=True,
)

if _is_sqlite:
    @event.listens_for(engine, "connect")
    def _sqlite_pragmas(dbapi_conn, _):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.execute("PRAGMA journal_mode=WAL")
        cur.close()

# database time per request, for the Server-Timing header: the middleware puts a fresh dict here for each request;
# the endpoint's worker thread sees the same dict and adds to it
DB_STATS: contextvars.ContextVar[dict | None] = contextvars.ContextVar("db_stats", default=None)


@event.listens_for(engine, "before_cursor_execute")
def _q_start(conn, cursor, statement, params, context, executemany):
    conn.info["q_t0"] = time.perf_counter()


@event.listens_for(engine, "after_cursor_execute")
def _q_end(conn, cursor, statement, params, context, executemany):
    st = DB_STATS.get()
    if st is not None:
        st["n"] += 1
        st["ms"] += (time.perf_counter() - conn.info.pop("q_t0", time.perf_counter())) * 1000


@event.listens_for(engine, "do_connect")
def _c_start(dialect, conn_rec, cargs, cparams):
    conn_rec.info["c_t0"] = time.perf_counter()


@event.listens_for(engine, "connect")
def _c_end(dbapi_conn, conn_rec):
    st = DB_STATS.get()
    if st is not None:
        st["conn"] += (time.perf_counter() - conn_rec.info.pop("c_t0", time.perf_counter())) * 1000


SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
