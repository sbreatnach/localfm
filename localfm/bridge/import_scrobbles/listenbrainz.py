"""Functions for loading scrobbles from and submitting them to ListenBrainz."""

import logging
import random
import time
from datetime import UTC, datetime, timedelta
from urllib.parse import quote

import requests
from dateutil.parser import parse as date_parse
from django.core.management import CommandError

from .base import Scrobble

logger = logging.getLogger(__name__)


LISTENBRAINZ_API_URL = "https://api.listenbrainz.org"
LISTENBRAINZ_MAX_LISTENS_PER_REQUEST = 1000
LISTENBRAINZ_USER_AGENT = "LocalFM/0.1.0"


class ListenBrainzAPIError(Exception):
    """Raised when a ListenBrainz API request cannot be completed."""


def _as_utc(value: datetime) -> datetime:
    """Return a timezone-aware UTC datetime, assuming UTC for naive values."""
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _parse_datetime(value) -> datetime:
    """Parse a datetime argument, defaulting naive values to UTC."""
    parsed = date_parse(value) if isinstance(value, str) else value
    return _as_utc(parsed)


def convert_listen_to_scrobble(listen) -> Scrobble:
    """Convert a ListenBrainz listen into LocalFM's intermediate scrobble format."""
    track_metadata = listen.get("track_metadata") or {}
    listened_at = listen.get("listened_at")
    occurred_on = (
        datetime.fromtimestamp(int(listened_at), tz=UTC)
        if listened_at is not None
        else None
    )
    return Scrobble(
        artist_name=track_metadata.get("artist_name"),
        album_name=track_metadata.get("release_name"),
        track_name=track_metadata.get("track_name"),
        occurred_on=occurred_on,
    )


def convert_scrobble_to_listen(scrobble: Scrobble):
    """Convert an internal scrobble into a ListenBrainz listen payload."""
    if not scrobble.artist_name or not scrobble.track_name:
        logger.warning("Cannot submit scrobble without artist and track: %s", scrobble)
        return None
    if scrobble.occurred_on is None:
        logger.warning("Cannot submit scrobble without a timestamp: %s", scrobble)
        return None

    # Scrobble files may contain timestamps without an explicit zone. Treat
    # those as UTC rather than silently using the host's local timezone.
    occurred_on = _as_utc(scrobble.occurred_on)

    track_metadata = {
        "artist_name": scrobble.artist_name,
        "track_name": scrobble.track_name,
    }
    if scrobble.album_name:
        track_metadata["release_name"] = scrobble.album_name

    return {
        "listened_at": int(occurred_on.timestamp()),
        "track_metadata": track_metadata,
    }


def send_request(
    url,
    method="GET",
    payload=None,
    params=None,
    api_token=None,
    timeout=30,
):
    """Send a request to the ListenBrainz API."""
    send_url = (
        f"{LISTENBRAINZ_API_URL}{url}"
    )
    headers = {
        "Authorization": f"Token {api_token}",
        "User-Agent": LISTENBRAINZ_USER_AGENT,
    }

    try:
        response = requests.request(
            method,
            send_url,
            params=params,
            json=payload,
            headers=headers,
            timeout=timeout,
        )
        response.raise_for_status()
    except requests.HTTPError as exc:
        response = exc.response
        status_code = response.status_code if response is not None else "unknown"
        error_body = response.text if response is not None else ""
        raise ListenBrainzAPIError(
            f"ListenBrainz rejected the listen submission ({status_code}): {error_body}"
        ) from exc
    except requests.RequestException as exc:
        raise ListenBrainzAPIError(
            f"Unable to reach ListenBrainz at {send_url}: {exc}"
        ) from exc

    try:
        response_body = response.json()
    except ValueError as exc:
        raise ListenBrainzAPIError(
            f"ListenBrainz returned a non-JSON response from {send_url}: "
            f"{response.text}"
        ) from exc
    return response_body


def fetch_listens(
    username,
    *,
    min_ts=None,
    max_ts=None,
    count=LISTENBRAINZ_MAX_LISTENS_PER_REQUEST,
    **api_kwargs,
):
    """Fetch a single page of listens for a ListenBrainz user."""
    listens_url = (
        f"/1/user/{quote(str(username), safe='')}/listens"
    )
    params = {"count": int(count)}
    if min_ts is not None:
        params["min_ts"] = int(min_ts)
    if max_ts is not None:
        params["max_ts"] = int(max_ts)

    response_body = send_request(
        listens_url, params=params, **api_kwargs
    )

    listens = (response_body.get("payload") or {}).get("listens")
    if not isinstance(listens, list):
        raise ListenBrainzAPIError(
            f"ListenBrainz returned an unexpected listens response: {response_body}"
        )
    return listens


