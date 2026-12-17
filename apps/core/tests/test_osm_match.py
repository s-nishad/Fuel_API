from apps.core.services.osm_extract import _assemble_rings, _fill_cities_from_boundaries
from apps.core.services.osm_match import FuelPlace, city_key, detect_brand, match_station, point_in_ring
from apps.core.services.stations import Station
from decimal import Decimal

from django.test import SimpleTestCase


def _station(**overrides):
    data = dict(
        id="9",
        name="KWIK TRIP #796",
        address="I-94, EXIT 143",
        city="Tomah",
        state="IA",
        rack_id="1",
        price=Decimal("3.10"),
    )
    data.update(overrides)
    return Station(**data)


def _place(**overrides):
    data = dict(
        osm_id="node/1",
        name="Kwik Trip",
        brand="Kwik Trip",
        operator="",
        city="Tomah",
        city_source="tag",
        state="IA",
        street="I 94",
        lat=44.01,
        lon=-90.50,
        ref="796",
    )
    data.update(overrides)
    return FuelPlace(**data)


class OsmMatchTests(SimpleTestCase):
    def test_brand_and_store_number_match_one_fuel_station(self):
        decision = match_station(_station(), [_place()])

        self.assertEqual(decision["decision"], "accepted")
        self.assertEqual(decision["method"], "brand_city_store_number")
        self.assertEqual(decision["osm_id"], "node/1")
        self.assertEqual(decision["source"], "openstreetmap")

    def test_different_store_numbers_do_not_match(self):
        decision = match_station(_station(), [_place(ref="100", name="Kwik Trip")])

        self.assertEqual(decision["decision"], "rejected")
        self.assertEqual(decision["reason"], "no_confident_match")

    def test_two_brand_sites_in_one_city_are_ambiguous(self):
        places = [
            _place(osm_id="node/1", ref=""),
            _place(osm_id="node/2", ref="", lat=44.02),
        ]
        decision = match_station(_station(name="KWIK TRIP"), places)

        self.assertEqual(decision["reason"], "ambiguous")
        self.assertEqual(decision["candidate_osm_ids"], ["node/1", "node/2"])

    def test_independent_requires_the_full_normalized_name(self):
        station = _station(name="WOODSHED OF BIG CABIN", city="Big Cabin", state="OK")
        wrong = _place(
            name="Big Cabin Mart",
            brand="",
            city="Big Cabin",
            state="OK",
            ref="",
        )
        right = _place(
            osm_id="node/9",
            name="Woodshed of Big Cabin",
            brand="",
            city="Big Cabin",
            state="OK",
            ref="",
        )

        self.assertEqual(match_station(station, [wrong])["reason"], "no_confident_match")
        accepted = match_station(station, [right])
        self.assertEqual(accepted["method"], "independent_exact_name")

    def test_point_in_ring_accepts_only_the_interior(self):
        ring = [(0, 0), (0, 1), (1, 1), (1, 0), (0, 0)]

        self.assertTrue(point_in_ring(0.5, 0.5, ring))
        self.assertFalse(point_in_ring(1.5, 0.5, ring))

    def test_apostrophe_brands_and_generic_words(self):
        self.assertEqual(detect_brand("Love's #500"), "LOVES")
        self.assertEqual(detect_brand("Casey's"), "CASEYS")
        self.assertEqual(detect_brand("Kum & Go"), "KUM_AND_GO")
        self.assertIsNone(detect_brand("Snappy Food Mart"))
        self.assertEqual(city_key("St. Ansgar, IA"), "SAINTANSGAR")

    def test_one_city_polygon_fills_a_missing_city(self):
        place = _place(city="", city_source="")
        place.lat = 0.5
        place.lon = 0.5
        ring = [(0, 0), (0, 1), (1, 1), (1, 0), (0, 0)]
        boundaries = [{
            "name": "Tomah",
            "level": "8",
            "outers": [ring],
            "inners": [],
            "bbox": (0, 1, 0, 1),
        }]

        self.assertEqual(_fill_cities_from_boundaries([place], boundaries), 1)
        self.assertEqual(place.city, "Tomah")
        self.assertEqual(place.city_source, "boundary")
        self.assertEqual(place.boundary_level, "8")

    def test_kwik_star_is_its_own_brand(self):
        station = _station(name="KWIK STAR #1160", city="Le Mars")
        decision = match_station(station, [_place(name="Kwik Star", brand="Kwik Star", ref="", city="Le Mars")])

        self.assertEqual(decision["decision"], "accepted")
        self.assertEqual(decision["method"], "brand_city")
        self.assertEqual(detect_brand("Kwik Trip"), "KWIK_TRIP")
        self.assertNotEqual(detect_brand("Kwik Star"), detect_brand("Kwik Trip"))

    def test_two_city_names_stay_unresolved(self):
        place = _place(city="", city_source="")
        place.lat = 0.5
        place.lon = 0.5
        ring = [(0, 0), (0, 1), (1, 1), (1, 0), (0, 0)]
        boundaries = [
            {"name": "Tomah", "level": "8", "outers": [ring], "inners": [], "bbox": (0, 1, 0, 1)},
            {"name": "Warrens", "level": "8", "outers": [ring], "inners": [], "bbox": (0, 1, 0, 1)},
        ]

        self.assertEqual(_fill_cities_from_boundaries([place], boundaries), 0)
        self.assertEqual(place.city, "")

    def test_split_ways_assemble_into_one_ring(self):
        lines = {
            1: [(0, 0), (0, 1), (1, 1)],
            2: [(1, 1), (1, 0), (0, 0)],
        }

        rings = _assemble_rings([1, 2], lines)

        self.assertEqual(len(rings), 1)
        self.assertEqual(rings[0][0], rings[0][-1])
