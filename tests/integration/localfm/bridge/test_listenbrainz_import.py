"""
Integration tests for importing scrobble files into ListenBrainz.

The tests run a small HTTP server that mimics the ListenBrainz submit-listens
endpoint, so the actual command (including its HTTP client) is exercised
without making requests to the real API.
"""

import json
import threading
from contextlib import contextmanager
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from localfm.bridge.import_scrobbles import listenbrainz


def write_scrobble_file(path, scrobbles):
    path.write_text(json.dumps(scrobbles), encoding="utf-8")


class ListenBrainzMockHandler(BaseHTTPRequestHandler):
    def do_POST(self):
        content_length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(content_length)
        self.server.requests.append(
            {
                "path": self.path,
                "headers": dict(self.headers),
                "body": json.loads(body),
            }
        )

        if self.server.status_codes:
            status_code = self.server.status_codes.pop(0)
        else:
            status_code = 200

        response_body = (
            json.dumps({"status": "ok"}).encode("utf-8")
            if status_code == 200
            else json.dumps({"error": "rejected"}).encode("utf-8")
        )
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(response_body)))
        self.end_headers()
        self.wfile.write(response_body)

    def log_message(self, format, *args):
        # Keep test output free of mock server access logs.
        pass


class ListenBrainzMockServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), ListenBrainzMockHandler)
        self.requests = []
        self.status_codes = []

    @property
    def base_url(self):
        return f"http://127.0.0.1:{self.server_port}"


@contextmanager
def run_mock_listenbrainz():
    server = ListenBrainzMockServer()
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.fixture
def mock_listenbrainz():
    with run_mock_listenbrainz() as server:
        yield server


def test_import_scrobbles_sends_listens_to_listenbrainz(mock_listenbrainz, tmp_path):
    scrobble_file = tmp_path / "scrobbles.json"
    write_scrobble_file(
        scrobble_file,
        [
            [
                "The Smashing Pumpkins",
                "Siamese Dream",
                "Cherub Rock",
                "2026-11-23T15:21:12+00:00",
            ],
            [
                "Fleetwood Mac",
                "",
                "Hypnotized",
                "2026-11-24T16:00:00+00:00",
            ],
        ],
    )

    call_command(
        "import_scrobbles",
        str(scrobble_file),
        "listenbrainz",
        listenbrainz_api_token="test-token",
        listenbrainz_api_url=mock_listenbrainz.base_url,
        chunk_jitter=0,
        log_level="WARNING",
    )

    assert len(mock_listenbrainz.requests) == 1
    request = mock_listenbrainz.requests[0]
    assert request["path"] == "/1/submit-listens"
    assert request["headers"]["Authorization"] == "Token test-token"
    assert request["headers"]["Content-Type"] == "application/json"
    assert request["headers"]["User-Agent"] == listenbrainz.LISTENBRAINZ_USER_AGENT
    assert request["body"] == {
        "listen_type": "import",
        "payload": [
            {
                "listened_at": int(
                    datetime(2026, 11, 23, 15, 21, 12, tzinfo=UTC).timestamp()
                ),
                "track_metadata": {
                    "artist_name": "The Smashing Pumpkins",
                    "track_name": "Cherub Rock",
                    "release_name": "Siamese Dream",
                },
            },
            {
                "listened_at": int(
                    datetime(2026, 11, 24, 16, 0, 0, tzinfo=UTC).timestamp()
                ),
                "track_metadata": {
                    "artist_name": "Fleetwood Mac",
                    "track_name": "Hypnotized",
                },
            },
        ],
    }


def test_import_scrobbles_batches_requests_with_jitter(
    mock_listenbrainz, monkeypatch, tmp_path
):
    scrobble_file = tmp_path / "scrobbles.json"
    write_scrobble_file(
        scrobble_file,
        [
            [
                f"Artist {index}",
                "Album",
                f"Track {index}",
                f"2026-11-2{index}T12:00:00+00:00",
            ]
            for index in range(5)
        ],
    )
    sleep_calls = []
    monkeypatch.setattr(listenbrainz.time, "sleep", sleep_calls.append)

    call_command(
        "import_scrobbles",
        str(scrobble_file),
        "listenbrainz",
        listenbrainz_api_token="test-token",
        listenbrainz_api_url=mock_listenbrainz.base_url,
        listenbrainz_batch_size=2,
        chunk_jitter=10,
        log_level="WARNING",
    )

    assert [
        len(request["body"]["payload"]) for request in mock_listenbrainz.requests
    ] == [
        2,
        2,
        1,
    ]
    # A delay is applied between requests but not after the final request.
    assert len(sleep_calls) == 2
    assert all(2 <= wait_period <= 12 for wait_period in sleep_calls)


def test_import_scrobbles_saves_failed_listenbrainz_batches(
    mock_listenbrainz, monkeypatch, tmp_path
):
    scrobble_file = tmp_path / "scrobbles.json"
    failed_file = tmp_path / "failed_scrobbles.json"
    write_scrobble_file(
        scrobble_file,
        [
            ["Artist One", "Album", "Track One", "2026-11-21T12:00:00+00:00"],
            ["Artist Two", "Album", "Track Two", "2026-11-22T12:00:00+00:00"],
            ["Artist Three", "Album", "Track Three", "2026-11-23T12:00:00+00:00"],
        ],
    )
    mock_listenbrainz.status_codes = [200, 500]
    monkeypatch.setattr(listenbrainz.time, "sleep", lambda _seconds: None)

    call_command(
        "import_scrobbles",
        str(scrobble_file),
        "listenbrainz",
        listenbrainz_api_token="test-token",
        listenbrainz_api_url=mock_listenbrainz.base_url,
        listenbrainz_batch_size=2,
        chunk_jitter=10,
        failed_scrobbles_file=str(failed_file),
        log_level="CRITICAL",
    )

    assert len(mock_listenbrainz.requests) == 2
    failed_scrobbles = json.loads(failed_file.read_text(encoding="utf-8"))
    assert [scrobble[2] for scrobble in failed_scrobbles] == ["Track Three"]


def test_import_scrobbles_requires_listenbrainz_token(
    mock_listenbrainz, monkeypatch, tmp_path
):
    monkeypatch.delenv("LISTENBRAINZ_API_TOKEN", raising=False)
    scrobble_file = tmp_path / "scrobbles.json"
    write_scrobble_file(
        scrobble_file,
        [["Artist", "Album", "Track", "2026-11-23T15:21:12+00:00"]],
    )

    with pytest.raises(CommandError, match="LISTENBRAINZ_API_TOKEN"):
        call_command(
            "import_scrobbles",
            str(scrobble_file),
            "listenbrainz",
            listenbrainz_api_url=mock_listenbrainz.base_url,
            chunk_jitter=0,
            log_level="WARNING",
        )

    assert mock_listenbrainz.requests == []
