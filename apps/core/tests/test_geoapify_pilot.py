import json
from decimal import Decimal
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

from apps.core.services.geoapify_pilot import (
    PILOT_SIZE,
    build_query,
    judge_candidate,
    select_pilot_stations,
)
from apps.core.services.stations import Station, clean_station_rows, read_price_rows


def _station(**overrides):
    data = dict(
        id="9",
        name="KWIK TRIP #796",
        address="I-94, EXIT 143 & US-12 & SR-21",
        city="Tomah",
        state="WI",
        rack_id="420",
        price=Decimal("3.20"),
    )
    data.update(overrides)
    return Station(**data)


def _hit(**overrides):
    data = {
        "name": "Kwik Trip",
        "city": "Tomah",
        "state_code": "WI",
        "country_code": "us",
        "result_type": "amenity",
        "category": "fuel",
        "lat": 44.0192,
        "lon": -90.5019,
        "formatted": "Kwik Trip, Tomah, WI, United States",
        "rank": {"confidence": 0.9, "confidence_city_level": 1, "match_type": "full_match"},
    }
    data.update(overrides)
    return data


class PilotSelectionTests(SimpleTestCase):
    def test_query_includes_name_address_city_and_state(self):
        station = _station()
        self.assertEqual(
            build_query(station),
            "KWIK TRIP #796, I-94, EXIT 143 & US-12 & SR-21, Tomah, WI, USA",
        )

    def test_real_unmatched_sample_is_100_and_skips_census_ids(self):
        stations, _stats = clean_station_rows(read_price_rows())
        census_ids = {
            item["id"]
            for item in json.loads(Path(settings.STATIONS_JSON).read_text(encoding="utf-8"))
        }
        selected = select_pilot_stations(stations, census_ids)

        self.assertEqual(len(selected), PILOT_SIZE)
        self.assertEqual(len({station.id for station, _category in selected}), PILOT_SIZE)
        self.assertTrue(all(station.id not in census_ids for station, _category in selected))
        categories = {category for _station, category in selected}
        self.assertIn("chain_exit", categories)
        self.assertIn("independent_exit", categories)
        self.assertIn("independent_highway", categories)


class PilotJudgementTests(SimpleTestCase):
    def test_accepts_a_named_fuel_stop_in_the_same_city_and_state(self):
        decision = judge_candidate(_station(), _hit())

        self.assertEqual(decision["decision"], "accepted")
        self.assertEqual(decision["geocode_source"], "geoapify")
        self.assertEqual(decision["reason"], "confident_match")

    def test_rejects_a_city_centroid(self):
        decision = judge_candidate(_station(), _hit(result_type="city", name="Tomah"))

        self.assertEqual(decision["decision"], "rejected")
        self.assertEqual(decision["reason"], "coarse_or_unusable_result")
        self.assertIsNone(decision["geocode_source"])

    def test_rejects_a_different_state_and_an_unrelated_name(self):
        self.assertEqual(
            judge_candidate(_station(), _hit(state_code="IL"))["reason"],
            "state_mismatch",
        )
        unrelated = _hit(name="Shell", address_line1="Shell")
        self.assertEqual(
            judge_candidate(_station(name="WOODSHED OF BIG CABIN"), unrelated)["reason"],
            "name_not_associated",
        )

    def test_rejects_two_plausible_stops_instead_of_picking_one(self):
        nearby = _hit()
        other = _hit(name="Kwik Trip", lat=44.08, lon=-90.40, rank={"confidence": 0.8, "match_type": "full_match"})
        decision = judge_candidate(_station(), [nearby, other])

        self.assertEqual(decision["decision"], "rejected")
        self.assertEqual(decision["reason"], "ambiguous_multiple_places")
