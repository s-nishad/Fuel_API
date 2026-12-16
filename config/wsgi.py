"""WSGI config."""

import os

from config.env import config

os.environ.setdefault("DJANGO_SETTINGS_MODULE", f"config.{config('DJANGO_ENV', default='dev')}")

from django.core.wsgi import get_wsgi_application

application = get_wsgi_application()
