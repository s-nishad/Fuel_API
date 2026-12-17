"""Read fuel stations and city boundaries from a local Geofabrik PBF."""

import osmium

from apps.core.services.osm_match import FuelPlace, city_key, point_in_ring

STATE_NAMES = {
    "AL": "ALABAMA", "AK": "ALASKA", "AZ": "ARIZONA", "AR": "ARKANSAS",
    "CA": "CALIFORNIA", "CO": "COLORADO", "CT": "CONNECTICUT", "DE": "DELAWARE",
    "DC": "DISTRICT OF COLUMBIA", "FL": "FLORIDA", "GA": "GEORGIA", "HI": "HAWAII",
    "ID": "IDAHO", "IL": "ILLINOIS", "IN": "INDIANA", "IA": "IOWA", "KS": "KANSAS",
    "KY": "KENTUCKY", "LA": "LOUISIANA", "ME": "MAINE", "MD": "MARYLAND",
    "MA": "MASSACHUSETTS", "MI": "MICHIGAN", "MN": "MINNESOTA", "MS": "MISSISSIPPI",
    "MO": "MISSOURI", "MT": "MONTANA", "NE": "NEBRASKA", "NV": "NEVADA",
    "NH": "NEW HAMPSHIRE", "NJ": "NEW JERSEY", "NM": "NEW MEXICO", "NY": "NEW YORK",
    "NC": "NORTH CAROLINA", "ND": "NORTH DAKOTA", "OH": "OHIO", "OK": "OKLAHOMA",
    "OR": "OREGON", "PA": "PENNSYLVANIA", "RI": "RHODE ISLAND", "SC": "SOUTH CAROLINA",
    "SD": "SOUTH DAKOTA", "TN": "TENNESSEE", "TX": "TEXAS", "UT": "UTAH",
    "VT": "VERMONT", "VA": "VIRGINIA", "WA": "WASHINGTON", "WV": "WEST VIRGINIA",
    "WI": "WISCONSIN", "WY": "WYOMING",
}


class _BoundaryIndex(osmium.SimpleHandler):
    """Collect city and township relation members. Ways appear before relations in a PBF."""

    def __init__(self):
        super().__init__()
        self.way_ids = set()
        self.relations = []

    def relation(self, relation):
        tags = relation.tags
        level = str(tags.get("admin_level") or "")
        name = str(tags.get("name") or "")
        if tags.get("boundary") != "administrative" or level not in {"7", "8"} or not name:
            return
        outers = []
        inners = []
        for member in relation.members:
            if member.type not in {"w", "way"}:
                continue
            self.way_ids.add(member.ref)
            if member.role == "inner":
                inners.append(member.ref)
            else:
                outers.append(member.ref)
        if outers:
            self.relations.append({
                "name": name,
                "level": level,
                "outers": outers,
                "inners": inners,
            })


class _MapHandler(osmium.SimpleHandler):
    def __init__(self, state_code: str, way_ids: set[int]):
        super().__init__()
        self.state_code = state_code
        self.way_ids = way_ids
        self.fuels = []
        self.way_lines = {}
        self.closed_ways = []

    def node(self, node):
        if node.tags.get("amenity") == "fuel" and node.location.valid():
            self.fuels.append(_fuel_from_tags(
                f"node/{node.id}",
                node.tags,
                node.location.lat,
                node.location.lon,
                self.state_code,
            ))

    def way(self, way):
        points = _way_points(way)
        if way.tags.get("amenity") == "fuel" and points:
            latitude = sum(point[0] for point in points) / len(points)
            longitude = sum(point[1] for point in points) / len(points)
            self.fuels.append(_fuel_from_tags(
                f"way/{way.id}",
                way.tags,
                latitude,
                longitude,
                self.state_code,
            ))
        if way.id in self.way_ids and points:
            self.way_lines[way.id] = points
        level = _tag(way.tags, "admin_level")
        name = _tag(way.tags, "name")
        if (
            way.tags.get("boundary") == "administrative"
            and level in {"7", "8"}
            and name
            and way.is_closed()
            and len(points) >= 4
        ):
            self.closed_ways.append(_polygon(name, level, [points], []))


