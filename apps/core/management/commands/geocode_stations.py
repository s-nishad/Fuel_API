from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from apps.core.services.stations import (
    clean_station_rows,
    geocode_stations,
    read_price_rows,
    write_stations,
)


class Command(BaseCommand):
    help = "Clean the fuel-price CSV and geocode US stations into data/stations.json."

    def add_arguments(self, parser):
        parser.add_argument("--input", type=Path, default=None)
        parser.add_argument("--output", type=Path, default=None)

    def handle(self, *args, **options):
        source = options["input"] or settings.FUEL_PRICES_CSV
        destination = options["output"] or settings.STATIONS_JSON

        stations, clean = clean_station_rows(read_price_rows(source))
        try:
            geocoded, geo = geocode_stations(stations)
        except Exception as exc:
            raise CommandError(f"Census geocoder failed: {exc}") from exc

        write_stations(geocoded, destination)

        self.stdout.write(f"Rows read: {clean.rows_read}")
        self.stdout.write(f"Removed Canadian: {clean.removed_canadian}")
        self.stdout.write(f"Removed other non-US: {clean.removed_non_us}")
        self.stdout.write(f"Removed invalid price: {clean.removed_invalid_price}")
        self.stdout.write(f"Removed invalid address: {clean.removed_invalid_address}")
        self.stdout.write(f"Unique stations after dedupe: {clean.unique_after_dedupe}")
        self.stdout.write(f"Duplicates removed: {clean.duplicates_removed}")
        self.stdout.write(f"Geocoded: {geo.geocoded}")
        self.stdout.write(f"Skipped by geocoder: {geo.skipped}")
        for reason, count in sorted(geo.skip_reasons.items()):
            self.stdout.write(f"  {reason}: {count}")
        self.stdout.write(self.style.SUCCESS(f"Wrote {destination}"))
