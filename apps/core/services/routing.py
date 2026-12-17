"""Geocode US locations and fetch one driving route.

Text goes through Nominatim. Coordinates skip geocoding. Every journey
makes one OSRM call. Address results stay in an in-process cache.
Outbound Nominatim calls are at least one second apart.
"""

import time
from decimal import Decimal, ROUND_HALF_UP

import requests
from django.conf import settings

METERS_PER_MILE = Decimal("1609.344")
NOMINATIM_MIN_INTERVAL = 1.0

_ADDRESS_CACHE: dict[str, dict] = {}
_LAST_NOMINATIM: float | None = None


class RouteFailure(Exception):
    def __init__(self, detail: str, status_code: int):
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


def clear_geocode_cache() -> None:
    global _LAST_NOMINATIM
    _ADDRESS_CACHE.clear()
    _LAST_NOMINATIM = None


def build_route(start: dict, finish: dict) -> dict:
    start_point = resolve_location(start)
    finish_point = resolve_location(finish)
    route = fetch_route(start_point, finish_point)
    return {
        "start": start_point,
        "finish": finish_point,
        "distance_miles": route["distance_miles"],
        "duration_seconds": route["duration_seconds"],
        "route": {
            "type": "Feature",
            "geometry": route["geometry"],
            "properties": {},
        },
    }


def resolve_location(location: dict) -> dict:
    if location["kind"] == "coordinates":
        latitude = float(location["lat"])
        longitude = float(location["lon"])
        if not coordinate_in_united_states(latitude, longitude):
            raise RouteFailure("That coordinate is outside the United States.", 400)
        return {
            "lat": latitude,
            "lon": longitude,
            "label": f"{latitude:.6f},{longitude:.6f}",
        }
    return geocode_address(location["query"])


def geocode_address(query: str) -> dict:
    key = normalize_address(query)
    cached = _ADDRESS_CACHE.get(key)
    if cached is not None:
        return cached

    _reserve_nominatim_slot()
    try:
        response = requests.get(
            f"{settings.NOMINATIM_BASE_URL.rstrip('/')}/search",
            params={
                "q": query,
                "format": "jsonv2",
                "addressdetails": 1,
                "limit": 1,
                "countrycodes": "us",
            },
            headers={
                "User-Agent": settings.NOMINATIM_USER_AGENT,
                "Accept": "application/json",
            },
            timeout=settings.NOMINATIM_TIMEOUT,
        )
    except requests.Timeout as exc:
        raise RouteFailure("The geocoder timed out.", 502) from exc
    except requests.RequestException as exc:
        raise RouteFailure("The geocoder could not be reached.", 502) from exc

    if response.status_code != 200:
        raise RouteFailure("The geocoder returned an unexpected response.", 502)
    try:
        payload = response.json()
    except ValueError as exc:
        raise RouteFailure("The geocoder returned an unexpected response.", 502) from exc
    if not isinstance(payload, list) or not payload:
        raise RouteFailure("No location was found in the United States for that address.", 400)

    result = _location_from_nominatim(payload[0])
    _ADDRESS_CACHE[key] = result
    return result


def fetch_route(start: dict, finish: dict) -> dict:
    coordinates = (
        f"{start['lon']:.6f},{start['lat']:.6f};"
        f"{finish['lon']:.6f},{finish['lat']:.6f}"
    )
    try:
        response = requests.get(
            f"{settings.OSRM_BASE_URL.rstrip('/')}/route/v1/driving/{coordinates}",
            params={"overview": "full", "geometries": "geojson", "steps": "false"},
            headers={"User-Agent": settings.NOMINATIM_USER_AGENT, "Accept": "application/json"},
            timeout=settings.OSRM_TIMEOUT,
        )
    except requests.Timeout as exc:
        raise RouteFailure("The router timed out.", 502) from exc
    except requests.RequestException as exc:
        raise RouteFailure("The router could not be reached.", 502) from exc

    if response.status_code != 200:
        raise RouteFailure("The router returned an unexpected response.", 502)
    try:
        payload = response.json()
    except ValueError as exc:
        raise RouteFailure("The router returned an unexpected response.", 502) from exc

    routes = payload.get("routes") if isinstance(payload, dict) else None
    if payload.get("code") != "Ok" or not routes:
        raise RouteFailure("The router did not return a route.", 502)
    geometry = routes[0].get("geometry") or {}
    line = geometry.get("coordinates") or []
    if geometry.get("type") != "LineString" or len(line) < 2:
        raise RouteFailure("The router did not return a route.", 502)

    meters = Decimal(str(routes[0]["distance"]))
    seconds = Decimal(str(routes[0]["duration"]))
    miles = (meters / METERS_PER_MILE).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
    duration = int(seconds.quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    return {
        "distance_miles": float(miles),
        "duration_seconds": duration,
        "geometry": {"type": "LineString", "coordinates": line},
    }


def _reserve_nominatim_slot() -> None:
    """Wait so two public Nominatim requests cannot start within one second."""
    global _LAST_NOMINATIM
    now = time.monotonic()
    if _LAST_NOMINATIM is not None:
        wait = NOMINATIM_MIN_INTERVAL - (now - _LAST_NOMINATIM)
        if wait > 0:
            time.sleep(wait)
    _LAST_NOMINATIM = time.monotonic()


def normalize_address(value: str) -> str:
    return " ".join(value.split()).casefold()


def coordinate_in_united_states(latitude: float, longitude: float) -> bool:
    """Bounding boxes for the continental US, Alaska, and Hawaii.

    A point in southern Canada can fall inside the continental box.
    Coordinates do not call Nominatim, so that case is not rejected here.
    Address results use the geocoder's country code instead.
    """
    if 24 <= latitude <= 50 and -125 <= longitude <= -66:
        return True
    if 51 <= latitude <= 72 and -170 <= longitude <= -129:
        return True
    if 18 <= latitude <= 23 and -161 <= longitude <= -154:
        return True
    return False


def _location_from_nominatim(result: dict) -> dict:
    country = str((result.get("address") or {}).get("country_code") or "").lower()
    if country != "us":
        raise RouteFailure("That location is outside the United States.", 400)
    try:
        latitude = float(result["lat"])
        longitude = float(result["lon"])
    except (KeyError, TypeError, ValueError) as exc:
        raise RouteFailure("The geocoder returned an unexpected response.", 502) from exc
    return {
        "lat": latitude,
        "lon": longitude,
        "label": str(result.get("display_name") or ""),
    }
