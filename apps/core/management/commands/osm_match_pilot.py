import hashlib
import json
from collections import Counter
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from apps.core.services.geoapify_pilot import select_pilot_stations
from apps.core.services.osm_extract import extract_fuel_places, place_to_dict
from apps.core.services.osm_match import match_station, nearby_fuel, normalize_business_name, store_number
from apps.core.services.stations import clean_station_rows, read_price_rows

ATTRIBUTION = {
    "source": "OpenStreetMap contributors, via the Geofabrik Iowa extract",
    "copyright": "© OpenStreetMap contributors",
    "license": "Open Database License (ODbL) 1.0",
    "license_url": "https://opendatacommons.org/licenses/odbl/1.0/",
    "copyright_url": "https://www.openstreetmap.org/copyright",
    "distribution": (
        "These coordinates are a derived database. Publishing the enriched "
        "catalog as one database can make the share-alike duty apply to that "
        "derived database. Keep the original fuel-price CSV separate from the "
        "OSM coordinates, and keep this attribution with any copy of the coordinates."
    ),
}


class Command(BaseCommand):
    help = "Match a small Iowa sample to a local Geofabrik extract. Does not change stations.json."

    def handle(self, *args, **options):
        catalog_path = Path(settings.STATIONS_JSON)
        original = catalog_path.read_bytes()
        original_hash = hashlib.sha256(original).hexdigest()
        census_ids = {item["id"] for item in json.loads(original)}

        pbf = Path(settings.BASE_DIR) / "data" / "osm_source" / "iowa-latest.osm.pbf"
        if not pbf.exists():
            raise CommandError(f"Missing local extract: {pbf}")

        self.stdout.write(f"Reading {pbf.name} ({pbf.stat().st_size} bytes)")
        self.stdout.flush()
        places, extract_stats = extract_fuel_places(pbf, "IA")
        by_id = {place.osm_id: place for place in places}
        stations, _stats = clean_station_rows(read_price_rows())
        iowa_unmatched = [
            station for station in stations
            if station.state == "IA" and station.id not in census_ids
        ]
        selected = select_pilot_stations(iowa_unmatched, set())
        results = []
        for station, category in selected:
            decision = match_station(station, places)
            decision["sample_category"] = category
            if decision["decision"] == "accepted":
                place = by_id[decision["osm_id"]]
                nearby = nearby_fuel(place, places)
                decision["nearby_fuel"] = [_place_brief(item) for item in nearby]
                decision["review_flags"] = _review_flags(decision, nearby)
            results.append(decision)

        accepted = [item for item in results if item["decision"] == "accepted"]
        rejected = [item for item in results if item["decision"] == "rejected"]
        by_category = {}
        for item in results:
            bucket = by_category.setdefault(item["sample_category"], {"accepted": 0, "rejected": 0})
            bucket[item["decision"]] += 1

        report = {
            "extract": {
                "provider": "Geofabrik",
                "region": "Iowa, United States",
                "file": pbf.name,
                "url": "https://download.geofabrik.de/north-america/us/iowa-latest.osm.pbf",
                "why_not_national_file": (
                    "The full Geofabrik US extract is 11.5 GB. Iowa is a 129 MB "
                    "slice of that same US dataset, processed on disk. No Overpass request was made."
                ),
            },
            "extract_stats": extract_stats,
            "census_catalog_sha256": original_hash,
            "iowa_unmatched_stations": len(iowa_unmatched),
            "pilot_stations": len(results),
            "accepted": len(accepted),
            "rejected": len(rejected),
            "acceptance_percentage": round(100 * len(accepted) / len(results), 2) if results else 0,
            "by_category": by_category,
            "rejection_reasons": dict(Counter(item["reason"] for item in rejected)),
            "accepted_methods": dict(Counter(item["method"] for item in accepted)),
            "accepted_city_sources": dict(Counter(item["osm_city_source"] for item in accepted)),
            "accepted_boundary_levels": dict(Counter(
                item["boundary_level"] or "tag" for item in accepted
            )),
            "matching_notes": [
                "A match needs one amenity=fuel feature, the same state, and the same city.",
                "City tags checked are addr:city, addr:place, and is_in:city. If none is present, the point must fall in exactly one admin_level 8 polygon. If no city polygon contains it, exactly one admin_level 7 polygon is used. Anything else stays unresolved.",
                "Brands match only through the controlled alias list. When both the catalog name and the OSM name or ref contain a store number, the numbers must be equal.",
                "Independents match only on the full normalized business name. Shared generic words are not scored.",
                "Two or more candidates are rejected. A travel center drawn as two ways is left rejected rather than merged.",
                "Kwik Star is a separate brand from Kwik Trip. Kum & Go is on the brand list, but the sample category still uses the earlier chain list, which does not include Kum & Go.",
            ],
            "attribution": ATTRIBUTION,
            "accepted_matches": accepted,
            "ambiguous_matches": [item for item in rejected if item["reason"] == "ambiguous"],
            "unmatched_examples": _unmatched_examples(rejected),
        }
        destination = Path(settings.BASE_DIR) / "data" / "osm_match_pilot.json"
        fuel_destination = Path(settings.BASE_DIR) / "data" / "osm_fuel_iowa.json"
        fuel_destination.write_text(json.dumps({
            "attribution": ATTRIBUTION,
            "features": [place_to_dict(place) for place in places],
        }, indent=2), encoding="utf-8")
        destination.write_text(json.dumps(report, indent=2), encoding="utf-8")

        if catalog_path.read_bytes() != original:
            raise CommandError("data/stations.json changed. That file must stay untouched.")

        self.stdout.write(f"Fuel features: {extract_stats['fuel_features']}")
        self.stdout.write(
            "City tags {city_from_tag}, boundaries {city_from_boundary}, unresolved {city_unresolved}".format(
                **extract_stats
            )
        )
        self.stdout.write(f"Pilot stations: {len(results)}")
        self.stdout.write(f"Accepted: {len(accepted)}")
        self.stdout.write(f"Rejected: {len(rejected)}")
        for category, counts in sorted(by_category.items()):
            self.stdout.write(f"  {category}: accepted {counts['accepted']}, rejected {counts['rejected']}")
        self.stdout.write(self.style.SUCCESS(f"Wrote {destination}"))
        self.stdout.write(f"Census catalog unchanged: {original_hash}")


def _unmatched_examples(rejected: list[dict]) -> list[dict]:
    picked = []
    seen = Counter()
    for item in rejected:
        if item["reason"] != "no_confident_match":
            continue
        category = item["sample_category"]
        if seen[category] >= 3:
            continue
        seen[category] += 1
        picked.append(item)
    return picked


def _review_flags(decision: dict, nearby: list) -> list[str]:
    flags = []
    catalog_number = store_number(decision["name"])
    if decision["method"] != "brand_city_store_number" and catalog_number:
        flags.append("catalog_store_number_not_on_osm")
    if decision["method"] == "independent_exact_name":
        compact = normalize_business_name(decision["name"]).replace(" ", "")
        if len(compact) <= 3:
            flags.append("short_business_name")
    if not decision["osm_name"]:
        flags.append("osm_name_missing")
    if decision["osm_city_source"] == "boundary":
        flags.append("city_from_boundary")
        if decision.get("boundary_level") == "7":
            flags.append("township_boundary_not_city")
    if nearby:
        flags.append("other_fuel_within_150m")
    return flags


def _place_brief(place) -> dict:
    return {
        "osm_id": place.osm_id,
        "name": place.name,
        "brand": place.brand,
        "ref": place.ref,
        "city": place.city,
        "lat": place.lat,
        "lon": place.lon,
    }
