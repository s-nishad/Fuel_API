"""Match catalog stations to OpenStreetMap fuel features.

A match requires one fuel station, the same state and city, and either a
controlled brand or the same normalized business name. Generic words never
count as a match.
"""

import math
import re
from collections import defaultdict
from dataclasses import dataclass

from apps.core.services.stations import US_STATES

# Longer aliases are listed first so "Flying J" is not read as a plain Pilot.
BRAND_ALIASES = (
    ("FLYING_J", ("FLYING J", "FLYINGJ")),
    ("KWIK_TRIP", ("KWIK TRIP", "KWIKTRIP")),
    ("QUIKTRIP", ("QUIK TRIP", "QUIKTRIP")),
    ("CIRCLE_K", ("CIRCLE K", "CIRCLEK")),
    ("CASEYS", ("CASEY'S", "CASEYS")),
    ("KUM_AND_GO", ("KUM AND GO", "KUM GO")),
    ("KWIK_STAR", ("KWIK STAR", "KWIKSTAR")),
    ("LOVES", ("LOVE'S", "LOVES")),
    ("SPEEDWAY", ("SPEEDWAY",)),
    ("PILOT", ("PILOT",)),
    ("PETRO", ("PETRO",)),
    ("SHELL", ("SHELL",)),
    ("ONE9", ("ONE9", "ONE 9")),
    ("TA", ("TRAVELCENTERS OF AMERICA", "TRAVEL CENTERS OF AMERICA")),
)


@dataclass
class FuelPlace:
    osm_id: str
    name: str
    brand: str
    operator: str
    city: str
    city_source: str
    state: str
    street: str
    lat: float
    lon: float
    ref: str = ""
    boundary_level: str = ""


def city_key(value: str) -> str:
    words = re.sub(r"[^A-Z0-9 ]", " ", value.upper()).split()
    if len(words) >= 2 and "," in value and words[-1] in US_STATES:
        words = words[:-1]
    if words and words[0] == "ST":
        words[0] = "SAINT"
    return "".join(words)


def detect_brand(*parts: str) -> str | None:
    text = _brand_text(" ".join(part for part in parts if part))
    if not text:
        return None
    padded = f" {text} "
    if padded.startswith(" TA "):
        return "TA"
    for brand, aliases in BRAND_ALIASES:
        for alias in aliases:
            if f" {_brand_text(alias)} " in padded:
                return brand
    return None


def store_number(*parts: str) -> str | None:
    for part in parts:
        text = (part or "").strip()
        if re.fullmatch(r"0*\d{2,6}", text):
            return str(int(text))
    text = " ".join(part for part in parts if part).upper()
    match = re.search(r"(?:#|NO\.?|NUMBER)\s*0*(\d{2,6})\b", text)
    if match:
        return match.group(1)
    return None


def normalize_business_name(name: str) -> str:
    words = _words(name).split()
    return " ".join(word for word in words if not word.isdigit())


def match_station(station, places: list[FuelPlace]) -> dict:
    """Return one accepted match, or a rejection that does not guess."""
    brand = detect_brand(station.name)
    number = store_number(station.name)
    state = station.state
    city = city_key(station.city)

    if brand:
        candidates = [
            place for place in places
            if place.state == state
            and city_key(place.city) == city
            and detect_brand(place.name, place.brand, place.operator) == brand
            and _store_numbers_compatible(number, store_number(place.name, place.ref))
        ]
        method = "brand_city"
    else:
        expected = normalize_business_name(station.name)
        candidates = [
            place for place in places
            if place.state == state
            and city_key(place.city) == city
            and normalize_business_name(place.name) == expected
            and expected
            and _store_numbers_compatible(number, store_number(place.name, place.ref))
        ]
        method = "independent_exact_name"

    if not candidates:
        return _result(station, "rejected", "no_confident_match")
    if len(candidates) > 1:
        return _result(station, "rejected", "ambiguous", candidates)
    place = candidates[0]
    if brand and number and store_number(place.name, place.ref):
        method = "brand_city_store_number"
    return _result(station, "accepted", method, candidates)


def point_in_ring(lat: float, lon: float, ring: list[tuple[float, float]]) -> bool:
    """Ray cast. Ring points are (latitude, longitude)."""
    if len(ring) < 4:
        return False
    inside = False
    previous_lat, previous_lon = ring[-1]
    for current_lat, current_lon in ring:
        if (current_lat > lat) != (previous_lat > lat):
            crossing_lon = (previous_lon - current_lon) * (lat - current_lat) / (previous_lat - current_lat) + current_lon
            if lon < crossing_lon:
                inside = not inside
        previous_lat, previous_lon = current_lat, current_lon
    return inside


def _store_numbers_compatible(catalog_number: str | None, osm_number: str | None) -> bool:
    if catalog_number and osm_number:
        return catalog_number == osm_number
    return True


def _words(value: str) -> str:
    return " ".join(re.sub(r"[^A-Z0-9 ]", " ", value.upper()).split())


def _brand_text(value: str) -> str:
    text = value.upper().replace("&", " AND ").replace("'", "").replace("’", "")
    return " ".join(re.sub(r"[^A-Z0-9 ]", " ", text).split())


def _result(station, status: str, reason: str, places: list[FuelPlace] | None = None) -> dict:
    record = {
        "id": station.id,
        "name": station.name,
        "address": station.address,
        "city": station.city,
        "state": station.state,
        "decision": status,
        "reason": reason,
        "source": "openstreetmap" if status == "accepted" else None,
    }
    if status == "accepted" and places:
        place = places[0]
        record.update({
            "method": reason,
            "osm_id": place.osm_id,
            "osm_name": place.name,
            "osm_brand": place.brand,
            "osm_operator": place.operator,
            "osm_city": place.city,
            "osm_city_source": place.city_source,
            "osm_street": place.street,
            "osm_ref": place.ref,
            "boundary_level": place.boundary_level,
            "lat": place.lat,
            "lon": place.lon,
        })
    elif places:
        record["candidate_osm_ids"] = [place.osm_id for place in places]
        record["candidate_names"] = [place.name for place in places]
        record["candidates"] = [
            {
                "osm_id": place.osm_id,
                "name": place.name,
                "brand": place.brand,
                "ref": place.ref,
                "city": place.city,
                "city_source": place.city_source,
                "boundary_level": place.boundary_level,
                "street": place.street,
                "lat": place.lat,
                "lon": place.lon,
            }
            for place in places
        ]
    return record


def nearby_fuel(place: FuelPlace, places: list[FuelPlace], meters: float = 150) -> list[FuelPlace]:
    """Other fuel features close enough to be the same site or the next driveway."""
    return [
        other for other in places
        if other.osm_id != place.osm_id and _meters(place, other) <= meters
    ]


def _meters(left: FuelPlace, right: FuelPlace) -> float:
    latitude = math.radians((left.lat + right.lat) / 2)
    y = math.radians(left.lat - right.lat) * 6371000
    x = math.radians(left.lon - right.lon) * math.cos(latitude) * 6371000
    return math.hypot(x, y)


def index_note(places: list[FuelPlace]) -> dict:
    counts = defaultdict(int)
    for place in places:
        counts[place.city_source or "missing"] += 1
    return dict(counts)
