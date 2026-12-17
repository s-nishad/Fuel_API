# Fuel Route API

`POST /api/v1/route/` returns a driving route between two US locations and the additional fuel stops for that route.

A station is used when its nearest point on the route is within 10 miles. Range is measured along the route. That corridor does not add the detour off the highway, into the station, and back. Planning reads `data/stations_test.json`. The Census file `data/stations.json` is left unchanged.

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
