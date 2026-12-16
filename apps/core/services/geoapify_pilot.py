"""100-station Geoapify pilot. Does not read or write the Census catalog."""

import re
from collections import defaultdict

from apps.core.services.stations import Station

PILOT_SIZE = 100
QUOTAS = (
    ("chain_exit", 25),
    ("chain_highway", 20),
    ("independent_exit", 25),
    ("independent_highway", 20),
    ("independent_other", 10),
)

CHAIN_MARKERS = (
    "PILOT",
    "FLYING J",
    "LOVES",
    "LOVE'S",
    "PETRO",
    "KWIK TRIP",
    "KWIK",
    "CIRCLE K",
    "CASEY",
    "QUIKTRIP",
    "QUIK TRIP",
    "SPEEDWAY",
    "SHELL",
    "AMBEST",
    "ONE9",
)

NAME_STOPWORDS = {
    "THE", "OF", "AND", "AT", "BY", "TRUCK", "STOP", "TRAVEL", "CENTER",
    "CENTRE", "PLAZA", "STORE", "SHOP", "FUEL", "GAS", "STATION",
}

COARSE_TYPES = {
    "country", "state", "city", "county", "postcode", "district",
    "suburb", "neighbourhood", "neighborhood", "municipality",
}

COARSE_MATCHES = {
    "match_by_city", "match_by_district", "match_by_country",
    "match_by_postcode", "match_by_county", "match_by_state",
}

ACCEPTED_TYPES = {"amenity", "building"}
SAME_PLACE_MILES = 0.3

STATE_NAMES = {
    "AL": "alabama", "AK": "alaska", "AZ": "arizona", "AR": "arkansas",
    "CA": "california", "CO": "colorado", "CT": "connecticut", "DE": "delaware",
    "DC": "district of columbia", "FL": "florida", "GA": "georgia", "HI": "hawaii",
    "ID": "idaho", "IL": "illinois", "IN": "indiana", "IA": "iowa", "KS": "kansas",
    "KY": "kentucky", "LA": "louisiana", "ME": "maine", "MD": "maryland",
    "MA": "massachusetts", "MI": "michigan", "MN": "minnesota", "MS": "mississippi",
    "MO": "missouri", "MT": "montana", "NE": "nebraska", "NV": "nevada",
    "NH": "new hampshire", "NJ": "new jersey", "NM": "new mexico", "NY": "new york",
    "NC": "north carolina", "ND": "north dakota", "OH": "ohio", "OK": "oklahoma",
    "OR": "oregon", "PA": "pennsylvania", "RI": "rhode island", "SC": "south carolina",
    "SD": "south dakota", "TN": "tennessee", "TX": "texas", "UT": "utah",
    "VT": "vermont", "VA": "virginia", "WA": "washington", "WV": "west virginia",
    "WI": "wisconsin", "WY": "wyoming",
}


def station_category(station: Station) -> str:
    chain = "chain" if _is_chain(station.name) else "independent"
    text = station.address.upper()
    if "EXIT" in text:
        kind = "exit"
    elif (
        "&" in text
        or " HWY" in text
        or "HIGHWAY" in text
        or "INTERSTATE" in text
        or text.startswith(("I-", "I ", "US-", "US ", "SR-", "SR ", "SH-", "CR-", "CR ", "HWY"))
    ):
        kind = "highway"
    else:
        kind = "other"
    return f"{chain}_{kind}"


def build_query(station: Station) -> str:
    return f"{station.name}, {station.address}, {station.city}, {station.state}, USA"


def select_pilot_stations(stations: list[Station], excluded_ids: set[str]) -> list[tuple[Station, str]]:
    """Pick 100 unmatched stations, spread across states inside each category."""
    buckets = {name: [] for name, _ in QUOTAS}
    for station in stations:
        if station.id in excluded_ids:
            continue
        category = station_category(station)
        if category in buckets:
            buckets[category].append(station)

    selected: list[tuple[Station, str]] = []
    used: set[str] = set()
    for category, quota in QUOTAS:
        for station in _spread_by_state(buckets[category], quota):
            selected.append((station, category))
            used.add(station.id)

    if len(selected) < PILOT_SIZE:
        leftovers = [
            station for station in stations
            if station.id not in excluded_ids and station.id not in used
        ]
        for station in _spread_by_state(leftovers, PILOT_SIZE - len(selected)):
            selected.append((station, station_category(station)))

    return selected[:PILOT_SIZE]


def judge_candidate(station: Station, payload) -> dict:
    """Accept one confident truck-stop hit. Never choose among different places."""
    candidates = _candidate_list(payload)
    if not candidates:
        return _decision(station, "rejected", "no_result")

    passed = []
    failures = []
    for candidate in candidates:
        reason = _rejection_reason(station, candidate)
        if reason is None:
            passed.append(candidate)
        else:
            failures.append(reason)

    if not passed:
        return _decision(station, "rejected", failures[0], candidates[0])

    if len(passed) == 1:
        return _decision(station, "accepted", "confident_match", passed[0])

    if _same_place(passed):
        ranked = sorted(passed, key=_confidence, reverse=True)
        if len(ranked) > 1 and _confidence(ranked[0]) == _confidence(ranked[1]):
            return _decision(station, "rejected", "ambiguous_same_confidence", ranked[0])
        return _decision(station, "accepted", "confident_match", ranked[0])

    return _decision(station, "rejected", "ambiguous_multiple_places", passed[0])


def _is_chain(name: str) -> bool:
    upper = name.upper()
    if any(marker in upper for marker in CHAIN_MARKERS):
        return True
    return re.search(r"\bTA\b", upper) is not None


