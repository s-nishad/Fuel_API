# Fuel Route API

Django starter for the fuel-route assessment. The route endpoint is not built yet.

Layout: `config/` (settings, urls) and `apps/core/` (models, views, serializers, utils).

`env.dev` is loaded automatically. A `.env` file in the project root overrides it.

## Local

```bash
pip install -r requirements.txt
python manage.py migrate
python manage.py runserver
```

With `DATABASE_HOST` empty, Django uses SQLite.

## Docker

```bash
docker compose up --build
docker compose logs -f web
docker compose exec web python manage.py migrate
docker compose down
```

Docker runs Postgres and points the app at it with `DATABASE_HOST=db`.
