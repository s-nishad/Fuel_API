"""Load, clean, and geocode the truck-stop price list.

The CSV has no fuel grade. Retail Price is the only price field.
Coordinates are produced once by the Census batch geocoder and then read
from data/stations.json. Request handling must not geocode stations.
"""

import csv
import io
import json
from dataclasses import dataclass, replace
from decimal import Decimal, InvalidOperation
from pathlib import Path

import requests
from django.conf import settings

US_STATES = {
    "AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "DC", "FL",
    "GA", "HI", "ID", "IL", "IN", "IA", "KS", "KY", "LA", "ME",
    "MD", "MA", "MI", "MN", "MS", "MO", "MT", "NE", "NV", "NH",
    "NJ", "NM", "NY", "NC", "ND", "OH", "OK", "OR", "PA", "RI",
    "SC", "SD", "TN", "TX", "UT", "VT", "VA", "WA", "WV", "WI",
    "WY",
}

CANADA_PROVINCES = {
    "AB", "BC", "MB", "NB", "NL", "NS", "NT", "NU", "ON", "PE",
    "QC", "SK", "YT",
}

CENSUS_BATCH_SIZE = 5000

_CATALOG_CACHE: dict[str, tuple["Station", ...]] = {}


@dataclass(frozen=True)
class Station:
    id: str
    name: str
    address: str
    city: str
    state: str
    rack_id: str
    price: Decimal
    lat: Decimal | None = None
    lon: Decimal | None = None

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "address": self.address,
            "city": self.city,
            "state": self.state,
            "rack_id": self.rack_id,
            "price": format(self.price, "f"),
            "lat": None if self.lat is None else format(self.lat, "f"),
            "lon": None if self.lon is None else format(self.lon, "f"),
        }


@dataclass
class CleanStats:
    rows_read: int = 0
    removed_canadian: int = 0
    removed_non_us: int = 0
    removed_invalid_price: int = 0
    removed_invalid_address: int = 0
    unique_after_dedupe: int = 0
    duplicates_removed: int = 0


@dataclass
class GeocodeStats:
    geocoded: int = 0
    skipped: int = 0
    skip_reasons: dict[str, int] | None = None

    def __post_init__(self):
        if self.skip_reasons is None:
            self.skip_reasons = {}


def read_price_rows(path: Path | None = None) -> list[dict]:
    source = Path(path or settings.FUEL_PRICES_CSV)
    with source.open(newline="", encoding="utf-8-sig") as handle:
        return list(csv.DictReader(handle))


def clean_station_rows(rows: list[dict]) -> tuple[list[Station], CleanStats]:
    """Drop non-US and invalid rows, then keep the cheapest row per station id."""
    stats = CleanStats(rows_read=len(rows))
    eligible: list[Station] = []

    for row in rows:
        state = (row.get("State") or "").strip().upper()
        if state in CANADA_PROVINCES:
            stats.removed_canadian += 1
            continue
        if state not in US_STATES:
            stats.removed_non_us += 1
            continue

        price = _parse_price(row.get("Retail Price"))
        if price is None:
            stats.removed_invalid_price += 1
            continue

        address = (row.get("Address") or "").strip()
        city = (row.get("City") or "").strip()
        if not address or not city:
            stats.removed_invalid_address += 1
            continue

        eligible.append(
            Station(
                id=(row.get("OPIS Truckstop ID") or "").strip(),
                name=(row.get("Truckstop Name") or "").strip(),
                address=address,
                city=city,
                state=state,
                rack_id=(row.get("Rack ID") or "").strip(),
                price=price,
            )
        )

    kept: dict[str, Station] = {}
    for station in eligible:
        current = kept.get(station.id)
        if current is None or station.price < current.price:
            kept[station.id] = station

    stations = list(kept.values())
    stats.unique_after_dedupe = len(stations)
    stats.duplicates_removed = len(eligible) - len(stations)
    return stations, stats


