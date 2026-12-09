"""QRSYS backend package. Loads KEY=VALUE pairs from the project's .env (if present) before any module
reads its configuration; variables already set in the environment win."""
import os
from pathlib import Path

_env = Path(__file__).resolve().parent.parent.parent / ".env"
if _env.is_file():
    for _line in _env.read_text(encoding="utf-8").splitlines():
        _line = _line.strip()
        if _line and not _line.startswith("#") and "=" in _line:
            _k, _v = _line.split("=", 1)
            os.environ.setdefault(_k.strip(), _v.strip().strip('"').strip("'"))
