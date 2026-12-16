"""ASGI config."""

import os

from config.env import config

os.environ.setdefault("DJANGO_SETTINGS_MODULE", f"config.{config('DJANGO_ENV', default='dev')}")

from django.core.asgi import get_asgi_application

application = get_asgi_application()