def load_scrobbles(
    username,
    start_datetime,
    end_datetime,
    *,
    api_token=None,
    batch_size=LISTENBRAINZ_MAX_LISTENS_PER_REQUEST,
    chunk_jitter=60,
    timeout=30,
) -> list[Scrobble]:
    """Load scrobbles for a user and range, paginating through the API."""
    batch_size = int(batch_size)
    if batch_size < 1:
        raise CommandError("ListenBrainz batch size must be at least 1")
    if batch_size > LISTENBRAINZ_MAX_LISTENS_PER_REQUEST:
        logger.warning(
            "ListenBrainz accepts at most %d listens per request; capping batch "
            "size from %d",
            LISTENBRAINZ_MAX_LISTENS_PER_REQUEST,
            batch_size,
        )
        batch_size = LISTENBRAINZ_MAX_LISTENS_PER_REQUEST

    start_timestamp = int(_as_utc(start_datetime).timestamp())
    end_timestamp = int(_as_utc(end_datetime).timestamp())
    logger.info(
        "Importing ListenBrainz scrobbles for %s in range %s to %s",
        username,
        start_datetime,
        end_datetime,
    )

    max_timestamp = end_timestamp
    scrobbles = []
    while True:
        listens = fetch_listens(
            username,
            # The API treats min_ts as exclusive; step back a second so listens
            # exactly on the requested start boundary are still returned.
            min_ts=start_timestamp - 1,
            max_ts=max_timestamp,
            count=batch_size,
            api_token=api_token,
            timeout=timeout,
        )
        if not listens:
            break

        page_scrobbles = [convert_listen_to_scrobble(listen) for listen in listens]
        for scrobble in page_scrobbles:
            if scrobble.occurred_on is None:
                logger.warning(
                    "Skipping ListenBrainz listen without a timestamp: %s", scrobble
                )
                continue
            occurred_timestamp = int(scrobble.occurred_on.timestamp())
            if start_timestamp <= occurred_timestamp <= end_timestamp:
                scrobbles.append(scrobble)

        listened_at_values = [
            int(listen["listened_at"])
            for listen in listens
            if listen.get("listened_at") is not None
        ]
        if not listened_at_values:
            break

        oldest_timestamp = min(listened_at_values)
        if len(listens) < batch_size or oldest_timestamp <= start_timestamp:
            break

        # Move the window back by one second to avoid re-fetching the oldest
        # listen on the next request.
        max_timestamp = oldest_timestamp - 1
        if chunk_jitter > 0:
            wait_period = random.randint(
                chunk_jitter // 5, chunk_jitter + chunk_jitter // 5
            )
            logger.info("Waiting %s seconds before next request", wait_period)
            time.sleep(wait_period)

    logger.info("Found %d ListenBrainz scrobbles", len(scrobbles))
    return scrobbles


def load_from_listenbrainz(
    listenbrainz_username=None,
    listenbrainz_api_token=None,
    listenbrainz_batch_size=LISTENBRAINZ_MAX_LISTENS_PER_REQUEST,
    listenbrainz_timeout=30,
    start_datetime=None,
    end_datetime=None,
    chunk_jitter=60,
    **kwargs,
) -> list[Scrobble]:
    """Load scrobbles from the ListenBrainz API for the configured user."""
    current_datetime = datetime.now(tz=UTC)
    start_datetime = (
        _parse_datetime(start_datetime)
        if start_datetime
        else current_datetime - timedelta(hours=24)
    )
    end_datetime = _parse_datetime(end_datetime) if end_datetime else current_datetime
    if end_datetime < start_datetime:
        raise CommandError("Invalid date range specified")
    if not listenbrainz_username:
        raise CommandError(
            "A ListenBrainz username is required. Set LISTENBRAINZ_USERNAME "
            "or pass --listenbrainz-username."
        )

    return load_scrobbles(
        listenbrainz_username,
        start_datetime,
        end_datetime,
        api_token=listenbrainz_api_token,
        batch_size=listenbrainz_batch_size,
        chunk_jitter=chunk_jitter,
        timeout=listenbrainz_timeout,
    )


def submit_listens(
    listens,
    **api_kwargs,
):
    """Submit a single batch of listens to the ListenBrainz API."""
    submit_url = "/1/submit-listens"
    payload = {
        "listen_type": "import",
        "payload": listens,
    }
    send_request(submit_url, method="POST", payload=payload, **api_kwargs)


def submit_scrobbles_to_listenbrainz(
    scrobbles,
    *,
    api_token,
    batch_size=LISTENBRAINZ_MAX_LISTENS_PER_REQUEST,
    chunk_jitter=60,
    timeout=30,
):
    """Import scrobbles in API-sized batches with jitter between requests.

    ListenBrainz only accepts a limited number of listens per request, so the
    scrobbles are chunked and submitted sequentially. As with the Last.fm
    export, a randomised pause is applied between chunks to avoid hammering
    the API. Returns the scrobbles that could not be submitted.
    """
    if not api_token:
        raise CommandError(
            "A ListenBrainz API token is required. Set LISTENBRAINZ_API_TOKEN "
            "or pass --listenbrainz-api-token."
        )

    batch_size = int(batch_size)
    if batch_size < 1:
        raise CommandError("ListenBrainz batch size must be at least 1")
    if batch_size > LISTENBRAINZ_MAX_LISTENS_PER_REQUEST:
        logger.warning(
            "ListenBrainz accepts at most %d listens per request; capping batch "
            "size from %d",
            LISTENBRAINZ_MAX_LISTENS_PER_REQUEST,
            batch_size,
        )
        batch_size = LISTENBRAINZ_MAX_LISTENS_PER_REQUEST

    failed_scrobbles = []
    pending = []
    for scrobble in scrobbles:
        listen = convert_scrobble_to_listen(scrobble)
        if listen is None:
            failed_scrobbles.append(scrobble)
        else:
            pending.append((scrobble, listen))

    for start in range(0, len(pending), batch_size):
        batch = pending[start : start + batch_size]
        batch_listens = [listen for _, listen in batch]
        try:
            submit_listens(
                batch_listens,
                api_token=api_token,
                timeout=timeout,
            )
        except ListenBrainzAPIError as exc:
            logger.error("%s", exc)
            failed_scrobbles.extend(scrobble for scrobble, _ in batch)

        has_more_batches = start + batch_size < len(pending)
        if chunk_jitter > 0 and has_more_batches:
            wait_period = random.randint(
                chunk_jitter // 5, chunk_jitter + chunk_jitter // 5
            )
            logger.info("Waiting %s seconds before next request", wait_period)
            time.sleep(wait_period)

    return failed_scrobbles
