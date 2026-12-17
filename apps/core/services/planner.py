"""Match stations to a route corridor and choose minimum-cost fuel stops.

A station is a candidate when the nearest point on the route is within the
corridor width (10 miles by default). Range is then measured along the route.
This ignores the real detour off the highway, into the station, and back.

The truck starts with a full tank that is already paid for. Only fuel bought
along the way is added to the purchase cost.
"""

import math
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP

from django.conf import settings

from apps.core.services.stations import Station

EARTH_MILES = 3958.8
CELL_DEGREES = 0.25


class PlanFailure(Exception):
    def __init__(self, detail: str):
        super().__init__(detail)
        self.detail = detail


@dataclass(frozen=True)
class RouteStation:
    station: Station
    route_mile: Decimal


@dataclass(frozen=True)
class Purchase:
    station: Station
    route_mile: Decimal
    gallons: Decimal
    cost: Decimal


def attach_fuel_plan(payload: dict, stations: tuple[Station, ...]) -> dict:
    distance = Decimal(str(payload["distance_miles"]))
    coordinates = payload["route"]["geometry"]["coordinates"]
    matched = match_corridor(coordinates, stations, distance)
    plan = plan_refuel(distance, matched)
    purchases = sorted(plan["purchases"], key=lambda item: item.route_mile)
    payload["fuel_consumed_gallons"] = _gallons(plan["consumed"])
    payload["fuel_purchased_gallons"] = _gallons(plan["purchased"])
    payload["fuel_purchase_cost"] = _money(plan["cost"])
    payload["stops"] = [_stop_dict(purchase) for purchase in purchases]
    payload["map"] = {
        "type": "FeatureCollection",
        "features": [payload["route"], *(_stop_feature(purchase) for purchase in purchases)],
    }
    return payload


def match_corridor(
    coordinates: list,
    stations: tuple[Station, ...] | list[Station],
    distance_miles: Decimal,
    corridor_miles: Decimal | None = None,
) -> list[RouteStation]:
    """Return stations inside the corridor, with miles scaled to distance_miles."""
    width = Decimal(corridor_miles if corridor_miles is not None else settings.FUEL_CORRIDOR_MILES)
    if len(coordinates) < 2:
        raise PlanFailure("The route geometry is empty.")

    segments = _segments(coordinates)
    geometry_miles = sum((segment["miles"] for segment in segments), Decimal("0"))
    if geometry_miles <= 0 or distance_miles <= 0:
        raise PlanFailure("The route length is zero.")
    scale = distance_miles / geometry_miles

    index = defaultdict(list)
    for station in stations:
        if station.lat is None or station.lon is None:
            continue
        index[_bucket(float(station.lat), float(station.lon))].append(station)

    pad = float(width) / 69.0 + CELL_DEGREES
    seen = set()
    nearby: list[Station] = []
    for segment in segments:
        min_lat = min(segment["lat1"], segment["lat2"]) - pad
        max_lat = max(segment["lat1"], segment["lat2"]) + pad
        min_lon = min(segment["lon1"], segment["lon2"]) - pad
        max_lon = max(segment["lon1"], segment["lon2"]) + pad
        for lat_bucket in range(math.floor(min_lat / CELL_DEGREES), math.floor(max_lat / CELL_DEGREES) + 1):
            for lon_bucket in range(math.floor(min_lon / CELL_DEGREES), math.floor(max_lon / CELL_DEGREES) + 1):
                for station in index.get((lat_bucket, lon_bucket), ()):
                    if station.id in seen:
                        continue
                    seen.add(station.id)
                    nearby.append(station)

    matched: list[RouteStation] = []
    for station in nearby:
        closest = _closest_on_route(float(station.lat), float(station.lon), segments)
        if closest is None or Decimal(str(closest[0])) > width:
            continue
        route_mile = (closest[1] * scale).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
        if Decimal("0") < route_mile < distance_miles:
            matched.append(RouteStation(station, route_mile))
    return matched


def plan_refuel(distance_miles: Decimal, candidates: list[RouteStation]) -> dict:
    """Greedy refuel from a full tank. Raises PlanFailure when the trip cannot be covered."""
    tank = Decimal(settings.FUEL_TANK_GALLONS)
    mpg = Decimal(settings.FUEL_MILES_PER_GALLON)
    full_range = tank * mpg
    available = [item for item in candidates if Decimal("0") < item.route_mile < distance_miles]
    position = Decimal("0")
    fuel = tank
    purchases: list[Purchase] = []

    for _ in range(len(available) + 1):
        remaining = distance_miles - position
        if fuel * mpg >= remaining:
            return {
                "consumed": distance_miles / mpg,
                "purchased": sum((item.gallons for item in purchases), Decimal("0")),
                "cost": sum((item.cost for item in purchases), Decimal("0")),
                "purchases": purchases,
            }

        reachable = [
            item for item in available
            if item.route_mile > position and item.route_mile - position <= fuel * mpg
        ]
        if not reachable:
            raise PlanFailure("No reachable fuel station covers the rest of this route.")

        chosen = min(reachable, key=lambda item: (item.station.price, -item.route_mile))
        burned = (chosen.route_mile - position) / mpg
        if burned > fuel:
            raise PlanFailure("No reachable fuel station covers the rest of this route.")
        fuel -= burned
        position = chosen.route_mile

        window_end = position + full_range
        cheaper_miles = [
            item.route_mile for item in available
            if position < item.route_mile <= window_end and item.station.price < chosen.station.price
        ]
        if cheaper_miles:
            needed = (min(cheaper_miles) - position) / mpg
        else:
            miles_to_finish = distance_miles - position
            needed = miles_to_finish / mpg if miles_to_finish <= full_range else tank
        if needed > tank:
            needed = tank
        purchase = needed - fuel
        if purchase < 0:
            purchase = Decimal("0")
        if fuel + purchase > tank:
            purchase = tank - fuel
        if purchase > 0:
            cost = (purchase * chosen.station.price).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            purchases.append(Purchase(chosen.station, position, purchase, cost))
            fuel += purchase

    raise PlanFailure("No reachable fuel station covers the rest of this route.")


