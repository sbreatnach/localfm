"""
Integration tests for loading scrobbles from and submitting them to ListenBrainz.
"""

import json
from datetime import UTC, datetime
from urllib.parse import parse_qs, urlparse

import pytest
import responses
from django.core.management import call_command
from django.core.management.base import CommandError

from localfm.bridge.import_scrobbles import listenbrainz


def write_scrobble_file(path, scrobbles):
    path.write_text(json.dumps(scrobbles), encoding="utf-8")


@pytest.fixture
def mocked_listenbrainz():
    with responses.RequestsMock() as rsps:
        yield rsps


def _submit_listens_url():
    return f"{listenbrainz.LISTENBRAINZ_API_URL}/1/submit-listens"


def _listens_url(username):
    return f"{listenbrainz.LISTENBRAINZ_API_URL}/1/user/{username}/listens"


def _register_submit_listens(rsps, status_code=200):
    response_body = (
        {"status": "ok"} if status_code == 200 else {"error": "rejected"}
    )
    rsps.add(
        responses.POST,
        _submit_listens_url(),
        json=response_body,
        status=status_code,
    )


def _request_body(call):
    return json.loads(call.request.body)


def _request_query(call):
    return parse_qs(urlparse(call.request.url).query)


def test_import_scrobbles_sends_listens_to_listenbrainz(
    mocked_listenbrainz, tmp_path
):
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
    _register_submit_listens(mocked_listenbrainz)

    call_command(
        "import_scrobbles",
        str(scrobble_file),
        "listenbrainz",
        listenbrainz_api_token="test-token",
        chunk_jitter=0,
        log_level="WARNING",
    )

    assert len(mocked_listenbrainz.calls) == 1
    request = mocked_listenbrainz.calls[0].request
    assert urlparse(request.url).path == "/1/submit-listens"
    assert request.headers["Authorization"] == "Token test-token"
    assert request.headers["Content-Type"] == "application/json"
    assert request.headers["User-Agent"] == listenbrainz.LISTENBRAINZ_USER_AGENT
    assert _request_body(mocked_listenbrainz.calls[0]) == {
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
    mocked_listenbrainz, monkeypatch, tmp_path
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
    _register_submit_listens(mocked_listenbrainz)
    sleep_calls = []
    monkeypatch.setattr(listenbrainz.time, "sleep", sleep_calls.append)

    call_command(
        "import_scrobbles",
        str(scrobble_file),
        "listenbrainz",
        listenbrainz_api_token="test-token",
        listenbrainz_batch_size=2,
        chunk_jitter=10,
        log_level="WARNING",
    )

    assert [
        len(_request_body(call)["payload"])
        for call in mocked_listenbrainz.calls
    ] == [
        2,
        2,
        1,
    ]
    # A delay is applied between requests but not after the final request.
    assert len(sleep_calls) == 2
    assert all(2 <= wait_period <= 12 for wait_period in sleep_calls)


def test_import_scrobbles_saves_failed_listenbrainz_batches(
    mocked_listenbrainz, monkeypatch, tmp_path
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
    _register_submit_listens(mocked_listenbrainz, status_code=200)
    _register_submit_listens(mocked_listenbrainz, status_code=500)
    monkeypatch.setattr(listenbrainz.time, "sleep", lambda _seconds: None)

    call_command(
        "import_scrobbles",
        str(scrobble_file),
        "listenbrainz",
        listenbrainz_api_token="test-token",
        listenbrainz_batch_size=2,
        chunk_jitter=10,
        failed_scrobbles_file=str(failed_file),
        log_level="CRITICAL",
    )

    assert len(mocked_listenbrainz.calls) == 2
    failed_scrobbles = json.loads(failed_file.read_text(encoding="utf-8"))
    assert [scrobble[2] for scrobble in failed_scrobbles] == ["Track Three"]


def test_import_scrobbles_requires_listenbrainz_token(
    mocked_listenbrainz, monkeypatch, tmp_path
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
            chunk_jitter=0,
            log_level="WARNING",
        )

    assert len(mocked_listenbrainz.calls) == 0


def test_import_scrobbles_loads_listenbrainz_source(mocked_listenbrainz, tmp_path):
    listens = [
        {
            "listened_at": int(
                datetime(2026, 11, 24, 16, 0, 0, tzinfo=UTC).timestamp()
            ),
            "track_metadata": {
                "artist_name": "Fleetwood Mac",
                "track_name": "Hypnotized",
            },
        },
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
    ]
    mocked_listenbrainz.add(
        responses.GET,
        _listens_url("testuser"),
        json={"payload": {"count": len(listens), "listens": listens}},
    )
    output_file = tmp_path / "loaded.json"

    call_command(
        "import_scrobbles",
        "listenbrainz",
        str(output_file),
        listenbrainz_username="testuser",
        listenbrainz_api_token="test-token",
        listenbrainz_batch_size=100,
        start_datetime="2026-11-01T00:00:00+00:00",
        end_datetime="2026-11-30T23:59:59+00:00",
        chunk_jitter=0,
        log_level="WARNING",
    )

    loaded_scrobbles = json.loads(output_file.read_text(encoding="utf-8"))
    assert loaded_scrobbles == [
        [
            "Fleetwood Mac",
            None,
            "Hypnotized",
            "2026-11-24T16:00:00+00:00",
        ],
        [
            "The Smashing Pumpkins",
            "Siamese Dream",
            "Cherub Rock",
            "2026-11-23T15:21:12+00:00",
        ],
    ]

    assert len(mocked_listenbrainz.calls) == 1
    request = mocked_listenbrainz.calls[0].request
    assert urlparse(request.url).path == "/1/user/testuser/listens"
    assert request.headers["Authorization"] == "Token test-token"
    assert request.headers["User-Agent"] == listenbrainz.LISTENBRAINZ_USER_AGENT
    query = _request_query(mocked_listenbrainz.calls[0])
    assert query["count"] == ["100"]
    assert query["min_ts"] == [
        str(int(datetime(2026, 11, 1, tzinfo=UTC).timestamp()) - 1)
    ]
    assert query["max_ts"] == [
        str(int(datetime(2026, 11, 30, 23, 59, 59, tzinfo=UTC).timestamp()))
    ]


def test_import_scrobbles_requires_listenbrainz_username(
    mocked_listenbrainz, monkeypatch, tmp_path
):
    monkeypatch.delenv("LISTENBRAINZ_USERNAME", raising=False)

    with pytest.raises(CommandError, match="LISTENBRAINZ_USERNAME"):
        call_command(
            "import_scrobbles",
            "listenbrainz",
            str(tmp_path / "loaded.json"),
            chunk_jitter=0,
            log_level="WARNING",
        )

    assert len(mocked_listenbrainz.calls) == 0
