import hashlib
import json
import math
import time
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

from django.conf import settings
from django.test import SimpleTestCase
from rest_framework.test import APIClient

from apps.core.services.planner import EARTH_MILES, PlanFailure, attach_fuel_plan
from apps.core.services.stations import Station, clear_station_cache, load_planning_stations


def _station(station_id, price, lat, lon):
    return Station(
        id=station_id,
        name=f"STOP {station_id}",
        address="100 Main",
        city="Ames",
        state="IA",
        rack_id="9",
        price=Decimal(price),
        lat=Decimal(str(lat)),
        lon=Decimal(str(lon)),
    )


class StationRowTests(SimpleTestCase):
    def test_invalid_rows_are_skipped_and_the_first_id_wins(self):
        rows = [
            {"id": "1", "name": "GOOD", "address": "1 Main", "city": "Ames", "state": "IA", "rack_id": "8", "price": "3.959", "lat": "42.0", "lon": "-93.0"},
            {"id": "1", "name": "LATER", "address": "9 Main", "city": "Ames", "state": "IA", "rack_id": "8", "price": "1.00", "lat": "42.1", "lon": "-93.1"},
            {"id": "2", "name": "FREE", "address": "1 Main", "city": "Ames", "state": "IA", "price": "0", "lat": "42.0", "lon": "-93.0"},
            {"id": "3", "name": "BAD", "address": "1 Main", "city": "Ames", "state": "IA", "price": "abc", "lat": "42.0", "lon": "-93.0"},
            {"id": "4", "name": "NORTH", "address": "1 Main", "city": "Ames", "state": "IA", "price": "3.00", "lat": "95", "lon": "-93.0"},
            {"id": "5", "name": "NOWHERE", "address": "1 Main", "city": "Ames", "state": "IA", "price": "3.00", "lat": "", "lon": ""},
            {"id": "6", "name": "KEPT", "address": "2 Main", "city": "Ames", "state": "IA", "price": "-2", "lat": "42", "lon": "-93"},
            {"id": "6", "name": "SECOND", "address": "2 Main", "city": "Ames", "state": "IA", "price": "2.50", "lat": "42.2", "lon": "-93.2"},
        ]
        with TemporaryDirectory() as directory:
            path = Path(directory) / "stations.json"
            path.write_text(json.dumps({"stations": rows}), encoding="utf-8")
            clear_station_cache()
            loaded = load_planning_stations(path)

        self.assertEqual([station.id for station in loaded], ["1", "6"])
        self.assertEqual(loaded[0].name, "GOOD")
        self.assertEqual(loaded[0].price, Decimal("3.959"))
        self.assertEqual(loaded[1].name, "SECOND")
        clear_station_cache()

    def test_real_catalog_still_loads_every_valid_station(self):
        clear_station_cache()
        loaded = load_planning_stations()
        census = Path(settings.STATIONS_JSON).read_bytes()

        self.assertEqual(len(loaded), 544)
        self.assertEqual(len({station.id for station in loaded}), 544)
        self.assertEqual(
            hashlib.sha256(census).hexdigest(),
            "18ff164147096c8b78e22e53ef6e5f1b1ab795774b7c07ffbc26470c25d5b547",
        )


class ResponseContractTests(SimpleTestCase):
    def test_stops_map_and_money_use_route_order(self):
        lat1 = 42.0
        lon = -93.0
        lat2 = lat1 + math.degrees(10 / EARTH_MILES)
        span = lat2 - lat1
        early = _station("early", "6.50", lat1 + span / 3, lon)
        later = _station("later", "3.333", lat1 + (2 * span / 3), lon)
        payload = {
            "distance_miles": 900.0,
            "route": {
                "type": "Feature",
                "geometry": {"type": "LineString", "coordinates": [[lon, lat1], [lon, lat2]]},
                "properties": {},
            },
        }

        result = attach_fuel_plan(payload, (later, early))

        self.assertEqual([stop["name"] for stop in result["stops"]], ["STOP early", "STOP later"])
        self.assertEqual(
            [Decimal(stop["route_mile"]) for stop in result["stops"]],
            sorted(Decimal(stop["route_mile"]) for stop in result["stops"]),
        )
        self.assertEqual(result["stops"][0]["price_per_gallon"], "6.50")
        self.assertEqual(result["stops"][0]["cost"], "65.00")
        self.assertEqual(result["stops"][1]["price_per_gallon"], "3.333")
        self.assertEqual(result["stops"][1]["cost"], "99.99")
        self.assertEqual(result["fuel_purchase_cost"], "164.99")

        features = result["map"]["features"]
        self.assertEqual(result["map"]["type"], "FeatureCollection")
        self.assertEqual(features[0]["geometry"]["type"], "LineString")
        self.assertEqual([feature["geometry"]["type"] for feature in features[1:]], ["Point", "Point"])
        point = features[1]
        self.assertEqual(point["type"], "Feature")
        self.assertEqual(point["geometry"]["coordinates"][0], float(early.lon))
        self.assertEqual(point["geometry"]["coordinates"][1], float(early.lat))
        self.assertEqual(
            set(point["properties"]),
            {
                "name", "address", "city", "state", "lat", "lon",
                "price_per_gallon", "gallons_purchased", "cost", "route_mile",
            },
        )

    def test_boolean_coordinates_are_rejected_with_the_error_shape(self):
        response = APIClient().post("/api/v1/route/", {
            "start": {"lat": True, "lon": -93},
            "finish": {"lat": 42, "lon": -93.1},
        }, format="json")

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data["detail"], "The request is invalid.")
        self.assertIn("start", response.data["fields"])

    def test_schema_documents_the_route_endpoint(self):
        response = APIClient().get("/api/v1/schema/?format=json")

        self.assertEqual(response.status_code, 200)
        schema = response.json() if hasattr(response, "json") else response.data
        if not isinstance(schema, dict):
            schema = json.loads(response.content)
        self.assertIn("/api/v1/route/", schema["paths"])
        operation = schema["paths"]["/api/v1/route/"]["post"]
        self.assertIn("200", operation["responses"])
        self.assertIn("400", operation["responses"])
        self.assertIn("502", operation["responses"])

    def test_long_route_matching_stays_fast(self):
        clear_station_cache()
        stations = load_planning_stations()
        coordinates = []
        for step in range(800):
            fraction = step / 799
            coordinates.append([-120 + (40 * fraction), 25 + (23 * fraction)])
        payload = {
            "distance_miles": 2500.0,
            "route": {
                "type": "Feature",
                "geometry": {"type": "LineString", "coordinates": coordinates},
                "properties": {},
            },
        }
        started = time.perf_counter()
        try:
            attach_fuel_plan(payload, stations)
        except PlanFailure:
            pass
        elapsed = time.perf_counter() - started

        self.assertLess(elapsed, 2.0)
