# Fuel Route API

`POST /api/v1/route/` returns a driving route between two US locations and the additional fuel stops for that route.

Swagger UI is at [http://127.0.0.1:8000/api/v1/docs/](http://127.0.0.1:8000/api/v1/docs/). The OpenAPI document is at `/api/v1/schema/`.

## Assumptions

- The truck starts with a full 50-gallon tank. That fuel is already paid for.
- The truck gets 10 miles per gallon, so a full tank reaches 500 miles.
- A station is eligible when its nearest point on the route is within 10 miles.
- Range is measured along the route. The 10-mile corridor does not add the miles to leave the highway, refuel, and rejoin.
- `fuel_consumed_gallons` is the whole trip (`distance_miles / 10`).
- `fuel_purchased_gallons` and `fuel_purchase_cost` count only fuel bought along the way.
- A trip of 500 miles or less buys nothing.
- Among stations the current fuel can reach, the stop is the cheapest. Equal prices use the station farther ahead.
- At a stop, if a strictly cheaper station is within one full tank, the purchase is only enough to reach the nearest such station. Otherwise the tank is filled, or topped up only to the finish when the finish is inside 500 miles.
- Dollar costs are rounded half-up to the cent. Unit prices keep any extra catalog digits and always show at least two decimal places.

## Setup

Python 3.12 or newer.

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy env.dev .env
python manage.py migrate
python manage.py runserver
```

On macOS or Linux, use `source .venv/bin/activate` and `cp env.dev .env`.

`env.dev` is loaded when `.env` is absent. A `.env` file in the project root replaces it entirely, so copy the whole file and then edit it. Leave `DATABASE_HOST` empty to use SQLite.

Docker runs Postgres and sets `DATABASE_HOST=db`:

```bash
docker compose up --build
docker compose exec web python manage.py migrate
docker compose logs -f web
docker compose down
```

## Environment variables

| Variable | Default | Purpose |
|---|---|---|
| `DJANGO_SECRET_KEY` | dev-only value | Django secret |
| `DJANGO_ENV` | `dev` | `dev` or `prod` |
| `DEBUG` | `True` in `env.dev` | Django debug |
| `ALLOWED_HOSTS` | `localhost,127.0.0.1` | Host header allow list |
| `DATABASE_HOST` | empty | Empty uses SQLite. Set it for Postgres |
| `DATABASE_NAME`, `DATABASE_USERNAME`, `DATABASE_PASSWORD`, `DATABASE_PORT` | `fuel` / `5432` | Postgres settings |
| `NOMINATIM_BASE_URL` | `https://nominatim.openstreetmap.org` | Geocoder |
| `NOMINATIM_USER_AGENT` | `FuelRouteAPI/1.0` | Required identifiable User-Agent |
| `NOMINATIM_TIMEOUT` | `10` | Seconds |
| `OSRM_BASE_URL` | `https://router.project-osrm.org` | Driving router |
| `OSRM_TIMEOUT` | `15` | Seconds |
| `FUEL_TANK_GALLONS` | `50` | Starting tank |
| `FUEL_MILES_PER_GALLON` | `10` | Consumption |
| `FUEL_CORRIDOR_MILES` | `10` | Station corridor width |

The Census geocoder and Geoapify settings are for the one-time station pilots. Request handling does not call them.

## Request

`POST /api/v1/route/`

Addresses:

```json
{"start": "Chicago, IL", "finish": "Denver, CO"}
```

Coordinates, or one of each. Coordinates skip geocoding:

```json
{
  "start": {"lat": 41.8781, "lon": -87.6298},
  "finish": {"lat": 39.7392, "lon": -104.9903}
}
```

A successful body includes `start`, `finish`, `distance_miles`, `duration_seconds`, `fuel_consumed_gallons`, `fuel_purchased_gallons`, `fuel_purchase_cost`, `stops`, `route`, and `map`.

`stops` follow the route, from the first purchase to the last. Each stop has name, address, city, state, lat, lon, `price_per_gallon`, `gallons_purchased`, `cost`, and `route_mile`.

`route` is a GeoJSON `Feature` with a `LineString`. `map` is a GeoJSON `FeatureCollection`: that line first, then one `Point` per stop. Point coordinates are `[longitude, latitude]`. Point properties repeat the stop fields.

## Errors

Every error has `detail`. A rejected body also has `fields`.

```json
{"detail": "The request is invalid.", "fields": {"finish": ["This field is required."]}}
```

```json
{"detail": "That coordinate is outside the United States."}
```

```json
{"detail": "No reachable fuel station covers the rest of this route."}
```

```json
{"detail": "The geocoder timed out."}
```

Validation and an uncovered route are HTTP 400. A timeout, a non-200 upstream response, or an empty route is HTTP 502.

## External calls

An uncached address pair costs two Nominatim requests and one OSRM request. Those two Nominatim requests start at least one second apart. A repeated normalized address is served from the in-process cache and does not call Nominatim. Coordinates cost one OSRM request and no geocoding. The route is not cached.

## Station catalog

Planning reads `data/stations_test.json`: the 526 Census stations plus 18 reviewed Iowa OpenStreetMap matches. Casey's in Wapello and BP in Delaware are excluded from that file. `data/stations.json` is the untouched Census catalog.

Rows with a missing id, a price that is not a positive number, or coordinates outside the valid latitude and longitude ranges are skipped. If an id appears twice, the first valid row is kept.

OpenStreetMap rows are © OpenStreetMap contributors, [ODbL 1.0](https://opendatacommons.org/licenses/odbl/1.0/). The attribution in `data/stations_test.json` applies to rows whose `geocode_source` is `openstreetmap`. Keep the original price CSV separate from those coordinates.

## Demonstrate the API

1. Start the server with `python manage.py runserver`.
2. Open [http://127.0.0.1:8000/api/v1/docs/](http://127.0.0.1:8000/api/v1/docs/) and try `POST /api/v1/route/` with the Chicago to Denver body.
3. Or import `postman/Fuel_Route_API.postman_collection.json`.
4. Send **Route by address**. The first call can take a few seconds because the two geocodes are spaced one second apart and the public router has to answer.
5. Open the Postman **Visualizer**. The blue line is the route. Amber markers are the fuel stops. Click a marker for the price, gallons, and route mile.
6. Send **Route by coordinates** to show a journey that does not call Nominatim.
7. A short trip, such as two points 100 miles apart inside the United States, returns an empty `stops` list and `"fuel_purchase_cost": "0.00"`.

The collection's test script draws `map` with Leaflet and OpenStreetMap tiles:

```javascript
const body = pm.response.json();
const template = `<!DOCTYPE html>
<html><head>
<link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css" />
<script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
<style>body{margin:0;font-family:sans-serif} #summary{padding:8px 12px} #map{height:520px}</style>
</head><body>
<div id="summary">{{distance}} miles · bought {{purchased}} gal · USD {{cost}}</div>
<div id="map"></div>
<script>
const geojson = {{{mapJson}}};
const map = L.map('map');
L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {
  maxZoom: 18,
  attribution: '&copy; OpenStreetMap contributors'
}).addTo(map);
const layer = L.geoJSON(geojson, {
  style: { color: '#1d4ed8', weight: 4 },
  pointToLayer: (feature, latlng) => L.circleMarker(latlng, {
    radius: 8, color: '#b45309', fillColor: '#f59e0b', fillOpacity: 0.95
  }),
  onEachFeature: (feature, marker) => {
    const props = feature.properties || {};
    if (!props.name) return;
    marker.bindPopup(props.name + '<br>$' + props.price_per_gallon + '/gal<br>mile ' + props.route_mile);
  }
}).addTo(map);
map.fitBounds(layer.getBounds(), { padding: [24, 24] });
</script></body></html>`;
pm.visualizer.set(template, {
  distance: body.distance_miles,
  purchased: body.fuel_purchased_gallons,
  cost: body.fuel_purchase_cost,
  mapJson: JSON.stringify(body.map)
});
```

## Limitations

- Most catalog stations have no coordinates. Only the 544 test-catalog rows can become stops. A long trip through states with few geocoded stations can be rejected even though a real station exists there.
- Supplied coordinates are checked with boxes for the continental United States, Alaska, and Hawaii. They are not reverse-geocoded, so a point in southern Canada inside the continental box is accepted.
- The address cache and the Nominatim spacing clock live in one process. They reset on restart and are not shared by multiple workers.
- The public Nominatim and OSRM servers are for light use. This app identifies itself with `NOMINATIM_USER_AGENT`.
- Stop cost is `(gallons × catalog price)` rounded half-up to the cent. `price_per_gallon` can show more than two decimals when the catalog price does.