def extract_fuel_places(path, state_code: str) -> tuple[list[FuelPlace], dict]:
    index = _BoundaryIndex()
    index.apply_file(path, locations=False)
    handler = _MapHandler(state_code, index.way_ids)
    handler.apply_file(path, locations=True, idx="flex_mem")
    boundaries = list(handler.closed_ways)
    assembled = 0
    for relation in index.relations:
        outers = _assemble_rings(relation["outers"], handler.way_lines)
        inners = _assemble_rings(relation["inners"], handler.way_lines)
        if not outers:
            continue
        boundaries.append(_polygon(relation["name"], relation["level"], outers, inners))
        assembled += 1

    tagged = sum(1 for place in handler.fuels if place.city_source == "tag")
    resolved = _fill_cities_from_boundaries(handler.fuels, boundaries)
    unresolved = sum(1 for place in handler.fuels if not place.city)
    return handler.fuels, {
        "fuel_features": len(handler.fuels),
        "city_from_tag": tagged,
        "city_from_boundary": resolved,
        "city_unresolved": unresolved,
        "boundary_polygons": len(boundaries),
        "admin_relations": len(index.relations),
        "admin_relations_assembled": assembled,
        "admin_closed_ways": len(handler.closed_ways),
    }


def _fuel_from_tags(osm_id, tags, lat, lon, extract_state: str) -> FuelPlace:
    city = _tag(tags, "addr:city") or _tag(tags, "addr:place") or _tag(tags, "is_in:city")
    state = _state_code(_tag(tags, "addr:state") or _tag(tags, "addr:state_code") or extract_state, extract_state)
    return FuelPlace(
        osm_id=osm_id,
        name=_tag(tags, "name"),
        brand=_tag(tags, "brand"),
        operator=_tag(tags, "operator"),
        city=city.strip(),
        city_source="tag" if city else "",
        state=state,
        street=_tag(tags, "addr:street"),
        lat=float(lat),
        lon=float(lon),
        ref=_tag(tags, "ref"),
    )


def _tag(tags, key: str) -> str:
    value = tags.get(key)
    return "" if value is None else str(value)


def _fill_cities_from_boundaries(places: list[FuelPlace], boundaries: list[dict]) -> int:
    resolved = 0
    for place in places:
        if place.city:
            continue
        found = []
        for boundary in boundaries:
            min_lat, max_lat, min_lon, max_lon = boundary["bbox"]
            if not (min_lat <= place.lat <= max_lat and min_lon <= place.lon <= max_lon):
                continue
            inside = any(point_in_ring(place.lat, place.lon, ring) for ring in boundary["outers"])
            in_hole = any(point_in_ring(place.lat, place.lon, ring) for ring in boundary["inners"])
            if inside and not in_hole:
                found.append(boundary)
        level_eight = [boundary for boundary in found if boundary["level"] == "8"]
        chosen = level_eight or found
        names = {boundary["name"] for boundary in chosen}
        if len(names) == 1:
            place.city = names.pop()
            place.city_source = "boundary"
            place.boundary_level = chosen[0]["level"]
            resolved += 1
    return resolved


def _assemble_rings(way_ids: list[int], lines: dict[int, list]) -> list[list]:
    remaining = [list(lines[way_id]) for way_id in way_ids if way_id in lines and len(lines[way_id]) >= 2]
    rings = []
    while remaining:
        ring = remaining.pop(0)
        progressed = True
        while progressed and not _same_point(ring[0], ring[-1]):
            progressed = False
            for index, line in enumerate(remaining):
                if _same_point(ring[-1], line[0]):
                    ring.extend(line[1:])
                elif _same_point(ring[-1], line[-1]):
                    ring.extend(list(reversed(line))[1:])
                else:
                    continue
                remaining.pop(index)
                progressed = True
                break
        if _same_point(ring[0], ring[-1]) and len(ring) >= 4:
            rings.append(ring)
    return rings


def _polygon(name: str, level: str, outers: list, inners: list) -> dict:
    points = [point for ring in outers for point in ring]
    return {
        "name": name,
        "level": level,
        "outers": outers,
        "inners": inners,
        "bbox": _bbox(points),
    }


def _way_points(way) -> list[tuple[float, float]]:
    return [
        (node.location.lat, node.location.lon)
        for node in way.nodes
        if node.location.valid()
    ]


def _same_point(left: tuple[float, float], right: tuple[float, float]) -> bool:
    return left == right


def _state_code(value: str, fallback: str) -> str:
    text = value.strip().upper()
    if text in STATE_NAMES:
        return text
    for code, name in STATE_NAMES.items():
        if text in {name, f"US-{code}"}:
            return code
    return fallback


def _bbox(points: list[tuple[float, float]]) -> tuple[float, float, float, float]:
    latitudes = [point[0] for point in points]
    longitudes = [point[1] for point in points]
    return min(latitudes), max(latitudes), min(longitudes), max(longitudes)


def place_to_dict(place: FuelPlace) -> dict:
    return {
        "osm_id": place.osm_id,
        "name": place.name,
        "brand": place.brand,
        "operator": place.operator,
        "city": place.city,
        "city_source": place.city_source,
        "state": place.state,
        "street": place.street,
        "ref": place.ref,
        "boundary_level": place.boundary_level,
        "lat": place.lat,
        "lon": place.lon,
        "city_key": city_key(place.city),
    }
