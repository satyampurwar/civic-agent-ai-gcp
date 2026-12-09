import csv
import json
from datetime import date
from pathlib import Path

import httpx
import pytest

from scripts.download_data import (
    REQUEST_FIELDS,
    DownloadError,
    download_requests,
    download_services,
    fetch_paged,
    get_with_retries,
    to_bq_datetime,
)

URL = "https://example.test/resource/x.json"


def client_for(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("2025-01-01T00:00:12.000", "2025-01-01 00:00:12"),
        ("2025-01-01T00:00:12.120", "2025-01-01 00:00:12.12"),
        ("2025-01-01T23:59:59", "2025-01-01 23:59:59"),
        (None, ""),
        ("", ""),
    ],
)
def test_to_bq_datetime(raw, expected):
    assert to_bq_datetime(raw) == expected


@pytest.mark.parametrize(
    "raw", ["2025-01-01", "01/01/2025 00:00", "2025-01-01T00:00:00Z"]
)
def test_to_bq_datetime_rejects_unexpected_formats(raw):
    with pytest.raises(DownloadError):
        to_bq_datetime(raw)


def test_retries_transient_status_then_succeeds():
    responses = iter([httpx.Response(503), httpx.Response(200, json=[1])])
    sleeps: list[float] = []
    with client_for(lambda request: next(responses)) as client:
        response = get_with_retries(client, URL, {}, sleep=sleeps.append)
    assert response.json() == [1]
    assert len(sleeps) == 1


def test_honors_retry_after_header():
    responses = iter(
        [
            httpx.Response(429, headers={"Retry-After": "7"}),
            httpx.Response(200, json=[]),
        ]
    )
    sleeps: list[float] = []
    with client_for(lambda request: next(responses)) as client:
        get_with_retries(client, URL, {}, sleep=sleeps.append)
    assert sleeps == [7.0]


def test_gives_up_after_max_attempts():
    sleeps: list[float] = []
    with client_for(lambda request: httpx.Response(503)) as client:
        with pytest.raises(DownloadError, match="after 3 attempts"):
            get_with_retries(client, URL, {}, max_attempts=3, sleep=sleeps.append)
    assert len(sleeps) == 2


def test_does_not_retry_client_errors():
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(400)

    with client_for(handler) as client:
        with pytest.raises(httpx.HTTPStatusError):
            get_with_retries(client, URL, {}, sleep=lambda s: None)
    assert len(calls) == 1


def paged_handler(total: int):
    def handler(request):
        offset = int(request.url.params["$offset"])
        limit = int(request.url.params["$limit"])
        return httpx.Response(
            200, json=[{"i": i} for i in range(offset, min(offset + limit, total))]
        )

    return handler


def test_fetch_paged_exhausts_source():
    with client_for(paged_handler(5)) as client:
        rows, exhausted = fetch_paged(client, URL, {}, max_rows=100, page_size=3)
    assert [r["i"] for r in rows] == [0, 1, 2, 3, 4]
    assert exhausted is True


def test_fetch_paged_stops_at_cap_and_reports_truncation():
    with client_for(paged_handler(10)) as client:
        rows, exhausted = fetch_paged(client, URL, {}, max_rows=4, page_size=3)
    assert len(rows) == 4
    assert exhausted is False


def request_row(key: str, closed: str | None = "2025-01-02T08:00:00.000") -> dict:
    row = {
        "unique_key": key,
        "created_date": "2025-01-01T10:00:00.000",
        "agency": "NYPD",
        "complaint_type": "Noise - Residential",
        "borough": "BRONX",
        "status": "Closed",
    }
    if closed:
        row["closed_date"] = closed
    return row


def requests_handler(rows: list[dict]):
    def handler(request):
        params = request.url.params
        if params.get("$select", "").startswith("count"):
            return httpx.Response(200, json=[{"n": str(len(rows))}])
        if "$offset" not in params:
            return httpx.Response(
                200,
                json=[],
                headers={"X-SODA2-Fields": json.dumps([*REQUEST_FIELDS, "extra"])},
            )
        offset, limit = int(params["$offset"]), int(params["$limit"])
        return httpx.Response(200, json=rows[offset : offset + limit])

    return handler


def test_download_requests_writes_csv_and_metadata(tmp_path: Path):
    rows = [request_row("1"), request_row("2", closed=None)]
    with client_for(requests_handler(rows)) as client:
        meta = download_requests(
            client, date(2025, 1, 1), date(2025, 1, 8), 100, 50, tmp_path
        )
    with (tmp_path / "requests.csv").open() as handle:
        written = list(csv.DictReader(handle))
    assert [r["unique_key"] for r in written] == ["1", "2"]
    assert written[0]["created_date"] == "2025-01-01 10:00:00"
    assert written[1]["closed_date"] == ""
    assert meta["row_count"] == 2
    assert meta["count_matches_source"] is True
    assert meta["truncated"] is False
    assert meta["null_counts"]["closed_date"] == 1
    assert len(meta["file"]["sha256"]) == 64


def test_download_requests_rejects_duplicate_keys(tmp_path: Path):
    rows = [request_row("1"), request_row("1")]
    with client_for(requests_handler(rows)) as client:
        with pytest.raises(DownloadError, match="duplicate"):
            download_requests(
                client, date(2025, 1, 1), date(2025, 1, 8), 100, 50, tmp_path
            )


def services_handler(rows: list[dict], seen_where: list[str]):
    def handler(request):
        params = request.url.params
        if request.url.path.startswith("/api/views/"):
            return httpx.Response(200, json={"name": "Services", "rowsUpdatedAt": 0})
        select = params.get("$select", "")
        if select.startswith("max("):
            return httpx.Response(200, json=[{"m": "2019-06-27T15:30:28.000"}])
        if select.startswith("count"):
            return httpx.Response(200, json=[{"n": str(len(rows))}])
        if "$offset" not in params:
            fields = ["service_id", "service_name", "url", "batch_date"]
            return httpx.Response(
                200, json=[], headers={"X-SODA2-Fields": json.dumps(fields)}
            )
        seen_where.append(params["$where"])
        offset, limit = int(params["$offset"]), int(params["$limit"])
        return httpx.Response(200, json=rows[offset : offset + limit])

    return handler


def test_download_services_uses_latest_batch_day(tmp_path: Path):
    rows = [{"service_id": "a"}, {"service_id": "b"}]
    seen_where: list[str] = []
    with client_for(services_handler(rows, seen_where)) as client:
        meta = download_services(client, 100, 50, tmp_path)
    assert seen_where == ["batch_date >= '2019-06-27T00:00:00'"]
    assert meta["row_count"] == meta["distinct_service_ids"] == 2
    assert meta["count_matches_source"] is True
    assert json.loads((tmp_path / "services.json").read_text()) == rows


def test_download_services_rejects_repeated_service_ids(tmp_path: Path):
    rows = [{"service_id": "a"}, {"service_id": "a"}]
    with client_for(services_handler(rows, [])) as client:
        with pytest.raises(DownloadError, match="repeated service_id"):
            download_services(client, 100, 50, tmp_path)


def test_download_requests_fails_on_missing_source_field(tmp_path: Path):
    def handler(request):
        return httpx.Response(
            200, json=[], headers={"X-SODA2-Fields": '["unique_key"]'}
        )

    with client_for(handler) as client:
        with pytest.raises(DownloadError, match="missing required fields"):
            download_requests(
                client, date(2025, 1, 1), date(2025, 1, 8), 100, 50, tmp_path
            )
