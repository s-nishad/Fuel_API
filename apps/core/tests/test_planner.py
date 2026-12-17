import hashlib
import json
import math
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from django.conf import settings
from django.test import SimpleTestCase, override_settings
from rest_framework.test import APIClient

from apps.core.services.planner import (
    EARTH_MILES,
    PlanFailure,
    RouteStation,
    haversine_miles,
    match_corridor,
    plan_refuel,
)
from apps.core.services.routing import clear_geocode_cache
from apps.core.services.stations import Station


def _station(station_id, price, lat="42", lon="-93"):
    return Station(
        id=station_id,
        name=f"STOP {station_id}",
        address="100 Main",
        city="Ames",
        state="IA",
        rack_id="9",
        price=Decimal(price),
        lat=Decimal(lat),
        lon=Decimal(lon),
    )


def _at(station_id, price, mile):
    return RouteStation(_station(station_id, price), Decimal(mile))


class RefuelTests(SimpleTestCase):
    def test_trip_under_500_miles_buys_nothing_even_when_a_station_is_available(self):
        plan = plan_refuel(Decimal("400"), [_at("1", "2.50", "100")])

        self.assertEqual(plan["consumed"], Decimal("40"))
        self.assertEqual(plan["purchased"], Decimal("0"))
        self.assertEqual(plan["cost"], Decimal("0.00"))
        self.assertEqual(plan["purchases"], [])

    def test_trip_of_exactly_500_miles_buys_nothing(self):
        plan = plan_refuel(Decimal("500"), [_at("1", "2.50", "200")])

        self.assertEqual(plan["consumed"], Decimal("50"))
        self.assertEqual(plan["purchased"], Decimal("0"))
        self.assertEqual(plan["cost"], Decimal("0.00"))

    def test_over_500_miles_buys_only_the_gallons_needed_to_finish(self):
        plan = plan_refuel(Decimal("600"), [_at("1", "3.10", "400")])

        purchase = plan["purchases"][0]
        self.assertEqual(len(plan["purchases"]), 1)
        self.assertEqual(purchase.gallons, Decimal("10"))
        self.assertEqual(purchase.cost, Decimal("31.00"))
        self.assertEqual(plan["purchased"], Decimal("10"))
        self.assertEqual(plan["consumed"], Decimal("60"))

    def test_cheapest_reachable_station_is_chosen(self):
        plan = plan_refuel(Decimal("700"), [
            _at("expensive", "5.00", "100"),
            _at("cheap", "3.00", "300"),
            _at("middle", "4.00", "450"),
        ])

        self.assertEqual([item.station.id for item in plan["purchases"]], ["cheap"])
        self.assertEqual(plan["purchases"][0].gallons, Decimal("20"))
        self.assertEqual(plan["cost"], Decimal("60.00"))

    def test_cheaper_station_past_the_current_range_limits_the_first_purchase(self):
        plan = plan_refuel(Decimal("900"), [
            _at("near", "5.00", "200"),
            _at("later", "2.00", "600"),
        ])

        self.assertEqual(
            [(item.station.id, item.gallons, item.cost) for item in plan["purchases"]],
            [("near", Decimal("10"), Decimal("50.00")), ("later", Decimal("30"), Decimal("60.00"))],
        )
        self.assertEqual(plan["purchased"], Decimal("40"))
        self.assertEqual(plan["cost"], Decimal("110.00"))
        self.assertEqual(plan["consumed"], Decimal("90"))

    def test_two_cheaper_stations_buy_only_enough_to_reach_the_nearest(self):
        plan = plan_refuel(Decimal("1200"), [
            _at("first", "8.00", "400"),
            _at("nearer", "5.00", "550"),
            _at("cheapest", "3.00", "800"),
        ])

        self.assertEqual(plan["purchases"][0].station.id, "first")
        self.assertEqual(plan["purchases"][0].gallons, Decimal("5"))
        self.assertEqual(plan["purchases"][0].cost, Decimal("40.00"))
        self.assertEqual([item.station.id for item in plan["purchases"]], ["first", "nearer", "cheapest"])
        self.assertEqual(
            [item.route_mile for item in plan["purchases"]],
            sorted(item.route_mile for item in plan["purchases"]),
        )
        self.assertEqual(plan["cost"], Decimal("285.00"))

    def test_equal_prices_choose_the_station_farther_along_the_route(self):
        plan = plan_refuel(Decimal("700"), [
            _at("early", "4.00", "100"),
            _at("later", "4.00", "250"),
        ])

        self.assertEqual([item.station.id for item in plan["purchases"]], ["later"])
        self.assertEqual(plan["purchases"][0].cost, Decimal("80.00"))

    def test_price_rounds_half_up_to_cents(self):
        plan = plan_refuel(Decimal("510"), [_at("1", "1.005", "490")])

        self.assertEqual(plan["purchases"][0].gallons, Decimal("1"))
        self.assertEqual(plan["purchases"][0].cost, Decimal("1.01"))

    def test_a_gap_the_tank_cannot_cross_is_rejected(self):
        with self.assertRaises(PlanFailure) as raised:
            plan_refuel(Decimal("800"), [
                _at("early", "3.00", "100"),
                _at("late", "2.00", "700"),
            ])

        self.assertIn("No reachable fuel station", str(raised.exception))

    def test_no_station_inside_the_initial_range_is_rejected(self):
        with self.assertRaises(PlanFailure):
            plan_refuel(Decimal("600"), [_at("too-far", "3.00", "550")])


