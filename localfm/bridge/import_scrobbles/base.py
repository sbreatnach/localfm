"""Shared scrobble representation and local database persistence."""

import json
import logging
from collections import namedtuple
from datetime import datetime

from django.db import transaction

from localfm.tracks.models import Track, TrackPlay

logger = logging.getLogger(__name__)


Scrobble = namedtuple("Scrobble", "artist_name, album_name, track_name, occurred_on")


class ScrobbleEncoder(json.JSONEncoder):
    def default(self, obj):
        if isinstance(obj, datetime):
            return obj.isoformat()
        return super().default(obj)


def save_scrobble(scrobble: Scrobble) -> bool:
    logger.debug("Importing track with scrobble %s", scrobble)
    persisted_track = Track.get_by_identifier(
        scrobble.track_name,
        artist_name=scrobble.artist_name,
        album_name=scrobble.album_name,
    )
    if persisted_track is None:
        logger.warning("Unable to find track: %s", scrobble)
        return False
    with transaction.atomic():
        _, created = TrackPlay.objects.get_or_create(
            track=persisted_track,
            occurred_on=scrobble.occurred_on,
        )
        if created:
            persisted_track.play_count += 1
            persisted_track.save()
    return True
