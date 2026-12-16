"""Load env.dev by default, and .env when it is present."""

import os
from pathlib import Path

from decouple import AutoConfig, Config, RepositoryEnv

BASE_DIR = Path(__file__).resolve().parent.parent
ENV_FILE = BASE_DIR / ".env"
FALLBACK_ENV_FILE = BASE_DIR / "env.dev"

if ENV_FILE.exists():
    config = Config(RepositoryEnv(str(ENV_FILE)))
elif FALLBACK_ENV_FILE.exists():
    config = Config(RepositoryEnv(str(FALLBACK_ENV_FILE)))
else:
    config = AutoConfig(search_path=str(BASE_DIR))

# Real process environment always wins over the file (Docker, CI).
os.environ.setdefault("DJANGO_ENV", config("DJANGO_ENV", default="dev"))
