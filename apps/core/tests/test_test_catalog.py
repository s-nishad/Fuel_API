import hashlib
import json
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

from apps.core.services.test_catalog import build_test_catalog


class TestCatalogTests(SimpleTestCase):
    def test_catalog_adds_reviewed_iowa_matches_and_leaves_census_untouched(self):
        census_path = Path(settings.STATIONS_JSON)
        before = census_path.read_bytes()
        document = build_test_catalog()

        self.assertEqual(
            hashlib.sha256(before).hexdigest(),
            "18ff164147096c8b78e22e53ef6e5f1b1ab795774b7c07ffbc26470c25d5b547",
        )
        self.assertEqual(census_path.read_bytes(), before)
        self.assertEqual(document["counts"], {"census": 526, "osm": 18, "total": 544})
        self.assertEqual(document["attribution"]["license"], "Open Database License (ODbL) 1.0")

        stations = document["stations"]
        census = json.loads(before)
        self.assertEqual(stations[:526], census)
        osm_rows = stations[526:]
        self.assertTrue(all(row["geocode_source"] == "openstreetmap" for row in osm_rows))
        self.assertTrue(all(row["state"] == "IA" and row["osm_id"] for row in osm_rows))
        ids = {row["id"] for row in stations}
        self.assertNotIn("66809", ids)
        self.assertNotIn("62316", ids)
        self.assertEqual(
            {(item["id"], item["city"]) for item in document["excluded_matches"]},
            {("66809", "Wapello"), ("62316", "Delaware")},
        )

        written = json.loads(Path(settings.TEST_STATIONS_JSON).read_text(encoding="utf-8"))
        self.assertEqual(written, document)
