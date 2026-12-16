import json
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.core.management import call_command
from django.test import SimpleTestCase

from apps.core.services.stations import (
    clear_station_cache,
    clean_station_rows,
    get_stations,
    parse_census_response,
    read_price_rows,
)


def _row(**overrides):
    data = {
        "OPIS Truckstop ID": "10",
        "Truckstop Name": "CHEAP STOP",
        "Address": "100 Main St",
        "City": "Austin",
        "State": "TX",
        "Rack ID": "55",
        "Retail Price": "3.10",
    }
    data.update(overrides)
    return data


class CleanStationTests(SimpleTestCase):
    def test_dedupe_keeps_lowest_price_and_that_rows_metadata(self):
        rows = [
            _row(),
            _row(
                **{
                    "Truckstop Name": "DEAR STOP",
                    "Address": "9 Other Rd",
                    "City": "Dallas",
                    "Rack ID": "99",
                    "Retail Price": "4.50",
                }
            ),
        ]

        stations, stats = clean_station_rows(rows)

        self.assertEqual(len(stations), 1)
        station = stations[0]
        self.assertEqual(station.id, "10")
        self.assertEqual(station.name, "CHEAP STOP")
        self.assertEqual(station.address, "100 Main St")
        self.assertEqual(station.city, "Austin")
        self.assertEqual(station.state, "TX")
        self.assertEqual(station.rack_id, "55")
        self.assertEqual(station.price, Decimal("3.10"))
        self.assertEqual(stats.unique_after_dedupe, 1)
        self.assertEqual(stats.duplicates_removed, 1)

    def test_invalid_prices_and_non_us_rows_are_excluded(self):
        rows = [
            _row(**{"OPIS Truckstop ID": "1", "Retail Price": "3.25"}),
            _row(**{"OPIS Truckstop ID": "2", "Retail Price": "0"}),
            _row(**{"OPIS Truckstop ID": "3", "Retail Price": "-1.5"}),
            _row(**{"OPIS Truckstop ID": "4", "Retail Price": ""}),
            _row(**{"OPIS Truckstop ID": "5", "Retail Price": "abc"}),
            _row(**{"OPIS Truckstop ID": "6", "Address": "  "}),
            _row(**{"OPIS Truckstop ID": "7", "City": ""}),
            _row(**{"OPIS Truckstop ID": "8", "State": "ON", "City": "Toronto"}),
            _row(**{"OPIS Truckstop ID": "9", "State": "XX"}),
        ]

        stations, stats = clean_station_rows(rows)

        self.assertEqual([station.id for station in stations], ["1"])
        self.assertEqual(stats.removed_invalid_price, 4)
        self.assertEqual(stats.removed_invalid_address, 2)
        self.assertEqual(stats.removed_canadian, 1)
        self.assertEqual(stats.removed_non_us, 1)

    def test_real_price_file_has_unique_us_stations(self):
        stations, stats = clean_station_rows(read_price_rows())

        accounted = (
            stats.removed_canadian
            + stats.removed_non_us
            + stats.removed_invalid_price
            + stats.removed_invalid_address
            + stats.unique_after_dedupe
            + stats.duplicates_removed
        )
        self.assertEqual(accounted, stats.rows_read)
        self.assertGreater(stats.rows_read, 8000)
        self.assertGreater(stats.removed_canadian, 0)
        self.assertEqual(len(stations), len({station.id for station in stations}))
        self.assertTrue(all(station.price > 0 for station in stations))
        self.assertTrue(all(station.state != "ON" for station in stations))


class CensusResponseTests(SimpleTestCase):
    def test_parse_keeps_matches_and_records_skip_reasons(self):
        body = (
            '"7","100 Main, Austin, TX, ","Match","Exact","100 MAIN ST","-97.74,30.27","1","L"\n'
            '"8","1 Road, Toronto, ON, ","No_Match"\n'
        )

        located, skipped = parse_census_response(body)

        self.assertEqual(located["7"], ("30.27", "-97.74"))
        self.assertEqual(skipped["8"], "No_Match")


class StationCatalogTests(SimpleTestCase):
    def test_loader_returns_the_same_cached_records(self):
        clear_station_cache()
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "stations.json"
            path.write_text(
                json.dumps([
                    {
                        "id": "10",
                        "name": "CHEAP STOP",
                        "address": "100 Main St",
                        "city": "Austin",
                        "state": "TX",
                        "rack_id": "55",
                        "price": "3.10",
                        "lat": "30.27",
                        "lon": "-97.74",
                    }
                ]),
                encoding="utf-8",
            )

            first = get_stations(path)
            second = get_stations(path)

        self.assertIs(first, second)
        self.assertEqual(first[0].price, Decimal("3.10"))
        self.assertEqual(first[0].lat, Decimal("30.27"))
        clear_station_cache()

    @patch("apps.core.services.stations.fetch_census_batch")
    def test_geocode_command_writes_only_matched_stations(self, fetch_census_batch):
        fetch_census_batch.return_value = (
            '"10","100 Main St, Austin, TX, ","Match","Exact","100 MAIN","-97.74000,30.27000","1","L"\n'
            '"11","9 Side Rd, Dallas, TX, ","No_Match"\n'
        )
        with TemporaryDirectory() as tmp:
            source = Path(tmp) / "prices.csv"
            destination = Path(tmp) / "stations.json"
            source.write_text(
                "OPIS Truckstop ID,Truckstop Name,Address,City,State,Rack ID,Retail Price\n"
                "10,CHEAP STOP,100 Main St,Austin,TX,55,3.10\n"
                "11,OTHER STOP,9 Side Rd,Dallas,TX,56,4.00\n"
                "12,CANADA STOP,1 Road,Toronto,ON,57,3.50\n",
                encoding="utf-8",
            )

            call_command("geocode_stations", input=source, output=destination)

            saved = json.loads(destination.read_text(encoding="utf-8"))

        self.assertEqual(len(saved), 1)
        self.assertEqual(saved[0]["id"], "10")
        self.assertEqual(saved[0]["price"], "3.10")
        self.assertEqual(saved[0]["lat"], "30.27000")
        self.assertEqual(saved[0]["lon"], "-97.74000")
        fetch_census_batch.assert_called_once()