def build_census_csv(stations: list[Station]) -> bytes:
    """Census batch input has no header: id, street, city, state, zip."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    for station in stations:
        writer.writerow([station.id, station.address, station.city, station.state, ""])
    return buffer.getvalue().encode("utf-8")


def parse_census_response(text: str) -> tuple[dict[str, tuple[str, str]], dict[str, str]]:
    """Return matched id -> (lat, lon) strings, and skipped id -> reason."""
    located: dict[str, tuple[str, str]] = {}
    skipped: dict[str, str] = {}
    reader = csv.reader(io.StringIO(text))
    for raw in reader:
        row = [cell.strip() for cell in raw]
        if not row or not any(row):
            continue
        station_id = row[0]
        if len(row) < 3:
            skipped[station_id] = "malformed_response"
            continue
        # Census omits the trailing columns when an address does not match.
        indicator = row[2].lower()
        if indicator != "match":
            skipped[station_id] = row[2] or "unmatched"
            continue
        if len(row) < 6:
            skipped[station_id] = "match_without_coordinates"
            continue
        coordinates = row[5]
        if "," not in coordinates:
            skipped[station_id] = "match_without_coordinates"
            continue
        lon_text, lat_text = (part.strip() for part in coordinates.split(",", 1))
        if not _valid_coordinate(lat_text, lon_text):
            skipped[station_id] = "invalid_coordinates"
            continue
        located[station_id] = (lat_text, lon_text)
    return located, skipped


def fetch_census_batch(payload: bytes) -> str:
    response = requests.post(
        settings.CENSUS_GEOCODER_URL,
        data={"benchmark": settings.CENSUS_BENCHMARK},
        files={"addressFile": ("stations.csv", payload, "text/csv")},
        timeout=settings.CENSUS_GEOCODER_TIMEOUT,
        headers={"User-Agent": "FuelRouteAPI/1.0"},
    )
    response.raise_for_status()
    return response.text


def geocode_stations(stations: list[Station]) -> tuple[list[Station], GeocodeStats]:
    located: dict[str, tuple[str, str]] = {}
    skipped: dict[str, str] = {}

    for start in range(0, len(stations), CENSUS_BATCH_SIZE):
        chunk = stations[start:start + CENSUS_BATCH_SIZE]
        found, missed = parse_census_response(fetch_census_batch(build_census_csv(chunk)))
        located.update(found)
        skipped.update(missed)
        for station in chunk:
            if station.id not in found and station.id not in missed:
                skipped[station.id] = "missing_from_response"

    geocoded: list[Station] = []
    for station in stations:
        coords = located.get(station.id)
        if coords is None:
            continue
        lat_text, lon_text = coords
        geocoded.append(replace(station, lat=Decimal(lat_text), lon=Decimal(lon_text)))

    reasons: dict[str, int] = {}
    for reason in skipped.values():
        reasons[reason] = reasons.get(reason, 0) + 1

    return geocoded, GeocodeStats(
        geocoded=len(geocoded),
        skipped=len(skipped),
        skip_reasons=reasons,
    )


def write_stations(stations: list[Station], path: Path | None = None) -> Path:
    destination = Path(path or settings.STATIONS_JSON)
    destination.parent.mkdir(parents=True, exist_ok=True)
    ordered = sorted(stations, key=lambda station: (not station.id.isdigit(), int(station.id) if station.id.isdigit() else station.id))
    payload = [station.to_dict() for station in ordered]
    destination.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    clear_station_cache()
    return destination


def load_stations(path: Path | None = None) -> list[Station]:
    source = Path(path or settings.STATIONS_JSON)
    payload = json.loads(source.read_text(encoding="utf-8"))
    return [_station_from_dict(item) for item in payload]


def load_planning_stations(path: Path | None = None) -> tuple[Station, ...]:
    """Stations for fuel planning. This is the test catalog, not the Census file."""
    source = Path(path or settings.TEST_STATIONS_JSON)
    key = str(source.resolve())
    cached = _CATALOG_CACHE.get(key)
    if cached is not None:
        return cached
    payload = json.loads(source.read_text(encoding="utf-8"))
    rows = payload["stations"] if isinstance(payload, dict) else payload
    stations = []
    seen = set()
    for row in rows:
        station = _planning_station(row)
        if station is None or station.id in seen:
            continue
        seen.add(station.id)
        stations.append(station)
    cached = tuple(stations)
    _CATALOG_CACHE[key] = cached
    return cached


def get_stations(path: Path | None = None) -> tuple[Station, ...]:
    """Return the station catalog, loading the JSON file at most once per path."""
    source = Path(path or settings.STATIONS_JSON)
    key = str(source.resolve())
    cached = _CATALOG_CACHE.get(key)
    if cached is None:
        cached = tuple(load_stations(source))
        _CATALOG_CACHE[key] = cached
    return cached


def clear_station_cache() -> None:
    _CATALOG_CACHE.clear()


def _parse_price(value) -> Decimal | None:
    text = (value or "").strip()
    if not text:
        return None
    try:
        price = Decimal(text)
    except InvalidOperation:
        return None
    if price <= 0:
        return None
    return price


def _valid_coordinate(lat_text: str, lon_text: str) -> bool:
    try:
        lat = Decimal(lat_text)
        lon = Decimal(lon_text)
    except InvalidOperation:
        return False
    return Decimal("-90") <= lat <= Decimal("90") and Decimal("-180") <= lon <= Decimal("180")


def _planning_station(item: dict) -> Station | None:
    """Skip a planning row with a bad price, bad coordinates, or no id.

    The first valid row for an id is kept. A later row with the same id is ignored.
    """
    if not isinstance(item, dict):
        return None
    station_id = str(item.get("id") or "").strip()
    if not station_id:
        return None
    price = _parse_price("" if item.get("price") is None else str(item.get("price")))
    lat_text = item.get("lat")
    lon_text = item.get("lon")
    if price is None or lat_text in (None, "") or lon_text in (None, ""):
        return None
    if not _valid_coordinate(str(lat_text), str(lon_text)):
        return None
    return Station(
        id=station_id,
        name=str(item.get("name") or ""),
        address=str(item.get("address") or ""),
        city=str(item.get("city") or ""),
        state=str(item.get("state") or ""),
        rack_id=str(item.get("rack_id") or ""),
        price=price,
        lat=Decimal(str(lat_text)),
        lon=Decimal(str(lon_text)),
    )


def _station_from_dict(item: dict) -> Station:
    return Station(
        id=str(item["id"]),
        name=item["name"],
        address=item["address"],
        city=item["city"],
        state=item["state"],
        rack_id=item.get("rack_id", ""),
        price=Decimal(item["price"]),
        lat=None if item.get("lat") in (None, "") else Decimal(item["lat"]),
        lon=None if item.get("lon") in (None, "") else Decimal(item["lon"]),
    )