def _segments(coordinates: list) -> list[dict]:
    segments = []
    traveled = Decimal("0")
    for start, end in zip(coordinates, coordinates[1:]):
        lon1, lat1 = float(start[0]), float(start[1])
        lon2, lat2 = float(end[0]), float(end[1])
        miles = Decimal(str(haversine_miles(lat1, lon1, lat2, lon2)))
        segments.append({
            "lat1": lat1,
            "lon1": lon1,
            "lat2": lat2,
            "lon2": lon2,
            "mile": traveled,
            "miles": miles,
        })
        traveled += miles
    return segments


def _closest_on_route(lat: float, lon: float, segments: list[dict]) -> tuple[float, Decimal] | None:
    best_distance = None
    best_mile = Decimal("0")
    for segment in segments:
        distance, mile = _point_to_segment(
            lat,
            lon,
            segment["lat1"],
            segment["lon1"],
            segment["lat2"],
            segment["lon2"],
            segment["mile"],
            segment["miles"],
        )
        if best_distance is None or distance < best_distance:
            best_distance = distance
            best_mile = mile
    if best_distance is None:
        return None
    return best_distance, best_mile


def _point_to_segment(lat, lon, lat1, lon1, lat2, lon2, mile_at_start: Decimal, seg_miles: Decimal):
    lat0 = (lat1 + lat2) / 2
    px, py = _xy(lat, lon, lat0)
    ax, ay = _xy(lat1, lon1, lat0)
    bx, by = _xy(lat2, lon2, lat0)
    dx, dy = bx - ax, by - ay
    length2 = dx * dx + dy * dy
    if length2 == 0:
        return math.hypot(px - ax, py - ay), mile_at_start
    fraction = ((px - ax) * dx + (py - ay) * dy) / length2
    fraction = max(0.0, min(1.0, fraction))
    nearest_x = ax + fraction * dx
    nearest_y = ay + fraction * dy
    along = mile_at_start + (Decimal(str(fraction)) * seg_miles)
    return math.hypot(px - nearest_x, py - nearest_y), along


def _xy(lat: float, lon: float, lat0: float) -> tuple[float, float]:
    x = math.radians(lon) * math.cos(math.radians(lat0)) * EARTH_MILES
    y = math.radians(lat) * EARTH_MILES
    return x, y


def haversine_miles(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (lat1, lon1, lat2, lon2))
    span = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 2 * EARTH_MILES * math.asin(math.sqrt(span))


def _bucket(lat: float, lon: float) -> tuple[int, int]:
    return math.floor(lat / CELL_DEGREES), math.floor(lon / CELL_DEGREES)


def _stop_dict(purchase: Purchase) -> dict:
    station = purchase.station
    return {
        "name": station.name,
        "address": station.address,
        "city": station.city,
        "state": station.state,
        "lat": format(station.lat, "f"),
        "lon": format(station.lon, "f"),
        "price_per_gallon": _unit_price(station.price),
        "gallons_purchased": _gallons(purchase.gallons),
        "cost": _money(purchase.cost),
        "route_mile": format(purchase.route_mile.quantize(Decimal("0.001"), rounding=ROUND_HALF_UP), "f"),
    }


def _stop_feature(purchase: Purchase) -> dict:
    body = _stop_dict(purchase)
    return {
        "type": "Feature",
        "geometry": {
            "type": "Point",
            "coordinates": [float(purchase.station.lon), float(purchase.station.lat)],
        },
        "properties": body,
    }


def _gallons(value: Decimal) -> str:
    return format(value.quantize(Decimal("0.001"), rounding=ROUND_HALF_UP), "f")


def _money(value: Decimal) -> str:
    """Dollar amount rounded half-up to the cent, always with two decimal places."""
    return format(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP), "f")


def _unit_price(value: Decimal) -> str:
    """Catalog price with at least two decimal places. Extra digits stay exact."""
    text = format(value, "f")
    whole, _, fraction = text.partition(".")
    if len(fraction) < 2:
        fraction = fraction.ljust(2, "0")
    return f"{whole}.{fraction}"
