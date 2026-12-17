import json
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from apps.core.services.test_catalog import build_test_catalog


class Command(BaseCommand):
    help = "Write the test catalog. Does not change data/stations.json."

    def handle(self, *args, **options):
        census_path = Path(settings.STATIONS_JSON)
        destination = Path(settings.TEST_STATIONS_JSON)
        if destination.resolve() == census_path.resolve():
            raise CommandError("Refusing to overwrite the Census catalog.")

        original = census_path.read_bytes()
        document = build_test_catalog(census_path)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(json.dumps(document, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

        if census_path.read_bytes() != original:
            raise CommandError("data/stations.json changed. That file must stay untouched.")

        counts = document["counts"]
        self.stdout.write(
            f"Census {counts['census']}, OpenStreetMap {counts['osm']}, total {counts['total']}"
        )
        self.stdout.write(self.style.SUCCESS(f"Wrote {destination}"))
        self.stdout.write(f"Census catalog unchanged: {document['census_catalog_sha256']}")
