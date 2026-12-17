"""Build a review catalog for API tests.

The Census file is only read. OpenStreetMap rows are the accepted Iowa
pilot matches, minus the two matches held back for review.
"""

import hashlib
import json
from decimal import Decimal
from pathlib import Path

from django.conf import settings

from apps.core.services.stations import clean_station_rows, read_price_rows

# Casey's in Wapello has no OSM name. BP in Delaware is a two-letter name
# beside a second BP feature. Both stay out of the test catalog.
EXCLUDED_MATCHES = (
    {"id": "66809", "name": "CASEYS #3449", "city": "Wapello"},
    {"id": "62316", "name": "BP", "city": "Delaware"},
)


def build_test_catalog(
    census_path: Path | None = None,
    pilot_path: Path | None = None,
) -> dict:
    census_file = Path(census_path or settings.STATIONS_JSON)
    pilot_file = Path(pilot_path or settings.BASE_DIR / "data" / "osm_match_pilot.json")
    census_bytes = census_file.read_bytes()
    census_rows = json.loads(census_bytes)
    pilot = json.loads(pilot_file.read_text(encoding="utf-8"))
    prices = {station.id: station for station in clean_station_rows(read_price_rows())[0]}

    excluded_keys = {(item["id"], item["name"], item["city"]) for item in EXCLUDED_MATCHES}
    seen_excluded = set()
    osm_rows = []
    for match in pilot["accepted_matches"]:
        key = (match["id"], match["name"], match["city"])
        if key in excluded_keys:
            seen_excluded.add(key)
            continue
        if match["state"] != "IA":
            raise ValueError(f"Pilot match {match['id']} is not an Iowa station.")
        source = prices[match["id"]]
        osm_rows.append({
            "id": source.id,
            "name": source.name,
            "address": source.address,
            "city": source.city,
            "state": source.state,
            "rack_id": source.rack_id,
            "price": format(source.price, "f"),
            "lat": _coordinate(match["lat"]),
            "lon": _coordinate(match["lon"]),
            "geocode_source": "openstreetmap",
            "osm_id": match["osm_id"],
            "match_method": match["method"],
            "osm_name": match["osm_name"],
            "osm_brand": match["osm_brand"],
            "osm_operator": match["osm_operator"],
            "osm_city": match["osm_city"],
            "osm_city_source": match["osm_city_source"],
            "osm_street": match["osm_street"],
            "osm_ref": match["osm_ref"],
            "boundary_level": match.get("boundary_level") or "",
        })

    if seen_excluded != excluded_keys:
        missing = excluded_keys - seen_excluded
        raise ValueError(f"Expected exclusions were not in the pilot file: {sorted(missing)}")

    census_ids = {row["id"] for row in census_rows}
    osm_rows = [row for row in osm_rows if row["id"] not in census_ids]
    osm_rows.sort(key=lambda row: int(row["id"]))
    return {
        "census_catalog_sha256": hashlib.sha256(census_bytes).hexdigest(),
        "scope": (
            "Census rows are copies of data/stations.json. "
            "OpenStreetMap attribution applies only to rows whose geocode_source is openstreetmap."
        ),
        "excluded_matches": list(EXCLUDED_MATCHES),
        "counts": {
            "census": len(census_rows),
            "osm": len(osm_rows),
            "total": len(census_rows) + len(osm_rows),
        },
        "attribution": pilot["attribution"],
        "stations": list(census_rows) + osm_rows,
    }


def _coordinate(value) -> str:
    quantized = Decimal(str(value)).quantize(Decimal("0.0000001"))
    return format(quantized, "f")
