"""Functions for submitting scrobbles to the ListenBrainz API."""

import logging
import random
import time
from datetime import UTC

import requests
from django.core.management import CommandError

from .base import Scrobble

logger = logging.getLogger(__name__)


LISTENBRAINZ_API_URL = "https://api.listenbrainz.org"
LISTENBRAINZ_MAX_LISTENS_PER_REQUEST = 1000
LISTENBRAINZ_USER_AGENT = "LocalFM/0.1.0"


class ListenBrainzAPIError(Exception):
    """Raised when a ListenBrainz submission cannot be completed."""


def scrobble_to_listenbrainz_listen(scrobble: Scrobble):
    """Convert an internal scrobble into a ListenBrainz listen payload."""
    if not scrobble.artist_name or not scrobble.track_name:
        logger.warning("Cannot submit scrobble without artist and track: %s", scrobble)
        return None
    if scrobble.occurred_on is None:
        logger.warning("Cannot submit scrobble without a timestamp: %s", scrobble)
        return None

    occurred_on = scrobble.occurred_on
    if occurred_on.tzinfo is None:
        # Scrobble files may contain timestamps without an explicit zone. Treat
        # those as UTC rather than silently using the host's local timezone.
        occurred_on = occurred_on.replace(tzinfo=UTC)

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


def submit_listenbrainz_payload(
    listens,
    *,
    api_token,
    api_url=LISTENBRAINZ_API_URL,
    timeout=30,
):
    """Submit a single batch of listens to the ListenBrainz API."""
    submit_url = f"{api_url.rstrip('/')}/1/submit-listens"
    payload = {
        "listen_type": "import",
        "payload": listens,
    }
    headers = {
        "Authorization": f"Token {api_token}",
        "Content-Type": "application/json",
        "User-Agent": LISTENBRAINZ_USER_AGENT,
    }

    try:
        response = requests.post(
            submit_url,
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
            f"Unable to reach ListenBrainz at {submit_url}: {exc}"
        ) from exc

    if response.content:
        try:
            response.json()
        except ValueError:
            logger.warning(
                "ListenBrainz returned a non-JSON response: %s", response.text
            )


def submit_scrobbles_to_listenbrainz(
    scrobbles,
    *,
    api_token,
    api_url=LISTENBRAINZ_API_URL,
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
        listen = scrobble_to_listenbrainz_listen(scrobble)
        if listen is None:
            failed_scrobbles.append(scrobble)
        else:
            pending.append((scrobble, listen))

    for start in range(0, len(pending), batch_size):
        batch = pending[start : start + batch_size]
        batch_listens = [listen for _, listen in batch]
        try:
            submit_listenbrainz_payload(
                batch_listens,
                api_token=api_token,
                api_url=api_url,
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
