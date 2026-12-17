"""
Django settings for the fuel route API.

Generated from the project template (Django 5.2).
Environment-specific overrides live in dev.py and prod.py.
"""

import os
from pathlib import Path

from config.env import config

BASE_DIR = Path(__file__).resolve().parent.parent

# ----------- SECURITY -----------

SECRET_KEY = config("DJANGO_SECRET_KEY", default="dev-only-insecure-key")
DEBUG = config("DEBUG", default=False, cast=bool)
DJANGO_ENV = config("DJANGO_ENV", default="dev")

ALLOWED_HOSTS = [
    host.strip()
    for host in config("ALLOWED_HOSTS", default="localhost,127.0.0.1").split(",")
    if host.strip()
]
INTERNAL_IPS = [
    ip.strip()
    for ip in config("INTERNAL_IPS", default="127.0.0.1").split(",")
    if ip.strip()
]

# ----------- CORS -----------

CORS_ALLOWED_ORIGINS = [
    origin.strip()
    for origin in config(
        "CORS_ALLOWED_ORIGINS",
        default="http://localhost:3000,http://127.0.0.1:3000",
    ).split(",")
    if origin.strip()
]
CORS_ALLOW_CREDENTIALS = True
CORS_ALLOW_HEADERS = [
    "accept",
    "accept-encoding",
    "authorization",
    "content-type",
    "dnt",
    "origin",
    "user-agent",
    "x-csrftoken",
    "x-requested-with",
]

# ----------- APPLICATIONS -----------

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "corsheaders",
    "rest_framework",
    "drf_spectacular",
    "apps.core",
]

MIDDLEWARE = [
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

# ----------- REST FRAMEWORK -----------

REST_FRAMEWORK = {
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.AllowAny",
    ],
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "EXCEPTION_HANDLER": "apps.core.exceptions.api_exception_handler",
}

SPECTACULAR_SETTINGS = {
    "TITLE": "Fuel Route API",
    "DESCRIPTION": (
        "Driving route between two US locations, plus the additional fuel stops "
        "for that route. The truck starts with a full 50-gallon tank."
    ),
    "VERSION": "1.0.0",
}

# ----------- TEMPLATES -----------

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

# ----------- PASSWORD VALIDATION -----------

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

# ----------- INTERNATIONALIZATION -----------

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

# ----------- STATIC & MEDIA -----------

STATIC_URL = "static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"
MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"

LOG_DIR = BASE_DIR / "logs"
os.makedirs(LOG_DIR, exist_ok=True)

# ----------- DATABASE -----------
# SQLite locally. Postgres when DATABASE_HOST is set (Docker).

_db_host = config("DATABASE_HOST", default="").strip()
if _db_host:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": config("DATABASE_NAME", default="fuel"),
            "USER": config("DATABASE_USERNAME", default="fuel"),
            "PASSWORD": config("DATABASE_PASSWORD", default="fuel"),
            "HOST": _db_host,
            "PORT": config("DATABASE_PORT", default="5432"),
        }
    }
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "db.sqlite3",
        }
    }

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Fuel price list shipped with the assessment. Read-only source data.
FUEL_PRICES_CSV = BASE_DIR / "Task_Data" / "fuel-prices-for-be-assessment.csv"
STATIONS_JSON = BASE_DIR / "data" / "stations.json"
# Census rows plus reviewed Iowa OpenStreetMap matches. Planning reads this
# file. data/stations.json stays the Census catalog.
TEST_STATIONS_JSON = BASE_DIR / "data" / "stations_test.json"
FUEL_TANK_GALLONS = config("FUEL_TANK_GALLONS", default=50, cast=int)
FUEL_MILES_PER_GALLON = config("FUEL_MILES_PER_GALLON", default=10, cast=int)
FUEL_CORRIDOR_MILES = config("FUEL_CORRIDOR_MILES", default=10, cast=int)

NOMINATIM_BASE_URL = config(
    "NOMINATIM_BASE_URL",
    default="https://nominatim.openstreetmap.org",
)
NOMINATIM_USER_AGENT = config("NOMINATIM_USER_AGENT", default="FuelRouteAPI/1.0")
NOMINATIM_TIMEOUT = config("NOMINATIM_TIMEOUT", default=10, cast=int)
OSRM_BASE_URL = config(
    "OSRM_BASE_URL",
    default="https://router.project-osrm.org",
)
OSRM_TIMEOUT = config("OSRM_TIMEOUT", default=15, cast=int)

# One-time US Census batch geocoder. Not used on the request path.
CENSUS_GEOCODER_URL = config(
    "CENSUS_GEOCODER_URL",
    default="https://geocoding.geo.census.gov/geocoder/locations/addressbatch",
)
CENSUS_BENCHMARK = config("CENSUS_BENCHMARK", default="Public_AR_Current")
CENSUS_GEOCODER_TIMEOUT = config("CENSUS_GEOCODER_TIMEOUT", default=300, cast=int)

# Pilot-only. The key belongs in the gitignored .env file, not in env.dev.
GEOAPIFY_API_KEY = config("GEOAPIFY_API_KEY", default="")
GEOAPIFY_BATCH_URL = config(
    "GEOAPIFY_BATCH_URL",
    default="https://api.geoapify.com/v1/batch/geocode/search",
)
GEOCODE_PILOT_JSON = BASE_DIR / "data" / "geocode_pilot.json"
