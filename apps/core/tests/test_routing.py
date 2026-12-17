from unittest.mock import patch

import requests
from django.test import SimpleTestCase, override_settings
from rest_framework.test import APIClient

from apps.core.services.routing import clear_geocode_cache

SETTINGS = {
    "NOMINATIM_BASE_URL": "https://nominatim.test",
    "OSRM_BASE_URL": "https://osrm.test",
    "NOMINATIM_USER_AGENT": "FuelRouteAPI/test",
    "NOMINATIM_TIMEOUT": 2,
    "OSRM_TIMEOUT": 2,
}


class FakeResponse:
    def __init__(self, status_code, payload):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


def _nominatim(lat, lon, country="us", label="Chicago, Illinois, United States"):
    return [{
        "lat": str(lat),
        "lon": str(lon),
        "display_name": label,
        "address": {"country_code": country},
    }]


def _osrm(meters=16093.44, seconds=600.4):
    return {
        "code": "Ok",
        "routes": [{
            "distance": meters,
            "duration": seconds,
            "geometry": {
                "type": "LineString",
                "coordinates": [[-87.6298, 41.8781], [-93.625, 41.5868]],
            },
        }],
    }


@override_settings(**SETTINGS)
class RouteApiTests(SimpleTestCase):
    def setUp(self):
        clear_geocode_cache()
        self.client = APIClient()
        self.calls = []
        self.sleep = patch("apps.core.services.routing.time.sleep").start()
        self.addCleanup(self.sleep.stop)

    def _install(self, nominatim_by_query, osrm_payload=_osrm(), osrm_error=None, nominatim_error=None):
        def fake_get(url, params=None, headers=None, timeout=None):
            self.calls.append({"url": url, "params": params, "headers": headers, "timeout": timeout})
            if "nominatim.test" in url:
                if nominatim_error:
                    raise nominatim_error
                return FakeResponse(200, nominatim_by_query[params["q"]])
            if osrm_error:
                raise osrm_error
            status = 200 if not isinstance(osrm_payload, int) else osrm_payload
            body = {} if isinstance(osrm_payload, int) else osrm_payload
            return FakeResponse(status, body)

        return fake_get

    def test_addresses_geocode_twice_and_request_one_route(self):
        places = {
            "Chicago, IL": _nominatim(41.8781, -87.6298),
            "Des Moines, IA": _nominatim(41.5868, -93.625, label="Des Moines, Iowa, United States"),
        }
        with self._patch(self._install(places)):
            response = self.client.post("/api/v1/route/", {
                "start": "Chicago, IL",
                "finish": "Des Moines, IA",
            }, format="json")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["distance_miles"], 10.0)
        self.assertEqual(response.data["duration_seconds"], 600)
        self.assertEqual(response.data["start"]["label"], "Chicago, Illinois, United States")
        self.assertEqual(response.data["route"]["type"], "Feature")
        self.assertEqual(response.data["route"]["geometry"]["type"], "LineString")
        self.assertEqual(len(response.data["route"]["geometry"]["coordinates"]), 2)
        nominatim_calls = [call for call in self.calls if "nominatim.test" in call["url"]]
        route_calls = [call for call in self.calls if "osrm.test" in call["url"]]
        self.assertEqual(len(nominatim_calls), 2)
        self.assertEqual(len(route_calls), 1)
        self.assertEqual(nominatim_calls[0]["headers"]["User-Agent"], "FuelRouteAPI/test")
        self.assertEqual(nominatim_calls[0]["params"]["countrycodes"], "us")
        self.assertIn("-87.629800,41.878100", route_calls[0]["url"])
        self.assertEqual(route_calls[0]["params"]["overview"], "full")
        self.assertEqual(route_calls[0]["params"]["geometries"], "geojson")
        self.assertEqual(self.sleep.call_count, 1)
        self.assertEqual(response.data["fuel_consumed_gallons"], "1.000")
        self.assertEqual(response.data["fuel_purchased_gallons"], "0.000")
        self.assertEqual(response.data["fuel_purchase_cost"], "0.00")
        self.assertEqual(response.data["stops"], [])
        self.assertEqual(response.data["map"]["type"], "FeatureCollection")
        self.assertEqual(len(response.data["map"]["features"]), 1)

    def test_coordinates_skip_geocoding(self):
        with self._patch(self._install({})):
            response = self.client.post("/api/v1/route/", {
                "start": {"lat": 41.8781, "lon": -87.6298},
                "finish": {"lat": 64.2008, "lon": -149.4937},
            }, format="json")

        self.assertEqual(response.status_code, 200)
        self.assertFalse(any("nominatim.test" in call["url"] for call in self.calls))
        self.assertEqual(len(self.calls), 1)

    def test_repeated_address_uses_the_cache(self):
        places = {
            "Chicago, IL": _nominatim(41.8781, -87.6298),
            "chicago,   il": _nominatim(41.8781, -87.6298),
            "Des Moines, IA": _nominatim(41.5868, -93.625),
        }
        with self._patch(self._install(places)):
            first = self.client.post("/api/v1/route/", {
                "start": "Chicago, IL",
                "finish": "Des Moines, IA",
            }, format="json")
            second = self.client.post("/api/v1/route/", {
                "start": "  chicago,   il ",
                "finish": "Des Moines, IA",
            }, format="json")

        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        nominatim_calls = [call for call in self.calls if "nominatim.test" in call["url"]]
        self.assertEqual(len(nominatim_calls), 2)
        self.assertEqual([call["params"]["q"] for call in nominatim_calls], ["Chicago, IL", "Des Moines, IA"])
        self.assertEqual(self.sleep.call_count, 1)

    def test_non_us_geocode_is_rejected_before_routing(self):
        places = {"Vancouver": _nominatim(49.28, -123.12, country="ca", label="Vancouver, Canada")}
        with self._patch(self._install(places)):
            response = self.client.post("/api/v1/route/", {
                "start": "Vancouver",
                "finish": {"lat": 41.5868, "lon": -93.625},
            }, format="json")

        self.assertEqual(response.status_code, 400)
        self.assertIn("outside the United States", response.data["detail"])
        self.assertFalse(any("osrm.test" in call["url"] for call in self.calls))

    def test_coordinate_outside_the_us_boxes_is_rejected(self):
        with self._patch(self._install({})):
            response = self.client.post("/api/v1/route/", {
                "start": {"lat": 48.8566, "lon": 2.3522},
                "finish": {"lat": 41.5868, "lon": -93.625},
            }, format="json")

        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.calls, [])

    def test_geocoder_timeout_is_an_upstream_error(self):
        with self._patch(self._install({}, nominatim_error=requests.Timeout("slow"))):
            response = self.client.post("/api/v1/route/", {
                "start": "Chicago, IL",
                "finish": "Des Moines, IA",
            }, format="json")

        self.assertEqual(response.status_code, 502)
        self.assertEqual(response.data["detail"], "The geocoder timed out.")

    def test_router_failure_is_an_upstream_error(self):
        places = {
            "Chicago, IL": _nominatim(41.8781, -87.6298),
            "Des Moines, IA": _nominatim(41.5868, -93.625),
        }
        with self._patch(self._install(places, osrm_payload=503)):
            failed = self.client.post("/api/v1/route/", {
                "start": "Chicago, IL",
                "finish": "Des Moines, IA",
            }, format="json")
        clear_geocode_cache()
        empty = {"code": "NoRoute", "routes": []}
        with self._patch(self._install(places, osrm_payload=empty)):
            missing = self.client.post("/api/v1/route/", {
                "start": "Chicago, IL",
                "finish": "Des Moines, IA",
            }, format="json")

        self.assertEqual(failed.status_code, 502)
        self.assertEqual(missing.status_code, 502)
        self.assertEqual(missing.data["detail"], "The router did not return a route.")

    def test_two_geocodes_wait_one_second_and_keep_the_user_agent(self):
        clock = {"now": 50.0}
        waits = []

        def monotonic():
            return clock["now"]

        def sleep(seconds):
            waits.append(seconds)
            clock["now"] += seconds

        places = {
            "Chicago, IL": _nominatim(41.8781, -87.6298),
            "Des Moines, IA": _nominatim(41.5868, -93.625),
        }
        with patch("apps.core.services.routing.time.monotonic", monotonic), \
                patch("apps.core.services.routing.time.sleep", sleep), \
                self._patch(self._install(places)):
            response = self.client.post("/api/v1/route/", {
                "start": "Chicago, IL",
                "finish": "Des Moines, IA",
            }, format="json")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(waits, [1.0])
        nominatim_calls = [call for call in self.calls if "nominatim.test" in call["url"]]
        self.assertEqual(
            [call["headers"]["User-Agent"] for call in nominatim_calls],
            ["FuelRouteAPI/test", "FuelRouteAPI/test"],
        )

    def test_invalid_body_is_rejected(self):
        response = self.client.post("/api/v1/route/", {"start": "   "}, format="json")

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data["detail"], "The request is invalid.")
        self.assertIn("start", response.data["fields"])
        self.assertIn("finish", response.data["fields"])

    def _patch(self, fake_get):
        from unittest.mock import patch
        return patch("apps.core.services.routing.requests.get", fake_get)