def _spread_by_state(stations: list[Station], limit: int) -> list[Station]:
    by_state = defaultdict(list)
    for station in sorted(stations, key=lambda item: int(item.id) if item.id.isdigit() else item.id):
        by_state[station.state].append(station)
    picked = []
    while len(picked) < limit and any(by_state.values()):
        for state in sorted(by_state):
            if not by_state[state]:
                continue
            picked.append(by_state[state].pop(0))
            if len(picked) == limit:
                break
    return picked


def _candidate_list(payload) -> list[dict]:
    if payload is None or payload == {}:
        return []
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict) and item]
    if not isinstance(payload, dict):
        return []
    if "features" in payload:
        return [
            feature.get("properties", feature)
            for feature in payload["features"]
            if isinstance(feature, dict)
        ]
    if not payload.get("lat") and not payload.get("lon") and not payload.get("result_type"):
        return []
    return [payload]


def _rejection_reason(station: Station, candidate: dict) -> str | None:
    country = str(candidate.get("country_code") or "").lower()
    if country != "us":
        return "outside_usa"

    if not _state_matches(station.state, candidate):
        return "state_mismatch"

    if not _city_matches(station.city, candidate):
        return "city_mismatch"

    result_type = str(candidate.get("result_type") or "").lower()
    match_type = str((candidate.get("rank") or {}).get("match_type") or "").lower()
    if result_type in COARSE_TYPES or match_type in COARSE_MATCHES or result_type not in ACCEPTED_TYPES:
        return "coarse_or_unusable_result"

    lat, lon = candidate.get("lat"), candidate.get("lon")
    if lat is None or lon is None or not _inside_usa(station.state, lat, lon):
        return "invalid_coordinates"

    if not _name_associated(station.name, candidate):
        return "name_not_associated"

    return None


def _state_matches(state: str, candidate: dict) -> bool:
    code = str(candidate.get("state_code") or "").upper()
    if code:
        return code == state
    result_state = _compact(str(candidate.get("state") or ""))
    expected = _compact(STATE_NAMES.get(state, ""))
    return bool(expected) and result_state == expected


def _city_matches(city: str, candidate: dict) -> bool:
    expected = _place_key(city)
    for field in ("city", "town", "village", "hamlet", "municipality"):
        value = _place_key(str(candidate.get(field) or ""))
        if value and value == expected:
            return True
    return False


def _name_associated(station_name: str, candidate: dict) -> bool:
    result_name = " ".join(
        str(candidate.get(field) or "")
        for field in ("name", "address_line1")
    )
    result_compact = _compact(result_name)
    if not result_compact:
        return False

    station_upper = station_name.upper()
    result_upper = result_name.upper()
    if re.search(r"\bTA\b", station_upper) and re.search(r"\bTA\b", result_upper):
        return True
    if "LOVE" in station_upper and "LOVE" in result_upper:
        return True

    for token in _distinctive_tokens(station_name):
        if token in result_compact:
            return True
    return False


def _distinctive_tokens(name: str) -> list[str]:
    cleaned = re.sub(r"[^A-Z0-9 ]", " ", name.upper())
    cleaned = re.sub(r"\d+", " ", cleaned)
    return [word for word in cleaned.split() if len(word) > 2 and word not in NAME_STOPWORDS]


def _same_place(candidates: list[dict]) -> bool:
    points = [(float(item["lat"]), float(item["lon"])) for item in candidates]
    for index, origin in enumerate(points):
        for other in points[index + 1:]:
            if _miles(origin, other) > SAME_PLACE_MILES:
                return False
    return True


def _miles(origin: tuple[float, float], other: tuple[float, float]) -> float:
    from math import asin, cos, radians, sin, sqrt
    lat1, lon1 = radians(origin[0]), radians(origin[1])
    lat2, lon2 = radians(other[0]), radians(other[1])
    h = sin((lat2 - lat1) / 2) ** 2 + cos(lat1) * cos(lat2) * sin((lon2 - lon1) / 2) ** 2
    return 3958.8 * 2 * asin(sqrt(h))


def _confidence(candidate: dict) -> float:
    rank = candidate.get("rank") or {}
    try:
        return float(rank.get("confidence") or 0)
    except (TypeError, ValueError):
        return 0


def _inside_usa(state: str, lat, lon) -> bool:
    try:
        latitude = float(lat)
        longitude = float(lon)
    except (TypeError, ValueError):
        return False
    if state == "AK":
        return 51 <= latitude <= 72 and -170 <= longitude <= -129
    if state == "HI":
        return 18 <= latitude <= 23 and -161 <= longitude <= -154
    return 24 <= latitude <= 50 and -125 <= longitude <= -66


def _compact(value: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", value.upper())


def _place_key(value: str) -> str:
    words = re.sub(r"[^A-Z0-9 ]", " ", value.upper()).split()
    if words and words[0] == "ST":
        words[0] = "SAINT"
    return "".join(words)


def _decision(station: Station, status: str, reason: str, candidate: dict | None = None) -> dict:
    record = {
        "id": station.id,
        "name": station.name,
        "address": station.address,
        "city": station.city,
        "state": station.state,
        "query": build_query(station),
        "decision": status,
        "reason": reason,
        "geocode_source": "geoapify" if status == "accepted" else None,
    }
    if candidate:
        rank = candidate.get("rank") or {}
        record.update({
            "result_name": candidate.get("name"),
            "result_type": candidate.get("result_type"),
            "category": candidate.get("category"),
            "result_city": candidate.get("city") or candidate.get("town") or candidate.get("village"),
            "result_state": candidate.get("state_code") or candidate.get("state"),
            "formatted": candidate.get("formatted"),
            "match_type": rank.get("match_type"),
            "confidence": rank.get("confidence"),
            "lat": candidate.get("lat"),
            "lon": candidate.get("lon"),
        })
    return record
