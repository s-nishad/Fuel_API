import hashlib
import json
import time

import requests
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from apps.core.services.geoapify_pilot import (
    build_query,
    judge_candidate,
    select_pilot_stations,
)
from apps.core.services.stations import clean_station_rows, read_price_rows


class Command(BaseCommand):
    help = "Geocode a 100-station Geoapify pilot. Does not change data/stations.json."

    def handle(self, *args, **options):
        catalog_path = settings.STATIONS_JSON
        original = catalog_path.read_bytes()
        original_hash = hashlib.sha256(original).hexdigest()
        census_ids = {item["id"] for item in json.loads(original)}

        api_key = (settings.GEOAPIFY_API_KEY or "").strip()
        if not api_key:
            raise CommandError(
                "GEOAPIFY_API_KEY is missing. Add it to the gitignored .env file and run this command again."
            )

        stations, _stats = clean_station_rows(read_price_rows())
        selected = select_pilot_stations(stations, census_ids)
        if len(selected) != 100:
            raise CommandError(f"Expected 100 pilot stations, selected {len(selected)}.")

        queries = [build_query(station) for station, _category in selected]
        job_id_path = settings.GEOCODE_PILOT_JSON.with_name("geocode_pilot_job_id.txt")
        try:
            payloads, polls = _run_batch(queries, api_key, job_id_path, self.stdout)
        except Exception as exc:
            raise CommandError(f"Geoapify batch failed: {_redact(str(exc))}") from exc

        if len(payloads) != len(selected):
            raise CommandError(
                f"Geoapify returned {len(payloads)} rows for {len(selected)} queries."
            )

        results = []
        for (station, category), payload in zip(selected, payloads):
            decision = judge_candidate(station, payload)
            decision["sample_category"] = category
            results.append(decision)

        accepted = [item for item in results if item["decision"] == "accepted"]
        rejected = [item for item in results if item["decision"] == "rejected"]
        by_category = {}
        for item in results:
            bucket = by_category.setdefault(item["sample_category"], {"accepted": 0, "rejected": 0})
            bucket[item["decision"]] += 1

        report = {
            "census_catalog_sha256": original_hash,
            "queried": len(results),
            "accepted": len(accepted),
            "rejected": len(rejected),
            "acceptance_percentage": round(100 * len(accepted) / len(results), 2),
            "by_category": by_category,
            "credits_estimate": round(0.5 * (len(results) + 1 + polls), 2),
            "status_requests": polls,
            "credit_note": (
                "Batch inputs are half a credit. This estimate is 0.5 times "
                "(addresses + job submit + status requests). Geoapify does not "
                "return a credit counter on the job response."
            ),
            "results": results,
        }
        destination = settings.GEOCODE_PILOT_JSON
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(json.dumps(report, indent=2), encoding="utf-8")

        if catalog_path.read_bytes() != original:
            raise CommandError("data/stations.json changed during the pilot. That file must stay untouched.")

        self.stdout.write(f"Accepted: {len(accepted)}")
        self.stdout.write(f"Rejected: {len(rejected)}")
        self.stdout.write(f"Acceptance: {report['acceptance_percentage']}%")
        for category, counts in sorted(by_category.items()):
            self.stdout.write(f"  {category}: accepted {counts['accepted']}, rejected {counts['rejected']}")
        self.stdout.write(f"Estimated credits: {report['credits_estimate']}")
        self.stdout.write(self.style.SUCCESS(f"Wrote {destination}"))
        self.stdout.write(f"Census catalog unchanged: {original_hash}")


def _run_batch(queries: list[str], api_key: str, job_id_path, stdout) -> tuple[list, int]:
    if job_id_path.exists():
        job_id = job_id_path.read_text(encoding="utf-8").strip()
        job_url = f"{settings.GEOAPIFY_BATCH_URL}?id={job_id}&apiKey={api_key}"
        stdout.write(f"Resuming Geoapify job {job_id}")
    else:
        response = requests.post(
            settings.GEOAPIFY_BATCH_URL,
            params={"apiKey": api_key, "filter": "countrycode:us", "lang": "en"},
            json=queries,
            timeout=60,
            headers={"User-Agent": "FuelRouteAPI/1.0"},
        )
        response.raise_for_status()
        job = response.json()
        job_id_path.write_text(job["id"], encoding="utf-8")
        job_url = job["url"]
        stdout.write(f"Submitted Geoapify job {job['id']}")

    polls = 0
    time.sleep(20)
    while polls < 40:
        polls += 1
        result = requests.get(job_url, timeout=60, headers={"User-Agent": "FuelRouteAPI/1.0"})
        if result.status_code == 202:
            stdout.write(f"Geoapify still pending, check {polls}")
            time.sleep(20)
            continue
        result.raise_for_status()
        body = result.json()
        status = body.get("status") if isinstance(body, dict) else None
        if status in {"pending", "processing"}:
            stdout.write(f"Geoapify still {status}, check {polls}")
            time.sleep(20)
            continue
        if status in {"failed", "error"}:
            raise CommandError(f"Geoapify job {status}.")
        if not isinstance(body, list):
            raise CommandError("Geoapify finished without a result list.")
        job_id_path.unlink(missing_ok=True)
        return body, polls
    raise CommandError("Geoapify pilot job did not finish. The job id was kept so the next run can resume it.")


def _redact(text: str) -> str:
    import re
    return re.sub(r"apiKey=[^&\s]+", "apiKey=REDACTED", text)
