"""Functions for fetching scrobbles from Last.fm."""

import logging
import pprint
import random
import sys
import time
from datetime import UTC, datetime, timedelta

import pylast
from dateutil.parser import parse as date_parse
from pylast import PlayedTrack, User

from .base import Scrobble

logger = logging.getLogger(__name__)


def load_lastfm_scrobbles(user: User, start_datetime, end_datetime) -> list[Scrobble]:
    logger.info("Importing scrobbles for range %s to %s", start_datetime, end_datetime)
    track_data: list[PlayedTrack] = user.get_recent_tracks(
        limit=None,
        time_from=int(start_datetime.timestamp()),
        time_to=int(end_datetime.timestamp()),
    )
    logger.info("Found %d tracks", len(track_data))
    logger.debug("Track data:\n%s", pprint.pformat(track_data))

    # convert the tracks to scrobbles
    scrobbles = []
    for played_track in track_data:
        track = played_track.track
        artist = track.get_artist()
        album_name = played_track.album
        if album_name is None:
            album = track.get_album()
            album_name = album.get_name() if album else None
        if album_name == "Untitled Album":
            album_name = ""
        timestamp = int(played_track.timestamp) if played_track.timestamp else None
        occurred_on = (
            datetime.fromtimestamp(timestamp).replace(tzinfo=UTC) if timestamp else None
        )
        scrobbles.append(
            Scrobble(
                artist_name=artist.get_name() if artist else None,
                album_name=album_name,
                track_name=track.get_title(),
                occurred_on=occurred_on,
            )
        )
    return scrobbles


def load_from_lastfm(
    lastfm_api_key=None,
    lastfm_api_secret=None,
    lastfm_username=None,
    lastfm_password=None,
    start_datetime=None,
    end_datetime=None,
    hour_delta=24,
    chunk_jitter=60,
    **kwargs,
) -> list[Scrobble]:
    cur_datetime = datetime.now(tz=UTC)
    start_datetime = (
        date_parse(start_datetime)
        if start_datetime
        else (cur_datetime - timedelta(hours=24))
    )
    end_datetime = date_parse(end_datetime) if end_datetime else cur_datetime
    if end_datetime < start_datetime:
        logger.error("Invalid date range specified")
        sys.exit(1)
    if not all(
        {
            lastfm_api_key,
            lastfm_api_secret,
            lastfm_username,
            lastfm_password,
        }
    ):
        logger.error("Missing required access data")
        sys.exit(2)

    network = pylast.LastFMNetwork(
        api_key=lastfm_api_key,
        api_secret=lastfm_api_secret,
        username=lastfm_username,
        password_hash=pylast.md5(lastfm_password),
    )
    user = network.get_authenticated_user()

    # chunk the date range so we don't attempt to import too large a track listing;
    # we're not going to support parallel requests because that could fall
    # foul of rate limiting
    chunk_delta = timedelta(hours=hour_delta)
    scrobbles = []
    next_start_datetime = start_datetime
    while next_start_datetime < end_datetime:
        next_end_datetime = next_start_datetime + chunk_delta
        if next_end_datetime >= end_datetime:
            next_end_datetime = end_datetime

        scrobbles.extend(
            load_lastfm_scrobbles(user, next_start_datetime, next_end_datetime)
        )

        next_start_datetime = next_end_datetime
        if chunk_jitter > 0 and next_start_datetime < end_datetime:
            wait_period = random.randint(
                chunk_jitter // 5, chunk_jitter + chunk_jitter // 5
            )
            logger.info("Waiting %s seconds before next request", wait_period)
            time.sleep(wait_period)

    return scrobbles