class CorridorTests(SimpleTestCase):
    def test_only_a_station_inside_the_corridor_is_kept(self):
        lat1 = 42.0
        lon = -93.0
        lat2 = lat1 + math.degrees(100 / EARTH_MILES)
        distance = Decimal(str(haversine_miles(lat1, lon, lat2, lon)))
        middle = (lat1 + lat2) / 2
        east_5 = lon + math.degrees(5 / (EARTH_MILES * math.cos(math.radians(middle))))
        east_20 = lon + math.degrees(20 / (EARTH_MILES * math.cos(math.radians(middle))))
        stations = (
            _station("near", "3.00", lat=f"{middle}", lon=f"{east_5}"),
            _station("outside", "2.00", lat=f"{middle}", lon=f"{east_20}"),
            _station("florida", "1.00", lat="25.7", lon="-80.2"),
        )

        matched = match_corridor([[lon, lat1], [lon, lat2]], stations, distance)

        self.assertEqual([item.station.id for item in matched], ["near"])
        self.assertAlmostEqual(float(matched[0].route_mile), float(distance) / 2, delta=1)


@override_settings(
    NOMINATIM_BASE_URL="https://nominatim.test",
    OSRM_BASE_URL="https://osrm.test",
    NOMINATIM_USER_AGENT="FuelRouteAPI/test",
    NOMINATIM_TIMEOUT=2,
    OSRM_TIMEOUT=2,
)
class FuelApiTests(SimpleTestCase):
    def setUp(self):
        clear_geocode_cache()
        self.client = APIClient()

    def test_a_long_mocked_route_returns_a_stop_and_a_map_point(self):
        lat1 = 42.0
        lon = -93.0
        lat2 = lat1 + math.degrees(10 / EARTH_MILES)
        middle = (lat1 + lat2) / 2
        station = _station("1", "4.00", lat=f"{middle}", lon=f"{lon}")
        payload = {
            "code": "Ok",
            "routes": [{
                "distance": 965606.4,
                "duration": 36000,
                "geometry": {"type": "LineString", "coordinates": [[lon, lat1], [lon, lat2]]},
            }],
        }

        def fake_get(url, params=None, headers=None, timeout=None):
            response = type("Response", (), {})()
            response.status_code = 200
            response.json = lambda: payload
            return response

        with patch("apps.core.services.routing.requests.get", fake_get), \
                patch("apps.core.views.load_planning_stations", return_value=(station,)):
            response = self.client.post("/api/v1/route/", {
                "start": {"lat": lat1, "lon": lon},
                "finish": {"lat": lat2, "lon": lon},
            }, format="json")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["distance_miles"], 600.0)
        self.assertEqual(response.data["fuel_consumed_gallons"], "60.000")
        self.assertEqual(len(response.data["stops"]), 1)
        self.assertEqual(response.data["stops"][0]["gallons_purchased"], "10.000")
        self.assertEqual(response.data["stops"][0]["cost"], "40.00")
        self.assertEqual(response.data["fuel_purchase_cost"], "40.00")
        self.assertEqual(response.data["map"]["type"], "FeatureCollection")
        self.assertEqual(len(response.data["map"]["features"]), 2)
        self.assertEqual(response.data["map"]["features"][1]["geometry"]["type"], "Point")

    def test_insufficient_coverage_is_a_client_error(self):
        payload = {
            "code": "Ok",
            "routes": [{
                "distance": 1287475.2,
                "duration": 40000,
                "geometry": {
                    "type": "LineString",
                    "coordinates": [[-93.0, 42.0], [-93.0, 42.2]],
                },
            }],
        }

        def fake_get(url, params=None, headers=None, timeout=None):
            response = type("Response", (), {})()
            response.status_code = 200
            response.json = lambda: payload
            return response

        with patch("apps.core.services.routing.requests.get", fake_get), \
                patch("apps.core.views.load_planning_stations", return_value=()):
            response = self.client.post("/api/v1/route/", {
                "start": {"lat": 42.0, "lon": -93.0},
                "finish": {"lat": 42.2, "lon": -93.0},
            }, format="json")

        self.assertEqual(response.status_code, 400)
        self.assertIn("No reachable fuel station", response.data["detail"])

    def test_catalog_files_are_not_rewritten(self):
        census = Path(settings.STATIONS_JSON).read_bytes()
        catalog = json.loads(Path(settings.TEST_STATIONS_JSON).read_text(encoding="utf-8"))

        self.assertEqual(
            hashlib.sha256(census).hexdigest(),
            "18ff164147096c8b78e22e53ef6e5f1b1ab795774b7c07ffbc26470c25d5b547",
        )
        self.assertEqual(catalog["counts"], {"census": 526, "osm": 18, "total": 544})
