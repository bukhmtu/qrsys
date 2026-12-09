"""Runtime configuration. Every value can be overridden with an environment variable."""
import os
import secrets
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent          # backend/
ROOT_DIR = BASE_DIR.parent                                  # project root
DATA_DIR = BASE_DIR / "data"
FRONTEND_DIR = ROOT_DIR / "frontend"
DATA_DIR.mkdir(exist_ok=True)

# SQLite for local development; PostgreSQL in production. Hosting providers (Neon, Render, Heroku) hand out
# "postgres://" or "postgresql://" addresses: they are pointed at the psycopg 3 driver.
def _database_url() -> str:
    url = os.getenv("DATABASE_URL", "").strip() or f"sqlite:///{(DATA_DIR / 'qrsys.db').as_posix()}"
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


DATABASE_URL = _database_url()
SEED_DIR = Path(__file__).resolve().parent / "seed_data"     # shipped with the code (units list from 1C)


def _secret_key() -> str:
    env = os.getenv("SECRET_KEY")
    if env:
        return env
    f = DATA_DIR / ".secret_key"
    if not f.exists():
        f.write_text(secrets.token_urlsafe(48), encoding="utf-8")
    return f.read_text(encoding="utf-8").strip()


SECRET_KEY = _secret_key()
TOKEN_TTL_SECONDS = int(os.getenv("TOKEN_TTL_SECONDS", str(12 * 3600)))
APP_NAME = os.getenv("APP_NAME", "QRSYS — Material buxgalteriyasi")
CORS_ORIGINS = [o for o in os.getenv("CORS_ORIGINS", "").split(",") if o]

# Initial password of every account, "{login}" is replaced with the login (admin -> admin1). Chosen by the
# organization so the administrator can hand out and look up passwords. Such passwords are easy to guess:
# set PASSWORD_PATTERN to an empty value to give random temporary passwords with a forced change instead.
PASSWORD_PATTERN = os.getenv("PASSWORD_PATTERN", "{login}1")
